"""What is in the place of the picture when there is none: why, and what can be done about it."""

from __future__ import annotations

from PySide6.QtCore import QRect, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from ..i18n import N_, tr
from . import icons, theme
from .parts import Note

# State: (picture, title, line). (What is said about one file comes from the window.)
STATES = {
    "none": ("add", N_("Drop your videos here"), N_("Videos, photos or sound.")),
    "sound": (
        "music", N_("This file is only sound"),
        N_("You can cut it, change how it sounds and save it as an MP3.")),
    "broken": ("warning", N_("This file can't be read"), ""),
    "loading": ("", N_("Loading…"), ""),
}


class Sign(QWidget):
    """A picture in a circle."""

    def __init__(self):
        super().__init__()
        self.name, self.bad = "add", False
        self.setFixedSize(64, 64)

    def paintEvent(self, event) -> None:
        c, painter = theme.DARK, QPainter(self)  # what is behind it is dark in both themes
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(c["raised" if self.bad else "tint"]))
        painter.drawEllipse(self.rect())
        place = QRect(0, 0, 32, 32)
        place.moveCenter(self.rect().center())
        icons.icon(self.name, c["danger" if self.bad else "tint_text"], 32).paint(painter, place)


class Nothing(QWidget):
    """One block in the middle: a picture, a title, a line, and buttons."""
    filesRequested = Signal()
    folderRequested = Signal()
    removeRequested = Signal()
    revealRequested = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.state = ""
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 16, 16, 16)
        column.setSpacing(0)
        center = Qt.AlignmentFlag.AlignHCenter
        self.sign = Sign()
        self.title, self.line = QLabel(), Note()
        self.title.setObjectName("nothingTitle")
        self.line.setObjectName("nothingLine")
        for label in (self.title, self.line):
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addStretch(1)
        column.addWidget(self.sign, 0, center)
        column.addSpacing(16)
        column.addWidget(self.title)
        column.addSpacing(6)
        column.addWidget(self.line)
        column.addSpacing(16)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        self.buttons: dict[str, QPushButton] = {}
        for key, text, signal in (("files", tr("Choose files"), self.filesRequested),
                                  ("folder", tr("Choose a folder"), self.folderRequested),
                                  ("remove", tr("Remove from the list"), self.removeRequested),
                                  ("reveal", tr("Show in folder"), self.revealRequested)):
            button = self.buttons[key] = QPushButton(text)
            button.setMinimumHeight(36)
            button.clicked.connect(signal)
            row.addWidget(button)
        self.buttons["files"].setObjectName("primary")
        row.addStretch(1)
        column.addLayout(row)
        column.addStretch(1)
        self.hide()

    def show_state(self, state: str, line: str = "", there: bool = True) -> None:
        """`line` is said instead of the state's own; `there` is whether the file exists."""
        self.state = state
        name, title, words = STATES[state]
        self.sign.name, self.sign.bad = name or "add", state == "broken"
        self.sign.setVisible(bool(name))
        self.sign.update()
        self.title.setText(tr(title))
        self.line.setText(line or (tr(words) if words else ""))
        self.line.setVisible(bool(self.line.text()))
        shown = {"none": ("files", "folder"), "broken": ("remove", "reveal")}.get(state, ())
        for key, button in self.buttons.items():
            button.setVisible(key in shown and (there or key != "reveal"))
        self.show()
