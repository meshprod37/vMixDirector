"""
Unit tests for vMix HTTP API client and data models using mocks and unittest.TestCase.
Compatible with both pytest and python -m unittest.
"""

import socket
import threading
from unittest.mock import MagicMock, patch
import unittest

from pydantic import ValidationError
import requests
from requests.exceptions import ConnectionError as ReqConnectionError, RequestException, Timeout

from src.engine import (
    FUNCTION_METADATA,
    FunctionMetadata,
    TaskStatus,
    VMixClient,
    VMixFunction,
    VMixTask,
    discover_vmix_servers,
    get_function_metadata,
)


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
            "AudioOn": "AudioOn",
            "AudioOff": "AudioOff",
            "MasterBusOn": "MasterBusOn",
            "MasterBusOff": "MasterBusOff",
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
            VMixFunction.AudioOn,
            VMixFunction.AudioOff,
            VMixFunction.MasterBusOn,
            VMixFunction.MasterBusOff,
        ]
        for cmd in input_only_commands:
            meta = get_function_metadata(cmd)
            self.assertTrue(meta.supports_input, f"{cmd} should support input")
            self.assertFalse(meta.supports_duration, f"{cmd} should not support duration")
            self.assertTrue(meta.requires_input, f"{cmd} should require input")
            self.assertFalse(meta.requires_duration, f"{cmd} should not require duration")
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

    def test_execute_task_audio_commands_params(self):
        """
        Verify URL/params generated by VMixClient for AudioOn, AudioOff,
        MasterBusOn (Function=AudioBusOn&Value=M), and MasterBusOff (Function=AudioBusOff&Value=M).
        """
        client = VMixClient(host="http://127.0.0.1:8088", timeout=1.0)
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "Function completed successfully"

        cases = [
            (
                VMixFunction.AudioOn,
                "1",
                500,
                {"Function": "AudioOn", "Input": "1"},
            ),
            (
                VMixFunction.AudioOff,
                "Mic 1",
                300,
                {"Function": "AudioOff", "Input": "Mic 1"},
            ),
            (
                VMixFunction.MasterBusOn,
                "2",
                400,
                {"Function": "AudioBusOn", "Input": "2", "Value": "M"},
            ),
            (
                VMixFunction.MasterBusOff,
                "Cam 3",
                600,
                {"Function": "AudioBusOff", "Input": "Cam 3", "Value": "M"},
            ),
        ]

        for func, input_target, duration_ms, expected_params in cases:
            with self.subTest(function=func.value):
                task = VMixTask(
                    trigger_time="12:00:00",
                    function=func,
                    input_target=input_target,
                    duration_ms=duration_ms,
                )
                with patch.object(client._session, "get", return_value=mock_resp) as mock_get:
                    success, _ = client.execute_task(task)
                    self.assertTrue(success)
                    mock_get.assert_called_once_with(
                        "http://127.0.0.1:8088/api",
                        params=expected_params,
                        timeout=1.0,
                    )


