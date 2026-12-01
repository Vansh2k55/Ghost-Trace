"""Redaction, migrations, retention, search tolerance, partial OCR and capture controls."""

from __future__ import annotations

import sqlite3
import time

import numpy as np
import pytest
from PIL import Image, ImageDraw

from config.settings import Settings
from core.ocr_engine import OcrLine, OcrResult
from core.pipeline import ProcessingPipeline, changed_band, decode_boxes
from core.privacy import redact_lines, redact_text
from search.keyword_search import keyword_search
from services.processing_service import ProcessingService
from storage.database import _SCHEMA, MAX_INDEX_ATTEMPTS, Database, MemoryFilter
from storage.library import DELETE_BATCH
from storage.retention import SECONDS_PER_DAY, apply_retention

from conftest import FakeOcr, frame


def capture(library, *, when=None, image=None, title="window", url=""):
    return library.add_capture(
        frame(1) if image is None else image,
        captured_at=time.time() if when is None else when,
        app_name="Google Chrome",
        process_name="chrome.exe",
        window_title=title,
        quality=90,
        url=url,
    )


# -- redaction ------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "secret"),
    [
        ("DB_PASSWORD=hunterhunter", "hunterhunter"),
        ("export API_KEY=abcdefghij", "abcdefghij"),
        ("My password is Tr0ub4dor&3", "Tr0ub4dor&3"),
        ("Password:\nTr0ub4dor&3", "Tr0ub4dor&3"),
        ("Enter OTP\n\n  482913", "482913"),
        ("Your OTP is 482913", "482913"),
        ("482913 is your verification code", "482913"),
        ("AccountKey=Zm9vYmFyYmF6cXV4Zm9vYmFyYmF6cXV4Zm9vYmFy==", "Zm9vYmFy"),
        ("https://x.blob.core.windows.net/a?sv=1&sig=abcdefghijklmnopqrstuvwx", "abcdefgh"),
        ("Aadhaar 2345 6789 0123", "2345 6789 0123"),
        ("ID 2341 2341 2346", "2341 2341 2346"),  # valid check digit, no label
        ("PAN ABCDE1234F", "ABCDE1234F"),
        ("holder ABCPE1234F", "ABCPE1234F"),
    ],
)
def test_new_secret_formats_are_redacted(text, secret):
    assert secret not in redact_text(text)


@pytest.mark.parametrize(
    "text",
    [
        "The password is required",
        "Password:\nForgot your password?",
        "MAX_TOKENS=4096",
        "CHUNK_TOKENS=200",
        "PWD=/home/user/project",
        "API_KEY=${API_KEY}",
        "TOKEN=os.getenv('TOKEN')",
        "password = request.password",
        "order 2345 6789 0123 shipped",  # not a valid Aadhaar check digit
        "build 482913 passed",
        "token\nvalue",
    ],
)
def test_ordinary_text_is_not_redacted(text):
    assert redact_text(text) == text


def test_value_below_label_flags_the_value_line():
    result = redact_lines(["Password", "s3cret!!", "Submit"])
    assert result.flagged == [1] and result.lines[2] == "Submit"


# -- migrations -------------------------------------------------------------------


def test_version_one_database_is_upgraded_and_keeps_its_rows(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)
    old.executescript(_SCHEMA)
    old.execute(
        "INSERT INTO memories (captured_at,last_seen_at,app_name,process_name,image_path,"
        "image_bytes,width,height,ocr_text,status) VALUES (1,1,'a','a.exe','p',1,1,1,"
        "'kept words','done')"
    )
    old.execute("PRAGMA user_version=1")
    old.commit()
    old.close()

    database = Database(path)
    memory = database.get_memory(1)
    assert memory.ocr_text == "kept words" and memory.pinned == 0 and memory.url == ""
    assert database.connection().execute("PRAGMA user_version").fetchone()[0] == 2
    assert keyword_search(database, "kept", MemoryFilter())
    database.close()
    Database(path).close()  # opening again does not repeat the migration


# -- retention, pinning, deletion -------------------------------------------------


def test_pinned_memories_survive_automatic_deletion(library):
    old = time.time() - 40 * SECONDS_PER_DAY
    kept, removed = capture(library, when=old), capture(library, when=old)
    library.set_pinned(kept, True)
    apply_retention(library, Settings(retention_days=30))
    assert library.db.get_memory(kept) and not library.db.get_memory(removed)
    assert library.db.memory_ids(MemoryFilter(pinned=True)) == [kept]


def test_storage_limit_stops_when_only_pinned_memories_remain(library):
    memory_id = capture(library)
    library.set_pinned(memory_id, True)
    settings = Settings(retention_days=0)
    settings.max_storage_mb = 0.00001
    apply_retention(library, settings)
    assert library.db.get_memory(memory_id)


def test_large_deletions_are_split_into_batches(library, monkeypatch):
    monkeypatch.setattr("storage.library.DELETE_BATCH", 2)
    for _ in range(5):
        capture(library)
    sizes = []
    original = library.delete
    monkeypatch.setattr(library, "delete", lambda ids: sizes.append(len(ids)) or original(ids))
    assert library.delete_matching(MemoryFilter()) == 5 and sizes == [2, 2, 1]
    assert DELETE_BATCH > 1


