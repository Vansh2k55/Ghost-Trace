"""Recording state, capture rules and background processing."""

import time

import pytest

from core.capture import mask_areas
from core.pipeline import Outcome, ProcessingPipeline
from config.settings import SettingsStore
from core.privacy import REDACTED
from core.window_detector import WindowInfo
from services.application import Application, migrate_storage, validate_new_storage
from services.capture_service import CaptureService, Desktop, RecordingState, Result
from services.processing_service import ProcessingService
from tests.conftest import FakeEmbedder, FakeOcr, frame


class FakeDesktop:
    def __init__(self) -> None:
        self.window = WindowInfo(1, 10, "chrome.exe", "Docs - Google Chrome", (0, 0, 320, 240))
        self.locked = False
        self.idle = 0.0
        self.image = frame(1)
        self.covering = []
        self.grabs = 0
        self.during_grab = lambda: None

    def grab(self, rect):
        self.grabs += 1
        self.during_grab()
        return self.image.copy(), rect

    def close(self):
        pass

    def desktop(self) -> Desktop:
        return Desktop(
            foreground=lambda: self.window,
            locked=lambda: self.locked,
            idle_seconds=lambda: self.idle,
            overlapping=lambda window: self.covering,
            grabber=lambda: self,
        )


def window(process="chrome.exe", title="Docs - Google Chrome", hwnd=1):
    return WindowInfo(hwnd, 10, process, title, (0, 0, 320, 240))


@pytest.fixture
def fake():
    return FakeDesktop()


@pytest.fixture
def service(library, settings_store, fake):
    settings_store.current.consent_given = True
    return CaptureService(library, settings_store, fake.desktop())


def test_recording_requires_consent(library, settings_store, fake):
    service = CaptureService(library, settings_store, fake.desktop())
    with pytest.raises(PermissionError):
        service.start()
    assert service.tick() is Result.NOT_RECORDING and fake.grabs == 0


def test_state_transitions(service, fake):
    assert service.status.state is RecordingState.STOPPED
    service.pause()  # pausing a stopped recorder does nothing
    assert service.status.state is RecordingState.STOPPED
    service.start()
    assert service.tick() is Result.STORED
    service.pause()
    assert service.status.state is RecordingState.PAUSED
    assert service.tick() is Result.NOT_RECORDING
    service.start()
    service.stop()
    assert service.tick() is Result.NOT_RECORDING and fake.grabs == 1


@pytest.mark.parametrize(
    ("attribute", "value", "expected"),
    [
        ("locked", True, Result.LOCKED),
        ("idle", 600.0, Result.IDLE),
        ("window", None, Result.NO_WINDOW),
        ("window", window("notepad.exe"), Result.SKIPPED),
        ("window", window("keepassxc.exe"), Result.SKIPPED),
        ("window", window(title="Login - Bank"), Result.SKIPPED),
    ],
)
def test_nothing_is_grabbed_when_it_must_not_be(service, library, fake, attribute, value, expected):
    setattr(fake, attribute, value)
    service.start()
    assert service.tick() is expected
    assert fake.grabs == 0 and library.db.count_memories() == 0
    assert service.status.detail == expected.value


def test_duplicates_are_counted_not_stored(service, library, fake):
    service.start()
    now = time.time()
    assert service.tick(now) is Result.STORED
    assert service.tick(now + 15) is Result.DUPLICATE
    fake.image = frame(2)
    assert service.tick(now + 30) is Result.STORED
    totals = library.db.stat_totals()
    assert (totals["captured"], totals["stored"], totals["duplicates"]) == (3, 2, 1)
    assert totals["bytes_saved"] > 0
    first = library.db.list_memories()[-1]
    assert first.last_seen_at == pytest.approx(now + 15)


def test_deleted_memory_can_be_captured_again(service, library):
    service.start()
    service.tick(100.0)
    library.delete(library.db.memory_ids())
    assert service.tick(115.0) is Result.STORED


def test_window_switch_during_grab_discards_frame(service, library, fake):
    fake.during_grab = lambda: setattr(fake, "window", window("keepass.exe", hwnd=2))
    service.start()
    assert service.tick() is Result.CHANGED and library.db.count_memories() == 0


def test_pause_during_grab_discards_frame(service, library, fake):
    service.start()
    fake.during_grab = service.pause
    assert service.tick() is Result.NOT_RECORDING and library.db.count_memories() == 0


def test_covering_windows_are_masked(service, library, fake):
    fake.covering = [(0, 0, 100, 240)]
    service.start()
    assert service.tick() is Result.STORED
    memory = library.db.list_memories()[0]
    assert library.screenshots.load(memory.image_path).getpixel((50, 120)) == (0, 0, 0)
    fake.covering = [(0, 0, 300, 240)]
    assert service.tick() is Result.SKIPPED


def test_mask_fraction_counts_overlaps_once():
    image = frame()
    area = (0, 0, 160, 240)
    assert mask_areas(image, (0, 0, 320, 240), [area, area]) == pytest.approx(0.5)


def test_queue_is_bounded(service, library, settings_store, fake):
    settings_store.current.max_pending_ocr = 5
    service.start()
    for number in range(5):
        fake.image = frame(number)
        assert service.tick() is Result.STORED
    fake.image = frame(9)
    assert service.tick() is Result.BACKLOG
    assert library.db.pending_count() == 5
    assert library.db.stat_totals()["skipped_backlog"] == 1


def test_background_thread_captures(library, settings_store, fake):
    settings_store.current.consent_given = True
    service = CaptureService(library, settings_store, fake.desktop())
    service.launch()
    try:
        service.start()
        deadline = time.time() + 10
        while not library.db.count_memories() and time.time() < deadline:
            time.sleep(0.05)
    finally:
        service.shutdown()
    assert library.db.count_memories() == 1


