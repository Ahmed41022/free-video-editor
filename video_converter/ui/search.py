"""Find anything: type a word, and every tool and setting with it is there to press Enter on."""

from __future__ import annotations

import unicodedata
from dataclasses import dataclass
from typing import Callable, Optional

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog, QLineEdit, QListWidget, QListWidgetItem, QVBoxLayout, QWidget,
)

from ..i18n import tr
from . import icons


@dataclass
class Entry:
    name: str  # as it is shown
    words: str  # other words people use for it, in both languages
    icon: str
    run: Callable[[], None]


def plain(text: str) -> str:
    """`text` for comparing: no capitals, no accents, no Arabic vowel marks, one kind of alef."""
    text = unicodedata.normalize("NFKD", text.casefold())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return text.translate(str.maketrans("أإآٱىة", "ااااية".replace("ية", "يه")))


def rank(entry: Entry, asked: str) -> Optional[int]:
    """How well `entry` answers (0 = best), or None when it doesn't: every word that was typed has
    to be the start of one of its words, or be inside its name."""
    name, words = plain(entry.name), plain(f"{entry.name} {entry.words}").split()
    typed = plain(asked).split()
    if not all(any(w.startswith(t) for w in words) or t in name for t in typed):
        return None
    if not typed or name.startswith(" ".join(typed)):
        return 0
    return 1 if all(t in name for t in typed) else 2


class SearchWindow(QDialog):

    def __init__(self, entries: list[Entry], parent: Optional[QWidget] = None):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("search")
        self.entries = entries
        self.chosen: Optional[Entry] = None
        self.setFixedWidth(460)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 12, 12, 12)
        self.box = QLineEdit()
        self.box.setPlaceholderText(tr("Find a tool or a setting, like “mp3” or “blur”"))
        self.box.setAccessibleName(tr("Find anything"))
        self.box.textChanged.connect(self.show_matches)
        self.box.installEventFilter(self)
        column.addWidget(self.box)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.itemClicked.connect(lambda _item: self.accept())
        column.addWidget(self.list)
        self.show_matches("")
        self.box.setFocus()

    def show_matches(self, text: str) -> None:
        self.list.clear()
        found = [(r, n, e) for n, e in enumerate(self.entries) if (r := rank(e, text)) is not None]
        for _, n, entry in sorted(found, key=lambda f: f[:2]):
            item = QListWidgetItem(icons.icon(entry.icon), entry.name)
            item.setData(Qt.ItemDataRole.UserRole, n)
            self.list.addItem(item)
        if not found:
            item = QListWidgetItem(tr("Nothing found. Try another word, like “trim” or “music”."))
            item.setFlags(Qt.ItemFlag.NoItemFlags)
            self.list.addItem(item)
        self.list.setCurrentRow(0)
        # As high as what was found, up to nine lines.
        line = max(self.list.sizeHintForRow(0), 20)
        self.list.setFixedHeight(line * min(self.list.count(), 9) + 4)
        self.adjustSize()

    def eventFilter(self, obj, event) -> bool:
        if obj is self.box and event.type() == QEvent.Type.KeyPress:
            step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1}.get(event.key())
            if step and self.list.count():
                self.list.setCurrentRow((self.list.currentRow() + step) % self.list.count())
                return True
            if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
                self.accept()
                return True
        return super().eventFilter(obj, event)

    def accept(self) -> None:
        item = self.list.currentItem()
        n = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if n is None:
            return
        self.chosen = self.entries[n]
        super().accept()
