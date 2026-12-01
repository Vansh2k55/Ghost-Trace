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
# Pinned so that every installation downloads the same, tested files.
MODEL_REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL_FILES = ("tokenizer.json", "onnx/model.onnx")
MAX_TOKENS = 256
BATCH_SIZE = 16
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
        revision=MODEL_REVISION,
        local_dir=target,
        allow_patterns=list(MODEL_FILES),
    )
    return target


class SentenceEmbedder:
    """all-MiniLM-L6-v2 on ONNX Runtime: mean pooling, then L2 normalisation.

    Loads from disk on first use and never goes to the network. The vectors match
    those of the original PyTorch model to within floating-point error.
    """

    dimension = DIMENSION

    def __init__(self, directory: Path | None = None, threads: int = 4) -> None:
        self.directory = directory or model_directory()
        self._threads = threads
        self._session = None
        self._batcher = None  # truncates and pads for the model
        self._counter = None  # counts tokens of whole text
        self._lock = threading.Lock()

    def available(self) -> bool:
        return all((self.directory / name).exists() for name in MODEL_FILES)

    def _load(self) -> None:
        if self._session is not None:
            return
        if not self.available():
            raise ModelMissingError(
                "The embedding model is not installed. Run "
                "'GhostTrace --download-model' once."
            )
        import onnxruntime
        from tokenizers import Tokenizer

        vocabulary = str(self.directory / "tokenizer.json")
        batcher = Tokenizer.from_file(vocabulary)
        batcher.enable_truncation(max_length=MAX_TOKENS)
        batcher.enable_padding()
        counter = Tokenizer.from_file(vocabulary)
        counter.no_truncation()
        counter.no_padding()
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = self._threads
        options.inter_op_num_threads = 1
        self._session = onnxruntime.InferenceSession(
            str(self.directory / "onnx" / "model.onnx"),
            sess_options=options,
            providers=["CPUExecutionProvider"],
        )
        self._batcher, self._counter = batcher, counter

    def encode(self, texts: list[str]) -> np.ndarray:
        if not texts:
            return np.empty((0, self.dimension), dtype=np.float32)
        batches: list[np.ndarray] = []
        with self._lock:
            self._load()
            for start in range(0, len(texts), BATCH_SIZE):
                encoded = self._batcher.encode_batch(texts[start : start + BATCH_SIZE])
                mask = np.array([e.attention_mask for e in encoded], np.int64)
                hidden = self._session.run(
                    None,
                    {
                        "input_ids": np.array([e.ids for e in encoded], np.int64),
                        "attention_mask": mask,
                        "token_type_ids": np.array([e.type_ids for e in encoded], np.int64),
                    },
                )[0]
                weights = mask[..., None].astype(np.float32)
                pooled = (hidden * weights).sum(axis=1) / weights.sum(axis=1)
                norms = np.linalg.norm(pooled, axis=1, keepdims=True)
                batches.append(pooled / np.maximum(norms, 1e-12))
        return np.concatenate(batches).astype(np.float32)

    def count_tokens(self, text: str) -> int:
        with self._lock:
            self._load()
            return len(self._counter.encode(text, add_special_tokens=False).ids)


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
