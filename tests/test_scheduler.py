"""
Unit and integration tests for BroadcastScheduler and ConfigManager.
Compatible with both pytest and python -m unittest.
"""

import json
from pathlib import Path
import tempfile
import threading
import time
import unittest
from unittest.mock import MagicMock

from src.core.config_manager import ConfigManager
from src.core.models import TaskStatus, VMixFunction, VMixTask
from src.core.scheduler import BroadcastScheduler
from src.core.vmix_client import VMixClient


class TestBroadcastScheduler(unittest.TestCase):
    """Test suite for BroadcastScheduler thread safety, triggers, and lifecycle."""

    def setUp(self):
        self.mock_client = MagicMock(spec=VMixClient)
        self.mock_client.host = "http://127.0.0.1:8088"
        self.updated_events: list[tuple[str, TaskStatus]] = []

    def _on_task_updated(self, task: VMixTask):
        self.updated_events.append((task.id, task.status))

    def test_task_management_methods(self):
        """Verify add_task, remove_task, clear_tasks, get_tasks."""
        scheduler = BroadcastScheduler(vmix_client=self.mock_client)

        task1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        task2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade)

        scheduler.add_task(task1)
        scheduler.add_task(task2)
        tasks = scheduler.get_tasks()
        self.assertEqual(len(tasks), 2)
        self.assertEqual(tasks[0].id, task1.id)

        # Remove task1
        removed = scheduler.remove_task(task1.id)
        self.assertTrue(removed)
        self.assertEqual(len(scheduler.get_tasks()), 1)

        # Remove non-existent task
        self.assertFalse(scheduler.remove_task("non-existent-id"))

        # Clear tasks
        scheduler.clear_tasks()
        self.assertEqual(len(scheduler.get_tasks()), 0)

    def test_get_active_tasks_count(self):
        """Verify accurate calculation of active (enabled) tasks vs total tasks."""
        scheduler = BroadcastScheduler(vmix_client=self.mock_client)

        # Empty schedule
        active, total = scheduler.get_active_tasks_count()
        self.assertEqual(active, 0)
        self.assertEqual(total, 0)

        # Add 2 enabled, 1 disabled
        t1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut, is_enabled=True)
        t2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade, is_enabled=False)
        t3 = VMixTask(trigger_time="10:02:00", function=VMixFunction.QuickPlay, is_enabled=True)

        scheduler.add_task(t1)
        scheduler.add_task(t2)
        scheduler.add_task(t3)

        active, total = scheduler.get_active_tasks_count()
        self.assertEqual(active, 2)
        self.assertEqual(total, 3)

    def test_reset_statuses(self):
        """Verify reset_statuses resets all tasks to PENDING and clears errors."""
        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            on_task_updated=self._on_task_updated,
        )

        task1 = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Cut,
            status=TaskStatus.COMPLETED,
        )
        task2 = VMixTask(
            trigger_time="10:01:00",
            function=VMixFunction.Fade,
            status=TaskStatus.FAILED,
            error_message="Network Error",
        )

        scheduler.add_task(task1)
        scheduler.add_task(task2)

        scheduler.reset_statuses()

        tasks = scheduler.get_tasks()
        for task in tasks:
            self.assertEqual(task.status, TaskStatus.PENDING)
            self.assertIsNone(task.error_message)

        # Verify callback was triggered for each task
        self.assertEqual(len(self.updated_events), 2)
        for _, status in self.updated_events:
            self.assertEqual(status, TaskStatus.PENDING)

    def test_task_trigger_success(self):
        """Verify task execution when current time matches trigger_time."""
        self.mock_client.execute_task.return_value = (True, "Function completed successfully")

        current_time = "12:00:00"
        completed_event = threading.Event()

        def on_update(task: VMixTask):
            self.updated_events.append((task.id, task.status))
            if task.status == TaskStatus.COMPLETED:
                completed_event.set()

        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            on_task_updated=on_update,
            time_provider=lambda: current_time,
            loop_interval=0.05,
        )

        task = VMixTask(trigger_time="12:00:00", function=VMixFunction.Fade, duration_ms=500)
        scheduler.add_task(task)

        scheduler.start()
        self.assertTrue(completed_event.wait(timeout=2.0))
        scheduler.stop()

        self.mock_client.execute_task.assert_called_once_with(task)
        self.assertEqual(task.status, TaskStatus.COMPLETED)
        self.assertIsNone(task.error_message)

        # Check update sequence: RUNNING then COMPLETED
        statuses = [s for _, s in self.updated_events]
        self.assertIn(TaskStatus.RUNNING, statuses)
        self.assertIn(TaskStatus.COMPLETED, statuses)

    def test_task_trigger_failure(self):
        """Verify task marks FAILED and records error message when client fails."""
        self.mock_client.execute_task.return_value = (False, "vMix connection timed out")

        current_time = "12:00:00"
        failed_event = threading.Event()

        def on_update(task: VMixTask):
            self.updated_events.append((task.id, task.status))
            if task.status == TaskStatus.FAILED:
                failed_event.set()

        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            on_task_updated=on_update,
            time_provider=lambda: current_time,
            loop_interval=0.05,
        )

        task = VMixTask(trigger_time="12:00:00", function=VMixFunction.StartStreaming)
        scheduler.add_task(task)

        scheduler.start()
        self.assertTrue(failed_event.wait(timeout=2.0))
        scheduler.stop()

        self.mock_client.execute_task.assert_called_once_with(task)
        self.assertEqual(task.status, TaskStatus.FAILED)
        self.assertEqual(task.error_message, "vMix connection timed out")

    def test_disabled_task_not_triggered(self):
        """Verify disabled tasks are ignored by the scheduler loop."""
        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            time_provider=lambda: "12:00:00",
            loop_interval=0.05,
        )

        task = VMixTask(
            trigger_time="12:00:00",
            function=VMixFunction.Cut,
            is_enabled=False,
        )
        scheduler.add_task(task)

        scheduler.start()
        time.sleep(0.15)
        scheduler.stop()

        self.mock_client.execute_task.assert_not_called()
        self.assertEqual(task.status, TaskStatus.PENDING)

    def test_no_duplicate_trigger_in_same_second(self):
        """Verify task is not triggered multiple times during multiple loop ticks in the same second."""
        execute_count = 0
        exec_lock = threading.Lock()

        def mock_execute(task):
            nonlocal execute_count
            with exec_lock:
                execute_count += 1
            return True, "OK"

        self.mock_client.execute_task.side_effect = mock_execute

        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            time_provider=lambda: "12:00:00",
            loop_interval=0.05,  # Ticks multiple times within 0.2s
        )

        task = VMixTask(trigger_time="12:00:00", function=VMixFunction.Cut)
        scheduler.add_task(task)

        scheduler.start()
        time.sleep(0.25)
        scheduler.stop()

        self.assertEqual(execute_count, 1)

    def test_auto_stop_when_all_active_tasks_executed(self):
        """
        Verify scheduler automatically stops and notifies on_schedule_finished
        when all enabled tasks reach terminal status (COMPLETED / FAILED),
        while disabled tasks remain in PENDING without blocking auto-stop.
        """
        self.mock_client.execute_task.return_value = (True, "OK")

        finished_event = threading.Event()
        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            time_provider=lambda: "12:00:00",
            on_schedule_finished=lambda: finished_event.set(),
            loop_interval=0.05,
        )

        # 2 enabled tasks, 1 disabled task
        task_active1 = VMixTask(trigger_time="12:00:00", function=VMixFunction.Cut, is_enabled=True)
        task_active2 = VMixTask(trigger_time="12:00:00", function=VMixFunction.Fade, is_enabled=True)
        task_disabled = VMixTask(trigger_time="12:00:00", function=VMixFunction.QuickPlay, is_enabled=False)

        scheduler.add_task(task_active1)
        scheduler.add_task(task_active2)
        scheduler.add_task(task_disabled)

        scheduler.start()
        self.assertTrue(finished_event.wait(timeout=2.0), "on_schedule_finished was not called in time")

        # Give loop thread a tiny moment to exit
        time.sleep(0.1)

        # Scheduler must now be stopped automatically
        self.assertFalse(scheduler.is_running())

        # Enabled tasks must be COMPLETED
        self.assertEqual(task_active1.status, TaskStatus.COMPLETED)
        self.assertEqual(task_active2.status, TaskStatus.COMPLETED)

        # Disabled task must remain PENDING
        self.assertEqual(task_disabled.status, TaskStatus.PENDING)

    def test_auto_stop_with_mixed_completed_and_failed_tasks(self):
        """
        Verify scheduler auto-stops when some enabled tasks succeed and some fail.
        """
        def mock_execute(task: VMixTask):
            if task.function == VMixFunction.Cut:
                return True, "Success"
            return False, "Simulated Error"

        self.mock_client.execute_task.side_effect = mock_execute

        finished_event = threading.Event()
        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            time_provider=lambda: "12:00:00",
            on_schedule_finished=lambda: finished_event.set(),
            loop_interval=0.05,
        )

        t1 = VMixTask(trigger_time="12:00:00", function=VMixFunction.Cut, is_enabled=True)
        t2 = VMixTask(trigger_time="12:00:00", function=VMixFunction.Fade, is_enabled=True)
        scheduler.add_task(t1)
        scheduler.add_task(t2)

        scheduler.start()
        self.assertTrue(finished_event.wait(timeout=2.0))
        time.sleep(0.1)

        self.assertFalse(scheduler.is_running())
        self.assertEqual(t1.status, TaskStatus.COMPLETED)
        self.assertEqual(t2.status, TaskStatus.FAILED)

    def test_lifecycle_start_stop(self):
        """Verify start, is_running, and stop behavior."""
        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            loop_interval=0.05,
        )
        self.assertFalse(scheduler.is_running())

        scheduler.start()
        self.assertTrue(scheduler.is_running())

        # Second start call should be safe and idempotent
        scheduler.start()
        self.assertTrue(scheduler.is_running())

        scheduler.stop()
        self.assertFalse(scheduler.is_running())

        # Second stop call should be safe
        scheduler.stop()
        self.assertFalse(scheduler.is_running())

    def test_exception_in_loop_does_not_kill_scheduler(self):
        """Verify unexpected exception in scheduler loop is caught and thread survives."""
        call_count = 0

        def flaky_time_provider():
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise RuntimeError("Simulated transient timing error")
            return "12:00:00"

        completed_event = threading.Event()
        self.mock_client.execute_task.return_value = (True, "OK")

        def on_update(task):
            if task.status == TaskStatus.COMPLETED:
                completed_event.set()

        scheduler = BroadcastScheduler(
            vmix_client=self.mock_client,
            on_task_updated=on_update,
            time_provider=flaky_time_provider,
            loop_interval=0.05,
        )

        task = VMixTask(trigger_time="12:00:00", function=VMixFunction.Cut)
        scheduler.add_task(task)

        scheduler.start()
        # Should survive first exception tick and trigger on second tick
        self.assertTrue(completed_event.wait(timeout=2.0))
        scheduler.stop()

        self.assertEqual(task.status, TaskStatus.COMPLETED)


