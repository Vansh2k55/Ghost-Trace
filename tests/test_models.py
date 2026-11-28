"""Tests that use the real OCR and embedding models."""

import time

import pytest

from benchmarks.samples import SAMPLES_BY_NAME, render
from config.settings import Settings
from core.embeddings import CHUNK_TOKENS, SentenceEmbedder, chunk_text, embedding_inputs
from core.ocr_engine import RapidOcrEngine, Segment, arrange_lines
from core.pipeline import ProcessingPipeline
from search.hybrid_search import SearchEngine, SearchMode
from storage.library import Library


def test_layout_reconstruction():
    segments = [
        Segment("return x", (90, 40, 170, 56)),
        Segment("def f(x):", (50, 10, 140, 26)),
        Segment("# note", (200, 11, 260, 27)),
    ]
    lines = [line.text for line in arrange_lines(segments)]
    assert lines == ["def f(x):      # note", "    return x"]
    assert arrange_lines([]) == []


@pytest.fixture(scope="module")
def ocr():
    return RapidOcrEngine()


@pytest.fixture(scope="module")
def model():
    embedder = SentenceEmbedder()
    if not embedder.available():
        pytest.skip("embedding model not downloaded")
    return embedder


@pytest.mark.models
@pytest.mark.parametrize(
    ("name", "expected"),
    [
        ("random_forest", ["train_test_split", "RandomForestClassifier"]),  # dark code
        ("sql_window", ["PARTITION BY department", "pay_rank"]),  # light code
        ("python_keyerror", ["Traceback", "churn_label"]),  # terminal
        ("cloud_article", ["Cloud computing", "vendor lock-in"]),  # web page
    ],
)
def test_ocr_reads_sample_screens(ocr, name, expected):
    text = ocr.recognize(render(SAMPLES_BY_NAME[name])).text.lower()
    for phrase in expected:
        assert phrase.lower() in text


@pytest.mark.models
def test_ocr_blank_image(ocr):
    from PIL import Image

    assert ocr.recognize(Image.new("RGB", (400, 300), "black")).lines == []


@pytest.mark.models
def test_chunks_fit_the_model(model):
    text = "\n".join("def compute_value(alpha, beta): return alpha * beta" for _ in range(80))
    chunks = chunk_text(text, model.count_tokens)
    inputs = embedding_inputs("Visual Studio Code", "x" * 400, chunks)
    assert len(chunks) > 1
    assert all(model.count_tokens(c) <= CHUNK_TOKENS for c in chunks)
    assert all(model.count_tokens(t) <= 254 for t in inputs[:3])


@pytest.mark.models
def test_semantic_search_with_real_models(tmp_path, ocr, model):
    library = Library(tmp_path / "real", model.dimension)
    library.open()
    pipeline = ProcessingPipeline(library, ocr, model)
    for name in ("cloud_article", "recipe", "sleep_article"):
        sample = SAMPLES_BY_NAME[name]
        memory_id = library.add_capture(
            render(sample), captured_at=time.time(), app_name=sample.app,
            process_name="chrome.exe", window_title=sample.title, quality=85,
        )
        pipeline.process(library.db.get_memory(memory_id), Settings())
    engine = SearchEngine(library, model)
    # No words in common with the page: only meaning can match.
    results = engine.search("renting remote machines online", mode=SearchMode.SEMANTIC).results
    assert results and results[0].memory.window_title.startswith("What is Cloud")
    library.close()
