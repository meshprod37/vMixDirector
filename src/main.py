"""
Entry point for the vMix Broadcast Automation application.
Configures the dark studio theme and initializes the main Qt loop.
"""

from __future__ import annotations

import os
from pathlib import Path
import sys

# Ensure base application directory and source directory are in sys.path
if getattr(sys, "frozen", False):
    # PyInstaller extracts bundled files to sys._MEIPASS in onefile mode
    base_dir = Path(getattr(sys, "_MEIPASS", sys.executable)).resolve()
else:
    base_dir = Path(__file__).resolve().parent.parent

for p in (str(base_dir), str(base_dir / "src")):
    if p not in sys.path:
        sys.path.insert(0, p)

from PyQt6.QtGui import QColor, QFont, QPalette
from PyQt6.QtWidgets import QApplication

from src.core.models import VMixFunction, VMixTask
from src.core.scheduler import BroadcastScheduler
from src.core.vmix_client import VMixClient
from src.gui.main_window import MainWindow

DARK_STUDIO_QSS = """
/* Global Window and Base Styles */
QWidget {
    background-color: #181920;
    color: #CFD8DC;
    font-family: 'Inter', 'Segoe UI', -apple-system, sans-serif;
    font-size: 12px;
}

/* GroupBox and Panels */
QGroupBox {
    border: 1px solid #2B2C3A;
    border-radius: 6px;
    margin-top: 10px;
    padding-top: 10px;
    font-weight: bold;
}
QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 4px;
    color: #90A4AE;
}

/* PushButtons */
QPushButton {
    background-color: #282A36;
    color: #ECEFF1;
    border: 1px solid #3B3E4F;
    border-radius: 5px;
    padding: 6px 14px;
    font-weight: 600;
}
QPushButton:hover {
    background-color: #343746;
    border-color: #50556C;
}
QPushButton:pressed {
    background-color: #1F202A;
    border-color: #00E5FF;
}
QPushButton:disabled {
    background-color: #1C1D24;
    color: #546E7A;
    border-color: #272832;
}

/* LineEdit, TimeEdit, SpinBox, ComboBox */
QLineEdit, QTimeEdit, QSpinBox, QComboBox {
    background-color: #121319;
    color: #ECEFF1;
    border: 1px solid #2F3140;
    border-radius: 4px;
    padding: 4px 8px;
    selection-background-color: #0097A7;
}
QLineEdit:focus, QTimeEdit:focus, QSpinBox:focus, QComboBox:focus {
    border: 1px solid #00E5FF;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 20px;
    border-left: 1px solid #2F3140;
}
QComboBox QAbstractItemView {
    background-color: #181922;
    border: 1px solid #2F3140;
    selection-background-color: #0097A7;
    color: #ECEFF1;
}

/* Table Widget */
QTableWidget {
    background-color: #16171E;
    alternate-background-color: #1C1D26;
    gridline-color: #282A36;
    border: 1px solid #282A36;
    border-radius: 6px;
    selection-background-color: #1E3A5F;
    selection-color: #FFFFFF;
}
QHeaderView::section {
    background-color: #20222D;
    color: #B0BEC5;
    padding: 6px;
    border: none;
    border-right: 1px solid #282A36;
    border-bottom: 2px solid #373A4B;
    font-weight: 700;
    font-size: 11px;
    text-transform: uppercase;
}

/* ScrollBars */
QScrollBar:vertical {
    border: none;
    background: #14151B;
    width: 10px;
    margin: 0px;
    border-radius: 5px;
}
QScrollBar::handle:vertical {
    background: #2E3140;
    min-height: 20px;
    border-radius: 5px;
}
QScrollBar::handle:vertical:hover {
    background: #404459;
}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}

/* Splitter */
QSplitter::handle {
    background-color: #242531;
    height: 3px;
}
QSplitter::handle:hover {
    background-color: #00E5FF;
}
"""


def apply_dark_studio_theme(app: QApplication) -> None:
    """Configures modern studio dark palette and broadcast styling."""
    app.setStyle("Fusion")

    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor(24, 25, 32))
    palette.setColor(QPalette.ColorRole.WindowText, QColor(207, 216, 220))
    palette.setColor(QPalette.ColorRole.Base, QColor(18, 19, 25))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor(28, 29, 38))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor(255, 255, 255))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor(33, 33, 33))
    palette.setColor(QPalette.ColorRole.Text, QColor(236, 239, 241))
    palette.setColor(QPalette.ColorRole.Button, QColor(40, 42, 54))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor(236, 239, 241))
    palette.setColor(QPalette.ColorRole.BrightText, QColor(255, 23, 68))
    palette.setColor(QPalette.ColorRole.Highlight, QColor(0, 151, 167))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor(255, 255, 255))
    app.setPalette(palette)

    app.setStyleSheet(DARK_STUDIO_QSS)


def main() -> None:
    """Application main routine."""
    app = QApplication(sys.argv)
    app.setApplicationName("vMix Broadcast Automation Studio")
    app.setOrganizationName("Broadcast Automation Labs")

    apply_dark_studio_theme(app)

    # Initialize Engine Components
    vmix_client = VMixClient()
    scheduler = BroadcastScheduler(vmix_client=vmix_client)

    window = MainWindow(vmix_client=vmix_client, scheduler=scheduler)

    # Pre-populate sample broadcast tasks for quick start
    sample_tasks = [
        VMixTask(
            trigger_time="10:00:00",
            function=VMixFunction.Fade,
            input_target="1",
            duration_ms=1000,
            is_enabled=True,
        ),
        VMixTask(
            trigger_time="10:05:00",
            function=VMixFunction.OverlayInput1In,
            input_target="Title.xaml",
            is_enabled=True,
        ),
        VMixTask(
            trigger_time="10:10:00",
            function=VMixFunction.QuickPlay,
            input_target="2",
            is_enabled=True,
        ),
    ]
    for task in sample_tasks:
        window.add_task_to_table(task)

    window.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

