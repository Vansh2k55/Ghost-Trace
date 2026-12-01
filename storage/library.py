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

from storage import encryption
from storage.database import Database, MemoryFilter
from storage.screenshot_store import ScreenshotStore, encode_webp
from storage.vector_store import VectorStore

log = logging.getLogger(__name__)

DELETE_BATCH = 200


class Library:
    def __init__(self, data_dir: Path, dimension: int = 384, encrypt: bool = False) -> None:
        """``encrypt`` converts existing data if needed, in either direction."""
        self.data_dir = Path(data_dir)
        key, cipher = encryption.prepare(self.data_dir, encrypt)
        self.encrypted = key is not None
        self.db = Database(self.data_dir / "ghosttrace.db", key)
        self.screenshots = ScreenshotStore(self.data_dir, cipher)
        self.vectors = VectorStore(self.data_dir / "vectors.faiss", dimension, cipher)
        # Serialises mutations so a delete cannot race with OCR rewriting a file.
        self.lock = threading.RLock()
        self.revision = 0  # bumped on every visible change; the UI polls it

    def open(self) -> None:
        with self.lock:
            rows = self.db.memory_files()
            files = self.screenshots.all_files()
            orphans = self.screenshots.remove_orphans({path for _, path in rows}, files)
            if orphans:
                log.info("Removed %d orphaned screenshot files", orphans)
            present = set(files)
            missing = [memory_id for memory_id, path in rows if path not in present]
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
        url: str = "",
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
                    url=url,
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
        ocr_boxes: str = "",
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
                ocr_boxes=ocr_boxes,
            )
            if ids is None:
                return False
            self.vectors.add(ids, vectors[: len(ids)])
            self.revision += 1
            return True

    def set_pinned(self, memory_id: int, pinned: bool) -> bool:
        """Pinned memories are exempt from automatic deletion."""
        with self.lock:
            changed = self.db.set_pinned(memory_id, pinned)
            self.revision += changed
            return changed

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
        """Delete in batches, releasing the lock between them.

        Capture needs the same lock to store a frame, so one huge deletion would
        otherwise make the Pause button wait.
        """
        ids = self.db.memory_ids(filters)
        removed = 0
        for start in range(0, len(ids), DELETE_BATCH):
            removed += self.delete(ids[start : start + DELETE_BATCH])
        return removed

    def compress(self, memory_id: int, scale: float, quality: int) -> bool:
        """Shrink an old screenshot, keeping its text. Returns True if it got smaller."""
        with self.lock:
            memory = self.db.get_memory(memory_id)
            if memory is None or memory.compressed:
                return False
            image = self.screenshots.load(memory.image_path)
            size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
            smaller = encode_webp(image.resize(size, Image.Resampling.LANCZOS), quality)
            if len(smaller) >= memory.image_bytes:
                self.db.mark_compressed(memory_id, memory.image_bytes)
                return False
            self.screenshots.write(memory.image_path, smaller)
            # The stored width and height stay those of the original capture, which
            # is the coordinate system of the text positions.
            self.db.mark_compressed(memory_id, len(smaller))
            self.revision += 1
            return True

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
