"""Reciprocal Rank Fusion and removal of redundant results."""

from __future__ import annotations

import re
from typing import Iterable, Sequence

RRF_K = 60


def reciprocal_rank_fusion(
    rankings: Iterable[Sequence[int]], k: int = RRF_K
) -> list[tuple[int, float]]:
    """Combine ranked id lists. Each list adds 1 / (k + rank) to an id's score.

    Only ranks are used, so BM25 values and cosine similarities, which are on
    unrelated scales, never need to be normalised against each other.
    """
    scores: dict[int, float] = {}
    for ranking in rankings:
        for rank, item in enumerate(dict.fromkeys(ranking), start=1):
            scores[item] = scores.get(item, 0.0) + 1.0 / (k + rank)
    # Ties go to the newer memory (higher id) for a stable, useful order.
    return sorted(scores.items(), key=lambda pair: (-pair[1], -pair[0]))


def token_set(text: str) -> frozenset[str]:
    return frozenset(re.findall(r"\w+", text.lower()))


def nearly_same(first: frozenset[str], second: frozenset[str], threshold: float = 0.92) -> bool:
    """Jaccard similarity of two token sets."""
    if not first and not second:
        return True
    return len(first & second) / len(first | second) >= threshold
