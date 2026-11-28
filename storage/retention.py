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


def apply_retention(library: Library, settings: Settings, now: float | None = None) -> int:
    """Delete expired memories, then the oldest ones until under the size limit."""
    now = time.time() if now is None else now
    removed = 0
    if settings.retention_days:
        cutoff = now - settings.retention_days * SECONDS_PER_DAY
        removed += library.delete_matching(MemoryFilter(end=cutoff))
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
                break  # only the empty database remains
            removed += library.delete(victims)
            library.db.compact()  # database pages count towards the limit
    if removed:
        log.info("Retention removed %d memories", removed)
    return removed
