"""Colour themes and the application style sheet.

The colour names (``styles.TEXT`` and so on) are module attributes that always
hold the active theme, so painting code follows a theme change.
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

# Chart series colours are validated per surface for colour-vision deficiency.
THEMES: dict[str, dict[str, str]] = {
    "dark": {
        "BG": "#111114",
        "SIDEBAR": "#0d0d10",
        "SURFACE": "#18181d",
        "SURFACE_HOVER": "#1f1f26",
        "BORDER": "#2a2a33",
        "TEXT": "#ececf1",
        "TEXT_MUTED": "#9c9cab",
        "DISABLED": "#70707d",
        "ACCENT": "#0f7f74",
        "ACCENT_HOVER": "#0e7369",
        "ACCENT_SOFT": "#123b37",
        "ON_ACCENT": "#ffffff",
        "SERIES_PRIMARY": "#0f9384",
        "SERIES_SECONDARY": "#c98500",
        "RECORDING": "#e5484d",
        "PAUSED": "#e0a100",
        "STOPPED": "#70707d",
        "DANGER_TEXT": "#ff8a8e",
    },
    "light": {
        "BG": "#f5f6f8",
        "SIDEBAR": "#eceef1",
        "SURFACE": "#ffffff",
        "SURFACE_HOVER": "#eef7f5",
        "BORDER": "#d6d9df",
        "TEXT": "#1b1c21",
        "TEXT_MUTED": "#5c5f6b",
        "DISABLED": "#8a8d98",
        "ACCENT": "#00776b",
        "ACCENT_HOVER": "#00695f",
        "ACCENT_SOFT": "#cdeee8",
        "ON_ACCENT": "#ffffff",
        "SERIES_PRIMARY": "#00897b",
        "SERIES_SECONDARY": "#c2750a",
        "RECORDING": "#c8282e",
        "PAUSED": "#8f6200",
        "STOPPED": "#666975",
        "DANGER_TEXT": "#c22f35",
    },
}
DEFAULT_THEME = "dark"

current = DEFAULT_THEME
globals().update(THEMES[DEFAULT_THEME])


def apply_theme(app: QApplication, name: str) -> None:
    """Switch the whole application to the ``dark`` or ``light`` theme."""
    global current
    current = name if name in THEMES else DEFAULT_THEME
    globals().update(THEMES[current])
    # Also colours the Windows title bar, whatever the system theme is.
    app.styleHints().setColorScheme(
        Qt.ColorScheme.Light if current == "light" else Qt.ColorScheme.Dark
    )
    app.setPalette(_palette(THEMES[current]))
    app.setStyleSheet(stylesheet())


def _palette(colours: dict[str, str]) -> QPalette:
    """Colours for the parts Qt draws itself, such as arrows and the calendar."""
    palette = QPalette()
    roles = QPalette.ColorRole
    for role, key in (
        (roles.Window, "BG"),
        (roles.WindowText, "TEXT"),
        (roles.Base, "SURFACE"),
        (roles.AlternateBase, "SURFACE_HOVER"),
        (roles.Text, "TEXT"),
        (roles.Button, "SURFACE"),
        (roles.ButtonText, "TEXT"),
        (roles.ToolTipBase, "SURFACE_HOVER"),
        (roles.ToolTipText, "TEXT"),
        (roles.PlaceholderText, "TEXT_MUTED"),
        (roles.Highlight, "ACCENT"),
        (roles.HighlightedText, "ON_ACCENT"),
        (roles.Link, "ACCENT"),
    ):
        palette.setColor(role, QColor(colours[key]))
    for role in (roles.WindowText, roles.Text, roles.ButtonText):
        palette.setColor(QPalette.ColorGroup.Disabled, role, QColor(colours["DISABLED"]))
    return palette


def stylesheet() -> str:
    """The style sheet filled in with the active theme's colours."""
    return _TEMPLATE.format_map(THEMES[current])


