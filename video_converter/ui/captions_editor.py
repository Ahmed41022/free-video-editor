"""The "Edit captions" window: a table of the captions (start, end, text) to fix words, nudge times
or delete a caption. The times are those of the original video, the same as in the subtitle
file."""

from __future__ import annotations

import math
from typing import Callable, Optional

from PySide6.QtCore import QEvent, QModelIndex, QRect, Qt, Signal
from PySide6.QtGui import QCursor, QKeySequence, QShortcut, QTextCursor
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QPlainTextEdit, QPushButton, QStyledItemDelegate, QTableWidget,
    QTableWidgetItem, QWidget,
)

from ..captions import Cue
from ..core import parse_time
from ..i18n import ntr, tr
from . import icons, theme
from .dialogs import Dialog, save_changes
from .parts import Note

ROW_HEIGHT = 44

TIME_COLUMNS = (0, 1)
TEXT_COLUMN, PLAY_COLUMN, DELETE_COLUMN = 2, 3, 4
NEW_LENGTH = 2.0  # seconds: a caption that is added
SHORTEST = 0.3  # seconds: with less room than this none is added
DURATION_MARGIN = 60.0  # a caption may be placed this many seconds past the end of the video


def clock(seconds: float) -> str:
    """A time as the table shows it: m:ss.mmm, or h:mm:ss.mmm from an hour on (0:00.000 for a time
    that isn't a number)."""
    if not math.isfinite(seconds):
        seconds = 0.0
    ms = int(round(max(seconds, 0.0) * 1000))
    hours, rest = divmod(ms, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    return (f"{hours}:{minutes:02d}:" if hours else f"{minutes}:") + f"{rest / 1000:06.3f}"


class _TextDelegate(QStyledItemDelegate):
    """Edits a caption in a box that takes more than one line: Enter finishes, and with Shift it
    starts a new line."""
    finished = Signal()  # with Enter

    def eventFilter(self, editor, event) -> bool:
        if (event.type() == QEvent.Type.KeyPress
                and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)):
            if event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
                editor.insertPlainText("\n")
            else:
                self.commitData.emit(editor)
                self.closeEditor.emit(editor, QStyledItemDelegate.EndEditHint.NoHint)
                self.finished.emit()
            return True
        return super().eventFilter(editor, event)

    def createEditor(self, parent: QWidget, option, index: QModelIndex) -> QWidget:
        editor = QPlainTextEdit(parent)
        editor.setFrameShape(QPlainTextEdit.Shape.NoFrame)
        return editor

    def setEditorData(self, editor: QWidget, index: QModelIndex) -> None:
        editor.setPlainText(index.data(Qt.ItemDataRole.EditRole) or "")
        editor.moveCursor(QTextCursor.MoveOperation.End)  # (nothing chosen: a key adds, only)

    def setModelData(self, editor: QWidget, model, index: QModelIndex) -> None:
        model.setData(index, editor.toPlainText().strip("\n"), Qt.ItemDataRole.EditRole)

    def updateEditorGeometry(self, editor: QWidget, option, index: QModelIndex) -> None:
        editor.setGeometry(option.rect.adjusted(0, 0, 0, max(0, 52 - option.rect.height())))


class _TimeDelegate(QStyledItemDelegate):
    """Times are shown to a tenth of a second; all of it is there while typing."""

    def displayText(self, value, locale) -> str:
        return str(value)[:-2]


class _RowDelegate(QStyledItemDelegate):
    """The pictures at the two ends of a row: play it, and delete it. Delete is only there for the
    row the mouse is on or that is chosen."""

    def __init__(self, table: QTableWidget, name: str, always: bool):
        super().__init__(table)
        self.table, self.name, self.always = table, name, always

    def paint(self, painter, option, index: QModelIndex) -> None:
        super().paint(painter, option, index)
        busy = index.row() in (self.table.hovered, self.table.currentRow())
        if busy or self.always:
            tone = theme.colors()["text" if busy else "faint"]
            place = QRect(0, 0, 18, 18)
            place.moveCenter(option.rect.center())
            icons.icon(self.name, tone, 18).paint(painter, place)


class _Table(QTableWidget):
    """It knows which row the mouse is on."""

    def __init__(self, columns: int):
        super().__init__(0, columns)
        self.hovered = -1
        self.setMouseTracking(True)

    def mouseMoveEvent(self, event) -> None:
        super().mouseMoveEvent(event)
        self._hover(self.rowAt(round(event.position().y())))

    def leaveEvent(self, event) -> None:
        super().leaveEvent(event)
        self._hover(-1)

    def _hover(self, row: int) -> None:
        if row != self.hovered:
            self.hovered = row
            self.viewport().update()


