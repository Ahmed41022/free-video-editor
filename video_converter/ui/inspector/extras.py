"""Parts of the tool panels that are lists: hidden areas, parts with their own speed, recordings,
and the sound tracks of the file."""

from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget,
)

from ...core import format_time
from ...i18n import isolate, tr
from ...project import ClipSettings
from ...sound import VOLUME_MAX, VOLUME_MIN
from ...timing import normalize_speeds
from ...video.hide import HIDE_MODES, MAX_HIDES
from ...voiceover import SHIFT_RANGE
from .. import icons, theme
from ..parts import SpinBox, faint, icon_button, repolish
from ..slider import Slider
from .widgets import _db_text

PART_SPEEDS = (0.25, 0.5, 0.75, 1.5, 2.0, 3.0, 4.0)


def _span(a: float, b: Optional[float]) -> str:
    return isolate(f"{format_time(a)}–{format_time(b) if b is not None else tr('End')}")


class Rows(QWidget):
    """A list of things that each have a few controls. It is only made again when what it shows
    has changed, so a control that is being used stays."""
    edited = Signal(object, str, bool)  # change, undo label, finished

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(0, 0, 0, 0)
        self.column.setSpacing(8)
        self.shown: Optional[object] = None
        self.rows: list[QFrame] = []

    def show_rows(self, state: object, count: int, make: Callable[[int], QFrame]) -> None:
        if state == self.shown:
            return
        self.shown = state
        for row in self.rows:
            row.hide()
            row.deleteLater()
        self.rows = [make(n) for n in range(count)]
        for row in self.rows:
            self.column.addWidget(row)

    def change(self, change: Callable[[ClipSettings], None], label: str, final=True) -> None:
        self.edited.emit(change, label, final)


def _card() -> tuple[QFrame, QVBoxLayout]:
    card = QFrame()
    card.setObjectName("card")
    column = QVBoxLayout(card)
    column.setContentsMargins(12, 8, 8, 10)
    column.setSpacing(6)
    return card, column


def _head(text: str, remove_tip: str, remove: Callable[[], None]) -> QHBoxLayout:
    row = QHBoxLayout()
    label = QLabel(text)
    label.setObjectName("cardTitle")
    row.addWidget(label, 1)
    button = icon_button("trash", remove_tip)
    button.clicked.connect(remove)
    row.addWidget(button)
    return row


class HidePanel(Rows):
    """Parts of the picture to hide. They are placed on the picture itself."""
    addRequested = Signal()
    timeRequested = Signal(int, str)  # which area, "start" or "end": use the playhead
    picked = Signal(int)

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.hint = faint(
            tr(
                "Cover a face, a name or a number plate. The box stays in one place: if what it "
                "hides moves, make the box bigger or add more."))
        self.column.addWidget(self.hint)
        self.add_button = QPushButton(tr("Add a box"))
        self.add_button.setProperty("iconName", "hide")
        self.add_button.clicked.connect(self.addRequested)
        self.column.addWidget(self.add_button)

    def set_edit(self, edit) -> None:
        self.add_button.setEnabled(len(edit.hides) < MAX_HIDES)
        state = [(area.mode, area.start, area.end) for area in edit.hides]
        self.show_rows(state, len(state), lambda n: self._row(n, edit.hides[n]))

    def _row(self, n: int, area) -> QFrame:
        card, column = _card()
        column.addLayout(
            _head(
                tr("Box {n}", n=n + 1), tr("Show this part of the picture again"),
                lambda: self.change(lambda s: s.edit.hides.pop(n), tr("Stop hiding"))))
        mode = QComboBox()
        for key, name in HIDE_MODES.items():
            mode.addItem(tr(name), key)
        mode.setCurrentIndex(mode.findData(area.mode))
        mode.setAccessibleName(tr("How it is hidden"))
        mode.activated.connect(
            lambda _i: self.change(
                lambda s: setattr(s.edit.hides[n], "mode", mode.currentData()), tr("Hide")))
        column.addWidget(mode)
        line = QHBoxLayout()
        when = QLabel(_span(area.start, area.end))
        when.setObjectName("muted")
        line.addWidget(when, 1)
        for which, text, tip in (("start", tr("From here"), tr("Hide it from the playhead on")),
                                 ("end", tr("To here"), tr("Hide it up to the playhead"))):
            button = QPushButton(text)
            button.setObjectName("chip")
            button.setToolTip(tip)
            button.clicked.connect(lambda _=False, which=which: self.timeRequested.emit(n, which))
            line.addWidget(button)
        column.addLayout(line)
        show = QPushButton(tr("Go to it"))
        show.setObjectName("link")
        show.setProperty("start", True)
        show.clicked.connect(lambda: self.picked.emit(n))
        column.addWidget(show, 0, Qt.AlignmentFlag.AlignLeft)
        return card


