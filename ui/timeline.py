"""Chronological view of stored memories, loaded a page at a time."""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime

from PySide6.QtWidgets import QHBoxLayout, QMessageBox, QPushButton

from storage.database import Memory, MemoryFilter
from ui.controller import Controller
from ui.filters import FilterBar
from ui.screenshot_viewer import ScreenshotViewer
from ui.widgets import MemoryCard, Page, ScrollBody, label

PAGE_SIZE = 40


class TimelinePage(Page):
    def __init__(self, controller: Controller) -> None:
        super().__init__("Timeline", "Browse memories by date, application and hour.")
        self.controller = controller
        self._ids: list[int] = []
        self._offset = 0
        self._request = 0  # identifies the current filter selection
        self._loading = False
        self._last_group: tuple[str, int] | None = None
        self._more: QPushButton | None = None

        self.filters = FilterBar()
        self.filters.changed.connect(self.reload)
        self.layout_.addWidget(self.filters)

        row = QHBoxLayout()
        self.summary = label("", "muted")
        row.addWidget(self.summary)
        row.addStretch()
        refresh = QPushButton("Refresh")
        refresh.clicked.connect(self.reload)
        row.addWidget(refresh)
        self.delete_button = QPushButton("Delete shown period…")
        self.delete_button.setObjectName("danger")
        # Without any filter, clearing everything belongs in Settings.
        self.delete_button.setToolTip("Deletes every memory that matches the filters above.")
        self.delete_button.clicked.connect(self._delete_period)
        row.addWidget(self.delete_button)
        self.layout_.addLayout(row)

        self.list = ScrollBody()
        self.list.verticalScrollBar().valueChanged.connect(self._scrolled)
        self.layout_.addWidget(self.list, 1)

    def refresh(self) -> None:
        self.filters.set_apps([name for name, _ in self.controller.app.library.db.app_counts()])
        self.reload()

    def reload(self) -> None:
        self._request += 1
        self.list.clear()
        self.list.verticalScrollBar().setValue(0)
        self._ids, self._offset, self._last_group, self._more = [], 0, None, None
        self._loading = False
        self.summary.setText("Loading…")
        self.delete_button.setEnabled(False)
        self._load_page()

    def _load_page(self) -> None:
        if self._loading:
            return
        self._loading = True
        if self._more is not None:
            self._more.hide()
            self._more.deleteLater()
            self._more = None
        db = self.controller.app.library.db
        filters: MemoryFilter = self.filters.value()
        offset, request = self._offset, self._request

        def load() -> tuple[int, list[Memory]]:
            return db.count_memories(filters), db.list_memories(filters, PAGE_SIZE + 1, offset)

        def done(result: tuple[int, list[Memory]]) -> None:
            if request == self._request:
                self._loading = False
                self._show(*result)

        self.controller.run(load, done)

    def _show(self, total: int, batch: list[Memory]) -> None:
        self.summary.setText(f"{total:,} memories")
        self.delete_button.setEnabled(total > 0)
        if not total:
            self.list.content.addWidget(label("No memories match these filters.", "muted"))
            return
        shown = set(self._ids)
        for memory in batch[:PAGE_SIZE]:
            if memory.id in shown:
                continue  # new captures shift the offsets
            when = datetime.fromtimestamp(memory.captured_at)
            group = (when.strftime("%A, %d %B %Y"), when.hour)
            if self._last_group is None or group[0] != self._last_group[0]:
                self.list.content.addWidget(label(group[0], "section"))
            if group != self._last_group:
                self.list.content.addWidget(
                    label(f"{group[1]:02d}:00 – {group[1]:02d}:59", "muted")
                )
            self._last_group = group
            self._ids.append(memory.id)
            card = MemoryCard(self.controller, memory)
            card.opened.connect(self._open)
            self.list.content.addWidget(card)
        self._offset += PAGE_SIZE
        if len(batch) > PAGE_SIZE:
            self._more = QPushButton("Load more")
            self._more.clicked.connect(self._load_page)
            self.list.content.addWidget(self._more)

    def _scrolled(self, value: int) -> None:
        bar = self.list.verticalScrollBar()
        if self._more is not None and bar.maximum() and value >= bar.maximum() - 80:
            self._load_page()

    def _open(self, memory_id: int) -> None:
        before = self.controller.app.library.revision
        ScreenshotViewer(self.controller, self._ids, memory_id, self.window()).exec()
        if self.controller.app.library.revision != before:
            self.reload()

    def _delete_period(self) -> None:
        filters = self.filters.value()
        db = self.controller.app.library.db
        count = db.count_memories(filters)
        if not count:
            return
        scope = "ALL memories" if filters.is_empty else f"the {count:,} memories matching the filters"
        pinned = db.count_memories(replace(filters, pinned=True))
        note = f" This includes {pinned:,} pinned." if pinned else ""
        answer = QMessageBox.warning(
            self,
            "Delete memories",
            f"Permanently delete {scope} ({count:,} in total)?{note} This cannot be undone.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        self.delete_button.setEnabled(False)
        self.summary.setText("Deleting…")
        self.controller.delete_matching(filters, lambda deleted: self.reload())
