"""Reusable widgets shared by the pages."""

from __future__ import annotations

import html
import re
from collections import OrderedDict
from datetime import datetime, timedelta

from PIL import Image
from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from storage.database import Memory
from ui import styles
from ui.controller import Controller

THUMBNAIL = QSize(224, 126)
_CACHE_LIMIT = 300
_cache: OrderedDict[str, QImage] = OrderedDict()


def to_qimage(image: Image.Image) -> QImage:
    data = image.convert("RGBA").tobytes("raw", "RGBA")
    # copy() detaches from the temporary Python buffer.
    return QImage(
        data, image.width, image.height, image.width * 4, QImage.Format.Format_RGBA8888
    ).copy()


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setTextFormat(Qt.TextFormat.PlainText)  # captured text is never markup
    if name:
        widget.setObjectName(name)
    widget.setWordWrap(wrap)
    return widget


def format_bytes(size: float) -> str:
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{size:.0f} {unit}" if unit in ("B", "KB") else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def format_time(timestamp: float) -> str:
    when = datetime.fromtimestamp(timestamp)
    today = datetime.now().date()
    if when.date() == today:
        day = "Today"
    elif when.date() == today - timedelta(days=1):
        day = "Yesterday"
    else:
        day = when.strftime("%a %d %b %Y")
    return f"{day}, {when:%H:%M:%S}"


def highlight(text: str, terms: list[str]) -> str:
    """Escape ``text`` for rich-text display and emphasise the search terms."""
    pattern = "|".join(re.escape(t) for t in sorted(terms, key=len, reverse=True) if t)
    pieces = re.split(f"({pattern})", text, flags=re.IGNORECASE) if pattern else [text]
    output = []
    for index, piece in enumerate(pieces):
        escaped = html.escape(piece)
        if index % 2:
            escaped = (
                f'<span style="background:{styles.ACCENT_SOFT};color:{styles.TEXT};'
                f'font-weight:600">{escaped}</span>'
            )
        output.append(escaped)
    return f'<div style="white-space:pre-wrap">{"".join(output)}</div>'


class Card(QFrame):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("card")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(18, 16, 18, 16)
        self.body.setSpacing(8)


class StatCard(Card):
    def __init__(self, title: str) -> None:
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self.body.setSpacing(4)
        self.body.addWidget(label(title, "muted", wrap=True))
        self.value = label("–", "statValue")
        self.body.addWidget(self.value)
        self.note = label("", "muted", wrap=True)
        self.body.addWidget(self.note)
        self.body.addStretch()

    def set(self, value: str, note: str = "") -> None:
        self.value.setText(value)
        self.note.setText(note)
        self.note.setVisible(bool(note))


class Page(QWidget):
    """A titled page. ``refresh`` is called whenever it becomes visible."""

    def __init__(self, title: str, subtitle: str = "") -> None:
        super().__init__()
        self.setObjectName("page")
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground)
        self.layout_ = QVBoxLayout(self)
        self.layout_.setContentsMargins(28, 22, 28, 18)
        self.layout_.setSpacing(14)
        header = QVBoxLayout()
        header.setSpacing(2)
        header.addWidget(label(title, "title"))
        if subtitle:
            header.addWidget(label(subtitle, "muted", wrap=True))
        self.layout_.addLayout(header)

    def refresh(self) -> None:
        """Reload data from the library."""


class ScrollBody(QScrollArea):
    def __init__(self) -> None:
        super().__init__()
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        body.setObjectName("scrollBody")
        self.content = QVBoxLayout(body)
        self.content.setContentsMargins(0, 0, 8, 0)
        self.content.setSpacing(10)
        self.content.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.setWidget(body)

    def clear(self) -> None:
        while item := self.content.takeAt(0):
            if widget := item.widget():
                widget.hide()
                widget.deleteLater()


