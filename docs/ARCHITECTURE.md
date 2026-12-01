# Architecture

## Overview

```
                 capture thread                      processing thread
 foreground  ─►  rules ─► MSS grab ─► dedup ─►  SQLite row  ─►  OCR ─► redact ─► chunk ─► embed
 window          (core/privacy)       (pixels)   status=pending      (RapidOCR)           (MiniLM)
                                          │                                │
                                     WebP file                    SQLite (FTS5 + chunks)
                                                                           │
 UI thread (PySide6) ◄── worker pool ◄── hybrid search ◄──────────  FAISS index
```

| Package | Responsibility |
|---|---|
| `config/` | Settings model, validation, atomic persistence |
| `core/` | Window detection, capture, deduplication, OCR, privacy, embeddings, per-screenshot pipeline |
| `storage/` | SQLite, screenshot files, FAISS index, retention, and the `Library` that coordinates them |
| `search/` | Date phrases, FTS5 queries, vector search, rank fusion, result assembly |
| `services/` | Capture and processing threads, browser link, application wiring. No Qt dependency |
| `ui/` | PySide6 pages, tray and indicator |

## Decisions

### SQLite is the only source of truth
Screenshot metadata, text, embeddings and the processing queue are all in SQLite. The FAISS
index is a cache. On start-up its ids are compared with the `chunks` table and it is rebuilt if
they differ or the file is damaged. `AUTOINCREMENT` chunk ids are never reused, so a stale index
entry cannot point at someone else's text.

`storage/library.py` is the only module that changes rows, files and vectors together, under one
lock, in an order that is recoverable after a crash:

| Operation | Order | If interrupted |
|---|---|---|
| Add | file, then row | orphan file is deleted at next start |
| Index | commit chunks, then FAISS | index rebuilt at next start |
| Delete | rows, then files and vectors | orphan sweep and rebuild at next start |

A row whose file has vanished is removed at start-up.

### The queue is a database column
Memories are inserted with `status='pending'`. The processing thread takes the oldest. Work
survives restarts, nothing accumulates in memory, and capture stops adding rows at
`max_pending_ocr` (200). An attempt is counted *before* processing, so an image that crashes the
process cannot cause an endless crash loop. After three failures the screenshot is deleted,
because without OCR it cannot be checked for secrets.

### Schema migrations
`PRAGMA user_version` records the schema version. `_MIGRATIONS` in `storage/database.py` holds
the statements for each step, applied in one transaction. Released steps are never edited.

### The embedding model runs on ONNX Runtime
OCR already needs ONNX Runtime, so running MiniLM on it removes PyTorch. Tokenisation uses the
`tokenizers` library; mean pooling and normalisation are done in NumPy. The vectors matched the
PyTorch implementation to within floating-point error, so existing indexes remain valid.

### Reading only changed regions
If a frame differs from the previous processed frame of the same window only within a short
horizontal strip, only that strip is recognised and the other lines are reused with their
positions. The strip is widened so no known line is cut. The whole frame is read when the change
covers more than 40% of the height, when the predecessor was redacted (a continuing secret could
otherwise be missed) or shrunk, or when sizes differ.

### Encryption
`storage/encryption.py` converts data before it is opened. A converted database is verified
before it replaces the original; files are converted one by one and carry a header, and a marker
file makes an interrupted conversion resume. The key is removed only after everything has been
decrypted.

### Browser link
A small HTTP server on `127.0.0.1` accepts tab reports with a pairing token. It checks the Host
header and rejects web origins. Reports stay in memory until a matching window is captured.

### RapidOCR instead of Tesseract or PaddlePaddle
Both options in the brief add installation friction on Windows: Tesseract needs a separate
installer, and PaddlePaddle is a large framework with its own build constraints. RapidOCR runs
the PaddleOCR models on ONNX Runtime, installs with `pip`, ships its models in the wheel (so it
works offline) and supports Python 3.13. `core/ocr_engine.OcrEngine` is a small protocol, so
another engine can be substituted.

Preprocessing is off. The benchmark compares inversion and upscaling against the default; see
[BENCHMARKS.md](BENCHMARKS.md).

### Deduplication compares pixels, not just hashes
A 64-bit perceptual hash rarely changes when one line of code is edited. GhostTrace uses pHash
only to skip work on obviously different frames; otherwise it counts pixels whose grey level
changed by more than 30, and ignores changes shaped like a text caret. Frames are compared with
the last six stored frames of the same application within a time window, which also catches
switching between two tabs. After OCR, a frame with a very small visual change *and* identical
text is merged into the previous one.

### Hybrid ranking
Keyword search matches all words exactly, then any word exactly, then words as prefixes plus
indexed words close to ones that match nothing (typos), so looser matches only add results below
exact ones. Semantic search takes the
best chunk per memory, with a similarity floor of 0.18. The two ranked lists are combined with
Reciprocal Rank Fusion (k = 60), which uses ranks only, so unrelated score scales are never
mixed. Near-identical results from the same window are folded into one.

### Threads
| Thread | Work |
|---|---|
| UI | Widgets and small database reads |
| capture | Window checks, grab, deduplication |
| processing | OCR, redaction, embedding, retention |
| ui-task pool (3) | Search, page queries, image decoding, deletion |
| browser-link | Extension reports, only when enabled |

Each thread has its own SQLite connection. Writes are serialised by a lock; WAL mode lets reads
continue. Services report to the UI through Qt signals.

### Differences from the proposed structure
Added `storage/library.py` (consistency), `search/query_parser.py` (date phrases),
`services/application.py` (wiring), and `ui/controller.py`, `ui/widgets.py`, `ui/filters.py`
(shared UI code). `faiss-cpu` works on Windows, so no substitute vector store was needed.
