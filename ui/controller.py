"""Bridge between background services and the Qt thread."""

from __future__ import annotations

import logging
from concurrent.futures import Future, ThreadPoolExecutor
from typing import Any, Callable, Sequence

from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtWidgets import QMessageBox, QWidget

from services.application import Application
from services.capture_service import CaptureStatus, RecordingState
from storage.database import MemoryFilter

log = logging.getLogger(__name__)

PAUSE_CHOICES = (("15 minutes", 15), ("1 hour", 60))
RECENT_DELETE_MINUTES = 15

CONSENT_TEXT = (
    "While recording, GhostTrace takes a screenshot of the active window at a regular "
    "interval, but only for the applications on your allowed list (by default Google "
    "Chrome and Visual Studio Code). It reads the text in those screenshots so you can "
    "search them.\n\n"
    "Everything stays on this computer. Nothing is uploaded. {encryption}\n\n"
    "Passwords, keys and card numbers are redacted on a best-effort basis. Redaction "
    "cannot be guaranteed to catch every sensitive item. Private browsing windows may "
    "not be detected, so pause recording before viewing anything sensitive.\n\n"
    "Enable recording?"
)


def consent_text(encrypted: bool) -> str:
    state = (
        "Stored data is encrypted for your Windows account."
        if encrypted
        else "Stored data is NOT encrypted unless you turn encryption on in Settings."
    )
    return CONSENT_TEXT.format(encryption=state)


class Signals(QObject):
    """Emitted from worker threads; Qt delivers them on the UI thread."""

    status = Signal(object)
    error = Signal(str)
    finished = Signal(object, object)  # callback, future


class Controller(QObject):
    status_changed = Signal(object)
    library_changed = Signal()
    theme_changed = Signal(str)
    settings_applied = Signal()
    error = Signal(str)
    notice = Signal(str)

    def __init__(self, signals: Signals, app: Application) -> None:
        super().__init__()
        self.app = app
        self._signals = signals
        signals.status.connect(self.status_changed)
        signals.error.connect(self.error)
        signals.finished.connect(self._deliver)
        # Plain Python threads, so SQLite's per-thread connections are reused.
        self._pool = ThreadPoolExecutor(max_workers=3, thread_name_prefix="ui-task")
        self._revision = app.library.revision
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._poll)
        self._timer.start(1500)

    def _poll(self) -> None:
        if self.app.library.revision != self._revision:
            self._revision = self.app.library.revision
            self.library_changed.emit()

    def run(
        self,
        work: Callable[[], Any],
        done: Callable[[Any], None],
        failed: Callable[[str], None] | None = None,
    ) -> None:
        """Run ``work`` off the UI thread, then call ``done`` back on it."""

        def callback(future: Future) -> None:
            try:
                result = future.result()
            except Exception as problem:
                log.exception("Background task failed")
                (failed or self.error.emit)(str(problem))
                return
            done(result)

        future = self._pool.submit(work)
        future.add_done_callback(lambda f: self._signals.finished.emit(callback, f))

    def _deliver(self, callback: Callable[[Future], None], future: Future) -> None:
        try:
            callback(future)
        except RuntimeError:
            # The widget waiting for this result has already been destroyed.
            log.debug("Dropped a result for a closed widget", exc_info=True)

    # -- recording ----------------------------------------------------------

    @property
    def status(self) -> CaptureStatus:
        return self.app.capture.status

    def start_recording(self, parent: QWidget | None = None) -> None:
        settings = self.app.settings.current
        if not settings.consent_given:
            answer = QMessageBox.question(
                parent,
                "Enable screen recording",
                consent_text(self.app.library.encrypted),
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No,
            )
            if answer != QMessageBox.StandardButton.Yes:
                return
            settings.consent_given = True
            self.app.settings.save()
        self.app.capture.start()

    def toggle_recording(self, parent: QWidget | None = None) -> None:
        if self.status.state is RecordingState.RECORDING:
            self.app.capture.pause()
        else:
            self.start_recording(parent)

    def pause_recording(self, minutes: int | None = None) -> None:
        self.app.capture.pause(minutes)

    def stop_recording(self) -> None:
        self.app.capture.stop()

    # -- settings -----------------------------------------------------------

    def apply_settings(self) -> str:
        """Save and apply settings. Returns a problem to show, or an empty string."""
        problem = self.app.settings_changed()
        self.theme_changed.emit(self.app.settings.current.theme)
        self.settings_applied.emit()
        return problem

    # -- deletion -----------------------------------------------------------

    def confirm_delete_recent(
        self, parent: QWidget | None = None, done: Callable[[int], None] | None = None
    ) -> None:
        answer = QMessageBox.warning(
            parent,
            "Delete recent memories",
            f"Permanently delete everything captured in the last {RECENT_DELETE_MINUTES} "
            "minutes, including pinned memories? This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer == QMessageBox.StandardButton.Yes:
            self.delete_recent(RECENT_DELETE_MINUTES, done)

    def delete_recent(self, minutes: int, done: Callable[[int], None] | None = None) -> None:
        def finished(count: int) -> None:
            self.notice.emit(f"Deleted {count:,} recent memories.")
            if done:
                done(count)

        self.run(lambda: self.app.delete_recent(minutes), finished)

    def set_pinned(self, memory_id: int, pinned: bool, done: Callable[[bool], None]) -> None:
        self.run(lambda: self.app.library.set_pinned(memory_id, pinned), done)

    def delete(self, ids: Sequence[int], done: Callable[[int], None] | None = None) -> None:
        self.run(lambda: self.app.library.delete(ids), done or (lambda count: None))

    def delete_matching(self, filters: MemoryFilter, done: Callable[[int], None]) -> None:
        def work() -> int:
            count = self.app.library.delete_matching(filters)
            if count:
                self.app.library.db.compact()
            return count

        self.run(work, done)

    def clear_all(self, done: Callable[[None], None]) -> None:
        self.app.capture.stop()
        self.run(self.app.clear_data, done)

    def shutdown(self) -> None:
        self._timer.stop()
        self._pool.shutdown(wait=True, cancel_futures=True)
        self.app.shutdown()