# -- processing -------------------------------------------------------------


@pytest.fixture
def processing(library, settings_store, embedder):
    ocr = FakeOcr()
    pipeline = ProcessingPipeline(library, ocr, embedder)
    return ProcessingService(library, settings_store, pipeline), ocr


def pending(library, marker=1, title="t", when=None, ratio=1.0):
    return library.add_capture(
        frame(marker), captured_at=when or time.time(), app_name="Google Chrome",
        process_name="chrome.exe", window_title=title, quality=90, changed_ratio=ratio,
    )


def test_processing_drains_the_queue(library, processing):
    service, _ = processing
    memory_id = pending(library)
    assert service.process_next() and not service.process_next()
    assert library.db.get_memory(memory_id).status == "done" and len(library.vectors) == 1


def test_secrets_are_redacted_in_text_title_and_image(library, processing):
    service, ocr = processing
    ocr.text = 'harmless\npassword = "hunter2secret"'
    memory_id = pending(library, marker=0, title="token=abc123XYZ789qq")
    service.process_next()
    memory = library.db.get_memory(memory_id)
    assert "hunter2secret" not in memory.ocr_text and memory.redactions == 1
    assert REDACTED in memory.window_title
    image = library.screenshots.load(memory.image_path)
    assert max(image.getpixel((40, 50))) < 25  # second line is blacked out
    assert all("hunter2secret" not in t for _, t in library.db.get_chunks(library.db.chunk_ids()).values())


def test_ocr_failure_is_retried_then_discarded(library, processing, monkeypatch):
    service, ocr = processing
    monkeypatch.setattr(service._shutdown, "wait", lambda timeout=None: False)
    ocr.error = RuntimeError("engine failed")
    errors = []
    service.on_error = errors.append
    memory_id = pending(library)
    for _ in range(3):
        service.process_next()
    assert library.db.get_memory(memory_id) is None and errors
    assert library.db.stat_totals()["ocr_failed"] == 1
    assert library.screenshots.all_files() == []
    ocr.error = None
    pending(library)
    assert service.process_next()


def test_text_identical_small_change_is_merged(library, processing, settings_store):
    service, ocr = processing
    ocr.text = "same words"
    now = time.time()
    first = pending(library, when=now)
    service.process_next()
    second = pending(library, when=now + 15, ratio=0.001)
    outcome = service.pipeline.process(library.db.get_memory(second), settings_store.current)
    assert outcome is Outcome.TEXT_DUPLICATE and library.db.memory_ids() == [first]
    third = pending(library, when=now + 30, ratio=0.2)  # large visual change is kept
    service.process_next()
    assert library.db.get_memory(third) is not None


def test_backfill_when_model_installed_later(library, settings_store):
    embedder = FakeEmbedder(installed=False)
    service = ProcessingService(
        library, settings_store, ProcessingPipeline(library, FakeOcr(), embedder)
    )
    pending(library)
    service.process_next()
    assert len(library.vectors) == 0 and not service.process_next()
    embedder.installed = True
    assert service.process_next() and len(library.vectors) == 1


# -- application ------------------------------------------------------------


def test_application_restart_keeps_memories(settings_store, fake):
    def build():
        return Application(
            settings_store, embedder=FakeEmbedder(), ocr=FakeOcr("durable"),
            desktop=fake.desktop(),
        )

    settings_store.current.consent_given = True
    app = build()
    app.capture.start()
    app.capture.tick()
    app.processing.process_next()
    app.shutdown()
    again = build()
    assert again.search.search("durable").results
    assert again.capture.status.state is RecordingState.STOPPED
    again.clear_data()
    assert again.library.db.count_memories() == 0
    again.shutdown()


def test_auto_start_is_opt_in(settings_store, fake):
    app = Application(
        settings_store, embedder=FakeEmbedder(), ocr=FakeOcr(), desktop=fake.desktop()
    )
    app.launch()
    assert app.capture.status.state is RecordingState.STOPPED
    app.shutdown()


def test_storage_folder_migration(tmp_path, settings_store, fake):
    old, new = tmp_path / "old", tmp_path / "new"
    settings_store.current.storage_dir = str(old)
    settings_store.current.consent_given = True
    app = Application(
        settings_store, embedder=FakeEmbedder(), ocr=FakeOcr("moved"), desktop=fake.desktop()
    )
    app.capture.start()
    app.capture.tick()
    app.processing.process_next()
    app.shutdown()
    (old / "unrelated.txt").write_text("mine")
    assert validate_new_storage(old, old / "inside")
    assert validate_new_storage(old, new) == ""
    settings_store.current.previous_storage_dir = str(old)
    settings_store.current.storage_dir = str(new)
    assert migrate_storage(settings_store) == ""
    assert (new / "ghosttrace.db").exists() and not (old / "ghosttrace.db").exists()
    assert (old / "unrelated.txt").exists()
    moved = Application(
        settings_store, embedder=FakeEmbedder(), ocr=FakeOcr(), desktop=fake.desktop()
    )
    assert moved.search.search("moved").results
    moved.shutdown()


def test_theme_is_saved_and_unknown_values_fall_back(tmp_path):
    path = tmp_path / "settings.json"
    store = SettingsStore(path)
    assert store.current.theme == "dark"
    store.current.theme = "light"
    store.save()
    assert SettingsStore(path).current.theme == "light"
    store.current.theme = "neon"
    store.save()
    assert SettingsStore(path).current.theme == "dark"
