import time
from datetime import datetime

from core.embeddings import chunk_text
from search.hybrid_search import SearchMode, make_snippet
from search.keyword_search import keyword_search, query_terms
from search.query_parser import parse_query
from search.ranking import nearly_same, reciprocal_rank_fusion, token_set
from storage.database import MemoryFilter

EVERYTHING = MemoryFilter()


def test_query_terms_drop_filler_words():
    assert query_terms("Show me the Python error I encountered") == ["Python", "error"]
    assert query_terms('find "train test" in my code') == ["train test"]
    assert query_terms("what was it") == ["what", "was", "it"]
    assert query_terms("?? !!") == []


def test_keyword_search_exact_identifiers(library, add_memory):
    target = add_memory("X_train, X_test = train_test_split(X, y)")
    add_memory("the train was late and we split the test")
    assert keyword_search(library.db, "train_test_split", EVERYTHING)[0][0] == target
    assert len(keyword_search(library.db, "train_test_split", EVERYTHING)) == 1


def test_keyword_search_handles_punctuation_safely(library, add_memory):
    target = add_memory("KeyError: 'churn_label' in frame[\"churn_label\"]")
    for query in ["KeyError: 'churn_label'", 'frame["churn_label"]', "a AND OR NOT (", '"', "*"]:
        keyword_search(library.db, query, EVERYTHING)  # must not raise
    assert keyword_search(library.db, "KeyError churn_label", EVERYTHING)[0][0] == target


def test_keyword_search_prefers_all_terms(library, add_memory):
    one = add_memory("random numbers only")
    both = add_memory("random forest classifier")
    assert [i for i, _ in keyword_search(library.db, "random forest", EVERYTHING)] == [both, one]


def test_semantic_search_ranks_related_text(engine, add_memory):
    cloud = add_memory("cloud computing servers storage providers")
    add_memory("tomato basil pasta sauce garlic")
    results = engine.search("cloud storage servers", mode=SearchMode.SEMANTIC).results
    assert results[0].memory.id == cloud and results[0].matched_by == "Semantic"


def test_hybrid_combines_and_reports_sources(engine, add_memory):
    target = add_memory("gradient descent optimiser learning rate")
    add_memory("weekend hiking trail photographs")
    response = engine.search("gradient descent learning rate")
    top = response.results[0]
    assert top.memory.id == target and top.matched_by == "Keyword + Semantic"
    assert abs(top.score - 2 / 61) < 1e-9
    assert "gradient" in top.snippet
    assert engine.library.db.average_search_ms() is not None


def test_chunks_are_aggregated_per_memory(engine, library, add_memory):
    long_text = "\n".join(f"database index tuning line {i} " + "word " * 40 for i in range(30))
    memory_id = add_memory(long_text)
    assert len(library.db.chunk_ids()) > 1
    results = engine.search("database index tuning").results
    assert [r.memory.id for r in results] == [memory_id]


def test_redundant_results_are_collapsed(engine, add_memory):
    text = "kubernetes deployment rollout status previous replica set controller"
    add_memory(text, title="docs")
    add_memory(text, title="docs")
    add_memory(text, title="another page")
    results = engine.search("kubernetes rollout").results
    assert len(results) == 2 and sum(r.similar_count for r in results) == 1
    assert len(engine.search("kubernetes rollout", collapse=False).results) == 3


def test_filters_apply_to_both_methods(engine, add_memory):
    add_memory("python traceback error", app="Google Chrome")
    code = add_memory("python traceback error here", app="Visual Studio Code")
    results = engine.search("python error", MemoryFilter(apps=("Visual Studio Code",))).results
    assert [r.memory.id for r in results] == [code]
    assert engine.search("python error", MemoryFilter(end=0.0)).results == []


def test_date_words_filter_results(engine, add_memory):
    now = time.time()
    yesterday = add_memory("python error traceback", when=now - 86_400)
    add_memory("python error traceback again now", when=now)
    response = engine.search("python error yesterday")
    assert response.date_label == "yesterday"
    assert [r.memory.id for r in response.results] == [yesterday]
    only_date = engine.search("yesterday")
    assert [r.memory.id for r in only_date.results] == [yesterday]


def test_works_without_embedding_model(engine, add_memory, embedder):
    memory_id = add_memory("offline keyword only")
    embedder.installed = False
    response = engine.search("keyword")
    assert [r.memory.id for r in response.results] == [memory_id] and response.warning


def test_empty_library_and_no_match(engine):
    assert engine.search("anything").results == []


def test_date_parsing():
    now = datetime(2026, 5, 14, 15, 0)  # a Thursday

    def span(query):
        parsed = parse_query(query, now)
        return (
            parsed.text,
            datetime.fromtimestamp(parsed.start).day,
            datetime.fromtimestamp(parsed.end).day,
        )

    assert span("errors yesterday") == ("errors", 13, 14)
    assert span("what I read on Monday") == ("what I read", 11, 12)
    assert span("sql last week") == ("sql", 4, 11)
    assert span("sql this week") == ("sql", 11, 15)  # up to today
    assert span("logs 3 days ago") == ("logs", 11, 12)
    assert span("notes last Thursday") == ("notes", 7, 8)
    assert span("notes in the past 3 days") == ("notes", 12, 15)
    assert parse_query("python yesterday morning", now).hour_to == 11
    assert parse_query("last month report", now).text == "report"
    assert parse_query("random forest", now).start is None


def test_reciprocal_rank_fusion():
    fused = reciprocal_rank_fusion([[1, 2, 3], [3, 1]])
    assert [item for item, _ in fused] == [1, 3, 2]
    assert fused[0][1] == 1 / 61 + 1 / 62
    assert reciprocal_rank_fusion([[], []]) == []


def test_near_duplicate_text():
    assert nearly_same(token_set("a b c"), token_set("C B A"))
    assert not nearly_same(token_set("a b c"), token_set("a b d"))


def test_chunking_keeps_all_content_within_limit():
    text = "\n".join(f"line{i} alpha beta gamma" for i in range(100))
    chunks = chunk_text(text, lambda s: len(s.split()), max_tokens=40)
    assert len(chunks) > 1 and all(len(c.split()) <= 40 for c in chunks)
    joined = " ".join(chunks)
    assert all(f"line{i} " in joined for i in range(100))
    long_line = chunk_text("word " * 500, lambda s: len(s.split()), max_tokens=40)
    assert sum(len(c.split()) for c in long_line) >= 500
    assert chunk_text("   \n  ", lambda s: len(s.split())) == []


def test_snippet_shows_matching_lines():
    text = "\n".join(["header", *[f"filler {i}" for i in range(20)], "the needle here", "after"])
    assert "needle" in make_snippet(text, ["needle"])
    assert make_snippet(text, ["absent"], "chunk line") == "chunk line"
