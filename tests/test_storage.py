import time

import pytest

from config.settings import Settings
from storage.database import MemoryFilter
from storage.library import Library
from storage.retention import apply_retention
from tests.conftest import frame

DAY = 86_400


def fts_matches(library, term):
    return library.db.connection().execute(
        "SELECT rowid FROM memories_fts WHERE memories_fts MATCH ?", (term,)
    ).fetchall()


def test_memory_round_trip(library, add_memory):
    memory_id = add_memory("def total(): pass", title="a.py", app="Visual Studio Code")
    memory = library.db.get_memory(memory_id)
    assert memory.status == "done" and memory.ocr_text == "def total(): pass"
    assert library.screenshots.resolve(memory.image_path).stat().st_size == memory.image_bytes
    assert len(library.vectors) == len(library.db.chunk_ids()) == 1


def test_delete_removes_file_text_metadata_and_vectors(library, add_memory):
    keep = add_memory("keepme alpha")
    doomed = add_memory("zebracorn secretive")
    path = library.screenshots.resolve(library.db.get_memory(doomed).image_path)
    assert fts_matches(library, "zebracorn")

    assert library.delete([doomed]) == 1

    assert library.db.get_memory(doomed) is None and not path.exists()
    assert not fts_matches(library, "zebracorn")
    assert library.db.chunk_ids() == sorted(library.vectors.ids())
    assert library.db.get_memory(keep) is not None and len(library.vectors) == 1
    # The deleted text is not left behind in the database files.
    library.db.compact()
    for file in library.data_dir.glob("ghosttrace.db*"):
        assert b"zebracorn" not in file.read_bytes()


def test_delete_period_and_clear(library, add_memory):
    now = time.time()
    old = add_memory("old note", when=now - 5 * DAY)
    new = add_memory("new note", when=now)
    assert library.delete_matching(MemoryFilter(end=now - DAY)) == 1
    assert library.db.memory_ids() == [new] and old != new
    library.clear()
    assert library.db.count_memories() == 0 and len(library.vectors) == 0
    assert library.screenshots.all_files() == []
    assert library.db.stat_totals()["stored"] == 0


def test_data_and_index_persist_across_restart(tmp_path, library, add_memory, embedder):
    memory_id = add_memory("persistent knowledge")
    ids = library.vectors.ids()
    library.close()
    reopened = Library(library.data_dir, embedder.dimension)
    reopened.open()
    try:
        assert reopened.db.get_memory(memory_id).ocr_text == "persistent knowledge"
        assert reopened.vectors.ids() == ids
    finally:
        reopened.close()


@pytest.mark.parametrize("damage", ["missing", "corrupt", "stale"])
def test_index_is_rebuilt_after_unclean_shutdown(library, add_memory, embedder, damage):
    add_memory("first entry")
    library.vectors.save()
    path = library.vectors.path
    stale = path.read_bytes()
    add_memory("second entry")
    library.vectors.save()
    expected = set(library.db.chunk_ids())
    if damage == "missing":
        path.unlink()
    elif damage == "corrupt":
        path.write_bytes(b"not an index")
    else:
        path.write_bytes(stale)
    library.db.close()  # simulate a crash: the index is not saved again
    reopened = Library(library.data_dir, embedder.dimension)
    reopened.open()
    try:
        assert reopened.vectors.ids() == expected
    finally:
        reopened.close()


def test_orphan_files_and_rows_are_cleaned(library, add_memory, embedder):
    kept = add_memory("kept")
    broken = add_memory("broken")
    library.screenshots.resolve(library.db.get_memory(broken).image_path).unlink()
    orphan, _ = library.screenshots.save(frame(5), time.time(), 80)
    library.open()
    assert library.db.memory_ids() == [kept]
    assert orphan not in library.screenshots.all_files()
    assert len(library.vectors) == 1


def test_paths_cannot_escape_storage(library):
    with pytest.raises(ValueError):
        library.screenshots.resolve("../../outside.webp")


def test_filters(library, add_memory):
    base = time.mktime((2026, 5, 10, 9, 30, 0, 0, 0, -1))
    morning = add_memory("a", when=base, app="Google Chrome")
    night = add_memory("b", when=base + 14 * 3600, app="Visual Studio Code")
    db = library.db
    assert db.memory_ids(MemoryFilter(apps=("Google Chrome",))) == [morning]
    assert db.memory_ids(MemoryFilter(hour_from=9, hour_to=9)) == [morning]
    assert db.memory_ids(MemoryFilter(hour_from=22, hour_to=2)) == [night]
    assert db.memory_ids(MemoryFilter(start=base + 1)) == [night]
    assert [m.id for m in db.list_memories(limit=1, offset=1)] == [morning]


def test_retention_by_age(library, add_memory):
    now = time.time()
    add_memory("ancient", when=now - 40 * DAY)
    recent = add_memory("recent", when=now - DAY)
    assert apply_retention(library, Settings(retention_days=30, max_storage_mb=0), now) == 1
    assert library.db.memory_ids() == [recent]
    assert apply_retention(library, Settings(retention_days=0, max_storage_mb=0), now) == 0


def test_storage_limit_removes_oldest_first(library, add_memory):
    ids = [add_memory(f"entry {i}", when=1000.0 + i) for i in range(4)]
    # Pretend each screenshot is 400 KB so a 1 MB limit holds only two.
    with library.db.write() as conn:
        conn.execute("UPDATE memories SET image_bytes=?", (400 * 1024,))
    apply_retention(library, Settings(retention_days=0, max_storage_mb=1))
    assert sorted(library.db.memory_ids()) == ids[2:]


def test_completion_after_deletion_does_not_resurrect(library, embedder):
    memory_id = library.add_capture(
        frame(), captured_at=time.time(), app_name="a", process_name="a.exe",
        window_title="t", quality=80,
    )
    library.delete([memory_id])
    stored = library.complete(
        memory_id, ocr_text="x", window_title="t", ocr_ms=1.0, redactions=1,
        redacted_image=frame(1), quality=80, chunks=["x"], embeddings=embedder.encode(["x"]),
    )
    assert not stored and library.screenshots.all_files() == [] and len(library.vectors) == 0


def test_statistics(library):
    db = library.db
    db.add_stats(time.time(), captured=3, stored=1, duplicates=2, bytes_saved=100)
    db.log_search(time.time(), 10)
    db.log_search(time.time(), 30)
    assert db.stat_totals()["duplicates"] == 2
    assert db.average_search_ms() == 20
    with pytest.raises(ValueError):
        db.add_stats(time.time(), nonsense=1)
