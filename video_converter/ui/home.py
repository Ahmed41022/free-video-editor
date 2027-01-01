"""The start page: a place to drop files, jobs to start with, and the recent work."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QImageReader, QPainter, QPainterPath, QPixmap, QTransform,
)
from PySide6.QtWidgets import (
    QBoxLayout, QFrame, QGridLayout, QHBoxLayout, QMenu, QPushButton, QScrollArea, QSizePolicy,
    QToolButton, QVBoxLayout, QWidget,
)

from ..i18n import isolate, join_parts, ntr, tr
from ..projects import ProjectInfo, Recovery, format_date, format_date_time
from . import icons, theme
from .job_tiles import QUICK_JOBS, JobTile
from .parts import icon_button, repolish
from .text import Text, label

COLUMNS = 4  # recent work in a row
NEWEST = COLUMNS  # how much of the recent work is shown at first
BATCH = 6  # project cards made per turn of the event loop, so the page stays responsive
WIDEST = 1560  # the page is never wider than this, however big the screen
# A picture about as wide as it is high and a half, up to cinema wide, fills its card. Others (a
# phone's upright video) are shown whole.
FILLS = (1.3, 2.4)


@dataclass(frozen=True)
class Look:
    """The sizes of the page on a screen of one size."""
    side: int
    top: int
    strip: tuple[int, int]  # how high the place to drop files is: at least, at most
    roomy_strip: tuple[int, int]  # the same while there is no recent work below
    picture: int  # a job's picture, 0 for only its icon
    roomy_picture: int
    jobs_in_row: int
    gap: int  # between jobs, and between cards
    above_jobs: int
    above_recent: int


LOOKS = {
    "large": Look(48, 24, (128, 168), (260, 320), 128, 160, 6, 16, 32, 36),
    "medium": Look(32, 20, (104, 140), (220, 280), 84, 96, 6, 12, 24, 28),
    "small": Look(24, 12, (72, 88), (190, 260), 0, 0, 3, 12, 14, 16),
}


def look_for(width: int, height: int) -> str:
    if width < 1100 or height < 600:
        return "small"
    return "medium" if width < 1500 or height < 800 else "large"


class Rows(QWidget):
    """Widgets of one size in rows of so many."""

    def __init__(self, columns: int, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.columns = columns
        self.cards: list[QWidget] = []
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setColumnStretch(columns, 1)  # they stay together at the start of a row

    def add(self, card: QWidget) -> None:
        self.cards.append(card)
        self._place(len(self.cards) - 1)

    def clear(self) -> None:
        for card in self.cards:
            self._grid.removeWidget(card)
            card.hide()
            card.setParent(None)
            card.deleteLater()
        self.cards = []

    def _place(self, index: int) -> None:
        self._grid.addWidget(self.cards[index], index // self.columns, index % self.columns)

    def arrange(self, columns: int, gap: int) -> None:
        self._grid.setSpacing(gap)
        if columns != self.columns:
            for card in self.cards:
                self._grid.removeWidget(card)
            self._grid.setColumnStretch(self.columns, 0)
            self._grid.setColumnStretch(columns, 1)
            self.columns = columns
            for index in range(len(self.cards)):
                self._place(index)

    def minimumSizeHint(self) -> QSize:
        # What is in it follows the width of the page, so it never holds the page wider.
        return QSize(0, super().minimumSizeHint().height())


class Picture(QWidget):
    """A project's picture with round corners. It is read when it is first seen, no bigger than
    it is shown, so a long list costs nothing until it is scrolled to."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.path = None
        self._pixmap = QPixmap()
        self._made_for: tuple = ()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def set_path(self, path) -> None:
        self.path, self._made_for = path, ()
        self.update()

    def pixmap(self) -> QPixmap:
        """The picture as it is shown now."""
        scale = self.devicePixelRatioF()
        wanted = (self.size(), scale)
        if self._made_for != wanted:
            self._made_for = wanted
            self._pixmap = self._read(self.size() * scale)
        return self._pixmap

    def _read(self, room: QSize) -> QPixmap:
        if self.path is None:
            return QPixmap()
        reader = QImageReader(str(self.path))
        size = reader.size()
        if not size.isValid() or size.isEmpty():
            return QPixmap()
        fills = FILLS[0] <= size.width() / size.height() <= FILLS[1]
        way = Qt.AspectRatioMode
        size.scale(room, way.KeepAspectRatioByExpanding if fills else way.KeepAspectRatio)
        reader.setScaledSize(size)
        cut = QRect(QPoint(0, 0), size.boundedTo(room))
        cut.moveCenter(QRect(QPoint(0, 0), size).center())
        reader.setScaledClipRect(cut)
        return QPixmap.fromImage(reader.read())

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(self.rect()), 8, 8)
        pixmap, scale = self.pixmap(), self.devicePixelRatioF()
        if pixmap.isNull():
            painter.fillPath(shape, QColor(theme.colors()["panel"]))
            place = QRect(0, 0, 40, 40)
            place.moveCenter(self.rect().center())
            icons.icon("film", theme.colors()["faint"], 40).paint(painter, place)
            return
        # The shape is painted with the picture, so that its corners are smooth.
        if QSize(pixmap.size()) != self._made_for[0] * scale:
            whole = QPixmap(self._made_for[0] * scale)  # an upright video: room at its sides
            whole.fill(QColor(theme.colors()["video_bg"]))
            inner = QPainter(whole)
            inner.drawPixmap(
                (whole.width() - pixmap.width()) // 2, (whole.height() - pixmap.height()) // 2,
                pixmap)
            inner.end()
            pixmap = whole
        painter.scale(1 / scale, 1 / scale)
        painter.fillPath(QTransform.fromScale(scale, scale).map(shape), QBrush(pixmap))


