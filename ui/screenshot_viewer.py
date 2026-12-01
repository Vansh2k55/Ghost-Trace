"""Enlarged screenshot with its extracted text."""

from __future__ import annotations

import html
from typing import Sequence

from PySide6.QtCore import QRectF, Qt, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QGuiApplication,
    QKeySequence,
    QPainter,
    QPen,
    QPixmap,
    QShortcut,
)
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.ocr_engine import Box
from core.pipeline import decode_boxes
from storage.database import Memory, MemoryFilter
from ui import styles
from ui.controller import Controller
from ui.widgets import format_bytes, format_time, label, to_qimage

ZOOM_STEPS = (0.25, 0.5, 0.75, 1.0, 1.5, 2.0, 3.0)
AROUND_MINUTES = 10
AROUND_LIMIT = 200


def matching_boxes(memory: Memory, terms: Sequence[str]) -> list[Box]:
    """Positions of the text lines containing any of the lower-case ``terms``."""
    boxes = decode_boxes(memory.ocr_boxes)
    lines = memory.ocr_text.split("\n")
    if len(boxes) != len(lines):
        return []
    return [
        box for box, line in zip(boxes, lines) if any(term in line.lower() for term in terms)
    ]


class ScreenshotViewer(QDialog):
    def __init__(
        self,
        controller: Controller,
        memory_ids: Sequence[int],
        current: int,
        parent: QWidget | None = None,
        *,
        terms: Sequence[str] = (),
    ) -> None:
        """``terms`` are search words whose lines are marked on the screenshot."""
        super().__init__(parent)
        self.terms = [term.lower() for term in terms]
        self._pinned = False
        self._url = ""
        self._around = False  # showing the moments around one memory
        self.controller = controller
        self.ids = list(memory_ids)
        self.index = self.ids.index(current)
        self._pixmap = QPixmap()
        self._zoom: float | None = None  # None means fit to window
        self.setWindowTitle("GhostTrace – Memory")
        screen = (parent or self).screen().availableGeometry()
        self.resize(int(screen.width() * 0.82), int(screen.height() * 0.82))

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        self.title = label("", "section")
        self.meta = label("", "muted")
        layout.addWidget(self.title)
        layout.addWidget(self.meta)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        self.image = QLabel()
        self.image.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.scroll = QScrollArea()
        self.scroll.setWidget(self.image)
        self.scroll.setWidgetResizable(True)
        splitter.addWidget(self.scroll)
        self.text = QPlainTextEdit()
        self.text.setReadOnly(True)
        self.text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        splitter.addWidget(self.text)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([int(self.width() * 0.7), int(self.width() * 0.3)])
        layout.addWidget(splitter, 1)

        buttons = QHBoxLayout()
        self.previous = self._button("◀ Previous", lambda: self._move(-1), buttons)
        self.next = self._button("Next ▶", lambda: self._move(1), buttons)
        buttons.addSpacing(12)
        self._button("Zoom out", lambda: self._step_zoom(-1), buttons)
        self._button("Fit", lambda: self._set_zoom(None), buttons)
        self._button("Zoom in", lambda: self._step_zoom(1), buttons)
        buttons.addSpacing(12)
        self.around = self._button("Moments around this", self._show_around, buttons)
        self.around.setToolTip(
            f"Browse everything captured within {AROUND_MINUTES} minutes of this moment."
        )
        buttons.addStretch()
        self.pin = self._button("Pin", self._toggle_pin, buttons)
        self.pin.setToolTip("Pinned memories are never deleted or shrunk automatically.")
        self.link = self._button("Open link", self._open_link, buttons)
        self.copy = self._button("Copy text", self._copy, buttons)
        self.remove = self._button("Delete memory", self._delete, buttons)
        self.remove.setObjectName("danger")
        self._button("Close", self.accept, buttons)
        layout.addLayout(buttons)

        QShortcut(QKeySequence(Qt.Key.Key_Left), self, lambda: self._move(-1))
        QShortcut(QKeySequence(Qt.Key.Key_Right), self, lambda: self._move(1))
        self._load()

    def _button(self, text: str, action, row: QHBoxLayout) -> QPushButton:
        button = QPushButton(text)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: action())
        row.addWidget(button)
        return button

    def _move(self, delta: int) -> None:
        target = self.index + delta
        if 0 <= target < len(self.ids):
            self.index = target
            self._load()

    def _load(self) -> None:
        library = self.controller.app.library
        memory = library.db.get_memory(self.ids[self.index])
        self.previous.setEnabled(self.index > 0)
        self.next.setEnabled(self.index < len(self.ids) - 1)
        self.copy.setText("Copy text")
        self._pixmap = QPixmap()
        if memory is None:
            self.title.setText("This memory has been deleted")
            self.meta.setText("")
            self.text.clear()
            self.image.clear()
            self.remove.setEnabled(False)
            self.copy.setEnabled(False)
            self.pin.setEnabled(False)
            self.around.setEnabled(False)
            self.link.setVisible(False)
            return
        self.remove.setEnabled(True)
        self.around.setEnabled(True)
        self._show_pin(bool(memory.pinned))
        self._url = memory.url if memory.url.startswith(("http://", "https://")) else ""
        self.link.setVisible(bool(self._url))
        self.link.setToolTip(html.escape(self._url))
        self.title.setText(memory.window_title or "(untitled window)")
        details = [
            memory.app_name,
            format_time(memory.captured_at),
            f"{memory.width}×{memory.height}",
            format_bytes(memory.image_bytes),
        ]
        if memory.redactions:
            details.append(f"{memory.redactions} line(s) redacted")
        if memory.compressed:
            details.append("shrunk to save space")
        if self._around:
            details.append(f"{self.index + 1} of {len(self.ids)} nearby moments, oldest first")
        self.meta.setText("  ·  ".join(details))
        pending = memory.status == "pending"
        self.text.setPlainText("" if pending else memory.ocr_text)
        self.text.setPlaceholderText(
            "Waiting for text recognition…" if pending else "No text found"
        )
        self.copy.setEnabled(bool(memory.ocr_text))
        self.image.setText("Loading…")
        wanted = memory.id

        def loaded(result) -> None:
            if self.ids[self.index] == wanted:
                self._pixmap = QPixmap.fromImage(result)
                self._mark_matches(memory)
                self._render()

        self.controller.run(
            lambda: to_qimage(library.screenshots.load(memory.image_path)),
            loaded,
            lambda message: self.image.setText("The screenshot file could not be read."),
        )

    def _mark_matches(self, memory: Memory) -> None:
        """Outline the text lines that contain a search word."""
        boxes = matching_boxes(memory, self.terms)
        if not boxes:
            return
        # Positions refer to the captured size; a shrunk screenshot is smaller.
        scale = self._pixmap.width() / memory.width
        painter = QPainter(self._pixmap)
        fill = QColor(styles.ACCENT)
        fill.setAlpha(55)
        painter.setBrush(fill)
        painter.setPen(QPen(QColor(styles.ACCENT), max(2, round(2 * scale))))
        for left, top, right, bottom in boxes:
            area = QRectF(
                left * scale - 3, top * scale - 2,
                (right - left) * scale + 6, (bottom - top) * scale + 4,
            )
            painter.drawRoundedRect(area, 3, 3)
        painter.end()

    def _show_pin(self, pinned: bool) -> None:
        self._pinned = pinned
        self.pin.setEnabled(True)
        self.pin.setText("★ Unpin" if pinned else "☆ Pin")

    def _toggle_pin(self) -> None:
        wanted, target = self.ids[self.index], not self._pinned
        self.pin.setEnabled(False)

        def done(changed: bool) -> None:
            if self.ids[self.index] == wanted:
                self._show_pin(target if changed else self._pinned)

        self.controller.set_pinned(wanted, target, done)

    def _open_link(self) -> None:
        if self._url:
            QDesktopServices.openUrl(QUrl(self._url))

    def _show_around(self) -> None:
        """Switch to the memories captured shortly before and after this one."""
        db = self.controller.app.library.db
        current = db.get_memory(self.ids[self.index])
        if current is None:
            return
        span = AROUND_MINUTES * 60
        nearby = db.list_memories(
            MemoryFilter(start=current.captured_at - span, end=current.captured_at + span),
            AROUND_LIMIT,
        )
        self.ids = [memory.id for memory in reversed(nearby)]
        if current.id not in self.ids:
            self.ids.append(current.id)
        self.index = self.ids.index(current.id)
        self._around = True
        self._load()

    def _render(self) -> None:
        if self._pixmap.isNull():
            return
        ratio = self.devicePixelRatioF()
        if self._zoom is None:
            available = self.scroll.viewport().size() * ratio
            size = self._pixmap.size()
            if size.width() > available.width() or size.height() > available.height():
                size.scale(available, Qt.AspectRatioMode.KeepAspectRatio)
        else:
            size = self._pixmap.size() * self._zoom
        shown = self._pixmap.scaled(
            size,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        shown.setDevicePixelRatio(ratio)
        # With resizing off, a zoomed image gets scroll bars.
        self.scroll.setWidgetResizable(self._zoom is None)
        self.image.setPixmap(shown)
        if self._zoom is not None:
            self.image.adjustSize()

    def _set_zoom(self, zoom: float | None) -> None:
        self._zoom = zoom
        self._render()

    def _step_zoom(self, direction: int) -> None:
        if self._pixmap.isNull():
            return
        current = self._zoom
        if current is None:
            shown = self.image.pixmap().width()
            current = shown / self._pixmap.width()
        options = [z for z in ZOOM_STEPS if (z - current) * direction > 0.01]
        if options:
            self._set_zoom(min(options) if direction > 0 else max(options))

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        if self._zoom is None:
            self._render()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._render()

    def _copy(self) -> None:
        cursor = self.text.textCursor()
        selected = cursor.selectedText().replace(" ", "\n")
        QGuiApplication.clipboard().setText(selected or self.text.toPlainText())
        self.copy.setText("Copied")

    def _delete(self) -> None:
        answer = QMessageBox.question(
            self,
            "Delete memory",
            "Permanently delete this screenshot and its text?",
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        doomed = self.ids[self.index]
        self.remove.setEnabled(False)

        def deleted(count: int) -> None:
            self.ids.remove(doomed)
            if not self.ids:
                self.accept()
                return
            self.index = min(self.index, len(self.ids) - 1)
            self._load()

        self.controller.delete([doomed], deleted)
