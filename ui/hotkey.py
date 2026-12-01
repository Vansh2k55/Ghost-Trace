"""A system-wide shortcut that opens search.

RegisterHotKey asks Windows to send a message when one particular combination is
pressed. No other keystrokes are seen: this is not a keyboard hook.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter, QCoreApplication

WM_HOTKEY = 0x0312
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
HOTKEY_ID = 0x4754  # any value unique within this thread
VK_F1 = 0x70

_MODIFIERS = {"Ctrl": MOD_CONTROL, "Alt": MOD_ALT, "Shift": MOD_SHIFT}


def parse(combination: str) -> tuple[int, int]:
    """Turn "Ctrl+Alt+G" or "Ctrl+Shift+F9" into (modifiers, virtual key code)."""
    *names, key = combination.split("+")
    modifiers = MOD_NOREPEAT
    for name in names:
        modifiers |= _MODIFIERS[name]
    if len(key) > 1 and key.startswith("F"):
        return modifiers, VK_F1 + int(key[1:]) - 1
    if len(key) != 1 or not key.isalnum():
        raise ValueError(f"Unsupported shortcut key: {key}")
    return modifiers, ord(key.upper())


class GlobalHotkey(QAbstractNativeEventFilter):
    def __init__(self, activated: Callable[[], None]) -> None:
        super().__init__()
        self._activated = activated
        self.combination = ""  # the registered shortcut, empty if none
        QCoreApplication.instance().installNativeEventFilter(self)

    def register(self, combination: str) -> bool:
        """Replace the current shortcut. False if another program already uses it."""
        if combination == self.combination:
            return True
        self.unregister()
        if not combination:
            return True
        modifiers, key = parse(combination)
        if not ctypes.windll.user32.RegisterHotKey(None, HOTKEY_ID, modifiers, key):
            return False
        self.combination = combination
        return True

    def unregister(self) -> None:
        if self.combination:
            ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
            self.combination = ""

    def nativeEventFilter(self, event_type, message):
        if bytes(event_type) in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self._activated()
                return True, 0
        return False, 0
