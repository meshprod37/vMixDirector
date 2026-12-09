"""
Unit tests for PyQt6 GUI components (MainWindow, StatusBadge, LogViewer, BroadcastTimeEdit, ClickComboBox).
Uses offscreen Qt platform for automated execution.
"""

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import unittest
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QSpinBox,
)

from src.engine import (
    BroadcastScheduler,
    TaskStatus,
    VMixClient,
    VMixFunction,
    VMixTask,
)
from src.ui import (
    BroadcastTimeEdit,
    ClickComboBox,
    ConnectionStatusIndicator,
    DragHandleWidget,
    MainWindow,
    StatusBadge,
    VMixDiscoveryWorker,
)


class TestMainWindowGUI(unittest.TestCase):
    """Test suite for MainWindow UI controls, table interactions, and thread safety."""

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.mock_client = MagicMock(spec=VMixClient)
        self.mock_client.host = "http://127.0.0.1:8088"
        self.mock_client._normalize_host.side_effect = lambda h: f"http://{h.strip().lstrip('http://').rstrip('/')}"

        self.mock_scheduler = MagicMock(spec=BroadcastScheduler)
        self.mock_scheduler.is_running.return_value = False

        self.window = MainWindow(
            vmix_client=self.mock_client,
            scheduler=self.mock_scheduler,
        )

    def tearDown(self):
        self.window.close()

    def test_window_components_initialized(self):
        """Verify all essential UI elements exist on MainWindow."""
        self.assertEqual(self.window.host_input.text(), "http://127.0.0.1:8088")
        self.assertIsNotNone(self.window.btn_auto_ip)
        self.assertEqual(self.window.btn_auto_ip.text(), "Auto IP")
        self.assertTrue(self.window.btn_auto_ip.isEnabled())
        self.assertIsNotNone(self.window.btn_test_connect)
        self.assertIsNotNone(self.window.connection_indicator)
        self.assertIsNotNone(self.window.clock_label)
        self.assertIsNotNone(self.window.btn_arm)
        self.assertIsNotNone(self.window.btn_disarm)
        self.assertIsNotNone(self.window.btn_reset_statuses)
        self.assertIsNotNone(self.window.btn_save_preset)
        self.assertIsNotNone(self.window.btn_load_preset)
        self.assertIsNotNone(self.window.table)
        self.assertIsNotNone(self.window.log_viewer)

        # Initial ARM state
        self.assertTrue(self.window.btn_arm.isEnabled())
        self.assertFalse(self.window.btn_disarm.isEnabled())

    def test_add_and_remove_task_to_table(self):
        """Verify adding and removing task rows from the QTableWidget with custom widgets."""
        task = VMixTask(
            trigger_time="11:30:00",
            function=VMixFunction.Fade,
            input_target="Cam1",
            duration_ms=800,
            is_enabled=True,
            status=TaskStatus.PENDING,
        )

        row = self.window.add_task_to_table(task)
        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertEqual(row, 0)

        # Verify cell widgets
        drag_widget = self.window.table.cellWidget(0, MainWindow.COL_DRAG)
        self.assertIsInstance(drag_widget, DragHandleWidget)

        cb_container = self.window.table.cellWidget(0, MainWindow.COL_ON)
        cb = cb_container.findChild(QCheckBox)
        self.assertTrue(cb.isChecked())

        time_widget = self.window.table.cellWidget(0, MainWindow.COL_TIME)
        self.assertIsInstance(time_widget, BroadcastTimeEdit)
        self.assertEqual(time_widget.get_time(), "11:30:00")

        func_widget = self.window.table.cellWidget(0, MainWindow.COL_FUNC)
        self.assertIsInstance(func_widget, ClickComboBox)
        self.assertFalse(func_widget.isEditable())
        self.assertEqual(func_widget.currentText(), "Fade")

        input_widget = self.window.table.cellWidget(0, MainWindow.COL_INPUT)
        self.assertIsInstance(input_widget, QLineEdit)
        self.assertEqual(input_widget.text(), "Cam1")

        duration_widget = self.window.table.cellWidget(0, MainWindow.COL_DURATION)
        self.assertIsInstance(duration_widget, QSpinBox)
        self.assertEqual(duration_widget.value(), 800)

        badge_widget = self.window.table.cellWidget(0, MainWindow.COL_STATUS)
        self.assertIsInstance(badge_widget, StatusBadge)

        # Select row and remove
        self.window.table.selectRow(0)
        self.window._on_remove_trigger_clicked()
        self.assertEqual(self.window.table.rowCount(), 0)

    def test_cell_modifications_update_underlying_task(self):
        """Verify UI edits in cells update the corresponding VMixTask instance."""
        task = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Cut,
            input_target="1",
        )
        self.window.add_task_to_table(task)

        # Change time via BroadcastTimeEdit
        time_widget: BroadcastTimeEdit = self.window.table.cellWidget(0, MainWindow.COL_TIME)
        time_widget.set_time("14:15:30")
        time_widget.editingFinished.emit()
        self.assertEqual(task.trigger_time, "14:15:30")

        # Change function
        func_widget: ClickComboBox = self.window.table.cellWidget(0, MainWindow.COL_FUNCTION)
        func_widget.setCurrentText("Fade")
        self.assertEqual(task.function_name, "Fade")

        # Change input
        input_widget: QLineEdit = self.window.table.cellWidget(0, MainWindow.COL_INPUT)
        input_widget.setText("Camera 4")
        self.assertEqual(task.input_target, "Camera 4")

        # Change duration
        duration_widget: QSpinBox = self.window.table.cellWidget(0, MainWindow.COL_DURATION)
        duration_widget.setValue(1200)
        self.assertEqual(task.duration_ms, 1200)

        # Toggle enabled checkbox
        cb_container = self.window.table.cellWidget(0, MainWindow.COL_ON)
        cb = cb_container.findChild(QCheckBox)
        cb.setChecked(False)
        self.assertFalse(task.is_enabled)

    def test_broadcast_time_edit_direct_typing_and_validation(self):
        """
        Verify free typing of 6 digits into BroadcastTimeEdit (e.g. 193000 -> 19:30:00)
        and validation with error highlighting for invalid hours/minutes/seconds.
        """
        time_widget = BroadcastTimeEdit("00:00:00")
        self.assertEqual(time_widget.get_time(), "00:00:00")

        # Select all and type 6 digits without typing colons manually
        time_widget.selectAll()
        QTest.keyClicks(time_widget, "193000")
        time_widget.editingFinished.emit()

        self.assertEqual(time_widget.get_time(), "19:30:00")
        self.assertTrue(time_widget.is_valid())
        self.assertEqual(time_widget.styleSheet(), "")

        # Test invalid hour 25:00:00 -> error style applied
        time_widget.selectAll()
        QTest.keyClicks(time_widget, "250000")
        time_widget.editingFinished.emit()

        self.assertFalse(time_widget.is_valid())
        self.assertIn("#FF1744", time_widget.styleSheet())
        self.assertIn("Invalid time", time_widget.toolTip())

        # Test revert_to_last_valid restores 19:30:00
        time_widget.revert_to_last_valid()
        self.assertEqual(time_widget.get_time(), "19:30:00")
        self.assertTrue(time_widget.is_valid())
        self.assertEqual(time_widget.styleSheet(), "")

    def test_smart_input_and_duration_field_locking(self):
        """
        Verify automatic field locking/dimming according to vMix function metadata:
        - StartStreaming: neither Input nor Duration supported (both disabled & cleared)
        - Cut: Input supported, Duration not supported (Duration disabled & 0)
        - Fade: both Input and Duration supported (both enabled)
        """
        task_stream = VMixTask(trigger_time="10:00:00", function=VMixFunction.StartStreaming)
        task_cut = VMixTask(trigger_time="10:05:00", function=VMixFunction.Cut)
        task_fade = VMixTask(trigger_time="10:10:00", function=VMixFunction.Fade)

        row_stream = self.window.add_task_to_table(task_stream)
        row_cut = self.window.add_task_to_table(task_cut)
        row_fade = self.window.add_task_to_table(task_fade)

        # 1. StartStreaming (row_stream)
        stream_input = self.window.table.cellWidget(row_stream, MainWindow.COL_INPUT)
        stream_dur = self.window.table.cellWidget(row_stream, MainWindow.COL_DURATION)
        self.assertFalse(stream_input.isEnabled())
        self.assertFalse(stream_dur.isEnabled())
        self.assertEqual(stream_input.placeholderText(), "N/A")
        self.assertEqual(stream_dur.value(), 0)

        # 2. Cut (row_cut)
        cut_input = self.window.table.cellWidget(row_cut, MainWindow.COL_INPUT)
        cut_dur = self.window.table.cellWidget(row_cut, MainWindow.COL_DURATION)
        self.assertTrue(cut_input.isEnabled())
        self.assertFalse(cut_dur.isEnabled())
        self.assertEqual(cut_dur.value(), 0)

        # 3. Fade (row_fade)
        fade_input = self.window.table.cellWidget(row_fade, MainWindow.COL_INPUT)
        fade_dur = self.window.table.cellWidget(row_fade, MainWindow.COL_DURATION)
        self.assertTrue(fade_input.isEnabled())
        self.assertTrue(fade_dur.isEnabled())

        # 4. Dynamically change Fade row to StopRecording -> both should become disabled
        fade_combo = self.window.table.cellWidget(row_fade, MainWindow.COL_FUNCTION)
        fade_combo.setCurrentText("StopRecording")
        self.assertFalse(fade_input.isEnabled())
        self.assertFalse(fade_dur.isEnabled())

        # 5. Change back to Fade -> both should re-enable
        fade_combo.setCurrentText("Fade")
        self.assertTrue(fade_input.isEnabled())
        self.assertTrue(fade_dur.isEnabled())

    def test_click_combo_box_properties(self):
        """Verify ClickComboBox is non-editable and opens on click."""
        combo = ClickComboBox()
        self.assertFalse(combo.isEditable())
        combo.addItems(["Cut", "Fade"])
        self.assertEqual(combo.count(), 2)

    def test_arm_requires_active_tasks(self):
        """Verify ARM does not start scheduler if active_count == 0, and logs warning."""
        # 1. Empty table
        with patch.object(QMessageBox, "warning") as mock_warn:
            self.window._on_arm_clicked()
            mock_warn.assert_called_once()
            self.mock_scheduler.start.assert_not_called()

        # 2. Table with only disabled task
        t_disabled = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut, is_enabled=False)
        self.window.add_task_to_table(t_disabled)

        with patch.object(QMessageBox, "warning") as mock_warn:
            self.window._on_arm_clicked()
            mock_warn.assert_called_once()
            self.mock_scheduler.start.assert_not_called()

        # 3. Add an enabled task -> ARM succeeds
        t_enabled = VMixTask(trigger_time="10:05:00", function=VMixFunction.Fade, is_enabled=True)
        self.window.add_task_to_table(t_enabled)

        self.window._on_arm_clicked()
        self.mock_scheduler.start.assert_called_once()
        self.assertTrue(self.window.btn_disarm.isEnabled())

    def test_manual_disarm_prompts_and_resets_status_on_yes(self):
        """Verify manual DISARM shows confirmation dialog and resets statuses on Yes."""
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut, status=TaskStatus.COMPLETED)
        self.window.add_task_to_table(task)
        badge: StatusBadge = self.window.table.cellWidget(0, MainWindow.COL_STATUS)
        badge.set_status(TaskStatus.COMPLETED)

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes) as mock_q:
            self.window._on_disarm_clicked()

            mock_q.assert_called_once()
            self.mock_scheduler.stop.assert_called_once()
            self.mock_scheduler.reset_statuses.assert_called_once()
            self.assertEqual(task.status, TaskStatus.PENDING)
            self.assertEqual(badge._label.text(), "PENDING")

    def test_manual_disarm_retains_status_on_no(self):
        """Verify manual DISARM leaves statuses intact when user clicks No."""
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut, status=TaskStatus.COMPLETED)
        self.window.add_task_to_table(task)
        badge: StatusBadge = self.window.table.cellWidget(0, MainWindow.COL_STATUS)
        badge.set_status(TaskStatus.COMPLETED)

        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.No) as mock_q:
            self.window._on_disarm_clicked()

            mock_q.assert_called_once()
            self.mock_scheduler.stop.assert_called_once()
            self.mock_scheduler.reset_statuses.assert_not_called()
            self.assertEqual(task.status, TaskStatus.COMPLETED)
            self.assertEqual(badge._label.text(), "COMPLETED")

    def test_auto_disarm_does_not_prompt_reset_dialog(self):
        """Verify auto-disarm when schedule finishes disarms UI without showing dialog."""
        self.window._is_armed = True
        self.window.btn_arm.setEnabled(False)
        self.window.btn_disarm.setEnabled(True)

        with patch.object(QMessageBox, "question") as mock_q:
            self.window._on_schedule_finished_slot()

            # Dialog must NOT have been called
            mock_q.assert_not_called()
            self.assertFalse(self.window._is_armed)
            self.assertTrue(self.window.btn_arm.isEnabled())
            self.assertFalse(self.window.btn_disarm.isEnabled())

    def test_thread_safe_task_status_signal_update(self):
        """Verify emitting task_updated_signal safely updates the StatusBadge in the table."""
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        self.window.add_task_to_table(task)

        badge: StatusBadge = self.window.table.cellWidget(0, MainWindow.COL_STATUS)
        self.assertEqual(badge._label.text(), "PENDING")

        # Simulate update from background thread to RUNNING
        task.status = TaskStatus.RUNNING
        self.window.task_updated_signal.emit(task)
        QApplication.processEvents()

        self.assertEqual(badge._label.text(), "RUNNING")

        # Simulate update to COMPLETED
        task.status = TaskStatus.COMPLETED
        self.window.task_updated_signal.emit(task)
        QApplication.processEvents()

        self.assertEqual(badge._label.text(), "COMPLETED")

        # Simulate update to FAILED
        task.status = TaskStatus.FAILED
        task.error_message = "Connection timeout"
        self.window.task_updated_signal.emit(task)
        QApplication.processEvents()

        self.assertEqual(badge._label.text(), "FAILED")
        self.assertIn("Connection timeout", badge.toolTip())

    def test_reset_statuses_action(self):
        """Verify reset statuses button resets table badge to PENDING."""
        task = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut, status=TaskStatus.COMPLETED)
        self.window.add_task_to_table(task)

        badge: StatusBadge = self.window.table.cellWidget(0, MainWindow.COL_STATUS)
        badge.set_status(TaskStatus.COMPLETED)
        self.assertEqual(badge._label.text(), "COMPLETED")

        self.window._on_reset_statuses_clicked()

        self.mock_scheduler.reset_statuses.assert_called_once()
        self.assertEqual(task.status, TaskStatus.PENDING)
        self.assertEqual(badge._label.text(), "PENDING")

    def test_connection_test_worker_feedback(self):
        """Verify visual feedback from connection test results."""
        # Success scenario
        self.window._on_connection_test_finished(True, "OK")
        self.assertEqual(self.window.connection_indicator._label.text(), "Connected")

        # Error scenario
        self.window._on_connection_test_finished(False, "Connection Refused")
        self.assertEqual(self.window.connection_indicator._label.text(), "Offline")
        self.assertIn("Connection Refused", self.window.connection_indicator.toolTip())

    def test_log_viewer_receives_logging(self):
        """Verify QtLogHandler routes logs into LogViewer."""
        import logging
        test_logger = logging.getLogger("src.test")
        test_logger.info("Test broadcast message 12345")
        QApplication.processEvents()

        content = self.window.log_viewer.toPlainText()
        self.assertIn("Test broadcast message 12345", content)

    def test_audio_commands_in_combo_and_field_locking(self):
        """
        Verify AudioOn, AudioOff, MasterBusOn, and MasterBusOff appear in the command
        dropdown, keep Input enabled, and disable + clear Duration.
        """
        task = VMixTask(
            trigger_time="12:00:00",
            function=VMixFunction.Fade,
            input_target="Cam1",
            duration_ms=1000,
        )
        row = self.window.add_task_to_table(task)

        func_combo: ClickComboBox = self.window.table.cellWidget(row, MainWindow.COL_FUNCTION)
        input_widget: QLineEdit = self.window.table.cellWidget(row, MainWindow.COL_INPUT)
        duration_widget: QSpinBox = self.window.table.cellWidget(row, MainWindow.COL_DURATION)

        for cmd_name in ("AudioOn", "AudioOff", "MasterBusOn", "MasterBusOff"):
            self.assertNotEqual(
                func_combo.findText(cmd_name),
                -1,
                f"{cmd_name} should be available in Function QComboBox",
            )

        for cmd_name in ("MasterBusOn", "AudioOff", "MasterBusOff", "AudioOn"):
            # Reset to Fade with duration first to ensure Duration gets cleared each time
            func_combo.setCurrentText("Fade")
            duration_widget.setValue(800)
            self.assertTrue(duration_widget.isEnabled())

            func_combo.setCurrentText(cmd_name)
            self.assertTrue(input_widget.isEnabled(), f"Input must stay enabled for {cmd_name}")
            self.assertFalse(duration_widget.isEnabled(), f"Duration must be disabled for {cmd_name}")
            self.assertEqual(duration_widget.value(), 0, f"Duration must be cleared for {cmd_name}")
            self.assertIsNone(task.duration_ms)

    def test_auto_ip_scanning_state_and_single_result(self):
        """Verify clicking Auto IP starts background worker, locks buttons, and fills single IP."""
        mock_worker = MagicMock(spec=VMixDiscoveryWorker)
        mock_worker.isRunning.return_value = True

        with patch("src.ui.VMixDiscoveryWorker", return_value=mock_worker) as mock_worker_cls:
            self.window.btn_auto_ip.click()

            mock_worker_cls.assert_called_once_with(port=8088, parent=self.window)
            mock_worker.start.assert_called_once()
            self.assertEqual(self.window.btn_auto_ip.text(), "Scanning...")
            self.assertFalse(self.window.btn_auto_ip.isEnabled())
            self.assertFalse(self.window.btn_test_connect.isEnabled())

        QApplication.processEvents()
        self.assertIn("Scanning local network for vMix...", self.window.log_viewer.toPlainText())

        # Finish discovery with 1 server found
        mock_worker.isRunning.return_value = False
        self.window._on_discovery_finished(["192.168.1.77"])
        QApplication.processEvents()

        self.assertEqual(self.window.btn_auto_ip.text(), "Auto IP")
        self.assertTrue(self.window.btn_auto_ip.isEnabled())
        self.assertTrue(self.window.btn_test_connect.isEnabled())
        self.assertEqual(self.window.host_input.text(), "http://192.168.1.77:8088")
        self.assertIn("vMix found at 192.168.1.77", self.window.log_viewer.toPlainText())

    def test_auto_ip_multiple_results_and_empty_results(self):
        """Verify QInputDialog selection for multiple IPs and warning log when none found."""
        self.window._discovery_port = 8088

        with patch.object(
            QInputDialog,
            "getItem",
            return_value=("192.168.1.20", True),
        ) as mock_get_item:
            self.window._on_discovery_finished(["192.168.1.10", "192.168.1.20"])
            mock_get_item.assert_called_once()

        self.assertEqual(self.window.host_input.text(), "http://192.168.1.20:8088")

        self.window._on_discovery_finished([])
        QApplication.processEvents()
        self.assertIn(
            "No vMix instances found on port 8088. Check Web Controller settings.",
            self.window.log_viewer.toPlainText(),
        )

    def test_auto_ip_locked_when_armed(self):
        """Verify Auto IP button is disabled during ARMED mode and re-enabled when DISARMED."""
        self.window._update_arm_state_ui(is_armed=True)
        self.assertFalse(self.window.btn_auto_ip.isEnabled())
        self.assertFalse(self.window.host_input.isEnabled())

        self.window._update_arm_state_ui(is_armed=False)
        self.assertTrue(self.window.btn_auto_ip.isEnabled())
        self.assertTrue(self.window.host_input.isEnabled())

    def test_auto_ip_uses_green_arm_color_scheme(self):
        """Verify Auto IP button uses the same green palette and bold white text as ARM / START."""
        style = self.window.btn_auto_ip.styleSheet()
        self.assertEqual(self.window.btn_auto_ip.objectName(), "BtnAutoIp")
        for expected in ("#2E7D32", "#388E3C", "#1B5E20", "#1B3520", "#6E8873", "#FFFFFF", "font-weight: 800"):
            self.assertIn(expected, style)


if __name__ == "__main__":
    unittest.main()
