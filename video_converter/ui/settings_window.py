"""The Settings window: what isn't about one video. Every change counts at once."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QGridLayout, QHBoxLayout, QLabel, QListWidget, QPushButton,
    QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from ..i18n import N_, tr
from .parts import faint, rule

PAGES = (
    ("general", N_("General")), ("exports", N_("Exports")), ("previews", N_("Previews")),
    ("captions", N_("Captions")), ("keys", N_("Keyboard shortcuts")))

# What the keys do: (keys, what).
SHORTCUTS = (
    ("Space", N_("Play and pause")), ("J, L", N_("Back and forward 5 seconds")),
    ("← →", N_("One frame back and forward (with Shift: one second)")),
    ("Home", N_("Go to the start")), ("I, O",
                                      N_("Start and end the video here")), ("S", N_("Split here")),
    ("X", N_("Cut out the marked part or this piece")), ("B", N_("Show the finished picture")),
    ("Ctrl+wheel", N_("Look closer at the timeline")), ("Ctrl+Z, Ctrl+Y", N_("Undo and redo")),
    ("Ctrl+O", N_("Add files")), ("Ctrl+A",
                                  N_("Select all files (in the list)")), ("Ctrl+E", N_("Export")),
    ("Ctrl+K", N_("Find anything")), ("Ctrl+Shift+S",
                                      N_("Save this picture")), ("Ctrl+,", N_("Settings")))


class SettingsWindow(QDialog):

    def __init__(self, page: str = "general", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Settings"))
        self.resize(720, 480)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 12, 12, 12)
        row.setSpacing(12)
        self.names = QListWidget()
        self.names.setFixedWidth(180)
        self.names.addItems([tr(name) for _, name in PAGES])
        self.stack = QStackedWidget()
        self.columns: dict[str, QVBoxLayout] = {}
        for key, _ in PAGES:
            body = QWidget()
            column = self.columns[key] = QVBoxLayout(body)
            column.setContentsMargins(8, 4, 8, 8)
            column.setSpacing(12)
            area = QScrollArea()
            area.setWidgetResizable(True)
            area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            area.setWidget(body)
            self.stack.addWidget(area)
        row.addWidget(self.names)
        row.addWidget(self.stack, 1)
        self.names.currentRowChanged.connect(self.stack.setCurrentIndex)
        self.names.setCurrentRow([key for key, _ in PAGES].index(page))
        keys = QGridLayout()
        keys.setHorizontalSpacing(24)
        keys.setVerticalSpacing(8)
        for n, (combination, what) in enumerate(SHORTCUTS):
            label = QLabel(combination)
            label.setObjectName("heading")
            label.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
            keys.addWidget(label, n, 0)
            keys.addWidget(QLabel(tr(what)), n, 1)
        keys.setColumnStretch(1, 1)
        self.columns["keys"].addLayout(keys)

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
        name = QLabel(text)
        name.setWordWrap(True)
        press = QPushButton(label)
        press.clicked.connect(pressed)
        row.addWidget(name, 1)
        row.addWidget(press)
        return name, press, self._add(page, holder, hint)

    def note(self, page: str, text: str) -> None:
        self.columns[page].addWidget(faint(text))

    def _add(self, page: str, widget: QWidget, hint: str) -> Optional[QLabel]:
        column = self.columns[page]
        if column.count():
            column.addWidget(rule())
        column.addWidget(widget)
        if hint and hint != getattr(widget, "text", lambda: "")():
            label = faint(hint)
            column.addWidget(label)
            return label
        return None

    def finish(self) -> None:
        for column in self.columns.values():
            column.addStretch(1)
