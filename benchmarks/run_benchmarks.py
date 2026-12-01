"""Run every benchmark and write docs/BENCHMARKS.md.

    python -m benchmarks.run_benchmarks

All inputs are synthetic and generated deterministically, so accuracy figures
are reproducible. Timing figures depend on the machine and its load.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import random
import statistics
import tempfile
import time
from datetime import date
from pathlib import Path

import numpy as np
import psutil
from PIL import Image, ImageDraw

from benchmarks.metrics import (
    character_error_rate,
    normalise_ocr,
    precision_at_k,
    recall_at_k,
    reciprocal_rank,
    word_recall,
)
from benchmarks.queries import QUERIES
from benchmarks.samples import SAMPLES, Sample, render
from config.settings import Settings
from core.deduplication import Deduplicator, compare, make_signature, same_text
from core.embeddings import SentenceEmbedder
from core.ocr_engine import RapidOcrEngine
from core.pipeline import TEXT_DUPLICATE_MAX_CHANGE, ProcessingPipeline
from search.hybrid_search import SearchEngine, SearchMode
from storage.library import Library
from storage.screenshot_store import encode_webp

ROOT = Path(__file__).resolve().parent.parent
THRESHOLD = Settings().dedup_min_changed_pixels
MB = 1024 * 1024


def rss_mb() -> float:
    return psutil.Process().memory_info().rss / MB


def power_source() -> str:
    battery = psutil.sensors_battery()
    return "battery" if battery and battery.power_plugged is False else "mains power"


def percentile(values: list[float], fraction: float) -> float:
    return float(np.percentile(values, fraction * 100))


# -- OCR ----------------------------------------------------------------------


def evaluate_ocr(engine: RapidOcrEngine, quality: int, font_size: int = 16) -> dict:
    errors, recalls, times = [], [], []
    for sample in SAMPLES:
        image = render(sample, font_size=font_size)
        if quality < 100:
            import io

            image = Image.open(io.BytesIO(encode_webp(image, quality))).convert("RGB")
        result = engine.recognize(image)
        # The drawn title bar is part of the screen, so it is part of the truth.
        truth = normalise_ocr(f"{sample.title} - {sample.app}\n{sample.text}", False)
        read = normalise_ocr(result.text, sample.kind == "code")
        errors.append(character_error_rate(truth, read))
        recalls.append(word_recall(truth, read))
        times.append(result.elapsed_ms)
    return {
        "character_error_rate": statistics.mean(errors),
        "word_recall": statistics.mean(recalls),
        "median_ms": statistics.median(times),
        "p95_ms": percentile(times, 0.95),
    }


def benchmark_ocr() -> list[dict]:
    default = RapidOcrEngine()
    default.recognize(render(SAMPLES[0]))  # load models before timing
    variants = (
        ("Default: lossless, 16 px", default, 100, 16),
        ("WebP quality 85 (app default)", default, 85, 16),
        ("WebP quality 60", default, 60, 16),
        ("Small text (12 px), WebP 85", default, 85, 12),
        ("Invert dark themes", RapidOcrEngine(invert_dark=True), 85, 16),
        ("1.5x upscale", RapidOcrEngine(upscale=1.5), 85, 16),
        ("Angle classifier off", RapidOcrEngine(angle_classifier=False), 85, 16),
        ("2 threads", RapidOcrEngine(threads=2), 85, 16),
    )
    rows = []
    for name, engine, quality, size in variants:
        engine.recognize(render(SAMPLES[0]))
        rows.append({"variant": name, **evaluate_ocr(engine, quality, size)})
        print("OCR", rows[-1])
    return rows


# -- deduplication ------------------------------------------------------------


def dedup_pairs() -> list[tuple[str, bool, Image.Image, Image.Image]]:
    """(description, is duplicate, earlier frame, later frame)."""
    rng = np.random.default_rng(7)
    pairs = []
    for sample in SAMPLES:
        for size in (16, 12):
            base = render(sample, font_size=size)
            lines = list(sample.lines)

            def variant(new_lines: list[str]) -> Image.Image:
                return render(sample, font_size=size, lines=tuple(new_lines))

            pairs.append(("identical", True, base, base.copy()))
            pairs.append(("blinking caret", True, base, render(sample, font_size=size, caret=(2, 6))))
            speck = base.copy()
            x, y = int(rng.integers(900, 1200)), int(rng.integers(600, 760))
            ImageDraw.Draw(speck).rectangle((x, y, x + 2, y + 2), fill=(255, 0, 0))
            pairs.append(("3x3 px speck", True, base, speck))
            noise = rng.integers(-6, 7, (base.height, base.width, 3))
            noisy = np.clip(np.asarray(base, dtype=np.int16) + noise, 0, 255).astype(np.uint8)
            pairs.append(("faint rendering noise", True, base, Image.fromarray(noisy)))

            target = max(range(len(lines)), key=lambda i: len(lines[i]))
            edited = lines.copy()
            position = len(edited[target]) // 2
            old = edited[target][position]
            edited[target] = (
                edited[target][:position] + ("7" if old != "7" else "3") + edited[target][position + 1 :]
            )
            pairs.append(("one character changed", False, base, variant(edited)))
            appended = lines.copy()
            appended[-1] += "s"
            pairs.append(("one character typed", False, base, variant(appended)))
            dotted = lines.copy()
            dotted[-1] += "."
            pairs.append(("one full stop typed", False, base, variant(dotted)))
            pairs.append(("line added", False, base, variant([*lines, "done = True"])))
            removed = lines.copy()
            removed[target] = removed[target].rsplit(" ", 1)[0]
            pairs.append(("word removed", False, base, variant(removed)))
            pairs.append(("scrolled", False, base, render(sample, font_size=size, scroll=2)))
        other = SAMPLES[(SAMPLES.index(sample) + 1) % len(SAMPLES)]
        pairs.append(("different page", False, render(sample), render(other)))
    return pairs


def benchmark_dedup() -> dict:
    pairs = dedup_pairs()
    signatures = [(make_signature(a), make_signature(b)) for _, _, a, b in pairs]
    methods = {
        "Pixel difference (GhostTrace)": [
            compare(a, b).is_duplicate(THRESHOLD) for a, b in signatures
        ],
        "pHash only, distance 0": [a.phash - b.phash <= 0 for a, b in signatures],
        "pHash only, distance 4": [a.phash - b.phash <= 4 for a, b in signatures],
    }
    labels = [label for _, label, _, _ in pairs]
    results = {}
    for name, predictions in methods.items():
        true_positive = sum(p and t for p, t in zip(predictions, labels))
        predicted = sum(predictions)
        precision = true_positive / predicted if predicted else 0.0
        results[name] = {
            "precision": precision,
            "recall": true_positive / sum(labels),
            "meaningful_changes_lost": predicted - true_positive,
        }
    by_case: dict[str, list[int]] = {}
    for (case, label, _, _), predicted in zip(pairs, methods["Pixel difference (GhostTrace)"]):
        tally = by_case.setdefault(case, [0, 0])
        tally[0] += predicted == label
        tally[1] += 1
    start = time.perf_counter()
    for _, _, first, second in pairs[:60]:
        compare(make_signature(first), make_signature(second))
    return {
        "pairs": len(pairs),
        "duplicates": sum(labels),
        "threshold": THRESHOLD,
        "methods": results,
        "by_case": {case: f"{ok}/{total}" for case, (ok, total) in by_case.items()},
        "ms_per_comparison": (time.perf_counter() - start) * 1000 / 60,
    }


def session_frames(seed: int = 3):
    """A scripted session: mostly reading and pausing, with typing and scrolling."""
    rng = random.Random(seed)
    sample: Sample = SAMPLES[0]
    lines = list(sample.lines)
    scroll, caret_on = 0, False
    for _ in range(240):  # one hour at 15 second intervals
        action = rng.choices(("still", "blink", "type", "scroll", "switch"), (45, 20, 18, 9, 8))[0]
        if action == "blink":
            caret_on = not caret_on
        elif action == "type":
            index = rng.randrange(len(lines))
            lines[index] += rng.choice((" x", " + 1", "  # note", " value"))
        elif action == "scroll":
            scroll = (scroll + rng.choice((1, 2))) % 5
        elif action == "switch":
            sample = rng.choice(SAMPLES[:6])
            lines, scroll = list(sample.lines), 0
        yield action, render(
            sample, lines=tuple(lines), scroll=scroll, caret=(1, 4) if caret_on else None
        )


def benchmark_storage() -> dict:
    deduplicator = Deduplicator()
    stored = total_bytes = stored_bytes = frames = 0
    for number, (_, image) in enumerate(session_frames()):
        now = number * 15.0
        size = len(encode_webp(image, 85))
        decision = deduplicator.evaluate(
            "app", image, now, min_changed_pixels=THRESHOLD, window_seconds=600
        )
        frames += 1
        total_bytes += size
        if not decision.is_duplicate:
            deduplicator.remember("app", number, decision.signature, now)
            stored += 1
            stored_bytes += size
    return {
        "captured": frames,
        "stored": stored,
        "all_frames_mb": total_bytes / MB,
        "stored_mb": stored_bytes / MB,
        "storage_reduction": 1 - stored_bytes / total_bytes,
        "average_stored_kb": stored_bytes / stored / 1024,
    }


def benchmark_text_stage() -> list[dict]:
    """What the second, OCR-text stage does with frames the pixel stage keeps.

    Mirrors ``ProcessingPipeline``: a frame is merged when its visual change is
    small and its recognised text is identical to the previous frame's.
    """
    wanted = ("3x3 px speck", "one character changed", "one character typed",
              "one full stop typed")
    engine = RapidOcrEngine()
    cache: dict[bytes, str] = {}

    def read(image: Image.Image) -> str:
        key = hashlib.sha1(image.tobytes()).digest()
        if key not in cache:
            cache[key] = engine.recognize(image).text
        return cache[key]

    tallies = {case: {"case": case, "pairs": 0, "discarded": 0} for case in wanted}
    # The first ten variants per sample are the 16 px set.
    seen: dict[str, int] = {}
    for case, _, first, second in dedup_pairs():
        if case not in tallies:
            continue
        seen[case] = seen.get(case, 0) + 1
        if seen[case] % 2 == 0:  # 16 px renders only, to keep the run short
            continue
        difference = compare(make_signature(first), make_signature(second))
        discarded = difference.is_duplicate(THRESHOLD) or (
            difference.changed_ratio <= TEXT_DUPLICATE_MAX_CHANGE
            and same_text(read(first), read(second))
        )
        tallies[case]["pairs"] += 1
        tallies[case]["discarded"] += int(discarded)
    return list(tallies.values())


# -- reading only changed regions ----------------------------------------------


def benchmark_changed_regions(directory: Path) -> dict:
    """Process an edited frame after its original, reading all of it or only the change."""
    engine = RapidOcrEngine()
    engine.recognize(render(SAMPLES[0]))
    embedder = SentenceEmbedder()
    library = Library(directory, embedder.dimension)
    library.open()
    pipeline = ProcessingPipeline(library, engine, embedder)
    settings = Settings(redact_sensitive=False)
    full_times, part_times, differences = [], [], []
    for number, sample in enumerate(SAMPLES):
        lines = list(sample.lines)
        edited = [*lines[:-1], lines[-1] + " updated"]
        texts = {}
        for partial in (False, True):
            settings.ocr_changed_regions = partial
            # A separate window title keeps the two runs from seeing each other.
            title = f"{number}-{partial}"
            now = time.time()
            for step, content in enumerate((lines, edited)):
                image = render(sample, lines=tuple(content))
                memory_id = library.add_capture(
                    image, captured_at=now + step, app_name=sample.app,
                    process_name="bench.exe", window_title=title, quality=85,
                )
                library.db.connection().execute(
                    "UPDATE memories SET changed_ratio=0.01 WHERE id=?", (memory_id,)
                )
                pipeline.process(library.db.get_memory(memory_id), settings)
            memory = library.db.get_memory(memory_id)
            texts[partial] = normalise_ocr(memory.ocr_text, False)
            (part_times if partial else full_times).append(memory.ocr_ms)
        differences.append(character_error_rate(texts[False], texts[True]))
    library.close()
    return {
        "pairs": len(SAMPLES),
        "full_median_ms": statistics.median(full_times),
        "partial_median_ms": statistics.median(part_times),
        "identical": sum(d == 0 for d in differences),
        "mean_difference": statistics.mean(differences),
    }


# -- processing, search and resources -----------------------------------------


def benchmark_pipeline_and_search(directory: Path) -> tuple[dict, dict, dict]:
    process = psutil.Process()
    embedder = SentenceEmbedder()
    if not embedder.available():
        raise SystemExit("Run 'python main.py --download-model' first.")
    memory_start = rss_mb()
    ocr = RapidOcrEngine()
    ocr.recognize(render(SAMPLES[0]))
    memory_ocr = rss_mb()
    embedder.encode(["warm up"])
    memory_models = rss_mb()

    library = Library(directory, embedder.dimension)
    library.open()
    pipeline = ProcessingPipeline(library, ocr, embedder)
    names: dict[int, str] = {}
    wall, cpu, ocr_times = [], [], []
    peak = memory_models
    for number, sample in enumerate(SAMPLES):
        memory_id = library.add_capture(
            render(sample), captured_at=time.time() - number * 60, app_name=sample.app,
            process_name="bench.exe", window_title=sample.title, quality=85,
        )
        names[memory_id] = sample.name
        cpu_before = sum(process.cpu_times()[:2])
        started = time.perf_counter()
        pipeline.process(library.db.get_memory(memory_id), Settings())
        wall.append((time.perf_counter() - started) * 1000)
        cpu.append(sum(process.cpu_times()[:2]) - cpu_before)
        ocr_times.append(library.db.get_memory(memory_id).ocr_ms)
        peak = max(peak, rss_mb())

    engine = SearchEngine(library, embedder)
    quality: dict[str, dict] = {}
    for mode in SearchMode:
        scores: dict[str, list[tuple[float, float, float]]] = {"exact": [], "natural": []}
        latencies = []
        for kind, query, relevant in QUERIES:
            response = engine.search(query, mode=mode, collapse=False, record=False, limit=20)
            ranked = [names[r.memory.id] for r in response.results]
            scores[kind].append(
                (
                    precision_at_k(ranked, relevant),
                    recall_at_k(ranked, relevant),
                    reciprocal_rank(ranked, relevant),
                )
            )
            latencies.append(response.latency_ms)
        scores["all"] = scores["exact"] + scores["natural"]
        quality[mode.value] = {
            kind: dict(zip(("p5", "r5", "mrr"), (float(v) for v in np.mean(rows, axis=0))))
            for kind, rows in scores.items()
        }
        quality[mode.value]["median_ms"] = statistics.median(latencies)
        quality[mode.value]["p95_ms"] = percentile(latencies, 0.95)
        print("search", mode.value, quality[mode.value]["all"])
    library.close()

    interval = Settings().capture_interval_seconds
    resources = {
        "processed": len(SAMPLES),
        "median_ocr_ms": statistics.median(ocr_times),
        "p95_ocr_ms": percentile(ocr_times, 0.95),
        "median_pipeline_ms": statistics.median(wall),
        "cpu_seconds_per_screenshot": statistics.mean(cpu),
        "worst_case_cpu_percent": statistics.mean(cpu) / interval / psutil.cpu_count() * 100,
        "ram_python_mb": memory_start,
        "ram_with_ocr_mb": memory_ocr,
        "ram_with_both_models_mb": memory_models,
        "ram_peak_mb": peak,
    }
    ideal = float(np.mean([min(len(r), 5) / 5 for _, _, r in QUERIES]))
    search = {"queries": len(QUERIES), "documents": len(SAMPLES), "max_p5": ideal, "modes": quality}
    return resources, search, {"embedder": embedder}


def benchmark_scale(directory: Path, embedder: SentenceEmbedder, sizes=(1_000, 10_000)) -> list[dict]:
    """Search latency with many memories (random vectors; latency only)."""
    rng = np.random.default_rng(11)
    words = sorted({w for s in SAMPLES for w in s.text.split()})
    chooser = random.Random(11)
    library = Library(directory, embedder.dimension)
    library.open()
    rows, count = [], 0
    tiny = Image.new("RGB", (8, 8))
    path, size = library.screenshots.save(tiny, time.time(), 50)
    for target in sizes:
        new_ids, new_vectors = [], []
        with library.db.write() as conn:
            while count < target:
                count += 1
                text = " ".join(chooser.choices(words, k=150))
                memory = conn.execute(
                    "INSERT INTO memories (captured_at, last_seen_at, app_name, process_name,"
                    " window_title, image_path, image_bytes, width, height, status, ocr_text)"
                    " VALUES (?,?,?,?,?,?,?,?,?, 'done', ?)",
                    (count, count, "App", "a.exe", f"window {count}", f"{count}-{path}",
                     size, 8, 8, text),
                ).lastrowid
                for position in range(2):
                    vector = rng.standard_normal(embedder.dimension).astype(np.float32)
                    vector /= np.linalg.norm(vector)
                    chunk = conn.execute(
                        "INSERT INTO chunks (memory_id, position, text, embedding)"
                        " VALUES (?,?,?,?)",
                        (memory, position, text[:400], vector.tobytes()),
                    ).lastrowid
                    new_ids.append(chunk)
                    new_vectors.append(vector)
        library.vectors.add(new_ids, np.stack(new_vectors))
        engine = SearchEngine(library, embedder)
        row = {"memories": target, "chunks": len(library.vectors)}
        for mode in SearchMode:
            latencies = [
                engine.search(query, mode=mode, record=False).latency_ms
                for _, query, _ in QUERIES
            ]
            row[f"{mode.value}_median_ms"] = statistics.median(latencies)
            row[f"{mode.value}_p95_ms"] = percentile(latencies, 0.95)
        library.vectors.save()
        row["index_mb"] = library.vectors.path.stat().st_size / MB
        rows.append(row)
        print("scale", row)
    library.close()
    return rows


# -- report -------------------------------------------------------------------


def table(header: list[str], rows: list[list[str]]) -> str:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    lines += ["| " + " | ".join(row) + " |" for row in rows]
    return "\n".join(lines)


def report(results: dict) -> str:
    env, ocr, dedup = results["environment"], results["ocr"], results["dedup"]
    storage, resources = results["storage"], results["resources"]
    search, scale = results["search"], results["scale"]
    regions = results["changed_regions"]
    pct = lambda value: f"{value * 100:.1f}%"
    parts = [
        "# GhostTrace benchmarks",
        "Generated by `python -m benchmarks.run_benchmarks`. Do not edit by hand.",
        f"Measured {env['date']} on {env['cpu']} ({env['cores']} cores / {env['threads']} "
        f"threads, {env['ram_gb']} GB RAM), {env['os']}, Python {env['python']}. CPU only, "
        f"on {env['power']}.",
        "**Read these as results on synthetic data.** Screens are rendered by "
        "`benchmarks/samples.py` with clean fonts and simple layouts. Real applications have "
        "side panels, icons, smaller text and animation, so expect lower accuracy and fewer "
        "duplicates in real use. Timings vary with machine load.",
        "## OCR (RapidOCR, PP-OCR models on ONNX Runtime)",
        f"{len(SAMPLES)} screens: code, terminal and web pages in dark and light themes.",
        table(
            ["Variant", "Character error rate", "Word recall", "Median", "95th percentile"],
            [
                [r["variant"], pct(r["character_error_rate"]), pct(r["word_recall"]),
                 f"{r['median_ms']:.0f} ms", f"{r['p95_ms']:.0f} ms"]
                for r in ocr
            ],
        ),
        "## Duplicate detection",
        f"{dedup['pairs']} labelled frame pairs, {dedup['duplicates']} of them duplicates; "
        f"threshold {dedup['threshold']} changed pixels. The positive class is *duplicate*, so "
        "precision below 100% means meaningful changes were discarded.",
        table(
            ["Method", "Precision", "Recall", "Meaningful changes discarded"],
            [
                [name, pct(m["precision"]), pct(m["recall"]), str(m["meaningful_changes_lost"])]
                for name, m in dedup["methods"].items()
            ],
        ),
        "Correct decisions by case (GhostTrace method):",
        table(["Case", "Correct"], [[c, v] for c, v in dedup["by_case"].items()]),
        f"One comparison, including both signatures, takes {dedup['ms_per_comparison']:.0f} ms.",
        "The default threshold was chosen using these pairs (an earlier value of 24 discarded "
        "every typed full stop), so this table is not an independent test of that choice.",
        "### Both stages together (pixel comparison, then identical OCR text)",
        "16 px renders. A speck should be discarded; the three edits should not.",
        table(
            ["Case", "Pairs", "Discarded"],
            [[r["case"], str(r["pairs"]), str(r["discarded"])] for r in results["text_stage"]],
        ),
        "## Storage reduction (scripted session)",
        f"{storage['captured']} captures (one hour at 15 s) mixing idle reading, caret blinks, "
        "typing, scrolling and window switches. The mix is scripted, so the reduction "
        "describes this script and not any particular user.",
        table(
            ["Captured", "Stored", "All frames", "Stored frames", "Reduction", "Average file"],
            [[str(storage["captured"]), str(storage["stored"]), f"{storage['all_frames_mb']:.2f} MB",
              f"{storage['stored_mb']:.2f} MB", pct(storage["storage_reduction"]),
              f"{storage['average_stored_kb']:.0f} KB"]],
        ),
        "## Reading only changed regions",
        f"{regions['pairs']} edits (text appended to the last line), each processed after its "
        "original frame. This is the favourable case: scrolling or switching pages changes "
        "most of the screen and is always read in full.",
        table(
            ["Median full read", "Median changed-region read", "Identical text",
             "Mean character difference"],
            [[f"{regions['full_median_ms']:.0f} ms", f"{regions['partial_median_ms']:.0f} ms",
              f"{regions['identical']}/{regions['pairs']}", pct(regions["mean_difference"])]],
        ),
        "## Search quality",
        f"{search['queries']} labelled queries over {search['documents']} screenshots processed "
        f"by the real OCR and embedding models. Most queries have one relevant screenshot, so "
        f"the highest possible mean Precision@5 is {search['max_p5']:.3f}.",
        table(
            ["Method", "Queries", "Precision@5", "Recall@5", "MRR"],
            [
                [mode, kind, f"{m[kind]['p5']:.3f}", f"{m[kind]['r5']:.3f}", f"{m[kind]['mrr']:.3f}"]
                for mode, m in search["modes"].items()
                for kind in ("exact", "natural", "all")
            ],
        ),
        "## Search latency",
        "The scale test uses random text and vectors, two chunks per memory.",
        table(
            ["Memories", "Keyword median / p95", "Semantic median / p95", "Hybrid median / p95",
             "Index size"],
            [[str(search["documents"])]
             + [f"{search['modes'][m]['median_ms']:.0f} / {search['modes'][m]['p95_ms']:.0f} ms"
                for m in ("keyword", "semantic", "hybrid")] + ["–"]]
            + [[f"{r['memories']:,}"]
               + [f"{r[m + '_median_ms']:.0f} / {r[m + '_p95_ms']:.0f} ms"
                  for m in ("keyword", "semantic", "hybrid")] + [f"{r['index_mb']:.1f} MB"]
               for r in scale],
        ),
        "## Processing cost and resources",
        table(
            ["Measure", "Value"],
            [
                ["OCR time per screenshot (median / p95)",
                 f"{resources['median_ocr_ms']:.0f} / {resources['p95_ocr_ms']:.0f} ms"],
                ["Full processing per screenshot (median)", f"{resources['median_pipeline_ms']:.0f} ms"],
                ["CPU time per screenshot", f"{resources['cpu_seconds_per_screenshot']:.1f} core-seconds"],
                ["Average CPU if every 15 s capture is kept",
                 f"{resources['worst_case_cpu_percent']:.1f}% of the whole processor"],
                ["Process RAM before models", f"{resources['ram_python_mb']:.0f} MB"],
                ["RAM with OCR loaded", f"{resources['ram_with_ocr_mb']:.0f} MB"],
                ["RAM with OCR and embedding models", f"{resources['ram_with_both_models_mb']:.0f} MB"],
                ["Peak RAM while processing", f"{resources['ram_peak_mb']:.0f} MB"],
            ],
        ),
        "RAM figures are for the benchmark process, which has no user interface loaded.",
    ]
    return "\n\n".join(parts) + "\n"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, default=ROOT / "docs" / "BENCHMARKS.md")
    args = parser.parse_args()
    results: dict = {
        "environment": {
            "date": date.today().isoformat(),
            "cpu": platform.processor(),
            "cores": psutil.cpu_count(logical=False),
            "threads": psutil.cpu_count(),
            "ram_gb": round(psutil.virtual_memory().total / 1024**3, 1),
            "os": f"Windows {platform.release()} ({platform.version()})",
            "python": platform.python_version(),
            "power": power_source(),
        }
    }
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        # Resource figures come first, while nothing else is loaded.
        results["resources"], results["search"], shared = benchmark_pipeline_and_search(
            Path(temp) / "corpus"
        )
        results["scale"] = benchmark_scale(Path(temp) / "scale", shared["embedder"])
    results["dedup"] = benchmark_dedup()
    print("dedup", results["dedup"]["methods"], results["dedup"]["by_case"])
    results["text_stage"] = benchmark_text_stage()
    print("text stage", results["text_stage"])
    results["storage"] = benchmark_storage()
    print("storage", results["storage"])
    results["ocr"] = benchmark_ocr()
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        results["changed_regions"] = benchmark_changed_regions(Path(temp))
    print("changed regions", results["changed_regions"])

    output = ROOT / "benchmarks" / "output"
    output.mkdir(exist_ok=True)
    (output / "results.json").write_text(json.dumps(results, indent=2, default=lambda value: value.item()), encoding="utf-8")
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text(report(results), encoding="utf-8")
    print(f"Report written to {os.path.relpath(args.report)}")


if __name__ == "__main__":
    main()
