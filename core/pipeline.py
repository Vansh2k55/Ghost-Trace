"""Processing of one stored screenshot: OCR, redaction, deduplication, indexing."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from enum import Enum

import cv2
import numpy as np
from PIL import Image, ImageDraw

from config.settings import Settings
from core.deduplication import PIXEL_DIFFERENCE, same_text
from core.embeddings import Embedder, chunk_text, embedding_inputs
from core.ocr_engine import Box, OcrEngine, OcrLine, OcrResult
from core.privacy import redact_lines, redact_text
from storage.database import Memory
from storage.library import Library

log = logging.getLogger(__name__)

# Text-identical frames are only merged when the visual change was this small.
TEXT_DUPLICATE_MAX_CHANGE = 0.005
# Partial recognition: margin around changed rows, and the tallest strip worth cropping.
BAND_PADDING = 12
MAX_BAND_FRACTION = 0.4


class Outcome(str, Enum):
    INDEXED = "indexed"
    TEXT_DUPLICATE = "text duplicate"
    DELETED = "deleted during processing"


@dataclass
class ProcessingPipeline:
    library: Library
    ocr: OcrEngine
    embedder: Embedder

    def process(self, memory: Memory, settings: Settings) -> Outcome:
        image = self.library.screenshots.load(memory.image_path)
        result = None
        if settings.ocr_changed_regions:
            result = self._read_changes(memory, image, settings)
        if result is None:
            result = self.ocr.recognize(image)
        lines = [line.text for line in result.lines]
        title = memory.window_title
        redactions = 0
        redacted_image: Image.Image | None = None
        if settings.redact_sensitive:
            redaction = redact_lines(lines)
            lines = redaction.lines
            title = redact_text(title)
            redactions = redaction.count
            if redaction.flagged:
                redacted_image = black_out(image, [result.lines[i] for i in redaction.flagged])
        text = "\n".join(lines)

        if self._is_text_duplicate(memory, text, settings):
            return Outcome.TEXT_DUPLICATE

        chunks: list[str] = []
        embeddings = self.embedder.encode([])
        if self.embedder.available() and (text.strip() or title.strip()):
            try:
                chunks = chunk_text(text, self.embedder.count_tokens) or [""]
                embeddings = self.embedder.encode(
                    embedding_inputs(memory.app_name, title, chunks)
                )
            except Exception:
                # Keep the text for keyword search; indexing is retried later.
                log.exception("Embedding failed for memory %d", memory.id)
                chunks, embeddings = [], np.empty((0, self.embedder.dimension), np.float32)
        stored = self.library.complete(
            memory.id,
            ocr_text=text,
            window_title=title,
            ocr_ms=result.elapsed_ms,
            redactions=redactions,
            redacted_image=redacted_image,
            quality=settings.screenshot_quality,
            chunks=chunks,
            embeddings=embeddings,
            ocr_boxes=encode_boxes([line.box for line in result.lines]),
        )
        return Outcome.INDEXED if stored else Outcome.DELETED

    def index(self, memory: Memory) -> bool:
        """Add embeddings to a memory that was processed without them."""
        chunks = chunk_text(memory.ocr_text, self.embedder.count_tokens) or [""]
        embeddings = self.embedder.encode(
            embedding_inputs(memory.app_name, memory.window_title, chunks)
        )
        return self.library.complete(
            memory.id,
            ocr_text=memory.ocr_text,
            window_title=memory.window_title,
            ocr_ms=memory.ocr_ms or 0.0,
            redactions=memory.redactions,
            redacted_image=None,
            quality=100,
            chunks=chunks,
            embeddings=embeddings,
            ocr_boxes=memory.ocr_boxes,
        )

    def _read_changes(
        self, memory: Memory, image: Image.Image, settings: Settings
    ) -> OcrResult | None:
        """Recognise only the strip that differs from the previous frame of this window.

        Returns None when the whole frame has to be read.
        """
        since = memory.captured_at - settings.dedup_window_minutes * 60
        previous = self.library.db.previous_in_window(memory, since)
        # A redacted predecessor is not reused: part of its text and pixels is gone,
        # so a secret continuing into new lines could not be recognised.
        if (
            previous is None
            or previous.redactions
            or previous.compressed
            or (previous.width, previous.height) != image.size
        ):
            return None
        boxes = decode_boxes(previous.ocr_boxes)
        texts = previous.ocr_text.split("\n")
        if not boxes or len(boxes) != len(texts):
            return None
        try:
            before = self.library.screenshots.load(previous.image_path)
        except OSError:
            return None
        band = changed_band(before, image, boxes)
        if band is None:
            return None
        top, bottom = band
        margin = min(box[0] for box in boxes)
        fresh = self.ocr.recognize(image.crop((0, top, image.width, bottom)), left_margin=margin)
        lines = [
            OcrLine(text, box)
            for text, box in zip(texts, boxes)
            if box[3] <= top or box[1] >= bottom
        ]
        lines += [
            OcrLine(line.text, (line.box[0], line.box[1] + top, line.box[2], line.box[3] + top))
            for line in fresh.lines
        ]
        lines.sort(key=lambda line: line.box[1] + line.box[3])
        return OcrResult(lines, fresh.elapsed_ms)

    def _is_text_duplicate(self, memory: Memory, text: str, settings: Settings) -> bool:
        """Drop a frame whose text equals the previous one and which barely differs."""
        if memory.changed_ratio > TEXT_DUPLICATE_MAX_CHANGE or not text.strip():
            return False
        since = memory.captured_at - settings.dedup_window_minutes * 60
        previous = self.library.db.previous_in_window(memory, since)
        if previous is None or not same_text(previous.ocr_text, text):
            return False
        with self.library.lock:
            if not self.library.delete([memory.id]):
                return True
            self.library.db.touch_memory(previous.id, memory.captured_at)
            self.library.db.add_stats(
                memory.captured_at, stored=-1, duplicates=1, bytes_saved=memory.image_bytes
            )
        return True


def changed_band(
    before: Image.Image, after: Image.Image, boxes: list[Box]
) -> tuple[int, int] | None:
    """Rows covering every visible change, widened so that no known text line is cut.

    None if nothing changed visibly or the change is too tall to be worth cropping.
    """
    difference = cv2.absdiff(
        np.asarray(before.convert("L")), np.asarray(after.convert("L"))
    )
    rows = np.flatnonzero((difference > PIXEL_DIFFERENCE).any(axis=1))
    if not rows.size:
        return None
    top, bottom = int(rows[0]), int(rows[-1]) + 1
    widened = True
    while widened:
        widened = False
        for _, line_top, _, line_bottom in boxes:
            overlaps = line_top < bottom and line_bottom > top
            if overlaps and (line_top < top or line_bottom > bottom):
                top, bottom = min(top, line_top), max(bottom, line_bottom)
                widened = True
    # Add a margin, but stop at the neighbouring lines so that none is cut in half.
    above = max((box[3] for box in boxes if box[3] <= top), default=0)
    below = min((box[1] for box in boxes if box[1] >= bottom), default=after.height)
    top = max(top - BAND_PADDING, above, 0)
    bottom = min(bottom + BAND_PADDING, below, after.height)
    if bottom - top > after.height * MAX_BAND_FRACTION:
        return None
    return top, bottom


def encode_boxes(boxes: list[Box]) -> str:
    return json.dumps(boxes, separators=(",", ":"))


def decode_boxes(stored: str) -> list[Box]:
    """Text line positions, or an empty list for memories saved without them."""
    return [tuple(box) for box in json.loads(stored)] if stored else []


def black_out(image: Image.Image, lines: list[OcrLine]) -> Image.Image:
    """Cover the screen area of every line that contained sensitive text."""
    redacted = image.copy()
    draw = ImageDraw.Draw(redacted)
    for line in lines:
        left, top, right, bottom = line.box
        pad = max(2, (bottom - top) // 5)
        draw.rectangle(
            (left - pad, top - pad, right + pad, bottom + pad), fill=(0, 0, 0)
        )
    return redacted
