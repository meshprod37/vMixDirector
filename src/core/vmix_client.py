"""
High-reliability vMix HTTP API client for broadcast automation.
"""

from __future__ import annotations

import logging
from typing import Optional, Tuple
from urllib.parse import urlparse

import requests
from requests.exceptions import ConnectionError as ReqConnectionError
from requests.exceptions import RequestException, Timeout

from src.core.models import TaskStatus, VMixTask

logger = logging.getLogger(__name__)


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

