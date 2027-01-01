"""The Settings window: what isn't about one video. Every change counts at once."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import QEvent, QSize, Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QPushButton, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from ..i18n import N_, tr
from . import icons
from .parts import Note, faint, lead, rule

PAGES = (  # key, picture, name
    ("general", "settings", N_("General")), ("video", "film", N_("Video")),
    ("captions", "captions", N_("Captions")), ("keys", "keyboard", N_("Keyboard shortcuts")))

# What the keys do: (heading, ((keys, what), ...)).
SHORTCUTS = (
    (
        N_("Play"), (
            ("Space", N_("Play and pause")), ("J, L", N_("Back and forward 5 seconds")),
            ("← →", N_("One frame back and forward (with Shift: one second)")),
            ("Home", N_("Go to the start")), ("B", N_("Show the finished picture")),
            ("Ctrl+wheel", N_("Look closer at the timeline")))), (
                N_("Cut"), (
                    ("I, O", N_("Start and end the video here")), ("S", N_("Split here")),
                    ("X", N_("Cut out the marked part or this piece")),
                    ("Ctrl+Z, Ctrl+Y", N_("Undo and redo")))),
    (
        N_("The app"), (
            ("Ctrl+O", N_("Add files")), ("Ctrl+A", N_("Select all files (in the list)")),
            ("Ctrl+E", N_("Export")), ("Ctrl+K", N_("Find anything")),
            ("Ctrl+Shift+S", N_("Save this picture")), ("Ctrl+,", N_("Settings")))))


class SettingsWindow(QDialog):

    def __init__(self, page: str = "general", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Settings"))
        self.resize(760, 520)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 16, 12, 16)
        row.setSpacing(0)
        self.names = QListWidget()
        self.names.setObjectName("pages")
        self.names.setFixedWidth(190)
        self.names.setIconSize(QSize(18, 18))
        self.stack = QStackedWidget()
        self.columns: dict[str, QVBoxLayout] = {}
        for key, icon, name in PAGES:
            line = QListWidgetItem(tr(name))
            line.setSizeHint(QSize(150, 36))
            self.names.addItem(line)
            body = QWidget()
            column = self.columns[key] = QVBoxLayout(body)
            column.setContentsMargins(24, 4, 12, 8)
            column.setSpacing(0)
            title = QLabel(tr(name))
            title.setObjectName("windowTitle")
            column.addWidget(title)
            column.addSpacing(20)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(body)
            self.stack.addWidget(area)
        self._draw_icons()
        self._started: set[str] = set()  # the pages that have a setting already
        row.addWidget(self.names)
        row.addWidget(self.stack, 1)
        self.names.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.names.setCurrentRow([key for key, *_ in PAGES].index(page))
        self._add_keys()

    def _draw_icons(self) -> None:
        for n, (_, icon, _) in enumerate(PAGES):
            self.names.item(n).setIcon(icons.icon(icon))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and hasattr(self, "_started"):
            self._draw_icons()  # the colors were changed right here

    def _add_keys(self) -> None:
        column = self.columns["keys"]
        for n, (heading, lines) in enumerate(SHORTCUTS):
            if n:
                column.addSpacing(20)
            label = QLabel(tr(heading))
            label.setObjectName("heading")
            column.addWidget(label)
            column.addSpacing(8)
            grid = QGridLayout()
            grid.setHorizontalSpacing(20)
            grid.setVerticalSpacing(8)
            grid.setColumnMinimumWidth(0, 120)
            grid.setColumnStretch(1, 1)
            for row, (combination, what) in enumerate(lines):
                holder = QWidget()
                keys = QHBoxLayout(holder)
                keys.setContentsMargins(0, 0, 0, 0)
                keys.setSpacing(4)
                # (the comma in "J, L" is between two keys, in "Ctrl+," it is one)
                for key in combination.split():
                    key = key.rstrip(",") if len(key) > 1 and not key.endswith("+,") else key
                    box = QLabel(key)
                    box.setObjectName("key")
                    box.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
                    keys.addWidget(box)
                # (J before L, also in a language that runs the other way)
                holder.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
                keys.insertStretch(0 if self.isRightToLeft() else -1, 1)
                grid.addWidget(holder, row, 0)
                words = Note(tr(what))
                grid.addWidget(words, row, 1)
            column.addLayout(grid)

    def switch(self, page: str, action, hint: str = "") -> QCheckBox:
        """A tick box for a QAction that can be on or off."""
        box = QCheckBox(action.text())
        box.setChecked(action.isChecked())
        box.toggled.connect(action.setChecked)
        action.toggled.connect(box.setChecked)
        self._add(page, box, hint or action.toolTip())
        return box

    def choice(
            self, page: str, name: str, options: list[tuple[str, str]], current: str,
            chosen: Callable[[str], None], hint: str = "") -> QComboBox:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(QLabel(name))
        row.addStretch(1)
        box = QComboBox()
        box.setMinimumWidth(190)
        box.setAccessibleName(name)
        for key, label in options:
            box.addItem(label, key)
        box.setCurrentIndex(max(box.findData(current), 0))
        box.activated.connect(lambda _index: chosen(box.currentData()))
        row.addWidget(box)
        self._add(page, holder, hint)
        return box

    def button(
            self, page: str, text: str, label: str, pressed: Callable[[], None],
            hint: str = "") -> tuple[QLabel, QPushButton, Optional[QLabel]]:
        holder = QWidget()
        row = QHBoxLayout(holder)
        row.setContentsMargins(0, 0, 0, 0)
        name = lead(Note(text))
        press = QPushButton(label)
        press.clicked.connect(pressed)
        row.addWidget(name, 1)
        row.addWidget(press)
        return name, press, self._add(page, holder, hint)

    def note(self, page: str, text: str) -> None:
        """A few words that are about the whole page."""
        self.columns[page].addWidget(faint(text))
        self.columns[page].addSpacing(20)

    def add(self, page: str, widget: QWidget) -> None:
        """A row of its own kind."""
        self._add(page, widget, "")

    def remark(self, page: str, text: str) -> None:
        """A line in the place of a setting that can't be used here."""
        self._add(page, faint(text), "")

    def _add(self, page: str, widget: QWidget, hint: str) -> Optional[QLabel]:
        column = self.columns[page]
        if page in self._started:
            column.addSpacing(16)
            column.addWidget(rule())
            column.addSpacing(16)
        self._started.add(page)
        column.addWidget(widget)
        if hint and hint != getattr(widget, "text", lambda: "")():
            label = faint(hint)
            if isinstance(widget, QCheckBox):  # below its words, not below the box
                rtl = self.isRightToLeft()
                label.setContentsMargins(0 if rtl else 30, 0, 30 if rtl else 0, 0)
            column.addSpacing(4)
            column.addWidget(label)
            return label
        return None

    def finish(self) -> None:
        for column in self.columns.values():
            column.addStretch(1)
