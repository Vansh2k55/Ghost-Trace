"""Tray icon, its menu, and the on-screen recording indicator."""

from __future__ import annotations

from PySide6.QtCore import QObject, QPoint, Qt, Signal
from PySide6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLabel, QMenu, QPushButton, QSystemTrayIcon, QWidget

from services.capture_service import CaptureStatus, RecordingState
from ui import styles
from ui.controller import PAUSE_CHOICES, RECENT_DELETE_MINUTES, Controller

STATE_NAME = {
    RecordingState.RECORDING: "Recording",
    RecordingState.PAUSED: "Paused",
    RecordingState.STOPPED: "Not recording",
}


def state_colour(state: RecordingState) -> str:
    """The active theme's colour for a recording state."""
    return {
        RecordingState.RECORDING: styles.RECORDING,
        RecordingState.PAUSED: styles.PAUSED,
        RecordingState.STOPPED: styles.STOPPED,
    }[state]


def app_icon(state: RecordingState = RecordingState.STOPPED) -> QIcon:
    """An accent-coloured tile with a status dot whose shape and colour show the state."""
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(styles.ACCENT))
    painter.drawRoundedRect(2, 2, 60, 60, 16, 16)
    painter.setBrush(QColor("#ffffff"))
    painter.drawEllipse(14, 12, 30, 30)  # the "ghost" lens
    painter.setBrush(QColor(styles.ACCENT))
    painter.drawEllipse(22, 20, 14, 14)
    painter.setBrush(QColor("#111114"))
    painter.drawEllipse(30, 30, 34, 34)
    painter.setBrush(QColor(state_colour(state)))
    if state is RecordingState.RECORDING:
        painter.drawEllipse(35, 35, 24, 24)
    elif state is RecordingState.PAUSED:
        painter.drawRect(37, 37, 7, 20)
        painter.drawRect(50, 37, 7, 20)
    else:
        painter.drawRect(38, 38, 18, 18)
    painter.end()
    return QIcon(pixmap)


class SystemTray(QObject):
    open_requested = Signal()
    exit_requested = Signal()

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self.icon = QSystemTrayIcon(app_icon(), self)
        self.menu = QMenu()
        self.menu.addAction("Open GhostTrace", self.open_requested.emit)
        self.menu.addSeparator()
        self.start = self._action("Start recording", lambda: controller.start_recording())
        self.pause = self._action("Pause recording", controller.pause_recording)
        self.stop = self._action("Stop recording", controller.stop_recording)
        self.pause_menu = self.menu.addMenu("Pause for")
        for text, minutes in PAUSE_CHOICES:
            self._action(
                text,
                lambda minutes=minutes: controller.pause_recording(minutes),
                self.pause_menu,
            )
        self.menu.addSeparator()
        self.forget = self._action(
            f"Delete last {RECENT_DELETE_MINUTES} minutes…",
            lambda: controller.confirm_delete_recent(),
        )
        self.menu.addSeparator()
        self.menu.addAction("Exit GhostTrace", self.exit_requested.emit)
        self.icon.setContextMenu(self.menu)
        self.icon.activated.connect(self._activated)
        controller.status_changed.connect(self.show_status)
        self.show_status(controller.status)

    def _action(self, text: str, slot, menu: QMenu | None = None) -> QAction:
        action = (menu or self.menu).addAction(text)
        action.triggered.connect(lambda _=False: slot())
        return action

    @staticmethod
    def available() -> bool:
        return QSystemTrayIcon.isSystemTrayAvailable()

    def _activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason in (
            QSystemTrayIcon.ActivationReason.Trigger,
            QSystemTrayIcon.ActivationReason.DoubleClick,
        ):
            self.open_requested.emit()

    def show_status(self, status: CaptureStatus) -> None:
        self.icon.setIcon(app_icon(status.state))
        detail = f" ({status.detail})" if status.detail else ""
        self.icon.setToolTip(f"GhostTrace – {STATE_NAME[status.state]}{detail}")
        state = status.state
        self.start.setText(
            "Resume recording" if state is RecordingState.PAUSED else "Start recording"
        )
        self.start.setEnabled(state is not RecordingState.RECORDING)
        self.pause.setEnabled(state is RecordingState.RECORDING)
        self.stop.setEnabled(state is not RecordingState.STOPPED)
        self.pause_menu.setEnabled(state is not RecordingState.STOPPED)

    def notify(self, message: str) -> None:
        self.icon.showMessage("GhostTrace", message, app_icon(self.controller.status.state))


class RecordingIndicator(QWidget):
    """Small always-on-top badge shown while recording with the window hidden.

    Windows may tuck tray icons into an overflow menu, so this guarantees that
    recording is never invisible. It can be dragged, and clicking Open returns
    to the application.
    """

    open_requested = Signal()

    def __init__(self, controller: Controller) -> None:
        super().__init__(
            None,
            Qt.WindowType.Tool
            | Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.setObjectName("indicator")
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 5, 6, 5)
        text = QLabel("● GhostTrace is recording")
        text.setObjectName("recordingText")
        row.addWidget(text)
        pause = QPushButton("Pause")
        pause.clicked.connect(lambda: controller.pause_recording())
        row.addWidget(pause)
        open_button = QPushButton("Open")
        open_button.clicked.connect(self.open_requested.emit)
        row.addWidget(open_button)
        self._drag: QPoint | None = None
        self._placed = False

    def show_in_corner(self) -> None:
        self.adjustSize()
        if not self._placed:
            area = self.screen().availableGeometry()
            self.move(area.right() - self.width() - 16, area.bottom() - self.height() - 16)
            self._placed = True
        self.show()

    def mousePressEvent(self, event) -> None:
        self._drag = event.globalPosition().toPoint() - self.pos()

    def mouseMoveEvent(self, event) -> None:
        if self._drag is not None:
            self.move(event.globalPosition().toPoint() - self._drag)

    def mouseReleaseEvent(self, event) -> None:
        self._drag = None
