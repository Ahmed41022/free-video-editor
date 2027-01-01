"""The files in the list."""

from __future__ import annotations

import itertools
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import (
    QItemSelectionModel, QPoint, QPointF, QRect, QRectF, QSize, QSizeF, Qt, Signal,
)
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView, QListWidget, QListWidgetItem, QStyle, QStyledItemDelegate, QWidget,
)

from ...core import MediaInfo
from ...i18n import join_parts, tr
from ...project import ClipSettings
from .. import icons, theme

_item_numbers = itertools.count(1)


def new_settings() -> ClipSettings:
    """A file starts as it is: its own shape, until the user chooses another."""
    settings = ClipSettings()
    settings.edit.aspect = None
    return settings


@dataclass(eq=False)
class MediaItem:
    path: Path
    settings: ClipSettings = field(default_factory=new_settings)
    info: Optional[MediaInfo] = None
    thumbs: list[QPixmap] = field(default_factory=list)
    waveform: list[float] = field(default_factory=list)
    list_item: Optional[QListWidgetItem] = None
    loading: bool = True  # its details aren't known yet
    thumbs_loading: bool = False  # the details are known, the thumbnails are still being read...
    wave_loading: bool = False  # ...and so is the waveform
    error: str = ""
    proxy: Optional[Path] = None  # the smooth preview copy, once it is ready
    draft: Optional[Path] = None  # its quick first draft, which plays until then
    proxy_progress: Optional[float] = None  # how far along the copy is, while it is being made
    proxy_failed: bool = False
    play_original: bool = False  # play the file as it is, not its smooth copy (this file only)
    thumb_paths: list[Path] = field(default_factory=list)  # the thumbnail files, until exit
    restored: bool = False  # it came back with a project or recovered work
    note: str = ""  # the second line in the list: what was changed, or what is wrong
    length_text: str = ""  # "1:02"
    missing: bool = False  # the file isn't there (moved or deleted); a project still keeps it
    serial: int = field(
        default_factory=lambda: next(_item_numbers))  # never reused, unlike id(): names its folder
    folder_no: int = 0  # goes up when that folder is given up (a late reading may still use it)
    _resolved: Optional[Path] = field(default=None, repr=False)

    @property
    def reading(self) -> bool:
        """Whether anything of the file is still being read."""
        return self.loading or self.thumbs_loading or self.wave_loading

    @property
    def resolved(self) -> Path:
        """The file's full path, worked out once: on a network drive each look-up is slow."""
        if self._resolved is None:
            try:
                self._resolved = self.path.resolve()
            except OSError:
                self._resolved = self.path
        return self._resolved


COMPACT_FROM = 8  # this many files are shown as rows, so most of them can be seen


