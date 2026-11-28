"""Embedding similarity search, aggregated from chunks to memories."""

from __future__ import annotations

from dataclasses import dataclass

from core.embeddings import Embedder
from storage.database import MemoryFilter
from storage.library import Library

# Below this cosine similarity MiniLM matches are essentially unrelated.
MIN_SIMILARITY = 0.18


@dataclass(frozen=True)
class SemanticHit:
    memory_id: int
    similarity: float
    chunk_text: str
    matching_chunks: int


def semantic_search(
    library: Library,
    embedder: Embedder,
    query: str,
    filters: MemoryFilter,
    limit: int = 100,
    min_similarity: float = MIN_SIMILARITY,
) -> list[SemanticHit]:
    if not query.strip() or not len(library.vectors):
        return []
    allowed = None if filters.is_empty else library.db.chunk_ids(filters)
    vector = embedder.encode([query])[0]
    # Several chunks can belong to one memory, so fetch more than ``limit``.
    matches = [
        (chunk_id, score)
        for chunk_id, score in library.vectors.search(vector, limit * 4, allowed)
        if score >= min_similarity
    ]
    chunks = library.db.get_chunks([chunk_id for chunk_id, _ in matches])
    best: dict[int, tuple[float, str]] = {}
    counts: dict[int, int] = {}
    for chunk_id, score in matches:  # already sorted best first
        if chunk_id not in chunks:
            continue
        memory_id, text = chunks[chunk_id]
        counts[memory_id] = counts.get(memory_id, 0) + 1
        best.setdefault(memory_id, (score, text))
    return [
        SemanticHit(memory_id, score, text, counts[memory_id])
        for memory_id, (score, text) in list(best.items())[:limit]
    ]
