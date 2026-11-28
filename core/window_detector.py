"""Foreground window, lock screen and idle detection through the Win32 API.

Only the *time* of the last input is read (GetLastInputInfo). No keystrokes,
mouse positions or clipboard contents are ever observed.
"""

from __future__ import annotations

import ctypes
import logging
from ctypes import wintypes
from dataclasses import dataclass

import psutil
import win32api
import win32con
import win32gui
import win32process

log = logging.getLogger(__name__)

DWMWA_EXTENDED_FRAME_BOUNDS = 9
DWMWA_CLOAKED = 14
DESKTOP_SWITCHDESKTOP = 0x0100

_user32 = ctypes.windll.user32
_dwmapi = ctypes.windll.dwmapi
_user32.OpenInputDesktop.restype = wintypes.HANDLE
_user32.CloseDesktop.argtypes = [wintypes.HANDLE]

SHELL_CLASSES = frozenset({"Progman", "WorkerW", "Shell_TrayWnd"})

Rect = tuple[int, int, int, int]  # left, top, right, bottom in physical pixels


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    process_name: str
    title: str
    rect: Rect

    @property
    def width(self) -> int:
        return self.rect[2] - self.rect[0]

    @property
    def height(self) -> int:
        return self.rect[3] - self.rect[1]


def enable_dpi_awareness() -> None:
    """Make window rectangles match physical screen pixels on scaled displays."""
    try:
        # DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2; fails harmlessly if already set.
        _user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except AttributeError:
        _user32.SetProcessDPIAware()


def _frame_bounds(hwnd: int) -> Rect:
    """Visible window bounds, excluding the invisible resize border and shadow."""
    rect = wintypes.RECT()
    result = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    )
    if result == 0:
        return (rect.left, rect.top, rect.right, rect.bottom)
    return win32gui.GetWindowRect(hwnd)


def _is_cloaked(hwnd: int) -> bool:
    value = wintypes.DWORD()
    result = _dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd), DWMWA_CLOAKED, ctypes.byref(value), ctypes.sizeof(value)
    )
    return result == 0 and value.value != 0


def foreground_window() -> WindowInfo | None:
    """Describe the active window, or None for the desktop, taskbar or nothing."""
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
            return None
        if win32gui.GetClassName(hwnd) in SHELL_CLASSES:
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        process_name = psutil.Process(pid).name()
        return WindowInfo(
            hwnd=hwnd,
            pid=pid,
            process_name=process_name,
            title=win32gui.GetWindowText(hwnd),
            rect=_frame_bounds(hwnd),
        )
    except (win32gui.error, psutil.Error, OSError):
        log.debug("Could not read the foreground window", exc_info=True)
        return None


def overlapping_rects(window: WindowInfo) -> list[Rect]:
    """Areas of ``window`` covered by other processes' windows above it.

    These are blacked out so that, for example, a notification or an
    always-on-top password prompt is not captured along with an allowed app.
    """
    covered: list[Rect] = []
    hwnd = window.hwnd
    for _ in range(500):  # bounded: the z-order can change while being walked
        try:
            hwnd = win32gui.GetWindow(hwnd, win32con.GW_HWNDPREV)
            if not hwnd:
                break
            if not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd):
                continue
            if _is_cloaked(hwnd):
                continue
            style = win32gui.GetWindowLong(hwnd, win32con.GWL_EXSTYLE)
            click_through = win32con.WS_EX_LAYERED | win32con.WS_EX_TRANSPARENT
            if style & click_through == click_through:
                continue  # invisible full-screen overlays
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if pid == window.pid:
                continue  # the application's own menus and tooltips
            overlap = intersect(window.rect, _frame_bounds(hwnd))
            if overlap:
                covered.append(overlap)
        except (win32gui.error, OSError):
            break
    return covered


def intersect(a: Rect, b: Rect) -> Rect | None:
    left, top = max(a[0], b[0]), max(a[1], b[1])
    right, bottom = min(a[2], b[2]), min(a[3], b[3])
    if right <= left or bottom <= top:
        return None
    return (left, top, right, bottom)


def is_workstation_locked() -> bool:
    """True when the input desktop is not accessible (lock screen or UAC prompt).

    Capture is additionally protected by LockApp.exe being on the blocked list,
    which covers the lock screen shown on the user's own desktop.
    """
    desktop = _user32.OpenInputDesktop(0, False, DESKTOP_SWITCHDESKTOP)
    if not desktop:
        return True
    _user32.CloseDesktop(desktop)
    return False


def idle_seconds() -> float:
    """Seconds since the last keyboard or mouse input anywhere in the session."""
    elapsed_ms = (win32api.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF
    return elapsed_ms / 1000.0
