"""
Studio-grade PyQt6 User Interface for vMix Broadcast Automation.
Contains custom studio widgets, logging handler, and MainWindow.
"""

from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional
from urllib.parse import urlparse
from uuid import uuid4

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import QTime, QTimer, Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from src.engine import (
    BroadcastScheduler,
    ConfigManager,
    TaskStatus,
    VMixClient,
    VMixFunction,
    VMixTask,
    discover_vmix_servers,
    get_function_metadata,
)

logger = logging.getLogger(__name__)


_TIME_REGEX = re.compile(r"^(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d$")


class BroadcastTimeEdit(QLineEdit):
    """
    Studio time input widget with input mask "99:99:99;0".
    Allows entering 6 digits in sequence without manual section switching.
    Validates range 00:00:00 to 23:59:59 on focus loss (editingFinished).
    """

    timeChanged = pyqtSignal(str)

    def __init__(self, initial_time: str = "00:00:00", parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setInputMask("99:99:99;0")
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setPlaceholderText("HH:MM:SS")
        self._last_valid_time = "00:00:00"

        self.set_time(initial_time)
        self.editingFinished.connect(self._validate_and_apply)

    def get_time(self) -> str:
        """Get the full time string from display text."""
        return self.displayText().strip()

    def set_time(self, time_str: str) -> None:
        """Set the time text and store as last valid value if valid."""
        clean = time_str.strip()
        if _TIME_REGEX.match(clean):
            self._last_valid_time = clean
            self.setText(clean)
            self._set_invalid_style(False)
        else:
            self.setText(self._last_valid_time)

    def is_valid(self) -> bool:
        """Check whether current displayed time is a valid broadcast time."""
        return bool(_TIME_REGEX.match(self.get_time()))

    def revert_to_last_valid(self) -> None:
        """Revert text to last known valid time and clear error formatting."""
        self.setText(self._last_valid_time)
        self._set_invalid_style(False)

    def _validate_and_apply(self) -> None:
        """Validates on editingFinished. Highlights red if invalid, emits signal if valid."""
        current = self.get_time()
        if _TIME_REGEX.match(current):
            self._last_valid_time = current
            self._set_invalid_style(False)
            self.timeChanged.emit(current)
        else:
            self._set_invalid_style(True)

    def _set_invalid_style(self, invalid: bool) -> None:
        if invalid:
            self.setStyleSheet(
                "border: 1.5px solid #FF1744; background-color: #2E151A; color: #FF8A80; font-weight: bold;"
            )
            self.setToolTip("Invalid time! Must be valid 24h broadcast time (00:00:00 - 23:59:59).")
        else:
            self.setStyleSheet("")
            self.setToolTip("")

    def focusInEvent(self, event: QtGui.QFocusEvent) -> None:
        super().focusInEvent(event)
        QtCore.QTimer.singleShot(0, self.selectAll)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        super().mousePressEvent(event)
        if not self.hasSelectedText():
            QtCore.QTimer.singleShot(0, self.selectAll)


class ClickComboBox(QComboBox):
    """
    Non-editable QComboBox that pops open its dropdown list immediately on any click.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setEditable(False)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        super().mousePressEvent(event)
        if not self.view().isVisible():
            self.showPopup()


class DragHandleWidget(QWidget):
    """
    Grip handle ('≡') placed in COL_DRAG for initiating safe custom-MIME row reordering.
    """

    def __init__(
        self,
        table: "TriggerTableWidget",
        drag_col: int = 0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._table = table
        self._drag_col = drag_col
        self._is_locked = False
        self._is_hovered = False
        self._drag_start_pos: Optional[QtCore.QPoint] = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._label = QLabel("≡")
        self._label.setObjectName("DragHandleLabel")
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setFixedSize(22, 24)
        layout.addWidget(self._label)

        self.setToolTip("Drag to reorder trigger")
        self._update_appearance()

    def is_locked(self) -> bool:
        return self._is_locked

    def set_locked(self, locked: bool) -> None:
        """Lock or unlock drag handle (dimmed and non-draggable when ARMED)."""
        self._is_locked = locked
        self.setEnabled(not locked)
        if locked:
            self._is_hovered = False
            self._drag_start_pos = None
        self.setToolTip("Reordering disabled while ARMED" if locked else "Drag to reorder trigger")
        self._update_appearance()

    def _update_appearance(self) -> None:
        if self._is_locked:
            self.setCursor(Qt.CursorShape.ArrowCursor)
            self._label.setStyleSheet(
                "color: #3B3E4A; background-color: transparent; font-size: 16px; font-weight: bold; border-radius: 4px;"
            )
        elif self._is_hovered:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._label.setStyleSheet(
                "color: #ECEFF1; background-color: #2A2D3D; font-size: 16px; font-weight: bold; border-radius: 4px;"
            )
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)
            self._label.setStyleSheet(
                "color: #78909C; background-color: transparent; font-size: 16px; font-weight: bold; border-radius: 4px;"
            )

    def _get_row(self) -> Optional[int]:
        for r in range(self._table.rowCount()):
            if self._table.cellWidget(r, self._drag_col) is self:
                return r
        return None

    def enterEvent(self, event: QtGui.QEnterEvent) -> None:
        if not self._is_locked:
            self._is_hovered = True
            self._update_appearance()
        super().enterEvent(event)

    def leaveEvent(self, event: QtCore.QEvent) -> None:
        self._is_hovered = False
        self._update_appearance()
        super().leaveEvent(event)

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._is_locked or not self.isEnabled():
            event.ignore()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_start_pos = event.position().toPoint()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            event.accept()
            return
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event: QtGui.QMouseEvent) -> None:
        if self._is_locked or not self.isEnabled():
            return
        if not (event.buttons() & Qt.MouseButton.LeftButton) or self._drag_start_pos is None:
            return
        distance = (event.position().toPoint() - self._drag_start_pos).manhattanLength()
        if distance < QtWidgets.QApplication.startDragDistance():
            return

        source_row = self._get_row()
        if source_row is None:
            return

        self._drag_start_pos = None
        mime_data = QtCore.QMimeData()
        mime_data.setData(TriggerTableWidget.ROW_MIME_TYPE, str(source_row).encode("utf-8"))

        drag = QtGui.QDrag(self)
        drag.setMimeData(mime_data)
        drag.setPixmap(self.grab())
        drag.setHotSpot(event.position().toPoint())
        drag.exec(Qt.DropAction.MoveAction)

        self._update_appearance()

    def mouseReleaseEvent(self, event: QtGui.QMouseEvent) -> None:
        self._drag_start_pos = None
        self._update_appearance()
        super().mouseReleaseEvent(event)


class TriggerTableWidget(QTableWidget):
    """
    Custom table widget that intercepts the Delete key and handles safe custom-MIME
    drag-and-drop row reordering with a visual insertion indicator.
    """

    ROW_MIME_TYPE = "application/x-vmix-trigger-row"

    delete_requested = pyqtSignal()
    row_move_requested = pyqtSignal(int, int)

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self._drag_locked: bool = False
        self._drop_indicator_row: Optional[int] = None
        self.setAcceptDrops(True)
        self.viewport().setAcceptDrops(True)
        self.setDropIndicatorShown(False)

    def set_drag_locked(self, locked: bool) -> None:
        """Enable or disable drop acceptance (used during ARMED broadcast mode)."""
        self._drag_locked = locked
        if locked and self._drop_indicator_row is not None:
            self._drop_indicator_row = None
            self.viewport().update()

    def _can_accept_drag(self, event: QtGui.QDropEvent) -> bool:
        return (
            not self._drag_locked
            and event.mimeData() is not None
            and event.mimeData().hasFormat(self.ROW_MIME_TYPE)
        )

    def _compute_insert_row(self, y: int) -> int:
        row_count = self.rowCount()
        if row_count == 0:
            return 0
        row_at_y = self.rowAt(y)
        if row_at_y < 0:
            return 0 if y < 0 else row_count
        top = self.rowViewportPosition(row_at_y)
        height = self.rowHeight(row_at_y)
        if y < top + height / 2:
            return row_at_y
        return row_at_y + 1

    def dragEnterEvent(self, event: QtGui.QDragEnterEvent) -> None:
        if self._can_accept_drag(event):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            self._drop_indicator_row = self._compute_insert_row(int(event.position().y()))
            self.viewport().update()
        else:
            event.ignore()

    def dragMoveEvent(self, event: QtGui.QDragMoveEvent) -> None:
        if self._can_accept_drag(event):
            event.setDropAction(Qt.DropAction.MoveAction)
            event.accept()
            new_row = self._compute_insert_row(int(event.position().y()))
            if new_row != self._drop_indicator_row:
                self._drop_indicator_row = new_row
                self.viewport().update()
        else:
            if self._drop_indicator_row is not None:
                self._drop_indicator_row = None
                self.viewport().update()
            event.ignore()

    def dragLeaveEvent(self, event: QtGui.QDragLeaveEvent) -> None:
        if self._drop_indicator_row is not None:
            self._drop_indicator_row = None
            self.viewport().update()
        super().dragLeaveEvent(event)

    def dropEvent(self, event: QtGui.QDropEvent) -> None:
        self._drop_indicator_row = None
        self.viewport().update()

        if not self._can_accept_drag(event):
            event.ignore()
            return

        raw_bytes = bytes(event.mimeData().data(self.ROW_MIME_TYPE))
        try:
            source_row = int(raw_bytes.decode("utf-8").strip())
        except (ValueError, UnicodeDecodeError):
            event.ignore()
            return

        insert_index = self._compute_insert_row(int(event.position().y()))
        target_row = insert_index - 1 if insert_index > source_row else insert_index

        event.setDropAction(Qt.DropAction.MoveAction)
        event.accept()

        if 0 <= source_row < self.rowCount() and 0 <= target_row < self.rowCount() and source_row != target_row:
            self.row_move_requested.emit(source_row, target_row)

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        super().paintEvent(event)
        if self._drop_indicator_row is None or self._drag_locked:
            return

        row_count = self.rowCount()
        if row_count == 0:
            line_y = 2
        elif self._drop_indicator_row <= 0:
            line_y = max(1, self.rowViewportPosition(0) + 1)
        elif self._drop_indicator_row >= row_count:
            last_bottom = self.rowViewportPosition(row_count - 1) + self.rowHeight(row_count - 1)
            line_y = min(last_bottom - 1, max(1, self.viewport().height() - 2))
        else:
            line_y = self.rowViewportPosition(self._drop_indicator_row)

        painter = QtGui.QPainter(self.viewport())
        painter.setPen(QtGui.QPen(QtGui.QColor("#0087FF"), 2))
        painter.drawLine(0, line_y, self.viewport().width(), line_y)
        painter.end()

    def keyPressEvent(self, event: QtGui.QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class ConnectionStatusIndicator(QWidget):
    """
    LED-style status badge showing the current vMix API connection state.
    """

    STATE_IDLE = "IDLE"
    STATE_CONNECTING = "CONNECTING"
    STATE_CONNECTED = "CONNECTED"
    STATE_ERROR = "ERROR"

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 8, 2)
        layout.setSpacing(6)

        self._dot = QLabel()
        self._dot.setFixedSize(12, 12)

        self._label = QLabel("Not Checked")
        self._label.setStyleSheet("font-size: 11px; font-weight: bold; color: #9E9E9E;")

        layout.addWidget(self._dot)
        layout.addWidget(self._label)

        self.set_state(self.STATE_IDLE)

    def set_state(self, state: str, detail: str = "") -> None:
        """Update the indicator color and status label."""
        if state == self.STATE_CONNECTED:
            dot_color = "#00E676"  # Bright green
            text_color = "#00E676"
            text = "Connected"
            tooltip = detail or "vMix API connected (HTTP 200)"
        elif state == self.STATE_CONNECTING:
            dot_color = "#FFB300"  # Amber
            text_color = "#FFB300"
            text = "Testing..."
            tooltip = "Testing connection..."
        elif state == self.STATE_ERROR:
            dot_color = "#FF1744"  # Red
            text_color = "#FF1744"
            text = "Offline"
            tooltip = detail or "Connection error"
        else:  # IDLE
            dot_color = "#757575"  # Gray
            text_color = "#9E9E9E"
            text = "Not Checked"
            tooltip = "Connection not yet verified"

        self._dot.setStyleSheet(
            f"background-color: {dot_color}; border-radius: 6px; border: 1px solid rgba(255,255,255,0.2);"
        )
        self._label.setText(text)
        self._label.setStyleSheet(f"font-size: 11px; font-weight: bold; color: {text_color};")
        self.setToolTip(tooltip)


class StatusBadge(QWidget):
    """
    Compact pill badge widget representing the lifecycle state of a VMixTask in the table.
    """

    _STYLE_CONFIG = {
        TaskStatus.PENDING: {
            "bg": "#373844",
            "text": "#B0B0C0",
            "border": "#4F5060",
        },
        TaskStatus.RUNNING: {
            "bg": "#FF8F00",
            "text": "#000000",
            "border": "#FFA000",
        },
        TaskStatus.COMPLETED: {
            "bg": "#1B5E20",
            "text": "#C8E6C9",
            "border": "#2E7D32",
        },
        TaskStatus.FAILED: {
            "bg": "#B71C1C",
            "text": "#FFCDD2",
            "border": "#C62828",
        },
        TaskStatus.SKIPPED: {
            "bg": "#263238",
            "text": "#90A4AE",
            "border": "#37474F",
        },
    }

    def __init__(
        self,
        status: TaskStatus = TaskStatus.PENDING,
        error_message: Optional[str] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self._status: TaskStatus = status
        self._error_message: Optional[str] = error_message

        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._label)

        self.set_status(status, error_message=error_message)

    @property
    def status(self) -> TaskStatus:
        return self._status

    @property
    def error_message(self) -> Optional[str]:
        return self._error_message

    def set_status(self, status: TaskStatus, error_message: Optional[str] = None) -> None:
        """Update badge appearance based on the task status."""
        self._status = status
        self._error_message = error_message
        cfg = self._STYLE_CONFIG.get(status, self._STYLE_CONFIG[TaskStatus.PENDING])
        self._label.setText(status.value)
        self._label.setStyleSheet(
            f"""
            QLabel {{
                background-color: {cfg['bg']};
                color: {cfg['text']};
                border: 1px solid {cfg['border']};
                border-radius: 3px;
                padding: 1px 4px;
                font-size: 10px;
                font-weight: 700;
                letter-spacing: 0.3px;
            }}
            """
        )
        if error_message:
            self.setToolTip(f"Status: {status.value}\nError: {error_message}")
        else:
            self.setToolTip(f"Status: {status.value}")


class LogEmitter(QtCore.QObject):
    """Bridge for emitting thread-safe Qt signals from standard python logging."""
    log_signal = pyqtSignal(str, str)  # (formatted_message, level_name)


class QtLogHandler(logging.Handler):
    """
    Standard logging.Handler that safely dispatches log records across thread boundaries
    to PyQt slots using Qt's queued signals.
    """

    def __init__(self) -> None:
        super().__init__()
        self.emitter = LogEmitter()
        self.setFormatter(
            logging.Formatter(
                fmt="[%(asctime)s] [%(levelname)s] [%(name)s]: %(message)s",
                datefmt="%H:%M:%S",
            )
        )

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = self.format(record)
            self.emitter.log_signal.emit(msg, record.levelname)
        except Exception:
            self.handleError(record)


class LogViewer(QPlainTextEdit):
    """
    High-performance, read-only studio log viewer with color-coded log levels and auto-scroll.
    """

    _LEVEL_COLORS = {
        "DEBUG": "#757575",
        "INFO": "#B0BEC5",
        "WARNING": "#FFD54F",
        "ERROR": "#EF5350",
        "CRITICAL": "#FF1744",
    }

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setReadOnly(True)
        self.setMaximumBlockCount(2000)  # Bound buffer size for 24/7 reliability
        self.setStyleSheet(
            """
            QPlainTextEdit {
                background-color: #121318;
                color: #B0BEC5;
                border: 1px solid #2B2C38;
                border-radius: 6px;
                font-family: 'JetBrains Mono', 'Menlo', 'Consolas', 'Courier New', monospace;
                font-size: 11px;
                padding: 6px;
                line-height: 1.3;
            }
            """
        )

    @QtCore.pyqtSlot(str, str)
    def append_log(self, message: str, level: str) -> None:
        """Append formatted and color-coded log entry to the viewer."""
        color = self._LEVEL_COLORS.get(level.upper(), "#B0BEC5")
        escaped = message.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")
        html_line = f"<span style='color: {color}; white-space: pre;'>{escaped}</span>"
        self.appendHtml(html_line)
        self.ensureCursorVisible()


class ConnectionTestWorker(QtCore.QThread):
    """Background worker for non-blocking vMix HTTP health checks."""
    result_signal = pyqtSignal(bool, str)

    def __init__(self, client: VMixClient, host: str, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self.client = client
        self.host = host

    def run(self) -> None:
        try:
            self.client.host = self.client._normalize_host(self.host)
            self.client.api_url = f"{self.client.host}/api"
            success, message = self.client.test_connection()
            self.result_signal.emit(success, message)
        except Exception as exc:
            self.result_signal.emit(False, str(exc))


def _extract_port_from_host(host: str, default_port: int = 8088) -> int:
    """Extract TCP port from a host/URL string, falling back to default_port."""
    text = host.strip()
    if not text:
        return default_port
    if "://" not in text:
        text = f"http://{text}"
    try:
        parsed = urlparse(text)
        if parsed.port is not None:
            return parsed.port
    except ValueError:
        pass
    return default_port


class VMixDiscoveryWorker(QtCore.QThread):
    """Background worker for non-blocking LAN discovery of vMix servers."""
    result_signal = pyqtSignal(list)

    def __init__(self, port: int = 8088, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self.port = int(port)

    def run(self) -> None:
        try:
            servers = discover_vmix_servers(self.port)
            self.result_signal.emit(servers)
        except Exception as exc:
            logger.exception("Error during vMix server discovery: %s", exc)
            self.result_signal.emit([])


class MainWindow(QMainWindow):
    """
    Main broadcast automation operator interface for vMix live productions.
    """

    task_updated_signal = pyqtSignal(object)  # VMixTask thread-safe bridge
    schedule_finished_signal = pyqtSignal()  # Schedule completion bridge

    COL_DRAG = 0
    COL_ON = 1
    COL_TIME = 2
    COL_FUNC = 3
    COL_FUNCTION = COL_FUNC
    COL_INPUT = 4
    COL_DURATION = 5
    COL_STATUS = 6
    COL_DELETE = 7

    def __init__(
        self,
        vmix_client: Optional[VMixClient] = None,
        scheduler: Optional[BroadcastScheduler] = None,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle("vMix Live Broadcast Automation Studio")
        self.setMinimumSize(980, 720)

        # Core engine initialization
        self.vmix_client = vmix_client or VMixClient()
        self.scheduler = scheduler or BroadcastScheduler(
            vmix_client=self.vmix_client,
            on_task_updated=self._thread_safe_on_task_updated,
            on_schedule_finished=self.schedule_finished_signal.emit,
        )
        # Ensure scheduler callbacks route through Qt signals
        self.scheduler._on_task_updated = self._thread_safe_on_task_updated
        self.scheduler._on_schedule_finished = self.schedule_finished_signal.emit
        self.task_updated_signal.connect(self._on_task_updated_slot)
        self.schedule_finished_signal.connect(self._on_schedule_finished_slot)

        # Active background worker references
        self._test_worker: Optional[ConnectionTestWorker] = None
        self._discovery_worker: Optional[VMixDiscoveryWorker] = None
        self._discovery_port: int = 8088

        # Row to task mapping: task_id -> VMixTask
        self._task_map: Dict[str, VMixTask] = {}
        self._is_armed: bool = False

        # Setup UI
        self._setup_ui()
        self._setup_logging()
        self._setup_clock_timer()

        # Initial state
        self._update_arm_state_ui(is_armed=False)

    # ------------------------------------------------------------------------
    # UI Setup
    # ------------------------------------------------------------------------

    def _setup_ui(self) -> None:
        central_widget = QWidget(self)
        self.setCentralWidget(central_widget)
        main_layout = QVBoxLayout(central_widget)
        main_layout.setContentsMargins(12, 12, 12, 12)
        main_layout.setSpacing(10)

        # 1. Top Bar: Connection & Real-time Broadcast Clock
        top_bar = self._create_top_bar()
        main_layout.addWidget(top_bar)

        # 2. Control Bar: ARM / DISARM & Presets
        control_bar = self._create_control_bar()
        main_layout.addWidget(control_bar)

        # 3. Main Workspace: Splitter with Table and Live Event Log
        workspace_splitter = QSplitter(Qt.Orientation.Vertical)
        workspace_splitter.setChildrenCollapsible(False)

        table_panel = self._create_table_panel()
        log_panel = self._create_log_panel()

        workspace_splitter.addWidget(table_panel)
        workspace_splitter.addWidget(log_panel)
        workspace_splitter.setStretchFactor(0, 4)
        workspace_splitter.setStretchFactor(1, 1)

        main_layout.addWidget(workspace_splitter)

    def _create_top_bar(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("TopBar")
        panel.setStyleSheet(
            """
            QFrame#TopBar {
                background-color: #20212B;
                border: 1px solid #2F3140;
                border-radius: 8px;
                padding: 4px;
            }
            """
        )
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(12)

        # Target Host
        host_label = QLabel("vMix Host:")
        host_label.setStyleSheet("font-weight: bold; color: #CFD8DC;")
        self.host_input = QLineEdit(self.vmix_client.host)
        self.host_input.setPlaceholderText("http://127.0.0.1:8088")
        self.host_input.setFixedWidth(240)

        # Auto IP Discovery Button
        self.btn_auto_ip = QPushButton("Auto IP")
        self.btn_auto_ip.setObjectName("BtnAutoIp")
        self.btn_auto_ip.setFixedWidth(95)
        self.btn_auto_ip.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_auto_ip.setToolTip("Scan local network for vMix instances")
        self.btn_auto_ip.setStyleSheet(
            """
            QPushButton#BtnAutoIp {
                background-color: #2E7D32;
                color: #FFFFFF;
                font-weight: 800;
                border: 1px solid #388E3C;
                border-radius: 6px;
            }
            QPushButton#BtnAutoIp:hover { background-color: #388E3C; }
            QPushButton#BtnAutoIp:pressed { background-color: #1B5E20; border-color: #2E7D32; }
            QPushButton#BtnAutoIp:disabled { background-color: #1B3520; color: #6E8873; border-color: #25452B; }
            """
        )
        self.btn_auto_ip.clicked.connect(self._on_auto_ip_clicked)

        # Test Connect Button
        self.btn_test_connect = QPushButton("Test Connect")
        self.btn_test_connect.setFixedWidth(110)
        self.btn_test_connect.clicked.connect(self._on_test_connect_clicked)

        # Connection Indicator
        self.connection_indicator = ConnectionStatusIndicator()

        layout.addWidget(host_label)
        layout.addWidget(self.host_input)
        layout.addWidget(self.btn_auto_ip)
        layout.addWidget(self.btn_test_connect)
        layout.addWidget(self.connection_indicator)

        layout.addStretch()

        # Broadcast System Clock
        clock_container = QWidget()
        clock_layout = QHBoxLayout(clock_container)
        clock_layout.setContentsMargins(0, 0, 0, 0)
        clock_layout.setSpacing(6)

        clock_title = QLabel("ON-AIR TIME:")
        clock_title.setStyleSheet("font-size: 11px; font-weight: bold; color: #78909C; letter-spacing: 1px;")

        self.clock_label = QLabel("00:00:00")
        self.clock_label.setObjectName("ClockLabel")
        self.clock_label.setStyleSheet(
            """
            QLabel#ClockLabel {
                font-family: 'JetBrains Mono', 'Menlo', 'Consolas', monospace;
                font-size: 26px;
                font-weight: 800;
                color: #00E5FF;
                letter-spacing: 1px;
                padding: 0 4px;
            }
            """
        )

        clock_layout.addWidget(clock_title)
        clock_layout.addWidget(self.clock_label)
        layout.addWidget(clock_container)

        return panel

    def _create_control_bar(self) -> QWidget:
        panel = QFrame()
        panel.setObjectName("ControlBar")
        panel.setStyleSheet(
            """
            QFrame#ControlBar {
                background-color: #20212B;
                border: 1px solid #2F3140;
                border-radius: 8px;
            }
            """
        )
        layout = QHBoxLayout(panel)
        layout.setContentsMargins(12, 8, 12, 8)
        layout.setSpacing(10)

        # ARM / START
        self.btn_arm = QPushButton("▶ ARM / START")
        self.btn_arm.setObjectName("BtnArm")
        self.btn_arm.setMinimumHeight(38)
        self.btn_arm.setFixedWidth(140)
        self.btn_arm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_arm.setStyleSheet(
            """
            QPushButton#BtnArm {
                background-color: #2E7D32;
                color: #FFFFFF;
                font-weight: 800;
                font-size: 13px;
                border: 1px solid #388E3C;
                border-radius: 6px;
            }
            QPushButton#BtnArm:hover { background-color: #388E3C; }
            QPushButton#BtnArm:disabled { background-color: #1B3520; color: #6E8873; border-color: #25452B; }
            """
        )
        self.btn_arm.clicked.connect(self._on_arm_clicked)

        # DISARM / STOP
        self.btn_disarm = QPushButton("■ DISARM / STOP")
        self.btn_disarm.setObjectName("BtnDisarm")
        self.btn_disarm.setMinimumHeight(38)
        self.btn_disarm.setFixedWidth(140)
        self.btn_disarm.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_disarm.setStyleSheet(
            """
            QPushButton#BtnDisarm {
                background-color: #C62828;
                color: #FFFFFF;
                font-weight: 800;
                font-size: 13px;
                border: 1px solid #D32F2F;
                border-radius: 6px;
            }
            QPushButton#BtnDisarm:hover { background-color: #D32F2F; }
            QPushButton#BtnDisarm:disabled { background-color: #4A1B1B; color: #8A5A5A; border-color: #381515; }
            """
        )
        self.btn_disarm.clicked.connect(self._on_disarm_clicked)

        # Reset Statuses
        self.btn_reset_statuses = QPushButton("↺ Reset Statuses")
        self.btn_reset_statuses.setMinimumHeight(38)
        self.btn_reset_statuses.clicked.connect(self._on_reset_statuses_clicked)

        layout.addWidget(self.btn_arm)
        layout.addWidget(self.btn_disarm)
        layout.addWidget(self.btn_reset_statuses)

        layout.addStretch()

        # Presets Management
        self.btn_load_preset = QPushButton("📂 Load Preset")
        self.btn_load_preset.setMinimumHeight(36)
        self.btn_load_preset.clicked.connect(self._on_load_preset_clicked)

        self.btn_save_preset = QPushButton("💾 Save Preset")
        self.btn_save_preset.setMinimumHeight(36)
        self.btn_save_preset.clicked.connect(self._on_save_preset_clicked)

        layout.addWidget(self.btn_load_preset)
        layout.addWidget(self.btn_save_preset)

        return panel

    def _create_table_panel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(6)

        # Title bar above table
        title_bar = QHBoxLayout()
        title_bar.setSpacing(8)

        table_title = QLabel("SCHEDULED TRIGGER TIMERS")
        table_title.setStyleSheet("font-weight: 800; font-size: 12px; color: #90A4AE; letter-spacing: 0.5px;")
        title_bar.addWidget(table_title)
        title_bar.addStretch()

        layout.addLayout(title_bar)

        # TriggerTableWidget with keyboard Delete/Backspace interception & drag-and-drop
        self.table = TriggerTableWidget()
        self.table.setColumnCount(8)
        self.table.setHorizontalHeaderLabels([
            "",
            "On",
            "Time (HH:MM:SS)",
            "Function",
            "Input",
            "Duration (ms)",
            "Status",
            "",
        ])
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.verticalHeader().setVisible(False)
        self.table.setShowGrid(True)
        self.table.setAlternatingRowColors(True)

        header = self.table.horizontalHeader()
        header.setSectionResizeMode(self.COL_DRAG, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_DRAG, 30)

        header.setSectionResizeMode(self.COL_ON, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_ON, 45)

        header.setSectionResizeMode(self.COL_TIME, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_TIME, 120)

        header.setSectionResizeMode(self.COL_FUNC, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_FUNC, 170)

        header.setSectionResizeMode(self.COL_INPUT, QHeaderView.ResizeMode.Stretch)

        header.setSectionResizeMode(self.COL_DURATION, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_DURATION, 110)

        header.setSectionResizeMode(self.COL_STATUS, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_STATUS, 80)

        header.setSectionResizeMode(self.COL_DELETE, QHeaderView.ResizeMode.Fixed)
        self.table.setColumnWidth(self.COL_DELETE, 38)

        # Open combo dropdown immediately when clicking on function cell
        self.table.cellClicked.connect(self._on_table_cell_clicked)
        # Delete selected rows when Delete or Backspace key is pressed
        self.table.delete_requested.connect(self._delete_selected_rows)
        # Reorder rows on drag-and-drop
        self.table.row_move_requested.connect(self.move_row)

        layout.addWidget(self.table)

        # Prominent "+" button beneath the table to append new triggers
        self.btn_add_trigger = QPushButton("+")
        self.btn_add_trigger.setObjectName("BtnAddTrigger")
        self.btn_add_trigger.setCursor(Qt.CursorShape.PointingHandCursor)
        self.btn_add_trigger.setToolTip("Add new trigger row")
        self.btn_add_trigger.setStyleSheet(
            """
            QPushButton#BtnAddTrigger {
                background-color: #0087FF;
                color: #FFFFFF;
                font-size: 20px;
                font-weight: 800;
                border: none;
                border-radius: 5px;
                min-height: 34px;
            }
            QPushButton#BtnAddTrigger:hover {
                background-color: #0073DB;
            }
            QPushButton#BtnAddTrigger:pressed {
                background-color: #005BB5;
            }
            QPushButton#BtnAddTrigger:disabled {
                background-color: #1A3550;
                color: #4A6580;
            }
            """
        )
        self.btn_add_trigger.clicked.connect(self._on_add_trigger_clicked)
        layout.addWidget(self.btn_add_trigger)

        return container

    def _create_log_panel(self) -> QWidget:
        container = QWidget()
        layout = QVBoxLayout(container)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.setSpacing(4)

        header = QHBoxLayout()
        title = QLabel("LIVE EVENT LOG")
        title.setStyleSheet("font-weight: 800; font-size: 11px; color: #78909C; letter-spacing: 0.5px;")
        header.addWidget(title)

        header.addStretch()

        btn_clear_log = QPushButton("Clear Log")
        btn_clear_log.setFixedHeight(22)
        btn_clear_log.setStyleSheet("font-size: 10px; padding: 0 8px;")
        btn_clear_log.clicked.connect(lambda: self.log_viewer.clear())
        header.addWidget(btn_clear_log)

        layout.addLayout(header)

        self.log_viewer = LogViewer()
        self.log_viewer.setFixedHeight(135)
        layout.addWidget(self.log_viewer)

        return container

    # ------------------------------------------------------------------------
    # Logging & Clock Setup
    # ------------------------------------------------------------------------

    def _setup_logging(self) -> None:
        """Attach thread-safe QtLogHandler to the root logger."""
        self.log_handler = QtLogHandler()
        self.log_handler.emitter.log_signal.connect(self.log_viewer.append_log)
        root_logger = logging.getLogger()
        root_logger.addHandler(self.log_handler)
        root_logger.setLevel(logging.INFO)
        logger.info("Application initialized in broadcast studio mode.")

    def _setup_clock_timer(self) -> None:
        """High-precision 200ms real-time broadcast clock updater."""
        self._clock_timer = QTimer(self)
        self._clock_timer.setInterval(200)
        self._clock_timer.timeout.connect(self._update_clock)
        self._clock_timer.start()
        self._update_clock()

    def _update_clock(self) -> None:
        self.clock_label.setText(QTime.currentTime().toString("HH:mm:ss"))

    # ------------------------------------------------------------------------
    # Table Operations & Task Mapping
    # ------------------------------------------------------------------------

    def add_task_to_table(self, task: VMixTask) -> int:
        """Append a task row to the table with all interactive controls."""
        row = self.table.rowCount()
        return self._insert_task_row(row, task)

    def _insert_task_row(self, row: int, task: VMixTask) -> int:
        """Insert a task row at the given index and populate all cell widgets."""
        self.table.insertRow(row)

        self._task_map[task.id] = task

        # Row anchor item storing task UUID
        id_item = QTableWidgetItem()
        id_item.setData(Qt.ItemDataRole.UserRole, task.id)
        self.table.setItem(row, self.COL_ON, id_item)

        # Col 0: Drag Handle (≡)
        drag_handle = DragHandleWidget(self.table, drag_col=self.COL_DRAG)
        if self._is_armed:
            drag_handle.set_locked(True)
        self.table.setCellWidget(row, self.COL_DRAG, drag_handle)

        # Col 1: On (Checkbox)
        cb_container = QWidget()
        cb_layout = QHBoxLayout(cb_container)
        cb_layout.setContentsMargins(0, 0, 0, 0)
        cb_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        checkbox = QCheckBox()
        checkbox.setChecked(task.is_enabled)
        checkbox.toggled.connect(lambda checked, tid=task.id: self._on_task_enabled_toggled(tid, checked))
        cb_layout.addWidget(checkbox)
        if self._is_armed:
            cb_container.setEnabled(False)
        self.table.setCellWidget(row, self.COL_ON, cb_container)

        # Col 2: Time (BroadcastTimeEdit with "99:99:99;0" input mask)
        time_edit = BroadcastTimeEdit(task.trigger_time)
        time_edit.timeChanged.connect(lambda time_str, tid=task.id: self._on_task_time_changed(tid, time_str))
        if self._is_armed:
            time_edit.setEnabled(False)
        self.table.setCellWidget(row, self.COL_TIME, time_edit)

        # Col 3: Function (ClickComboBox, non-editable, opens on click)
        func_combo = ClickComboBox()
        func_combo.setEditable(False)
        for member in VMixFunction:
            if func_combo.findText(member.value) == -1:
                func_combo.addItem(member.value)
        func_combo.setCurrentText(task.function_name)
        func_combo.currentTextChanged.connect(
            lambda text, tid=task.id: self._on_task_function_changed(tid, text)
        )
        if self._is_armed:
            func_combo.setEnabled(False)
        self.table.setCellWidget(row, self.COL_FUNC, func_combo)

        # Col 4: Input (QLineEdit)
        input_edit = QLineEdit(task.input_target or "")
        input_edit.setPlaceholderText("Input # / Name")
        input_edit.textChanged.connect(lambda text, tid=task.id: self._on_task_input_changed(tid, text))
        self.table.setCellWidget(row, self.COL_INPUT, input_edit)

        # Col 5: Duration (QSpinBox)
        duration_spin = QSpinBox()
        duration_spin.setRange(0, 60000)
        duration_spin.setSingleStep(100)
        duration_spin.setSpecialValueText("—")
        duration_spin.setValue(task.duration_ms or 0)
        duration_spin.valueChanged.connect(
            lambda val, tid=task.id: self._on_task_duration_changed(tid, val)
        )
        self.table.setCellWidget(row, self.COL_DURATION, duration_spin)

        # Col 6: Status Badge
        badge = StatusBadge(status=task.status, error_message=task.error_message)
        self.table.setCellWidget(row, self.COL_STATUS, badge)

        # Col 7: Delete Action Button (✕)
        del_container = QWidget()
        del_layout = QHBoxLayout(del_container)
        del_layout.setContentsMargins(0, 0, 0, 0)
        del_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        del_btn = QPushButton("✕")
        del_btn.setObjectName("BtnDeleteRow")
        del_btn.setFixedSize(26, 26)
        del_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        del_btn.setToolTip("Delete this trigger")
        del_btn.setStyleSheet(
            """
            QPushButton#BtnDeleteRow {
                background-color: transparent;
                color: #78909C;
                font-size: 13px;
                font-weight: bold;
                border: 1px solid transparent;
                border-radius: 4px;
                padding: 0;
            }
            QPushButton#BtnDeleteRow:hover {
                background-color: #372A30;
                color: #FF5252;
                border: 1px solid #FF5252;
            }
            QPushButton#BtnDeleteRow:pressed {
                background-color: #4A1B22;
                color: #FF1744;
            }
            QPushButton#BtnDeleteRow:disabled {
                color: #454754;
                background-color: transparent;
                border: 1px solid transparent;
            }
            """
        )
        del_btn.clicked.connect(lambda _, tid=task.id: self._on_delete_row_clicked(tid))
        del_layout.addWidget(del_btn)
        if self._is_armed:
            del_container.setEnabled(False)
        self.table.setCellWidget(row, self.COL_DELETE, del_container)

        self.table.setRowHeight(row, 36)

        # Apply smart field locking/dimming for Input and Duration based on selected function
        self._update_row_field_states(row)
        return row

    def get_ordered_tasks(self) -> List[VMixTask]:
        """Return tasks ordered according to their current visual row order in the table."""
        ordered: List[VMixTask] = []
        for r in range(self.table.rowCount()):
            item = self.table.item(r, self.COL_ON)
            if item:
                tid = item.data(Qt.ItemDataRole.UserRole)
                task = self._task_map.get(tid)
                if task is not None:
                    ordered.append(task)
        return ordered

    def _sync_task_map_order(self) -> None:
        """Rebuild self._task_map so its iteration order matches the table rows."""
        self._task_map = {task.id: task for task in self.get_ordered_tasks()}

    def move_row(self, source_row: int, target_row: int) -> None:
        """
        Safely move a trigger row from source_row to target_row, preserving all
        widget values, task status, field locking, and synchronizing task order.
        """
        if self._is_armed:
            logger.warning("Row reordering is blocked while scheduler is ARMED.")
            return

        row_count = self.table.rowCount()
        if (
            source_row < 0
            or source_row >= row_count
            or target_row < 0
            or target_row >= row_count
            or source_row == target_row
        ):
            return

        id_item = self.table.item(source_row, self.COL_ON)
        task_id = id_item.data(Qt.ItemDataRole.UserRole) if id_item else None
        task = self._task_map.get(task_id) if task_id else None
        if task is None:
            return

        # Read current UI widget values before removing source_row
        cb_container = self.table.cellWidget(source_row, self.COL_ON)
        cb = cb_container.findChild(QCheckBox) if cb_container else None
        if cb is not None:
            task.is_enabled = cb.isChecked()

        time_widget = self.table.cellWidget(source_row, self.COL_TIME)
        raw_time: Optional[str] = None
        time_is_valid = True
        if isinstance(time_widget, BroadcastTimeEdit):
            raw_time = time_widget.get_time()
            time_is_valid = time_widget.is_valid()
            if time_is_valid and raw_time:
                task.trigger_time = raw_time

        func_widget = self.table.cellWidget(source_row, self.COL_FUNC)
        if isinstance(func_widget, QComboBox) and func_widget.currentText().strip():
            task.function = func_widget.currentText().strip()

        meta = get_function_metadata(task.function_name)

        input_widget = self.table.cellWidget(source_row, self.COL_INPUT)
        if isinstance(input_widget, QLineEdit):
            if meta.supports_input:
                text = input_widget.text().strip()
                task.input_target = text if text else None
            else:
                task.input_target = None

        duration_widget = self.table.cellWidget(source_row, self.COL_DURATION)
        if isinstance(duration_widget, QSpinBox):
            if meta.supports_duration:
                val = duration_widget.value()
                task.duration_ms = val if val > 0 else None
            else:
                task.duration_ms = None

        badge_widget = self.table.cellWidget(source_row, self.COL_STATUS)
        if isinstance(badge_widget, StatusBadge):
            task.status = badge_widget.status
            task.error_message = badge_widget.error_message

        # Remove old row (keeping task in _task_map and scheduler) and re-insert at target_row
        self.table.removeRow(source_row)
        self._insert_task_row(target_row, task)

        if not time_is_valid and raw_time is not None:
            new_time_widget = self.table.cellWidget(target_row, self.COL_TIME)
            if isinstance(new_time_widget, BroadcastTimeEdit):
                new_time_widget.setText(raw_time)
                new_time_widget._validate_and_apply()

        self._sync_task_map_order()
        self.table.selectRow(target_row)

    def _find_row_by_task_id(self, task_id: str) -> Optional[int]:
        for r in range(self.table.rowCount()):
            item = self.table.item(r, self.COL_ON)
            if item and item.data(Qt.ItemDataRole.UserRole) == task_id:
                return r
        return None

    def _on_table_cell_clicked(self, row: int, col: int) -> None:
        """Immediately display dropdown when clicking anywhere in Function column."""
        if col == self.COL_FUNC and not self._is_armed:
            widget = self.table.cellWidget(row, col)
            if isinstance(widget, QComboBox):
                widget.showPopup()

    def _update_row_field_states(self, row: int) -> None:
        """
        Dynamically enable/disable and visually style Input and Duration cells
        based on the command's parameter support metadata.
        """
        item = self.table.item(row, self.COL_ON)
        if not item:
            return
        task_id = item.data(Qt.ItemDataRole.UserRole)
        task = self._task_map.get(task_id)

        func_widget = self.table.cellWidget(row, self.COL_FUNC)
        input_widget = self.table.cellWidget(row, self.COL_INPUT)
        duration_widget = self.table.cellWidget(row, self.COL_DURATION)

        if not isinstance(func_widget, QComboBox) or not isinstance(input_widget, QLineEdit) or not isinstance(duration_widget, QSpinBox):
            return

        func_name = func_widget.currentText().strip()
        meta = get_function_metadata(func_name)

        if self._is_armed:
            input_widget.setEnabled(False)
            duration_widget.setEnabled(False)
            return

        # Input field
        input_widget.setEnabled(meta.supports_input)
        if not meta.supports_input:
            input_widget.setPlaceholderText("N/A")
            input_widget.setText("")
            if task:
                task.input_target = None
            input_widget.setStyleSheet(
                "background-color: #15161C; color: #555866; border: 1px solid #23242E;"
            )
        else:
            input_widget.setPlaceholderText("Input # / Name")
            if task and task.input_target:
                input_widget.setText(task.input_target)
            input_widget.setStyleSheet("")

        # Duration field
        duration_widget.setEnabled(meta.supports_duration)
        if not meta.supports_duration:
            duration_widget.setValue(0)
            if task:
                task.duration_ms = None
            duration_widget.setStyleSheet(
                "background-color: #15161C; color: #555866; border: 1px solid #23242E;"
            )
        else:
            if task and task.duration_ms:
                duration_widget.setValue(task.duration_ms)
            duration_widget.setStyleSheet("")

    # ------------------------------------------------------------------------
    # Cell Value Change Handlers
    # ------------------------------------------------------------------------

    def _on_task_enabled_toggled(self, task_id: str, checked: bool) -> None:
        if task_id in self._task_map:
            self._task_map[task_id].is_enabled = checked

    def _on_task_time_changed(self, task_id: str, time_str: str) -> None:
        if task_id in self._task_map:
            self._task_map[task_id].trigger_time = time_str

    def _on_task_function_changed(self, task_id: str, text: str) -> None:
        if task_id in self._task_map and text.strip():
            self._task_map[task_id].function = text.strip()
        row = self._find_row_by_task_id(task_id)
        if row is not None:
            self._update_row_field_states(row)

    def _on_task_input_changed(self, task_id: str, text: str) -> None:
        if task_id in self._task_map:
            self._task_map[task_id].input_target = text.strip() if text.strip() else None

    def _on_task_duration_changed(self, task_id: str, val: int) -> None:
        if task_id in self._task_map:
            self._task_map[task_id].duration_ms = val if val > 0 else None

    # ------------------------------------------------------------------------
    # Table Modification Actions
    # ------------------------------------------------------------------------

    def _on_add_trigger_clicked(self) -> None:
        """Add a new trigger row with sensible default broadcast parameters."""
        if self._is_armed:
            logger.warning("Adding triggers is blocked while scheduler is ARMED.")
            return

        next_time = QTime.currentTime().addSecs(60).toString("HH:mm:ss")
        new_task = VMixTask(
            id=str(uuid4()),
            trigger_time=next_time,
            function=VMixFunction.Cut,
            is_enabled=True,
            status=TaskStatus.PENDING,
        )
        self.add_task_to_table(new_task)
        logger.info("Added new trigger task: %s at %s", new_task.function_name, new_task.trigger_time)

    def _remove_row(self, row: int) -> None:
        """Helper to remove a single row and unregister its task from the scheduler."""
        item = self.table.item(row, self.COL_ON)
        if item:
            task_id = item.data(Qt.ItemDataRole.UserRole)
            if task_id:
                self._task_map.pop(task_id, None)
                self.scheduler.remove_task(task_id)
        self.table.removeRow(row)

    def _on_delete_row_clicked(self, task_id: str) -> None:
        """Handle row-level delete button click (✕)."""
        if self._is_armed:
            logger.warning("Trigger deletion is blocked while scheduler is ARMED.")
            return

        row = self._find_row_by_task_id(task_id)
        if row is not None:
            self._remove_row(row)
            logger.info("Deleted trigger row for task: %s", task_id)

    def _delete_selected_rows(self) -> None:
        """Delete all selected rows from the table, triggered by Delete/Backspace keys."""
        if self._is_armed:
            logger.warning("Trigger deletion is blocked while scheduler is ARMED.")
            return

        selected_rows = sorted(
            list(set(index.row() for index in self.table.selectedIndexes())),
            reverse=True,
        )
        if not selected_rows:
            return

        for row in selected_rows:
            self._remove_row(row)

        logger.info("Removed %d selected trigger(s).", len(selected_rows))

    def _on_remove_trigger_clicked(self) -> None:
        """Legacy programmatic helper forwarding to _delete_selected_rows."""
        self._delete_selected_rows()

    def _on_clear_triggers_clicked(self) -> None:
        """Clear all tasks from the table."""
        if self._is_armed or self.table.rowCount() == 0:
            return

        reply = QMessageBox.question(
            self,
            "Clear All Triggers",
            "Are you sure you want to clear all scheduled triggers?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self.table.setRowCount(0)
            self._task_map.clear()
            self.scheduler.clear_tasks()
            logger.info("Cleared all triggers.")

    # ------------------------------------------------------------------------
    # Thread-Safe Task Update Handling
    # ------------------------------------------------------------------------

    def _thread_safe_on_task_updated(self, task: VMixTask) -> None:
        """Callback invoked from scheduler thread. Routes safely through Qt signal."""
        self.task_updated_signal.emit(task)

    @QtCore.pyqtSlot(object)
    def _on_task_updated_slot(self, task: VMixTask) -> None:
        """Main thread slot: updates table status badge and handles UI feedback."""
        row = self._find_row_by_task_id(task.id)
        if row is not None:
            badge_widget = self.table.cellWidget(row, self.COL_STATUS)
            if isinstance(badge_widget, StatusBadge):
                badge_widget.set_status(task.status, task.error_message)

    @QtCore.pyqtSlot()
    def _on_schedule_finished_slot(self) -> None:
        """
        Slot invoked when all active tasks in the schedule have completed execution.
        Disarms the UI automatically WITHOUT asking for status reset.
        """
        self._update_arm_state_ui(is_armed=False)
        logger.info("All active triggers executed. Scheduler automatically disarmed.")

    # ------------------------------------------------------------------------
    # ARM / DISARM & Scheduler Control
    # ------------------------------------------------------------------------

    def _on_arm_clicked(self) -> None:
        """Arm the scheduler, locking table editing to prevent on-air mistakes."""
        # 1. Check that all trigger times in the table are valid
        for r in range(self.table.rowCount()):
            time_widget = self.table.cellWidget(r, self.COL_TIME)
            if isinstance(time_widget, BroadcastTimeEdit) and not time_widget.is_valid():
                QMessageBox.warning(
                    self,
                    "Invalid Trigger Time",
                    f"Row {r + 1} contains an invalid time ({time_widget.get_time()}).\n"
                    "Please correct it to valid 'HH:MM:SS' format before arming.",
                )
                time_widget.setFocus()
                return

        # 2. Count active and total tasks (in visual table row order)
        tasks = self.get_ordered_tasks()
        total_count = len(tasks)
        active_count = sum(1 for t in tasks if t.is_enabled)

        if active_count == 0:
            logger.warning("No active tasks selected")
            QMessageBox.warning(
                self,
                "No Active Tasks",
                "No active tasks selected. Please enable at least one trigger before arming.",
            )
            return

        # 3. Sync host
        host = self.host_input.text().strip()
        self.vmix_client.host = self.vmix_client._normalize_host(host)
        self.vmix_client.api_url = f"{self.vmix_client.host}/api"

        # 4. Sync scheduler tasks
        self.scheduler.clear_tasks()
        for task in tasks:
            self.scheduler.add_task(task)

        # 5. Start scheduler
        self.scheduler.start()
        self._update_arm_state_ui(is_armed=True)
        logger.info(f"BROADCAST SCHEDULER ARMED: {active_count} out of {total_count} tasks are active")

    def _on_disarm_clicked(self) -> None:
        """Disarm the scheduler manually, unlock editing, and prompt to reset statuses."""
        # 1. Stop scheduler and unlock interface
        self.scheduler.stop()
        self._update_arm_state_ui(is_armed=False)
        logger.info(">>> BROADCAST SCHEDULER DISARMED <<<")

        # 2. Prompt for status reset (only upon manual disarm)
        reply = QMessageBox.question(
            self,
            "Disarm Scheduler",
            "Reset status?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._on_reset_statuses_clicked()

    def _on_reset_statuses_clicked(self) -> None:
        """Reset all task statuses to PENDING in the scheduler and table."""
        self.scheduler.reset_statuses()
        for task in self._task_map.values():
            task.status = TaskStatus.PENDING
            task.error_message = None
            row = self._find_row_by_task_id(task.id)
            if row is not None:
                badge = self.table.cellWidget(row, self.COL_STATUS)
                if isinstance(badge, StatusBadge):
                    badge.set_status(TaskStatus.PENDING)
        logger.info("Reset all trigger statuses to PENDING.")

    def _update_arm_state_ui(self, is_armed: bool) -> None:
        """Lock or unlock interactive controls based on ARM state."""
        self._is_armed = is_armed
        self.btn_arm.setEnabled(not is_armed)
        self.btn_disarm.setEnabled(is_armed)

        # Editing controls locked during broadcast
        is_scanning = self._discovery_worker is not None and self._discovery_worker.isRunning()
        self.host_input.setEnabled(not is_armed)
        self.btn_auto_ip.setEnabled(not is_armed and not is_scanning)
        self.btn_test_connect.setEnabled(not is_armed and not is_scanning)
        self.btn_add_trigger.setEnabled(not is_armed)
        self.btn_load_preset.setEnabled(not is_armed)
        self.table.set_drag_locked(is_armed)

        # Lock/unlock cell widgets in table
        for r in range(self.table.rowCount()):
            drag_handle = self.table.cellWidget(r, self.COL_DRAG)
            if isinstance(drag_handle, DragHandleWidget):
                drag_handle.set_locked(is_armed)
            cb_container = self.table.cellWidget(r, self.COL_ON)
            if cb_container:
                cb_container.setEnabled(not is_armed)
            time_widget = self.table.cellWidget(r, self.COL_TIME)
            if time_widget:
                time_widget.setEnabled(not is_armed)
            func_widget = self.table.cellWidget(r, self.COL_FUNC)
            if func_widget:
                func_widget.setEnabled(not is_armed)
            del_container = self.table.cellWidget(r, self.COL_DELETE)
            if del_container:
                del_container.setEnabled(not is_armed)

            # Smart fields: lock or update according to metadata
            self._update_row_field_states(r)

    # ------------------------------------------------------------------------
    # Connection Testing & Auto-Discovery
    # ------------------------------------------------------------------------

    def _on_auto_ip_clicked(self) -> None:
        """Start background LAN discovery for vMix servers."""
        if self._is_armed:
            return
        if self._discovery_worker is not None and self._discovery_worker.isRunning():
            return

        port = _extract_port_from_host(self.host_input.text(), default_port=8088)
        self._discovery_port = port

        self.btn_auto_ip.setEnabled(False)
        self.btn_test_connect.setEnabled(False)
        self.btn_auto_ip.setText("Scanning...")
        logger.info("Scanning local network for vMix...")

        self._discovery_worker = VMixDiscoveryWorker(port=port, parent=self)
        self._discovery_worker.result_signal.connect(self._on_discovery_finished)
        self._discovery_worker.start()

    @QtCore.pyqtSlot(list)
    def _on_discovery_finished(self, discovered_ips: List[str]) -> None:
        """Handle completion of background vMix network discovery."""
        self.btn_auto_ip.setText("Auto IP")
        self.btn_auto_ip.setEnabled(not self._is_armed)
        self.btn_test_connect.setEnabled(not self._is_armed)

        port = self._discovery_port
        if not discovered_ips:
            logger.warning(
                "No vMix instances found on port %d. Check Web Controller settings.",
                port,
            )
            return

        if len(discovered_ips) == 1:
            ip = discovered_ips[0]
            self.host_input.setText(f"http://{ip}:{port}")
            logger.info("vMix found at %s", ip)
            return

        selected_ip, accepted = QInputDialog.getItem(
            self,
            "Select vMix Instance",
            "Multiple vMix servers found on the network. Select IP:",
            discovered_ips,
            0,
            False,
        )
        if accepted and selected_ip:
            self.host_input.setText(f"http://{selected_ip}:{port}")
            logger.info("vMix found at %s", selected_ip)

    def _on_test_connect_clicked(self) -> None:
        """Initiate background connection test."""
        host = self.host_input.text().strip()
        self.btn_test_connect.setEnabled(False)
        self.connection_indicator.set_state(ConnectionStatusIndicator.STATE_CONNECTING)

        self._test_worker = ConnectionTestWorker(self.vmix_client, host, self)
        self._test_worker.result_signal.connect(self._on_connection_test_finished)
        self._test_worker.start()

    def _on_connection_test_finished(self, success: bool, message: str) -> None:
        is_scanning = self._discovery_worker is not None and self._discovery_worker.isRunning()
        self.btn_test_connect.setEnabled(not self._is_armed and not is_scanning)
        if success:
            self.connection_indicator.set_state(
                ConnectionStatusIndicator.STATE_CONNECTED,
                detail="Connection verified (HTTP 200)",
            )
            logger.info("vMix connection test SUCCESS: %s", self.vmix_client.host)
        else:
            self.connection_indicator.set_state(
                ConnectionStatusIndicator.STATE_ERROR,
                detail=message,
            )
            logger.error("vMix connection test FAILED: %s", message)

    # ------------------------------------------------------------------------
    # Preset Save / Load
    # ------------------------------------------------------------------------

    def _on_save_preset_clicked(self) -> None:
        """Export current tasks and host configuration to a JSON preset file."""
        filepath, _ = QFileDialog.getSaveFileName(
            self,
            "Save Broadcast Preset",
            "",
            "JSON Preset Files (*.json);;All Files (*)",
        )
        if not filepath:
            return

        try:
            tasks = self.get_ordered_tasks()
            host = self.host_input.text().strip()
            ConfigManager.save_preset(filepath, host, tasks)
            logger.info("Preset saved successfully to: %s", filepath)
            QMessageBox.information(self, "Preset Saved", f"Successfully saved preset with {len(tasks)} triggers.")
        except Exception as exc:
            logger.exception("Failed to save preset: %s", exc)
            QMessageBox.warning(self, "Save Preset Error", f"Could not save preset file:\n{exc}")

    def _on_load_preset_clicked(self) -> None:
        """Load a JSON preset file and populate the workspace."""
        filepath, _ = QFileDialog.getOpenFileName(
            self,
            "Load Broadcast Preset",
            "",
            "JSON Preset Files (*.json);;All Files (*)",
        )
        if not filepath:
            return

        try:
            host, tasks = ConfigManager.load_preset(filepath)
            self.host_input.setText(host)
            self.table.setRowCount(0)
            self._task_map.clear()
            self.scheduler.clear_tasks()

            for task in tasks:
                self.add_task_to_table(task)
                self.scheduler.add_task(task)

            logger.info("Loaded preset '%s' with %d tasks (host: %s)", filepath, len(tasks), host)
            QMessageBox.information(self, "Preset Loaded", f"Successfully loaded {len(tasks)} triggers.")
        except Exception as exc:
            logger.exception("Failed to load preset: %s", exc)
            QMessageBox.warning(self, "Load Preset Error", f"Could not load preset file:\n{exc}")

    # ------------------------------------------------------------------------
    # Application Shutdown
    # ------------------------------------------------------------------------

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        """Ensure clean scheduler shutdown before exiting."""
        logger.info("Closing application. Stopping background scheduler...")
        if self.scheduler.is_running():
            self.scheduler.stop()
        if self._test_worker and self._test_worker.isRunning():
            self._test_worker.wait(1000)
        if self._discovery_worker and self._discovery_worker.isRunning():
            self._discovery_worker.wait(1000)
        event.accept()


__all__ = [
    "BroadcastTimeEdit",
    "ClickComboBox",
    "ConnectionStatusIndicator",
    "ConnectionTestWorker",
    "DragHandleWidget",
    "LogEmitter",
    "LogViewer",
    "MainWindow",
    "QtLogHandler",
    "StatusBadge",
    "TriggerTableWidget",
    "VMixDiscoveryWorker",
]

