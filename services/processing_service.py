"""Background OCR and indexing.

The queue is the set of rows with status 'pending' in SQLite, so unfinished work
survives a restart. The capture service stops adding rows at the configured
limit, which bounds the queue.
"""

from __future__ import annotations

import logging
import threading
import time
from typing import Callable

import psutil

from config.settings import SettingsStore
from core.pipeline import ProcessingPipeline
from storage.database import MAX_INDEX_ATTEMPTS, Memory
from storage.library import Library
from storage.retention import apply_retention

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
IDLE_WAIT_SECONDS = 2.0
# On battery, work is postponed only until this share of the queue limit is used.
BATTERY_BACKLOG_SHARE = 0.8
MAINTENANCE_SECONDS = 600
SAVE_EVERY = 20


def running_on_battery() -> bool:
    battery = psutil.sensors_battery()
    return battery is not None and battery.power_plugged is False


class ProcessingService:
    def __init__(
        self,
        library: Library,
        settings: SettingsStore,
        pipeline: ProcessingPipeline,
        *,
        on_error: Callable[[str], None] | None = None,
        on_battery: Callable[[], bool] | None = None,
    ) -> None:
        self.library = library
        self.settings = settings
        self.pipeline = pipeline
        self.on_error = on_error or (lambda message: None)
        self.on_battery = on_battery or running_on_battery
        self._wake = threading.Event()
        self._shutdown = threading.Event()
        self._thread: threading.Thread | None = None
        self._unsaved = 0
        self._last_maintenance = 0.0

    def launch(self) -> None:
        self._thread = threading.Thread(target=self._run, name="processing", daemon=True)
        self._thread.start()

    def notify(self) -> None:
        self._wake.set()

    def request_maintenance(self) -> None:
        self._last_maintenance = 0.0
        self._wake.set()

    def shutdown(self) -> None:
        self._shutdown.set()
        self._wake.set()
        if self._thread:
            self._thread.join(timeout=60)

    @property
    def alive(self) -> bool:
        return bool(self._thread and self._thread.is_alive())

    def _run(self) -> None:
        while not self._shutdown.is_set():
            try:
                self.maintain()
                worked = self.process_next()
            except Exception as error:  # keep the worker alive, but report it
                log.exception("Background processing failed")
                self.on_error(str(error))
                self._shutdown.wait(10)
                continue
            if not worked:
                self._save_index()
                self._wake.wait(IDLE_WAIT_SECONDS)
                self._wake.clear()
        self._save_index()

    def maintain(self) -> None:
        """Apply retention periodically."""
        now = time.monotonic()
        if self._last_maintenance and now - self._last_maintenance < MAINTENANCE_SECONDS:
            return
        self._last_maintenance = now
        apply_retention(self.library, self.settings.current)

    def deferred(self) -> bool:
        """True while recognition is waiting for mains power."""
        settings = self.settings.current
        if not settings.delay_ocr_on_battery or not self.on_battery():
            return False
        # Capture stops when the queue is full, so drain it before that happens.
        return self.library.db.pending_count() < settings.max_pending_ocr * BATTERY_BACKLOG_SHARE

    def process_next(self) -> bool:
        """Process one memory. Returns False when there was nothing to do."""
        if self.deferred():
            return False
        db = self.library.db
        memory = db.next_pending()
        if memory is None:
            memory = db.next_unindexed() if self.pipeline.embedder.available() else None
            if memory is None:
                return False
            return self._index(memory)
        if memory.attempts >= MAX_ATTEMPTS:
            self._discard(memory.id, memory.captured_at)
            return True
        # Counted before running so an image that crashes the process is not retried forever.
        db.record_attempt(memory.id)
        try:
            self.pipeline.process(memory, self.settings.current)
        except Exception as error:
            log.exception("Processing failed for memory %d", memory.id)
            if memory.attempts + 1 >= MAX_ATTEMPTS:
                self._discard(memory.id, memory.captured_at)
                self.on_error(f"A screenshot could not be processed: {error}")
            self._shutdown.wait(1)
            return True
        self._count_saved()
        return True

    def _index(self, memory: Memory) -> bool:
        """Add missing embeddings, giving up on a memory after repeated failures.

        Its text stays searchable by keyword either way.
        """
        db = self.library.db
        db.record_index_attempt(memory.id)
        try:
            self.pipeline.index(memory)
        except Exception as error:
            log.exception("Indexing failed for memory %d", memory.id)
            if memory.index_attempts + 1 >= MAX_INDEX_ATTEMPTS:
                self.on_error(f"A memory can only be searched by exact words: {error}")
            self._shutdown.wait(1)
            return True
        self._count_saved()
        return True

    def _discard(self, memory_id: int, captured_at: float) -> None:
        # Without OCR the image cannot be checked for secrets, so it is not kept.
        if self.library.delete([memory_id]):
            self.library.db.add_stats(captured_at, stored=-1, ocr_failed=1)

    def _count_saved(self) -> None:
        self._unsaved += 1
        if self._unsaved >= SAVE_EVERY:
            self._save_index()

    def _save_index(self) -> None:
        self.library.vectors.save()
        self._unsaved = 0
