"""
vMix broadcast automation engine: Models, HTTP Client, Scheduler, and Config Manager.
"""

from __future__ import annotations

import concurrent.futures
from dataclasses import dataclass
from datetime import datetime
from enum import Enum
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import socket
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple, Union
from urllib.parse import urlparse
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator
import requests
from requests.exceptions import ConnectionError as ReqConnectionError
from requests.exceptions import RequestException, Timeout

logger = logging.getLogger(__name__)


# ============================================================================
# Section 1: Models & Enums
# ============================================================================

class TaskStatus(str, Enum):
    """
    Status of an automation task lifecycle in broadcast operations.
    """
    PENDING = "PENDING"
    RUNNING = "RUNNING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    SKIPPED = "SKIPPED"

    def __str__(self) -> str:
        return self.value


@dataclass(frozen=True)
class FunctionMetadata:
    """
    Metadata defining parameter support requirements for a vMix function.
    """
    supports_input: bool = False
    supports_duration: bool = False

    @property
    def requires_input(self) -> bool:
        """Alias for supports_input indicating the function expects an Input target."""
        return self.supports_input

    @property
    def requires_duration(self) -> bool:
        """Alias for supports_duration indicating the function uses a Duration parameter."""
        return self.supports_duration


# Parameter support registry for standard vMix functions
FUNCTION_METADATA: dict[str, FunctionMetadata] = {
    # Global commands (no Input, no Duration)
    "StartRecording": FunctionMetadata(supports_input=False, supports_duration=False),
    "StopRecording": FunctionMetadata(supports_input=False, supports_duration=False),
    "StartStreaming": FunctionMetadata(supports_input=False, supports_duration=False),
    "StopStreaming": FunctionMetadata(supports_input=False, supports_duration=False),
    "OverlayInput1Out": FunctionMetadata(supports_input=False, supports_duration=False),
    "OverlayInput2Out": FunctionMetadata(supports_input=False, supports_duration=False),

    # Commands with only Input (no Duration)
    "QuickPlay": FunctionMetadata(supports_input=True, supports_duration=False),
    "Cut": FunctionMetadata(supports_input=True, supports_duration=False),
    "OverlayInput1In": FunctionMetadata(supports_input=True, supports_duration=False),
    "OverlayInput2In": FunctionMetadata(supports_input=True, supports_duration=False),
    "AudioOn": FunctionMetadata(supports_input=True, supports_duration=False),
    "AudioOff": FunctionMetadata(supports_input=True, supports_duration=False),
    "MasterBusOn": FunctionMetadata(supports_input=True, supports_duration=False),
    "MasterBusOff": FunctionMetadata(supports_input=True, supports_duration=False),

    # Commands with Input and Duration
    "Fade": FunctionMetadata(supports_input=True, supports_duration=True),
}


def get_function_metadata(function: Union[VMixFunction, str]) -> FunctionMetadata:
    """
    Retrieve parameter support metadata for a vMix function name or enum.
    """
    if isinstance(function, VMixFunction):
        name = function.value
    else:
        name = str(function).strip()

    # Exact match
    if name in FUNCTION_METADATA:
        return FUNCTION_METADATA[name]

    # Case-insensitive match
    lower_name = name.lower()
    for key, meta in FUNCTION_METADATA.items():
        if key.lower() == lower_name:
            return meta

    # Known transitions support both Input and Duration
    transitions = {"fade", "zoom", "wipe", "slide", "fly", "crosszoom", "flyrotate", "cube", "cubezoom"}
    if lower_name in transitions:
        return FunctionMetadata(supports_input=True, supports_duration=True)

    # Default for custom commands: allow input target
    return FunctionMetadata(supports_input=True, supports_duration=False)