class FileDelegate(QStyledItemDelegate):
    """Draws a file: its picture with its length on it, its name, and what was changed. With many
    files, a small picture beside the words."""

    def __init__(self, files: "MediaList"):
        super().__init__(files)
        self.files = files

    def sizeHint(self, _option, _index) -> QSize:
        line = self.files.fontMetrics().height()
        if self.files.compact:
            return QSize(120, max(44, 2 * line + 12))
        return QSize(120, 92 + 2 * line + 18)

    def paint(self, p: QPainter, option, index) -> None:
        item = self.files.item_of(self.files.item(index.row()))
        if item is None:
            return
        c, row = theme.colors(), QRectF(option.rect).adjusted(2, 2, -2, -2)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        current = self.files.currentRow() == index.row()
        rtl = option.direction == Qt.LayoutDirection.RightToLeft
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if selected or option.state & QStyle.StateFlag.State_MouseOver:
            p.setPen(QPen(QColor(c["accent"]), 2) if current else Qt.PenStyle.NoPen)
            p.setBrush(QColor(c["tint" if selected else "hover"]))
            p.drawRoundedRect(row.adjusted(1, 1, -1, -1), 10, 10)
        line = option.fontMetrics.height()
        if self.files.compact:
            tick = QRectF(row.left() + 8, row.center().y() - 10, 20, 20)
            picture = QRectF(tick.right() + 8, row.top() + 5, 48, row.height() - 10)
            words = QRectF(
                picture.right() + 8,
                row.center().y() - line - 1,
                row.right() - picture.right() - 14, 2 * line + 2)
            if rtl:
                tick.moveRight(row.right() - 8)
                picture.moveRight(tick.left() - 8)
                words.moveLeft(row.left() + 6)
        else:
            picture = QRectF(row.left() + 6, row.top() + 6, row.width() - 12, 88)
            words = QRectF(row.left() + 8, picture.bottom() + 5, row.width() - 16, 2 * line + 2)
            tick = QRectF(picture.left() + 5, picture.top() + 5, 20, 20)
            if rtl:
                tick.moveRight(picture.right() - 5)
        self._picture(p, c, picture, item, rtl)
        self._tick(p, c, tick, item, selected)
        side = Qt.AlignmentFlag.AlignRight if rtl else Qt.AlignmentFlag.AlignLeft
        flags = side | Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignAbsolute
        first = QRectF(words.left(), words.top(), words.width(), line)
        p.setPen(QColor(c["text"]))
        p.drawText(
            first, flags,
            option.fontMetrics.elidedText(
                item.path.stem, Qt.TextElideMode.ElideMiddle, int(first.width())))
        p.setPen(QColor(c["danger" if item.error else "muted"]))
        second = item.note
        if self.files.compact and item.length_text:
            second = join_parts([item.length_text, second])
        p.drawText(
            first.translated(0, line + 2), flags,
            option.fontMetrics.elidedText(second, Qt.TextElideMode.ElideRight, int(first.width())))
        p.restore()

    def _picture(self, p: QPainter, c: dict, area: QRectF, item: MediaItem, rtl: bool) -> None:
        shape = QPainterPath()
        shape.addRoundedRect(area, 7, 7)
        p.save()
        p.setClipPath(shape)
        p.fillRect(area, QColor(c["video_bg"]))
        picture = item.thumbs[len(item.thumbs) // 2] if item.thumbs else None
        if picture is not None and not picture.isNull():
            # The whole picture, so that a vertical video looks vertical.
            size = QSizeF(picture.size()).scaled(area.size(), Qt.AspectRatioMode.KeepAspectRatio)
            place = QRectF(QPointF(0, 0), size)
            place.moveCenter(area.center())
            p.drawPixmap(place, picture, QRectF(picture.rect()))
        else:
            name = "warning" if item.error else "music" if (
                item.info and not item.info.has_video) else "film"
            icons.icon(name, "#9a9ca6", 24).paint(p, area.toRect())
        p.restore()
        if item.length_text and not self.files.compact:
            width = p.fontMetrics().horizontalAdvance(item.length_text) + 12
            badge = QRectF(area.right() - width - 5, area.bottom() - 23, width, 18)
            if rtl:
                badge.moveLeft(area.left() + 5)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(QColor(0, 0, 0, 185))
            p.drawRoundedRect(badge, 5, 5)
            p.setPen(QColor("#ffffff"))
            p.drawText(badge, Qt.AlignmentFlag.AlignCenter, item.length_text)

    def _tick(self, p: QPainter, c: dict, dot: QRectF, item: MediaItem, selected: bool) -> None:
        """Whether the file is chosen, or its place in the one video."""
        number = self.files.number_of(item)
        several = self.files.count() > 1
        if selected or number or several:
            if selected:  # a ring, or it is lost on a picture of its own color
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(QColor(c["window"]))
                p.drawEllipse(dot.adjusted(-2, -2, 2, 2))
            alone = self.files.compact  # beside the picture, not on it
            ring = QColor(c["faint"]) if alone else QColor(255, 255, 255, 200)
            p.setPen(QPen(ring, 1.5) if not selected else Qt.PenStyle.NoPen)
            plain = Qt.GlobalColor.transparent if alone else QColor(0, 0, 0, 120)
            p.setBrush(QColor(c["accent"]) if selected else plain)
            p.drawEllipse(dot)
            if number:  # its place in the one video
                p.setPen(
                    QColor(c["accent_text"] if selected else c["text"] if alone else "#ffffff"))
                p.drawText(dot, Qt.AlignmentFlag.AlignCenter, str(number))
            elif selected:
                icons.icon("check", c["accent_text"],
                           14).paint(p,
                                     dot.adjusted(3, 3, -3, -3).toRect())


class MediaList(QListWidget):
    """The list of files. Dragging an item reorders the list (the order of a joined export);
    files dragged in from outside are left to the window."""

    transitionRequested = Signal(object, QPoint)  # the file whose start was pressed, where

    def __init__(
            self, item_of: Callable[[Optional[QListWidgetItem]],
                                    Optional[MediaItem]] = lambda _item: None,
            parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.item_of = item_of
        self.numbered = False  # show each file's place in the one video
        self.compact = False
        self.setItemDelegate(FileDelegate(self))
        self.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setVerticalScrollMode(QAbstractItemView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setMouseTracking(True)
        self.setAccessibleName(tr("Files"))
        for signal in (self.model().rowsInserted, self.model().rowsRemoved):
            signal.connect(self._count_changed)

    def _count_changed(self, *_args) -> None:
        compact = self.count() >= COMPACT_FROM
        if compact != self.compact:
            self.compact = compact
            self.scheduleDelayedItemsLayout()

    def number_of(self, item: MediaItem) -> int:
        if not self.numbered or item.list_item is None:
            return 0
        return self.row(item.list_item) + 1

    def tick_place(self, row: int) -> QRect:
        """Where the tick of a line is: at the start of its picture."""
        area = self.visualItemRect(self.item(row))
        side = 34
        rtl = self.layoutDirection() == Qt.LayoutDirection.RightToLeft
        return QRect(area.right() - side if rtl else area.left(), area.top(), side, side)

    def transition_place(self, row: int) -> QRect:
        """Where the mark for how clip `row` follows the one before it is: between the two."""
        if not self.numbered or row < 1:
            return QRect()
        area = self.visualItemRect(self.item(row))
        return QRect(area.center().x() - 12, area.top() - 4, 24, 24)

    def mousePressEvent(self, event) -> None:
        where = event.position().toPoint()
        row = self.row(self.itemAt(where)) if self.itemAt(where) is not None else -1
        if row >= 0 and event.button() == Qt.MouseButton.LeftButton and self.tick_place(
                row).contains(where):
            # The tick: this file is changed along with the others, or not any more.
            item = self.item(row)
            if not (item.isSelected() and len(self.selectedItems()) == 1):
                item.setSelected(not item.isSelected())
                if item is self.currentItem() and not item.isSelected():
                    self.setCurrentItem(
                        self.selectedItems()[0], QItemSelectionModel.SelectionFlag.NoUpdate)
            return
        for row in range(1, self.count()) if self.numbered else ():
            if self.transition_place(row).contains(event.position().toPoint()):
                item = self.item_of(self.item(row))
                if item is not None:
                    self.transitionRequested.emit(item, event.globalPosition().toPoint())
                    return
        super().mousePressEvent(event)

    def paintEvent(self, event) -> None:
        super().paintEvent(event)
        if not self.numbered:
            return
        c, p = theme.colors(), QPainter(self.viewport())
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        for row in range(1, self.count()):
            item, place = self.item_of(self.item(row)), QRectF(self.transition_place(row))
            if item is None or not place.intersects(QRectF(self.viewport().rect())):
                continue
            used = item.settings.edit.transition != "none"
            p.setPen(QPen(QColor(c["window"]), 2))
            p.setBrush(QColor(c["accent" if used else "pressed"]))
            m = place.center()
            p.drawPolygon(
                [
                    QPointF(m.x(),
                            m.y() - 9),
                    QPointF(m.x() + 9, m.y()),
                    QPointF(m.x(),
                            m.y() + 9),
                    QPointF(m.x() - 9, m.y())
                ])
            if not used:
                p.setPen(QPen(QColor(c["text"]), 1.6))
                p.drawLine(QPointF(m.x() - 3, m.y()), QPointF(m.x() + 3, m.y()))
                p.drawLine(QPointF(m.x(), m.y() - 3), QPointF(m.x(), m.y() + 3))

    def dragEnterEvent(self, event) -> None:
        if event.source() is self:
            super().dragEnterEvent(event)
        else:
            event.ignore()