class SpeedPanel(Rows):
    """Parts with a speed of their own, on top of the whole video's."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.hint = faint(
            tr(
                "For another speed in one part only, drag over that part on the timeline and "
                "press Speed."))
        self.column.addWidget(self.hint)

    def set_edit(self, edit) -> None:
        state = list(edit.speeds)
        self.show_rows(state, len(state), lambda n: self._row(n, *edit.speeds[n]))

    def _row(self, n: int, a: float, b: float, rate: float) -> QFrame:
        card, column = _card()
        column.addLayout(
            _head(
                _span(a, b), tr("Play this part like the rest"),
                lambda: self.change(lambda s: s.edit.speeds.pop(n), tr("Speed of a part"))))
        box = QComboBox()
        box.setLayoutDirection(Qt.LayoutDirection.LeftToRight)
        box.setAccessibleName(tr("Speed"))
        for value in sorted({*PART_SPEEDS, rate}):
            box.addItem(f"{value:g}×", value)
        box.setCurrentIndex(box.findData(rate))

        def chosen(_index: int) -> None:
            value = box.currentData()

            def change(s: ClipSettings) -> None:
                speeds = list(s.edit.speeds)
                speeds[n] = (a, b, value)
                s.edit.speeds = normalize_speeds(speeds)

            self.change(change, tr("Speed of a part"))

        box.activated.connect(chosen)
        column.addWidget(box)
        return card


class VoicePanel(Rows):
    """Recording your voice over the video."""
    recordRequested = Signal()
    recordingChanged = Signal(bool, str)  # whether it runs (or is about to), what to say of it

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.record_button = QPushButton(tr("Record your voice"))
        self.record_button.setProperty("iconName", "mic")
        self.record_button.setToolTip(
            tr("The video plays from the playhead, silently, while you speak"))
        self.record_button.setMinimumHeight(40)
        self.record_button.clicked.connect(self.recordRequested)
        self.column.addWidget(self.record_button)
        self.device_box = QComboBox()
        self.device_box.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # a name in Latin
        self.device_box.setAccessibleName(tr("Microphone"))
        self.column.addWidget(self.device_box)
        self.status = faint()
        self.status.setObjectName("recording")
        self.column.addWidget(self.status)
        self.duck_box = QCheckBox(tr("Lower the video's sound while you speak"))
        self.duck_box.toggled.connect(self._duck)
        self.column.addWidget(self.duck_box)
        self._showing = False

    def _duck(self, on: bool) -> None:
        if not self._showing:
            self.change(lambda s: setattr(s.edit, "voice_duck", on), tr("Lower the sound"))

    def set_recording(self, on: bool, text: str = "") -> None:
        self.record_button.setText(tr("Stop recording") if on else tr("Record your voice"))
        name = "dangerFill" if on else ""
        if self.record_button.objectName() != name:
            self.record_button.setObjectName(name)
            self.record_button.setProperty("iconName", "stop" if on else "mic")
            tone = theme.colors()["window"] if on else None
            self.record_button.setIcon(
                icons.beside_text("stop" if on else "mic", tone, self.isRightToLeft()))
            repolish(self.record_button)
            self.status.setProperty("on", on)
            repolish(self.status)
        self.recordingChanged.emit(on, text)
        self.device_box.setEnabled(not on)
        self.status.setText(text)
        self.status.setVisible(bool(text))

    def set_edit(self, edit) -> None:
        self._showing = True
        self.duck_box.setChecked(edit.voice_duck)
        self._showing = False
        self.duck_box.setVisible(bool(edit.voices))
        state = [(clip.file, clip.at) for clip in edit.voices]
        self.show_rows(state, len(state), lambda n: self._row(n, edit.voices[n]))

    def _row(self, n: int, clip) -> QFrame:
        card, column = _card()
        column.addLayout(
            _head(
                tr("Recording {n}", n=n + 1), tr("Delete this recording"),
                lambda: self.change(lambda s: s.edit.voices.pop(n), tr("Delete a recording"))))
        line = QHBoxLayout()
        start = QLabel(tr("Starts at"))
        start.setObjectName("muted")
        at = SpinBox()
        at.setRange(0.0, 36000.0)
        at.setDecimals(1)
        at.setSuffix(" s")
        at.setKeyboardTracking(False)
        at.setValue(clip.at)
        at.setAccessibleName(tr("Starts at"))
        at.valueChanged.connect(
            lambda value: self.change(
                lambda s: setattr(s.edit.voices[n], "at", round(value, 2)), tr("Move a recording"))
        )
        line.addWidget(start)
        line.addWidget(at, 1)
        column.addLayout(line)
        line = QHBoxLayout()
        slider = Slider(0)
        slider.setRange(round(VOLUME_MIN), round(VOLUME_MAX))
        slider.setValue(round(clip.volume))
        slider.setAccessibleName(tr("Volume"))
        text = QLabel(_db_text(round(clip.volume)))
        text.setMinimumWidth(48)
        slider.valueChanged.connect(lambda v: text.setText(_db_text(v)))

        def loud(final: bool) -> None:
            value = float(slider.value())
            self.change(lambda s: setattr(s.edit.voices[n], "volume", value), tr("Volume"), final)

        slider.valueChanged.connect(lambda _v: loud(not slider.isSliderDown()))
        slider.sliderReleased.connect(lambda: loud(True))
        line.addWidget(slider, 1)
        line.addWidget(text)
        column.addLayout(line)
        return card


class TracksPanel(Rows):
    """Which of the file's sound tracks are heard, and moving the sound when it is out of step."""

    def __init__(self, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.tracks_label = faint(
            tr("This file has more than one sound track. The ones you tick are mixed."))
        self.column.addWidget(self.tracks_label)
        self.holder = QVBoxLayout()
        self.column.addLayout(self.holder)
        line = QHBoxLayout()
        label = QLabel(tr("Move the sound"))
        label.setObjectName("muted")
        self.shift_box = SpinBox()
        self.shift_box.setRange(*SHIFT_RANGE)
        self.shift_box.setSingleStep(0.05)
        self.shift_box.setDecimals(2)
        self.shift_box.setSuffix(" s")
        self.shift_box.setKeyboardTracking(False)
        self.shift_box.setAccessibleName(tr("Move the sound"))
        self.shift_box.setToolTip(
            tr("For sound that is out of step: below 0 plays it earlier, above 0 later"))
        self.shift_box.valueChanged.connect(self._shift)
        self.shift_label = label
        line.addWidget(label)
        line.addWidget(self.shift_box, 1)
        self.column.addLayout(line)
        self.heard = faint(tr("You hear this in the exported video, not in the preview."))
        self.column.addWidget(self.heard)
        self.available = 0
        self._showing = False
        self.boxes: list[QCheckBox] = []
        self.set_available(0)

    def _shift(self, value: float) -> None:
        if not self._showing:
            self.change(
                lambda s: setattr(s.edit, "sound_shift", round(value, 2)), tr("Move the sound"))

    def set_available(self, count: int, picture: bool = True) -> None:
        """How many sound tracks the file has, and whether there is a picture they could be out
        of step with."""
        for widget in (self.shift_label, self.shift_box, self.heard):
            widget.setVisible(picture)
        if count != self.available:
            self.available = count
            for box in self.boxes:
                box.hide()
                box.deleteLater()
            self.boxes = []
            for n in range(count if count > 1 else 0):
                box = QCheckBox(tr("Track {n}", n=n + 1))
                box.toggled.connect(lambda _on: self._tracks())
                self.holder.addWidget(box)
                self.boxes.append(box)
        self.tracks_label.setVisible(count > 1)

    def _tracks(self) -> None:
        if self._showing:
            return
        chosen = [n for n, box in enumerate(self.boxes) if box.isChecked()]
        if not chosen:  # one is always heard: Remove the sound is another switch
            self._showing = True
            self.boxes[0].setChecked(True)
            self._showing = False
            chosen = [0]
        self.change(
            lambda s: setattr(s.edit, "sound_tracks", [] if chosen == [0] else chosen),
            tr("Sound tracks"))

    def set_edit(self, edit) -> None:
        self._showing = True
        self.shift_box.setValue(edit.sound_shift)
        for n, box in enumerate(self.boxes):
            box.setChecked(n in (edit.sound_tracks or [0]))
        self._showing = False
        self.heard.setVisible(bool(edit.sound_shift or edit.sound_tracks))