class VMixFunction(str, Enum):
    """
    Standard vMix API functions commonly used in live production automation.
    Supports both UPPER_SNAKE and ExactCase member access.
    """
    # Standard naming
    START_STREAMING = "StartStreaming"
    STOP_STREAMING = "StopStreaming"
    START_RECORDING = "StartRecording"
    STOP_RECORDING = "StopRecording"
    QUICK_PLAY = "QuickPlay"
    CUT = "Cut"
    FADE = "Fade"
    OVERLAY_INPUT_1_IN = "OverlayInput1In"
    OVERLAY_INPUT_1_OUT = "OverlayInput1Out"
    OVERLAY_INPUT_2_IN = "OverlayInput2In"
    OVERLAY_INPUT_2_OUT = "OverlayInput2Out"
    AUDIO_ON = "AudioOn"
    AUDIO_OFF = "AudioOff"
    MASTER_BUS_ON = "MasterBusOn"
    MASTER_BUS_OFF = "MasterBusOff"

    # Aliases for exact function names requested in specifications
    StartStreaming = "StartStreaming"
    StopStreaming = "StopStreaming"
    StartRecording = "StartRecording"
    StopRecording = "StopRecording"
    QuickPlay = "QuickPlay"
    Cut = "Cut"
    Fade = "Fade"
    OverlayInput1In = "OverlayInput1In"
    OverlayInput1Out = "OverlayInput1Out"
    OverlayInput2In = "OverlayInput2In"
    OverlayInput2Out = "OverlayInput2Out"
    AudioOn = "AudioOn"
    AudioOff = "AudioOff"
    MasterBusOn = "MasterBusOn"
    MasterBusOff = "MasterBusOff"

    def __str__(self) -> str:
        return self.value

    @property
    def supports_input(self) -> bool:
        """Indicates whether this function accepts an Input target."""
        return get_function_metadata(self).supports_input

    @property
    def supports_duration(self) -> bool:
        """Indicates whether this function accepts a Duration transition parameter."""
        return get_function_metadata(self).supports_duration


_TIME_REGEX = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")

# Virtual studio commands that map to specific vMix HTTP API function + extra query parameters
_VMIX_API_OVERRIDES: dict[str, Tuple[str, dict[str, str]]] = {
    "MasterBusOn": ("AudioBusOn", {"Value": "M"}),
    "MasterBusOff": ("AudioBusOff", {"Value": "M"}),
}


class VMixTask(BaseModel):
    """
    Represents an atomic vMix automation task scheduled for execution.
    """
    model_config = ConfigDict(
        use_enum_values=False,
        validate_assignment=True,
        arbitrary_types_allowed=True,
    )

    id: str = Field(
        default_factory=lambda: str(uuid4()),
        description="Unique task identifier (UUID4 format).",
    )
    trigger_time: str = Field(
        ...,
        description="Target execution time in 'HH:MM:SS' 24-hour broadcast format.",
    )
    function: Union[VMixFunction, str] = Field(
        ...,
        description="vMix API function to invoke (VMixFunction enum or custom function name).",
    )
    input_target: Optional[str] = Field(
        default=None,
        description="Input number, key GUID, or name targeted by the function.",
    )
    duration_ms: Optional[int] = Field(
        default=None,
        ge=0,
        description="Transition or action duration in milliseconds (e.g. for Fade).",
    )
    is_enabled: bool = Field(
        default=True,
        description="Flag indicating if the task is eligible for execution.",
    )
    status: TaskStatus = Field(
        default=TaskStatus.PENDING,
        description="Current lifecycle status of the task.",
    )
    error_message: Optional[str] = Field(
        default=None,
        description="Human-readable description of error if execution failed.",
    )

    @field_validator("trigger_time")
    @classmethod
    def validate_trigger_time(cls, value: str) -> str:
        if not isinstance(value, str) or not _TIME_REGEX.match(value.strip()):
            raise ValueError(
                f"trigger_time must be in valid 'HH:MM:SS' format (00:00:00 to 23:59:59), got: {value!r}"
            )
        return value.strip()

    @field_validator("function", mode="before")
    @classmethod
    def validate_function(cls, value: Any) -> Union[VMixFunction, str]:
        if isinstance(value, VMixFunction):
            return value
        if isinstance(value, str):
            trimmed = value.strip()
            # Match against known enum values or member names (case-insensitive)
            for member in VMixFunction:
                if trimmed.lower() == member.value.lower() or trimmed.lower() == member.name.lower():
                    return member
            # Return custom function string
            if trimmed:
                return trimmed
            raise ValueError("function string cannot be empty")
        raise ValueError(f"function must be a VMixFunction or str, got {type(value).__name__}")

    @field_validator("input_target", mode="before")
    @classmethod
    def validate_input_target(cls, value: Any) -> Optional[str]:
        if value is None:
            return None
        formatted = str(value).strip()
        return formatted if formatted else None

    @property
    def function_name(self) -> str:
        """
        Extract the string representation of the function suitable for vMix HTTP API queries.
        """
        if isinstance(self.function, VMixFunction):
            return self.function.value
        return str(self.function)

    @property
    def supports_input(self) -> bool:
        """Whether this task's function allows an Input parameter."""
        return get_function_metadata(self.function).supports_input

    @property
    def supports_duration(self) -> bool:
        """Whether this task's function allows a Duration parameter."""
        return get_function_metadata(self.function).supports_duration

    def to_api_params(self) -> dict[str, str]:
        """
        Build query parameter dictionary for vMix HTTP API call (?Function=...&Input=...&Duration=...).
        Filters out Input and Duration if they are not applicable to the function.
        Maps virtual studio functions (e.g. MasterBusOn/Off) to vMix API parameters.
        """
        api_function, extra_params = _VMIX_API_OVERRIDES.get(
            self.function_name, (self.function_name, {})
        )
        params: dict[str, str] = {"Function": api_function}
        meta = get_function_metadata(self.function)

        if meta.supports_input and self.input_target is not None:
            params["Input"] = str(self.input_target)
        if meta.supports_duration and self.duration_ms is not None:
            params["Duration"] = str(self.duration_ms)
        params.update(extra_params)

        return params


