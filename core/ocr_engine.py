"""Local OCR with RapidOCR (PaddleOCR models running on ONNX Runtime).

The models ship inside the installed package, so recognition works offline.
"""

from __future__ import annotations

import logging
import statistics
import threading
import time
from dataclasses import dataclass
from typing import Protocol, Sequence

import numpy as np
from PIL import Image, ImageOps

log = logging.getLogger(__name__)

Box = tuple[int, int, int, int]  # left, top, right, bottom
MAX_INDENT = 40


@dataclass(frozen=True)
class Segment:
    """One piece of text found by the recogniser."""

    text: str
    box: Box


@dataclass(frozen=True)
class OcrLine:
    text: str
    box: Box


@dataclass(frozen=True)
class OcrResult:
    lines: list[OcrLine]
    elapsed_ms: float

    @property
    def text(self) -> str:
        return "\n".join(line.text for line in self.lines)


class OcrEngine(Protocol):
    def recognize(self, image: Image.Image) -> OcrResult: ...


class RapidOcrEngine:
    def __init__(
        self,
        threads: int = 4,
        max_side: int = 2560,
        upscale: float = 1.0,
        invert_dark: bool = False,
        angle_classifier: bool = True,
    ) -> None:
        """``upscale``, ``invert_dark`` and ``angle_classifier`` are benchmark options."""
        self._invert_dark = invert_dark
        self._angle_classifier = angle_classifier
        self._threads = threads
        self._max_side = max_side
        self._upscale = upscale
        self._engine = None
        self._lock = threading.Lock()

    def _load(self):
        if self._engine is None:
            from rapidocr import RapidOCR

            self._engine = RapidOCR(
                params={
                    "Global.log_level": "error",
                    "Global.max_side_len": self._max_side,
                    "Global.use_cls": self._angle_classifier,
                    "EngineConfig.onnxruntime.intra_op_num_threads": self._threads,
                    "EngineConfig.onnxruntime.inter_op_num_threads": 1,
                }
            )
        return self._engine

    def recognize(self, image: Image.Image) -> OcrResult:
        with self._lock:
            engine = self._load()
            started = time.perf_counter()
            source = image.convert("RGB")
            if self._upscale != 1.0:
                size = (round(image.width * self._upscale), round(image.height * self._upscale))
                source = source.resize(size, Image.Resampling.LANCZOS)
            if self._invert_dark and np.asarray(source.convert("L")).mean() < 110:
                source = ImageOps.invert(source)
            # RapidOCR expects OpenCV's BGR channel order for arrays.
            output = engine(np.asarray(source)[:, :, ::-1])
            segments: list[Segment] = []
            if output.boxes is not None and output.txts is not None:
                for quad, text in zip(output.boxes, output.txts):
                    points = np.asarray(quad, dtype=float) / self._upscale
                    left, top = points.min(axis=0)
                    right, bottom = points.max(axis=0)
                    if text.strip():
                        segments.append(
                            Segment(text, (int(left), int(top), int(right), int(bottom)))
                        )
            elapsed = (time.perf_counter() - started) * 1000
        return OcrResult(arrange_lines(segments), elapsed)


def arrange_lines(segments: Sequence[Segment]) -> list[OcrLine]:
    """Rebuild reading order, line breaks and indentation from text positions.

    Segments whose vertical centres overlap form one line. Horizontal gaps are
    converted to spaces using the typical character width, which approximates
    code indentation (exact for monospaced text, rough otherwise).
    """
    if not segments:
        return []
    widths = [
        (s.box[2] - s.box[0]) / len(s.text) for s in segments if len(s.text) >= 3
    ] or [(s.box[2] - s.box[0]) / max(len(s.text), 1) for s in segments]
    char_width = max(statistics.median(widths), 1.0)
    left_margin = min(s.box[0] for s in segments)

    rows: list[list[Segment]] = []
    for segment in sorted(segments, key=lambda s: (s.box[1] + s.box[3]) / 2):
        centre = (segment.box[1] + segment.box[3]) / 2
        if rows:
            row = rows[-1]
            row_centre = statistics.mean((s.box[1] + s.box[3]) / 2 for s in row)
            height = statistics.median(s.box[3] - s.box[1] for s in row)
            if abs(centre - row_centre) < height * 0.5:
                row.append(segment)
                continue
        rows.append([segment])

    lines: list[OcrLine] = []
    for row in rows:
        row.sort(key=lambda s: s.box[0])
        indent = min(int(round((row[0].box[0] - left_margin) / char_width)), MAX_INDENT)
        text = " " * indent + row[0].text
        for previous, current in zip(row, row[1:]):
            gap = int(round((current.box[0] - previous.box[2]) / char_width))
            text += " " * max(1, min(gap, MAX_INDENT)) + current.text
        box = (
            min(s.box[0] for s in row),
            min(s.box[1] for s in row),
            max(s.box[2] for s in row),
            max(s.box[3] for s in row),
        )
        lines.append(OcrLine(text, box))
    return lines
