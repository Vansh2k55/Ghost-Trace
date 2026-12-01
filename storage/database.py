"""SQLite storage. This database is the single source of truth.

Each thread gets its own connection. Writes are serialised by a process-wide
lock and WAL mode lets the UI keep reading while a write is in progress.
"""

from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterator, Sequence

SCHEMA_VERSION = 2

# Statements that take a database from the previous version to the keyed one.
# Each version is applied in one transaction. Never edit a released entry: add one.
_MIGRATIONS: dict[int, tuple[str, ...]] = {
    2: (
        "ALTER TABLE memories ADD COLUMN pinned INTEGER NOT NULL DEFAULT 0",
        # JSON list of [left, top, right, bottom], one per line of ocr_text.
        "ALTER TABLE memories ADD COLUMN ocr_boxes TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE memories ADD COLUMN index_attempts INTEGER NOT NULL DEFAULT 0",
        "ALTER TABLE memories ADD COLUMN url TEXT NOT NULL DEFAULT ''",
        "ALTER TABLE memories ADD COLUMN compressed INTEGER NOT NULL DEFAULT 0",
    ),
}

MAX_INDEX_ATTEMPTS = 3

_SCHEMA = """
CREATE TABLE IF NOT EXISTS memories (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    captured_at     REAL    NOT NULL,
    last_seen_at    REAL    NOT NULL,
    app_name        TEXT    NOT NULL,
    process_name    TEXT    NOT NULL,
    window_title    TEXT    NOT NULL DEFAULT '',
    image_path      TEXT    NOT NULL UNIQUE,
    image_bytes     INTEGER NOT NULL,
    width           INTEGER NOT NULL,
    height          INTEGER NOT NULL,
    phash           TEXT    NOT NULL DEFAULT '',
    changed_ratio   REAL    NOT NULL DEFAULT 1.0,
    status          TEXT    NOT NULL DEFAULT 'pending',
    attempts        INTEGER NOT NULL DEFAULT 0,
    ocr_text        TEXT    NOT NULL DEFAULT '',
    ocr_ms          REAL,
    redactions      INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_memories_time ON memories(captured_at);
CREATE INDEX IF NOT EXISTS idx_memories_app ON memories(app_name, captured_at);
CREATE INDEX IF NOT EXISTS idx_memories_status ON memories(status, id);

-- AUTOINCREMENT guarantees a chunk id is never reused, so a stale entry in the
-- vector index can never point at a different memory.
CREATE TABLE IF NOT EXISTS chunks (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    memory_id   INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    position    INTEGER NOT NULL,
    text        TEXT    NOT NULL,
    embedding   BLOB    NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_chunks_memory ON chunks(memory_id);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    ocr_text, window_title, app_name,
    content='memories', content_rowid='id',
    tokenize='unicode61 remove_diacritics 2'
);
CREATE TRIGGER IF NOT EXISTS memories_ai AFTER INSERT ON memories BEGIN
    INSERT INTO memories_fts(rowid, ocr_text, window_title, app_name)
    VALUES (new.id, new.ocr_text, new.window_title, new.app_name);
END;
CREATE TRIGGER IF NOT EXISTS memories_ad AFTER DELETE ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, ocr_text, window_title, app_name)
    VALUES ('delete', old.id, old.ocr_text, old.window_title, old.app_name);
END;
CREATE TRIGGER IF NOT EXISTS memories_au
AFTER UPDATE OF ocr_text, window_title, app_name ON memories BEGIN
    INSERT INTO memories_fts(memories_fts, rowid, ocr_text, window_title, app_name)
    VALUES ('delete', old.id, old.ocr_text, old.window_title, old.app_name);
    INSERT INTO memories_fts(rowid, ocr_text, window_title, app_name)
    VALUES (new.id, new.ocr_text, new.window_title, new.app_name);
END;

CREATE TABLE IF NOT EXISTS daily_stats (
    day             TEXT PRIMARY KEY,
    captured        INTEGER NOT NULL DEFAULT 0,
    stored          INTEGER NOT NULL DEFAULT 0,
    duplicates      INTEGER NOT NULL DEFAULT 0,
    skipped_backlog INTEGER NOT NULL DEFAULT 0,
    ocr_failed      INTEGER NOT NULL DEFAULT 0,
    bytes_saved     INTEGER NOT NULL DEFAULT 0
);

-- The distinct words in the full-text index, used to correct misspelt queries.
CREATE VIRTUAL TABLE IF NOT EXISTS memories_vocab USING fts5vocab(memories_fts, 'row');

-- Latency only. Query text is deliberately not recorded.
CREATE TABLE IF NOT EXISTS search_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    searched_at REAL NOT NULL,
    latency_ms  REAL NOT NULL
);
"""

