"""
Unit tests for Stage 3 GUI interactions in VMixDirector:
- Row-level delete button (✕)
- Multi-row selection and deletion via Delete / Backspace keys
- Prominent blue "+" button beneath the table to add new triggers
- Strict lockout of trigger addition and deletion during ARMED broadcast mode
"""

import os
os.environ["QT_QPA_PLATFORM"] = "offscreen"

import unittest
from unittest.mock import MagicMock

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QKeyEvent
from PyQt6.QtWidgets import QApplication, QPushButton

from src.core.models import TaskStatus, VMixFunction, VMixTask
from src.core.scheduler import BroadcastScheduler
from src.core.vmix_client import VMixClient
from src.gui.main_window import MainWindow
from src.gui.widgets import TriggerTableWidget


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
        """Verify the 7-column layout, compact status width (80px), and delete column width (38px)."""
        self.assertEqual(self.window.table.columnCount(), 7)
        self.assertEqual(self.window.COL_ON, 0)
        self.assertEqual(self.window.COL_TIME, 1)
        self.assertEqual(self.window.COL_FUNCTION, 2)
        self.assertEqual(self.window.COL_INPUT, 3)
        self.assertEqual(self.window.COL_DURATION, 4)
        self.assertEqual(self.window.COL_STATUS, 5)
        self.assertEqual(self.window.COL_DELETE, 6)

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
        self.window.table.setRangeSelected(QTableWidgetSelectionRange(1, 0, 1, 6), True)
        self.window.table.setRangeSelected(QTableWidgetSelectionRange(3, 0, 3, 6), True)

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


if __name__ == "__main__":
    unittest.main()
