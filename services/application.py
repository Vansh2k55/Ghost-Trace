"""Wires storage, processing, search and capture together (no UI code)."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Callable

from config.settings import SettingsStore
from core.embeddings import Embedder, SentenceEmbedder
from core.ocr_engine import OcrEngine, RapidOcrEngine
from core.pipeline import ProcessingPipeline
from search.hybrid_search import SearchEngine
from services.capture_service import CaptureService, CaptureStatus, Desktop
from services.processing_service import ProcessingService
from storage.library import Library

log = logging.getLogger(__name__)

_DATA_ITEMS = ("ghosttrace.db", "ghosttrace.db-wal", "ghosttrace.db-shm", "vectors.faiss",
               "screenshots")


class Application:
    def __init__(
        self,
        settings: SettingsStore,
        *,
        embedder: Embedder | None = None,
        ocr: OcrEngine | None = None,
        desktop: Desktop | None = None,
        on_status: Callable[[CaptureStatus], None] | None = None,
        on_error: Callable[[str], None] | None = None,
    ) -> None:
        self.settings = settings
        self.startup_warning = migrate_storage(settings)
        self.embedder = embedder or SentenceEmbedder()
        self.library = Library(settings.current.data_dir, self.embedder.dimension)
        self.library.open()
        self.search = SearchEngine(self.library, self.embedder)
        pipeline = ProcessingPipeline(self.library, ocr or RapidOcrEngine(), self.embedder)
        self.processing = ProcessingService(
            self.library, settings, pipeline, on_error=on_error
        )
        self.capture = CaptureService(
            self.library,
            settings,
            desktop or Desktop.windows(),
            on_status=on_status,
            on_stored=self.processing.notify,
        )
        self._closed = False

    def launch(self) -> None:
        self.processing.launch()
        self.capture.launch()
        current = self.settings.current
        if current.auto_start_recording and current.consent_given:
            self.capture.start()

    def settings_changed(self) -> None:
        self.settings.save()
        self.capture.reschedule()
        self.processing.request_maintenance()

    def clear_data(self) -> None:
        self.capture.stop()
        self.library.clear()
        self.capture.deduplicator.clear()

    def shutdown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self.capture.shutdown()
        self.processing.shutdown()
        if self.processing.alive:
            # Closing the database under a running worker would be unsafe; every
            # write is transactional, so exiting now loses nothing committed.
            log.warning("Processing did not finish in time; leaving the database open")
            return
        self.library.close()


def validate_new_storage(current: Path, chosen: Path) -> str:
    """Return why ``chosen`` cannot become the storage folder, or an empty string."""
    current, chosen = current.resolve(), chosen.resolve()
    if chosen == current:
        return "That folder is already in use."
    if chosen.is_relative_to(current) or current.is_relative_to(chosen):
        return "The new folder cannot be inside the current one, or contain it."
    if chosen.exists() and any(chosen.iterdir()):
        return "Choose an empty folder."
    return ""


def migrate_storage(settings: SettingsStore) -> str:
    """Move data to a newly chosen folder before the database is opened.

    Everything is copied first and the originals are removed only afterwards, so
    a failure leaves the old location intact and in use. Only GhostTrace's own
    files are touched.
    """
    current = settings.current
    if not current.previous_storage_dir:
        return ""
    source = Path(current.previous_storage_dir)
    target = current.data_dir
    if source.resolve() != target.resolve() and (source / "ghosttrace.db").exists():
        try:
            target.mkdir(parents=True, exist_ok=True)
            for name in _DATA_ITEMS:
                item = source / name
                if item.is_dir():
                    shutil.copytree(item, target / name, dirs_exist_ok=True)
                elif item.exists():
                    shutil.copy2(item, target / name)
        except OSError as error:
            log.exception("Could not move stored data")
            current.storage_dir = str(source)
            current.previous_storage_dir = ""
            settings.save()
            return f"Stored data could not be moved, so the old folder is still used: {error}"
        current.previous_storage_dir = ""
        settings.save()
        leftovers = False
        for name in _DATA_ITEMS:
            item = source / name
            try:
                if item.is_dir():
                    shutil.rmtree(item)
                else:
                    item.unlink(missing_ok=True)
            except OSError:
                log.warning("Could not remove old data", exc_info=True)
                leftovers = True
        if leftovers:
            return f"Data was moved, but some old files remain in {source}. Delete them manually."
        return ""
    current.previous_storage_dir = ""
    settings.save()
    return ""
