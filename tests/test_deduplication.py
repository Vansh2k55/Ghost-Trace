from PIL import ImageDraw

from benchmarks.samples import SAMPLES_BY_NAME, render
from config.settings import Settings
from core.deduplication import Deduplicator, compare, make_signature, same_text

SAMPLE = SAMPLES_BY_NAME["random_forest"]
THRESHOLD = Settings().dedup_min_changed_pixels


def duplicate(first, second) -> bool:
    return compare(make_signature(first), make_signature(second)).is_duplicate(THRESHOLD)


def test_identical_frames_are_duplicates():
    assert duplicate(render(SAMPLE), render(SAMPLE))


def test_caret_blink_is_ignored():
    assert duplicate(render(SAMPLE), render(SAMPLE, caret=(3, 10)))


def test_single_character_edit_is_kept():
    edited = [line.replace("max_depth=12", "max_depth=18") for line in SAMPLE.lines]
    assert tuple(edited) != SAMPLE.lines
    assert not duplicate(render(SAMPLE), render(SAMPLE, lines=tuple(edited)))


def test_new_terminal_line_is_kept():
    terminal = SAMPLES_BY_NAME["pytest_output"]
    assert not duplicate(render(terminal, lines=terminal.lines[:-1]), render(terminal))


def test_scrolling_is_kept():
    assert not duplicate(render(SAMPLE), render(SAMPLE, scroll=3))


def test_size_change_is_kept():
    assert not duplicate(render(SAMPLE), render(SAMPLE, size=(1100, 700)))


def test_typed_full_stop_is_kept():
    edited = (*SAMPLE.lines[:-1], SAMPLE.lines[-1] + ".")
    for size in (12, 16):
        before = render(SAMPLE, font_size=size)
        assert not duplicate(before, render(SAMPLE, font_size=size, lines=edited))


def test_tiny_noise_is_discarded():
    noisy = render(SAMPLE)
    ImageDraw.Draw(noisy).point([(1000, 700), (1001, 700)], fill=(255, 255, 255))
    assert duplicate(render(SAMPLE), noisy)


def test_threshold_is_respected():
    before, changed = render(SAMPLE), render(SAMPLE)
    ImageDraw.Draw(changed).rectangle((900, 600, 909, 609), fill=(255, 255, 255))
    difference = compare(make_signature(before), make_signature(changed))
    assert not difference.is_duplicate(50)
    assert difference.is_duplicate(500)


def test_matches_any_recent_frame_and_expires():
    dedup = Deduplicator()
    first, second = render(SAMPLE), render(SAMPLES_BY_NAME["sql_revenue"])
    options = {"min_changed_pixels": THRESHOLD, "window_seconds": 600}
    for number, image in enumerate((first, second), start=1):
        decision = dedup.evaluate("code.exe", image, 100.0, **options)
        assert not decision.is_duplicate
        dedup.remember("code.exe", number, decision.signature, 100.0)
    back = dedup.evaluate("code.exe", first, 130.0, **options)
    assert back.is_duplicate and back.matched_memory_id == 1
    assert not dedup.evaluate("chrome.exe", first, 130.0, **options).is_duplicate
    assert not dedup.evaluate("code.exe", first, 1000.0, **options).is_duplicate
    dedup.forget(1)
    assert not dedup.evaluate("code.exe", first, 130.0, **options).is_duplicate


def test_same_text_ignores_whitespace_only():
    assert same_text("a  b\nc", "a b c")
    assert not same_text("count = 1", "count = 2")