# ============================================================================
# Section 2: vMix Client
# ============================================================================

class VMixClient:
    """
    Robust HTTP client for communicating with vMix Live Production Software API.
    Designed for 24/7 broadcast environments with strict timeouts and error isolation.
    """

    def __init__(
        self,
        host: str = "http://127.0.0.1:8088",
        timeout: float = 1.0,
        session: Optional[requests.Session] = None,
    ) -> None:
        """
        Initialize the vMix API client.

        :param host: Base URL or address of vMix HTTP API (e.g. "http://127.0.0.1:8088").
        :param timeout: Hard timeout in seconds for all requests (strictly avoids blocking).
        :param session: Optional custom requests.Session (useful for dependency injection and tests).
        """
        self.host = self._normalize_host(host)
        self.timeout = float(timeout)
        self.api_url = f"{self.host}/api"

        self._session = session or requests.Session()
        self._owns_session = session is None

        logger.info(
            "Initialized VMixClient for target %s (endpoint: %s, timeout: %.2fs)",
            self.host,
            self.api_url,
            self.timeout,
        )

    @staticmethod
    def _normalize_host(host: str) -> str:
        """
        Normalize host string to ensure a valid HTTP/HTTPS scheme and no trailing slash.
        """
        host = host.strip()
        if not host.startswith(("http://", "https://")):
            host = f"http://{host}"
        parsed = urlparse(host)
        scheme = parsed.scheme or "http"
        netloc = parsed.netloc or parsed.path
        return f"{scheme}://{netloc}".rstrip("/")

    def test_connection(self) -> Tuple[bool, str]:
        """
        Perform a health check GET request to '{host}/api'.

        :return: (True, "OK") if response status is 200, otherwise (False, <error_message>).
        """
        logger.debug("Testing vMix connection at endpoint: %s (timeout: %.2fs)", self.api_url, self.timeout)
        try:
            response = self._session.get(self.api_url, timeout=self.timeout)
            if response.status_code == 200:
                logger.info("vMix connection health check succeeded (HTTP 200) for %s", self.host)
                return True, "OK"

            error_msg = f"vMix responded with HTTP {response.status_code}: {response.text.strip()}"
            logger.warning("vMix health check failed: %s", error_msg)
            return False, error_msg

        except Timeout as exc:
            error_msg = f"vMix connection timed out after {self.timeout:.2f}s: {exc}"
            logger.error("vMix health check timeout: %s", error_msg)
            return False, error_msg

        except ReqConnectionError as exc:
            error_msg = f"Failed to connect to vMix at {self.host}: {exc}"
            logger.error("vMix health check connection error: %s", error_msg)
            return False, error_msg

        except RequestException as exc:
            error_msg = f"vMix HTTP request error: {exc}"
            logger.error("vMix health check request exception: %s", error_msg)
            return False, error_msg

        except Exception as exc:  # Catch unexpected edge cases to avoid crashing callers
            error_msg = f"Unexpected error during connection test: {exc}"
            logger.exception("Unexpected exception during vMix health check: %s", error_msg)
            return False, error_msg

    def execute_task(self, task: VMixTask) -> Tuple[bool, str]:
        """
        Execute an automation task by sending query parameters to the vMix API:
        ?Function=<name>&Input=<input>&Duration=<ms>

        :param task: VMixTask instance containing function and execution parameters.
        :return: (success: bool, response_or_error: str).
        """
        if not task.is_enabled:
            msg = f"Task {task.id} ({task.function_name}) is disabled. Execution skipped."
            logger.info(msg)
            task.status = TaskStatus.SKIPPED
            return False, msg

        params = task.to_api_params()
        task.status = TaskStatus.RUNNING

        logger.info(
            "Executing task %s: Function=%s, Input=%s, Duration=%s",
            task.id,
            task.function_name,
            task.input_target,
            task.duration_ms,
        )
        logger.debug("Dispatching GET to %s with params: %s", self.api_url, params)

        try:
            response = self._session.get(self.api_url, params=params, timeout=self.timeout)
            logger.debug(
                "Task %s received HTTP %d from vMix: %s",
                task.id,
                response.status_code,
                response.text.strip(),
            )

            if response.status_code == 200:
                resp_text = response.text.strip() or "OK"
                task.status = TaskStatus.COMPLETED
                task.error_message = None
                logger.info("Task %s completed successfully: %s", task.id, resp_text)
                return True, resp_text

            error_msg = f"vMix returned HTTP {response.status_code}: {response.text.strip()}"
            task.status = TaskStatus.FAILED
            task.error_message = error_msg
            logger.error("Task %s execution failed: %s", task.id, error_msg)
            return False, error_msg

        except Timeout as exc:
            error_msg = f"Request timed out after {self.timeout:.2f}s: {exc}"
            task.status = TaskStatus.FAILED
            task.error_message = error_msg
            logger.error("Task %s failed due to timeout: %s", task.id, error_msg)
            return False, error_msg

        except ReqConnectionError as exc:
            error_msg = f"Connection failed to vMix at {self.host}: {exc}"
            task.status = TaskStatus.FAILED
            task.error_message = error_msg
            logger.error("Task %s failed due to connection error: %s", task.id, error_msg)
            return False, error_msg

        except RequestException as exc:
            error_msg = f"vMix request error: {exc}"
            task.status = TaskStatus.FAILED
            task.error_message = error_msg
            logger.error("Task %s failed due to request error: %s", task.id, error_msg)
            return False, error_msg

        except Exception as exc:
            error_msg = f"Unexpected error during task execution: {exc}"
            task.status = TaskStatus.FAILED
            task.error_message = error_msg
            logger.exception("Task %s encountered unexpected error: %s", task.id, error_msg)
            return False, error_msg

    def close(self) -> None:
        """Close the underlying HTTP session if owned by this client."""
        if self._owns_session and hasattr(self, "_session"):
            self._session.close()
            logger.debug("VMixClient session closed.")

    def __enter__(self) -> VMixClient:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def _check_vmix_http(ip: str, port: int, timeout: float) -> bool:
    """Verify whether a host serves the vMix XML API at /api/."""
    url = f"http://{ip}:{port}/api/"
    try:
        response = requests.get(url, timeout=timeout)
        return response.status_code == 200 and "<vmix>" in response.text.lower()
    except RequestException:
        return False


