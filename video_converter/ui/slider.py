"""The slider used everywhere in the app."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QSizePolicy, QSlider, QWidget

from . import theme

HANDLE = 8  # the handle's radius


class Slider(QSlider):
    """A slider that shows how far its value is from normal: the colored part runs from there to
    the handle, and there is none while nothing was changed. Normal is in the middle when there is
    room on both sides of it, whatever the two ends are. A double click goes back to it."""

    def __init__(self, normal: Optional[float] = None, parent: Optional[QWidget] = None):
        super().__init__(Qt.Orientation.Horizontal, parent)
        self._normal = normal
        self._held = 0.0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(48)

    def sizeHint(self) -> QSize:
        return QSize(100, 24)

    def minimumSizeHint(self) -> QSize:
        return QSize(48, 24)

    @property
    def normal(self) -> float:
        return self.minimum() if self._normal is None else self._normal

    # ----- where a value is

    def share(self, value: float) -> float:
        """Where `value` is, from 0 to 1."""
        low, high, normal = self.minimum(), self.maximum(), self.normal
        if normal <= low or normal >= high:
            return (value - low) / max(high - low, 1)
        if value <= normal:
            return (value - low) / (normal - low) / 2
        return 0.5 + (value - normal) / (high - normal) / 2

    def value_at(self, share: float) -> int:
        low, high, normal = self.minimum(), self.maximum(), self.normal
        share = min(max(share, 0.0), 1.0)
        if normal <= low or normal >= high:
            return round(low + share * (high - low))
        if share <= 0.5:
            return round(low + share * 2 * (normal - low))
        return round(normal + (share - 0.5) * 2 * (high - normal))

    def _x(self, value: float) -> float:
        share = self.share(value)
        if self.isRightToLeft():
            share = 1 - share
        return HANDLE + 2 + share * (self.width() - 2 * HANDLE - 4)

    def _at(self, x: float) -> int:
        share = (x - HANDLE - 2) / max(self.width() - 2 * HANDLE - 4, 1)
        return self.value_at(1 - share if self.isRightToLeft() else share)

    # ----- the mouse

    def mousePressEvent(self, event) -> None:
        if event.button() != Qt.MouseButton.LeftButton:
            event.ignore()
            return
        self.setSliderDown(True)
        self._held = event.position().x() - self._x(self.value())  # where on the handle
        if abs(self._held) > HANDLE:
            self._held = 0.0
            self.setSliderPosition(self._at(event.position().x()))

    def mouseMoveEvent(self, event) -> None:
        if self.isSliderDown():
            x = event.position().x() - self._held
            value = self._at(x)
            # It catches a little at normal, which would be hard to find again by hand.
            near = abs(x - self._x(self.normal)) < 4
            self.setSliderPosition(round(self.normal) if near else value)

    def mouseReleaseEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self.isSliderDown():
            self.setSliderDown(False)

    def mouseDoubleClickEvent(self, event) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._normal is not None:
            self.setValue(round(self.normal))

    # ----- the look

    def paintEvent(self, event) -> None:
        c, p = theme.colors(), QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        p.setPen(Qt.PenStyle.NoPen)
        middle = self.height() / 2
        on = self.isEnabled()
        p.setBrush(QColor(c["track"]))
        p.drawRoundedRect(QRectF(HANDLE, middle - 2, self.width() - 2 * HANDLE, 4), 2, 2)
        here, normal = self._x(self.sliderPosition()), self._x(self.normal)
        if on and abs(here - normal) > 0.5:
            p.setBrush(QColor(c["accent"]))
            p.drawRoundedRect(QRectF(min(here, normal), middle - 2, abs(here - normal), 4), 2, 2)
        if self._normal is not None and self.minimum() < self.normal:
            p.setBrush(QColor(c["faint"]))
            p.drawRoundedRect(QRectF(normal - 1, middle - 5, 2, 10), 1, 1)
        p.setBrush(QColor(c["text" if on else "faint"]))
        if self.hasFocus():
            p.setPen(QPen(QColor(c["accent"]), 3))
        p.drawEllipse(QPointF(here, middle), HANDLE, HANDLE)
