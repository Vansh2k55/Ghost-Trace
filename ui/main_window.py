"""Main window: sidebar navigation, pages and window/tray behaviour."""

from __future__ import annotations

from PySide6.QtCore import QEasingCurve, QEvent, QPropertyAnimation, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QGraphicsOpacityEffect,
    QHBoxLayout,
    QMainWindow,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from services.capture_service import RESUMED, CaptureStatus, RecordingState
from ui import styles
from ui.controller import Controller
from ui.home import HomePage
from ui.hotkey import GlobalHotkey
from ui.search_page import SearchPage
from ui.settings import SettingsPage
from ui.statistics import StatisticsPage
from ui.system_tray import (
    STATE_NAME,
    RecordingIndicator,
    SystemTray,
    app_icon,
    state_colour,
)
from ui.timeline import TimelinePage
from ui.widgets import Page, forget_thumbnails, label


class MainWindow(QMainWindow):
    quit_requested = Signal()

    def __init__(self, controller: Controller) -> None:
        super().__init__()
        self.controller = controller
        self._quitting = False
        self._told_about_tray = False
        self.setWindowTitle("GhostTrace")
        self.setWindowIcon(app_icon())
        self.resize(1180, 780)
        self.setMinimumSize(940, 600)

        root = QWidget()
        row = QHBoxLayout(root)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(0)
        self.setCentralWidget(root)

        sidebar = QWidget()
        sidebar.setObjectName("sidebar")
        sidebar.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        sidebar.setFixedWidth(208)
        side = QVBoxLayout(sidebar)
        side.setContentsMargins(12, 16, 12, 14)
        side.setSpacing(4)
        side.addWidget(label("GhostTrace", "brand"))
        side.addSpacing(10)
        row.addWidget(sidebar)

        self.stack = QStackedWidget()
        row.addWidget(self.stack, 1)

        self.home = HomePage(controller)
        self.search = SearchPage(controller)
        self.timeline = TimelinePage(controller)
        self.statistics = StatisticsPage(controller)
        self.settings = SettingsPage(controller)
        self.pages: list[Page] = [
            self.home,
            self.search,
            self.timeline,
            self.statistics,
            self.settings,
        ]
        self.nav = QButtonGroup(self)
        self.nav.setExclusive(True)
        for index, name in enumerate(("Home", "Search", "Timeline", "Statistics", "Settings")):
            self.stack.addWidget(self.pages[index])
            button = QPushButton(name)
            button.setObjectName("nav")
            button.setCheckable(True)
            button.setShortcut(f"Ctrl+{index + 1}")
            button.setToolTip(f"{name} (Ctrl+{index + 1})")
            self.nav.addButton(button, index)
            side.addWidget(button)
        self.nav.idClicked.connect(self.show_page)
        side.addStretch()

        # The recording indicator is part of every page.
        self.state_label = label("", "section")
        side.addWidget(self.state_label)
        self.state_detail = label("", "muted", wrap=True)
        side.addWidget(self.state_detail)
        self.toggle = QPushButton()
        self.toggle.clicked.connect(lambda: controller.toggle_recording(self))
        side.addWidget(self.toggle)

        self.tray = SystemTray(controller)
        self.tray.open_requested.connect(self.reveal)
        self.tray.exit_requested.connect(self.quit)
        if self.tray.available():
            self.tray.icon.show()
        self.indicator = RecordingIndicator(controller)
        self.indicator.open_requested.connect(self.reveal)

        self.home.search_requested.connect(self._search)
        controller.status_changed.connect(self.show_status)
        controller.library_changed.connect(self._library_changed)
        controller.error.connect(self._show_error)
        controller.theme_changed.connect(self.change_theme)
        controller.notice.connect(self._show_notice)
        self.hotkey = GlobalHotkey(self.open_search)
        controller.settings_applied.connect(self.apply_hotkey)
        # Debounce so rapid captures do not rebuild a page repeatedly.
        self._refresh_timer = QTimer(self)
        self._refresh_timer.setSingleShot(True)
        self._refresh_timer.timeout.connect(self._refresh_live_page)

        self.show_status(controller.status)
        self.show_page(0)
        self.apply_hotkey()

    def show_page(self, index: int) -> None:
        self.nav.button(index).setChecked(True)
        page = self.pages[index]
        changed = self.stack.currentWidget() is not page
        self.stack.setCurrentWidget(page)
        page.refresh()
        if changed and self.isVisible():
            self._fade(page)

    def _fade(self, page: QWidget) -> None:
        effect = QGraphicsOpacityEffect(page)
        page.setGraphicsEffect(effect)
        animation = QPropertyAnimation(effect, b"opacity", effect)
        animation.setDuration(140)
        animation.setStartValue(0.3)
        animation.setEndValue(1.0)
        animation.setEasingCurve(QEasingCurve.Type.OutCubic)
        # Removing the effect afterwards keeps scrolling fast and text crisp.
        animation.finished.connect(lambda: page.setGraphicsEffect(None))
        animation.start()

    def _search(self, text: str) -> None:
        self.show_page(1)
        self.search.search_for(text)

    def apply_hotkey(self) -> None:
        settings = self.controller.app.settings.current
        wanted = settings.hotkey if settings.hotkey_enabled else ""
        if not self.hotkey.register(wanted):
            self._show_error(
                f"The shortcut {wanted} is used by another program. Choose another in Settings."
            )

    def open_search(self) -> None:
        """Show the window with the cursor in the search box."""
        self.reveal()
        self.show_page(1)
        self.search.query.setFocus()
        self.search.query.selectAll()

    def show_status(self, status: CaptureStatus) -> None:
        if status.detail == RESUMED and self.tray.available():
            self.tray.notify("The pause has ended. GhostTrace is recording again.")
        self.state_label.setText(f"● {STATE_NAME[status.state]}")
        self.state_label.setStyleSheet(f"color:{state_colour(status.state)};")
        self.state_detail.setText(status.detail)
        self.state_detail.setVisible(bool(status.detail))
        self.toggle.setText(
            {
                RecordingState.RECORDING: "Pause",
                RecordingState.PAUSED: "Resume",
                RecordingState.STOPPED: "Start recording",
            }[status.state]
        )
        self.setWindowIcon(app_icon(status.state))
        self._update_indicator()

    def _update_indicator(self) -> None:
        hidden = not self.isVisible() or self.isMinimized()
        if hidden and self.controller.status.state is RecordingState.RECORDING:
            self.indicator.show_in_corner()
        else:
            self.indicator.hide()

    def change_theme(self, name: str) -> None:
        if name == styles.current:
            return
        styles.apply_theme(QApplication.instance(), name)
        # These colours are set when drawn, so they have to be applied again.
        self.show_status(self.controller.status)
        self.tray.show_status(self.controller.status)
        self.search.redraw()

    def _library_changed(self) -> None:
        if self.isVisible() and not self.isMinimized() and not self._refresh_timer.isActive():
            self._refresh_timer.start(500)

    def _refresh_live_page(self) -> None:
        # Search and Timeline are not rebuilt under the user's cursor.
        page = self.stack.currentWidget()
        if page in (self.home, self.statistics):
            page.refresh()

    def _show_notice(self, message: str) -> None:
        self._show_error(message)  # shown in the same places

    def _show_error(self, message: str) -> None:
        if self.isVisible():
            self.statusBar().showMessage(message, 10_000)
        else:
            self.tray.notify(message)

    def reveal(self) -> None:
        self.showNormal()
        self.raise_()
        self.activateWindow()
        self.show_page(self.stack.currentIndex())
        self._update_indicator()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._update_indicator()

    def hideEvent(self, event) -> None:
        super().hideEvent(event)
        if not self._quitting:
            self._update_indicator()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange:
            self._update_indicator()

    def closeEvent(self, event) -> None:
        keep_running = (
            not self._quitting
            and self.controller.app.settings.current.minimize_to_tray
            and self.tray.available()
        )
        if keep_running:
            event.ignore()
            self.hide()
            if not self._told_about_tray:
                self._told_about_tray = True
                self.tray.notify(
                    "GhostTrace is still running in the system tray. "
                    "Use the tray menu to exit."
                )
            return
        event.accept()
        self.quit()

    def quit(self) -> None:
        if self._quitting:
            return
        self._quitting = True
        self.controller.app.capture.stop()
        self.hotkey.unregister()
        self.indicator.hide()
        self.tray.icon.hide()
        self.hide()
        forget_thumbnails()
        self.quit_requested.emit()
