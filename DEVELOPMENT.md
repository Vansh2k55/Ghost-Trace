# Development notes

Status as of 28 November 2026. For how the code works see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md);
for setup see [README.md](README.md).

## Completed features

| Area | Implemented | Where |
|---|---|---|
| Capture | Foreground window of allowlisted apps, WebP, DPI-aware bounds, overlapping windows blacked out, pause on lock or inactivity, start/pause/stop | `core/window_detector.py`, `core/capture.py`, `services/capture_service.py` |
| Deduplication | Pixel comparison with pHash shortcut and caret detection, then identical-OCR-text merge; captured/stored/discarded counts | `core/deduplication.py`, `core/pipeline.py` |
| OCR | Local RapidOCR, line and indentation reconstruction, persistent bounded queue with retries | `core/ocr_engine.py`, `services/processing_service.py` |
| Privacy | Consent before recording, allowlist and exclusions, blocked processes, title rules, best-effort redaction, retention and storage limits, full deletion | `core/privacy.py`, `storage/retention.py` |
| Search | FTS5 and MiniLM/FAISS combined with Reciprocal Rank Fusion, date phrases, app/date/time filters | `search/` |
| Interface | Home, Search, Timeline, Statistics, Settings, screenshot viewer, tray menu, close to tray, recording indicator | `ui/` |
| Recovery | Pending work resumes after restart, vector index rebuilt if stale or damaged, orphan files removed | `storage/library.py` |
| Tooling | Pytest suite, benchmark suite, PyInstaller spec, documentation | `tests/`, `benchmarks/`, `docs/` |

## Verification

| Check | State |
|---|---|
| Automated tests (106) | Pass |
| Benchmarks | Run on synthetic screens; see [docs/BENCHMARKS.md](docs/BENCHMARKS.md) |
| Interface | Driven off-screen with synthetic data: pages, search, filters, viewer, deletion, tray actions, clear data. Not repeated after the last Settings and Statistics layout changes |
| Win32 and MSS capture | Checked on a test window created for the purpose |
| Launch from source | Stayed running; about 290 MB RAM and no measurable CPU when idle |
| PyInstaller build | Builds (about 1.1 GB). **The executable has not been run** |
| Chrome and VS Code in daily use | **Not tested** |
| Lock screen, close to tray, model download prompt | **Not tested by hand** |

## Architecture decisions

| Decision | Reason | Cost |
|---|---|---|
| SQLite holds everything; FAISS is a rebuildable cache | One source of truth, recoverable after crashes | Embeddings are stored twice |
| OCR queue is a status column | Survives restarts, bounded without holding images in memory | Screenshots sit unredacted on disk until processed |
| RapidOCR rather than Tesseract or PaddlePaddle | Installs with `pip`, works offline, supports Python 3.13 | About 2.5 s per screenshot on the test machine |
| Pixel difference rather than pHash alone | pHash discarded meaningful text edits in the benchmark | Small specks pass the first stage and need OCR to be discarded |
| Reciprocal Rank Fusion | Avoids mixing keyword and similarity score scales | Ignores how strong each match is |
| Services have no Qt dependency | Testable without a window | A signal bridge is needed in `ui/controller.py` |
| Delete a screenshot whose OCR fails three times | It cannot be checked for secrets | That moment is lost |
| Torch imported before Qt | Avoids DLL load conflicts on Windows | Slower start-up |

## Known limitations

**Privacy**
- Stored data is not encrypted by GhostTrace.
- Redaction uses patterns and will miss some secrets.
- Private browsing and sensitive pages are recognised by window title only.
- Deletion is not forensic erasure.

Details are in [docs/PRIVACY.md](docs/PRIVACY.md).

**Capture and deduplication**
- Windows only; one window (the active one) per capture.
- Animation, video and live clocks produce many near-identical screenshots.
- The default duplicate threshold (4 changed pixels) was chosen using the benchmark's own pairs.
  One typed full stop in 20 was still discarded after both stages.

**Search and OCR**
- The embedding model and date phrases are English-oriented.
- Small text lowers OCR accuracy, and code indentation is only approximate.
- On the synthetic query set, semantic-only search had a slightly higher MRR (0.969) than hybrid
  (0.950). Hybrid was kept because it ranked exact identifiers better.

**Benchmarks**
- Screens and the one-hour session are synthetic or scripted. Real use will differ.
- The query set is small: 40 queries over 20 screenshots.

**Distribution**
- The build is large because it includes PyTorch, and it is unsigned.
- There is no installer or automatic update.

## Pending tasks

Before calling it releasable:
1. Run `dist\GhostTrace\GhostTrace.exe` and fix anything that fails when packaged.
2. Use it for several hours with Chrome and VS Code; record accuracy, duplicates and CPU use.
3. Try lock and unlock, close to tray, tray exit, first-run model download, and display scaling on
   more than one monitor.
4. Recheck the Settings and Statistics pages visually.
5. Choose a licence and add a `LICENSE` file.

Possible improvements:
- Encryption at rest.
- Tune the duplicate threshold and search ranking on real, separately collected data.
- Reduce package size, for example by running the embedding model on ONNX Runtime without PyTorch.
- An application icon file and installer (icons are currently drawn in code, so there is no
  `assets/` folder).
- Continuous integration to run the tests on each push.

Out of scope: cloud sync, video recording, agents or chat, accounts, mobile apps, file system
monitoring, knowledge graphs, paid LLM services and MCP integration.

## Working on the code

```powershell
$env:GHOSTTRACE_HOME = "$env:TEMP\ghosttrace-dev"       # keep real data separate
.\.venv\Scripts\python.exe main.py --verbose
.\.venv\Scripts\python.exe -m pytest -m "not models"
```

A new profile has no search model; accept the download prompt, or set `GHOSTTRACE_MODEL_DIR` to
an existing copy. `docs/BENCHMARKS.md` is generated, so edit `benchmarks/run_benchmarks.py`
instead.
