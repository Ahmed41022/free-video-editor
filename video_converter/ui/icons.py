"""A small built-in line-icon set, drawn as SVG and tinted to the current theme."""

from __future__ import annotations

from PySide6.QtCore import QRect, QByteArray, QRectF, Qt, QSize
from PySide6.QtGui import QIcon, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import QApplication

from . import theme

# 24x24 outline shapes; "C" is replaced with the theme color.
_SHAPES = {
    "play":
    '<path d="M8 5v14l11-7z" fill="C" stroke="none"/>',
    "pause":
    '<rect x="6" y="5" width="4" height="14" rx="1" fill="C" stroke="none"/>'
    '<rect x="14" y="5" width="4" height="14" rx="1" fill="C" stroke="none"/>',
    "back":
    '<path d="M11 7l-5 5 5 5M18 7l-5 5 5 5"/>',
    "forward":
    '<path d="M13 7l5 5-5 5M6 7l5 5-5 5"/>',
    "add":
    '<path d="M12 5v14M5 12h14"/>',
    "minus":
    '<path d="M5 12h14"/>',
    "folder":
    '<path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>',
    "trash":
    '<path d="M4 7h16M10 11v6M14 11v6M6 7l1 12a2 2 0 0 0 2 2h6a2 2 0 0 0 2-2l1-12M9 7V4h6v3"/>',
    "undo":
    '<path d="M9 14L4 9l5-5"/><path d="M4 9h10a6 6 0 0 1 0 12h-3"/>',
    "redo":
    '<path d="M15 14l5-5-5-5"/><path d="M20 9H10a6 6 0 0 0 0 12h3"/>',
    "export":
    '<path d="M12 15V3M7 8l5-5 5 5"/><path d="M5 13v6a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2v-6"/>',
    "sun":
    '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4'
    'M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
    "moon":
    '<path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z"/>',
    "close":
    '<path d="M6 6l12 12M18 6L6 18"/>',
    "open":
    '<path d="M14 4h6v6M20 4l-9 9"/><path d="M18 14v4a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2V8a2 2 0 0 '
    '1 2-2h4"/>',
    "volume":
    '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9a4 4 0 0 1 0 6M18.5 6.5a8 8 0 0 1 0 11"/>',
    "mute":
    '<path d="M4 9v6h4l5 4V5L8 9z"/><path d="M16 9l5 6M21 9l-5 6"/>',
    "mark_in":
    '<path d="M9 4H6v16h3M10 12h9M15 8l4 4-4 4"/>',
    "mark_out":
    '<path d="M15 4h3v16h-3M14 12H5M9 8l-4 4 4 4"/>',
    "split":
    '<path d="M12 3v18"/><path d="M8 8l-4 4 4 4M16 8l4 4-4 4"/>',
    "scissors":
    '<circle cx="6" cy="6" r="3"/><circle cx="6" cy="18" r="3"/>'
    '<path d="M20 4L8.1 15.9M14.5 14.5L20 20M8.1 8.1L12 12"/>',
    "compare":
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M12 3v18"/>',
    "rotate_left":
    '<path d="M4 4v5h5"/><path d="M5 9a8 8 0 1 1 1.5 7.5"/>',
    "rotate_right":
    '<path d="M20 4v5h-5"/><path d="M19 9a8 8 0 1 0-1.5 7.5"/>',
    "film":
    '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M7 4v16M17 4v16M3 9h4M3 15h4M17 '
    '9h4M17 15h4"/>',
    "music":
    '<path d="M9 18V6l11-2v12"/><circle cx="6" cy="18" r="3"/><circle cx="17" cy="16" r="3"/>',
    "camera":
    '<path d="M3 8a2 2 0 0 1 2-2h2l2-2h6l2 2h2a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z"/>'
    '<circle cx="12" cy="13" r="4"/>',
    "home":
    '<path d="M3 11l9-8 9 8"/><path d="M5 10v10h5v-6h4v6h5V10"/>',
    "save":
    '<path d="M5 3h11l4 4v13a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1z"/>'
    '<path d="M8 3v5h7V3M8 21v-7h8v7"/>',
    "phone":
    '<rect x="7" y="2" width="10" height="20" rx="2"/><path d="M11 18h2"/>',
    "crop":
    '<path d="M6 2v14a2 2 0 0 0 2 2h14M2 6h14a2 2 0 0 1 2 2v14"/>',
    "size":
    '<path d="M4 4h16v16H4z"/><path d="M9 15l6-6M10 9h5v5"/>',
    "shrink":
    '<path d="M20 4l-6.500 6.500M13.500 5v5.500H19M4 20l6.500-6.500M10.500 19v-5.500H5"/>',
    "speed":
    '<path d="M12 4a9 9 0 0 0-9 9c0 2 .6 3.600 1.600 5h14.800A9 9 0 0 0 21 13a9 9 0 0 0-9-9z"/>'
    '<path d="M12 13l4-4"/>',
    "palette":
    '<path d="M12 3a9 9 0 1 0 0 18c1.500 0 2-1 1.500-2.200-.6-1.300.2-2.800 1.800-2.800H18a3 3 0'
    ' 0 0 3-3c0-5-4-10-9-10z"/><circle cx="7.500" cy="11" r="1"/><circle cx="11" cy="7" r="1"/>'
    '<circle cx="16" cy="8" r="1"/>',
    "captions":
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M7 14h5M15 14h2"/>',
    "silence":
    '<path d="M3 10v4M7 7v10M11 11v2M15 11v2M19 7v10M22 10v4"/>',
    "search":
    '<circle cx="11" cy="11" r="6.500"/><path d="M20.500 20.500l-4.700-4.700"/>',
    "menu":
    '<path d="M4 7h16M4 12h16M4 17h16"/>',
    "down":
    '<path d="M6 9l6 6 6-6"/>',
    "check":
    '<path d="M5 12.500l4.500 4.500L19 7.500"/>',
    "star":
    '<path d="M12 3.500l2.600 5.500 6 .8-4.400 4.100 1.100 6L12 17l-5.300 2.900'
    ' 1.100-6L3.400 9.800l6-.8z"/>',
    "photo":
    '<rect x="3" y="4" width="18" height="16" rx="2"/><circle cx="8.500" cy="9.500" r="1.500"/>'
    '<path d="M4 18l5.500-5.500 4 4L16 14l4.500 4"/>',
    "mic":
    '<rect x="9" y="3" width="6" height="11" rx="3"/>'
    '<path d="M5.500 11.500a6.500 6.500 0 0 0 13 0M12 18v3"/>',
    "record":
    '<circle cx="12" cy="12" r="6" fill="C" stroke="none"/>',
    "stop":
    '<rect x="7" y="7" width="10" height="10" rx="1.500" fill="C" stroke="none"/>',
    "hide":
    '<path d="M4 4h5v5H4zM15 4h5v5h-5zM9.500 9.500h5v5h-5zM4 15h5v5H4zM15'
    ' 15h5v5h-5z" fill="C" stroke="none"/>',
    "settings":
    '<path d="M4 7h9M19 7h1M4 17h3M13 17h7"/><circle cx="16" cy="7" r="2.500"/>'
    '<circle cx="10" cy="17" r="2.500"/>',
    "more":
    '<path d="M5 12h.01M12 12h.01M19 12h.01"/>',
    "fit":
    '<path d="M4 9V4h5M20 9V4h-5M4 15v5h5M20 15v5h-5"/>',
    "flip":
    '<path d="M12 3v18M8 7l-5 10h5zM16 7l5 10h-5z"/>',
    "center":
    '<circle cx="12" cy="12" r="3"/><path d="M12 3v4M12 17v4M3 12h4M17 12h4"/>',
    "mail":
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M4 7l8 6 8-6"/>',
    "chat":
    '<path d="M4 5h16v11H9l-5 4z"/>',
    "whatsapp":
    '<path d="M4 20l1.300-4a8.500 8.500 0 1 1 3.200 3z"/>'
    '<path d="M9.500 8.500c0 3.500 2.500 6 6 6"/>',
    "onward":
    '<path d="M9 6l6 6-6 6"/>',
    "keyboard":
    '<rect x="2" y="6" width="20" height="12" rx="2"/>'
    '<path d="M6 10h.01M10 10h.01M14 10h.01M18 10h.01M8 14h8"/>',
    "tv":
    '<rect x="3" y="5" width="18" height="12" rx="2"/><path d="M9 21h6"/>',
    "gif":
    '<rect x="3" y="5" width="18" height="14" rx="2"/><path d="M8 5v14M16 5v14"/>',
    "same":
    '<path d="M12 3l9 5-9 5-9-5z"/><path d="M3 13l9 5 9-5"/>',
    "warning":
    '<path d="M12 4l9.500 16h-19z"/><path d="M12 10v4M12 17h.01"/>',
    "text":
    '<path d="M5 6V4h14v2M12 4v16M9 20h6"/>',
    "join":
    '<rect x="2" y="7" width="8" height="10" rx="1"/><rect x="14" y="7" width="8" height="10" '
    'rx="1"/><path d="M10 12h4"/>',
}

