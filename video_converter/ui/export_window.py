"""The Export window: which files, where they are going, and everything else for who wants it."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton,
    QScrollArea, QSizePolicy, QVBoxLayout, QWidget,
)

from ..destinations import BY_KEY, DESTINATIONS, Destination
from ..i18n import N_, isolate, tr
from . import icons, theme
from .parts import Note, faint, lead, repolish, rule, segments

CARD_HEIGHT = 72

# One line about each destination, for when it has no question to ask.
ABOUT = {
    "phone": N_("Up to 1080p and 60 frames a second, as a file any phone plays."),
    "reels": N_("Vertical, as these apps show it."),
    "youtube": N_("Full size and high quality."),
    "discord": N_("Each file is made to fit. Long videos get a smaller picture."),
    "whatsapp": N_("Each file is made to fit. Long videos get a smaller picture."),
    "email": N_("Each file is made to fit. Long videos get a smaller picture."),
    "sound": N_("Only the sound, as an MP3."),
    "gif": N_("No sound. Long GIFs get very big; a few seconds is best."),
    "same": N_("Nothing changes but your edits.")
}


class Card(QPushButton):
    """A choice with a picture, a name and a line that explains it."""

    def __init__(self, icon: str, name: str, hint: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("card")
        self.setCheckable(True)
        self.icon_name = icon
        self.setAccessibleName(f"{name}. {hint}")
        row = QHBoxLayout(self)
        row.setContentsMargins(14, 10, 12, 10)
        row.setSpacing(12)
        self.picture = QLabel()
        self.picture.setFixedSize(24, 24)
        row.addWidget(self.picture)
        words = QVBoxLayout()
        words.setSpacing(1)
        self.name = QLabel(name)
        self.name.setObjectName("cardTitle")
        self.hint = faint(hint)
        words.addWidget(lead(self.name))
        words.addWidget(lead(self.hint))
        row.addLayout(words, 1)
        for label in (self.picture, self.name, self.hint):
            label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(CARD_HEIGHT)
        self.toggled.connect(lambda _on: self.draw())
        self.draw()

    def draw(self) -> None:
        c = theme.colors()
        color = c["tint_text"] if self.isChecked() else c["text"]
        self.picture.setPixmap(
            icons.icon(self.icon_name, color, 24).pixmap(QSize(24, 24), self.devicePixelRatioF()))

    def sizeHint(self) -> QSize:
        return QSize(200, max(self.layout().sizeHint().height(), CARD_HEIGHT))

    def minimumSizeHint(self) -> QSize:
        return QSize(160, max(self.layout().minimumSize().height(), CARD_HEIGHT))


class ExportWindow(QDialog):
    """Choose and press Export. What the choices mean for the files is the window's business: it
    listens to `changed`, and answers with `show_state`."""

    changed = Signal()  # another set of files, destination or switch
    presetChosen = Signal(str)  # one of the user's own
    savePresetRequested = Signal()
    cropRequested = Signal()
    folderRequested = Signal()

    def __init__(self, options: QWidget, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Export"))
        self.setModal(True)
        self.resize(820, 540)
        self._options = options
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        area = QScrollArea()
        area.setWidgetResizable(True)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QWidget()
        area.setWidget(body)
        outer.addWidget(area, 1)
        column = QVBoxLayout(body)
        column.setContentsMargins(24, 20, 24, 12)
        column.setSpacing(14)

        title = QLabel(tr("Where is it going?"))
        title.setObjectName("windowTitle")
        column.addWidget(title)
        self.which_group = QButtonGroup(self)
        self.which_buttons = {}
        for key in ("all", "selected", "this"):
            button = self.which_buttons[key] = QPushButton()
            button.setCheckable(True)
            self.which_group.addButton(button)
        self.which_bar = segments(*self.which_buttons.values())
        row = QHBoxLayout()
        row.addWidget(self.which_bar)
        self.what_label = QLabel()  # "1 video, 1:46" when it is one video
        self.what_label.setObjectName("muted")
        row.addWidget(self.what_label)
        row.addStretch(1)
        column.addLayout(row)
        self.which_group.buttonClicked.connect(lambda _button: self.changed.emit())

        self.cards_group = QButtonGroup(self)
        self.cards: dict[str, Card] = {}
        grid = self.grid = QGridLayout()
        grid.setSpacing(12)
        for n, destination in enumerate(DESTINATIONS):
            card = self.cards[destination.key] = Card(
                destination.icon, tr(destination.name), tr(destination.hint))
            self.cards_group.addButton(card)
            grid.addWidget(card, n // 3, n % 3)
        for n in range(3):
            grid.setColumnStretch(n, 1)
        column.addLayout(grid)
        self.cards_group.buttonClicked.connect(lambda _card: self.changed.emit())
        self.own_row = QHBoxLayout()  # the user's own destinations
        self.own_holder = QWidget()
        self.own_holder.setLayout(self.own_row)
        self.own_row.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.own_holder)

        self.shape_box = QCheckBox()  # "Make it 9:16"
        self.shape_box.toggled.connect(lambda _on: self.changed.emit())
        self.crop_button = QPushButton(tr("Choose what stays in the picture…"))
        self.crop_button.setObjectName("link")
        self.crop_button.clicked.connect(self.cropRequested)
        self.shape_row = QWidget()
        row = QHBoxLayout(self.shape_row)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(self.shape_box)
        row.addWidget(self.crop_button)
        row.addStretch(1)
        self.quick_box = QCheckBox(tr("Fast, without any loss of quality"))
        self.quick_box.toggled.connect(lambda _on: self.changed.emit())
        self.quick_hint = faint()
        self.about = faint()  # a line about the destination, when it asks nothing
        # These take turns in one place of one height, so nothing below it jumps.
        asks = QWidget()
        asks.setMinimumHeight(48)
        lines = QVBoxLayout(asks)
        lines.setContentsMargins(0, 0, 0, 0)
        lines.setSpacing(2)
        lines.addStretch(1)
        for widget in (self.shape_row, self.quick_box, self.quick_hint, self.about):
            lines.addWidget(widget)
        lines.addStretch(1)
        column.addWidget(asks)
        column.addStretch(1)

        self.more_button = QPushButton(tr("All options"))
        self.more_button.setObjectName("link")
        self.more_button.setProperty("start", True)
        self.more_button.setCheckable(True)
        self._show_arrow(False)
        self.more_button.toggled.connect(self._show_options)
        row = QHBoxLayout()
        row.addWidget(self.more_button)
        row.addStretch(1)
        column.addLayout(row)
        self.options_holder = QFrame()
        holder = QVBoxLayout(self.options_holder)
        holder.setContentsMargins(0, 0, 0, 0)
        holder.addWidget(options)
        self.save_preset_button = QPushButton(tr("Save these options as my own…"))
        self.save_preset_button.clicked.connect(self.savePresetRequested)
        holder.addWidget(self.save_preset_button)
        self.options_holder.hide()
        column.addWidget(self.options_holder)
        self.area = area

        outer.addWidget(rule())
        foot = QHBoxLayout()
        foot.setContentsMargins(24, 10, 24, 14)
        foot.setSpacing(10)
        words = QVBoxLayout()
        words.setSpacing(2)
        self.summary = Note()
        self.folder = QLabel()  # where it is saved
        self.folder.setObjectName("muted")
        self.folder_button = QPushButton(tr("Change…"))
        self.folder_button.setObjectName("link")
        self.folder_button.clicked.connect(self.folderRequested)
        place = QHBoxLayout()
        place.setSpacing(4)
        place.addWidget(self.folder)
        place.addWidget(self.folder_button)
        place.addStretch(1)
        self.problem = Note()
        self.problem.setObjectName("error")
        self.problem.setWordWrap(True)
        words.addWidget(self.summary)
        words.addWidget(self.problem)
        words.addLayout(place)
        foot.addLayout(words, 1)
        cancel = QPushButton(tr("Cancel"))
        cancel.clicked.connect(self.reject)
        self.export_button = QPushButton(tr("Export"))
        self.export_button.setObjectName("primary")
        self.export_button.setDefault(True)
        self.export_button.clicked.connect(self.accept)
        foot.addWidget(cancel)
        foot.addWidget(self.export_button)
        outer.addLayout(foot)

    def _show_arrow(self, open_: bool) -> None:
        name = "down" if open_ else "onward"
        self.more_button.setProperty("iconName", name)
        self.more_button.setIcon(icons.icon(name, theme.colors()["tint_text"], 16))
        self.more_button.setIconSize(QSize(16, 16))

    def _show_options(self, on: bool) -> None:
        self.options_holder.setVisible(on)
        self._show_arrow(on)
        if on and self.height() < 680:
            room = self.parentWidget().height() if self.parentWidget() else 680
            self.resize(self.width(), max(min(680, room), self.height()))
        if on:  # the options are what there is to see now
            QTimer.singleShot(
                0, self, lambda: self.area.verticalScrollBar().setValue(self.more_button.y() - 8))

    def release(self) -> QWidget:
        """Give the options back before this window goes (they belong to the main one)."""
        self._options.setParent(None)
        return self._options

    # ----- what is chosen

    @property
    def which(self) -> str:
        return next((key for key, b in self.which_buttons.items() if b.isChecked()), "this")

    @property
    def destination(self) -> Optional[Destination]:
        return next((BY_KEY[key] for key, card in self.cards.items() if card.isChecked()), None)

    def choose(self, key: Optional[str]) -> None:
        """Mark a destination (None = the user's own mix of options)."""
        self.cards_group.setExclusive(False)
        for name, card in self.cards.items():
            card.setChecked(name == key)
        self.cards_group.setExclusive(True)

    # ----- what the window answers

    def set_which(
            self, counts: dict[str, int], chosen: str, one_video: str = "",
            current: str = "") -> None:
        """How many files each choice has. `one_video` is the line for a joined video, which has
        no such choice."""
        self.which_bar.setVisible(not one_video and sum(1 for n in counts.values() if n) > 1)
        self.what_label.setText(one_video)
        self.what_label.setVisible(bool(one_video))
        names = {
            "all":
            tr("All {n} files", n=counts.get("all", 0)),
            "selected":
            tr("{n} selected", n=counts.get("selected", 0)),
            "this":
            tr("Only {name}", name=isolate(current if len(current) <= 24 else current[:22] + "…"))
        }
        for key, button in self.which_buttons.items():
            button.setText(names[key])
            button.setVisible(bool(counts.get(key)))
            button.setChecked(key == chosen)

    def set_own(self, names: list[str]) -> None:
        while self.own_row.count():
            entry = self.own_row.takeAt(0)
            if entry.widget() is not None:
                entry.widget().deleteLater()
        for name in names[:8]:
            button = QPushButton(name)
            button.setIcon(icons.icon("star"))
            button.clicked.connect(lambda _=False, name=name: self.presetChosen.emit(name))
            self.own_row.addWidget(button)
        self.own_row.addStretch(1)
        self.own_holder.setVisible(bool(names))

    def show_state(
            self, summary: str, problem: str, button: str, ready: bool, shape: str = "",
            quick_problem: Optional[str] = None, folder: str = "", warning: str = "") -> None:
        """What would happen now. `shape` is the question about the destination's shape ("" when
        there is none), `quick_problem` why the fast way isn't possible ("" when it is, None when
        it makes no sense here), `warning` what may be wrong with the destination for these
        files."""
        self.summary.setText(summary)
        self.folder.setText(folder)
        self.problem.setText(problem)
        self.problem.setVisible(bool(problem))
        self.export_button.setText(button)
        self.export_button.setEnabled(ready)
        self.shape_row.setVisible(bool(shape))
        self.shape_box.setText(shape)
        self.crop_button.setVisible(self.shape_box.isChecked())
        chosen = self.destination
        self.about.setText(warning or (tr(ABOUT[chosen.key]) if chosen is not None else ""))
        self.about.setVisible(not shape and quick_problem is None)
        kind = "warning" if warning else "muted"
        if self.about.objectName() != kind:
            self.about.setObjectName(kind)
            repolish(self.about)
        self.quick_box.setVisible(quick_problem is not None)
        self.quick_hint.setVisible(quick_problem is not None)
        if quick_problem is not None:
            self.quick_box.setEnabled(not quick_problem)
            self.quick_hint.setText(
                quick_problem or tr(
                    "The video is copied, not made again. A part can start a little earlier than "
                    "where you cut."))
