# GhostTrace

A private, searchable memory of what you have seen on your Windows computer.

GhostTrace takes screenshots of the applications you allow, reads their text with local OCR, and
lets you find them again by meaning or by exact text: *"python error yesterday"*,
*"train_test_split"*, *"article about transformers"*. Everything runs on your computer, with no
account, API key or GPU.

## Features
- Captures only the active window of allowlisted apps (Chrome and VS Code by default)
- Pauses when the computer is locked or idle; start, pause and stop from the window or tray,
  or pause for 15 minutes or an hour
- Discards near-identical screenshots while keeping small text edits
- Local OCR that keeps line breaks and approximate code indentation, and reads only the changed
  part of a screen when possible
- Hybrid search: SQLite FTS5 keywords plus MiniLM embeddings in FAISS, with app, date and time
  filters and phrases such as *last week* or *on Monday*
- Prefix and typo-tolerant keyword matching; matching lines are marked on the screenshot
- Timeline, screenshot viewer, "moments around this", pinned memories, copy text
- Delete one memory, a whole period, or the last 15 minutes
- A system-wide shortcut to open search (`Ctrl+Alt+G` by default)
- Statistics measured from your own data
- Best-effort redaction of keys, tokens, passwords, one-time codes, card, Aadhaar and PAN
  numbers; retention, storage limits and optional shrinking of old screenshots
- Optional encryption of stored data
- Optional [browser extension](browser_extension/README.md) that keeps page links
- Desktop interface with dark and light themes, system tray and an always-visible recording
  indicator

**Encryption is off until you enable it, and redaction cannot catch every secret.**
Read [docs/PRIVACY.md](docs/PRIVACY.md) before relying on it.

## Requirements
- Windows 10 or 11, 64-bit
- [Python 3.13](https://www.python.org/downloads/), 64-bit
- About 1 GB of disk space for dependencies, and about 1 GB of free RAM
- Internet access once, to install packages and download the search model

## Install
In PowerShell, from the project folder:

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-lock.txt
.\.venv\Scripts\python.exe main.py --download-model
```

`requirements-lock.txt` is the exact tested set; `requirements.txt` lists the direct
dependencies. No administrator rights are needed.

**Upgrading from an earlier version:** install the requirements again and run
`--download-model` once (the search model is now an ONNX file). Your memories and their search
vectors are kept; the database is upgraded on first start and cannot then be opened by the older
version. PyTorch is no longer needed, so recreating `.venv` saves disk space.

## Run
```powershell
.\.venv\Scripts\python.exe main.py              # open the window
.\.venv\Scripts\python.exe main.py --minimized  # start in the tray
```

Use `pythonw.exe` instead of `python.exe` to run without a console window.

1. Press **Start recording** and read the explanation.
2. Work in Chrome or VS Code. A screenshot is considered every 15 seconds.
3. Open **Search**, or browse the **Timeline**.

Closing the window keeps GhostTrace in the tray (configurable). Exit from the tray menu.

## Searching
| You type | What happens |
|---|---|
| `random forest implementation` | Keyword and meaning matches, combined |
| `train_test_split` | Exact identifier match ranks first |
| `"connection refused"` | Quoted text is matched as a phrase |
| `python error yesterday` | The date phrase becomes a filter |
| `config` or `configuraton` | Also finds *configuration* |

Understood date phrases: `today`, `yesterday` (optionally morning, afternoon, evening),
`this/last week`, `this/last month`, `on Monday`, `last Friday`, `3 days ago`, `past 7 days`.
The score on each result only orders results; it is not a probability or accuracy.

## Settings and data
Data is stored in `%LOCALAPPDATA%\GhostTrace` (settings, logs, model, and `data\`). The data
folder can be moved from Settings. To use a separate profile, for example while developing, set
the `GHOSTTRACE_HOME` environment variable.

| Setting | Default |
|---|---|
| Capture interval | 15 s |
| Idle pause | 120 s |
| Duplicate threshold | 4 changed pixels |
| WebP quality | 85 |
| Retention | 30 days |
| Storage limit | 2 GB |
| Start recording automatically | Off |
| Theme | Dark (light available) |
| Search shortcut | `Ctrl+Alt+G` |
| Read only changed regions | On |
| Delay recognition on battery | Off |
| Shrink old screenshots | Never |
| Encrypt stored data | Off |
| Browser extension | Off |

## Tests and benchmarks
```powershell
.\.venv\Scripts\python.exe -m pytest                    # all tests
.\.venv\Scripts\python.exe -m pytest -m "not models"    # skip real-model tests
.\.venv\Scripts\python.exe -m benchmarks.run_benchmarks # rewrites docs\BENCHMARKS.md
```

Measured results, with their limitations: [docs/BENCHMARKS.md](docs/BENCHMARKS.md).

## Build a Windows executable
```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\pyinstaller.exe ghosttrace.spec --noconfirm
```

The result is the folder `dist\GhostTrace`; run `GhostTrace.exe` inside it. It is unsigned, so
Windows SmartScreen may warn on other machines.

## Documentation
- [Architecture](docs/ARCHITECTURE.md)
- [Privacy and security](docs/PRIVACY.md)
- [Troubleshooting](docs/TROUBLESHOOTING.md)
- [Development notes, limitations and roadmap](DEVELOPMENT.md)

## Licence
[MIT](LICENSE). Dependencies keep their own licences; in particular Qt (PySide6) is used under
the LGPL, which places conditions on redistributing builds.