_STAT_FIELDS = (
    "captured",
    "stored",
    "duplicates",
    "skipped_backlog",
    "ocr_failed",
    "bytes_saved",
)


@dataclass(frozen=True)
class Memory:
    id: int
    captured_at: float
    last_seen_at: float
    app_name: str
    process_name: str
    window_title: str
    image_path: str
    image_bytes: int
    width: int
    height: int
    phash: str
    changed_ratio: float
    status: str
    attempts: int
    ocr_text: str
    ocr_ms: float | None
    redactions: int
    pinned: int = 0
    ocr_boxes: str = ""
    index_attempts: int = 0
    url: str = ""
    compressed: int = 0

    @property
    def when(self) -> datetime:
        return datetime.fromtimestamp(self.captured_at)


@dataclass(frozen=True)
class MemoryFilter:
    """Restricts listing and search. Times are POSIX timestamps."""

    apps: tuple[str, ...] = ()
    start: float | None = None
    end: float | None = None  # exclusive
    hour_from: int | None = None  # local time of day, inclusive
    hour_to: int | None = None  # local time of day, inclusive
    pinned: bool | None = None  # None means pinned and unpinned alike
    seen_since: float | None = None  # still on screen at or after this time

    @property
    def is_empty(self) -> bool:
        return self == MemoryFilter()

    def sql(self, alias: str = "memories") -> tuple[str, list[object]]:
        clauses: list[str] = []
        params: list[object] = []
        if self.apps:
            clauses.append(f"{alias}.app_name IN ({placeholders(len(self.apps))})")
            params.extend(self.apps)
        if self.start is not None:
            clauses.append(f"{alias}.captured_at >= ?")
            params.append(self.start)
        if self.end is not None:
            clauses.append(f"{alias}.captured_at < ?")
            params.append(self.end)
        if self.pinned is not None:
            clauses.append(f"{alias}.pinned = ?")
            params.append(int(self.pinned))
        if self.seen_since is not None:
            clauses.append(f"{alias}.last_seen_at >= ?")
            params.append(self.seen_since)
        if self.hour_from is not None or self.hour_to is not None:
            low = 0 if self.hour_from is None else self.hour_from
            high = 23 if self.hour_to is None else self.hour_to
            hour = f"CAST(strftime('%H', {alias}.captured_at, 'unixepoch', 'localtime') AS INTEGER)"
            # A range such as 22..02 wraps past midnight.
            joiner = "AND" if low <= high else "OR"
            clauses.append(f"({hour} >= ? {joiner} {hour} <= ?)")
            params.extend([low, high])
        return (" AND ".join(clauses) or "1=1"), params


def placeholders(count: int) -> str:
    return ",".join("?" * count)


