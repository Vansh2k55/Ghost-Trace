"""The memory library: the only place that changes rows, files and vectors together.

Ordering rules that keep the three consistent if the process dies mid-operation:

* adding:   write the file, then insert the row (a stray file is swept later);
* indexing: commit chunks to SQLite, then add them to FAISS (reconciled on start);
* deleting: delete the rows, then the files and vectors (same recovery paths).
"""

from __future__ import annotations

import logging
import shutil
import threading
from pathlib import Path
from typing import Sequence

import numpy as np
from PIL import Image

from storage.database import Database, MemoryFilter
from storage.screenshot_store import ScreenshotStore
from storage.vector_store import VectorStore

log = logging.getLogger(__name__)


class Library:
    def __init__(self, data_dir: Path, dimension: int = 384) -> None:
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.db = Database(self.data_dir / "ghosttrace.db")
        self.screenshots = ScreenshotStore(self.data_dir)
        self.vectors = VectorStore(self.data_dir / "vectors.faiss", dimension)
        # Serialises mutations so a delete cannot race with OCR rewriting a file.
        self.lock = threading.RLock()
        self.revision = 0  # bumped on every visible change; the UI polls it

    def open(self) -> None:
        with self.lock:
            orphans = self.screenshots.remove_orphans(self.db.image_paths())
            if orphans:
                log.info("Removed %d orphaned screenshot files", orphans)
            missing = [
                memory_id
                for memory_id in self.db.memory_ids()
                if (memory := self.db.get_memory(memory_id))
                and not self.screenshots.resolve(memory.image_path).exists()
            ]
            if missing:
                log.warning("Removing %d memories whose screenshot is missing", len(missing))
                self.db.delete_memories(missing)
            if self.vectors.open(self.db):
                log.info("Vector index rebuilt from the database")

    def close(self) -> None:
        with self.lock:
            if self.db.closed:
                return
            self.vectors.save()
            self.db.checkpoint()
            self.db.close()

    def add_capture(
        self,
        image: Image.Image,
        *,
        captured_at: float,
        app_name: str,
        process_name: str,
        window_title: str,
        quality: int,
        phash: str = "",
        changed_ratio: float = 1.0,
    ) -> int:
        with self.lock:
            path, size = self.screenshots.save(image, captured_at, quality)
            try:
                memory_id = self.db.insert_memory(
                    captured_at=captured_at,
                    app_name=app_name,
                    process_name=process_name,
                    window_title=window_title,
                    image_path=path,
                    image_bytes=size,
                    width=image.width,
                    height=image.height,
                    phash=phash,
                    changed_ratio=changed_ratio,
                )
            except Exception:
                self.screenshots.delete(path)
                raise
            self.db.add_stats(captured_at, stored=1)
            self.revision += 1
            return memory_id

    def complete(
        self,
        memory_id: int,
        *,
        ocr_text: str,
        window_title: str,
        ocr_ms: float,
        redactions: int,
        redacted_image: Image.Image | None,
        quality: int,
        chunks: Sequence[str],
        embeddings: np.ndarray,
    ) -> bool:
        """Store processing results. Returns False if the memory no longer exists."""
        with self.lock:
            memory = self.db.get_memory(memory_id)
            if memory is None:
                return False
            size = memory.image_bytes
            if redacted_image is not None:
                size = self.screenshots.overwrite(memory.image_path, redacted_image, quality)
            vectors = np.asarray(embeddings, dtype=np.float32)
            ids = self.db.complete_memory(
                memory_id,
                ocr_text=ocr_text,
                window_title=window_title,
                ocr_ms=ocr_ms,
                redactions=redactions,
                image_bytes=size,
                chunks=[(text, vector.tobytes()) for text, vector in zip(chunks, vectors)],
            )
            if ids is None:
                return False
            self.vectors.add(ids, vectors[: len(ids)])
            self.revision += 1
            return True

    def delete(self, memory_ids: Sequence[int], compact: bool = True) -> int:
        with self.lock:
            paths, chunk_ids = self.db.delete_memories(list(memory_ids))
            for path in paths:
                self.screenshots.delete(path)
            self.vectors.remove(chunk_ids)
            if paths:
                self.vectors.save()
                if compact:
                    self.db.checkpoint()
                self.screenshots.prune_empty_folders()
                self.revision += 1
            return len(paths)

    def delete_matching(self, filters: MemoryFilter) -> int:
        with self.lock:
            return self.delete(self.db.memory_ids(filters))

    def clear(self) -> None:
        """Delete every memory and all statistics."""
        with self.lock:
            self.db.clear_all()
            self.vectors.clear()
            self.vectors.save()
            shutil.rmtree(self.screenshots.root, ignore_errors=True)
            self.screenshots.root.mkdir(parents=True, exist_ok=True)
            self.db.compact()
            self.revision += 1

    def storage_bytes(self) -> int:
        """Total size of screenshots, database and vector index.

        The write-ahead log is excluded: it is temporary, and counting it could
        make the storage limit delete memories that fit within it.
        """
        total = self.db.total_image_bytes()
        for name in ("ghosttrace.db", "vectors.faiss"):
            try:
                total += (self.data_dir / name).stat().st_size
            except FileNotFoundError:
                continue
        return total
