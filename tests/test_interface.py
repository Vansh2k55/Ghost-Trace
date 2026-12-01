"""Interface tests. Windows are never shown on screen; no screen is captured."""

from __future__ import annotations

import time

import pytest
from PySide6.QtCore import QCoreApplication, Qt
from PySide6.QtWidgets import QApplication, QLineEdit, QMessageBox, QPushButton

from config.settings import SettingsStore
from core.window_detector import WindowInfo
from services.application import Application
from services.capture_service import Desktop, RecordingState
from ui.controller import Controller, Signals
from ui.main_window import MainWindow
from ui.screenshot_viewer import ScreenshotViewer, matching_boxes
from ui.styles import apply_theme
from ui.widgets import MemoryCard, forget_thumbnails

from conftest import FakeEmbedder, FakeOcr, frame


@pytest.fixture(scope="session")
def qt():
    app = QApplication.instance() or QApplication([])
    app.setStyle("Fusion")
    return app


def wait_until(condition, timeout: float = 10.0) -> None:
    deadline = time.monotonic() + timeout
    while not condition():
        if time.monotonic() > deadline:
            raise AssertionError("Timed out waiting for the interface")
        QCoreApplication.processEvents()
        time.sleep(0.01)


def no_window() -> WindowInfo | None:
    return None


@pytest.fixture
def window(qt, tmp_path):
    store = SettingsStore(tmp_path / "settings.json")
    store.current.storage_dir = str(tmp_path / "data")
    store.current.consent_given = True
    store.current.hotkey_enabled = False
    desktop = Desktop(no_window, lambda: False, lambda: 0.0, lambda w: [], lambda: None)
    apply_theme(qt, "dark")
    signals = Signals()
    application = Application(
        store, embedder=FakeEmbedder(), ocr=FakeOcr("quarterly revenue report\nsecond line"),
        desktop=desktop, on_status=signals.status.emit, on_error=signals.error.emit,
    )
    controller = Controller(signals, application)
    main = MainWindow(controller)
    main.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    main.indicator.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    main.tray.icon.hide()
    yield main
    main.quit()
    controller.shutdown()
    main.deleteLater()
    forget_thumbnails()


def add_memory(window, *, title="Report", when=None, url="") -> int:
    app = window.controller.app
    memory_id = app.library.add_capture(
        frame(2), captured_at=time.time() if when is None else when, app_name="Google Chrome",
        process_name="chrome.exe", window_title=title, quality=80, url=url,
    )
    app.processing.pipeline.process(app.library.db.get_memory(memory_id), app.settings.current)
    return memory_id


def cards(page) -> list[MemoryCard]:
    return [c for c in page.findChildren(MemoryCard) if not c.isHidden()]


@pytest.mark.parametrize("theme", ["dark", "light"])
def test_settings_values_are_visible_in_both_themes(qt, window, theme):
    apply_theme(qt, theme)
    window.show()
    window.show_page(4)
    QCoreApplication.processEvents()
    page = window.settings
    for spin in (page.interval, page.idle, page.threshold, page.quality, page.compress, page.port):
        editor = spin.findChild(QLineEdit)
        assert editor.width() > 100 and editor.text(), spin


def test_saving_settings_applies_them(window, monkeypatch):
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: QMessageBox.StandardButton.Yes)
    window.show_page(4)
    page = window.settings
    page.battery.setChecked(True)
    page.compress.setValue(14)
    page.link_enabled.setChecked(True)
    page.port.setValue(48123)
    page._save()
    settings = window.controller.app.settings.current
    assert settings.delay_ocr_on_battery and settings.compress_after_days == 14
    assert len(settings.browser_link_token) > 20 and page.token.text() == settings.browser_link_token
    assert window.controller.app.browser_link.port == 48123
    page.link_enabled.setChecked(False)
    page._save()
    assert window.controller.app.browser_link is None


