"""
Custom PyQt6 studio widgets and logging handler for vMix broadcast automation.
"""

from __future__ import annotations

import logging
import re
from typing import Optional

from PyQt6 import QtCore, QtGui, QtWidgets
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QTableWidget,
    QWidget,
)

from src.core.models import TaskStatus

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


class TriggerTableWidget(QTableWidget):
    """
    Custom table widget that intercepts the Delete key to trigger row deletion.
    """

    delete_requested = pyqtSignal()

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

    def __init__(self, status: TaskStatus = TaskStatus.PENDING, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(2, 2, 2, 2)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._label = QLabel()
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.addWidget(self._label)

        self.set_status(status)

    def set_status(self, status: TaskStatus, error_message: Optional[str] = None) -> None:
        """Update badge appearance based on the task status."""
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
