"""Painted widgets: the live status strip and the results dashboard.

They only draw what they are given; the window decides what that is. A status is
always shown by an icon and a word as well as by its colour.
"""

from __future__ import annotations

import ctypes
import functools
import math
import sys
import time
from dataclasses import dataclass

from PyQt6.QtCore import QEvent, QPointF, QRectF, QSize, Qt, QTimer
from PyQt6.QtGui import QColor, QFont, QFontMetricsF, QLinearGradient, QPainter, QPainterPath, QPen
from PyQt6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QScrollArea,
    QSizePolicy,
    QStackedLayout,
    QToolTip,
    QVBoxLayout,
    QWidget,
)

from doc2md.gui import theme

# Fixed order and wording wherever statuses are listed.
FINISHED = ("success", "warning", "error")
ICONS = {"success": "check", "warning": "alert", "error": "cross", "converting": "convert", "queued": "clock"}
GAP = 2.0  # surface between two touching marks


@dataclass
class FileSlot:
    """One file in the strip. *fraction* is None while its progress is unknown."""

    name: str
    status: str = "queued"
    fraction: float | None = None
    seconds: float | None = None


@dataclass(frozen=True)
class ResultRow:
    """One finished file in the dashboard."""

    name: str
    status: str
    seconds: float = 0.0
    tokens: int = 0
    tables: int = 0
    ocr_read: int = 0
    ocr_empty: int = 0
    ocr_failed: int = 0
    review_lines: int = 0


def motion_allowed() -> bool:
    """False when Windows is set to show no animations."""
    if sys.platform != "win32":
        return True
    enabled = ctypes.c_int(1)
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)  # SPI_GETCLIENTAREAANIMATION
    return bool(enabled.value)


def format_seconds(seconds: float) -> str:
    if 0 < seconds < 0.1:
        return "< 0.1 s"
    if seconds < 59.95:
        return f"{seconds:.1f} s"
    minutes, rest = divmod(round(seconds), 60)
    if minutes < 60:
        return f"{minutes} m {rest:02d} s"
    return f"{minutes // 60} h {minutes % 60:02d} m"


def _color(status: str) -> QColor:
    return QColor(theme.STATUS_COLORS[status])


@functools.lru_cache(maxsize=None)
def _icon(name: str, color: str):
    return theme.make_icon(name, color=color, size=16)


def _draw_icon(painter: QPainter, status: str, x: float, y: float, size: int, color: str | None = None) -> None:
    icon = _icon(ICONS[status], color or theme.STATUS_COLORS[status])
    icon.paint(painter, round(x), round(y), size, size)


def _font(widget: QWidget, pixels: int, *, bold: bool = False) -> QFont:
    font = QFont(widget.font())
    font.setPixelSize(pixels)
    font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
    return font


def _painter(widget: QWidget) -> QPainter:
    painter = QPainter(widget)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    return painter