def test_home_timeline_statistics_and_search_show_memories(window):
    add_memory(window)
    window.show_page(0)
    wait_until(lambda: window.home.memories.value.text() == "1" and len(cards(window.home)) == 1)
    window.show_page(2)
    wait_until(lambda: window.timeline.summary.text() == "1 memories")
    assert len(cards(window.timeline)) == 1
    window.show_page(3)
    wait_until(lambda: window.statistics.cards["retained"].value.text() == "1")
    window._search("revenue")
    wait_until(lambda: len(cards(window.search)) == 1)


def test_pinned_filter(window):
    first = add_memory(window, title="a")
    add_memory(window, title="b")
    window.controller.app.library.set_pinned(first, True)
    window.show_page(2)
    window.timeline.filters.pinned.setChecked(True)
    wait_until(lambda: window.timeline.summary.text() == "1 memories")


def test_viewer_pin_link_highlight_and_nearby_moments(window):
    now = time.time()
    far = add_memory(window, title="far", when=now - 3600)
    near = add_memory(window, title="near", when=now - 60)
    target = add_memory(window, title="target", when=now, url="https://example.com/a")
    viewer = ScreenshotViewer(window.controller, [target], target, window, terms=["revenue"])
    library = window.controller.app.library
    assert matching_boxes(library.db.get_memory(target), ["revenue"]) == [(10, 10, 300, 30)]
    assert not viewer.link.isHidden() and not viewer.next.isEnabled()

    viewer.pin.click()
    wait_until(lambda: viewer.pin.text() == "★ Unpin")
    assert library.db.get_memory(target).pinned

    viewer.around.click()
    assert viewer.ids == [near, target] and far not in viewer.ids
    viewer.previous.click()
    assert viewer.title.text() == "near" and viewer.link.isHidden()
    viewer.deleteLater()


def test_delete_last_minutes_asks_first(window, monkeypatch):
    recent = add_memory(window)
    older = add_memory(window, when=time.time() - 3600)
    db = window.controller.app.library.db
    answers = [QMessageBox.StandardButton.No, QMessageBox.StandardButton.Yes]
    monkeypatch.setattr(QMessageBox, "warning", lambda *a, **k: answers.pop(0))
    window.home.forget.click()
    assert db.get_memory(recent)
    window.home.forget.click()
    wait_until(lambda: db.get_memory(recent) is None)
    assert db.get_memory(older)


def test_timed_pause_from_menu_resumes(window):
    capture = window.controller.app.capture
    capture.start()
    actions = window.home.pause_for.menu().actions()
    actions[0].trigger()
    QCoreApplication.processEvents()
    assert capture.status.state is RecordingState.PAUSED
    assert "resumes at" in window.home.detail.text()
    assert not capture.resume_if_due(time.time() + 14 * 60)
    assert capture.resume_if_due(time.time() + 16 * 60)
    assert capture.status.state is RecordingState.RECORDING


@pytest.mark.parametrize("action", ["stop", "pause"])
def test_timed_pause_is_cancelled(window, action):
    capture = window.controller.app.capture
    capture.start()
    capture.pause(15)
    getattr(capture, action)()
    assert not capture.resume_if_due(time.time() + 3600)
    assert capture.status.state is not RecordingState.RECORDING


def test_tray_offers_pause_and_delete(window):
    texts = [action.text() for action in window.tray.menu.actions()]
    assert "Pause for" in texts and any(t.startswith("Delete last 15") for t in texts)
    assert window.findChildren(QPushButton)


def test_hotkey_message_opens_search(qt, window):
    import ctypes

    from ui.hotkey import HOTKEY_ID, WM_HOTKEY, parse

    assert parse("Ctrl+Alt+G")[1] == ord("G") and parse("Ctrl+Shift+F9")[1] == 0x78
    window.show_page(0)
    thread = ctypes.windll.kernel32.GetCurrentThreadId()
    assert ctypes.windll.user32.PostThreadMessageW(thread, WM_HOTKEY, HOTKEY_ID, 0)
    wait_until(lambda: window.stack.currentWidget() is window.search)
