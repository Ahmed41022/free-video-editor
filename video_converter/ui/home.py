"""The start page: a place to drop files, quick jobs, and the recent work."""

from __future__ import annotations

import html
from typing import Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QImageReader, QPixmap
from PySide6.QtWidgets import (
    QFrame, QGridLayout, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from ..i18n import N_, is_rtl, isolate, join_parts, ntr, tr
from ..projects import ProjectInfo, Recovery, format_date, format_date_time
from . import icons
from .parts import Flow, icon_button, repolish

CARD_WIDTH = 220
CARD_HEIGHT = 176
NEWEST = 5  # how much of the recent work is shown at first
THUMB_SIZE = QSize(200, 112)  # a card's picture is never bigger, so 50 cards stay small in memory
BATCH = 6  # project cards made per turn of the event loop, so the page stays responsive


class CardGrid(QWidget):
    """Cards in rows: as many to a row as fit, laid out again when the width changes."""

    def __init__(self, card_width: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.card_width = card_width
        self.cards: list[QWidget] = []
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setSpacing(12)
        self._columns = 0

    def add(self, card: QWidget) -> None:
        self.cards.append(card)
        self._place(card, len(self.cards) - 1)

    def clear(self) -> None:
        for card in self.cards:
            self._grid.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.cards = []

    def _per_row(self) -> int:
        return max(1, (self.width() + self._grid.spacing()) // (self.card_width + 12))

    def _place(self, card: QWidget, index: int) -> None:
        columns = self._columns or self._per_row()
        self._grid.setColumnStretch(columns, 1)  # the cards stay together at the start of a row
        self._grid.addWidget(
            card, index // columns, index % columns,
            Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeading)

    def minimumSizeHint(self) -> QSize:
        # One card wide: the number of cards to a row follows the width, so the page (and with it
        # the window) is never held wider than it is by the row it had before.
        return QSize(self.card_width, super().minimumSizeHint().height())

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        columns = self._per_row()
        if columns != self._columns and self.cards:
            for card in self.cards:
                self._grid.removeWidget(card)
            for column in range(max(self._columns, columns) + 1):
                self._grid.setColumnStretch(column, 0)
            self._columns = columns
            self._grid.setColumnStretch(columns, 1)  # the cards stay together at the start
            for index, card in enumerate(self.cards):
                self._place(card, index)
            self._grid.invalidate()
            self.updateGeometry()
        self._columns = columns


class Text(QLabel):
    """A label for the home page. In a right-to-left language its paragraph is right to left
    whatever its first letter is (Qt takes the direction of a plain label's text from its first
    strong character, so one that starts with "MP4" ran left to right), and it is laid out by
    Qt's rich-text engine: the plain-text one pushes every wrapped line a space's width out of
    place, which cut the last letters off at the edge. `plain` is the text as given."""

    def __init__(self, text: str = "", parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.plain = ""
        self.set_plain(text)

    def set_plain(self, text: str) -> None:
        self.plain = text
        if is_rtl():
            self.setTextFormat(Qt.TextFormat.RichText)
            self.setText(f'<div dir="rtl">{html.escape(text)}</div>')
        else:
            self.setTextFormat(Qt.TextFormat.PlainText)
            self.setText(text)


def _label(text: str, name: str = "", wrap: bool = False) -> Text:
    label = Text(text)
    if name:
        label.setObjectName(name)
    label.setWordWrap(wrap)
    label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return label


class ProjectCard(QPushButton):
    """A piece of work: its picture, its name and when it was last changed. Clicking it opens
    it."""
    renameRequested = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, info: ProjectInfo, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.info = info
        self.setObjectName("card")
        self.setFixedSize(CARD_WIDTH, CARD_HEIGHT)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 10, 6, 8)
        layout.setSpacing(6)
        self.picture = _label("")
        self.picture.setObjectName("cardPicture")
        self.picture.setFixedSize(THUMB_SIZE)
        self.picture.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.load_picture()
        layout.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignLeading)
        row = QHBoxLayout()
        row.setSpacing(4)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.title = _label("", "cardTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.title.set_plain(
            self.title.fontMetrics().elidedText(
                info.name, Qt.TextElideMode.ElideRight, CARD_WIDTH - 60))
        words.addWidget(self.title)
        self.date = _label(
            join_parts(
                [
                    ntr(info.file_count, "{n} file", "{n} files"),
                    *([isolate(format_date(info.saved))] if info.saved else [])
                ]), "muted")
        words.addWidget(self.date)
        row.addLayout(words, 1)
        self.more_button = icon_button("more", tr("Rename or delete"))
        self.more_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self)
        menu.addAction(tr("Rename"), lambda: self.renameRequested.emit(info.id))
        menu.addAction(tr("Delete"), lambda: self.deleteRequested.emit(info.id))
        self.more_button.setMenu(menu)
        row.addWidget(self.more_button)
        layout.addLayout(row)
        self.setToolTip(f"{info.name}\n{format_date_time(info.saved)}")
        self.setAccessibleName(info.name)

    def sizeHint(self) -> QSize:
        return QSize(CARD_WIDTH, CARD_HEIGHT)

    def load_picture(self) -> None:
        """Read the small picture the project keeps, already shrunk to the size shown."""
        if self.info.thumbnail is None:
            self.picture.setPixmap(icons.icon("film", size=40).pixmap(40, 40))
            return
        reader = QImageReader(str(self.info.thumbnail))
        size = reader.size()
        if size.isValid():
            reader.setScaledSize(size.scaled(THUMB_SIZE, Qt.AspectRatioMode.KeepAspectRatio))
        image = reader.read()
        if image.isNull():
            self.picture.setPixmap(icons.icon("film", size=40).pixmap(40, 40))
        else:
            self.picture.setPixmap(QPixmap.fromImage(image))


class RecoveryRow(QFrame):
    """Work that a run which didn't end cleanly left behind."""
    recoverRequested = Signal(object)
    discardRequested = Signal(object)

    def __init__(self, recovery: Recovery, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.recovery = recovery
        self.setObjectName("section")
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 8, 12, 8)
        text = tr("Recover the work from {date}", date=isolate(format_date_time(recovery.saved)))
        self.label = Text(text)
        self.label.setObjectName("cardTitle")
        row.addWidget(self.label, 1)
        row.addWidget(Text(ntr(recovery.file_count, "{n} file", "{n} files")), 0)
        self.recover_button = QPushButton(tr("Recover"))
        self.recover_button.setObjectName("primary")
        self.recover_button.clicked.connect(lambda: self.recoverRequested.emit(recovery))
        self.discard_button = QPushButton(tr("Discard"))
        self.discard_button.clicked.connect(lambda: self.discardRequested.emit(recovery))
        row.addWidget(self.recover_button)
        row.addWidget(self.discard_button)


# The six things people come for most: key, picture, name.
QUICK_JOBS = (
    ("phone", "phone", N_("Fix for my phone")), ("vertical", "crop", N_("Make it vertical")),
    ("smaller", "size", N_("Make it smaller")), ("cut", "scissors", N_("Cut it")),
    ("captions", "captions", N_("Add captions")), ("sound", "music", N_("Get the sound")))


class HomePage(QScrollArea):
    """A place to drop files, six quick jobs, and the recent work."""
    filesRequested = Signal()
    folderRequested = Signal()
    jobChosen = Signal(str)  # a QUICK_JOBS key
    openProjectRequested = Signal(str)
    renameProjectRequested = Signal(str)
    deleteProjectRequested = Signal(str)
    recoverRequested = Signal(object)
    discardRecoveryRequested = Signal(object)
    backToEditorRequested = Signal()
    showProjectsRequested = Signal(bool)  # the Hide / Show links

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("home")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        outer = QVBoxLayout(content)
        outer.setContentsMargins(40, 16, 40, 24)
        outer.setSpacing(16)

        self.recovery_box = QWidget()
        self.recovery_layout = QVBoxLayout(self.recovery_box)
        self.recovery_layout.setContentsMargins(0, 0, 0, 0)
        self.recovery_layout.setSpacing(6)
        self.recovery_box.hide()
        outer.addWidget(self.recovery_box)

        self.drop = QFrame()
        self.drop.setObjectName("drop")
        self.drop.setMinimumHeight(330)
        box = QVBoxLayout(self.drop)
        box.setContentsMargins(24, 28, 24, 28)
        box.setSpacing(14)
        box.addStretch(1)
        center = Qt.AlignmentFlag.AlignHCenter
        title = Text(tr("Drop a video here"))
        title.setObjectName("homeTitle")
        title.setAlignment(Qt.AlignmentFlag.AlignCenter)
        box.addWidget(title, 0, center)
        note = Text(tr("Videos, photos or sound. They stay on this PC; nothing is uploaded."))
        note.setObjectName("muted")
        note.setAlignment(Qt.AlignmentFlag.AlignCenter)
        note.setWordWrap(True)
        box.addWidget(note)
        row = QHBoxLayout()
        row.setSpacing(10)
        row.addStretch(1)
        self.files_button = QPushButton(tr("Choose files"))
        self.files_button.setObjectName("primary")
        self.files_button.clicked.connect(self.filesRequested)
        self.folder_button = QPushButton(tr("Choose a folder"))
        self.folder_button.clicked.connect(self.folderRequested)
        self.back_button = QPushButton()
        self.back_button.clicked.connect(self.backToEditorRequested)
        self.back_button.hide()
        for button in (self.files_button, self.folder_button, self.back_button):
            button.setMinimumHeight(40)
            row.addWidget(button)
        row.addStretch(1)
        box.addLayout(row)
        jobs = QWidget()
        flow = Flow(jobs, spacing=10, centered=True)
        self.job_buttons: dict[str, QPushButton] = {}
        for key, icon, name in QUICK_JOBS:
            button = self.job_buttons[key] = QPushButton(tr(name))
            button.setObjectName("pill")
            button.setProperty("iconName", icon)
            button.setIcon(icons.beside_text(icon))
            button.setIconSize(QSize(24, 18))
            button.clicked.connect(lambda _=False, key=key: self.jobChosen.emit(key))
            flow.addWidget(button)
        box.addSpacing(10)
        box.addWidget(jobs)
        box.addStretch(1)
        outer.addWidget(self.drop, 1)

        self.projects_header = QWidget()
        row = QHBoxLayout(self.projects_header)
        row.setContentsMargins(0, 0, 0, 0)
        heading = Text(tr("Carry on with"))
        heading.setObjectName("panelTitle")
        row.addWidget(heading)
        row.addStretch(1)
        self.all_button = QPushButton(tr("See all"))
        self.all_button.setObjectName("link")
        self.all_button.clicked.connect(self.show_all)
        row.addWidget(self.all_button)
        self.hide_button = QPushButton(tr("Hide"))
        self.hide_button.setObjectName("link")
        self.hide_button.setToolTip(
            tr("Hide your recent work on this page. Nothing is deleted; you can show it again."))
        self.hide_button.clicked.connect(lambda: self.showProjectsRequested.emit(False))
        row.addWidget(self.hide_button)
        outer.addWidget(self.projects_header)
        self.project_grid = CardGrid(CARD_WIDTH)
        outer.addWidget(self.project_grid)
        self.show_button = QPushButton(tr("Show my recent work"))
        self.show_button.setObjectName("link")
        self.show_button.clicked.connect(lambda: self.showProjectsRequested.emit(True))
        self.show_button.hide()
        outer.addWidget(self.show_button, 0, Qt.AlignmentFlag.AlignLeft)

        self.projects_shown = True
        self.everything = False  # all of the recent work, not only the newest
        self.project_cards: list[ProjectCard] = []
        self._projects: list[ProjectInfo] = []
        self._known: list[ProjectInfo] = []
        self._timer = QTimer(self, singleShot=True, interval=0, timeout=self._make_batch)

    def set_drop_target(self, on: bool) -> None:
        """Files are being dragged over the window."""
        self.drop.setProperty("over", on)
        repolish(self.drop)

    @property
    def loading(self) -> bool:
        """Whether cards are still being made."""
        return bool(self._projects)

    def finish(self) -> None:
        """Make every card now (the page normally makes them a few at a time)."""
        while self.loading:
            self._make_batch()

    def set_work(self, name: Optional[str]) -> None:
        """Offer a way back to the work that is open (`name`, or "" when it has none yet); None
        means there is none."""
        self.back_button.setVisible(name is not None)
        if name is not None:
            self.back_button.setText(
                tr("Back to {name}", name=isolate(name)) if name else tr("Back to editing"))

    def set_recoveries(self, recoveries: list[Recovery]) -> None:
        while self.recovery_layout.count():
            item = self.recovery_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        for recovery in recoveries:
            row = RecoveryRow(recovery)
            row.recoverRequested.connect(self.recoverRequested)
            row.discardRequested.connect(self.discardRecoveryRequested)
            self.recovery_layout.addWidget(row)
        self.recovery_box.setVisible(bool(recoveries))

    def set_projects_shown(self, shown: bool) -> None:
        """Show the recent work, or only a way to bring it back. Nothing on disk changes."""
        self.projects_shown = shown
        self.project_grid.setVisible(shown)
        self.show_button.setVisible(not shown)
        if not shown:
            self.projects_header.hide()

    def set_projects(self, projects: list[ProjectInfo]) -> None:
        """Show the newest work, in one row; "See all" shows the rest. The cards are made a few at
        a time, so a long list doesn't hold up the window."""
        self._timer.stop()
        self.project_grid.clear()
        self.project_cards = []
        if not self.projects_shown:
            projects = []  # no card, and so no picture, is made while they are hidden
        self._known = list(projects)
        self.projects_header.setVisible(bool(projects))
        self.all_button.setVisible(len(projects) > NEWEST and not self.everything)
        self._projects = self._known if self.everything else self._known[:NEWEST]
        self._projects = list(self._projects)
        self._timer.start()

    def show_all(self) -> None:
        self.everything = True
        self.set_projects(self._known)

    def _make_batch(self) -> None:
        for info in self._projects[:BATCH]:
            card = ProjectCard(info)
            card.clicked.connect(lambda _=False, key=info.id: self.openProjectRequested.emit(key))
            card.renameRequested.connect(self.renameProjectRequested)
            card.deleteRequested.connect(self.deleteProjectRequested)
            self.project_grid.add(card)
            self.project_cards.append(card)
        del self._projects[:BATCH]
        if self.loading:
            self._timer.start()
