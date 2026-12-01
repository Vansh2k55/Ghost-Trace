"""FAISS index over chunk embeddings.

The embeddings themselves live in SQLite. This index is a persisted cache: on
start-up it is compared with the database and rebuilt if they differ, so an
unexpected shutdown cannot leave the two inconsistent.
"""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Iterable, Sequence

import faiss
import numpy as np

from storage.database import Database
from storage.encryption import FileCipher

log = logging.getLogger(__name__)


class VectorStore:
    def __init__(self, path: Path, dimension: int, cipher: FileCipher | None = None) -> None:
        self.cipher = cipher
        self.path = Path(path)
        self.dimension = dimension
        self._lock = threading.RLock()
        self._index = self._new_index()
        self._dirty = False

    def _new_index(self) -> faiss.IndexIDMap2:
        # Exact inner-product search; vectors are normalised, so this is cosine.
        return faiss.IndexIDMap2(faiss.IndexFlatIP(self.dimension))

    def __len__(self) -> int:
        with self._lock:
            return self._index.ntotal

    def ids(self) -> set[int]:
        with self._lock:
            if not self._index.ntotal:
                return set()
            return set(faiss.vector_to_array(self._index.id_map).tolist())

    def open(self, database: Database) -> bool:
        """Load from disk and reconcile with the database. Returns True if rebuilt."""
        with self._lock:
            loaded = self._load_file()
            if loaded and self.ids() == set(database.chunk_ids()):
                return False
            self.rebuild(database.chunk_embeddings())
            self.save()
            return True

    def _load_file(self) -> bool:
        if not self.path.exists():
            return False
        try:
            # Deserialising from bytes avoids FAISS's problems with non-ASCII paths.
            data = self.path.read_bytes()
            if self.cipher is not None:
                data = self.cipher.decrypt(data)
            buffer = np.frombuffer(data, dtype=np.uint8)
            index = faiss.deserialize_index(buffer)
            if index.d != self.dimension or not hasattr(index, "id_map"):
                return False
            self._index = index
            return True
        except (OSError, RuntimeError, ValueError):
            log.warning("Vector index file is damaged; rebuilding", exc_info=True)
            return False

    def rebuild(self, rows: Iterable[tuple[int, bytes]]) -> None:
        with self._lock:
            self._index = self._new_index()
            ids: list[int] = []
            blobs: list[bytes] = []
            for chunk_id, blob in rows:
                if len(blob) == self.dimension * 4:
                    ids.append(chunk_id)
                    blobs.append(blob)
            if ids:
                matrix = np.frombuffer(b"".join(blobs), dtype=np.float32)
                self.add(ids, matrix.reshape(len(ids), self.dimension))
            self._dirty = True

    def add(self, ids: Sequence[int], vectors: np.ndarray) -> None:
        if not len(ids):
            return
        matrix = np.ascontiguousarray(vectors, dtype=np.float32)
        if matrix.shape != (len(ids), self.dimension):
            raise ValueError(f"Expected vectors of shape ({len(ids)}, {self.dimension})")
        with self._lock:
            self._index.add_with_ids(matrix, np.asarray(ids, dtype=np.int64))
            self._dirty = True

    def remove(self, ids: Sequence[int]) -> None:
        if not len(ids):
            return
        with self._lock:
            self._index.remove_ids(np.asarray(ids, dtype=np.int64))
            self._dirty = True

    def clear(self) -> None:
        with self._lock:
            self._index = self._new_index()
            self._dirty = True

    def search(
        self, query: np.ndarray, k: int, allowed_ids: Sequence[int] | None = None
    ) -> list[tuple[int, float]]:
        """Return up to ``k`` (chunk id, cosine similarity) pairs, best first."""
        with self._lock:
            if not self._index.ntotal or k <= 0:
                return []
            vector = np.ascontiguousarray(query, dtype=np.float32).reshape(1, -1)
            params = None
            if allowed_ids is not None:
                if not len(allowed_ids):
                    return []
                selector = faiss.IDSelectorBatch(np.asarray(allowed_ids, dtype=np.int64))
                params = faiss.SearchParameters(sel=selector)
            scores, ids = self._index.search(
                vector, min(k, self._index.ntotal), params=params
            )
        return [(int(i), float(s)) for i, s in zip(ids[0], scores[0]) if i >= 0]

    def save(self) -> None:
        with self._lock:
            if not self._dirty and self.path.exists():
                return
            data = faiss.serialize_index(self._index).tobytes()
            if self.cipher is not None:
                data = self.cipher.encrypt(data)
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".tmp")
            temp.write_bytes(data)
            os.replace(temp, self.path)
            self._dirty = False
