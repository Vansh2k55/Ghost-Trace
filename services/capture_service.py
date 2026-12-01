"""Periodic capture of the active window on a background thread."""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass
from enum import Enum
from typing import Callable, Protocol

from PIL import Image

from config.settings import SettingsStore
from core.capture import mask_areas
from core.deduplication import Deduplicator
from core.privacy import Verdict, check_window, redact_text
from core.window_detector import Rect, WindowInfo
from services.browser_link import Tab
from storage.library import Library

log = logging.getLogger(__name__)

MIN_WINDOW_SIZE = 200
MAX_COVERED_FRACTION = 0.6


class RecordingState(str, Enum):
    STOPPED = "stopped"
    RECORDING = "recording"
    PAUSED = "paused"


class Result(str, Enum):
    STORED = "stored"
    DUPLICATE = "duplicate"
    NOT_RECORDING = "not recording"
    LOCKED = "screen locked"
    IDLE = "user inactive"
    NO_WINDOW = "no capturable window"
    SKIPPED = "window not captured"
    BACKLOG = "waiting for text processing"
    CHANGED = "window changed during capture"


class Grabber(Protocol):
    def grab(self, rect: Rect) -> tuple[Image.Image, Rect] | None: ...

    def close(self) -> None: ...


@dataclass(frozen=True)
class Desktop:
    """Operating system queries, injectable so the service can be tested."""

    foreground: Callable[[], WindowInfo | None]
    locked: Callable[[], bool]
    idle_seconds: Callable[[], float]
    overlapping: Callable[[WindowInfo], list[Rect]]
    grabber: Callable[[], Grabber]

    @classmethod
    def windows(cls) -> Desktop:
        from core import window_detector
        from core.capture import ScreenGrabber

        window_detector.enable_dpi_awareness()
        return cls(
            foreground=window_detector.foreground_window,
            locked=window_detector.is_workstation_locked,
            idle_seconds=window_detector.idle_seconds,
            overlapping=window_detector.overlapping_rects,
            grabber=ScreenGrabber,
        )


@dataclass(frozen=True)
class CaptureStatus:
    state: RecordingState
    detail: str = ""


class Tabs(Protocol):
    """Browser tabs reported by the optional extension."""

    def lookup(self, process_name: str, window_title: str) -> Tab | None: ...


# A timed pause is re-checked at least this often, in case the computer slept.
RESUME_CHECK_SECONDS = 5.0
# Status detail announcing that a timed pause has ended.
RESUMED = "resumed automatically"


