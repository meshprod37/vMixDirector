"""
Unit tests for vMix HTTP API client and data models using mocks and unittest.TestCase.
Compatible with both pytest and python -m unittest.
"""

from unittest.mock import MagicMock, patch
import unittest

from pydantic import ValidationError
import requests
from requests.exceptions import ConnectionError as ReqConnectionError, RequestException, Timeout

from src.core.models import (
    FUNCTION_METADATA,
    FunctionMetadata,
    TaskStatus,
    VMixFunction,
    VMixTask,
    get_function_metadata,
)
from src.core.vmix_client import VMixClient


class TestVMixModels(unittest.TestCase):
    """Test suite for Pydantic models, metadata, and Enums."""

    def test_task_status_enum_values(self):
        """Verify all required TaskStatus enum members and values."""
        self.assertEqual(TaskStatus.PENDING, "PENDING")
        self.assertEqual(TaskStatus.RUNNING, "RUNNING")
        self.assertEqual(TaskStatus.COMPLETED, "COMPLETED")
        self.assertEqual(TaskStatus.FAILED, "FAILED")
        self.assertEqual(TaskStatus.SKIPPED, "SKIPPED")

    def test_vmix_function_enum_values(self):
        """Verify all standard VMixFunction enum members and string representations."""
        expected_functions = {
            "StartStreaming": "StartStreaming",
            "StopStreaming": "StopStreaming",
            "StartRecording": "StartRecording",
            "StopRecording": "StopRecording",
            "QuickPlay": "QuickPlay",
            "Cut": "Cut",
            "Fade": "Fade",
            "OverlayInput1In": "OverlayInput1In",
            "OverlayInput1Out": "OverlayInput1Out",
            "OverlayInput2In": "OverlayInput2In",
            "OverlayInput2Out": "OverlayInput2Out",
        }
        for attr, val in expected_functions.items():
            self.assertEqual(getattr(VMixFunction, attr).value, val)
            self.assertEqual(getattr(VMixFunction, attr), val)

    def test_function_metadata_support_rules(self):
        """
        Verify metadata rules:
        - Global commands: no Input, no Duration
        - Input-only commands: Input, no Duration
        - Transition commands: Input and Duration
        """
        global_commands = [
            VMixFunction.StartRecording,
            VMixFunction.StopRecording,
            VMixFunction.StartStreaming,
            VMixFunction.StopStreaming,
            VMixFunction.OverlayInput1Out,
            VMixFunction.OverlayInput2Out,
        ]
        for cmd in global_commands:
            meta = get_function_metadata(cmd)
            self.assertFalse(meta.supports_input, f"{cmd} should not support input")
            self.assertFalse(meta.supports_duration, f"{cmd} should not support duration")
            self.assertFalse(cmd.supports_input)
            self.assertFalse(cmd.supports_duration)

        input_only_commands = [
            VMixFunction.QuickPlay,
            VMixFunction.Cut,
            VMixFunction.OverlayInput1In,
            VMixFunction.OverlayInput2In,
        ]
        for cmd in input_only_commands:
            meta = get_function_metadata(cmd)
            self.assertTrue(meta.supports_input, f"{cmd} should support input")
            self.assertFalse(meta.supports_duration, f"{cmd} should not support duration")
            self.assertTrue(cmd.supports_input)
            self.assertFalse(cmd.supports_duration)

        # Transition commands
        fade_meta = get_function_metadata(VMixFunction.Fade)
        self.assertTrue(fade_meta.supports_input)
        self.assertTrue(fade_meta.supports_duration)
        self.assertTrue(VMixFunction.Fade.supports_input)
        self.assertTrue(VMixFunction.Fade.supports_duration)

    def test_to_api_params_filters_unsupported_fields(self):
        """
        Verify that to_api_params() omits Input and Duration for commands
        that do not accept them, even if values are present on the model.
        """
        # StartStreaming should ignore input_target and duration_ms
        task_stream = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.StartStreaming,
            input_target="1",
            duration_ms=500,
        )
        self.assertEqual(task_stream.to_api_params(), {"Function": "StartStreaming"})

        # StopRecording should ignore input_target
        task_rec = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.StopRecording,
            input_target="Cam 2",
        )
        self.assertEqual(task_rec.to_api_params(), {"Function": "StopRecording"})

        # Cut should include Input, but ignore Duration
        task_cut = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Cut,
            input_target="2",
            duration_ms=800,
        )
        self.assertEqual(task_cut.to_api_params(), {"Function": "Cut", "Input": "2"})

        # Fade should include both Input and Duration
        task_fade = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Fade,
            input_target="3",
            duration_ms=1000,
        )
        self.assertEqual(
            task_fade.to_api_params(),
            {"Function": "Fade", "Input": "3", "Duration": "1000"},
        )

    def test_task_creation_defaults(self):
        """Verify default values of VMixTask (uuid, status, is_enabled)."""
        task = VMixTask(trigger_time="14:00:00", function=VMixFunction.Cut)

        self.assertEqual(len(task.id), 36)  # Standard UUID4 length
        self.assertEqual(task.trigger_time, "14:00:00")
        self.assertEqual(task.function, VMixFunction.Cut)
        self.assertEqual(task.function_name, "Cut")
        self.assertIsNone(task.input_target)
        self.assertIsNone(task.duration_ms)
        self.assertTrue(task.is_enabled)
        self.assertEqual(task.status, TaskStatus.PENDING)
        self.assertIsNone(task.error_message)

    def test_task_custom_function_string(self):
        """Verify task allows arbitrary custom function strings for vMix extensions."""
        custom_fn = "ScriptStart"
        task = VMixTask(
            trigger_time="15:30:00",
            function=custom_fn,
            input_target="MyCustomScript",
        )
        self.assertEqual(task.function, "ScriptStart")
        self.assertEqual(task.function_name, "ScriptStart")
        self.assertEqual(task.input_target, "MyCustomScript")

    def test_task_trigger_time_validation(self):
        """Verify trigger_time accepts valid HH:MM:SS and rejects malformed values."""
        valid_task = VMixTask(trigger_time="23:59:59", function=VMixFunction.Fade)
        self.assertEqual(valid_task.trigger_time, "23:59:59")

        invalid_times = ["24:00:00", "12:60:00", "12:00:60", "12:00", "12", "invalid", ""]
        for bad_time in invalid_times:
            with self.assertRaises(ValidationError):
                VMixTask(trigger_time=bad_time, function=VMixFunction.Cut)

    def test_task_negative_duration_validation(self):
        """Verify negative duration_ms is rejected by Pydantic."""
        with self.assertRaises(ValidationError):
            VMixTask(trigger_time="10:00:00", function=VMixFunction.Fade, duration_ms=-100)


