"""
Unit tests for Stage 3 GUI interactions in VMixDirector:
- Row-level delete button (✕)
- Multi-row selection and deletion via Delete / Backspace keys
- Prominent blue "+" button beneath the table to add new triggers
- Strict lockout of trigger addition and deletion during ARMED broadcast mode
"""

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import json
import tempfile
import unittest
from unittest.mock import MagicMock, patch

from PyQt6.QtCore import QMimeData, QPoint, QPointF, Qt
from PyQt6.QtGui import QDragEnterEvent, QDropEvent, QKeyEvent, QMouseEvent
from PyQt6.QtWidgets import (
    QApplication,
    QCheckBox,
    QFileDialog,
    QLineEdit,
    QMessageBox,
    QPushButton,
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
    DragHandleWidget,
    MainWindow,
    StatusBadge,
    TriggerTableWidget,
)


class TestGUIActions(unittest.TestCase):
    """Test suite covering interactive row additions, deletions, and ARMED lockouts."""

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

    def test_table_columns_configuration(self):
        """Verify the 8-column layout including COL_DRAG, compact status width (80px), and delete column (38px)."""
        self.assertEqual(self.window.table.columnCount(), 8)
        self.assertEqual(self.window.COL_DRAG, 0)
        self.assertEqual(self.window.COL_ON, 1)
        self.assertEqual(self.window.COL_TIME, 2)
        self.assertEqual(self.window.COL_FUNC, 3)
        self.assertEqual(self.window.COL_FUNCTION, 3)
        self.assertEqual(self.window.COL_INPUT, 4)
        self.assertEqual(self.window.COL_DURATION, 5)
        self.assertEqual(self.window.COL_STATUS, 6)
        self.assertEqual(self.window.COL_DELETE, 7)

        self.assertEqual(self.window.table.horizontalHeaderItem(MainWindow.COL_DRAG).text(), "")
        self.assertEqual(self.window.table.columnWidth(MainWindow.COL_DRAG), 30)
        self.assertEqual(self.window.table.columnWidth(MainWindow.COL_STATUS), 80)
        self.assertEqual(self.window.table.columnWidth(MainWindow.COL_DELETE), 38)
        self.assertIsInstance(self.window.table, TriggerTableWidget)

    def test_add_trigger_via_bottom_plus_button(self):
        """Verify clicking the prominent bottom '+' button adds a new trigger row."""
        self.assertEqual(self.window.table.rowCount(), 0)

        # Click the "+" button beneath the table
        self.window.btn_add_trigger.click()

        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertEqual(len(self.window._task_map), 1)

        # Verify added task defaults
        task_id = list(self.window._task_map.keys())[0]
        added_task = self.window._task_map[task_id]
        self.assertEqual(added_task.function_name, "Cut")
        self.assertTrue(added_task.is_enabled)
        self.assertEqual(added_task.status, TaskStatus.PENDING)

        # Check delete button widget exists in COL_DELETE
        del_container = self.window.table.cellWidget(0, MainWindow.COL_DELETE)
        self.assertIsNotNone(del_container)
        del_btn = del_container.findChild(QPushButton)
        self.assertIsNotNone(del_btn)
        self.assertEqual(del_btn.text(), "✕")

    def test_delete_single_row_via_row_button(self):
        """Verify clicking the row-level '✕' button removes that specific row and task."""
        t1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        t2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade)
        t3 = VMixTask(trigger_time="10:02:00", function=VMixFunction.QuickPlay)

        self.window.add_task_to_table(t1)
        self.window.add_task_to_table(t2)
        self.window.add_task_to_table(t3)

        self.assertEqual(self.window.table.rowCount(), 3)
        self.assertEqual(len(self.window._task_map), 3)

        # Click the '✕' delete button of the middle row (t2)
        row_1_del_container = self.window.table.cellWidget(1, MainWindow.COL_DELETE)
        del_btn = row_1_del_container.findChild(QPushButton)
        del_btn.click()

        self.assertEqual(self.window.table.rowCount(), 2)
        self.assertEqual(len(self.window._task_map), 2)
        self.assertNotIn(t2.id, self.window._task_map)
        self.mock_scheduler.remove_task.assert_called_with(t2.id)

        # Remaining tasks are t1 and t3
        self.assertIn(t1.id, self.window._task_map)
        self.assertIn(t3.id, self.window._task_map)

    def test_multi_row_delete_via_delete_key(self):
        """Verify multi-row selection and pressing Delete key deletes all selected rows."""
        t1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        t2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade)
        t3 = VMixTask(trigger_time="10:02:00", function=VMixFunction.QuickPlay)
        t4 = VMixTask(trigger_time="10:03:00", function=VMixFunction.StartStreaming)

        for t in (t1, t2, t3, t4):
            self.window.add_task_to_table(t)

        self.assertEqual(self.window.table.rowCount(), 4)

        # Select rows 1 and 3 (t2 and t4) using multi-selection range
        from PyQt6.QtWidgets import QTableWidgetSelectionRange
        self.window.table.setRangeSelected(QTableWidgetSelectionRange(1, 0, 1, MainWindow.COL_DELETE), True)
        self.window.table.setRangeSelected(QTableWidgetSelectionRange(3, 0, 3, MainWindow.COL_DELETE), True)

        # Simulate Delete key on TriggerTableWidget
        event = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Delete,
            Qt.KeyboardModifier.NoModifier,
        )
        self.window.table.keyPressEvent(event)

        # Verify t2 and t4 were deleted, leaving t1 and t3
        self.assertEqual(self.window.table.rowCount(), 2)
        self.assertEqual(len(self.window._task_map), 2)
        self.assertNotIn(t2.id, self.window._task_map)
        self.assertNotIn(t4.id, self.window._task_map)
        self.assertIn(t1.id, self.window._task_map)
        self.assertIn(t3.id, self.window._task_map)

    def test_multi_row_delete_via_backspace_key(self):
        """Verify pressing Backspace key also deletes selected rows."""
        t1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        t2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade)

        self.window.add_task_to_table(t1)
        self.window.add_task_to_table(t2)

        self.window.table.selectRow(0)

        # Simulate Backspace key on TriggerTableWidget
        event = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Backspace,
            Qt.KeyboardModifier.NoModifier,
        )
        self.window.table.keyPressEvent(event)

        self.assertEqual(self.window.table.rowCount(), 1)
        self.assertNotIn(t1.id, self.window._task_map)
        self.assertIn(t2.id, self.window._task_map)

    def test_armed_mode_locks_adding_and_deletion(self):
        """
        Verify that when scheduler is ARMED:
        - The bottom '+' button is disabled.
        - Calling _on_add_trigger_clicked() does not add a task.
        - Row delete buttons (✕) are disabled.
        - Calling _on_delete_row_clicked() is blocked and does not delete.
        - Calling _delete_selected_rows() (e.g. via Delete key) is blocked and does not delete.
        """
        t1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        t2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade)
        self.window.add_task_to_table(t1)
        self.window.add_task_to_table(t2)

        # Enter ARMED state
        self.window._update_arm_state_ui(is_armed=True)

        # 1. Plus button must be disabled
        self.assertFalse(self.window.btn_add_trigger.isEnabled())

        # Attempt to add trigger programmatically while armed
        self.window._on_add_trigger_clicked()
        self.assertEqual(self.window.table.rowCount(), 2)

        # 2. Row delete buttons must be disabled
        for r in range(self.window.table.rowCount()):
            del_container = self.window.table.cellWidget(r, MainWindow.COL_DELETE)
            self.assertFalse(del_container.isEnabled())

        # Attempt row delete click while armed
        self.window._on_delete_row_clicked(t1.id)
        self.assertEqual(self.window.table.rowCount(), 2)
        self.assertIn(t1.id, self.window._task_map)

        # 3. Attempt Delete key press while armed
        self.window.table.selectAll()
        event = QKeyEvent(
            QKeyEvent.Type.KeyPress,
            Qt.Key.Key_Delete,
            Qt.KeyboardModifier.NoModifier,
        )
        self.window.table.keyPressEvent(event)
        self.assertEqual(self.window.table.rowCount(), 2)
        self.assertIn(t1.id, self.window._task_map)
        self.assertIn(t2.id, self.window._task_map)

        # 4. Return to DISARMED state -> all controls re-enabled
        self.window._update_arm_state_ui(is_armed=False)
        self.assertTrue(self.window.btn_add_trigger.isEnabled())
        for r in range(self.window.table.rowCount()):
            del_container = self.window.table.cellWidget(r, MainWindow.COL_DELETE)
            self.assertTrue(del_container.isEnabled())

    def test_move_row_preserves_data_status_and_blocks_when_armed(self):
        """
        Verify move_row(source_row, target_row):
        - Moves row to target position and preserves ON, time, function, Input, Duration, Status, and field locks.
        - Synchronizes order for Save Preset and BroadcastScheduler.
        - Completely blocks reordering when ARMED.
        """
        t1 = VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Cut,
            input_target="Cam1",
            is_enabled=False,
            status=TaskStatus.COMPLETED,
        )
        t2 = VMixTask(
            trigger_time="11:22:33",
            function=VMixFunction.Fade,
            input_target="Cam2",
            duration_ms=1500,
            is_enabled=True,
            status=TaskStatus.FAILED,
            error_message="Timeout",
        )
        t3 = VMixTask(
            trigger_time="12:00:00",
            function=VMixFunction.StartStreaming,
            is_enabled=True,
            status=TaskStatus.PENDING,
        )

        self.window.add_task_to_table(t1)
        self.window.add_task_to_table(t2)
        self.window.add_task_to_table(t3)

        # Move row 1 (t2: Fade) to row 0
        self.window.move_row(1, 0)

        self.assertEqual([t.id for t in self.window.get_ordered_tasks()], [t2.id, t1.id, t3.id])

        # Verify row 0 widgets (t2)
        cb_0 = self.window.table.cellWidget(0, MainWindow.COL_ON).findChild(QCheckBox)
        time_0: BroadcastTimeEdit = self.window.table.cellWidget(0, MainWindow.COL_TIME)
        func_0: ClickComboBox = self.window.table.cellWidget(0, MainWindow.COL_FUNC)
        input_0: QLineEdit = self.window.table.cellWidget(0, MainWindow.COL_INPUT)
        dur_0: QSpinBox = self.window.table.cellWidget(0, MainWindow.COL_DURATION)
        badge_0: StatusBadge = self.window.table.cellWidget(0, MainWindow.COL_STATUS)
        drag_0 = self.window.table.cellWidget(0, MainWindow.COL_DRAG)

        self.assertIsInstance(drag_0, DragHandleWidget)
        self.assertTrue(cb_0.isChecked())
        self.assertEqual(time_0.get_time(), "11:22:33")
        self.assertEqual(func_0.currentText(), "Fade")
        self.assertEqual(input_0.text(), "Cam2")
        self.assertTrue(input_0.isEnabled())
        self.assertEqual(dur_0.value(), 1500)
        self.assertTrue(dur_0.isEnabled())
        self.assertEqual(badge_0._label.text(), "FAILED")
        self.assertIn("Timeout", badge_0.toolTip())

        # Verify row 1 widgets (t1)
        cb_1 = self.window.table.cellWidget(1, MainWindow.COL_ON).findChild(QCheckBox)
        time_1: BroadcastTimeEdit = self.window.table.cellWidget(1, MainWindow.COL_TIME)
        func_1: ClickComboBox = self.window.table.cellWidget(1, MainWindow.COL_FUNC)
        input_1: QLineEdit = self.window.table.cellWidget(1, MainWindow.COL_INPUT)
        dur_1: QSpinBox = self.window.table.cellWidget(1, MainWindow.COL_DURATION)
        badge_1: StatusBadge = self.window.table.cellWidget(1, MainWindow.COL_STATUS)

        self.assertFalse(cb_1.isChecked())
        self.assertEqual(time_1.get_time(), "10:00:00")
        self.assertEqual(func_1.currentText(), "Cut")
        self.assertEqual(input_1.text(), "Cam1")
        self.assertFalse(dur_1.isEnabled())
        self.assertEqual(badge_1._label.text(), "COMPLETED")

        # Move row 2 (t3: StartStreaming) to row 0 -> verify locked Input & Duration stay locked
        self.window.move_row(2, 0)
        self.assertEqual([t.id for t in self.window.get_ordered_tasks()], [t3.id, t2.id, t1.id])
        self.assertFalse(self.window.table.cellWidget(0, MainWindow.COL_INPUT).isEnabled())
        self.assertFalse(self.window.table.cellWidget(0, MainWindow.COL_DURATION).isEnabled())

        # Verify Save Preset saves in the new order
        with tempfile.NamedTemporaryFile(suffix=".json", delete=False) as tmp:
            preset_path = tmp.name
        try:
            with patch.object(QFileDialog, "getSaveFileName", return_value=(preset_path, "JSON")), \
                 patch.object(QMessageBox, "information"):
                self.window._on_save_preset_clicked()
            with open(preset_path, "r", encoding="utf-8") as fh:
                saved = json.load(fh)
            self.assertEqual([item["id"] for item in saved["tasks"]], [t3.id, t2.id, t1.id])
        finally:
            if os.path.exists(preset_path):
                os.remove(preset_path)

        # Verify ARM passes tasks to BroadcastScheduler in the new order and locks drag & drop
        self.window._on_arm_clicked()
        added_ids = [call.args[0].id for call in self.mock_scheduler.add_task.call_args_list]
        self.assertEqual(added_ids, [t3.id, t2.id, t1.id])

        # Verify drag handles and table drop are locked in ARMED mode
        for r in range(self.window.table.rowCount()):
            handle: DragHandleWidget = self.window.table.cellWidget(r, MainWindow.COL_DRAG)
            self.assertTrue(handle.is_locked())
            self.assertFalse(handle.isEnabled())

        # move_row must do nothing when ARMED
        self.window.move_row(0, 2)
        self.assertEqual([t.id for t in self.window.get_ordered_tasks()], [t3.id, t2.id, t1.id])

        # DragHandleWidget must not initiate QDrag when ARMED
        handle_0: DragHandleWidget = self.window.table.cellWidget(0, MainWindow.COL_DRAG)
        with patch("src.ui.QtGui.QDrag") as mock_qdrag:
            press_ev = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                QPointF(10, 10),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            move_ev = QMouseEvent(
                QMouseEvent.Type.MouseMove,
                QPointF(10, 40),
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier,
            )
            handle_0.mousePressEvent(press_ev)
            handle_0.mouseMoveEvent(move_ev)
            mock_qdrag.assert_not_called()

    def test_table_custom_mime_drop_reorders_rows(self):
        """Verify dropping custom MIME data onto TriggerTableWidget moves the row."""
        t1 = VMixTask(trigger_time="10:00:00", function=VMixFunction.Cut)
        t2 = VMixTask(trigger_time="10:01:00", function=VMixFunction.Fade)
        t3 = VMixTask(trigger_time="10:02:00", function=VMixFunction.QuickPlay)
        self.window.add_task_to_table(t1)
        self.window.add_task_to_table(t2)
        self.window.add_task_to_table(t3)

        self.window.table.resize(700, 250)
        self.window.show()
        QApplication.processEvents()

        # Drop row 0 into the lower half of row 2 (insert_index = 3 -> target_row = 2)
        row2_bottom_y = self.window.table.rowViewportPosition(2) + self.window.table.rowHeight(2) - 4
        mime = QMimeData()
        mime.setData(TriggerTableWidget.ROW_MIME_TYPE, b"0")

        enter_ev = QDragEnterEvent(
            QPoint(20, row2_bottom_y),
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.window.table.dragEnterEvent(enter_ev)
        self.assertTrue(enter_ev.isAccepted())

        drop_ev = QDropEvent(
            QPointF(20, row2_bottom_y),
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.window.table.dropEvent(drop_ev)
        self.assertTrue(drop_ev.isAccepted())

        self.assertEqual([t.id for t in self.window.get_ordered_tasks()], [t2.id, t3.id, t1.id])

        # Verify drop is ignored when ARMED
        self.window._update_arm_state_ui(True)
        drop_ev_armed = QDropEvent(
            QPointF(20, 5),
            Qt.DropAction.MoveAction,
            mime,
            Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier,
        )
        self.window.table.dropEvent(drop_ev_armed)
        self.assertFalse(drop_ev_armed.isAccepted())
        self.assertEqual([t.id for t in self.window.get_ordered_tasks()], [t2.id, t3.id, t1.id])


if __name__ == "__main__":
    unittest.main()