# Arrows that point back or forward in the user's writing direction: drawn flipped in a
# right-to-left language. (Icons tied to the timeline, like the trim marks and the skip buttons,
# stay as they are: time runs left to right.)
MIRRORED_IN_RTL = frozenset({"undo", "redo", "onward"})


def _draw(name: str, color: str, size: int, scale: int, mirror: bool) -> QPixmap:
    shape = _SHAPES[name].replace('"C"', f'"{color}"')
    svg = (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
        f'stroke="{color}" '
        f'stroke-width="2" stroke-linecap="round" stroke-linejoin="round">{shape}</svg>')
    renderer = QSvgRenderer(QByteArray(svg.encode()))
    pixmap = QPixmap(size * scale, size * scale)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    if mirror:
        painter.translate(size * scale, 0)
        painter.scale(-1, 1)
    renderer.render(painter, QRectF(0, 0, size * scale, size * scale))
    painter.end()
    pixmap.setDevicePixelRatio(scale)
    return pixmap


def icon(name: str, color: str | None = None, size: int = 20) -> QIcon:
    """The picture `name` in `color` (the theme's text color), and pale for what is off."""
    color = color or theme.colors()["text"]
    mirror = name in MIRRORED_IN_RTL and QApplication.layoutDirection(
    ) == Qt.LayoutDirection.RightToLeft
    result = QIcon()
    for scale in (1, 2):
        result.addPixmap(_draw(name, color, size, scale, mirror))
        result.addPixmap(
            _draw(name,
                  theme.colors()["faint"], size, scale, mirror), QIcon.Mode.Disabled)
    return result