class Database:
    def __init__(self, path: Path, key: bytes | None = None) -> None:
        """``key`` is a 32-byte SQLCipher key; None means an unencrypted database."""
        self.path = Path(path)
        self._key = key
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        self._connections: list[sqlite3.Connection] = []
        self._connections_lock = threading.Lock()
        self._closed = False
        self._initialise()

    def connection(self) -> sqlite3.Connection:
        if self._closed:
            raise sqlite3.ProgrammingError("Database is closed")
        conn = getattr(self._local, "conn", None)
        if conn is None:
            # check_same_thread=False only so close() can run from another thread.
            driver = driver_for(self._key)
            conn = driver.connect(
                self.path, timeout=30, isolation_level=None, check_same_thread=False
            )
            if self._key is not None:
                conn.execute(f"PRAGMA key = \"x'{self._key.hex()}'\"")
            conn.row_factory = driver.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA secure_delete=ON")  # overwrite deleted content
            self._local.conn = conn
            with self._connections_lock:
                self._connections.append(conn)
        return conn

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        """Run statements in one transaction."""
        with self._write_lock:
            conn = self.connection()
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.execute("ROLLBACK")
                raise
            conn.execute("COMMIT")

    def _initialise(self) -> None:
        with self._write_lock:
            conn = self.connection()
            version = conn.execute("PRAGMA user_version").fetchone()[0]
            if version > SCHEMA_VERSION:
                raise RuntimeError(
                    "The database was created by a newer version of GhostTrace."
                )
            conn.executescript(_SCHEMA)
            # Make FTS5 remove deleted terms from its index immediately.
            conn.execute(
                "INSERT INTO memories_fts(memories_fts, rank) VALUES('secure-delete', 1)"
            )
            if version == 0:
                conn.execute("PRAGMA user_version=1")
            self._migrate(max(version, 1))

    def _migrate(self, version: int) -> None:
        for target in range(version + 1, SCHEMA_VERSION + 1):
            with self.write() as conn:
                for statement in _MIGRATIONS[target]:
                    conn.execute(statement)
                conn.execute(f"PRAGMA user_version={target}")

    @property
    def closed(self) -> bool:
        return self._closed

    def close(self) -> None:
        with self._connections_lock:
            self._closed = True
            for conn in self._connections:
                conn.close()
            self._connections.clear()

    def compact(self) -> None:
        """Reclaim free pages and truncate the write-ahead log after deletions."""
        with self._write_lock:
            conn = self.connection()
            conn.execute("VACUUM")
            conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")

    def checkpoint(self) -> None:
        with self._write_lock:
            self.connection().execute("PRAGMA wal_checkpoint(TRUNCATE)")

    # -- memories -----------------------------------------------------------

    def insert_memory(
        self,
        *,
        captured_at: float,
        app_name: str,
        process_name: str,
        window_title: str,
        image_path: str,
        image_bytes: int,
        width: int,
        height: int,
        phash: str = "",
        changed_ratio: float = 1.0,
        url: str = "",
    ) -> int:
        with self.write() as conn:
            cursor = conn.execute(
                "INSERT INTO memories (captured_at, last_seen_at, app_name, process_name,"
                " window_title, image_path, image_bytes, width, height, phash, changed_ratio,"
                " url) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    captured_at,
                    captured_at,
                    app_name,
                    process_name,
                    window_title,
                    image_path,
                    image_bytes,
                    width,
                    height,
                    phash,
                    changed_ratio,
                    url,
                ),
            )
            return int(cursor.lastrowid or 0)

    def get_memory(self, memory_id: int) -> Memory | None:
        row = self.connection().execute(
            "SELECT * FROM memories WHERE id=?", (memory_id,)
        ).fetchone()
        return Memory(**row) if row else None

    def get_memories(self, ids: Sequence[int]) -> dict[int, Memory]:
        found: dict[int, Memory] = {}
        for batch in _batched(ids):
            rows = self.connection().execute(
                f"SELECT * FROM memories WHERE id IN ({placeholders(len(batch))})", batch
            )
            for row in rows:
                found[row["id"]] = Memory(**row)
        return found

    def list_memories(
        self, filters: MemoryFilter | None = None, limit: int = 50, offset: int = 0
    ) -> list[Memory]:
        where, params = (filters or MemoryFilter()).sql()
        rows = self.connection().execute(
            f"SELECT * FROM memories WHERE {where}"
            " ORDER BY captured_at DESC, id DESC LIMIT ? OFFSET ?",
            [*params, limit, offset],
        )
        return [Memory(**row) for row in rows]

    def count_memories(self, filters: MemoryFilter | None = None) -> int:
        where, params = (filters or MemoryFilter()).sql()
        return self.connection().execute(
            f"SELECT COUNT(*) FROM memories WHERE {where}", params
        ).fetchone()[0]

    def memory_ids(self, filters: MemoryFilter | None = None) -> list[int]:
        where, params = (filters or MemoryFilter()).sql()
        rows = self.connection().execute(f"SELECT id FROM memories WHERE {where}", params)
        return [row[0] for row in rows]

    def next_pending(self) -> Memory | None:
        row = self.connection().execute(
            "SELECT * FROM memories WHERE status='pending' ORDER BY attempts, id LIMIT 1"
        ).fetchone()
        return Memory(**row) if row else None

    def pending_count(self) -> int:
        return self.connection().execute(
            "SELECT COUNT(*) FROM memories WHERE status='pending'"
        ).fetchone()[0]

    def next_unindexed(self) -> Memory | None:
        """A processed memory with no embeddings (the model was missing at the time)."""
        row = self.connection().execute(
            "SELECT * FROM memories m WHERE status='done'"
            f" AND index_attempts<{MAX_INDEX_ATTEMPTS}"
            " AND (ocr_text<>'' OR window_title<>'')"
            " AND NOT EXISTS (SELECT 1 FROM chunks c WHERE c.memory_id=m.id)"
            " ORDER BY id DESC LIMIT 1"
        ).fetchone()
        return Memory(**row) if row else None

    def record_attempt(self, memory_id: int) -> None:
        with self.write() as conn:
            conn.execute("UPDATE memories SET attempts=attempts+1 WHERE id=?", (memory_id,))

    def record_index_attempt(self, memory_id: int) -> None:
        with self.write() as conn:
            conn.execute(
                "UPDATE memories SET index_attempts=index_attempts+1 WHERE id=?", (memory_id,)
            )

    def set_pinned(self, memory_id: int, pinned: bool) -> bool:
        with self.write() as conn:
            return bool(
                conn.execute(
                    "UPDATE memories SET pinned=? WHERE id=?", (int(pinned), memory_id)
                ).rowcount
            )

    def compressible(self, before: float, limit: int) -> list[Memory]:
        """Processed, unpinned memories older than ``before`` still at full size."""
        rows = self.connection().execute(
            "SELECT * FROM memories WHERE status='done' AND compressed=0 AND pinned=0"
            " AND captured_at<? ORDER BY captured_at LIMIT ?",
            (before, limit),
        )
        return [Memory(**row) for row in rows]

    def mark_compressed(self, memory_id: int, image_bytes: int) -> None:
        with self.write() as conn:
            conn.execute(
                "UPDATE memories SET compressed=1, image_bytes=? WHERE id=?",
                (image_bytes, memory_id),
            )

    def memory_files(self) -> list[tuple[int, str]]:
        rows = self.connection().execute("SELECT id, image_path FROM memories")
        return [(row[0], row[1]) for row in rows]

    def terms_like(self, prefix: str, shortest: int, longest: int) -> list[str]:
        """Indexed words starting with ``prefix`` within a range of lengths."""
        rows = self.connection().execute(
            "SELECT term FROM memories_vocab WHERE term >= ? AND term < ?"
            " AND length(term) BETWEEN ? AND ? LIMIT 5000",
            (prefix, prefix + "\U0010ffff", shortest, longest),
        )
        return [row[0] for row in rows]

    def touch_memory(self, memory_id: int, seen_at: float) -> None:
        with self.write() as conn:
            conn.execute(
                "UPDATE memories SET last_seen_at=MAX(last_seen_at, ?) WHERE id=?",
                (seen_at, memory_id),
            )

    def previous_in_window(self, memory: Memory, since: float) -> Memory | None:
        """Most recent processed memory of the same window before ``memory``."""
        row = self.connection().execute(
            "SELECT * FROM memories WHERE status='done' AND process_name=?"
            " AND window_title=? AND id<? AND last_seen_at>=? ORDER BY id DESC LIMIT 1",
            (memory.process_name, memory.window_title, memory.id, since),
        ).fetchone()
        return Memory(**row) if row else None

    def complete_memory(
        self,
        memory_id: int,
        *,
        ocr_text: str,
        window_title: str,
        ocr_ms: float,
        redactions: int,
        image_bytes: int,
        chunks: Sequence[tuple[str, bytes]],
        ocr_boxes: str = "",
    ) -> list[int] | None:
        """Atomically store OCR output and embeddings.

        Returns the new chunk ids, or None if the memory was deleted meanwhile.
        """
        with self.write() as conn:
            updated = conn.execute(
                "UPDATE memories SET status='done', ocr_text=?, window_title=?, ocr_ms=?,"
                " redactions=?, image_bytes=?, ocr_boxes=? WHERE id=?",
                (ocr_text, window_title, ocr_ms, redactions, image_bytes, ocr_boxes,
                 memory_id),
            ).rowcount
            if not updated:
                return None
            conn.execute("DELETE FROM chunks WHERE memory_id=?", (memory_id,))
            ids: list[int] = []
            for position, (text, embedding) in enumerate(chunks):
                cursor = conn.execute(
                    "INSERT INTO chunks (memory_id, position, text, embedding)"
                    " VALUES (?,?,?,?)",
                    (memory_id, position, text, embedding),
                )
                ids.append(int(cursor.lastrowid or 0))
            return ids

    def delete_memories(self, ids: Sequence[int]) -> tuple[list[str], list[int]]:
        """Delete rows; return their image paths and chunk ids for cleanup."""
        paths: list[str] = []
        chunk_ids: list[int] = []
        with self.write() as conn:
            for batch in _batched(ids):
                marks = placeholders(len(batch))
                paths.extend(
                    row[0]
                    for row in conn.execute(
                        f"SELECT image_path FROM memories WHERE id IN ({marks})", batch
                    )
                )
                chunk_ids.extend(
                    row[0]
                    for row in conn.execute(
                        f"SELECT id FROM chunks WHERE memory_id IN ({marks})", batch
                    )
                )
                conn.execute(f"DELETE FROM memories WHERE id IN ({marks})", batch)
        return paths, chunk_ids

    def image_paths(self) -> set[str]:
        return {row[0] for row in self.connection().execute("SELECT image_path FROM memories")}

    def total_image_bytes(self) -> int:
        return self.connection().execute(
            "SELECT COALESCE(SUM(image_bytes), 0) FROM memories"
        ).fetchone()[0]

    def oldest_ids(self, limit: int) -> list[tuple[int, int]]:
        """The oldest memories that automatic deletion may remove (pinned ones are kept)."""
        rows = self.connection().execute(
            "SELECT id, image_bytes FROM memories WHERE pinned=0"
            " ORDER BY captured_at, id LIMIT ?",
            (limit,),
        )
        return [(row[0], row[1]) for row in rows]

    def app_counts(self) -> list[tuple[str, int]]:
        rows = self.connection().execute(
            "SELECT app_name, COUNT(*) AS n FROM memories GROUP BY app_name ORDER BY n DESC"
        )
        return [(row[0], row[1]) for row in rows]

    # -- chunks -------------------------------------------------------------

    def chunk_ids(self, filters: MemoryFilter | None = None) -> list[int]:
        where, params = (filters or MemoryFilter()).sql("m")
        rows = self.connection().execute(
            "SELECT c.id FROM chunks c JOIN memories m ON m.id=c.memory_id"
            f" WHERE {where}",
            params,
        )
        return [row[0] for row in rows]

    def chunk_embeddings(self) -> Iterator[tuple[int, bytes]]:
        for row in self.connection().execute("SELECT id, embedding FROM chunks ORDER BY id"):
            yield row[0], row[1]

    def get_chunks(self, ids: Sequence[int]) -> dict[int, tuple[int, str]]:
        """Map chunk id to (memory id, chunk text)."""
        found: dict[int, tuple[int, str]] = {}
        for batch in _batched(ids):
            rows = self.connection().execute(
                "SELECT id, memory_id, text FROM chunks"
                f" WHERE id IN ({placeholders(len(batch))})",
                batch,
            )
            for row in rows:
                found[row[0]] = (row[1], row[2])
        return found

    # -- statistics ---------------------------------------------------------

    def add_stats(self, when: float, **increments: int) -> None:
        unknown = set(increments) - set(_STAT_FIELDS)
        if unknown:
            raise ValueError(f"Unknown statistic: {', '.join(sorted(unknown))}")
        day = date.fromtimestamp(when).isoformat()
        with self.write() as conn:
            conn.execute("INSERT OR IGNORE INTO daily_stats (day) VALUES (?)", (day,))
            for name, amount in increments.items():
                conn.execute(
                    f"UPDATE daily_stats SET {name}={name}+? WHERE day=?", (amount, day)
                )

    def stat_totals(self) -> dict[str, int]:
        columns = ", ".join(f"COALESCE(SUM({name}), 0) AS {name}" for name in _STAT_FIELDS)
        row = self.connection().execute(f"SELECT {columns} FROM daily_stats").fetchone()
        return dict(row)

    def daily_activity(self, days: int = 14) -> list[dict[str, object]]:
        rows = self.connection().execute(
            "SELECT * FROM daily_stats ORDER BY day DESC LIMIT ?", (days,)
        )
        return [dict(row) for row in rows][::-1]

    def log_search(self, when: float, latency_ms: float) -> None:
        with self.write() as conn:
            conn.execute(
                "INSERT INTO search_log (searched_at, latency_ms) VALUES (?,?)",
                (when, latency_ms),
            )
            conn.execute(
                "DELETE FROM search_log WHERE id <= (SELECT MAX(id) FROM search_log) - 1000"
            )

    def average_search_ms(self) -> float | None:
        return self.connection().execute(
            "SELECT AVG(latency_ms) FROM search_log"
        ).fetchone()[0]

    def average_ocr_ms(self) -> float | None:
        return self.connection().execute(
            "SELECT AVG(ocr_ms) FROM memories WHERE ocr_ms IS NOT NULL"
        ).fetchone()[0]

    def clear_all(self) -> None:
        with self.write() as conn:
            conn.execute("DELETE FROM chunks")
            conn.execute("DELETE FROM memories")
            conn.execute("DELETE FROM daily_stats")
            conn.execute("DELETE FROM search_log")
            conn.execute("INSERT INTO memories_fts(memories_fts) VALUES('rebuild')")


def driver_for(key: bytes | None) -> Any:
    """The database module: SQLCipher for encrypted data, otherwise the standard one."""
    if key is None:
        return sqlite3
    from sqlcipher3 import dbapi2

    return dbapi2


def _batched(values: Sequence[int], size: int = 500) -> Iterator[list[int]]:
    for start in range(0, len(values), size):
        yield list(values[start : start + size])
