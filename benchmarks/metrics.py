"""Evaluation metrics."""

from __future__ import annotations

import re
from collections import Counter
from typing import Sequence


def edit_distance(first: str, second: str) -> int:
    """Levenshtein distance."""
    if len(first) < len(second):
        first, second = second, first
    previous = list(range(len(second) + 1))
    for row, a in enumerate(first, start=1):
        current = [row]
        for column, b in enumerate(second, start=1):
            current.append(
                min(previous[column] + 1, current[-1] + 1, previous[column - 1] + (a != b))
            )
        previous = current
    return previous[-1]


def normalise_ocr(text: str, strip_line_numbers: bool) -> str:
    """Collapse whitespace; optionally drop editor line numbers."""
    lines = []
    for line in text.split("\n"):
        if strip_line_numbers:
            line = re.sub(r"^\s*\d{1,3}(?=\s|$)", "", line)
        if line.strip():
            lines.append(" ".join(line.split()))
    return " ".join(lines)


def character_error_rate(truth: str, recognised: str) -> float:
    return edit_distance(truth, recognised) / max(len(truth), 1)


def word_recall(truth: str, recognised: str) -> float:
    """Fraction of identifier-like words in the truth that were read exactly."""
    expected = Counter(re.findall(r"\w+", truth.lower()))
    found = Counter(re.findall(r"\w+", recognised.lower()))
    total = sum(expected.values())
    return sum((expected & found).values()) / total if total else 1.0


def precision_at_k(ranked: Sequence[str], relevant: set[str], k: int = 5) -> float:
    return sum(item in relevant for item in ranked[:k]) / k


def recall_at_k(ranked: Sequence[str], relevant: set[str], k: int = 5) -> float:
    return sum(item in relevant for item in ranked[:k]) / len(relevant)


def reciprocal_rank(ranked: Sequence[str], relevant: set[str]) -> float:
    return next((1 / rank for rank, item in enumerate(ranked, 1) if item in relevant), 0.0)
