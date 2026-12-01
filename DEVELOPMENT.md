# Development notes

Status as of 1 December 2026. For how the code works see [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md);
for setup see [README.md](README.md).

## Completed features

| Area | Implemented | Where |
|---|---|---|
| Capture | Foreground window of allowlisted apps, WebP, DPI-aware bounds, overlapping windows blacked out, pause on lock or inactivity, start/pause/stop, timed pause | `core/window_detector.py`, `core/capture.py`, `services/capture_service.py` |
| Deduplication | Pixel comparison with pHash shortcut and caret detection, then identical-OCR-text merge | `core/deduplication.py`, `core/pipeline.py` |
| OCR | Local RapidOCR, line reconstruction, changed-region reading, persistent bounded queue with retries, optional delay on battery | `core/ocr_engine.py`, `core/pipeline.py`, `services/processing_service.py` |
| Privacy | Consent, allowlist and exclusions, title rules, best-effort redaction, retention and storage limits, full deletion, delete last 15 minutes | `core/privacy.py`, `storage/retention.py` |
| Encryption | Optional SQLCipher database and AES-GCM files, key wrapped by Windows DPAPI, two-way conversion | `storage/encryption.py` |
| Search | FTS5 (exact, prefix, misspelt words) and MiniLM/FAISS with Reciprocal Rank Fusion, date phrases, filters | `search/` |
| Memories | Pinning, shrinking old screenshots, schema migrations | `storage/` |
| Interface | Home, Search, Timeline, Statistics, Settings, viewer with match marking, links and nearby moments, tray, indicator, global shortcut, dark and light themes | `ui/` |
| Browser link | Optional local endpoint and Chromium extension | `services/browser_link.py`, `browser_extension/` |
| Tooling | Pytest suite including interface tests, GitHub Actions workflow, benchmarks, PyInstaller spec | `tests/`, `.github/`, `benchmarks/` |

## Verification

| Check | State |
|---|---|
| Automated tests | Pass locally |
| GitHub Actions workflow | **Has not run yet** (runs after the next push) |
| Benchmarks | Run on synthetic screens; see [docs/BENCHMARKS.md](docs/BENCHMARKS.md) |
| Interface | Driven off-screen with synthetic data in both themes and at the minimum window size |
| Browser link | Server tested with local requests. **The extension has not been loaded in a browser** |
| Global shortcut | Registration and message handling tested; **the key press itself not tried by hand** |
| Win32 and MSS capture | Checked on a test window created for the purpose |
| Packaged executable | See "Executable" below |
| Chrome and VS Code in daily use | **Not tested** |
| Lock screen, tray menu clicks, more than one monitor | **Not tested by hand** |

### Executable
An earlier build was partly tested on 28 November 2026 (start-up, recognition, redaction, search,
pages, second launch, close to tray, model download). Run these again on each new build.

## Architecture decisions

| Decision | Reason | Cost |
|---|---|---|
| SQLite holds everything; FAISS is a rebuildable cache | One source of truth, recoverable after crashes | Embeddings are stored twice |
| OCR queue is a status column | Survives restarts, bounded without holding images in memory | Screenshots sit unredacted on disk until processed |
| RapidOCR rather than Tesseract or PaddlePaddle | Installs with `pip`, works offline, supports Python 3.13 | Seconds of processor time per full screenshot |
| MiniLM on ONNX Runtime | Removes PyTorch; identical vectors | Tokenisation and pooling are our code |
| Changed-region reading | Much faster for small edits | A second OCR engine in memory; text can differ slightly from a full read |
| Pixel difference rather than pHash alone | pHash discarded meaningful text edits in the benchmark | Small specks pass the first stage and need OCR to be discarded |
| Reciprocal Rank Fusion | Avoids mixing keyword and similarity score scales | Ignores how strong each match is |
| Encryption opt-in, key tied to the Windows account | No password to manage; protects copied files | Unrecoverable if the account is lost |
| Browser link over local HTTP with a token | Simple, no registry entries | A port is opened while enabled |
| Services have no Qt dependency | Testable without a window | A signal bridge is needed in `ui/controller.py` |
| Delete a screenshot whose OCR fails three times | It cannot be checked for secrets | That moment is lost |
| ONNX Runtime imported before Qt | Avoids DLL load conflicts on Windows | Import order matters |

## Known limitations

**Privacy** (details in [docs/PRIVACY.md](docs/PRIVACY.md))
- Encryption is off by default and does not protect against programs running as the user.
- Redaction uses patterns: it misses some secrets and may black out harmless text.
- Private browsing and sensitive pages are recognised by window title or the optional extension.
- Deletion and encryption conversion are not forensic erasure.

**Capture and recognition**
- Windows only; one window (the active one) per capture.
- Animation, video and live clocks produce many near-identical screenshots.
- The duplicate threshold (4 changed pixels) was chosen using the benchmark's own pairs.
- Changed-region reading only helps small changes; scrolling is read in full.

**Search**
- The embedding model and date phrases are English-oriented.
- Typo correction handles single alphabetic words of five letters or more.
- On the synthetic query set, semantic-only search has a slightly higher MRR than hybrid.

**Benchmarks**
- Screens and the one-hour session are synthetic or scripted. Real use will differ.
- Timings vary widely with power state and load.
- The query set is small: 40 queries over 20 screenshots.

**Distribution**
- The build is unsigned; there is no installer or automatic update.
- The extension is loaded unpacked; it is not in a browser store. Firefox is not supported.

## Pending tasks

Before calling it releasable:
1. Use it for several hours with real applications; record accuracy, duplicates and CPU use.
2. Load the browser extension and check links and private tabs.
3. Try lock and unlock, the tray menu, the shortcut and display scaling on two monitors.
4. Push and confirm that the GitHub Actions run passes.
5. Test the build on a computer without Python and collect third-party licence notices.

Not done from the 1 December review:
- **macOS and Linux**: would need new window, lock and idle detection and a machine to test on.
- **GPU or Windows built-in OCR**: not evaluated.
- **Compressed or approximate vector index**: exact search is still fast at 10,000 memories.
- **Local question answering (RAG)**: excluded on request.

Possible improvements: an application icon file and installer; tune ranking and the duplicate
threshold on real, separately collected data.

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
instead. To change the database, add a new entry to `_MIGRATIONS`; never edit a released one.