def when_saved(saved: Optional[datetime]) -> str:
    """Today, Yesterday, or the date."""
    if saved is None:
        return ""
    days = (datetime.now().date() - saved.astimezone().date()).days
    return tr("Today") if days == 0 else tr("Yesterday") if days == 1 else isolate(
        format_date(saved))


class ProjectCard(QPushButton):
    """A piece of work: its picture, its name and when it was last changed. Clicking it opens
    it."""
    renameRequested = Signal(str)
    deleteRequested = Signal(str)

    def __init__(self, info: ProjectInfo, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.info = info
        self.setObjectName("card")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        self.picture = Picture()
        self.picture.set_path(info.thumbnail)
        layout.addWidget(self.picture, 1)
        row = QHBoxLayout()
        row.setContentsMargins(4, 0, 0, 0)
        row.setSpacing(4)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.title = label("", "cardTitle")
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        words.addWidget(self.title)
        self.date = label(
            join_parts(
                [
                    ntr(info.file_count, "{n} file", "{n} files"),
                    *([when_saved(info.saved)] if info.saved else [])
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

    def arrange(self, width: int, over: bool = False) -> None:
        """Show it this wide (and a pixel more when `over`), with a picture of 16 by 9."""
        self.title.set_plain(
            self.title.fontMetrics().elidedText(
                self.info.name, Qt.TextElideMode.ElideRight, width - 64))
        self.setFixedSize(width + over, round((width - 16) * 9 / 16) + 64)

    def sizeHint(self) -> QSize:
        return self.minimumSize()


class RecoveryRow(QFrame):
    """Work that a run which didn't end cleanly left behind."""
    recoverRequested = Signal(object)
    discardRequested = Signal(object)

    def __init__(self, recovery: Recovery, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.recovery = recovery
        self.setObjectName("recovery")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 8, 8, 8)
        text = tr("Recover the work from {date}", date=isolate(format_date_time(recovery.saved)))
        self.label = Text(text)
        self.label.setObjectName("onTint")
        row.addWidget(self.label, 1)
        self.count = Text(ntr(recovery.file_count, "{n} file", "{n} files"))
        self.count.setObjectName("onTint")
        row.addWidget(self.count, 0)
        row.addSpacing(8)
        self.recover_button = QPushButton(tr("Recover"))
        self.recover_button.setObjectName("primary")
        self.recover_button.clicked.connect(lambda: self.recoverRequested.emit(recovery))
        self.discard_button = QPushButton(tr("Discard"))
        self.discard_button.clicked.connect(lambda: self.discardRequested.emit(recovery))
        row.addWidget(self.recover_button)
        row.addWidget(self.discard_button)


class DropStrip(QFrame):
    """The place to drop files: a row above the recent work, or a tall one in the middle of the
    page while there is none."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("drop")
        self._box = QBoxLayout(QBoxLayout.Direction.LeftToRight, self)
        self.plus = Plus()
        self.title = Text(tr("Drop your videos here"))
        self.title.setObjectName("homeTitle")
        self.title.setMinimumWidth(1)  # (in very large letters it never holds the page wider)
        self.note = Text(tr("Videos, photos or sound. They stay on this PC; nothing is uploaded."))
        self.note.setObjectName("muted")
        self.note.setWordWrap(True)
        self._words = QVBoxLayout()
        self._words.setSpacing(4)
        self._words.addWidget(self.title)
        self._words.addWidget(self.note)
        self._buttons = QHBoxLayout()
        self._buttons.setSpacing(10)
        self._buttons.addStretch(1)
        self._buttons.addStretch(1)
        self._box.addStretch(0)
        self._box.addWidget(self.plus, 0, Qt.AlignmentFlag.AlignCenter)
        self._box.addLayout(self._words, 0)
        self._box.addLayout(self._buttons, 0)
        self._box.addStretch(0)

    def add_button(self, button: QPushButton) -> None:
        button.setMinimumHeight(40)
        self._buttons.insertWidget(self._buttons.count() - 1, button)

    def arrange(self, tall: bool, size: str) -> None:
        way, align = QBoxLayout.Direction, Qt.AlignmentFlag
        self._box.setDirection(way.TopToBottom if tall else way.LeftToRight)
        pad = 12 if size == "small" else 24
        before, after = (pad, pad) if tall else (pad + 8, pad)
        if self.isRightToLeft():
            before, after = after, before  # (Qt doesn't mirror margins)
        self._box.setContentsMargins(before, 12, after, 12)
        self._box.setSpacing(16 if tall else 20)
        self._words.setAlignment(align.AlignVCenter if not tall else align(0))
        for end in (0, self._box.count() - 1):
            self._box.setStretch(end, 1 if tall else 0)
        self._box.setStretch(2, 0 if tall else 1)
        for end in (0, self._buttons.count() - 1):
            self._buttons.setStretch(end, 1 if tall else 0)
        across = align.AlignHCenter if tall else align.AlignLeading
        for words in (self.title, self.note):
            words.setAlignment(across | align.AlignVCenter)
        self.plus.setFixedSize(*((64, 64) if tall and size != "small" else (48, 48)))
        big = "tall" if tall else "low" if size == "small" else "row"
        if self.title.property("look") != big:
            self.title.setProperty("look", big)
            repolish(self.title)

    def set_over(self, over: bool) -> None:
        if bool(self.property("over")) != over:
            self.setProperty("over", over)
            repolish(self)


class Plus(QWidget):
    """A plus in a circle."""

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.colors()["tint"]))
        painter.drawEllipse(self.rect())
        size = self.width() // 2
        place = QRect(0, 0, size, size)
        place.moveCenter(self.rect().center())
        icons.icon("add", theme.colors()["tint_text"], size).paint(painter, place)


class HomePage(QScrollArea):
    """A place to drop files, six jobs to start with, and the recent work."""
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
    picturesWanted = Signal(list)  # the projects (ProjectInfo) whose cards are shown

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("home")
        self.setWidgetResizable(True)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        content = QWidget()
        self.setWidget(content)
        self._page = QVBoxLayout(content)
        self._page.setSpacing(0)
        self._page.addStretch(1)

        self.recovery_box = QWidget()
        self.recovery_layout = QVBoxLayout(self.recovery_box)
        self.recovery_layout.setContentsMargins(0, 0, 0, 16)
        self.recovery_layout.setSpacing(6)
        self.recovery_box.hide()
        self._page.addWidget(self.recovery_box)

        self.drop = DropStrip()
        self.files_button = QPushButton(tr("Choose files"))
        self.files_button.setObjectName("primary")
        self.files_button.clicked.connect(self.filesRequested)
        self.folder_button = QPushButton(tr("Choose a folder"))
        self.folder_button.clicked.connect(self.folderRequested)
        self.back_button = QPushButton()
        self.back_button.clicked.connect(self.backToEditorRequested)
        self.back_button.hide()
        for button in (self.files_button, self.folder_button, self.back_button):
            self.drop.add_button(button)
        self._page.addWidget(self.drop, 100)

        self.jobs_header = QWidget()
        row = QHBoxLayout(self.jobs_header)
        row.setContentsMargins(0, 0, 0, 12)
        row.setSpacing(12)
        heading = Text(tr("Start with a job"))
        heading.setObjectName("panelTitle")
        row.addWidget(heading, 0, Qt.AlignmentFlag.AlignBaseline)
        self.jobs_note = Text(tr("Choose one, then your files."))
        self.jobs_note.setObjectName("muted")
        row.addWidget(self.jobs_note, 0, Qt.AlignmentFlag.AlignBaseline)
        row.addStretch(1)
        self._above_jobs = QWidget()
        self._page.addWidget(self._above_jobs)
        self._page.addWidget(self.jobs_header)
        self.jobs = Rows(6)
        self.job_buttons: dict[str, JobTile] = {}
        for key, icon, name, hint in QUICK_JOBS:
            tile = self.job_buttons[key] = JobTile(key, icon, name, hint)
            tile.clicked.connect(lambda _=False, key=key: self.jobChosen.emit(key))
            self.jobs.add(tile)
        self._page.addWidget(self.jobs)

        self._above_recent = QWidget()
        self._page.addWidget(self._above_recent)
        self.projects_header = QWidget()
        row = QHBoxLayout(self.projects_header)
        row.setContentsMargins(0, 0, 0, 8)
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
        self._page.addWidget(self.projects_header)
        self.project_grid = Rows(COLUMNS)
        self._page.addWidget(self.project_grid)
        self.show_button = QPushButton(tr("Show my recent work"))
        self.show_button.setObjectName("link")
        self.show_button.setProperty("start", True)
        self.show_button.clicked.connect(lambda: self.showProjectsRequested.emit(True))
        self.show_button.hide()
        self.show_button.setContentsMargins(0, 0, 0, 0)
        self._above_show = QWidget()
        self._above_show.setFixedHeight(24)
        self._above_show.hide()
        self._page.addWidget(self._above_show)
        self._page.addWidget(self.show_button, 0, Qt.AlignmentFlag.AlignLeft)
        self._page.addStretch(1)

        self.projects_shown = True
        self._dragged = (False, "")  # files over the window, over which job
        self.everything = False  # all of the recent work, not only the newest
        self.project_cards: list[ProjectCard] = []
        self._card_width, self._over = 220, 0
        self._projects: list[ProjectInfo] = []
        self._known: list[ProjectInfo] = []
        self._timer = QTimer(self, singleShot=True, interval=0, timeout=self._make_batch)
        self._arrange()

    # ----- the sizes

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._arrange()

    def _arrange(self) -> None:
        """Give everything the size that suits the window. (The page's own size is used, not what
        is left beside the scroll bar: that would change when the bar comes and goes.)"""
        size = look_for(self.width(), self.height())
        look = LOOKS[size]
        tall = not self._known  # no recent work is shown: the rest gets its room
        width = max(min(self.width() - 2 * look.side, WIDEST), 320)
        side = max((self.viewport().width() - width) // 2, 0)
        self._page.setContentsMargins(side, look.top, side, look.top)
        self.drop.arrange(tall, size)
        self.drop.note.setHidden(size == "small" and not tall and not self.back_button.isHidden())
        least, most = look.roomy_strip if tall else look.strip
        self.drop.setMinimumHeight(least)
        self.drop.setMaximumHeight(most)
        self._above_jobs.setFixedHeight(look.above_jobs)
        self._above_recent.setFixedHeight(look.above_recent)
        self.jobs_header.setVisible(tall or size != "small")

        # (the pixels left over go to the first of a row, so the last ends where the page does)
        each, over = divmod(width - look.gap * (look.jobs_in_row - 1), look.jobs_in_row)
        picture = look.roomy_picture if tall else look.picture
        tiles = self.job_buttons.values()
        height = max(tile.height_for(each, picture) for tile in tiles)
        for index, tile in enumerate(tiles):
            tile.arrange(each + (index % look.jobs_in_row < over), height, picture)
        self.jobs.arrange(look.jobs_in_row, look.gap)

        self._card_width, self._over = divmod(width - look.gap * (COLUMNS - 1), COLUMNS)
        for index, card in enumerate(self.project_cards):
            self._size_card(index, card)
        self._page.setStretch(0, 1)
        self._page.setStretch(self._page.count() - 1, 1 if tall else 3)
        self.project_grid.arrange(COLUMNS, look.gap)

    def _size_card(self, index: int, card: ProjectCard) -> None:
        card.arrange(self._card_width, index % COLUMNS < self._over)

    # ----- files being dragged over the window

    def job_at(self, point: QPoint) -> str:
        """The job whose tile is at `point` (on the screen), or ""."""
        for key, tile in self.job_buttons.items():
            if tile.isVisible() and tile.rect().contains(tile.mapFromGlobal(point)):
                return key
        return ""

    def set_drop_target(self, on: bool, job: str = "") -> None:
        """Files are being dragged over the window, perhaps over the tile of `job`."""
        self.drop.set_over(on and not job)
        for key, tile in self.job_buttons.items():
            tile.set_over(on and key == job)
        title = tr("Let go to add them") if on and not job else tr("Drop your videos here")
        if self.drop.title.plain != title:
            self.drop.title.set_plain(title)
        if (on, job) != self._dragged:
            self._dragged = (on, job)
            self.jobs_note.set_plain(
                tr("Or drop them on a job to start it."
                   ) if on else tr("Choose one, then your files."))

    # ----- what is on the page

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
            name = self.back_button.fontMetrics().elidedText(
                name, Qt.TextElideMode.ElideRight, 180)
            self.back_button.setText(
                tr("Back to {name}", name=isolate(name)) if name else tr("Back to editing"))
        self._arrange()

    def set_recoveries(self, recoveries: list[Recovery]) -> None:
        while self.recovery_layout.count():
            item = self.recovery_layout.takeAt(0)
            if item.widget() is not None:
                item.widget().deleteLater()
        last: QWidget = self
        for recovery in recoveries:
            row = RecoveryRow(recovery)
            row.recoverRequested.connect(self.recoverRequested)
            row.discardRequested.connect(self.discardRecoveryRequested)
            self.recovery_layout.addWidget(row)
            for button in (row.recover_button, row.discard_button):
                QWidget.setTabOrder(last, button)
                last = button
        QWidget.setTabOrder(last, self.files_button)
        self.recovery_box.setVisible(bool(recoveries))
        # One button on the page stands out: the work that was left behind comes first.
        name = "" if recoveries else "primary"
        if self.files_button.objectName() != name:
            self.files_button.setObjectName(name)
            repolish(self.files_button)

    def set_projects_shown(self, shown: bool) -> None:
        """Show the recent work, or only a way to bring it back. Nothing on disk changes."""
        self.projects_shown = shown
        self.project_grid.setVisible(shown)
        self.show_button.setVisible(not shown)
        self._above_show.setVisible(not shown)
        self._above_recent.setVisible(shown)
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
        self.all_button.setVisible(len(projects) > NEWEST)
        self.all_button.setText(tr("Show fewer") if self.everything else tr("See all"))
        self._projects = self._known if self.everything else self._known[:NEWEST]
        self._projects = list(self._projects)
        self._arrange()
        if self._projects:
            self.picturesWanted.emit(list(self._projects))
        self._timer.start()

    def show_all(self) -> None:
        """All of the recent work, or only the newest again."""
        self.everything = not self.everything
        self.set_projects(self._known)

    def _make_batch(self) -> None:
        for info in self._projects[:BATCH]:
            card = ProjectCard(info)
            self._size_card(len(self.project_cards), card)
            card.clicked.connect(lambda _=False, key=info.id: self.openProjectRequested.emit(key))
            card.renameRequested.connect(self.renameProjectRequested)
            card.deleteRequested.connect(self.deleteProjectRequested)
            self.project_grid.add(card)
            self.project_cards.append(card)
        del self._projects[:BATCH]
        if self.loading:
            self._timer.start()

    def set_picture(self, ident: str, path) -> None:
        """A better picture of a project was made."""
        for info in self._known:
            if info.id == ident:
                info.thumbnail = path
        for card in self.project_cards:
            if card.info.id == ident:
                card.picture.set_path(path)