def beside_text(
        name: str, color: str | None = None, rtl: bool | None = None, size: int = 18,
        gap: int = 6) -> QIcon:
    """`name` with some room between it and the words next to it. `rtl` is the direction of the
    button, when that isn't the app's."""
    picture, result = icon(name, color, size), QIcon()
    if rtl is None:
        rtl = QApplication.layoutDirection() == Qt.LayoutDirection.RightToLeft
    for mode in (QIcon.Mode.Normal, QIcon.Mode.Disabled):
        for scale in (1, 2):
            pixmap = QPixmap((size + gap) * scale, size * scale)
            pixmap.fill(Qt.GlobalColor.transparent)
            painter = QPainter(pixmap)
            # (the place is given in full, or a pixmap made for a fine screen is drawn smaller)
            place = QRect(gap * scale if rtl else 0, 0, size * scale, size * scale)
            painter.drawPixmap(place, picture.pixmap(QSize(size, size), scale, mode))
            painter.end()
            pixmap.setDevicePixelRatio(scale)
            result.addPixmap(pixmap, mode)
    return result


def two_tone(name: str, color: str, chosen: str, size: int = 22) -> QIcon:
    """`name` in the theme's color `color`, and in `chosen` while its button is down."""
    c = theme.colors()
    result = icon(name, c[color], size)
    for scale in (1, 2):
        pixmap = icon(name, c[chosen], size).pixmap(QSize(size, size), scale)
        result.addPixmap(pixmap, QIcon.Mode.Normal, QIcon.State.On)
    return result
