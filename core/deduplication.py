"""Near-duplicate screenshot detection.

A perceptual hash alone is unsuitable here: it summarises a frame in 64 bits, so
editing one line of code usually leaves it unchanged. The hash is only used as a
cheap shortcut for obviously different frames. Otherwise frames are compared
pixel by pixel, which catches changes as small as a single typed character,
while a blinking text caret is recognised and ignored.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

import cv2
import imagehash
import numpy as np
from PIL import Image

# Grey-level difference below this is rendering noise, not a change.
PIXEL_DIFFERENCE = 30
# pHash Hamming distance above which frames are certainly different.
PHASH_DIFFERENT = 14
# A text caret is a bar at most this wide and at least this tall.
CARET_MAX_WIDTH = 3
CARET_MIN_HEIGHT = 8
HISTORY_LENGTH = 6


@dataclass(frozen=True)
class Signature:
    gray: np.ndarray
    phash: imagehash.ImageHash


@dataclass(frozen=True)
class Difference:
    changed_pixels: int
    changed_ratio: float
    caret_only: bool = False

    def is_duplicate(self, min_changed_pixels: int) -> bool:
        return self.caret_only or self.changed_pixels < min_changed_pixels


@dataclass(frozen=True)
class Decision:
    is_duplicate: bool
    matched_memory_id: int | None
    changed_ratio: float
    signature: Signature


def make_signature(image: Image.Image) -> Signature:
    gray = np.asarray(image.convert("L"))
    return Signature(gray=gray, phash=imagehash.phash(image))


def compare(previous: Signature, current: Signature) -> Difference:
    total = current.gray.size
    if previous.gray.shape != current.gray.shape:
        return Difference(total, 1.0)
    if previous.phash - current.phash > PHASH_DIFFERENT:
        return Difference(total, 1.0)
    mask = (cv2.absdiff(previous.gray, current.gray) > PIXEL_DIFFERENCE).astype(np.uint8)
    changed = int(np.count_nonzero(mask))
    if not changed:
        return Difference(0, 0.0)
    caret_only = False
    # A caret blink changes only a few pixels, so skip the analysis for large changes.
    if changed < 400:
        count, _, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
        bars = stats[1:count]  # row 0 is the background
        caret_only = len(bars) <= 2 and all(
            bar[cv2.CC_STAT_WIDTH] <= CARET_MAX_WIDTH
            and bar[cv2.CC_STAT_HEIGHT] >= CARET_MIN_HEIGHT
            for bar in bars
        )
    return Difference(changed, changed / total, caret_only)


@dataclass
class _Entry:
    memory_id: int
    stored_at: float
    signature: Signature


class Deduplicator:
    """Compares each frame with recently stored frames of the same application.

    Looking at several recent frames (not just the last) also catches switching
    back and forth between two tabs.
    """

    def __init__(self) -> None:
        self._history: dict[str, deque[_Entry]] = {}
        self._lock = threading.Lock()

    def evaluate(
        self,
        key: str,
        image: Image.Image,
        now: float,
        *,
        min_changed_pixels: int,
        window_seconds: float,
    ) -> Decision:
        signature = make_signature(image)
        with self._lock:
            recent = [
                entry
                for entry in self._history.get(key, ())
                if now - entry.stored_at <= window_seconds
            ]
        smallest = 1.0
        for entry in reversed(recent):
            difference = compare(entry.signature, signature)
            if difference.is_duplicate(min_changed_pixels):
                return Decision(True, entry.memory_id, difference.changed_ratio, signature)
            smallest = min(smallest, difference.changed_ratio)
        return Decision(False, None, smallest, signature)

    def remember(self, key: str, memory_id: int, signature: Signature, now: float) -> None:
        with self._lock:
            history = self._history.setdefault(key, deque(maxlen=HISTORY_LENGTH))
            history.append(_Entry(memory_id, now, signature))

    def forget(self, memory_id: int) -> None:
        with self._lock:
            for key, history in self._history.items():
                kept = [entry for entry in history if entry.memory_id != memory_id]
                self._history[key] = deque(kept, maxlen=HISTORY_LENGTH)

    def clear(self) -> None:
        with self._lock:
            self._history.clear()


def same_text(first: str, second: str) -> bool:
    """True when two OCR results contain exactly the same tokens in order."""
    return first.split() == second.split()
