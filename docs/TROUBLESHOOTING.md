# Troubleshooting

The log is at `%LOCALAPPDATA%\GhostTrace\logs\ghosttrace.log`. Run `python main.py --verbose`
for detail.

| Symptom | Cause and fix |
|---|---|
| Recording, but nothing appears | The sidebar says why: *not on the allowlist*, *sensitive window title*, *user inactive*, and so on. Add the process name in Settings, or edit the title keywords. |
| A normal page is skipped as sensitive | Its title contains a keyword such as `login` or `password`. Remove that keyword in Settings if you accept the risk. |
| New memories show "Waiting for text recognition" | Processing takes a few seconds per screenshot. The first one is slower while models load. |
| "Semantic search is unavailable" | Run `python main.py --download-model` (needs internet once), or accept the prompt at start-up. Earlier memories are indexed automatically afterwards. |
| "GhostTrace is already running" | Check the tray, including the overflow arrow. |
| No tray icon | Windows hides new icons: Settings → Personalisation → Taskbar → Other system tray icons. |
| `DLL load failed` importing torch | Install the [Microsoft Visual C++ Redistributable (x64)](https://aka.ms/vs/17/release/vc_redist.x64.exe). |
| `pip install` fails to find a version | Use 64-bit Python 3.13: `py -3.13 -m venv .venv`. |
| Captured area is offset or cut off | Report your display scaling and monitor layout; GhostTrace expects per-monitor DPI awareness. |
| OCR misses text | Raise screenshot quality to 100 in Settings, or increase the application's zoom. Very small text is the usual cause. |
| Too many near-identical screenshots | Animated content (video, spinners, live clocks) changes pixels. Raise the duplicate threshold. |
| Small edits are not saved | Lower the duplicate threshold. |
| High CPU while recording | Increase the capture interval. |

## Start again from nothing
Use **Settings → Clear stored data**. To remove everything including settings and the model,
exit GhostTrace and delete `%LOCALAPPDATA%\GhostTrace`.