class TestVMixClient(unittest.TestCase):
    """Test suite for VMixClient request building, timeout, and error handling."""

    def test_execute_task_url_and_params_minimal(self):
        """Verify correct URL and minimal query parameters (?Function=Cut)."""
        client = VMixClient(host="http://192.168.1.100:8088", timeout=2.0)
        task = VMixTask(trigger_time="12:00:00", function=VMixFunction.Cut)

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Function completed successfully"

        with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
            success, response_or_err = client.execute_task(task)

            self.assertTrue(success)
            self.assertEqual(response_or_err, "Function completed successfully")
            self.assertEqual(task.status, TaskStatus.COMPLETED)

            mock_get.assert_called_once_with(
                "http://192.168.1.100:8088/api",
                params={"Function": "Cut"},
                timeout=2.0,
            )

    def test_execute_task_url_and_params_full(self):
        """Verify correct URL and full query parameters (?Function=Fade&Input=3&Duration=1500)."""
        client = VMixClient(host="http://127.0.0.1:8088", timeout=1.5)
        task = VMixTask(
            trigger_time="12:00:00",
            function=VMixFunction.Fade,
            input_target="3",
            duration_ms=1500,
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Function completed successfully"

        with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
            success, response_or_err = client.execute_task(task)

            self.assertTrue(success)
            self.assertEqual(response_or_err, "Function completed successfully")
            self.assertEqual(task.status, TaskStatus.COMPLETED)

            mock_get.assert_called_once_with(
                "http://127.0.0.1:8088/api",
                params={"Function": "Fade", "Input": "3", "Duration": "1500"},
                timeout=1.5,
            )

    def test_execute_task_with_custom_function_string(self):
        """Verify query parameter assembly with a custom string function."""
        client = VMixClient(host="127.0.0.1:8088")  # Scheme should be auto-prepended
        self.assertEqual(client.host, "http://127.0.0.1:8088")

        task = VMixTask(
            trigger_time="12:00:00",
            function="SetText",
            input_target="TitleLowerThird.xaml",
        )

        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Function completed successfully"

        with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
            success, _ = client.execute_task(task)

            self.assertTrue(success)
            mock_get.assert_called_once_with(
                "http://127.0.0.1:8088/api",
                params={"Function": "SetText", "Input": "TitleLowerThird.xaml"},
                timeout=1.0,
            )

    def test_test_connection_success(self):
        """Verify test_connection returns (True, 'OK') on HTTP 200."""
        client = VMixClient()
        mock_resp = MagicMock()
        mock_resp.status_code = 200

        with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
            success, msg = client.test_connection()
            self.assertTrue(success)
            self.assertEqual(msg, "OK")
            mock_get.assert_called_once_with("http://127.0.0.1:8088/api", timeout=1.0)

    def test_test_connection_non_200(self):
        """Verify test_connection returns (False, error) on HTTP 500 without crashing."""
        client = VMixClient()
        mock_resp = MagicMock()
        mock_resp.status_code = 500
        mock_resp.text = "Internal Server Error"

        with patch.object(client._session, "get", return_value=mock_resp):
            success, msg = client.test_connection()
            self.assertFalse(success)
            self.assertIn("HTTP 500", msg)

    def test_test_connection_timeout(self):
        """Verify test_connection handles Timeout without raising an unhandled exception."""
        client = VMixClient(timeout=0.5)

        with patch.object(client._session, "get", side_effect=Timeout("Read timed out")):
            success, msg = client.test_connection()
            self.assertFalse(success)
            self.assertIn("timed out", msg.lower())

    def test_test_connection_connection_error(self):
        """Verify test_connection handles ConnectionError without raising an unhandled exception."""
        client = VMixClient()

        with patch.object(client._session, "get", side_effect=ReqConnectionError("Connection refused")):
            success, msg = client.test_connection()
            self.assertFalse(success)
            self.assertTrue("Failed to connect" in msg or "Connection refused" in msg)

    def test_execute_task_timeout_handling(self):
        """
        Verify execute_task catches Timeout:
        - Does NOT raise an unhandled exception.
        - Returns success=False.
        - Sets task status to FAILED and updates error_message.
        """
        client = VMixClient(timeout=1.0)
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.StartStreaming)

        with patch.object(client._session, "get", side_effect=Timeout("Socket timeout")):
            success, error_msg = client.execute_task(task)

            self.assertFalse(success)
            self.assertIn("timed out", error_msg.lower())
            self.assertEqual(task.status, TaskStatus.FAILED)
            self.assertEqual(task.error_message, error_msg)

    def test_execute_task_connection_error_handling(self):
        """
        Verify execute_task catches ConnectionError:
        - Does NOT raise an unhandled exception.
        - Returns success=False.
        - Sets task status to FAILED and updates error_message.
        """
        client = VMixClient(timeout=1.0)
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.StopStreaming)

        with patch.object(client._session, "get", side_effect=ReqConnectionError("Connection reset by peer")):
            success, error_msg = client.execute_task(task)

            self.assertFalse(success)
            self.assertIn("Connection failed", error_msg)
            self.assertEqual(task.status, TaskStatus.FAILED)
            self.assertEqual(task.error_message, error_msg)

    def test_execute_task_request_exception_handling(self):
        """Verify execute_task catches generic RequestException and handles it cleanly."""
        client = VMixClient()
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)

        with patch.object(client._session, "get", side_effect=RequestException("Bad request")):
            success, error_msg = client.execute_task(task)

            self.assertFalse(success)
            self.assertIn("vMix request error", error_msg)
            self.assertEqual(task.status, TaskStatus.FAILED)
            self.assertEqual(task.error_message, error_msg)

    def test_execute_task_http_error_response(self):
        """Verify non-200 HTTP response marks task as FAILED and returns success=False."""
        client = VMixClient()
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.Fade)

        mock_resp = MagicMock()
        mock_resp.status_code = 404
        mock_resp.text = "Function not found"

        with patch.object(client._session, "get", return_value=mock_resp):
            success, error_msg = client.execute_task(task)

            self.assertFalse(success)
            self.assertIn("HTTP 404", error_msg)
            self.assertEqual(task.status, TaskStatus.FAILED)
            self.assertEqual(task.error_message, error_msg)

    def test_execute_task_disabled_skip(self):
        """Verify disabled task is skipped without issuing any network request."""
        client = VMixClient()
        task = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Fade,
            is_enabled=False,
        )

        with patch.object(client._session, "get") as mock_get:
            success, msg = client.execute_task(task)

            self.assertFalse(success)
            self.assertIn("disabled", msg.lower())
            self.assertEqual(task.status, TaskStatus.SKIPPED)
            mock_get.assert_not_called()

    def test_client_context_manager(self):
        """Verify VMixClient works as a context manager and closes its session."""
        with patch.object(requests.Session, "close") as mock_close:
            with VMixClient() as client:
                self.assertEqual(client.host, "http://127.0.0.1:8088")
            mock_close.assert_called_once()


if __name__ == "__main__":
    unittest.main()
