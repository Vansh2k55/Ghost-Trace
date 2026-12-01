"""Natural-language and exact-text search."""

from __future__ import annotations

from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QPushButton

from search.hybrid_search import SearchMode, SearchResponse
from ui.controller import Controller
from ui.filters import FilterBar
from ui.screenshot_viewer import ScreenshotViewer
from ui.widgets import MemoryCard, Page, ScrollBody, label

RESULT_LIMIT = 30


class SearchPage(Page):
    def __init__(self, controller: Controller) -> None:
        super().__init__(
            "Search",
            "Describe what you saw, or type an exact name or error message. "
            "Put quotes around exact phrases.",
        )
        self.controller = controller
        self._request = 0  # identifies the newest search, so stale replies are ignored
        self._shown: SearchResponse | None = None  # results currently on screen

        row = QHBoxLayout()
        self.query = QLineEdit()
        self.query.setObjectName("search")
        self.query.setPlaceholderText("e.g. “SQL query last week” or “random forest”")
        self.query.setClearButtonEnabled(True)
        self.query.returnPressed.connect(self.run_search)
        button = QPushButton("Search")
        button.setObjectName("primary")
        button.clicked.connect(self.run_search)
        row.addWidget(self.query, 1)
        row.addWidget(button)
        self.layout_.addLayout(row)

        self.filters = FilterBar()
        self.filters.changed.connect(self._filters_changed)
        self.layout_.addWidget(self.filters)

        self.status = label("", "muted", wrap=True)
        self.layout_.addWidget(self.status)
        self.results = ScrollBody()
        self.layout_.addWidget(self.results, 1)
        self._show_message("Type a query and press Enter.")

    def search_for(self, text: str) -> None:
        self.query.setText(text)
        self.run_search()

    def _filters_changed(self) -> None:
        if self.query.text().strip():
            self.run_search()

    def run_search(self) -> None:
        text = self.query.text().strip()
        self._request += 1
        request = self._request
        if not text:
            self.status.setText("")
            self._show_message("Type a query and press Enter.")
            return
        filters = self.filters.value()
        engine = self.controller.app.search
        self.status.setText("Searching…")
        self._show_message("Searching your memories…")

        def done(response: SearchResponse) -> None:
            if request == self._request:
                self._show_results(response)

        def failed(message: str) -> None:
            if request == self._request:
                self.status.setText("")
                self._show_message(f"The search failed: {message}")

        self.controller.run(
            lambda: engine.search(text, filters, limit=RESULT_LIMIT, mode=SearchMode.HYBRID),
            done,
            failed,
        )

    def redraw(self) -> None:
        """Rebuild visible results, whose highlight colour is part of their text."""
        if self._shown is not None:
            self._show_results(self._shown)

    def _show_message(self, message: str) -> None:
        self._shown = None
        self.results.clear()
        self.results.content.addWidget(label(message, "muted", wrap=True))

    def _show_results(self, response: SearchResponse) -> None:
        parts = [f"{len(response.results)} result(s) in {response.latency_ms:.0f} ms"]
        if response.date_label:
            parts.append(f"date filter from your query: “{response.date_label}”")
        if response.warning:
            parts.append(response.warning)
        parts.append("Score orders results; it is not a probability.")
        self.status.setText("  ·  ".join(parts))
        if not response.results:
            self._show_message(
                "Nothing matched. Try fewer words, a different date range, or all applications. "
                "Very recent screenshots may still be waiting for text recognition."
            )
            return
        self.results.clear()
        self._shown = response
        ids = [result.memory.id for result in response.results]
        for position, result in enumerate(response.results, start=1):
            footer = f"#{position}  ·  Score {result.score:.4f}"
            if result.matched_by:
                footer += f"  ·  Matched by {result.matched_by}"
            if result.similar_count:
                footer += f"  ·  {result.similar_count} similar hidden"
            card = MemoryCard(
                self.controller, result.memory, result.snippet, response.terms, footer
            )
            card.opened.connect(
                lambda i, ids=ids, terms=response.terms: self._open(ids, i, terms)
            )
            self.results.content.addWidget(card)

    def _open(self, ids: list[int], memory_id: int, terms: list[str]) -> None:
        before = self.controller.app.library.revision
        ScreenshotViewer(self.controller, ids, memory_id, self.window(), terms=terms).exec()
        if self.controller.app.library.revision != before:
            self.run_search()

    def refresh(self) -> None:
        self.filters.set_apps([name for name, _ in self.controller.app.library.db.app_counts()])
