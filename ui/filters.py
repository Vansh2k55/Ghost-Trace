"""Application, date and time-of-day filter controls."""

from __future__ import annotations

from datetime import datetime, time, timedelta

from PySide6.QtCore import QDate, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDateEdit,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
)

from storage.database import MemoryFilter
from ui.widgets import label


class FilterBar(QWidget):
    changed = Signal()

    def __init__(self) -> None:
        super().__init__()
        # Two rows, so that nothing is squeezed at the minimum window width.
        rows = QVBoxLayout(self)
        rows.setContentsMargins(0, 0, 0, 0)
        rows.setSpacing(8)
        row, second = QHBoxLayout(), QHBoxLayout()
        for line in (row, second):
            line.setSpacing(8)
            rows.addLayout(line)

        self.app = QComboBox()
        self.app.setMinimumWidth(180)
        self.app.addItem("All applications", "")
        row.addWidget(self.app)

        self.use_dates = QCheckBox("Date range")
        row.addWidget(self.use_dates)
        today = QDate.currentDate()
        self.start = self._date_edit(today.addDays(-7))
        self.end = self._date_edit(today)
        row.addWidget(self.start)
        row.addWidget(label("to", "muted"))
        row.addWidget(self.end)

        row.addStretch()

        self.hour_from = self._hour_combo("Any time", suffix=":00")
        self.hour_to = self._hour_combo("Any time", suffix=":59")
        second.addWidget(label("From", "muted"))
        second.addWidget(self.hour_from)
        second.addWidget(label("until", "muted"))
        second.addWidget(self.hour_to)
        second.addSpacing(8)
        self.pinned = QCheckBox("Pinned only")
        self.pinned.toggled.connect(lambda _: self.changed.emit())
        second.addWidget(self.pinned)
        second.addStretch()

        self.use_dates.toggled.connect(self._dates_toggled)
        self._dates_toggled(False)
        for combo in (self.app, self.hour_from, self.hour_to):
            combo.currentIndexChanged.connect(lambda _: self.changed.emit())
        for edit in (self.start, self.end):
            edit.dateChanged.connect(lambda _: self.changed.emit())

    def _date_edit(self, value: QDate) -> QDateEdit:
        edit = QDateEdit(value)
        edit.setCalendarPopup(True)
        edit.setDisplayFormat("dd MMM yyyy")
        return edit

    def _hour_combo(self, empty: str, suffix: str) -> QComboBox:
        combo = QComboBox()
        combo.addItem(empty, None)
        for hour in range(24):
            combo.addItem(f"{hour:02d}{suffix}", hour)
        return combo

    def _dates_toggled(self, enabled: bool) -> None:
        self.start.setEnabled(enabled)
        self.end.setEnabled(enabled)
        self.changed.emit()

    def set_apps(self, names: list[str]) -> None:
        selected = self.app.currentData()
        self.app.blockSignals(True)
        self.app.clear()
        self.app.addItem("All applications", "")
        for name in names:
            self.app.addItem(name, name)
        self.app.setCurrentIndex(max(self.app.findData(selected), 0))
        self.app.blockSignals(False)

    def value(self) -> MemoryFilter:
        start = end = None
        if self.use_dates.isChecked():
            first, last = sorted(
                (self.start.date().toPython(), self.end.date().toPython())
            )
            start = datetime.combine(first, time.min).timestamp()
            end = datetime.combine(last + timedelta(days=1), time.min).timestamp()
        app = self.app.currentData()
        return MemoryFilter(
            apps=(app,) if app else (),
            start=start,
            end=end,
            hour_from=self.hour_from.currentData(),
            hour_to=self.hour_to.currentData(),
            pinned=True if self.pinned.isChecked() else None,
        )
