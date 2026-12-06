"""Small painted widgets for the operator view."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QLabel, QWidget


class LevelMeter(QWidget):
    """Peak meter. `push` is called from the UI timer with the latest block peak."""

    def __init__(self) -> None:
        super().__init__()
        self.peak = 0.0
        self.setMinimumSize(180, 22)
        self.setMaximumHeight(28)

    def push(self, value: float) -> None:
        self.peak = max(0.0, min(1.0, value), self.peak * 0.8)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt override
        del event
        painter = QPainter(self)
        rect = self.rect().adjusted(0, 0, -1, -1)
        painter.fillRect(rect, QColor("#101318"))
        painter.setPen(QColor("#3d4654"))
        painter.drawRect(rect)
        span = max(0, rect.width() - 2)
        width = int(self.peak * span)
        if self.peak >= 0.92:
            color = QColor("#ff5a5a")
        elif self.peak >= 0.7:
            color = QColor("#f0c14a")
        else:
            color = QColor("#3ddc78")
        painter.fillRect(rect.left() + 1, rect.top() + 1, width, max(0, rect.height() - 2), color)
        painter.end()


class StatusPill(QLabel):
    """Lock / freewheel / loss badge."""

    def set_state(self, text: str, background: str, foreground: str) -> None:
        self.setText(text)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet(
            "QLabel {"
            f"background: {background}; color: {foreground};"
            "border-radius: 4px; padding: 6px 12px; font-weight: 700; letter-spacing: 0.04em;"
            "}"
        )


THEME = """
QWidget { background: #1a1d22; color: #e8e8e8; font-size: 13px; }
QMainWindow, QMenuBar, QStatusBar { background: #14171c; }
QMenuBar::item:selected, QMenu::item:selected { background: #2e3540; }
QLabel#timecode {
    background: transparent;
    color: #ffbf3c;
    font-family: "DejaVu Sans Mono", "Consolas", monospace;
    font-size: 52px;
    padding: 0 8px;
}
QLabel#banner {
    background: #6e1414;
    color: #ffe4e4;
    font-size: 22px;
    font-weight: 700;
    padding: 8px;
}
QLabel#meta { background: transparent; color: #c8c8c8; font-size: 16px; }
QLabel#hint { background: transparent; color: #8d97a5; }
QFrame#panel { background: #14171c; border: 1px solid #2c313a; border-radius: 4px; }
QTableWidget {
    background: #14171c;
    alternate-background-color: #1b1f26;
    gridline-color: #2c313a;
    selection-background-color: #2a3548;
}
QHeaderView::section {
    background: #2a3038;
    color: #d5d5d5;
    padding: 4px;
    border: none;
    border-right: 1px solid #1a1d22;
}
QPushButton {
    background: #2e3540;
    border: 1px solid #44505f;
    padding: 5px 12px;
    border-radius: 3px;
}
QPushButton:hover { background: #3a4452; }
QPushButton:pressed { background: #262c36; }
QPushButton#go { background: #1d6b3c; font-weight: 700; }
QPushButton#go:hover { background: #23824a; }
QPushButton#panic { background: #8a2222; font-weight: 700; }
QPushButton#panic:hover { background: #a62a2a; }
QLineEdit, QComboBox, QSpinBox, QPlainTextEdit {
    background: #101318;
    border: 1px solid #3d4654;
    padding: 3px;
    selection-background-color: #3d5a80;
}
QTabWidget::pane { border: 1px solid #2c313a; }
QTabBar::tab { background: #22262d; padding: 6px 14px; }
QTabBar::tab:selected { background: #2e3540; }
QGroupBox { border: 1px solid #2c313a; margin-top: 10px; padding-top: 8px; }
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 4px; }
QCheckBox { spacing: 6px; background: transparent; }
"""