class TestConfigManager(unittest.TestCase):
    """Test suite for ConfigManager save and load operations."""

    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.preset_path = Path(self.temp_dir.name) / "test_preset.json"

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_save_and_load_preset(self):
        """Verify saving a preset and loading it back, checking PENDING reset."""
        tasks = [
            VMixTask(
                trigger_time="12:00:00",
                function=VMixFunction.Cut,
                input_target="1",
                status=TaskStatus.COMPLETED,
            ),
            VMixTask(
                trigger_time="12:05:00",
                function=VMixFunction.Fade,
                input_target="2",
                duration_ms=1000,
                status=TaskStatus.FAILED,
                error_message="Previous error",
            ),
        ]
        host = "http://192.168.1.50:8088"

        ConfigManager.save_preset(self.preset_path, host, tasks)

        self.assertTrue(self.preset_path.is_file())

        # Verify JSON formatting and encoding
        with open(self.preset_path, "r", encoding="utf-8") as f:
            raw_data = json.load(f)
            self.assertEqual(raw_data["host"], host)
            self.assertEqual(len(raw_data["tasks"]), 2)

        # Load back
        loaded_host, loaded_tasks = ConfigManager.load_preset(self.preset_path)
        self.assertEqual(loaded_host, host)
        self.assertEqual(len(loaded_tasks), 2)

        # Check that statuses are reset to PENDING and error_message is cleared
        for task in loaded_tasks:
            self.assertEqual(task.status, TaskStatus.PENDING)
            self.assertIsNone(task.error_message)

        # Verify task parameters preserved
        self.assertEqual(loaded_tasks[0].function, VMixFunction.Cut)
        self.assertEqual(loaded_tasks[0].input_target, "1")
        self.assertEqual(loaded_tasks[1].function, VMixFunction.Fade)
        self.assertEqual(loaded_tasks[1].duration_ms, 1000)

    def test_load_non_existent_preset(self):
        """Verify FileNotFoundError raised when loading non-existent file."""
        non_existent = Path(self.temp_dir.name) / "missing.json"
        with self.assertRaises(FileNotFoundError):
            ConfigManager.load_preset(non_existent)

    def test_load_invalid_json_preset(self):
        """Verify ValueError raised when preset has corrupted JSON."""
        bad_json_file = Path(self.temp_dir.name) / "corrupt.json"
        bad_json_file.write_text("{invalid json content", encoding="utf-8")

        with self.assertRaises(ValueError):
            ConfigManager.load_preset(bad_json_file)


if __name__ == "__main__":
    unittest.main()