class TestVMixDiscovery(unittest.TestCase):
    """Test suite for discover_vmix_servers with mocked socket and HTTP requests."""

    @staticmethod
    def _addrinfo_entry(ip: str) -> tuple:
        return (socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", (ip, 0))

    def test_discover_lan_ip_takes_priority_over_localhost(self):
        """Real LAN IP (e.g. 192.168.90.220) takes priority even when 127.0.0.1 also responds."""
        probed_ips: list[str] = []
        probed_lock = threading.Lock()

        def fake_requests_get(url, timeout=0.4):
            resp = MagicMock()
            if url in ("http://127.0.0.1:8088/api/", "http://192.168.90.220:8088/api/"):
                resp.status_code = 200
                resp.text = "<vmix><version>27.0.0.0</version></vmix>"
                return resp
            raise ReqConnectionError("Connection refused")

        def fake_socket_factory(*args, **kwargs):
            sock = MagicMock()
            if len(args) >= 2 and args[1] == socket.SOCK_DGRAM:
                # Simulate VPN virtual adapter returned by UDP 8.8.8.8 route
                sock.getsockname.return_value = ("10.8.0.2", 54321)
                return sock

            def fake_connect(addr):
                ip, _port = addr
                with probed_lock:
                    probed_ips.append(ip)
                if ip == "192.168.90.220":
                    return None
                raise OSError("Timed out")

            sock.connect.side_effect = fake_connect
            return sock

        fake_addrinfo = [
            self._addrinfo_entry("127.0.0.1"),
            self._addrinfo_entry("169.254.12.34"),
            self._addrinfo_entry("192.168.90.15"),
        ]

        with patch("src.engine.socket.getaddrinfo", return_value=fake_addrinfo), \
             patch("src.engine.socket.socket", side_effect=fake_socket_factory), \
             patch("src.engine.requests.get", side_effect=fake_requests_get):
            servers = discover_vmix_servers(port=8088, timeout=0.4)

        self.assertEqual(servers, ["192.168.90.220"])
        self.assertNotIn("127.0.0.1", servers)
        # Loopback and link-local subnets must be filtered out
        self.assertFalse(any(ip.startswith("127.") for ip in probed_ips))
        self.assertFalse(any(ip.startswith("169.254.") for ip in probed_ips))
        # Both real LAN subnet (from getaddrinfo) and VPN subnet (from UDP) were scanned
        self.assertIn("192.168.90.220", probed_ips)
        self.assertIn("10.8.0.1", probed_ips)

    def test_discover_lan_vmix_servers_sorted_and_deduplicated(self):
        """Scan unique /24 subnets and return numerically sorted vMix LAN IPs."""
        probed_ips: list[str] = []
        probed_lock = threading.Lock()

        def fake_requests_get(url, timeout=0.4):
            resp = MagicMock()
            if url in (
                "http://192.168.1.50:8088/api/",
                "http://192.168.1.12:8088/api/",
                "http://192.168.90.220:8088/api/",
            ):
                resp.status_code = 200
                resp.text = "<vmix><edition>Pro</edition></vmix>"
                return resp
            if url == "http://192.168.1.20:8088/api/":
                # Open port 8088, but not a vMix instance
                resp.status_code = 200
                resp.text = "<html>Not vMix</html>"
                return resp
            raise ReqConnectionError("Connection refused")

        def fake_socket_factory(*args, **kwargs):
            sock = MagicMock()
            if len(args) >= 2 and args[1] == socket.SOCK_DGRAM:
                sock.getsockname.return_value = ("192.168.1.10", 54321)
                return sock

            def fake_connect(addr):
                ip, _port = addr
                with probed_lock:
                    probed_ips.append(ip)
                if ip in ("192.168.1.50", "192.168.1.12", "192.168.1.20", "192.168.90.220"):
                    return None
                raise OSError("Timed out")

            sock.connect.side_effect = fake_connect
            return sock

        fake_addrinfo = [
            self._addrinfo_entry("192.168.1.10"),
            self._addrinfo_entry("192.168.1.11"),  # Same /24 subnet; must not duplicate scan
            self._addrinfo_entry("192.168.90.5"),
        ]

        with patch("src.engine.socket.getaddrinfo", return_value=fake_addrinfo), \
             patch("src.engine.socket.socket", side_effect=fake_socket_factory), \
             patch("src.engine.requests.get", side_effect=fake_requests_get):
            servers = discover_vmix_servers(port=8088, timeout=0.4)

        self.assertEqual(servers, ["192.168.1.12", "192.168.1.50", "192.168.90.220"])
        self.assertEqual(len(probed_ips), len(set(probed_ips)))
        self.assertEqual(len(probed_ips), 254 * 2)

    def test_discover_fallback_to_localhost_when_lan_empty(self):
        """When LAN scan finds nothing, fall back to 127.0.0.1 and return it if vMix responds."""
        def fake_requests_get(url, timeout=0.4):
            resp = MagicMock()
            if url == "http://127.0.0.1:8088/api/":
                resp.status_code = 200
                resp.text = "<vmix><version>27.0.0.0</version></vmix>"
                return resp
            raise ReqConnectionError("Connection refused")

        def fake_socket_factory(*args, **kwargs):
            sock = MagicMock()
            if len(args) >= 2 and args[1] == socket.SOCK_DGRAM:
                sock.getsockname.return_value = ("192.168.90.10", 54321)
                return sock
            sock.connect.side_effect = OSError("Timed out")
            return sock

        with patch("src.engine.socket.getaddrinfo", return_value=[self._addrinfo_entry("192.168.90.10")]), \
             patch("src.engine.socket.socket", side_effect=fake_socket_factory), \
             patch("src.engine.requests.get", side_effect=fake_requests_get) as mock_get:
            servers = discover_vmix_servers(port=8088, timeout=0.4)

        self.assertEqual(servers, ["127.0.0.1"])
        mock_get.assert_called_once_with("http://127.0.0.1:8088/api/", timeout=0.4)

    def test_discover_fallback_to_localhost_when_no_lan_interfaces(self):
        """When no valid LAN interfaces are detected, still fall back to 127.0.0.1."""
        mock_resp = MagicMock()
        mock_resp.status_code = 200
        mock_resp.text = "<vmix><version>27.0.0.0</version></vmix>"

        def fake_socket_factory(*args, **kwargs):
            sock = MagicMock()
            sock.connect.side_effect = OSError("Network unreachable")
            return sock

        fake_addrinfo = [
            self._addrinfo_entry("127.0.0.1"),
            self._addrinfo_entry("169.254.5.10"),
        ]

        with patch("src.engine.socket.getaddrinfo", return_value=fake_addrinfo), \
             patch("src.engine.socket.socket", side_effect=fake_socket_factory), \
             patch("src.engine.requests.get", return_value=mock_resp) as mock_get:
            servers = discover_vmix_servers(port=8088, timeout=0.4)

        self.assertEqual(servers, ["127.0.0.1"])
        mock_get.assert_called_once_with("http://127.0.0.1:8088/api/", timeout=0.4)

    def test_discover_no_vmix_found_returns_empty_list(self):
        """When neither LAN hosts nor 127.0.0.1 respond, return an empty list."""
        def fake_socket_factory(*args, **kwargs):
            sock = MagicMock()
            if len(args) >= 2 and args[1] == socket.SOCK_DGRAM:
                sock.connect.side_effect = OSError("Network unreachable")
                return sock
            sock.connect.side_effect = OSError("Connection refused")
            return sock

        with patch("src.engine.socket.getaddrinfo", return_value=[self._addrinfo_entry("10.0.0.5")]), \
             patch("src.engine.socket.socket", side_effect=fake_socket_factory), \
             patch("src.engine.requests.get", side_effect=ReqConnectionError("Refused")):
            servers = discover_vmix_servers(port=8099, timeout=0.2)

        self.assertEqual(servers, [])


if __name__ == "__main__":
    unittest.main()