def _is_valid_lan_ipv4(ip: str) -> bool:
    """Return True if ip is a valid non-loopback, non-link-local IPv4 address."""
    try:
        addr = ipaddress.IPv4Address(ip)
    except ValueError:
        return False
    return not (addr.is_loopback or addr.is_link_local or addr.is_unspecified)


def _get_local_ips() -> list[str]:
    """Collect unique local non-loopback, non-link-local IPv4 addresses."""
    ips: list[str] = []
    seen: set[str] = set()

    def _add_ip(candidate: Optional[str]) -> None:
        if candidate and candidate not in seen and _is_valid_lan_ipv4(candidate):
            seen.add(candidate)
            ips.append(candidate)

    try:
        addr_infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
        for info in addr_infos:
            if len(info) >= 5 and info[4]:
                _add_ip(info[4][0])
    except OSError:
        pass

    udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        udp_sock.settimeout(0.3)
        udp_sock.connect(("8.8.8.8", 80))
        _add_ip(udp_sock.getsockname()[0])
    except OSError:
        pass
    finally:
        udp_sock.close()

    return ips


def _probe_vmix_host(ip: str, port: int, timeout: float) -> Optional[str]:
    """Check TCP port availability quickly before verifying vMix HTTP API."""
    tcp_timeout = min(0.3, float(timeout))
    tcp_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        tcp_sock.settimeout(tcp_timeout)
        tcp_sock.connect((ip, port))
    except OSError:
        return None
    finally:
        tcp_sock.close()

    if _check_vmix_http(ip, port, timeout):
        return ip
    return None


