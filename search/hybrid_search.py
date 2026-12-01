"""The search entry point used by the application and the benchmarks."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace
from enum import Enum

from core.embeddings import Embedder
from search.keyword_search import corrections, keyword_search, query_terms
from search.query_parser import parse_query
from search.ranking import nearly_same, reciprocal_rank_fusion, token_set
from search.semantic_search import MIN_SIMILARITY, semantic_search
from storage.database import Memory, MemoryFilter
from storage.library import Library

log = logging.getLogger(__name__)

SNIPPET_LINES = 4
SNIPPET_WIDTH = 140


class SearchMode(str, Enum):
    HYBRID = "hybrid"
    KEYWORD = "keyword"
    SEMANTIC = "semantic"


@dataclass(frozen=True)
class SearchResult:
    memory: Memory
    score: float  # rank-fusion score: only meaningful for ordering, not a probability
    snippet: str
    keyword_rank: int | None
    semantic_rank: int | None
    similar_count: int = 0  # near-identical results folded into this one

    @property
    def matched_by(self) -> str:
        sources = []
        if self.keyword_rank is not None:
            sources.append("Keyword")
        if self.semantic_rank is not None:
            sources.append("Semantic")
        return " + ".join(sources)


@dataclass(frozen=True)
class SearchResponse:
    results: list[SearchResult]
    latency_ms: float
    terms: list[str]
    date_label: str = ""
    warning: str = ""


class SearchEngine:
    def __init__(self, library: Library, embedder: Embedder) -> None:
        self.library = library
        self.embedder = embedder

    def search(
        self,
        query: str,
        filters: MemoryFilter | None = None,
        *,
        limit: int = 30,
        mode: SearchMode = SearchMode.HYBRID,
        min_similarity: float = MIN_SIMILARITY,
        collapse: bool = True,
        record: bool = True,
    ) -> SearchResponse:
        started = time.perf_counter()
        filters = filters or MemoryFilter()
        parsed = parse_query(query)
        text = parsed.text
        date_label = ""
        # Date filters chosen in the UI take priority over words in the query.
        if parsed.date_label and filters.start is None and filters.end is None:
            date_label = parsed.date_label
            filters = replace(
                filters,
                start=parsed.start,
                end=parsed.end,
                hour_from=filters.hour_from if filters.hour_from is not None else parsed.hour_from,
                hour_to=filters.hour_to if filters.hour_to is not None else parsed.hour_to,
            )
        elif not parsed.date_label:
            text = query.strip()
        terms = query_terms(text)
        warning = ""

        keyword_ids: list[int] = []
        if mode in (SearchMode.HYBRID, SearchMode.KEYWORD):
            corrected = corrections(self.library.db, text)
            keyword_ids = [
                i
                for i, _ in keyword_search(
                    self.library.db, text, filters, corrected=corrected
                )
            ]
            # Corrected words are highlighted in the results too.
            terms = terms + [word for words in corrected.values() for word in words]

        semantic_chunks: dict[int, str] = {}
        semantic_ids: list[int] = []
        if mode in (SearchMode.HYBRID, SearchMode.SEMANTIC):
            if self.embedder.available():
                hits = semantic_search(
                    self.library,
                    self.embedder,
                    text,
                    filters,
                    min_similarity=min_similarity,
                )
                semantic_ids = [hit.memory_id for hit in hits]
                semantic_chunks = {hit.memory_id: hit.chunk_text for hit in hits}
            else:
                warning = "Semantic search is unavailable: the embedding model is not installed."

        if not text:
            # A query that is only a date ("yesterday") lists that period.
            keyword_ids = [m.id for m in self.library.db.list_memories(filters, limit)]

        fused = reciprocal_rank_fusion([keyword_ids, semantic_ids])
        memories = self.library.db.get_memories([i for i, _ in fused])
        keyword_ranks = {i: rank for rank, i in enumerate(keyword_ids, start=1)}
        semantic_ranks = {i: rank for rank, i in enumerate(semantic_ids, start=1)}

        results: list[SearchResult] = []
        seen: list[tuple[str, str, frozenset[str]]] = []
        for memory_id, score in fused:
            memory = memories.get(memory_id)
            if memory is None:
                continue
            if collapse:
                tokens = token_set(memory.ocr_text)
                duplicate_of = next(
                    (
                        index
                        for index, (app, title, other) in enumerate(seen)
                        if app == memory.app_name
                        and title == memory.window_title
                        and nearly_same(tokens, other)
                    ),
                    None,
                )
                if duplicate_of is not None:
                    kept = results[duplicate_of]
                    results[duplicate_of] = replace(kept, similar_count=kept.similar_count + 1)
                    continue
                if len(results) >= limit:
                    continue
                seen.append((memory.app_name, memory.window_title, tokens))
            elif len(results) >= limit:
                break
            results.append(
                SearchResult(
                    memory=memory,
                    score=score,
                    snippet=make_snippet(
                        memory.ocr_text, terms, semantic_chunks.get(memory_id, "")
                    ),
                    keyword_rank=keyword_ranks.get(memory_id),
                    semantic_rank=semantic_ranks.get(memory_id),
                )
            )

        latency = (time.perf_counter() - started) * 1000
        if record:
            self.library.db.log_search(time.time(), latency)
        return SearchResponse(results, latency, terms, date_label, warning)


def make_snippet(text: str, terms: list[str], semantic_chunk: str = "") -> str:
    """The lines containing the most query terms, else the best semantic chunk."""
    lines = [line for line in text.split("\n") if line.strip()]
    lowered = [term.lower() for term in terms]

    def hits(window: list[str]) -> int:
        joined = "\n".join(window).lower()
        return sum(term in joined for term in lowered)

    best_start, best_hits = 0, 0
    for start in range(len(lines)):
        count = hits(lines[start : start + SNIPPET_LINES])
        if count > best_hits:
            best_start, best_hits = start, count
    if best_hits:
        # Start one line before the first matching line where possible.
        first = next(
            i
            for i in range(best_start, len(lines))
            if any(term in lines[i].lower() for term in lowered)
        )
        chosen = lines[max(first - 1, 0) : max(first - 1, 0) + SNIPPET_LINES]
    elif semantic_chunk:
        chosen = [line for line in semantic_chunk.split("\n") if line.strip()][:SNIPPET_LINES]
    else:
        chosen = lines[:SNIPPET_LINES]
    return "\n".join(
        line if len(line) <= SNIPPET_WIDTH else line[: SNIPPET_WIDTH - 1] + "…"
        for line in chosen
    )
