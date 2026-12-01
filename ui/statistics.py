"""Measured statistics from the local database."""

from __future__ import annotations

from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLabel

from ui.controller import Controller
from ui.widgets import (
    BarList,
    Card,
    DailyChart,
    Page,
    ScrollBody,
    StatCard,
    format_bytes,
    label,
)


class StatisticsPage(Page):
    def __init__(self, controller: Controller) -> None:
        super().__init__("Statistics", "Measured on this computer since data was last cleared.")
        self.controller = controller
        self._request = 0
        body = ScrollBody()
        self.layout_.addWidget(body, 1)

        grid = QGridLayout()
        grid.setSpacing(12)
        names = (
            ("captured", "Screenshots captured"),
            ("retained", "Screenshots retained"),
            ("duplicates", "Duplicates discarded"),
            ("saved", "Storage saved (estimate)"),
            ("storage", "Total storage used"),
            ("ocr", "Average OCR time"),
            ("search", "Average search latency"),
            ("problems", "Not processed"),
        )
        self.cards: dict[str, StatCard] = {}
        for index, (key, title) in enumerate(names):
            self.cards[key] = StatCard(title)
            grid.addWidget(self.cards[key], index // 4, index % 4)
        body.content.addLayout(grid)

        activity = Card()
        header = QHBoxLayout()
        header.addWidget(label("Daily recording activity (last 14 recorded days)", "section"))
        header.addStretch()
        for name, text in (("swatchPrimary", "Retained"), ("swatchSecondary", "Duplicates")):
            swatch = QLabel()
            swatch.setFixedSize(10, 10)
            swatch.setObjectName(name)
            header.addWidget(swatch)
            header.addWidget(label(text, "muted"))
        activity.body.addLayout(header)
        self.chart = DailyChart()
        activity.body.addWidget(self.chart)
        body.content.addWidget(activity)

        apps = Card()
        apps.body.addWidget(label("Memories by application", "section"))
        self.apps = BarList()
        apps.body.addWidget(self.apps)
        body.content.addWidget(apps)

    def refresh(self) -> None:
        """Read the figures on a background thread, then show them."""
        library = self.controller.app.library
        self._request += 1
        request = self._request

        def load() -> dict:
            db = library.db
            return {
                "totals": db.stat_totals(),
                "retained": db.count_memories(),
                "storage": library.storage_bytes(),
                "ocr": db.average_ocr_ms(),
                "search": db.average_search_ms(),
                "daily": db.daily_activity(14),
                "apps": db.app_counts(),
            }

        def done(data: dict) -> None:
            if request == self._request:
                self._show(data)

        self.controller.run(load, done)

    def _show(self, data: dict) -> None:
        totals = data["totals"]
        captured = totals["captured"]
        self.cards["captured"].set(f"{captured:,}")
        self.cards["retained"].set(
            f"{data['retained']:,}", "Currently stored"
        )
        self.cards["duplicates"].set(
            f"{totals['duplicates']:,}",
            f"{totals['duplicates'] / captured:.0%} of captures" if captured else "",
        )
        self.cards["saved"].set(
            format_bytes(totals["bytes_saved"]), "Based on the size of each matched screenshot"
        )
        self.cards["storage"].set(
            format_bytes(data["storage"]), "Screenshots, database and index"
        )
        ocr = data["ocr"]
        self.cards["ocr"].set(f"{ocr / 1000:.2f} s" if ocr is not None else "–", "Per screenshot")
        search = data["search"]
        self.cards["search"].set(
            f"{search:.0f} ms" if search is not None else "–", "Last 1,000 searches"
        )
        self.cards["problems"].set(
            f"{totals['skipped_backlog'] + totals['ocr_failed']:,}",
            f"{totals['skipped_backlog']:,} skipped (queue full), "
            f"{totals['ocr_failed']:,} failed",
        )
        self.chart.set_days(data["daily"])
        self.apps.set_rows(data["apps"])
