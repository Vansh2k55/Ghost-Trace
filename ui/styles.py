"""Colours and the application style sheet."""

BG = "#111114"
SIDEBAR = "#0d0d10"
SURFACE = "#18181d"
SURFACE_HOVER = "#1f1f26"
BORDER = "#2a2a33"
TEXT = "#ececf1"
TEXT_MUTED = "#9c9cab"
ACCENT = "#8b78e6"
ACCENT_HOVER = "#9d8cf0"
ACCENT_SOFT = "#262240"
# Chart series colours, validated for dark surfaces and colour-vision deficiency.
SERIES_PRIMARY = "#8b78e6"
SERIES_SECONDARY = "#c98500"
RECORDING = "#e5484d"
PAUSED = "#e0a100"
STOPPED = "#70707d"
SUCCESS = "#3fb27f"

STYLESHEET = f"""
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
QPushButton:disabled {{ color: {STOPPED}; border-color: {BORDER}; }}
QPushButton#primary {{ background: {ACCENT}; border-color: {ACCENT}; color: #ffffff;
    font-weight: 600; }}
QPushButton#primary:hover {{ background: {ACCENT_HOVER}; }}
QPushButton#danger {{ color: #ff8a8e; }}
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
"""