class CaptureService:
    def __init__(
        self,
        library: Library,
        settings: SettingsStore,
        desktop: Desktop,
        *,
        on_status: Callable[[CaptureStatus], None] | None = None,
        on_stored: Callable[[], None] | None = None,
        tabs: Tabs | None = None,
    ) -> None:
        self.library = library
        self.settings = settings
        self.desktop = desktop
        self.tabs = tabs
        self._resume_at: float | None = None  # end of a timed pause
        self.deduplicator = Deduplicator()
        self.on_status = on_status or (lambda status: None)
        self.on_stored = on_stored or (lambda: None)
        self._state = RecordingState.STOPPED
        self._detail = ""
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._shutdown = threading.Event()
        self._thread: threading.Thread | None = None
        self._grabber: Grabber | None = None

    # -- controls (any thread) ----------------------------------------------

    @property
    def status(self) -> CaptureStatus:
        with self._lock:
            return CaptureStatus(self._state, self._detail)

    def start(self) -> None:
        """Begin or resume recording."""
        if not self.settings.current.consent_given:
            raise PermissionError("Recording has not been enabled by the user")
        self._set_state(RecordingState.RECORDING)

    def pause(self, minutes: int | None = None, now: float | None = None) -> None:
        """Pause until resumed, or for ``minutes`` after which recording restarts."""
        now = time.time() if now is None else now
        with self._lock:
            if self._state is RecordingState.STOPPED:
                return
            resume_at = None if minutes is None else now + minutes * 60
        detail = ""
        if resume_at is not None:
            detail = f"resumes at {time.strftime('%H:%M', time.localtime(resume_at))}"
        self._set_state(RecordingState.PAUSED, detail, resume_at)

    def resume_if_due(self, now: float | None = None) -> bool:
        """End a timed pause whose time is up. Returns True if recording restarted."""
        now = time.time() if now is None else now
        with self._lock:
            if (
                self._state is not RecordingState.PAUSED
                or self._resume_at is None
                or now < self._resume_at
                or not self.settings.current.consent_given
            ):
                return False
            self._set_state(RecordingState.RECORDING, RESUMED)
        return True

    def stop(self) -> None:
        self._set_state(RecordingState.STOPPED)
        self.deduplicator.clear()

    def reschedule(self) -> None:
        """Apply a new capture interval immediately."""
        self._wake.set()

    def _set_state(
        self, state: RecordingState, detail: str = "", resume_at: float | None = None
    ) -> None:
        with self._lock:
            changed = (state, resume_at) != (self._state, self._resume_at)
            self._state = state
            self._detail = detail
            self._resume_at = resume_at
        if changed:
            self.on_status(CaptureStatus(state, detail))
            self._wake.set()

    def _set_detail(self, detail: str) -> None:
        with self._lock:
            if detail == self._detail or self._state is not RecordingState.RECORDING:
                return
            self._detail = detail
            status = CaptureStatus(self._state, detail)
        self.on_status(status)

    # -- thread -------------------------------------------------------------

    def launch(self) -> None:
        self._thread = threading.Thread(target=self._run, name="capture", daemon=True)
        self._thread.start()

    def shutdown(self) -> None:
        self.stop()
        self._shutdown.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=10)

    def _run(self) -> None:
        try:
            while not self._shutdown.is_set():
                self.resume_if_due()
                recording = self.status.state is RecordingState.RECORDING
                if recording:
                    timeout = self.settings.current.capture_interval_seconds
                elif self._resume_at is not None:
                    timeout = RESUME_CHECK_SECONDS
                else:
                    timeout = None
                woken = self._wake.wait(timeout)
                self._wake.clear()
                if self._shutdown.is_set():
                    break
                if woken:
                    # Let the user switch from GhostTrace to the target window first.
                    if self._wake.wait(1.0):
                        continue
                try:
                    self.tick()
                except Exception:
                    log.exception("Screen capture failed")
                    self._close_grabber()  # recreated on the next attempt
                    self._set_detail("capture error (see log)")
        finally:
            self._close_grabber()

    def _close_grabber(self) -> None:
        if self._grabber is not None:
            self._grabber.close()
            self._grabber = None

    # -- one capture --------------------------------------------------------

    def tick(self, now: float | None = None) -> Result:
        """Capture once. Public so tests can drive the service deterministically."""
        result = self._capture(time.time() if now is None else now)
        quiet = {Result.STORED, Result.DUPLICATE, Result.NOT_RECORDING, Result.CHANGED}
        self._set_detail("" if result in quiet else result.value)
        return result

    def _capture(self, now: float) -> Result:
        if self.status.state is not RecordingState.RECORDING:
            return Result.NOT_RECORDING
        settings = self.settings.current
        if self.desktop.locked():
            return Result.LOCKED
        if self.desktop.idle_seconds() >= settings.idle_timeout_seconds:
            return Result.IDLE
        window = self.desktop.foreground()
        if window is None or min(window.width, window.height) < MIN_WINDOW_SIZE:
            return Result.NO_WINDOW
        if check_window(window.process_name, window.title, settings) is not Verdict.ALLOWED:
            return Result.SKIPPED
        tab = self._tab(window)
        if tab is not None and tab.private:
            return Result.SKIPPED
        if self.library.db.pending_count() >= settings.max_pending_ocr:
            self.library.db.add_stats(now, skipped_backlog=1)
            return Result.BACKLOG

        if self._grabber is None:
            self._grabber = self.desktop.grabber()
        covered_before = self.desktop.overlapping(window)
        grabbed = self._grabber.grab(window.rect)
        if grabbed is None:
            return Result.NO_WINDOW
        image, area = grabbed
        # Discard the frame if the user switched window or tab while grabbing.
        after = self.desktop.foreground()
        if after is None or (after.hwnd, after.title, after.rect) != (
            window.hwnd,
            window.title,
            window.rect,
        ):
            return Result.CHANGED
        covered = covered_before + self.desktop.overlapping(window)
        if mask_areas(image, area, covered) > MAX_COVERED_FRACTION:
            return Result.SKIPPED

        with self._lock:
            # The user may have pressed pause or stop during the grab.
            if self._state is not RecordingState.RECORDING:
                return Result.NOT_RECORDING
            # Looked up again: a report may have arrived during the grab.
            tab = self._tab(window)
            if tab is not None and tab.private:
                return Result.SKIPPED
            return self._store(image, window, now, tab.url if tab else "")

    def _tab(self, window: WindowInfo) -> Tab | None:
        if self.tabs is None or not self.settings.current.browser_link_enabled:
            return None
        return self.tabs.lookup(window.process_name, window.title)

    def _store(
        self, image: Image.Image, window: WindowInfo, now: float, url: str = ""
    ) -> Result:
        settings = self.settings.current
        key = window.process_name.lower()
        app_name = settings.allowed_apps.get(key)
        if app_name is None:  # removed from the allowlist during this capture
            return Result.SKIPPED
        db = self.library.db
        db.add_stats(now, captured=1)
        decision = self.deduplicator.evaluate(
            key,
            image,
            now,
            min_changed_pixels=settings.dedup_min_changed_pixels,
            window_seconds=settings.dedup_window_minutes * 60,
        )
        if decision.is_duplicate and decision.matched_memory_id is not None:
            match = db.get_memory(decision.matched_memory_id)
            if match is not None:
                db.touch_memory(match.id, now)
                # Saved space is estimated as the size of the frame it matched.
                db.add_stats(now, duplicates=1, bytes_saved=match.image_bytes)
                return Result.DUPLICATE
            self.deduplicator.forget(decision.matched_memory_id)  # it was deleted
        title = redact_text(window.title) if settings.redact_sensitive else window.title
        memory_id = self.library.add_capture(
            image,
            captured_at=now,
            app_name=app_name,
            process_name=key,
            window_title=title,
            quality=settings.screenshot_quality,
            phash=str(decision.signature.phash),
            changed_ratio=decision.changed_ratio,
            url=url,
        )
        self.deduplicator.remember(key, memory_id, decision.signature, now)
        self.on_stored()
        return Result.STORED