class Thumbnail(QLabel):
    """Screenshot preview decoded on a background thread."""

    def __init__(self, controller: Controller, memory: Memory) -> None:
        super().__init__()
        self.setFixedSize(THUMBNAIL)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setObjectName("thumbnail")
        key = memory.image_path
        if key in _cache:
            _cache.move_to_end(key)
            self._show(_cache[key])
            return
        self.setText("Loading…")
        screenshots = controller.app.library.screenshots

        def load() -> QImage:
            image = screenshots.load(key)
            image.thumbnail((THUMBNAIL.width() * 2, THUMBNAIL.height() * 2))
            return to_qimage(image)

        def done(image: QImage) -> None:
            _cache[key] = image
            while len(_cache) > _CACHE_LIMIT:
                _cache.popitem(last=False)
            self._show(image)

        controller.run(load, done, lambda message: self.setText("Preview unavailable"))

    def _show(self, image: QImage) -> None:
        ratio = self.devicePixelRatioF()
        pixmap = QPixmap.fromImage(image).scaled(
            THUMBNAIL * ratio,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        pixmap.setDevicePixelRatio(ratio)
        self.setPixmap(pixmap)


def forget_thumbnails() -> None:
    _cache.clear()


class MemoryCard(QFrame):
    """One memory: preview, context and a text excerpt. Click or Enter opens it."""

    opened = Signal(int)

    def __init__(
        self,
        controller: Controller,
        memory: Memory,
        snippet: str | None = None,
        terms: list[str] | None = None,
        footer: str = "",
    ) -> None:
        super().__init__()
        self.setObjectName("memoryCard")
        self.memory_id = memory.id
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(14)
        row.addWidget(Thumbnail(controller, memory), alignment=Qt.AlignmentFlag.AlignTop)

        column = QVBoxLayout()
        column.setSpacing(4)
        title = label(memory.window_title or "(untitled window)", "section")
        title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        title.setToolTip(html.escape(memory.window_title))
        column.addWidget(title)
        meta = f"{memory.app_name}  ·  {format_time(memory.captured_at)}"
        if memory.pinned:
            meta += "  ·  ★ Pinned"
        column.addWidget(label(meta, "muted"))

        if snippet is None:
            if memory.status == "pending":
                snippet = "Waiting for text recognition…"
            else:
                lines = [line for line in memory.ocr_text.split("\n") if line.strip()]
                snippet = "\n".join(line[:140] for line in lines[:3]) or "No text found"
        excerpt = QLabel(highlight(snippet, terms or []))
        excerpt.setTextFormat(Qt.TextFormat.RichText)
        excerpt.setStyleSheet('font-family:"Cascadia Mono",Consolas; font-size:12px;')
        excerpt.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        column.addWidget(excerpt)
        if footer:
            column.addWidget(label(footer, "muted"))
        column.addStretch()
        row.addLayout(column, 1)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(
            event.position().toPoint()
        ):
            self.opened.emit(self.memory_id)

    def keyPressEvent(self, event) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.opened.emit(self.memory_id)
        else:
            super().keyPressEvent(event)


class BarList(QWidget):
    """Horizontal bars with direct labels (one series, so no legend)."""

    ROW = 30

    def __init__(self) -> None:
        super().__init__()
        self._rows: list[tuple[str, int]] = []
        self.setMouseTracking(True)

    def set_rows(self, rows: list[tuple[str, int]]) -> None:
        self._rows = rows
        self.setFixedHeight(max(len(rows), 1) * self.ROW)
        self.update()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._rows:
            painter.setPen(QColor(styles.TEXT_MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter, "No memories yet")
            return
        peak = max(count for _, count in self._rows) or 1
        name_width, value_width = 180, 70
        span = max(self.width() - name_width - value_width, 20)
        for index, (name, count) in enumerate(self._rows):
            top = index * self.ROW
            painter.setPen(QColor(styles.TEXT_MUTED))
            elided = painter.fontMetrics().elidedText(
                name, Qt.TextElideMode.ElideRight, name_width - 10
            )
            painter.drawText(
                QRectF(0, top, name_width, self.ROW), Qt.AlignmentFlag.AlignVCenter, elided
            )
            width = max(span * count / peak, 3)
            _bar(painter, QRectF(name_width, top + 8, width, 14), styles.SERIES_PRIMARY, "right")
            painter.setPen(QColor(styles.TEXT))
            painter.drawText(
                QRectF(name_width + width + 8, top, value_width, self.ROW),
                Qt.AlignmentFlag.AlignVCenter,
                f"{count:,}",
            )

    def mouseMoveEvent(self, event) -> None:
        index = int(event.position().y() // self.ROW)
        if 0 <= index < len(self._rows):
            name, count = self._rows[index]
            QToolTip.showText(event.globalPosition().toPoint(), f"{name}: {count:,}", self)


class DailyChart(QWidget):
    """Retained and duplicate captures per day as grouped bars."""

    MARGIN_LEFT, MARGIN_BOTTOM, MARGIN_TOP = 44, 22, 8

    def __init__(self) -> None:
        super().__init__()
        self._days: list[dict] = []
        self.setMinimumHeight(190)
        self.setMouseTracking(True)

    def set_days(self, days: list[dict]) -> None:
        self._days = days
        self.update()

    def _slot(self) -> float:
        return (self.width() - self.MARGIN_LEFT) / max(len(self._days), 7)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if not self._days:
            painter.setPen(QColor(styles.TEXT_MUTED))
            painter.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "No recording activity yet")
            return
        peak = max(max(d["stored"], d["duplicates"]) for d in self._days) or 1
        step = max(1, -(-peak // 4))
        top_value = step * 4
        base = self.height() - self.MARGIN_BOTTOM
        height = base - self.MARGIN_TOP
        for tick in range(5):
            y = base - height * tick / 4
            painter.setPen(QColor(styles.BORDER))
            painter.drawLine(self.MARGIN_LEFT, int(y), self.width(), int(y))
            painter.setPen(QColor(styles.TEXT_MUTED))
            painter.drawText(
                QRectF(0, y - 8, self.MARGIN_LEFT - 8, 16),
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                f"{step * tick:,}",
            )
        slot = self._slot()
        width = max(min((slot - 10) / 2, 16), 3)
        for index, day in enumerate(self._days):
            centre = self.MARGIN_LEFT + slot * (index + 0.5)
            for offset, key, colour in (
                (-width - 1, "stored", styles.SERIES_PRIMARY),
                (1, "duplicates", styles.SERIES_SECONDARY),
            ):
                if day[key] > 0:
                    size = max(height * day[key] / top_value, 2)
                    _bar(painter, QRectF(centre + offset, base - size, width, size), colour, "top")
            if slot >= 46 or index % 2 == 0:
                painter.setPen(QColor(styles.TEXT_MUTED))
                text = datetime.fromisoformat(day["day"]).strftime("%d %b")
                painter.drawText(
                    QRectF(centre - 30, base + 4, 60, 16), Qt.AlignmentFlag.AlignCenter, text
                )

    def mouseMoveEvent(self, event) -> None:
        index = int((event.position().x() - self.MARGIN_LEFT) // self._slot())
        if 0 <= index < len(self._days):
            day = self._days[index]
            QToolTip.showText(
                event.globalPosition().toPoint(),
                f"{day['day']}\nCaptured: {day['captured']:,}\nRetained: {day['stored']:,}"
                f"\nDuplicates: {day['duplicates']:,}",
                self,
            )
        else:
            QToolTip.hideText()


def _bar(painter: QPainter, rect: QRectF, colour: str, rounded_end: str) -> None:
    """A bar rounded at its data end and square at the baseline."""
    radius = min(4.0, rect.width() / 2, rect.height() / 2)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    path.addRoundedRect(rect, radius, radius)
    if rounded_end == "top":
        path.addRect(QRectF(rect.left(), rect.bottom() - radius, rect.width(), radius))
    else:
        path.addRect(QRectF(rect.left(), rect.top(), radius, rect.height()))
    painter.fillPath(path.simplified(), QColor(colour))