def discover_vmix_servers(port: int = 8088, timeout: float = 0.4) -> list[str]:
    """
    Discover active vMix HTTP API servers on local /24 LAN subnets, falling back to localhost.

    Collects all local non-loopback, non-link-local IPv4 addresses, scans hosts .1-.254
    across unique /24 subnets concurrently via TCP port probe followed by HTTP GET /api/
    verification. Returns sorted LAN IPs if any are found; otherwise checks 127.0.0.1 as fallback.

    :param port: vMix Web Controller port (default: 8088).
    :param timeout: HTTP request timeout in seconds (default: 0.4).
    :return: Sorted list of discovered IPv4 addresses.
    """
    logger.info("Starting vMix server discovery on port %d...", port)

    local_ips = _get_local_ips()
    subnets: list[ipaddress.IPv4Network] = []
    seen_subnets: set[ipaddress.IPv4Network] = set()
    for local_ip in local_ips:
        try:
            network = ipaddress.IPv4Network(f"{local_ip}/24", strict=False)
        except ValueError as exc:
            logger.warning("Invalid local IP '%s' for subnet calculation: %s", local_ip, exc)
            continue
        if network not in seen_subnets:
            seen_subnets.add(network)
            subnets.append(network)

    candidate_ips = [str(host) for network in subnets for host in network.hosts()]
    found_ips: list[str] = []

    if candidate_ips:
        with concurrent.futures.ThreadPoolExecutor(max_workers=80) as executor:
            futures = {
                executor.submit(_probe_vmix_host, ip, port, timeout): ip
                for ip in candidate_ips
            }
            for future in concurrent.futures.as_completed(futures):
                try:
                    result = future.result()
                    if result is not None:
                        found_ips.append(result)
                except Exception as exc:
                    logger.debug("Discovery probe failed for %s: %s", futures[future], exc)
    else:
        logger.warning("Could not determine any local LAN IP for vMix subnet discovery.")

    if found_ips:
        found_ips.sort(key=ipaddress.IPv4Address)
        logger.info("vMix server discovery complete. Found %d LAN server(s): %s", len(found_ips), found_ips)
        return found_ips

    if _check_vmix_http("127.0.0.1", port, timeout):
        logger.info("Discovered local vMix server fallback at 127.0.0.1:%d", port)
        return ["127.0.0.1"]

    logger.info("vMix server discovery complete. No servers found.")
    return []


# ============================================================================
# Section 3: Broadcast Scheduler
# ============================================================================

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


# ============================================================================
# Section 4: Config Manager
# ============================================================================

