"""Home page: recording status, search entry point and recent memories."""

from __future__ import annotations

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QGridLayout, QHBoxLayout, QLineEdit, QPushButton

from services.capture_service import CaptureStatus, RecordingState
from ui.controller import Controller
from ui.screenshot_viewer import ScreenshotViewer
from ui.widgets import Card, MemoryCard, Page, ScrollBody, StatCard, format_bytes, label

RECENT_COUNT = 8

STATE_TEXT = {
    RecordingState.RECORDING: ("● Recording", "Pause recording"),
    RecordingState.PAUSED: ("❚❚ Paused", "Resume recording"),
    RecordingState.STOPPED: ("■ Not recording", "Start recording"),
}


class HomePage(Page):
    search_requested = Signal(str)

    def __init__(self, controller: Controller) -> None:
        super().__init__("Home", "A private, searchable memory of your allowed applications.")
        self.controller = controller

        status_card = Card()
        row = QHBoxLayout()
        column = QHBoxLayout()
        self.state = label("", "section")
        self.detail = label("", "muted")
        column.addWidget(self.state)
        column.addWidget(self.detail)
        row.addLayout(column)
        row.addStretch()
        self.toggle = QPushButton()
        self.toggle.setObjectName("primary")
        self.toggle.clicked.connect(lambda: controller.toggle_recording(self.window()))
        self.stop = QPushButton("Stop")
        self.stop.clicked.connect(lambda: controller.stop_recording())
        row.addWidget(self.toggle)
        row.addWidget(self.stop)
        status_card.body.addLayout(row)
        self.layout_.addWidget(status_card)

        search_row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setObjectName("search")
        self.query.setPlaceholderText(
            "Search your memory, e.g. “python error yesterday” or “train_test_split”"
        )
        self.query.returnPressed.connect(self._search)
        search_button = QPushButton("Search")
        search_button.clicked.connect(self._search)
        search_row.addWidget(self.query, 1)
        search_row.addWidget(search_button)
        self.layout_.addLayout(search_row)

        grid = QGridLayout()
        grid.setSpacing(12)
        self.memories = StatCard("Memories stored")
        self.storage = StatCard("Storage used")
        self.duplicates = StatCard("Duplicate screenshots eliminated")
        for column_index, card in enumerate((self.memories, self.storage, self.duplicates)):
            grid.addWidget(card, 0, column_index)
        self.layout_.addLayout(grid)

        self.layout_.addWidget(label("Recent memories", "section"))
        self.recent = ScrollBody()
        self.layout_.addWidget(self.recent, 1)

        controller.status_changed.connect(self.show_status)
        self.show_status(controller.status)

    def show_status(self, status: CaptureStatus) -> None:
        state_text, action = STATE_TEXT[status.state]
        self.state.setText(state_text)
        self.toggle.setText(action)
        self.stop.setEnabled(status.state is not RecordingState.STOPPED)
        if status.detail:
            detail = f"Waiting: {status.detail}"
        elif status.state is RecordingState.RECORDING:
            apps = ", ".join(self.controller.app.settings.current.allowed_apps.values())
            detail = f"Capturing the active window of: {apps or 'no applications'}"
        else:
            detail = "Nothing is being captured."
        self.detail.setText(detail)

    def _search(self) -> None:
        if text := self.query.text().strip():
            self.search_requested.emit(text)

    def refresh(self) -> None:
        library = self.controller.app.library
        db = library.db
        total = db.count_memories()
        pending = db.pending_count()
        self.memories.set(f"{total:,}", f"{pending} waiting for text recognition" if pending else "")
        limit = self.controller.app.settings.current.max_storage_mb
        self.storage.set(
            format_bytes(library.storage_bytes()),
            f"Limit {format_bytes(limit * 1024 * 1024)}" if limit else "No limit",
        )
        totals = db.stat_totals()
        share = totals["duplicates"] / totals["captured"] if totals["captured"] else 0
        self.duplicates.set(
            f"{totals['duplicates']:,}",
            f"{share:.0%} of {totals['captured']:,} captures" if totals["captured"] else "",
        )
        recent = db.list_memories(limit=RECENT_COUNT)
        self.recent.clear()
        if not recent:
            self.recent.content.addWidget(
                label(
                    "No memories yet. Start recording, then use Chrome or VS Code.",
                    "muted",
                )
            )
        ids = [memory.id for memory in recent]
        for memory in recent:
            card = MemoryCard(self.controller, memory)
            card.opened.connect(lambda i, ids=ids: self._open(ids, i))
            self.recent.content.addWidget(card)

    def _open(self, ids: list[int], memory_id: int) -> None:
        ScreenshotViewer(self.controller, ids, memory_id, self.window()).exec()
        self.refresh()