_TEMPLATE = """
* {{ font-family: "Segoe UI Variable", "Segoe UI"; font-size: 13px; color: {TEXT}; }}
QMainWindow, QDialog, QWidget#page {{ background: {BG}; }}
QWidget#sidebar {{ background: {SIDEBAR}; border-right: 1px solid {BORDER}; }}
QLabel {{ background: transparent; }}
QLabel#title {{ font-size: 24px; font-weight: 600; }}
QLabel#section {{ font-size: 15px; font-weight: 600; }}
QLabel#muted {{ color: {TEXT_MUTED}; }}
QLabel#brand {{ font-size: 17px; font-weight: 700; padding: 6px 8px; }}
QLabel#statValue {{ font-size: 24px; font-weight: 600; }}
QLabel#notice {{ background: {ACCENT_SOFT}; border: 1px solid {ACCENT};
    border-radius: 8px; padding: 8px 12px; }}
QFrame#card {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#memoryCard {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 12px; }}
QFrame#memoryCard:hover, QFrame#memoryCard:focus {{
    background: {SURFACE_HOVER}; border-color: {ACCENT}; }}

QPushButton {{ background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px;
    padding: 7px 14px; }}
QPushButton:hover {{ background: {SURFACE_HOVER}; border-color: {ACCENT}; }}
QPushButton:pressed {{ background: {ACCENT_SOFT}; }}
QPushButton:disabled {{ color: {DISABLED}; border-color: {BORDER}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: {ON_ACCENT};
    font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#danger {{ color: {DANGER_TEXT}; }}
QPushButton#danger:hover {{ border-color: {RECORDING}; }}
QPushButton#nav {{ text-align: left; border: none; background: transparent;
    padding: 9px 12px; color: {TEXT_MUTED}; }}
QPushButton#nav:hover {{ background: {SURFACE}; color: {TEXT}; }}
QPushButton#nav:checked {{ background: {ACCENT_SOFT}; color: {TEXT}; font-weight: 600; }}
QPushButton#chip {{ border-radius: 14px; padding: 5px 12px; color: {TEXT_MUTED}; }}
QPushButton#chip:checked {{ background: {ACCENT_SOFT}; border-color: {ACCENT}; color: {TEXT}; }}

QLineEdit, QSpinBox, QComboBox, QDateEdit, QPlainTextEdit, QListWidget {{
    background: {SURFACE}; border: 1px solid {BORDER}; border-radius: 8px; padding: 6px 8px;
    selection-background-color: {ACCENT}; }}
QLineEdit:focus, QSpinBox:focus, QComboBox:focus, QDateEdit:focus, QPlainTextEdit:focus,
QListWidget:focus {{ border-color: {ACCENT}; }}
/* The editor inside a spin or date box must not get a second frame and padding. */
QAbstractSpinBox QLineEdit {{ background: transparent; border: none; padding: 0; }}
/* Arrows are hidden by width: ButtonSymbols.NoButtons collapses the text area when styled. */
QSpinBox::up-button, QSpinBox::down-button {{ width: 0; border: none; }}
QLineEdit#search {{ font-size: 16px; padding: 12px 14px; border-radius: 12px; }}
QPlainTextEdit {{ font-family: "Cascadia Mono", Consolas; font-size: 12px; }}
QComboBox::drop-down, QDateEdit::drop-down {{ border: none; width: 22px; }}
QComboBox QAbstractItemView {{ background: {SURFACE}; border: 1px solid {BORDER};
    selection-background-color: {ACCENT_SOFT}; }}
QDateEdit:disabled, QComboBox:disabled {{ color: {STOPPED}; }}
QCalendarWidget QWidget {{ background: {SURFACE}; alternate-background-color: {SURFACE}; }}
QCalendarWidget QAbstractItemView:enabled {{ selection-background-color: {ACCENT}; }}
QCheckBox {{ spacing: 8px; background: transparent; }}
QCheckBox::indicator {{ width: 16px; height: 16px; border: 1px solid {STOPPED};
    border-radius: 4px; background: {SURFACE}; }}
QCheckBox::indicator:checked {{ background: {ACCENT}; border-color: {ACCENT}; }}

QScrollArea, QScrollArea > QWidget > QWidget#scrollBody {{ background: transparent; border: none; }}
QScrollBar:vertical {{ background: transparent; width: 10px; }}
QScrollBar:horizontal {{ background: transparent; height: 10px; }}
QScrollBar::handle {{ background: {BORDER}; border-radius: 5px; min-height: 30px; min-width: 30px; }}
QScrollBar::handle:hover {{ background: {STOPPED}; }}
QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
QToolTip {{ background: {SURFACE_HOVER}; border: 1px solid {BORDER}; padding: 6px; }}
QMenu {{ background: {SURFACE}; border: 1px solid {BORDER}; padding: 4px; }}
QMenu::item {{ padding: 6px 22px; border-radius: 6px; }}
QMenu::item:selected {{ background: {ACCENT_SOFT}; }}
QMenu::item:disabled {{ color: {STOPPED}; }}

QLabel#thumbnail {{ background: {BG}; border-radius: 8px; }}
QLabel#swatchPrimary {{ background: {SERIES_PRIMARY}; border-radius: 2px; }}
QLabel#swatchSecondary {{ background: {SERIES_SECONDARY}; border-radius: 2px; }}
QWidget#indicator {{ background: {SIDEBAR}; border: 1px solid {RECORDING}; }}
QWidget#indicator QPushButton {{ padding: 3px 10px; }}
QLabel#recordingText {{ color: {RECORDING}; font-weight: 600; }}
"""
