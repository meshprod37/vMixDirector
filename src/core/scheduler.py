"""
Thread-safe broadcast task scheduler for vMix live operations.
"""

from __future__ import annotations

from datetime import datetime
import logging
import threading
from typing import Callable, List, Optional, Tuple

from src.core.models import TaskStatus, VMixTask
from src.core.vmix_client import VMixClient

logger = logging.getLogger(__name__)


class BroadcastScheduler:
    """
    High-reliability broadcast scheduler for executing timed vMix automation tasks.
    Runs a thread-safe daemon loop checking for scheduled triggers every 0.15 seconds.
    Automatically stops and notifies listeners when all enabled tasks have finished.
    """

    def __init__(
        self,
        vmix_client: VMixClient,
        on_task_updated: Optional[Callable[[VMixTask], None]] = None,
        on_schedule_finished: Optional[Callable[[], None]] = None,
        time_provider: Optional[Callable[[], str]] = None,
        loop_interval: float = 0.15,
    ) -> None:
        """
        Initialize the broadcast scheduler.

        :param vmix_client: Configured VMixClient instance for API commands.
        :param on_task_updated: Optional callback invoked whenever a task's status changes.
        :param on_schedule_finished: Optional callback invoked when all active tasks complete.
        :param time_provider: Optional callable returning current time in 'HH:MM:SS' format.
        :param loop_interval: Time interval in seconds between schedule ticks (default: 0.15s).
        """
        self._vmix_client = vmix_client
        self._on_task_updated = on_task_updated
        self._on_schedule_finished = on_schedule_finished
        self._time_provider = time_provider or (lambda: datetime.now().strftime("%H:%M:%S"))
        self._loop_interval = float(loop_interval)

        self._tasks: List[VMixTask] = []
        self._tasks_lock = threading.Lock()
        self._lifecycle_lock = threading.Lock()

        self._stop_event = threading.Event()
        self._stop_event.set()  # Initial state is stopped
        self._thread: Optional[threading.Thread] = None
        self._finished_notified: bool = False

        logger.info(
            "BroadcastScheduler initialized with loop_interval=%.2fs and client target %s",
            self._loop_interval,
            self._vmix_client.host,
        )

    # ------------------------------------------------------------------------
    # Task List Management (Thread-Safe)
    # ------------------------------------------------------------------------

    def add_task(self, task: VMixTask) -> None:
        """
        Add a task to the schedule.

        :param task: VMixTask to be scheduled.
        """
        with self._tasks_lock:
            self._tasks.append(task)
            logger.info(
                "Task added to scheduler: ID=%s, Function=%s, TargetTime=%s, Total=%d",
                task.id,
                task.function_name,
                task.trigger_time,
                len(self._tasks),
            )

    def remove_task(self, task_id: str) -> bool:
        """
        Remove a task by its UUID.

        :param task_id: UUID of the task to remove.
        :return: True if a task was found and removed, False otherwise.
        """
        with self._tasks_lock:
            initial_count = len(self._tasks)
            self._tasks = [t for t in self._tasks if t.id != task_id]
            removed = len(self._tasks) < initial_count
            if removed:
                logger.info("Task removed from scheduler: ID=%s, Remaining=%d", task_id, len(self._tasks))
            else:
                logger.warning("Attempted to remove non-existent task ID=%s", task_id)
            return removed

    def clear_tasks(self) -> None:
        """Clear all tasks from the schedule."""
        with self._tasks_lock:
            count = len(self._tasks)
            self._tasks.clear()
            logger.info("Cleared all %d tasks from scheduler.", count)

    def get_tasks(self) -> List[VMixTask]:
        """
        Get a snapshot copy of the current tasks in the schedule.

        :return: Shallow copy list of VMixTask objects.
        """
        with self._tasks_lock:
            return list(self._tasks)

    def get_active_tasks_count(self) -> Tuple[int, int]:
        """
        Get the count of active (enabled) tasks and total tasks in the schedule.

        :return: Tuple of (active_count, total_count).
        """
        with self._tasks_lock:
            total = len(self._tasks)
            active = sum(1 for t in self._tasks if t.is_enabled)
            return active, total

    def reset_statuses(self) -> None:
        """
        Reset statuses of all tasks back to PENDING and clear error messages.
        Notifies the on_task_updated callback for each task.
        """
        with self._tasks_lock:
            logger.info("Resetting statuses of %d tasks to PENDING", len(self._tasks))
            tasks_copy = list(self._tasks)

        for task in tasks_copy:
            with self._tasks_lock:
                task.status = TaskStatus.PENDING
                task.error_message = None
            self._notify_task_updated(task)

    # ------------------------------------------------------------------------
    # Lifecycle Management
    # ------------------------------------------------------------------------

    def start(self) -> None:
        """
        Start the background scheduler thread.
        """
        with self._lifecycle_lock:
            if self.is_running():
                logger.warning("BroadcastScheduler is already running.")
                return

            self._stop_event.clear()
            self._finished_notified = False
            self._thread = threading.Thread(
                target=self._run_loop,
                name="BroadcastSchedulerLoop",
                daemon=True,
            )
            self._thread.start()
            logger.info("BroadcastScheduler started running in background thread.")

    def stop(self, timeout: float = 2.0) -> None:
        """
        Signal the background scheduler thread to stop and wait for termination.

        :param timeout: Maximum seconds to wait for thread join.
        """
        with self._lifecycle_lock:
            if not self.is_running() and (self._thread is None or not self._thread.is_alive()):
                logger.debug("BroadcastScheduler stop requested, but it is not running.")
                self._stop_event.set()
                return

            logger.info("Stopping BroadcastScheduler...")
            self._stop_event.set()
            if self._thread is not None and self._thread.is_alive():
                self._thread.join(timeout=timeout)
                if self._thread.is_alive():
                    logger.warning("BroadcastScheduler thread did not terminate within %.2fs timeout.", timeout)
                self._thread = None
            logger.info("BroadcastScheduler stopped.")

    def is_running(self) -> bool:
        """
        Check if the scheduler background loop is currently active.
        """
        return not self._stop_event.is_set() and self._thread is not None and self._thread.is_alive()

    # ------------------------------------------------------------------------
    # Main Loop & Task Dispatching
    # ------------------------------------------------------------------------

    def _run_loop(self) -> None:
        """
        Main scheduler background loop. Runs every `loop_interval` seconds.
        Protected by a global exception handler to guarantee loop continuity.
        """
        logger.debug("BroadcastScheduler loop entered.")
        while not self._stop_event.is_set():
            try:
                self._check_and_dispatch_due_tasks()
                self._check_and_trigger_completion_if_done()
            except Exception as exc:
                # Critical broadcast isolation: never let an unexpected exception kill the scheduler loop
                logger.exception("Unexpected exception inside BroadcastScheduler loop: %s", exc)

            # Responsive wait: wakes up immediately if stop() is called
            self._stop_event.wait(timeout=self._loop_interval)

        logger.debug("BroadcastScheduler loop exited.")

    def _check_and_dispatch_due_tasks(self) -> None:
        """
        Check tasks against current local time and trigger matching pending tasks.
        """
        current_time = self._time_provider()

        due_tasks: List[VMixTask] = []
        with self._tasks_lock:
            for task in self._tasks:
                if task.is_enabled and task.status == TaskStatus.PENDING and task.trigger_time == current_time:
                    # Transition to RUNNING immediately inside the lock to avoid duplicate execution
                    # in subsequent loop ticks within the same second
                    task.status = TaskStatus.RUNNING
                    due_tasks.append(task)

        for task in due_tasks:
            logger.info(
                "Triggering due task ID=%s [%s] at broadcast time %s",
                task.id,
                task.function_name,
                current_time,
            )
            # Notify GUI of RUNNING state
            self._notify_task_updated(task)

            # Dispatch execution in a dedicated short-lived worker thread so slow API calls
            # don't delay other tasks scheduled for the exact same second
            worker_thread = threading.Thread(
                target=self._execute_task_worker,
                args=(task,),
                name=f"TaskExec-{task.id[:8]}",
                daemon=True,
            )
            worker_thread.start()

    def _execute_task_worker(self, task: VMixTask) -> None:
        """
        Worker thread routine that calls VMixClient and records final task status.
        """
        try:
            success, response_or_error = self._vmix_client.execute_task(task)
            with self._tasks_lock:
                if success:
                    task.status = TaskStatus.COMPLETED
                    task.error_message = None
                    logger.info("Task %s completed successfully: %s", task.id, response_or_error)
                else:
                    task.status = TaskStatus.FAILED
                    task.error_message = response_or_error
                    logger.error("Task %s failed: %s", task.id, response_or_error)
        except Exception as exc:
            logger.exception("Unexpected error during worker execution for task %s: %s", task.id, exc)
            with self._tasks_lock:
                task.status = TaskStatus.FAILED
                task.error_message = f"Scheduler execution error: {exc}"
        finally:
            # Notify GUI of final COMPLETED / FAILED state
            self._notify_task_updated(task)
            # Check if all active tasks are now finished
            self._check_and_trigger_completion_if_done()

    def _check_and_trigger_completion_if_done(self) -> None:
        """
        Check if all enabled tasks have reached a terminal status (COMPLETED or FAILED).
        If so, automatically stop the scheduler and notify listener.
        Disabled tasks (is_enabled=False) are ignored and do not block completion.
        """
        should_notify = False
        with self._tasks_lock:
            if self._finished_notified or self._stop_event.is_set():
                return

            enabled_tasks = [t for t in self._tasks if t.is_enabled]
            if not enabled_tasks:
                return

            # Check that every enabled task is in COMPLETED or FAILED
            all_done = all(t.status in (TaskStatus.COMPLETED, TaskStatus.FAILED) for t in enabled_tasks)
            if all_done:
                self._finished_notified = True
                should_notify = True
                self._stop_event.set()

        if should_notify:
            logger.info("All active triggers executed. Scheduler automatically stopping.")
            self._notify_schedule_finished()

    def _notify_task_updated(self, task: VMixTask) -> None:
        """
        Safely notify external listener (e.g. GUI or logger) without letting callback exceptions propagate.
        """
        if self._on_task_updated is not None:
            try:
                self._on_task_updated(task)
            except Exception as exc:
                logger.exception("Exception in on_task_updated callback for task %s: %s", task.id, exc)

    def _notify_schedule_finished(self) -> None:
        """
        Safely notify external listener when the entire schedule finishes execution.
        """
        if self._on_schedule_finished is not None:
            try:
                self._on_schedule_finished()
            except Exception as exc:
                logger.exception("Exception in on_schedule_finished callback: %s", exc)