class StatusStrip(QWidget):
    """Ring with the overall percentage, the current file, one segment per file."""

    HEIGHT = 80
    PAD = 11.0
    MIN_SEGMENT = 3.0

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(self.HEIGHT)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._slots: list[FileSlot] = []
        self._batch: list[int] = []
        self._running = False
        self._shown = 0.0  # what the ring draws; eases towards percent()
        self.current = ("", "")
        self.title = "Ready"
        self.detail = "Add files, then press Convert"
        self._timer = QTimer(self)
        self._timer.setInterval(33)
        self._timer.timeout.connect(self._tick)

    # ------------------------------------------------------------------ data

    def set_files(self, slots: list[FileSlot]) -> None:
        self._slots = list(slots)
        if not self._running:
            self._batch = [i for i in self._batch if i < len(self._slots)]
        self._changed()

    def start(self, batch: list[int]) -> None:
        """A conversion of the files at these positions begins."""
        self._batch = list(batch)
        self._running = True
        self._shown = 0.0
        self.current = ("", "")
        self._sync_timer()
        self._changed()

    def set_current(self, name: str, detail: str) -> None:
        self.current = (name, detail)
        self._changed()

    def update_file(
        self, index: int, status: str, *, fraction: float | None = None, seconds: float | None = None
    ) -> None:
        if 0 <= index < len(self._slots):
            slot = self._slots[index]
            slot.status, slot.fraction, slot.seconds = status, fraction, seconds
            self._changed()

    def finish(self, title: str, detail: str) -> None:
        self._running = False
        self.title, self.detail = title, detail
        self._sync_timer()
        self._changed()

    def reset(self) -> None:
        self._batch = []
        self.finish("Ready", "Add files, then press Convert")

    def percent(self) -> int:
        """Of the running or last batch; rounded down, so 100 means finished."""
        return int(self._progress() * 100 + 1e-9)

    def _progress(self) -> float:
        slots = [self._slots[i] for i in self._batch if i < len(self._slots)]
        if not slots:
            return 0.0
        return sum(1.0 if s.status in FINISHED else (s.fraction or 0.0) for s in slots) / len(slots)

    def counts(self) -> dict[str, int]:
        found = {status: sum(s.status == status for s in self._slots) for status in FINISHED}
        return {**found, "queued": sum(s.status == "queued" for s in self._slots)}

    def _changed(self) -> None:
        if not self._timer.isActive():
            self._shown = self._progress()
        name, detail = self.current
        heading = " ".join(part for part in (name, detail) if part) if self._running else self.title
        counts = ", ".join(f"{n} {status}" for status, n in self.counts().items())
        self.setAccessibleName(f"{heading}, {self.percent()}%, {counts}")
        self.update()

    # ------------------------------------------------------------- animation

    def is_animating(self) -> bool:
        return self._timer.isActive()

    def _sync_timer(self) -> None:
        if self._running and self.isVisible() and motion_allowed():
            self._timer.start()
        else:
            self._timer.stop()

    def _tick(self) -> None:
        self._shown += (self._progress() - self._shown) * 0.18
        self.update()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event) -> None:  # noqa: N802 - Qt naming
        super().hideEvent(event)
        self._timer.stop()

    # -------------------------------------------------------------- geometry

    def _content(self) -> QRectF:
        ring = self.HEIGHT - 2 * self.PAD
        left = self.PAD + ring + 16
        return QRectF(left, self.PAD, max(0.0, self.width() - left - self.PAD), ring)

    def _bar(self) -> QRectF:
        area = self._content()
        return QRectF(area.left(), area.bottom() - 16, area.width(), 16)

    def segment_rects(self) -> list[QRectF]:
        """One rectangle per file, or none when they would be too thin to see."""
        bar, count = self._bar(), len(self._slots)
        if not count:
            return []
        width = (bar.width() - GAP * (count - 1)) / count
        if width < self.MIN_SEGMENT:
            return []
        return [QRectF(bar.left() + i * (width + GAP), bar.top(), width, bar.height()) for i in range(count)]

    def slot_at(self, pos: QPointF) -> FileSlot | None:
        for rect, slot in zip(self.segment_rects(), self._slots):
            if rect.adjusted(-GAP / 2, -6, GAP / 2, 6).contains(pos):
                return slot
        return None

    def tooltip_at(self, pos: QPointF) -> str:
        slot = self.slot_at(pos)
        if slot is None:
            return ""
        parts = [slot.status.capitalize()]
        if slot.seconds is not None:
            parts.append(format_seconds(slot.seconds))
        elif slot.fraction is not None:
            parts.append(f"{int(slot.fraction * 100)}%")
        return f"{slot.name}\n{' · '.join(parts)}"

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            QToolTip.showText(event.globalPos(), self.tooltip_at(QPointF(event.pos())), self)
            return True
        return super().event(event)

    # -------------------------------------------------------------- painting

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        painter = _painter(self)
        painter.setPen(QPen(QColor(theme.BORDER), 1))
        painter.setBrush(QColor(theme.SURFACE))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)
        painter.setPen(Qt.PenStyle.NoPen)
        self._paint_ring(painter)
        counts_left = self._paint_counts(painter)
        self._paint_text(painter, counts_left)
        self._paint_segments(painter)
        painter.end()

    def _ring_color(self) -> QColor:
        counts = self.counts()
        if self._running or self.percent() < 100:
            return QColor(theme.ACCENT)
        return _color("error" if counts["error"] else "warning" if counts["warning"] else "success")

    def _paint_ring(self, painter: QPainter) -> None:
        size = self.HEIGHT - 2 * self.PAD
        ring = QRectF(self.PAD, self.PAD, size, size).adjusted(3, 3, -3, -3)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(theme.BORDER), 6))
        painter.drawEllipse(ring)
        if self._shown > 0:
            painter.setPen(QPen(self._ring_color(), 6, cap=Qt.PenCapStyle.RoundCap))
            painter.drawArc(ring, 90 * 16, -round(self._shown * 360 * 16))
        painter.setPen(QColor(theme.TEXT))
        painter.setFont(_font(self, 15, bold=True))
        painter.drawText(ring, Qt.AlignmentFlag.AlignCenter, f"{self.percent()}%")
        painter.setPen(Qt.PenStyle.NoPen)

    def _paint_counts(self, painter: QPainter) -> float:
        """Icon and number per status, right-aligned; returns where they start."""
        area = self._content()
        font = _font(self, 12, bold=True)
        metrics = QFontMetricsF(font)
        painter.setFont(font)
        words = {"success": "OK", "warning": "Warning", "error": "Error", "queued": "Queue"}
        with_words = area.width() > 560
        x = area.right()
        for status, count in reversed(self.counts().items()):
            text = f"{words[status]} {count}" if with_words else str(count)
            x -= metrics.horizontalAdvance(text)
            if x - 18 < area.left() + 40:
                break
            painter.setPen(QColor(theme.TEXT if count else theme.TEXT_MUTED))
            painter.drawText(QPointF(x, area.top() + 13), text)
            painter.setPen(Qt.PenStyle.NoPen)
            _draw_icon(painter, status, x - 18, area.top() + 2, 14)
            x -= 18 + 14
        return x

    def _paint_text(self, painter: QPainter, right: float) -> None:
        area = self._content()
        name, detail = self.current if self._running else (self.title, self.detail)
        font = _font(self, 14, bold=True)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        room = right - area.left() - 8
        painter.drawText(QPointF(area.left(), area.top() + 13),
                         QFontMetricsF(font).elidedText(name or "Starting…", Qt.TextElideMode.ElideMiddle, room))
        small = _font(self, 12)
        painter.setFont(small)
        painter.setPen(QColor(theme.TEXT_MUTED))
        metrics = QFontMetricsF(small)
        detail = metrics.elidedText(detail, Qt.TextElideMode.ElideRight, area.width())
        painter.drawText(QPointF(area.left(), area.top() + 33), detail)
        painter.setPen(Qt.PenStyle.NoPen)
        if self._running:
            start = area.left() + (metrics.horizontalAdvance(detail) + 14 if detail else 0)
            self._paint_wave(painter, QRectF(start, area.top() + 18, area.right() - start, 22))

    def _paint_wave(self, painter: QPainter, area: QRectF) -> None:
        if area.width() < 40:
            return
        phase = time.monotonic() * 3.2 if self._timer.isActive() else 0.0
        for amplitude, length, speed, alpha in ((8, 120, 1.0, 230), (6, 78, -0.7, 120), (4, 190, 1.6, 70)):
            path = QPainterPath()
            steps = max(2, int(area.width() / 4))
            for step in range(steps + 1):
                x = area.width() * step / steps
                swell = 0.65 + 0.35 * math.sin(x / 90 + phase * 0.6)
                y = area.center().y() + amplitude * swell * math.sin(x * math.tau / length - phase * speed)
                point = QPointF(area.left() + x, y)
                path.lineTo(point) if step else path.moveTo(point)
            fade = QLinearGradient(area.topLeft(), area.topRight())
            for stop, strength in ((0, 0), (0.12, alpha), (0.88, alpha), (1, 0)):
                color = QColor(theme.ACCENT_HOVER)
                color.setAlpha(strength)
                fade.setColorAt(stop, color)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(fade, 2, cap=Qt.PenCapStyle.RoundCap))
            painter.drawPath(path)
        painter.setPen(Qt.PenStyle.NoPen)

    def _paint_segments(self, painter: QPainter) -> None:
        bar = self._bar()
        rects = self.segment_rects()
        if not rects:
            painter.setBrush(QColor(theme.BORDER))
            painter.drawRoundedRect(bar, 4, 4)
            x = bar.left()
            for status, count in self.counts().items():
                if count and status != "queued":
                    width = bar.width() * count / len(self._slots)
                    painter.setBrush(_color(status))
                    painter.drawRoundedRect(QRectF(x, bar.top(), max(1.0, width - GAP), bar.height()), 4, 4)
                    x += width
            return
        for rect, slot in zip(rects, self._slots):
            radius = min(4.0, rect.width() / 3)
            painter.setBrush(QColor(theme.BORDER))
            painter.drawRoundedRect(rect, radius, radius)
            if slot.status in FINISHED:
                painter.setBrush(_color(slot.status))
                painter.drawRoundedRect(rect, radius, radius)
            elif slot.status == "converting":
                self._paint_converting(painter, rect, slot, radius)
            if rect.width() >= 18:
                # Dark ink on a filled segment, the status colour on an empty one.
                ink = theme.BG if slot.status in FINISHED else theme.TEXT
                _draw_icon(painter, slot.status, rect.center().x() - 6, rect.center().y() - 6, 12, ink)

    def _paint_converting(self, painter: QPainter, rect: QRectF, slot: FileSlot, radius: float) -> None:
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)
        painter.save()
        painter.setClipPath(clip)
        if slot.fraction is not None:
            painter.fillRect(QRectF(rect.left(), rect.top(), rect.width() * slot.fraction, rect.height()),
                             QColor(theme.ACCENT))
        elif self._timer.isActive():  # no page count: a passing light, not an invented percentage
            middle = (time.monotonic() * 0.8 % 1.0) * 1.6 - 0.3
            light = QLinearGradient(rect.topLeft(), rect.topRight())
            for stop in (0.0, 0.25, 0.5, 0.75, 1.0):
                color = QColor(theme.ACCENT)
                color.setAlphaF(max(0.25, 1.0 - abs(stop - middle) * 2.2))
                light.setColorAt(stop, color)
            painter.fillRect(rect, light)
        else:
            color = QColor(theme.ACCENT)
            color.setAlphaF(0.5)
            painter.fillRect(rect, color)
        painter.restore()


