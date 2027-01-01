"""A label that is right in a right-to-left language too."""

from __future__ import annotations

import html
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QWidget

from ..i18n import is_rtl


class Text(QLabel):
    """A label for the start page. In a right-to-left language its paragraph is right to left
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


def label(text: str, name: str = "", wrap: bool = False) -> Text:
    """A `Text` that lets clicks through to what it is on."""
    result = Text(text)
    if name:
        result.setObjectName(name)
    result.setWordWrap(wrap)
    result.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
    return result
