"""Local all-MiniLM-L6-v2 embeddings and token-aware text chunking."""

from __future__ import annotations

import logging
import os
import threading
from pathlib import Path
from typing import Callable, Protocol

import numpy as np

from config.settings import app_home

log = logging.getLogger(__name__)

MODEL_ID = "sentence-transformers/all-MiniLM-L6-v2"
DIMENSION = 384
# The model reads at most 256 tokens; leave room for the window title header.
CHUNK_TOKENS = 200
HEADER_CHARS = 120


class ModelMissingError(RuntimeError):
    pass


class Embedder(Protocol):
    dimension: int

    def encode(self, texts: list[str]) -> np.ndarray: ...

    def count_tokens(self, text: str) -> int: ...

    def available(self) -> bool: ...


def model_directory() -> Path:
    override = os.environ.get("GHOSTTRACE_MODEL_DIR")
    return Path(override) if override else app_home() / "models" / "all-MiniLM-L6-v2"


def download_model(target: Path | None = None) -> Path:
    """One-time download of the public model. Nothing about the user is uploaded."""
    os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
    from huggingface_hub import snapshot_download

    target = target or model_directory()
    snapshot_download(
        MODEL_ID,
        local_dir=target,
        allow_patterns=["*.json", "*.txt", "model.safetensors", "1_Pooling/*"],
    )
    return target


class SentenceEmbedder:
    """Loads the model from disk on first use and never goes to the network."""

    dimension = DIMENSION

    def __init__(self, directory: Path | None = None, threads: int = 4) -> None:
        self.directory = directory or model_directory()
        self._threads = threads
        self._model = None
        self._lock = threading.Lock()

    def available(self) -> bool:
        return (self.directory / "model.safetensors").exists() and (
            self.directory / "modules.json"
        ).exists()

    def _load(self):
        if self._model is None:
            if not self.available():
                raise ModelMissingError(
                    "The embedding model is not installed. Run "
                    "'python scripts/download_models.py' once."
                )
            os.environ["HF_HUB_OFFLINE"] = "1"
            os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"
            import torch
            from sentence_transformers import SentenceTransformer

            torch.set_num_threads(self._threads)
            self._model = SentenceTransformer(
                str(self.directory), device="cpu", local_files_only=True
            )
        return self._model

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)
        with self._lock:
            vectors = self._load().encode(
                texts,
                batch_size=16,
                normalize_embeddings=True,
                convert_to_numpy=True,
                show_progress_bar=False,
            )
        return np.asarray(vectors, dtype=np.float32)

    def count_tokens(self, text: str) -> int:
        with self._lock:
            tokenizer = self._load().tokenizer
            return len(tokenizer.tokenize(text))


def chunk_text(
    text: str,
    count_tokens: Callable[[str], int],
    max_tokens: int = CHUNK_TOKENS,
    overlap_lines: int = 2,
) -> list[str]:
    """Split text on line boundaries into chunks of at most ``max_tokens``.

    Consecutive chunks share a few lines so that a passage cut at a boundary is
    still whole in one of them. Over-long single lines are split on words.
    """
    pieces: list[tuple[str, int]] = []
    for line in text.split("\n"):
        if not line.strip():
            continue
        size = count_tokens(line)
        if size <= max_tokens:
            pieces.append((line, size))
        else:
            pieces.extend(_split_long_line(line, count_tokens, max_tokens))

    chunks: list[str] = []
    current: list[tuple[str, int]] = []
    used = 0
    for piece in pieces:
        if current and used + piece[1] > max_tokens:
            chunks.append("\n".join(line for line, _ in current))
            current = current[-overlap_lines:] if overlap_lines else []
            used = sum(size for _, size in current)
            while current and used + piece[1] > max_tokens:
                used -= current.pop(0)[1]
        current.append(piece)
        used += piece[1]
    if current:
        chunks.append("\n".join(line for line, _ in current))
    return chunks


def _split_long_line(
    line: str, count_tokens: Callable[[str], int], max_tokens: int
) -> list[tuple[str, int]]:
    parts: list[tuple[str, int]] = []
    words: list[str] = []
    used = 0
    for word in line.split():
        size = count_tokens(word)
        if size > max_tokens:
            # A single huge token run (minified code, base64): cut by characters.
            step = max_tokens  # one token covers at least one character
            for start in range(0, len(word), step):
                fragment = word[start : start + step]
                parts.append((fragment, count_tokens(fragment)))
            continue
        if words and used + size > max_tokens:
            parts.append((" ".join(words), used))
            words, used = [], 0
        words.append(word)
        used += size
    if words:
        parts.append((" ".join(words), used))
    return parts


def embedding_inputs(app_name: str, title: str, chunks: list[str]) -> list[str]:
    """Prefix each chunk with its window context, which carries topic information."""
    header = f"{title} ({app_name})"[:HEADER_CHARS]
    return [f"{header}\n{chunk}" for chunk in chunks]
