"""Automatic deletion by age and by total storage."""

from __future__ import annotations

import logging
import time

from config.settings import Settings
from storage.database import MemoryFilter
from storage.library import Library

log = logging.getLogger(__name__)

SECONDS_PER_DAY = 86_400
MEGABYTE = 1024 * 1024
COMPRESS_PER_PASS = 200
COMPRESSED_SCALE = 0.6
COMPRESSED_QUALITY = 60


def apply_retention(library: Library, settings: Settings, now: float | None = None) -> int:
    """Delete expired memories, shrink old ones, then enforce the size limit.

    Pinned memories are never removed or shrunk automatically.
    """
    now = time.time() if now is None else now
    removed = 0
    if settings.retention_days:
        cutoff = now - settings.retention_days * SECONDS_PER_DAY
        removed += library.delete_matching(MemoryFilter(end=cutoff, pinned=False))
    if settings.compress_after_days:
        compress_old(library, now - settings.compress_after_days * SECONDS_PER_DAY)
    if settings.max_storage_mb:
        limit = settings.max_storage_mb * MEGABYTE
        library.db.checkpoint()  # bring the database file size up to date
        while (excess := library.storage_bytes() - limit) > 0:
            victims: list[int] = []
            for memory_id, size in library.db.oldest_ids(200):
                victims.append(memory_id)
                excess -= size
                if excess <= 0:
                    break
            if not victims:
                break  # only pinned memories and the database remain
            removed += library.delete(victims)
            library.db.compact()  # database pages count towards the limit
    if removed:
        log.info("Retention removed %d memories", removed)
    return removed


def compress_old(library: Library, before: float) -> int:
    """Shrink a bounded number of old screenshots; the rest follow on later passes."""
    shrunk = 0
    for memory in library.db.compressible(before, COMPRESS_PER_PASS):
        try:
            shrunk += library.compress(memory.id, COMPRESSED_SCALE, COMPRESSED_QUALITY)
        except OSError:
            log.warning("Could not shrink the screenshot of memory %d", memory.id, exc_info=True)
            library.db.mark_compressed(memory.id, memory.image_bytes)  # do not retry forever
    if shrunk:
        log.info("Shrunk %d old screenshots", shrunk)
    return shrunk