def test_old_screenshots_are_shrunk_once_and_keep_text(library, embedder):
    noise = Image.fromarray(np.random.default_rng(1).integers(0, 255, (300, 400, 3), np.uint8))
    old = time.time() - 10 * SECONDS_PER_DAY
    memory_id = capture(library, when=old, image=noise)
    pipeline = ProcessingPipeline(library, FakeOcr("still searchable"), embedder)
    pipeline.process(library.db.get_memory(memory_id), Settings())
    before = library.db.get_memory(memory_id)

    apply_retention(library, Settings(compress_after_days=5))
    after = library.db.get_memory(memory_id)
    assert after.compressed and after.image_bytes < before.image_bytes
    assert after.ocr_text == "still searchable" and (after.width, after.height) == (400, 300)
    assert library.screenshots.load(after.image_path).size == (240, 180)


# -- indexing retries ---------------------------------------------------------------


def test_failing_index_is_abandoned(library, embedder, settings_store):
    embedder.installed = False
    pipeline = ProcessingPipeline(library, FakeOcr("text"), embedder)
    memory_id = capture(library)
    pipeline.process(library.db.get_memory(memory_id), Settings())

    embedder.installed = True

    def broken(texts):
        raise RuntimeError("model failure")

    embedder.encode = broken
    errors: list[str] = []
    service = ProcessingService(library, settings_store, pipeline, on_error=errors.append)
    service._shutdown.wait = lambda seconds: False
    worked = [service.process_next() for _ in range(MAX_INDEX_ATTEMPTS + 3)]
    assert worked == [True] * MAX_INDEX_ATTEMPTS + [False] * 3
    assert len(errors) == 1 and library.db.get_memory(memory_id).ocr_text == "text"


def test_battery_delay_ends_before_the_queue_fills(library, embedder, settings_store):
    settings_store.current.delay_ocr_on_battery = True
    settings_store.current.max_pending_ocr = 5
    pipeline = ProcessingPipeline(library, FakeOcr(), embedder)
    service = ProcessingService(library, settings_store, pipeline, on_battery=lambda: True)
    for number in range(3):
        capture(library)
    assert service.deferred() and not service.process_next()
    capture(library)  # 4 of 5: process now
    assert not service.deferred() and service.process_next()


# -- search ---------------------------------------------------------------------------


def test_prefix_and_misspelt_words_match(library, add_memory, engine):
    target = add_memory("application configuration loaded")
    add_memory("completely different content")
    for query in ("configuration", "config", "configuraton"):
        assert [i for i, _ in keyword_search(library.db, query, MemoryFilter())] == [target]
    response = engine.search("configuraton")
    assert response.results[0].memory.id == target and "configuration" in response.terms


def test_quoted_phrases_are_not_extended(library, add_memory):
    add_memory("configuration")
    assert keyword_search(library.db, '"config"', MemoryFilter()) == []


def test_exact_matches_rank_before_prefix_matches(library, add_memory):
    longer = add_memory("testing framework")
    exact = add_memory("test results")
    ranked = [i for i, _ in keyword_search(library.db, "test", MemoryFilter())]
    assert ranked == [exact, longer]


# -- partial recognition ---------------------------------------------------------------


def page(lines: dict[int, int]) -> Image.Image:
    """A 400x600 frame with a bar of the given width at each given height."""
    image = Image.new("RGB", (400, 600), "white")
    draw = ImageDraw.Draw(image)
    for top, width in lines.items():
        draw.rectangle((20, top, 20 + width, top + 16), fill="black")
    return image


class StripOcr:
    """Returns fixed lines for a full frame and one new line for a strip."""

    def __init__(self):
        self.sizes: list[tuple[int, int]] = []

    def recognize(self, image, left_margin=None):
        self.sizes.append(image.size)
        if image.height == 600:
            lines = [OcrLine("first", (20, 40, 120, 56)), OcrLine("second", (20, 400, 140, 416))]
        else:
            lines = [OcrLine("second changed", (20, 12, 200, 28))]
        return OcrResult(lines, 1.0)


def test_only_the_changed_strip_is_read(library, embedder):
    ocr = StripOcr()
    pipeline = ProcessingPipeline(library, ocr, embedder)
    first = capture(library, image=page({40: 100, 400: 120}))
    pipeline.process(library.db.get_memory(first), Settings())
    second = capture(library, image=page({40: 100, 400: 180}))
    library.db.connection().execute("UPDATE memories SET changed_ratio=0.1 WHERE id=?", (second,))
    pipeline.process(library.db.get_memory(second), Settings())

    memory = library.db.get_memory(second)
    assert memory.ocr_text == "first\nsecond changed"
    assert ocr.sizes[1][1] < 100
    boxes = decode_boxes(memory.ocr_boxes)
    assert boxes[0] == (20, 40, 120, 56) and 380 < boxes[1][1] < 420


def test_a_redacted_predecessor_forces_a_full_read(library, embedder):
    ocr = StripOcr()
    pipeline = ProcessingPipeline(library, ocr, embedder)
    first = capture(library, image=page({40: 100, 400: 120}))
    pipeline.process(library.db.get_memory(first), Settings())
    library.db.connection().execute("UPDATE memories SET redactions=1 WHERE id=?", (first,))
    second = capture(library, image=page({40: 100, 400: 180}))
    pipeline.process(library.db.get_memory(second), Settings())
    assert ocr.sizes[1] == (400, 600)


def test_changed_band_covers_whole_lines_and_rejects_large_changes():
    before = page({100: 50, 130: 50})
    after = page({100: 90, 130: 50})
    top, bottom = changed_band(before, after, [(20, 90, 100, 135)])
    assert top <= 90 and bottom >= 135
    assert changed_band(before, before, []) is None
    assert changed_band(before, Image.new("RGB", (400, 600), "black"), []) is None
