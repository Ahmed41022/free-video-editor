"""Captions on the picture while editing, laid out the way the export lays them out.

The export's captions are drawn by libass. It counts a font's size as the height of a line (not of
the letters alone), keeps a margin to the edges, and moves words down so that the lines of a
caption are about as long as each other. The same is done here, or a caption that looks right
while editing would be somewhere else in the finished video."""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QTransform

from ..captions import Subtitles
from ..fonts import subtitle_font

MARGIN_X, MARGIN_Y = 10 / 384, 10 / 288  # of the picture's width and height


@dataclass(frozen=True)
class Caption:
    """What is said now, and how captions look."""
    text: str
    style: Subtitles


def balanced_lines(text: str, width: Callable[[str], float], room: float) -> list[str]:
    """`text` in lines no wider than `room`, then evened out: the last word of a line goes down
    for as long as that makes it and the next one more alike."""
    result: list[str] = []
    for part in text.split("\n"):
        lines: list[list[str]] = [[]]
        for word in part.split():
            if lines[-1] and width(" ".join([*lines[-1], word])) > room:
                lines.append([])
            lines[-1].append(word)
        moved = True
        while moved:
            moved = False
            for upper, lower in zip(lines, lines[1:]):
                if len(upper) < 2:
                    continue
                before = abs(width(" ".join(upper)) - width(" ".join(lower)))
                after = abs(width(" ".join(upper[:-1])) - width(" ".join([upper[-1], *lower])))
                if after < before:
                    lower.insert(0, upper.pop())
                    moved = True
        result += [" ".join(line) for line in lines]
    return result


@lru_cache(maxsize=32)
def _letters(
        text: str, family: str, bold: bool, size: float, position: str, width: float,
        height: float) -> QPainterPath:
    """The outlines of the letters, for a picture of this size (a caption is drawn again for every
    frame it is on)."""
    line = size * height
    font = QFont(subtitle_font(family, bold, text))
    font.setBold(bold)
    font.setPixelSize(200)
    metrics = QFontMetricsF(font)
    scale = line / max(metrics.ascent() + metrics.descent(), 1.0)
    lines = balanced_lines(
        text, lambda words: metrics.horizontalAdvance(words) * scale, width * (1 - 2 * MARGIN_X))
    whole, edge = line * len(lines), height * MARGIN_Y
    top = {"top": edge, "middle": (height - whole) / 2}.get(position, height - edge - whole)
    result = QPainterPath()
    result.setFillRule(Qt.FillRule.WindingFill)
    for n, words in enumerate(lines):
        drawn = QPainterPath()
        drawn.addText(0, metrics.ascent(), font, words)
        left = (width - metrics.horizontalAdvance(words) * scale) / 2
        result.addPath(QTransform().translate(left, top + n * line).scale(scale, scale).map(drawn))
    return result


def draw_caption(p: QPainter, caption: Caption, out: QRectF) -> None:
    """Draw it on the finished picture, which is shown at `out`."""
    style = caption.style
    letters = _letters(
        caption.text, style.font, style.bold, style.size, style.position, out.width(),
        out.height()).translated(out.topLeft())
    if style.outline > 0:
        pen = QPen(QColor(style.outline_color))
        pen.setWidthF(max(2 * style.outline * style.size * out.height(), 1.0))
        pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
        p.setPen(pen)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(letters)
    p.fillPath(letters, QColor(style.color))