class CaptionsEditor(Dialog):
    """Shows `cues` in a table. After `accept()`, `cues` holds them as edited: in time order, with
    the ones that were deleted gone."""
    cueChosen = Signal(object)  # a row was chosen: show that moment
    playRequested = Signal(object)  # hear the chosen caption

    def __init__(
            self, cues: list[Cue], parent: Optional[QWidget] = None,
            duration: Optional[float] = None, position: Optional[Callable[[], float]] = None):
        super().__init__(
            tr("Edit captions"), parent,
            tr(
                "Click words or times to change them. Enter goes to the next caption. Times are "
                "from the original video, before cuts."))
        self._position = position  # where the playhead is, for a new caption
        self.duration = duration if duration is not None and math.isfinite(
            duration) and duration > 0 else None
        self.resize(760, 540)
        self.cues: list[Cue] = [Cue(c.start, c.end, c.text) for c in cues]
        self._filling = False

        layout = self.body
        self.table = _Table(5)
        self.table.setObjectName("captions")
        self.table.setHorizontalHeaderLabels([tr("From"), tr("To"), tr("Words"), "", ""])
        self.table.horizontalHeader().setDefaultAlignment(
            Qt.AlignmentFlag.AlignLeading | Qt.AlignmentFlag.AlignVCenter)
        self.table.setShowGrid(False)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setEditTriggers(
            QAbstractItemView.EditTrigger.DoubleClicked
            | QAbstractItemView.EditTrigger.EditKeyPressed)
        words = _TextDelegate(self.table)
        words.finished.connect(self._next, Qt.ConnectionType.QueuedConnection)
        for column in TIME_COLUMNS:
            self.table.setItemDelegateForColumn(column, _TimeDelegate(self.table))
        self.table.setItemDelegateForColumn(TEXT_COLUMN, words)
        self.table.setItemDelegateForColumn(PLAY_COLUMN, _RowDelegate(self.table, "play", True))
        self.table.setItemDelegateForColumn(
            DELETE_COLUMN, _RowDelegate(self.table, "trash", False))
        self.table.verticalHeader().setVisible(False)
        self.table.verticalHeader().setMinimumSectionSize(ROW_HEIGHT)
        header = self.table.horizontalHeader()
        header.setHighlightSections(False)
        for column, width in ((0, 84), (1, 84), (PLAY_COLUMN, 36), (DELETE_COLUMN, 36)):
            header.setSectionResizeMode(column, QHeaderView.ResizeMode.Fixed)
            self.table.setColumnWidth(column, width)
        header.setSectionResizeMode(TEXT_COLUMN, QHeaderView.ResizeMode.Stretch)
        header.moveSection(PLAY_COLUMN, 0)  # (it is the first that is seen)
        self.table.itemChanged.connect(self._changed)
        self.table.cellClicked.connect(self._clicked)
        layout.addWidget(self.table, 1)

        self.message = Note()
        self.message.setObjectName("error")
        self.message.hide()
        layout.addWidget(self.message)
        self.add_button = QPushButton()
        self.add_button.setAutoDefault(False)
        self.add_button.setVisible(position is not None)
        self.add_button.clicked.connect(self.add)
        layout.addWidget(self.add_button, 0, Qt.AlignmentFlag.AlignLeft)
        remove = QShortcut(QKeySequence(Qt.Key.Key_Delete), self.table)
        remove.setContext(Qt.ShortcutContext.WidgetShortcut)
        remove.activated.connect(self.delete_selected)

        self.count_label = self.foot_words
        self.save_button = self.foot(tr("Save"))
        self.save_button.setDefault(False)  # Enter is for the captions
        self.save_button.setAutoDefault(False)
        self.save_button.clicked.connect(self.accept)

        self._fill()
        self._before = [(c.start, c.end, c.text) for c in self.cues]
        self.table.itemSelectionChanged.connect(self._chosen)
        self.table.itemSelectionChanged.connect(self._update_buttons)
        self._update_buttons()

    # ----- the table -----------------------------------------------------------

    def _fill(self) -> None:
        self._filling = True
        try:
            self.table.setRowCount(len(self.cues))
            for row, cue in enumerate(self.cues):
                self.table.setItem(row, 0, QTableWidgetItem(clock(cue.start)))
                self.table.setItem(row, 1, QTableWidgetItem(clock(cue.end)))
                self.table.setItem(row, TEXT_COLUMN, QTableWidgetItem(cue.text))
                for column, name in ((PLAY_COLUMN, tr("Play this caption")),
                                     (DELETE_COLUMN, tr("Delete caption"))):
                    button = QTableWidgetItem()
                    button.setFlags(Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
                    button.setToolTip(name)
                    button.setData(Qt.ItemDataRole.AccessibleTextRole, name)
                    self.table.setItem(row, column, button)
            self.table.resizeRowsToContents()
        finally:
            self._filling = False

    def _clicked(self, row: int, column: int) -> None:
        if column <= TEXT_COLUMN:
            self.table.editItem(self.table.item(row, column))
            box = self.table.findChild(QPlainTextEdit)
            if column == TEXT_COLUMN and box is not None:  # the cursor is where the mouse is
                box.setTextCursor(
                    box.cursorForPosition(box.viewport().mapFromGlobal(QCursor.pos())))
        elif column == PLAY_COLUMN:
            self.playRequested.emit(self.cues[row])
        elif column == DELETE_COLUMN:
            self._delete([row])

    def _next(self) -> None:
        """On to the words of the next caption."""
        row = self.table.currentRow() + 1
        if 0 < row < self.table.rowCount():
            self.table.setCurrentCell(row, TEXT_COLUMN)
            self.table.editItem(self.table.item(row, TEXT_COLUMN))

    def add(self) -> None:
        """A new caption after the chosen one (or at the playhead), to be typed at once. It ends
        before the next one starts."""
        chosen = self._cue_at_selection()
        if chosen is not None:
            start = chosen.end
        else:
            start = max(self._position() if self._position is not None else 0.0, 0.0)
        inside = chosen is None and any(c.start <= start < c.end for c in self.cues)
        later = [c.start for c in self.cues if c is not chosen and c.end > start]
        end = min([start + NEW_LENGTH, *later, *([self.duration] if self.duration else [])])
        if inside or end - start < SHORTEST:
            self.message.setText(tr("There is no room for a caption there."))
            self.message.show()
            return
        self.message.hide()
        cue = Cue(start, end, "")
        self.cues.append(cue)
        self.cues.sort(key=lambda c: (c.start, c.end))
        self._fill()
        row = next(n for n, known in enumerate(self.cues) if known is cue)
        self.table.setCurrentCell(row, TEXT_COLUMN)
        self.table.editItem(self.table.item(row, TEXT_COLUMN))
        self._update_buttons()

    def _changed(self, item: QTableWidgetItem) -> None:
        if self._filling or item.column() > TEXT_COLUMN:
            return
        row, column = item.row(), item.column()
        cue = self.cues[row]
        if column == TEXT_COLUMN:
            cue.text = item.text().strip("\n")
            self.table.resizeRowToContents(row)
            self.message.hide()
            return
        try:
            value = parse_time(item.text())
            if value is None or not self._allowed(value):
                raise ValueError(tr("Type a time such as 1:23.5 or 83.5"))
        except ValueError as exc:
            self._reject_time(item, cue, column, str(exc))
            return
        start, end = (value, cue.end) if column == 0 else (cue.start, value)
        if column == 0 and end <= start:
            end = start + (
                cue.end - cue.start)  # moved past its end: the whole caption moves later
            if not self._allowed(end):
                self._reject_time(item, cue, column, tr("Type a time such as 1:23.5 or 83.5"))
                return
            self._show_time(self.table.item(item.row(), 1), end)
        if end <= start:
            self._reject_time(item, cue, column, tr("A caption has to end after it starts."))
            return
        cue.start, cue.end = start, end
        self.message.hide()
        self._show_time(item, value)

    def _allowed(self, seconds: float) -> bool:
        """Whether a typed time makes sense: a real, non-negative number, not far past the end of
        the video."""
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or seconds < 0:
            return False
        return self.duration is None or seconds <= self.duration + DURATION_MARGIN

    def _reject_time(self, item: QTableWidgetItem, cue: Cue, column: int, why: str) -> None:
        self.message.setText(why)
        self.message.show()
        self._show_time(item, cue.start if column == 0 else cue.end)

    def _show_time(self, item: QTableWidgetItem, seconds: float) -> None:
        self._filling = True
        try:
            item.setText(clock(seconds))
        finally:
            self._filling = False

    def selected_rows(self) -> list[int]:
        return sorted({index.row() for index in self.table.selectedIndexes()})

    def delete_selected(self) -> None:
        self._delete(self.selected_rows())

    def _delete(self, rows: list[int]) -> None:
        for row in reversed(rows):
            del self.cues[row]
            self.table.removeRow(row)
        self.message.hide()
        self._update_buttons()

    def _cue_at_selection(self) -> Optional[Cue]:
        rows = self.selected_rows()
        return self.cues[rows[0]] if rows and rows[0] < len(self.cues) else None

    def _chosen(self) -> None:
        cue = self._cue_at_selection()
        if cue is not None:
            self.cueChosen.emit(cue)

    @property
    def changed(self) -> bool:
        return [(c.start, c.end, c.text) for c in self.cues] != self._before

    def reject(self) -> None:
        """Cancel, Esc or the window's cross: work is never thrown away without asking."""
        if self.changed:
            answer = save_changes(self, tr("You changed the captions."))
            if answer == "save":
                self.accept()
            if answer != "drop":
                return
        super().reject()

    def _update_buttons(self) -> None:
        chosen = self._cue_at_selection() is not None
        self.add_button.setText(
            tr("Add a caption after this one") if chosen else tr("Add a caption here"))
        self.add_button.setToolTip("" if chosen else tr("A new caption where the playhead is"))
        count = len(self.cues)
        self.count_label.setText(ntr(count, "{n} caption", "{n} captions"))

    def accept(self) -> None:
        # A time that isn't a real number can never be stored (the cells check it), but never write
        # one either.
        self.cues = sorted(
            (
                c for c in self.cues
                if c.text.strip() and math.isfinite(c.start) and math.isfinite(c.end)),
            key=lambda c: (c.start, c.end))
        super().accept()
