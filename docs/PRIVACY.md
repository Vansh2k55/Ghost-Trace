# Privacy and security

## What GhostTrace does
- Captures **only** the active window, and **only** for allowlisted applications (default:
  Google Chrome and Visual Studio Code).
- Records nothing until you press Start and accept the explanation. Automatic recording is off.
- Processes and stores everything on your computer. The one internet use is downloading the
  public search model from huggingface.co, which you confirm; no captured data is sent.
- Shows recording state in the sidebar and tray icon, and shows a floating badge while recording
  with the window hidden. A timed pause shows when it will end and notifies you when it does.

It does **not** record keystrokes, audio, webcam or clipboard. To pause when you are inactive it
reads only the *time* of the last input. The optional search shortcut is registered with Windows,
which reports that one combination and nothing else. GhostTrace writes to the clipboard when you
press a Copy button.

## What is skipped
- The desktop and taskbar, minimised windows, and applications not on the allowlist.
- Password managers, authenticator apps and Windows credential and lock screens, even if you add
  them to the allowlist.
- The locked workstation, and periods of inactivity (default 2 minutes).
- Windows whose title contains words such as `password`, `sign in`, `incognito` or `.env`
  (editable in Settings).
- Private browser tabs reported by the optional extension.
- Parts of an allowed window covered by another application's window are blacked out.

## Encryption at rest
**Off by default.** Until you enable it, screenshots, text and the index are ordinary files that
anyone who can read your user profile can read.

Turn it on in **Settings → Privacy**; it applies at the next start and converts existing data.

| Item | When encryption is on |
|---|---|
| Database (text, titles, addresses, embeddings) | SQLCipher, random 256-bit key |
| Screenshots and vector index | AES-256-GCM |
| The key | `key.bin` in the data folder, wrapped by Windows DPAPI for your account |
| Settings and logs | **Not encrypted** (no captured text) |

- **It protects** copied data folders, backups and a stolen disk.
- **It does not protect** against programs or malware running as you, which can ask Windows for
  the key, or against someone using your unlocked session.
- **Recovery is not possible** if the Windows account is lost, if an administrator resets its
  password, or if `key.bin` is deleted. Data cannot be moved to another computer.
- Converting existing data replaces the old files but does not securely erase the disk blocks
  they used. Windows device encryption or BitLocker covers those.

## Limits you should know
**Redaction cannot guarantee that every sensitive item is detected.** It uses patterns for common
API keys and tokens, private key blocks, password assignments, values below a `Password` or `OTP`
label, one-time codes, passwords in URLs, card numbers, and Aadhaar and PAN numbers. It will
miss unfamiliar formats, secrets without context (a bare password on screen), and text the OCR
misreads. It can also black out harmless text that looks like a secret. A match blacks out the
whole line in the screenshot.

**Screenshots are unredacted until processed.** Redaction happens after OCR, normally within
seconds. It takes longer if there is a backlog, if GhostTrace closes first, or if you enable
**Delay text recognition while running on battery**.

**Private browsing is not reliably detected.** Chrome does not always put "Incognito" in the
window title. The extension helps only if you allow it in private windows. Pause recording before
viewing anything sensitive.

**Title rules only see the title.** A sensitive page with an innocuous title will be captured.

**Capture is of screen pixels.** Click-through overlays are not masked, and a window that appears
and disappears within the few milliseconds of a grab could be included.

## Browser extension
Off by default. When enabled, GhostTrace listens on `127.0.0.1` and accepts reports only with the
pairing code. It stores the address of a page with its memory after removing user names,
fragments and parameters that look like credentials. This is best-effort. See
[the extension notes](../browser_extension/README.md).

## Deletion
Deleting a memory removes its screenshot file, text, metadata, address, full-text index entries
and vectors. SQLite is set to overwrite deleted content, and the write-ahead log is truncated.
This is not forensic erasure: SSDs, backups, restore points or sync tools may keep old copies.

**Delete last 15 minutes** (Home or tray) removes everything seen in that period, including
pinned memories. Retention (30 days) and a storage limit (2 GB) delete old memories
automatically while GhostTrace is running; **pinned memories are exempt**. "Clear stored data"
also removes statistics.

Logs (`logs/ghosttrace.log`) contain errors and counts, not captured text. Search statistics
record durations, never queries.

If you choose a storage folder inside OneDrive or on a network share, your data will leave this
computer by that route; GhostTrace warns about this.

## Responsible use
Use GhostTrace only on your own computer account. Other people's messages and documents may
appear in your allowed applications; treat stored data accordingly.
