"""Shared fixtures. Everything is written to temporary directories."""

from __future__ import annotations

import hashlib
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from config.settings import SettingsStore
from core.ocr_engine import OcrLine, OcrResult
from core.pipeline import ProcessingPipeline
from search.hybrid_search import SearchEngine
from storage.library import Library


@pytest.fixture(autouse=True)
def isolated_home(tmp_path, monkeypatch, request):
    """Never touch the real application data directory."""
    from core.embeddings import model_directory

    models = model_directory()  # resolve before redirecting the home directory
    monkeypatch.setenv("GHOSTTRACE_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("GHOSTTRACE_MODEL_DIR", str(models))
    return tmp_path / "home"


class FakeEmbedder:
    """Deterministic bag-of-words vectors: shared words mean higher similarity."""

    dimension = 64

    def __init__(self, installed: bool = True) -> None:
        self.installed = installed

    def available(self) -> bool:
        return self.installed

    def count_tokens(self, text: str) -> int:
        return len(text.split())

    def encode(self, texts: list[str]) -> np.ndarray:
        vectors = np.zeros((len(texts), self.dimension), dtype=np.float32)
        for row, text in enumerate(texts):
            for word in text.lower().split():
                digest = hashlib.sha1(word.encode()).digest()
                vectors[row, digest[0] % self.dimension] += 1.0
            norm = np.linalg.norm(vectors[row])
            if norm:
                vectors[row] /= norm
        return vectors


class FakeOcr:
    def __init__(self, text: str = "hello world") -> None:
        self.text = text
        self.error: Exception | None = None

    def recognize(self, image, left_margin=None) -> OcrResult:
        if self.error:
            raise self.error
        lines = [
            OcrLine(line, (10, 10 + 30 * i, 300, 30 + 30 * i))
            for i, line in enumerate(self.text.split("\n"))
        ]
        return OcrResult(lines, 12.5)


def frame(marker: int = 0, size: tuple[int, int] = (320, 240)) -> Image.Image:
    """A small image; different markers are clearly different frames."""
    image = Image.new("RGB", size, (30, 30, 30))
    draw = ImageDraw.Draw(image)
    draw.rectangle((20 + marker * 37 % 200, 20, 80 + marker * 37 % 200, 90), fill=(220, 220, 220))
    return image


@pytest.fixture
def embedder() -> FakeEmbedder:
    return FakeEmbedder()


@pytest.fixture
def library(tmp_path, embedder):
    lib = Library(tmp_path / "data", embedder.dimension)
    lib.open()
    yield lib
    lib.close()


@pytest.fixture
def settings_store(tmp_path) -> SettingsStore:
    return SettingsStore(tmp_path / "settings.json")


@pytest.fixture
def add_memory(library, embedder):
    """Store a processed memory with the given text and return its id."""
    ocr = FakeOcr()
    pipeline = ProcessingPipeline(library, ocr, embedder)
    counter = iter(range(1, 10_000))

    def add(
        text: str,
        *,
        title: str = "window",
        app: str = "Google Chrome",
        when: float | None = None,
    ) -> int:
        from config.settings import Settings

        number = next(counter)
        memory_id = library.add_capture(
            frame(number),
            captured_at=time.time() if when is None else when,
            app_name=app,
            process_name="chrome.exe",
            window_title=title,
            quality=80,
        )
        ocr.text = text
        pipeline.process(library.db.get_memory(memory_id), Settings())
        return memory_id

    return add


@pytest.fixture
def engine(library, embedder) -> SearchEngine:
    return SearchEngine(library, embedder)
