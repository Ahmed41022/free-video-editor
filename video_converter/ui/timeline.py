"""Timeline: the pieces of the video with gaps where something was cut out, the sound, the trim
handles, the marked part and the playhead. It can be looked at more closely, for long videos."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QLineF, QPoint, QPointF, QRectF, Qt, Signal
from PySide6.QtGui import (
    QBrush, QColor, QContextMenuEvent, QKeyEvent, QMouseEvent, QPainter, QPen, QPixmap, QTransform,
    QWheelEvent,
)
from PySide6.QtWidgets import QScrollBar, QSizePolicy, QWidget

from ..core import format_time
from ..i18n import tr
from ..timing import MIN_PART, Range, normalize_keep, removed_parts, split_points
from . import theme

MARGIN = 14  # space left and right of the track, so handles at the ends stay grabbable
RULER_H = 20
THUMBS_H, WAVE_H = 46, 28  # at least; they share the height the timeline is given, 5 to 3
LANE_H = 7  # a thin track that shows when something is there: texts, hidden areas, recordings
HANDLE_W = 9  # the trim handles
SCROLL_H = 12
DRAG_START = 5  # pixels the mouse moves before a press becomes a drag that marks a part
GRABS = ("in", "out", "cut", "mark_start", "mark_end")  # what has a place to take hold of
WIDE_GAP = 84  # pixels: a cut this wide says how long it is and can be put back with a click
NARROW_GAP = 10  # a narrower one is drawn as a notch
MAX_ZOOM_SPAN = 2.0  # seconds: the closest look
HANDLE_GRAB = 9  # pixels either side of a handle that start dragging it
SNAP_EDGE = 0.05  # seconds; trims this close to the ends mean "no trim"
_EPS = 1e-6


def time_to_x(t: float, duration: float, left: float, width: float) -> float:
    if duration <= 0:
        return left
    return left + max(0.0, min(t / duration, 1.0)) * width


def x_to_time(x: float, duration: float, left: float, width: float) -> float:
    if width <= 0 or duration <= 0:
        return 0.0
    return max(0.0, min((x - left) / width, 1.0)) * duration


def normalize_trim(start: Optional[float], end: Optional[float],
                   duration: float) -> tuple[Optional[float], Optional[float]]:
    """Trims at (or within SNAP_EDGE of) the very start or end are stored as "no trim"."""
    if start is not None and start <= SNAP_EDGE:
        start = None
    if end is not None and duration > 0 and end >= duration - SNAP_EDGE:
        end = None
    return start, end


def ruler_label_left(
        x: float, text_width: float, widget_width: float, gap: float = 3,
        edge: float = 2) -> float:
    """Where a ruler label starts: just right of its tick, but slid left when that would run it off
    the widget, so the last label is not cut off."""
    return max(min(x + gap, widget_width - edge - text_width), 0.0)


def ruler_text(t: float, step: float) -> str:
    """"0:05", or "0:05.5" when the ruler counts in parts of a second."""
    text = format_time(t)
    return text if step < 1 else text.rsplit(".", 1)[0]


def tick_step(duration: float, width: float, min_gap_px: float = 70) -> float:
    """A readable ruler step (1, 2, 5, 10, 15, 30 s, 1, 2, 5, 10 min…) for the visible width."""
    if duration <= 0 or width <= 0:
        return 1.0
    for step in (0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 900, 1800, 3600):
        if step / duration * width >= min_gap_px:
            return float(step)
    return 7200.0


def cut_edges(keep: list[Range], duration: float) -> list[tuple[float, int, str]]:
    """The draggable edges of the cut-out sections: (time, kept range index, side).

    "start" and "end" move one side of a kept range; "split" moves the point where
    range i meets range i + 1."""
    edges = []
    for i, (a, b) in enumerate(keep):
        joined_before = i > 0 and abs(a - keep[i - 1][1]) <= _EPS
        if a > _EPS and not joined_before:
            edges.append((a, i, "start"))
        if i + 1 < len(keep) and abs(keep[i + 1][0] - b) <= _EPS:
            edges.append((b, i, "split"))
        elif b < duration - _EPS:
            edges.append((b, i, "end"))
    return edges


def move_edge(keep: list[Range], index: int, side: str, t: float, duration: float) -> list[Range]:
    """Kept ranges with one edge moved to `t`, kept clear of its neighbours."""
    keep = list(keep)
    a, b = keep[index]
    if side == "start":
        low = keep[index - 1][1] if index > 0 else 0.0
        keep[index] = (min(max(t, low), b - MIN_PART), b)
    elif side == "end":
        high = keep[index + 1][0] if index + 1 < len(keep) else duration
        keep[index] = (a, max(min(t, high), a + MIN_PART))
    else:
        next_end = keep[index + 1][1]
        t = min(max(t, a + MIN_PART), next_end - MIN_PART)
        keep[index], keep[index + 1] = (a, t), (t, next_end)
    return keep


class Timeline(QWidget):
    seekRequested = Signal(float)
    trimChanged = Signal(object, object)  # start, end (None = untrimmed); emitted while dragging
    trimEditFinished = Signal()
    keepChanged = Signal(object)  # kept ranges; emitted while dragging a cut's edge
    keepEditFinished = Signal()
    menuRequested = Signal(float, QPoint)  # right-click: source time, global position
    markChanged = Signal(object)  # the marked part (start, end), or None
    restoreRequested = Signal(float)  # "Put back" on the cut at this time

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setMinimumHeight(RULER_H + THUMBS_H + WAVE_H + 3 * (LANE_H + 2) + SCROLL_H + 4)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName(tr("Timeline"))
        self.setLayoutDirection(
            Qt.LayoutDirection.LeftToRight)  # time runs left to right in every language
        self.duration = 0.0
        self.position = 0.0
        self.start: Optional[float] = None
        self.end: Optional[float] = None
        self.keep: list[Range] = []
        self.speeds: list[tuple[float, float, float]] = []
        self.read_only = False
        self.mark: Optional[Range] = None  # the part marked by dragging over it
        self.thumbnails: list[QPixmap] = []
        self._thumb_cache: dict[tuple[int, int, int], QPixmap] = {}  # (picture, size) -> scaled
        self.waveform: list[float] = []
        self.waveform_loading = False
        # for each text, the parts of the source it is shown over
        self.text_spans: list[list[Range]] = []
        self.text_selected = -1
        self.hide_spans: list[Range] = []
        self.voice_spans: list[Range] = []
        self.origin, self.span = 0.0, 0.0  # what is seen: from this time on, this long (0 = all)
        self._drag: Optional[str] = None  # "in", "out", "cut", "playhead", "press" or "mark"
        self._press_x = 0.0
        self._anchor = 0.0
        self._edge: Optional[tuple[int, str]] = None
        self._layer: Optional[QPixmap] = None  # everything but the playhead, as last painted...
        self._layer_key: Optional[tuple] = None  # ...for this size and these colors
        self.scroll = QScrollBar(Qt.Orientation.Horizontal, self)
        self.scroll.valueChanged.connect(self._scrolled)
        self.scroll.hide()

    # ----- data ---------------------------------------------------------------

    def _repaint(self) -> None:
        """Something other than the playhead changed: paint everything again."""
        self._layer = None
        self.update()

    def clear(self) -> None:
        self.duration = self.position = 0.0
        self.start = self.end = None
        self.keep, self.speeds = [], []
        self.thumbnails, self.waveform = [], []
        self.waveform_loading = False
        self._thumb_cache.clear()
        self.text_spans, self.text_selected = [], -1
        self.hide_spans, self.voice_spans = [], []
        self.set_mark(None)
        self.zoom_to_fit()

    def setDuration(self, duration: float) -> None:
        duration = max(duration or 0.0, 0.0)
        if duration != self.duration:
            self.duration = duration
            self.set_mark(None)
            self.zoom_to_fit()
        self._repaint()

    def setPosition(self, seconds: float) -> None:
        if self._drag not in ("playhead", "press", "mark") and seconds != self.position:
            self._move_playhead(seconds)
            self._follow()

    def _move_playhead(self, seconds: float) -> None:
        """Only the strips the playhead leaves and enters are painted again: while playing this
        happens many times a second."""
        for t in (self.position, seconds):
            self.update(QRectF(self._x(t) - 8, 0, 16, self.height()).toAlignedRect())
        self.position = seconds

    def setTrim(self, start: Optional[float], end: Optional[float]) -> None:
        if self._drag not in ("in", "out") and (start, end) != (self.start, self.end):
            self.start, self.end = start, end
            self._repaint()

    def setKeep(self, keep: list[Range]) -> None:
        if self._drag != "cut" and keep != self.keep:
            self.keep = list(keep)
            self._repaint()

    def setSpeeds(self, speeds: list[tuple[float, float, float]]) -> None:
        """Parts with a speed of their own, which say so."""
        if speeds != self.speeds:
            self.speeds = list(speeds)
            self._repaint()

    def setLanes(self, hides: list[Range], voices: list[Range]) -> None:
        """When a part of the picture is hidden, and when a recording is heard (source times)."""
        if (hides, voices) != (self.hide_spans, self.voice_spans):
            self.hide_spans, self.voice_spans = list(hides), list(voices)
            self._repaint()

    def setTexts(self, spans: list[list[Range]], selected: int = -1) -> None:
        """Show when the texts are on screen: `spans[i]` are the parts of the source (in source
        seconds) text i plays over, `selected` the one being edited."""
        spans = [list(s) for s in spans]
        if (spans, selected) != (self.text_spans, self.text_selected):
            self.text_spans, self.text_selected = spans, selected
            self._repaint()

    def setThumbnails(self, pixmaps: list[QPixmap]) -> None:
        self.thumbnails = pixmaps
        self._thumb_cache.clear()
        self._repaint()

    def _scaled_thumbnail(self, pix: QPixmap, width: int, height: int) -> QPixmap:
        """`pix` scaled to fill a slot, remembered: smooth scaling of every thumbnail at each
        painting would cost over 10 ms."""
        key = (pix.cacheKey(), width, height)
        scaled = self._thumb_cache.get(key)
        if scaled is None:
            if len(self._thumb_cache) > 4 * max(len(self.thumbnails),
                                                1):  # sizes from a resize that is long past
                self._thumb_cache.clear()
            scaled = self._thumb_cache[key] = pix.scaled(
                width, height, Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                Qt.TransformationMode.SmoothTransformation)
        return scaled

    def setWaveform(self, levels: list[float], loading: bool = False) -> None:
        """Show the sound's levels. `loading` says they are still being read, so an empty lane
        means "wait" rather than "this file has no sound"."""
        self.waveform = levels
        self.waveform_loading = loading
        self._repaint()

    def wave_message(self) -> str:
        """What the empty sound lane says."""
        return tr("Loading…") if self.waveform_loading else tr("No sound")

    def set_read_only(self, on: bool) -> None:
        """Only for looking and moving the playhead: nothing can be cut, trimmed or marked."""
        self.read_only = on
        if on:
            self.set_mark(None)
        self._repaint()

    def set_mark(self, mark: Optional[Range]) -> None:
        if mark != self.mark:
            self.mark = mark
            self.markChanged.emit(mark)
            self._repaint()

    # ----- looking closer -----------------------------------------------------

    @property
    def visible_span(self) -> float:
        return self.span if 0 < self.span < self.duration else self.duration

    def zoom_to_fit(self) -> None:
        self.origin, self.span = 0.0, 0.0
        self._sync_scroll()
        self._repaint()

    def zoom_by(self, factor: float, around: Optional[float] = None) -> None:
        """Look `factor` times closer, keeping the time `around` (the playhead) where it is."""
        if self.duration <= 0:
            return
        if around is None:
            around = self.position
            if not self.origin <= around <= self.origin + self.visible_span:
                around = self.origin + self.visible_span / 2
        share = (around - self.origin) / self.visible_span
        span = max(self.visible_span / factor, min(MAX_ZOOM_SPAN, self.duration))
        if span >= self.duration:
            self.zoom_to_fit()
            return
        self.span = span
        self.origin = min(max(around - share * span, 0.0), self.duration - span)
        self._sync_scroll()
        self._repaint()

    def _sync_scroll(self) -> None:
        zoomed = 0 < self.span < self.duration
        self.scroll.blockSignals(True)
        if zoomed:
            self.scroll.setRange(0, round((self.duration - self.span) * 100))
            self.scroll.setPageStep(max(round(self.span * 100), 1))
            self.scroll.setSingleStep(max(round(self.span * 10), 1))
            self.scroll.setValue(round(self.origin * 100))
        self.scroll.blockSignals(False)
        self.scroll.setVisible(zoomed)

    def _scrolled(self, value: int) -> None:
        self.origin = min(value / 100, max(self.duration - self.visible_span, 0.0))
        self._repaint()

    def _follow(self) -> None:
        """Turn the page when the playhead leaves what is seen."""
        if 0 < self.span < self.duration and not (self.origin <= self.position <=
                                                  self.origin + self.span):
            self.origin = min(
                max(self.position - self.span * 0.05, 0.0), self.duration - self.span)
            self._sync_scroll()
            self._repaint()

    def wheelEvent(self, event: QWheelEvent) -> None:
        delta = event.angleDelta()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier and delta.y():
            self.zoom_by(1.25 if delta.y() > 0 else 0.8, self._t(event.position().x()))
        elif 0 < self.span < self.duration:
            move = delta.x() if delta.x() else delta.y()
            self.scroll.setValue(self.scroll.value() - round(move / 120 * self.span * 15))
        else:
            event.ignore()
            return
        event.accept()

    # ----- geometry -----------------------------------------------------------

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.scroll.setGeometry(
            MARGIN,
            self.height() - SCROLL_H + 1, max(self.width() - 2 * MARGIN, 1), SCROLL_H - 2)

    @property
    def track_left(self) -> float:
        return MARGIN

    @property
    def track_width(self) -> float:
        return max(self.width() - 2 * MARGIN, 1)

    def _heights(self) -> tuple[float, float]:
        """The height of the pictures and of the sound: they share what the thin tracks and the
        scroll bar leave."""
        lanes = sum(bool(x) for x in (self.text_spans, self.hide_spans, self.voice_spans))
        below = lanes * (LANE_H + 2) + 6 + (SCROLL_H if not self.scroll.isHidden() else 0)
        room = max(min(self.height() - RULER_H - below, 190) - THUMBS_H - WAVE_H, 0)
        return THUMBS_H + room * 0.62, WAVE_H + room * 0.38

    def _x(self, t: float) -> float:
        if self.duration <= 0:
            return self.track_left
        t = max(0.0, min(t, self.duration))
        return self.track_left + (t - self.origin) / self.visible_span * self.track_width

    def _t(self, x: float) -> float:
        if self.duration <= 0:
            return 0.0
        t = self.origin + (x - self.track_left) / self.track_width * self.visible_span
        return max(self.origin, min(t, self.origin + self.visible_span))

    def _in_time(self) -> float:
        return self.start or 0.0

    def _out_time(self) -> float:
        return self.end if self.end is not None else self.duration

    def edge_at(self, x: float) -> Optional[tuple[int, str]]:
        """The cut edge within reach of `x`, if any."""
        best, best_d = None, HANDLE_GRAB + 0.5
        for t, index, side in cut_edges(self.keep, self.duration):
            d = abs(x - self._x(t))
            if d < best_d:
                best, best_d = (index, side), d
        return best

    def gap_at(self, t: float) -> Optional[Range]:
        """The cut-out part around `t`."""
        return next(
            ((a, b) for a, b in removed_parts(self.keep, self.duration) if a <= t <= b), None)

    def _put_back_area(self, gap: Range) -> QRectF:
        """Where a wide cut says "Put back"."""
        x1, x2 = self._x(gap[0]), self._x(gap[1])
        if x2 - x1 < WIDE_GAP or self.read_only:
            return QRectF()
        # in the part of it that is seen
        left, right = max(x1, 0.0), min(x2, float(self.width()))
        metrics = self.fontMetrics()
        width = metrics.horizontalAdvance(tr("Put back")) + 20
        middle = RULER_H + sum(self._heights()) / 2
        return QRectF((left + right - width) / 2, middle + 1, width, metrics.height() + 6)

    def put_back_at(self, point) -> Optional[Range]:
        """The cut whose "Put back" is at `point`."""
        if self.duration <= 0:
            return None
        gap = self.gap_at(self._t(point.x()))
        return gap if gap is not None and self._put_back_area(gap).contains(point) else None

    def hit_test(self, x: float) -> str:
        """What a press at `x` grabs: trim handles win over cut edges, which win over the
        playhead."""
        if self.duration <= 0:
            return "none"
        if self.read_only:
            return "playhead"
        if self.mark is not None:
            for t, name in zip(self.mark, ("mark_start", "mark_end")):
                if abs(x - self._x(t)) <= HANDLE_GRAB:
                    return name
        in_x, out_x = self._x(self._in_time()), self._x(self._out_time())
        d_in, d_out = abs(x - in_x), abs(x - out_x)
        if min(d_in, d_out) <= HANDLE_GRAB:
            return "in" if d_in < d_out or (d_in == d_out and x <= in_x) else "out"
        if self.edge_at(x) is not None:
            return "cut"
        return "playhead"

    # ----- mouse and keyboard -------------------------------------------------

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self.duration <= 0:
            return
        x = event.position().x()
        self._anchor = self._t(x)
        self._drag = self.hit_test(x)
        if event.position().y() < RULER_H:
            self._drag = "playhead"  # the ruler is for moving through the video
        elif self._drag in ("mark_start", "mark_end"):  # from the other end of it
            self._anchor = self.mark[1 if self._drag == "mark_start" else 0]
            self._drag = "mark"
            return
        elif self._drag == "playhead" and not self.read_only:
            self._drag = "press"  # a click goes there; a drag marks a part
        self._press_x = x
        self._edge = self.edge_at(x) if self._drag == "cut" else None
        if self._drag == "press":
            self._move_playhead(self._anchor)
            self.seekRequested.emit(self._anchor)
        else:
            self._drag_to(x)

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        x = event.position().x()
        if self._drag == "press" and abs(x - self._press_x) >= DRAG_START:
            self._drag = "mark"
        if self._drag and self._drag != "press":
            self._drag_to(x)
        elif not self._drag:
            on_track = event.position().y() >= RULER_H
            grab = on_track and self.hit_test(x) in GRABS
            gap = None if grab else self.put_back_at(event.position())
            self.setCursor(
                Qt.CursorShape.SizeHorCursor if grab else Qt.CursorShape.
                PointingHandCursor if gap else Qt.CursorShape.ArrowCursor)
            self.setToolTip(
                tr(
                    "Put back the {seconds} that were cut out here", seconds=format_time(
                        gap[1] - gap[0])) if gap else "")

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        drag, self._drag = self._drag, None
        if drag in ("in", "out"):
            self.trimEditFinished.emit()
        elif drag == "cut":
            self._edge = None
            tidy = normalize_keep(self.keep, self.duration)
            if tidy != self.keep:
                self.keep = tidy
                self.keepChanged.emit(list(tidy))
            self.keepEditFinished.emit()
        elif drag == "press":
            self.set_mark(None)
            gap = self.gap_at(self._anchor)
            if self.put_back_at(event.position()) is not None:
                self.restoreRequested.emit(self._anchor)
            elif gap is not None and self._x(gap[1]) - self._x(gap[0]) < WIDE_GAP:
                # too small for the words: a menu
                self.menuRequested.emit(self._anchor, event.globalPosition().toPoint())
        self._repaint()

    def contextMenuEvent(self, event: QContextMenuEvent) -> None:
        if self.duration > 0 and self._drag is None:
            self.menuRequested.emit(self._t(event.pos().x()), event.globalPos())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        """Escape forgets the marked part, + and − look closer and further away. (Playing and
        cutting have the window's keys.)"""
        if event.key() == Qt.Key.Key_Escape and self.mark is not None:
            self.set_mark(None)
        elif event.key() in (Qt.Key.Key_Plus, Qt.Key.Key_Equal):
            self.zoom_by(2.0)
        elif event.key() == Qt.Key.Key_Minus:
            self.zoom_by(0.5)
        else:
            super().keyPressEvent(event)

    def _scroll_at_edge(self, x: float, t: float) -> float:
        """A drag past the side of what is seen goes on there."""
        if 0 < self.span < self.duration and not MARGIN <= x <= self.width() - MARGIN:
            move = self.span * 0.04 * (1 if x > MARGIN else -1)
            self.origin = min(max(self.origin + move, 0.0), self.duration - self.span)
            self._sync_scroll()
            return self._t(x)
        return t

    def _drag_to(self, x: float) -> None:
        t = self._t(x)
        min_len = min(0.1, self.duration)
        if self._drag == "in":
            t = min(t, self._out_time() - min_len)
            self.start, self.end = normalize_trim(max(t, 0.0), self.end, self.duration)
            self.trimChanged.emit(self.start, self.end)
            self.seekRequested.emit(self._in_time())
        elif self._drag == "out":
            t = max(t, self._in_time() + min_len)
            self.start, self.end = normalize_trim(self.start, min(t, self.duration), self.duration)
            self.trimChanged.emit(self.start, self.end)
            self.seekRequested.emit(max(self._out_time() - 0.04, 0.0))
        elif self._drag == "cut" and self._edge is not None:
            index, side = self._edge
            keep = move_edge(self.keep, index, side, t, self.duration)
            if keep != self.keep:
                self.keep = keep
                self.keepChanged.emit(list(keep))
            # Show the frame that now starts (or, for an "end" edge, ends) the kept part.
            a, b = keep[index]
            self.seekRequested.emit(
                a if side == "start" else b if side == "split" else max(b - 0.04, 0.0))
        elif self._drag == "mark":
            t = self._scroll_at_edge(x, t)
            a, b = sorted((self._anchor, t))
            self._move_playhead(t)
            self.seekRequested.emit(t)
            self.set_mark((a, b) if b - a >= MIN_PART else None)
            return
        elif self._drag == "playhead":
            self._move_playhead(t)
            self.seekRequested.emit(t)
            return
        self._repaint()

    # ----- painting -----------------------------------------------------------

    def paintEvent(self, _event) -> None:
        c = theme.colors()
        ratio = self.devicePixelRatioF()
        key = (self.width(), self.height(), ratio, self.font().key(), *c.values())
        if self._layer is None or key != self._layer_key:
            self._layer = QPixmap(self.size() * ratio)
            self._layer.setDevicePixelRatio(ratio)
            self._layer_key = key
            layer = QPainter(self._layer)
            layer.setFont(self.font())
            self._paint_layer(layer, c)
            layer.end()
        p = QPainter(self)
        p.drawPixmap(0, 0, self._layer)
        if self.duration > 0:
            p.setRenderHint(QPainter.RenderHint.Antialiasing)
            self._paint_playhead(p, c)
        if self.hasFocus():
            p.setPen(QPen(QColor(c["focus"]), 2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 8, 8)

    def _paint_layer(self, p: QPainter, c: dict[str, str]) -> None:
        """Everything but the playhead."""
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.fillRect(self.rect(), QColor(c["panel"]))
        p.setPen(QColor(c["muted"]))
        if self.duration <= 0:
            p.drawText(
                self.rect(), Qt.AlignmentFlag.AlignCenter,
                tr("The timeline appears when you select a video"))
            return
        thumbs_h, wave_h = self._heights()
        top, bottom = float(RULER_H), RULER_H + thumbs_h + wave_h
        self._paint_ruler(p)
        gaps = removed_parts(self.keep, self.duration)
        self._paint_pieces(p, c, self._pieces(gaps), top, bottom)
        for a, b in gaps:
            self._paint_gap(p, c, a, b, top, bottom)
        self._paint_lanes(p, c, bottom + 3)
        self._paint_trim(p, c, top, bottom)
        if self.mark is not None:
            x1, x2 = self._x(self.mark[0]), self._x(self.mark[1])
            tint = QColor(c["accent"])
            tint.setAlpha(70)
            p.setBrush(tint)
            p.setPen(QPen(QColor(c["accent"]), 2))
            p.drawRoundedRect(QRectF(x1, top, max(x2 - x1, 2.0), bottom - top), 4, 4)
            p.setBrush(QColor(c["accent"]))
            p.setPen(Qt.PenStyle.NoPen)
            for x in (x1, x2):  # its ends can be moved
                p.drawRoundedRect(QRectF(x - 3, (top + bottom) / 2 - 11, 6, 22), 3, 3)

    def _pieces(self, gaps: list[Range]) -> list[Range]:
        """What is left between the cuts, divided at the splits."""
        splits, pieces, at = split_points(self.keep), [], 0.0
        for a, b in [*gaps, (self.duration, self.duration)]:
            edges = [at, *(t
                           for t in splits if at + _EPS < t < a - _EPS), a] if splits else [at, a]
            pieces += [(x, y) for x, y in zip(edges, edges[1:]) if y - x > _EPS]
            at = b
        return pieces

    def _paint_ruler(self, p: QPainter) -> None:
        step = tick_step(self.visible_span, self.track_width)
        metrics = p.fontMetrics()
        t = int(self.origin / step) * step
        while t <= min(self.origin + self.visible_span, self.duration) + 1e-6:
            x = self._x(t)
            if x >= self.track_left - 1:
                p.drawLine(QPointF(x, RULER_H - 5), QPointF(x, RULER_H - 2))
                label = ruler_text(t, step)
                label_left = ruler_label_left(x, metrics.horizontalAdvance(label), self.width())
                p.drawText(
                    QRectF(label_left, 0, 80, RULER_H - 4),
                    Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, label)
            t += step

    def _paint_pieces(
            self, p: QPainter, c: dict[str, str], pieces: list[Range], top: float,
            bottom: float) -> None:
        """The pieces of the video, with their pictures and the sound below them. All of it is
        drawn once, and each piece shows its part of that: a talk without its pauses has hundreds
        of pieces."""
        ratio = self.devicePixelRatioF()
        strip = QPixmap(round(self.width() * ratio), round((bottom - top) * ratio))
        strip.setDevicePixelRatio(ratio)
        strip.fill(QColor(c["raised"]))
        places = []
        for a, b in pieces:
            x1, x2 = self._x(a), self._x(b)
            if x2 < 0 or x1 > self.width():
                continue
            last = places[-1] if places else None
            if last is not None and x1 - last.right() < NARROW_GAP and min(last.width(),
                                                                           x2 - x1) < 8:
                last.setRight(
                    x2)  # too narrow to be shapes of their own: the notches show the cuts
            else:
                places.append(QRectF(x1, top, max(x2 - x1, 1.0), bottom - top))
        if not places:
            return
        painter = QPainter(strip)
        painter.setFont(self.font())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._paint_strip(painter, c, max(places, key=QRectF.width))
        painter.end()
        strip.setDevicePixelRatio(1.0)
        brush = QBrush(strip)
        brush.setTransform(QTransform.fromTranslate(0, top).scale(1 / ratio, 1 / ratio))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(brush)
        for place in places:
            if place.width() < 8:
                p.fillRect(place, brush)
            else:
                radius = min(8.0, place.width() / 2 - 1)
                p.drawRoundedRect(place.adjusted(1, 0, -1, 0), radius, radius)

    def _paint_strip(self, p: QPainter, c: dict[str, str], widest: QRectF) -> None:
        """The pictures and the sound of everything that is seen, as if nothing was cut out."""
        thumbs_h, wave_h = self._heights()
        left, right = max(self._x(0.0), 0.0), min(self._x(self.duration), float(self.width()))
        if self.thumbnails:
            first = self.thumbnails[0]
            slot = max(thumbs_h * first.width() / max(first.height(), 1), 24.0)
            # Pictures have fixed places on the whole timeline, so they stay put when a cut moves.
            start = self._x(0.0)
            n = int((left - start) // slot)
            while start + n * slot < right:
                x = start + n * slot
                share = self._t(min(max(x + slot / 2, 0), self.width())) / self.duration
                pix = self.thumbnails[min(
                    int(share * len(self.thumbnails)),
                    len(self.thumbnails) - 1)]
                scaled = self._scaled_thumbnail(pix, int(slot) + 1, int(thumbs_h) + 1)
                crop = (scaled.width() - slot) / 2
                p.drawPixmap(
                    QRectF(x, 0, slot, thumbs_h), scaled, QRectF(max(crop, 0), 0, slot, thumbs_h))
                n += 1
        if self.waveform:
            mid, half = thumbs_h + wave_h / 2, wave_h / 2 - 2
            p.setPen(QPen(QColor(c["accent"]), 1.4))
            count = len(self.waveform)
            lines = []
            for col in range(int(right - left) + 1):
                x = left + col + 0.5
                level = self.waveform[min(int(self._t(x) / self.duration * count), count - 1)]
                h = max(level * half, 0.5)
                lines.append(QLineF(x, mid - h, x, mid + h))
            p.drawLines(lines)
        elif widest.width() > 60:
            p.setPen(QColor(c["muted"]))
            p.drawText(
                QRectF(widest.left(), thumbs_h, widest.width(), wave_h),
                Qt.AlignmentFlag.AlignCenter, self.wave_message())
        for a, b, rate in self.speeds:
            self._paint_speed(p, c, a, b, rate, thumbs_h + wave_h)

    def _paint_speed(
            self, p: QPainter, c: dict[str, str], a: float, b: float, rate: float,
            height: float) -> None:
        """A part with a speed of its own says so."""
        x1, x2 = self._x(a), self._x(b)
        if x2 - x1 < 2:
            return
        shade = QColor(c["accent"])
        shade.setAlpha(60)
        p.fillRect(QRectF(x1, 0, x2 - x1, height), shade)
        label = f"{rate:g}×"
        width = p.fontMetrics().horizontalAdvance(label) + 12
        if x2 - x1 > width:
            badge = QRectF(max(x1, 0.0) + 4, 4, width, 18)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["accent"]))
            p.drawRoundedRect(badge, 6, 6)
            p.setPen(QColor(c["accent_text"]))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, label)

    def _paint_gap(
            self, p: QPainter, c: dict[str, str], a: float, b: float, top: float,
            bottom: float) -> None:
        """A cut: an empty place as long as what was taken out, or a notch when that is tiny."""
        x1, x2 = self._x(a), self._x(b)
        if x2 < 0 or x1 > self.width():
            return
        if x2 - x1 < NARROW_GAP:
            middle = (x1 + x2) / 2
            p.fillRect(QRectF(middle - 1.5, top, 3, bottom - top), QColor(c["panel"]))
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["danger"]))
            p.drawEllipse(QPointF(middle, top + 3), 3, 3)
            return
        area = QRectF(x1 + 2, top + 1, x2 - x1 - 4, bottom - top - 2)
        pen = QPen(QColor(c["faint"]), 1.5, Qt.PenStyle.DashLine)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(area, 8, 8)
        button = self._put_back_area((a, b))
        if x2 - x1 >= WIDE_GAP:
            line = p.fontMetrics().height()
            left, right = max(x1, 0.0), min(x2, float(self.width()))
            p.setPen(QColor(c["muted"]))
            p.drawText(
                QRectF(left,
                       area.center().y() - line - 2, right - left, line),
                Qt.AlignmentFlag.AlignCenter, tr("{seconds} cut", seconds=format_time(b - a)))
        if not button.isEmpty():
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["raised"]))
            p.drawRoundedRect(button, 6, 6)
            p.setPen(QColor(c["tint_text"]))
            p.drawText(button, Qt.AlignmentFlag.AlignCenter, tr("Put back"))

    def _paint_lanes(self, p: QPainter, c: dict[str, str], y: float) -> None:
        """Thin lines that show when something is there: a text, a hidden area, a recording."""
        lanes = [
            (spans, c["warning"] if i == self.text_selected else c["tint_text"])
            for i, spans in enumerate(self.text_spans)
        ]
        groups = [
            lanes, [([span], c["hidden"]) for span in self.hide_spans],
            [([span], c["success"]) for span in self.voice_spans]
        ]
        p.setPen(Qt.PenStyle.NoPen)
        for group in groups:
            if not group:
                continue
            p.setBrush(QColor(c["raised"]))
            p.drawRoundedRect(
                QRectF(self._x(0), y,
                       self._x(self.duration) - self._x(0), LANE_H), 3, 3)
            for spans, color in group:
                p.setBrush(QColor(color))
                for a, b in spans:
                    x1, x2 = self._x(a), self._x(b)
                    p.drawRoundedRect(QRectF(x1, y, max(x2 - x1, 3.0), LANE_H), 3, 3)
            y += LANE_H + 2

    def _paint_trim(self, p: QPainter, c: dict[str, str], top: float, bottom: float) -> None:
        """What is trimmed off goes pale, and the two ends have handles to pull."""
        shade = QColor(c["panel"])
        shade.setAlpha(205)
        in_x, out_x = self._x(self._in_time()), self._x(self._out_time())
        left, right = self._x(0.0), self._x(self.duration)
        if in_x > left:
            p.fillRect(QRectF(left, top, in_x - left, bottom - top), shade)
        if out_x < right:
            p.fillRect(QRectF(out_x, top, right - out_x, bottom - top), shade)
        if self.read_only:
            return
        p.setPen(Qt.PenStyle.NoPen)
        for x, side in ((in_x, -1), (out_x, 1)):
            p.setBrush(QColor(c["warning"]))
            handle = QRectF(x - HANDLE_W if side < 0 else x, top, HANDLE_W, bottom - top)
            p.drawRoundedRect(handle, 4, 4)
            p.setBrush(QColor(c["panel"]))
            p.drawRoundedRect(
                QRectF(handle.center().x() - 1,
                       handle.center().y() - 8, 2, 16), 1, 1)

    def _paint_playhead(self, p: QPainter, c: dict[str, str]) -> None:
        x, bottom = self._x(self.position), RULER_H + sum(self._heights())
        if not 0 <= x <= self.width():
            return
        p.setPen(QPen(QColor(c["panel"]), 4))
        p.drawLine(QPointF(x, RULER_H - 2), QPointF(x, bottom + 2))
        p.setPen(QPen(QColor(c["text"]), 2))
        p.drawLine(QPointF(x, 8), QPointF(x, bottom + 2))
        p.setBrush(QColor(c["text"]))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(QRectF(x - 5, 3, 10, 12), 4, 4)