class Donut(QWidget):
    """Share of files per outcome, with a legend beside it that names and counts each."""

    LABELS = {"success": "Success", "warning": "Warnings", "error": "Errors"}

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumSize(210, 100)
        self.counts = dict.fromkeys(FINISHED, 0)

    def set_counts(self, counts: dict[str, int]) -> None:
        self.counts = {status: counts.get(status, 0) for status in FINISHED}
        total = sum(self.counts.values())
        self.setToolTip("\n".join(
            f"{self.LABELS[s]}: {n} ({n / total:.0%})" for s, n in self.counts.items() if total))
        self.setAccessibleName(", ".join(f"{self.LABELS[s]} {n}" for s, n in self.counts.items()))
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        painter = _painter(self)
        total = sum(self.counts.values())
        legend, space = 116.0, 14.0
        size = min(self.width() - legend - space, self.height(), 170.0)
        x = (self.width() - size - space - legend) / 2
        ring = QRectF(x, (self.height() - size) / 2, size, size).adjusted(7, 7, -7, -7)
        shown = [(s, n) for s, n in self.counts.items() if n]
        gap = math.degrees(GAP / (ring.width() / 2)) if len(shown) > 1 else 0.0
        start = 90.0
        for status, count in shown:
            sweep = 360 * count / total
            painter.setPen(QPen(_color(status), 12, cap=Qt.PenCapStyle.FlatCap))
            painter.drawArc(ring, round((start - gap / 2) * 16), -round(max(0.8, sweep - gap) * 16))
            start -= sweep
        painter.setPen(QColor(theme.TEXT))
        painter.setFont(_font(self, 22, bold=True))
        painter.drawText(ring.adjusted(0, -8, 0, -8), Qt.AlignmentFlag.AlignCenter, f"{total:,}")
        painter.setPen(QColor(theme.TEXT_MUTED))
        painter.setFont(_font(self, 12))
        painter.drawText(ring.adjusted(0, 24, 0, 24), Qt.AlignmentFlag.AlignCenter, "file" if total == 1 else "files")
        painter.setFont(_font(self, 13))
        left, y = x + size + space, self.height() / 2 - 11 * len(FINISHED)
        for status, count in self.counts.items():
            painter.setPen(Qt.PenStyle.NoPen)
            _draw_icon(painter, status, left, y + 3, 14)
            painter.setPen(QColor(theme.TEXT))
            row = QRectF(left + 20, y, legend - 20, 20)
            painter.drawText(row, Qt.AlignmentFlag.AlignVCenter, self.LABELS[status])
            painter.drawText(row, Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{count:,}")
            y += 22
        painter.end()


class TimeBars(QWidget):
    """Time per file, slowest first; lives in a scroll area."""

    ROW = 26

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.rows: list[ResultRow] = []

    def set_rows(self, rows: list[ResultRow]) -> None:
        self.rows = sorted(rows, key=lambda row: -row.seconds)
        self.setMinimumHeight(self.ROW * len(self.rows))
        slowest = self.rows[0] if self.rows else None
        self.setAccessibleName(
            f"Time per file, slowest {slowest.name} {format_seconds(slowest.seconds)}" if slowest else "Time per file")
        self.update()

    def sizeHint(self) -> QSize:  # noqa: N802 - Qt naming
        return QSize(320, self.ROW * len(self.rows))

    def tooltip_at(self, y: float) -> str:
        index = int(y // self.ROW)
        if not 0 <= index < len(self.rows):
            return ""
        row = self.rows[index]
        return f"{row.name}\n{row.status.capitalize()} · {format_seconds(row.seconds)} · {row.tokens:,} tokens"

    def event(self, event) -> bool:
        if event.type() == QEvent.Type.ToolTip:
            QToolTip.showText(event.globalPos(), self.tooltip_at(event.pos().y()), self)
            return True
        return super().event(event)

    def paintEvent(self, event) -> None:  # noqa: N802 - Qt naming
        if not self.rows:
            return
        painter = _painter(self)
        font = _font(self, 12)
        metrics = QFontMetricsF(font)
        painter.setFont(font)
        names = min(220.0, self.width() * 0.38)
        left = 22 + names + 10
        room = max(10.0, self.width() - left - metrics.horizontalAdvance("00 m 00 s") - 14)
        longest = max(self.rows[0].seconds, 0.001)
        first = event.rect().top() // self.ROW
        for index in range(first, min(len(self.rows), event.rect().bottom() // self.ROW + 1)):
            row, top = self.rows[index], index * self.ROW
            painter.setPen(Qt.PenStyle.NoPen)
            _draw_icon(painter, row.status, 2, top + 6, 14)
            width = max(2.0, room * row.seconds / longest)
            painter.setBrush(QColor(theme.ACCENT))
            painter.drawPath(_bar_path(QRectF(left, top + 7, width, 12)))
            painter.setPen(QColor(theme.TEXT))
            line = QRectF(22, top, names, self.ROW)
            painter.drawText(line, Qt.AlignmentFlag.AlignVCenter,
                             metrics.elidedText(row.name, Qt.TextElideMode.ElideMiddle, names))
            painter.setPen(QColor(theme.TEXT_MUTED))
            painter.drawText(QRectF(left + width + 8, top, 90, self.ROW), Qt.AlignmentFlag.AlignVCenter,
                             format_seconds(row.seconds))
        painter.end()


def _bar_path(rect: QRectF) -> QPainterPath:
    """Square on the baseline, rounded at the end that carries the value."""
    radius = min(4.0, rect.width() / 2)
    path = QPainterPath()
    path.setFillRule(Qt.FillRule.WindingFill)
    path.addRoundedRect(rect, radius, radius)
    path.addRect(QRectF(rect.left(), rect.top(), rect.width() - radius, rect.height()))
    return path


class PagesBar(QWidget):
    """OCR pages read, empty and failed as parts of one thin bar."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setFixedHeight(8)
        self._parts = (0, 0, 0)

    def set_parts(self, read: int, empty: int, failed: int) -> None:
        self._parts = (read, empty, failed)
        self.update()

    def paintEvent(self, _event) -> None:  # noqa: N802 - Qt naming
        painter = _painter(self)
        parts = [(status, n) for status, n in zip(FINISHED, self._parts) if n]
        room = self.width() - GAP * (len(parts) - 1)
        x = 0.0
        for status, count in parts:
            width = room * count / sum(self._parts)
            painter.setBrush(_color(status))
            painter.drawRoundedRect(QRectF(x, 0, width, 8), min(4, width / 2), 4)
            x += width + GAP
        painter.end()


def _scrolled(widget: QWidget) -> QScrollArea:
    area = QScrollArea()
    area.setObjectName("Plain")
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(widget)
    return area


def _card(title: str) -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("Card")
    layout = QVBoxLayout(card)
    layout.setContentsMargins(14, 12, 14, 12)
    layout.setSpacing(8)
    label = QLabel(title)
    label.setObjectName("SectionLabel")
    layout.addWidget(label)
    return card, layout


class Dashboard(QWidget):
    """What the last conversions produced, in numbers."""

    TILES = ("Files", "Total time", "Tokens", "Tables", "OCR pages")

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._rows: list[ResultRow] = []
        pages = self._pages = QStackedLayout(self)

        empty = QLabel("Convert some files to see their results here.")
        empty.setObjectName("Muted")
        empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
        pages.addWidget(empty)

        body = QWidget()
        layout = QVBoxLayout(body)
        layout.setContentsMargins(0, 8, 4, 0)
        layout.setSpacing(10)
        tiles = QHBoxLayout()
        tiles.setSpacing(10)
        self._tiles: dict[str, QLabel] = {}
        for name in self.TILES:
            card, inside = _card(name)
            inside.setSpacing(2)
            value = self._tiles[name] = QLabel("0")
            value.setObjectName("TileValue")
            inside.addWidget(value)
            tiles.addWidget(card, 1)
        layout.addLayout(tiles)

        charts = QHBoxLayout()
        charts.setSpacing(10)
        card, inside = _card("Results")
        self.donut = Donut()
        inside.addWidget(self.donut, 1)
        card.setMinimumHeight(150)
        charts.addWidget(card, 2)
        card, inside = _card("Time per file")
        self.bars = TimeBars()
        inside.addWidget(_scrolled(self.bars), 1)
        charts.addWidget(card, 3)
        layout.addLayout(charts, 1)

        self.ocr_card, inside = _card("OCR quality")
        self.pages_bar = PagesBar()
        self.ocr_text = QLabel("")
        inside.addWidget(self.pages_bar)
        inside.addWidget(self.ocr_text)
        layout.addWidget(self.ocr_card)
        pages.addWidget(_scrolled(body))  # a low window scrolls instead of squeezing the cards

    def is_empty(self) -> bool:
        return not self._rows

    def tile_values(self) -> dict[str, str]:
        return {name: label.text() for name, label in self._tiles.items()}

    def set_rows(self, rows: list[ResultRow]) -> None:
        self._rows = list(rows)
        self._pages.setCurrentIndex(1 if rows else 0)

        def total(field: str):
            return sum(getattr(row, field) for row in rows)

        read, empty, failed = total("ocr_read"), total("ocr_empty"), total("ocr_failed")
        values = (f"{len(rows):,}", format_seconds(total("seconds")), f"{total('tokens'):,}",
                  f"{total('tables'):,}", f"{read + empty + failed:,}")
        for name, value in zip(self.TILES, values):
            self._tiles[name].setText(value)
        self.donut.set_counts({status: sum(r.status == status for r in rows) for status in FINISHED})
        self.bars.set_rows(list(rows))
        self.pages_bar.set_parts(read, empty, failed)
        self.ocr_text.setText(
            f"{read:,} pages read · {empty:,} empty · {failed:,} failed · {total('review_lines'):,} lines to check")
        self.ocr_card.setVisible(read + empty + failed > 0)
