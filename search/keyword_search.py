"""SQLite FTS5 search with safe query construction."""

from __future__ import annotations

import re

from storage.database import Database, MemoryFilter

STOPWORDS = frozenset(
    """a about an and any are at be been code did do does encountered find for from get
    had has have i in is it its looking me my of on or read reading saw search seen show
    some that the there this to use used using was were what when where which with
    working write writing wrote""".split()
)

# bm25 column weights: OCR text, window title, application name.
_WEIGHTS = (1.0, 2.0, 0.5)


def query_terms(query: str) -> list[str]:
    """Quoted phrases plus the meaningful words of a query."""
    phrases = [p.strip() for p in re.findall(r'"([^"]+)"', query)]
    rest = re.sub(r'"[^"]*"', " ", query)
    words = [w.strip(".,;:!?()[]{}'`") for w in rest.split()]
    words = [w for w in words if re.search(r"\w", w)]
    meaningful = [w for w in words if w.lower() not in STOPWORDS]
    # A query made only of common words is searched as typed.
    terms = phrases + (meaningful or ([] if phrases else words))
    return list(dict.fromkeys(t for t in terms if re.search(r"\w", t)))


def _quote(term: str) -> str:
    # Quoting makes punctuation literal: "train_test_split" becomes a phrase query.
    return '"' + term.replace('"', '""') + '"'


def keyword_search(
    database: Database, query: str, filters: MemoryFilter, limit: int = 100
) -> list[tuple[int, float]]:
    """Return (memory id, bm25 relevance) pairs. Matches on all terms rank first."""
    terms = query_terms(query)
    if not terms:
        return []
    quoted = [_quote(term) for term in terms]
    expressions = [" AND ".join(quoted)]
    if len(quoted) > 1:
        expressions.append(" OR ".join(quoted))
    where, params = filters.sql("m")
    results: dict[int, float] = {}
    for expression in expressions:
        rows = database.connection().execute(
            "SELECT m.id, bm25(memories_fts, ?, ?, ?) AS score FROM memories_fts"
            " JOIN memories m ON m.id = memories_fts.rowid"
            f" WHERE memories_fts MATCH ? AND m.status='done' AND {where}"
            " ORDER BY score, m.captured_at DESC LIMIT ?",
            [*_WEIGHTS, expression, *params, limit],
        )
        for row in rows:
            results.setdefault(row[0], -row[1])  # bm25 is lower-is-better
        if len(results) >= limit:
            break
    return list(results.items())[:limit]
