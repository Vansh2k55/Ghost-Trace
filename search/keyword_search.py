"""SQLite FTS5 search with safe query construction."""

from __future__ import annotations

import difflib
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
MIN_PREFIX_LENGTH = 3
MIN_TYPO_LENGTH = 5
# difflib similarity needed to treat an indexed word as the intended one.
TYPO_SIMILARITY = 0.8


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


def _prefix(term: str, phrases: set[str]) -> str:
    """Match words beginning with ``term``, unless the user quoted it."""
    suffix = "" if term in phrases or len(term) < MIN_PREFIX_LENGTH else " *"
    return _quote(term) + suffix


def corrections(database: Database, query: str) -> dict[str, list[str]]:
    """Indexed words close to query words that match nothing, such as typos."""
    phrases = set(re.findall(r'"([^"]+)"', query))
    found: dict[str, list[str]] = {}
    for term in query_terms(query):
        word = term.lower()
        if term in phrases or len(word) < MIN_TYPO_LENGTH or not word.isalpha():
            continue
        present = database.connection().execute(
            "SELECT 1 FROM memories_fts WHERE memories_fts MATCH ? LIMIT 1",
            (_quote(term) + " *",),
        ).fetchone()
        if present:
            continue
        candidates = database.terms_like(word[0], len(word) - 2, len(word) + 2)
        close = difflib.get_close_matches(word, candidates, n=3, cutoff=TYPO_SIMILARITY)
        if close:
            found[term] = close
    return found


def keyword_search(
    database: Database,
    query: str,
    filters: MemoryFilter,
    limit: int = 100,
    corrected: dict[str, list[str]] | None = None,
) -> list[tuple[int, float]]:
    """Return (memory id, bm25 relevance) pairs, strictest matches first.

    Order: all words exactly, any word exactly, then the looser matches (words as
    prefixes, and corrections of misspelt ones), so that looser matching only ever
    adds results below the exact ones.
    """
    terms = query_terms(query)
    if not terms:
        return []
    phrases = {p.strip() for p in re.findall(r'"([^"]+)"', query)}
    corrected = corrections(database, query) if corrected is None else corrected
    exact = [_quote(term) for term in terms]
    prefixed = [_prefix(term, phrases) for term in terms]
    either: list[str] = []
    for term, expression in zip(terms, prefixed):
        either.append(expression)
        either.extend(_quote(word) for word in corrected.get(term, ()))
    expressions = [
        " AND ".join(exact),
        " OR ".join(exact),
        " AND ".join(prefixed),
        " OR ".join(either),
    ]
    expressions = list(dict.fromkeys(expressions))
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
