# Privacy and security

## What GhostTrace does
- Captures **only** the active window, and **only** for allowlisted applications (default:
  Google Chrome and Visual Studio Code).
- Records nothing until you press Start and accept the explanation. Automatic recording is off.
- Processes and stores everything on your computer. The one network use is downloading the
  public search model from huggingface.co, which you confirm; no captured data is sent.
- Shows recording state in the sidebar and tray icon, and shows a floating badge while recording
  with the window hidden.

It does **not** record keystrokes, audio, webcam or clipboard. To pause when you are inactive it
reads only the *time* of the last input. It writes to the clipboard when you press Copy.

## What is skipped
- The desktop and taskbar, minimised windows, and applications not on the allowlist.
- Password managers, authenticator apps and Windows credential and lock screens, even if you add
  them to the allowlist.
- The locked workstation, and periods of inactivity (default 2 minutes).
- Windows whose title contains words such as `password`, `sign in`, `incognito` or `.env`
  (editable in Settings).
- Parts of an allowed window covered by another application's window are blacked out.

## Limits you should know
**Stored data is not encrypted by GhostTrace.** Screenshots, text and the index are ordinary
files in `%LOCALAPPDATA%\GhostTrace`. Anyone who can read your user profile, including malware
running as you, can read them. Enable Windows device encryption or BitLocker to protect against
theft of the disk.

**Redaction cannot guarantee that every sensitive item is detected.** It uses patterns for
common API keys and tokens, private key blocks, password assignments, passwords in URLs and
card numbers. It will miss unfamiliar formats, secrets without context (a bare password on
screen), and text the OCR misreads. A match blacks out the whole line in the screenshot.

**Screenshots are unredacted until processed.** Redaction happens after OCR, normally within
seconds, longer if there is a backlog or GhostTrace is closed before processing finishes.

**Private browsing is not reliably detected.** Chrome does not always put "Incognito" in the
window title. Pause recording before viewing anything sensitive.

**Title rules only see the title.** A sensitive page with an innocuous title will be captured.

**Capture is of screen pixels.** Click-through overlays are not masked, and a window that
appears and disappears within the few milliseconds of a grab could be included.

## Deletion
Deleting a memory removes its screenshot file, text, metadata, full-text index entries and
vectors. SQLite is set to overwrite deleted content, and the write-ahead log is truncated.
This is not forensic erasure: SSDs, backups, restore points or sync tools may keep old copies.
Retention (30 days) and a storage limit (2 GB) delete old memories automatically while
GhostTrace is running. "Clear stored data" also removes statistics.

Logs (`logs/ghosttrace.log`) contain errors and counts, not captured text. Search statistics
record durations, never queries.

If you choose a storage folder inside OneDrive or on a network share, your data will leave this
computer by that route; GhostTrace warns about this.

## Responsible use
Use GhostTrace only on your own computer account. Other people's messages and documents may
appear in your allowed applications; treat stored data accordingly.