class ConfigManager:
    """
    Manages loading and saving broadcast automation presets to/from JSON files.
    Ensures safe atomic file writing and resets task lifecycle statuses upon load.
    """

    @staticmethod
    def save_preset(
        filepath: Union[str, Path],
        host: str,
        tasks: List[VMixTask],
    ) -> None:
        """
        Save the vMix host configuration and list of scheduled tasks to a JSON preset file.

        :param filepath: Target path for the preset file.
        :param host: vMix host URL (e.g. "http://127.0.0.1:8088").
        :param tasks: List of VMixTask objects to save.
        :raises OSError: If unable to write to the specified path.
        """
        target_path = Path(filepath).resolve()
        logger.info(
            "Saving broadcast preset with host '%s' and %d tasks to '%s'",
            host,
            len(tasks),
            target_path,
        )

        # Prepare JSON payload with human-readable indentation
        payload: Dict[str, Any] = {
            "version": "1.0",
            "host": host.strip(),
            "tasks": [task.model_dump(mode="json") for task in tasks],
        }

        # Ensure parent directory exists
        target_path.parent.mkdir(parents=True, exist_ok=True)

        # Atomic write to temporary file to prevent corrupted presets on write interrupts
        tmp_path = target_path.with_name(f"{target_path.name}.tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as file:
                json.dump(payload, file, ensure_ascii=False, indent=4)
                file.flush()
                os.fsync(file.fileno())

            # Atomic replace
            tmp_path.replace(target_path)
            logger.info("Successfully saved preset to '%s'", target_path)

        except Exception as exc:
            logger.exception("Failed to save preset to '%s': %s", target_path, exc)
            if tmp_path.exists():
                try:
                    tmp_path.unlink()
                except OSError:
                    pass
            raise

    @staticmethod
    def load_preset(
        filepath: Union[str, Path],
    ) -> Tuple[str, List[VMixTask]]:
        """
        Load a broadcast preset from a JSON file.
        Resets all task statuses to TaskStatus.PENDING and clears any previous error messages.

        :param filepath: Path to the preset JSON file.
        :return: Tuple of (host: str, tasks: list[VMixTask]).
        :raises FileNotFoundError: If the preset file does not exist.
        :raises ValueError: If the preset file format is invalid.
        """
        target_path = Path(filepath).resolve()
        logger.info("Loading broadcast preset from '%s'", target_path)

        if not target_path.is_file():
            error_msg = f"Preset file not found: {target_path}"
            logger.error(error_msg)
            raise FileNotFoundError(error_msg)

        try:
            with open(target_path, "r", encoding="utf-8") as file:
                data = json.load(file)
        except json.JSONDecodeError as exc:
            error_msg = f"Preset file contains invalid JSON: {target_path} (error: {exc})"
            logger.error(error_msg)
            raise ValueError(error_msg) from exc

        if not isinstance(data, dict):
            error_msg = f"Preset root must be a JSON object, got: {type(data).__name__}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        host = str(data.get("host", "http://127.0.0.1:8088")).strip()
        raw_tasks = data.get("tasks", [])

        if not isinstance(raw_tasks, list):
            error_msg = f"Expected 'tasks' field to be a list, got: {type(raw_tasks).__name__}"
            logger.error(error_msg)
            raise ValueError(error_msg)

        tasks: List[VMixTask] = []
        for index, item in enumerate(raw_tasks):
            try:
                task = VMixTask(**item)
                # Requirement: reset status to PENDING and clear previous error messages upon loading
                task.status = TaskStatus.PENDING
                task.error_message = None
                tasks.append(task)
            except Exception as exc:
                error_msg = f"Failed to parse task #{index} in preset: {exc}"
                logger.error(error_msg)
                raise ValueError(error_msg) from exc

        logger.info("Successfully loaded preset: host='%s', tasks_count=%d", host, len(tasks))
        return host, tasks


__all__ = [
    "TaskStatus",
    "FunctionMetadata",
    "FUNCTION_METADATA",
    "get_function_metadata",
    "VMixFunction",
    "VMixTask",
    "VMixClient",
    "discover_vmix_servers",
    "BroadcastScheduler",
    "ConfigManager",
]

