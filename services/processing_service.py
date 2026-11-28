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

from config.settings import SettingsStore
from core.pipeline import ProcessingPipeline
from storage.library import Library
from storage.retention import apply_retention

log = logging.getLogger(__name__)

MAX_ATTEMPTS = 3
IDLE_WAIT_SECONDS = 2.0
MAINTENANCE_SECONDS = 600
SAVE_EVERY = 20


class ProcessingService:
    def __init__(
        self,
        library: Library,
        settings: SettingsStore,
        pipeline: ProcessingPipeline,
        *,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.library = library
        self.settings = settings
        self.pipeline = pipeline
        self.on_error = on_error or (lambda message: None)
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

    def process_next(self) -> bool:
        """Process one memory. Returns False when there was nothing to do."""
        db = self.library.db
        memory = db.next_pending()
        if memory is None:
            memory = db.next_unindexed() if self.pipeline.embedder.available() else None
            if memory is None:
                return False
            done = self.pipeline.index(memory)
            self._count_saved()
            return done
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
