"""User settings, persisted as JSON in the per-user application data directory."""

from __future__ import annotations

import json
import logging
import os
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

log = logging.getLogger(__name__)

HOME_ENV_VAR = "GHOSTTRACE_HOME"
THEMES = ("dark", "light")
HOTKEYS = ("Ctrl+Alt+G", "Ctrl+Alt+F", "Ctrl+Shift+F9")


def app_home() -> Path:
    """Directory holding settings, logs, models and (by default) captured data.

    ``%LOCALAPPDATA%`` is used rather than the roaming profile so that
    screenshots are never synchronised between machines by Windows.
    """
    override = os.environ.get(HOME_ENV_VAR)
    if override:
        return Path(override).expanduser().resolve()
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    return Path(base) / "GhostTrace"


# Process names (lower case) that are never captured, whatever the user allows.
ALWAYS_BLOCKED_PROCESSES: frozenset[str] = frozenset(
    {
        "1password.exe",
        "bitwarden.exe",
        "keepass.exe",
        "keepassxc.exe",
        "lastpass.exe",
        "dashlane.exe",
        "enpass.exe",
        "nordpass.exe",
        "roboform.exe",
        "protonpass.exe",
        "authy desktop.exe",
        "authy.exe",
        "winauth.exe",
        "yubico authenticator.exe",
        "yubioath-desktop.exe",
        "lockapp.exe",
        "logonui.exe",
        "consent.exe",
        "credentialuibroker.exe",
    }
)

DEFAULT_ALLOWED_APPS: dict[str, str] = {
    "chrome.exe": "Google Chrome",
    "code.exe": "Visual Studio Code",
}

# A window whose title contains one of these is skipped entirely.
DEFAULT_EXCLUDED_TITLES: tuple[str, ...] = (
    "incognito",
    "inprivate",
    "private browsing",
    "password",
    "sign in",
    "log in",
    "login",
    "1password",
    "bitwarden",
    "lastpass",
    "keepass",
    "authenticator",
    "net banking",
    "netbanking",
    "online banking",
    ".env",
)


@dataclass
class Settings:
    """All user-configurable options. Invalid values are clamped by ``validate``."""

    capture_interval_seconds: int = 15
    idle_timeout_seconds: int = 120
    # Minimum number of changed pixels for a frame to count as new.
    # Low on purpose: a typed full stop changes only about 4 pixels.
    dedup_min_changed_pixels: int = 4
    # How far back a frame may be matched against an earlier one.
    dedup_window_minutes: int = 10
    allowed_apps: dict[str, str] = field(default_factory=lambda: dict(DEFAULT_ALLOWED_APPS))
    excluded_apps: list[str] = field(default_factory=list)
    excluded_title_keywords: list[str] = field(
        default_factory=lambda: list(DEFAULT_EXCLUDED_TITLES)
    )
    retention_days: int = 30  # 0 keeps memories forever
    max_storage_mb: int = 2048  # 0 disables the limit
    screenshot_quality: int = 85  # WebP quality; 100 is stored losslessly
    storage_dir: str = ""  # empty means <app home>/data
    previous_storage_dir: str = ""  # set while a data move is pending
    redact_sensitive: bool = True
    auto_start_recording: bool = False
    minimize_to_tray: bool = True
    consent_given: bool = False
    theme: str = "dark"  # one of THEMES
    max_pending_ocr: int = 200
    compress_after_days: int = 0  # 0 keeps old screenshots at full size
    encrypt_data: bool = False  # applied the next time the application starts
    ocr_changed_regions: bool = True
    delay_ocr_on_battery: bool = False
    hotkey_enabled: bool = True
    hotkey: str = HOTKEYS[0]
    browser_link_enabled: bool = False
    browser_link_port: int = 47615
    browser_link_token: str = ""

    def validate(self) -> Settings:
        self.capture_interval_seconds = _clamp(self.capture_interval_seconds, 3, 600)
        self.idle_timeout_seconds = _clamp(self.idle_timeout_seconds, 30, 3600)
        self.dedup_min_changed_pixels = _clamp(self.dedup_min_changed_pixels, 1, 5000)
        self.dedup_window_minutes = _clamp(self.dedup_window_minutes, 1, 240)
        self.retention_days = _clamp(self.retention_days, 0, 3650)
        self.max_storage_mb = _clamp(self.max_storage_mb, 0, 1_000_000)
        self.screenshot_quality = _clamp(self.screenshot_quality, 40, 100)
        self.max_pending_ocr = _clamp(self.max_pending_ocr, 5, 5000)
        self.allowed_apps = {
            name.strip().lower(): (label.strip() or name.strip())
            for name, label in self.allowed_apps.items()
            if name.strip()
        }
        self.excluded_apps = _clean_list(self.excluded_apps)
        self.excluded_title_keywords = _clean_list(self.excluded_title_keywords)
        if self.theme not in THEMES:
            self.theme = THEMES[0]
        self.compress_after_days = _clamp(self.compress_after_days, 0, 3650)
        if self.hotkey not in HOTKEYS:
            self.hotkey = HOTKEYS[0]
        self.browser_link_port = _clamp(self.browser_link_port, 1024, 65535)
        return self

    @property
    def data_dir(self) -> Path:
        if self.storage_dir:
            return Path(self.storage_dir).expanduser()
        return app_home() / "data"


def _clamp(value: int, low: int, high: int) -> int:
    return max(low, min(high, int(value)))


def _clean_list(values: list[str]) -> list[str]:
    return sorted({value.strip().lower() for value in values if value.strip()})


class SettingsStore:
    """Thread-safe loading and atomic saving of :class:`Settings`."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path or app_home() / "settings.json"
        self._lock = threading.RLock()
        self._settings = self._load()

    @property
    def current(self) -> Settings:
        with self._lock:
            return self._settings

    def _load(self) -> Settings:
        if not self.path.exists():
            return Settings()
        try:
            raw: dict[str, Any] = json.loads(self.path.read_text(encoding="utf-8"))
            defaults = asdict(Settings())
            known = {f.name for f in fields(Settings)}
            values = {
                key: value
                for key, value in raw.items()
                if key in known and isinstance(value, type(defaults[key]))
            }
            return Settings(**values).validate()
        except (OSError, ValueError, TypeError, AttributeError):
            log.exception("Settings file is unreadable; using defaults")
            backup = self.path.with_suffix(".json.bad")
            try:
                os.replace(self.path, backup)
            except OSError:
                log.exception("Could not back up the unreadable settings file")
            return Settings()

    def save(self, settings: Settings | None = None) -> None:
        with self._lock:
            if settings is not None:
                self._settings = settings
            self._settings.validate()
            self.path.parent.mkdir(parents=True, exist_ok=True)
            temp = self.path.with_suffix(".json.tmp")
            temp.write_text(json.dumps(asdict(self._settings), indent=2), encoding="utf-8")
            os.replace(temp, self.path)

    def reset(self) -> Settings:
        """Restore defaults, keeping consent, storage location, encryption and pairing."""
        with self._lock:
            old = self._settings
            fresh = Settings(
                consent_given=old.consent_given,
                storage_dir=old.storage_dir,
                previous_storage_dir=old.previous_storage_dir,
                encrypt_data=old.encrypt_data,
                browser_link_token=old.browser_link_token,
            )
            self.save(fresh)
            return fresh
