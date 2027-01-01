"""The jobs on the start page: each a button with a small picture of what comes out. Every picture
shows the same little frame, with that job done to it."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from ..i18n import N_, tr
from . import icons, theme
from .parts import repolish
from .text import label

# The six things people come for most: key, icon (where there is no room for a picture), name,
# what it does.
QUICK_JOBS = (
    ("cut", "scissors", N_("Cut it"), N_("Take out what you don't want")),
    ("smaller", "shrink", N_("Make it smaller"), N_("Under 10 MB, for Discord")),
    ("vertical", "crop", N_("Make it vertical"), N_("For Reels, TikTok and Shorts")),
    ("captions", "captions", N_("Add captions"), N_("Writes down what is said")),
    ("sound", "music", N_("Get the sound"), N_("Saves it as an MP3")),
    ("phone", "phone", N_("Fix for my phone"), N_("Plays on any phone")),
)
SPACE = QSize(160, 96)  # every picture is drawn in a space of this size, then scaled
# These two say "this becomes that", so they run the way the language does. (Cut doesn't: it is a
# timeline, and time runs left to right.)
MIRRORED_IN_RTL = frozenset({"smaller", "sound"})


def _frame(painter: QPainter, x: float, y: float, w: float, h: float, strength: float = 1.0):
    """The little frame: a sky, a sun and a hill."""
    c = theme.colors()
    place = QRectF(x, y, w, h)
    corner = min(5.0, w / 6, h / 6)
    outline = QPainterPath()
    outline.addRoundedRect(place, corner, corner)
    sky = QLinearGradient(place.topLeft(), place.bottomRight())
    sky.setColorAt(0, QColor(c["hidden"]))
    sky.setColorAt(1, QColor(c["accent"]))
    painter.save()
    painter.setOpacity(strength)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.fillPath(outline, sky)
    painter.setClipPath(outline)
    shade = QColor(c["window"])
    shade.setAlphaF(0.35)
    painter.setBrush(shade)
    size = min(w, h)
    painter.drawEllipse(QPointF(x + w * 0.74, y + h * 0.30), size * 0.12, size * 0.12)
    painter.drawEllipse(QPointF(x + w * 0.34, y + h * 1.25), w * 0.52, h * 0.62)
    painter.restore()


def _line(name: str, width: float = 2.0, style=Qt.PenStyle.SolidLine) -> QPen:
    return QPen(
        QColor(theme.colors()[name]), width, style, Qt.PenCapStyle.RoundCap,
        Qt.PenJoinStyle.RoundJoin)


def _cut(painter: QPainter) -> None:
    _frame(painter, 8, 30, 52, 42)
    _frame(painter, 100, 30, 52, 42)
    pen = _line("faint", 1.5)
    pen.setDashPattern([3, 3])
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawRoundedRect(QRectF(64, 31, 32, 40), 4, 4)
    _icon(painter, "scissors", "danger", QRectF(70, 6, 20, 20))


def _icon(painter: QPainter, name: str, color: str, place: QRectF) -> None:
    picture = icons.icon(name, theme.colors()[color], 48).pixmap(QSize(48, 48), 2.0)
    painter.drawPixmap(place, picture, QRectF(picture.rect()))


def _smaller(painter: QPainter) -> None:
    _frame(painter, 10, 22, 86, 52, 0.35)
    painter.setPen(_line("tint_text", 2.5))
    painter.drawLine(QPointF(102, 48), QPointF(115, 48))
    painter.drawPolyline([QPointF(110, 43), QPointF(115, 48), QPointF(110, 53)])
    _frame(painter, 122, 38, 32, 20)


def _vertical(painter: QPainter) -> None:
    _frame(painter, 12, 10, 136, 76, 0.3)
    slice_ = QRectF(59, 10, 43, 76)
    painter.save()
    painter.setClipRect(slice_)
    _frame(painter, 12, 10, 136, 76)
    painter.restore()
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_line("accent", 2))
    painter.drawRect(slice_)
    painter.setPen(_line("text", 3))
    for x, across in ((slice_.left(), 8), (slice_.right(), -8)):
        for y, down in ((slice_.top(), 8), (slice_.bottom(), -8)):
            painter.drawPolyline([QPointF(x + across, y), QPointF(x, y), QPointF(x, y + down)])


def _captions(painter: QPainter) -> None:
    _frame(painter, 24, 12, 112, 72)
    painter.setPen(Qt.PenStyle.NoPen)
    back = QColor(theme.colors()["video_bg"])
    back.setAlphaF(0.7)
    painter.setBrush(back)
    painter.drawRoundedRect(QRectF(42, 52, 76, 25), 5, 5)
    white = QColor("#ffffff")
    for x, y, width, color in ((48, 57, 20, QColor(theme.DARK["warning"])), (72, 57, 40, white),
                               (60, 67, 40, white)):
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(x, y, width, 5), 2.5, 2.5)


def _sound(painter: QPainter) -> None:
    _frame(painter, 10, 31, 56, 34, 0.4)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(theme.colors()["accent"]))
    for n, height in enumerate((14, 28, 44, 30, 56, 36, 48, 22, 12)):
        painter.drawRoundedRect(QRectF(82 + n * 7.5, 48 - height / 2, 4, height), 2, 2)


def _phone(painter: QPainter) -> None:
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(_line("text", 2))
    painter.drawRoundedRect(QRectF(57, 8, 46, 80), 8, 8)
    painter.drawLine(QPointF(76, 14), QPointF(84, 14))
    _frame(painter, 61, 34, 38, 24)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(theme.colors()["success"]))
    painter.drawEllipse(QPointF(102, 76), 11, 11)
    painter.setPen(_line("window", 2.5))
    painter.drawPolyline([QPointF(97, 76), QPointF(101, 80), QPointF(107.5, 72)])


PICTURES = {
    "cut": _cut,
    "smaller": _smaller,
    "vertical": _vertical,
    "captions": _captions,
    "sound": _sound,
    "phone": _phone
}


class JobPicture(QWidget):
    """The picture of a job on its plate; only its icon when `plain`."""

    def __init__(self, key: str, icon: str, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.key, self.icon, self.plain = key, icon, False
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        if self.plain:
            size = 24
            place = QRect(0, 0, size, size)
            place.moveCenter(self.rect().center())
            _icon(painter, self.icon, "tint_text", QRectF(place))
            return
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.colors()["panel"]))
        painter.drawRoundedRect(QRectF(self.rect()), 8, 8)
        scale = min(self.width() / SPACE.width(), self.height() / SPACE.height())
        painter.translate(QRectF(self.rect()).center())
        painter.scale(scale, scale)
        rtl = QApplication.layoutDirection() == Qt.LayoutDirection.RightToLeft
        if rtl and self.key in MIRRORED_IN_RTL:
            painter.scale(-1, 1)
        painter.translate(-SPACE.width() / 2, -SPACE.height() / 2)
        PICTURES[self.key](painter)


class JobTile(QPushButton):
    """A job: its picture, its name and what it does, or a low one with only its icon."""

    def __init__(self, key: str, icon: str, name: str, hint: str):
        super().__init__()
        self.key, self._does = key, tr(hint)
        self.setObjectName("job")
        self.setAccessibleName(tr(name))
        self.setAccessibleDescription(f"{tr(hint)}. {tr('Choose one, then your files.')}")
        self.picture = JobPicture(key, icon)
        self.name = label(tr(name), "jobTitle", wrap=True)
        self.hint = label(tr(hint), "muted", wrap=True)
        for text in (self.name, self.hint):
            text.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Minimum)
        self._box = QBoxLayout(QBoxLayout.Direction.TopToBottom, self)
        self._box.setContentsMargins(8, 8, 8, 8)
        self._box.addWidget(self.picture)
        self._words = QVBoxLayout()
        self._words.setContentsMargins(4, 0, 4, 0)
        self._words.setSpacing(2)
        self._words.addStretch(1)
        self._words.addWidget(self.name)
        self._words.addWidget(self.hint)
        self._words.addStretch(1)
        self._box.addLayout(self._words, 1)

    def height_for(self, width: int, picture: int) -> int:
        """How high it has to be to show its picture and all of its words."""
        room = width - 24 - (0 if picture else 48)
        words = self.name.heightForWidth(room) + 2 + self.hint.heightForWidth(room)
        return words + (picture + 28 if picture else 20)

    def arrange(self, width: int, height: int, picture: int) -> None:
        """Show it this size, with a picture of this height; 0 is the low one with an icon."""
        self.picture.plain = not picture
        if picture:
            self._box.setDirection(QBoxLayout.Direction.TopToBottom)
            self.picture.setFixedSize(width - 16, picture)
        else:
            self._box.setDirection(QBoxLayout.Direction.LeftToRight)  # (Qt mirrors it in Arabic)
            self.picture.setFixedSize(40, 40)
        self._box.setSpacing(8 if picture else 4)
        for end in (0, 3):  # beside the icon the words are in the middle, below a picture on top
            self._words.setStretch(end, 0 if picture and end == 0 else 1)
        self.setFixedSize(width, height)
        self.picture.update()

    def set_over(self, over: bool) -> None:
        """Files are being dragged over it."""
        if bool(self.property("over")) != over:
            self.hint.set_plain(tr("Let go to start") if over else self._does)
            self.setProperty("over", over)
            repolish(self)
