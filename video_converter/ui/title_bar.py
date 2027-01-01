"""The bar Windows draws at the top of every window, in the app's own colors.

Left alone it takes the color chosen in Windows, and the window looks like two things put
together."""

from __future__ import annotations

import sys

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import QApplication, QDialog, QWidget

from . import theme

# What can be set with DwmSetWindowAttribute. The colors need Windows 11; Windows 10 only knows
# whether the bar is dark, and answers the others with an error that changes nothing.
DARK, BORDER, CAPTION, TEXT = 20, 34, 35, 36


def _set(handle: int, attribute: int, value: int) -> int:
    """Returns 0 if it was taken."""
    import ctypes
    from ctypes import wintypes

    number = ctypes.c_int(value)
    return ctypes.windll.dwmapi.DwmSetWindowAttribute(
        wintypes.HWND(handle), wintypes.DWORD(attribute), ctypes.byref(number),
        ctypes.sizeof(number))


def _number(name: str) -> int:
    """A color of the theme the way Windows writes it: blue, green, red."""
    color = QColor(theme.colors()[name])
    return color.blue() << 16 | color.green() << 8 | color.red()


def values(window: QWidget) -> dict[int, int]:
    """What the bar of `window` is set to: the same color as what is right below it."""
    below = "panel" if isinstance(window, QDialog) else "window"
    return {
        DARK: int(QColor(theme.colors()["window"]).lightness() < 128),
        BORDER: _number("border"),
        CAPTION: _number(below),
        TEXT: _number("text")
    }


def has_bar(widget: QObject) -> bool:
    """Whether it is a window with a bar (a menu, a tip or a list that drops down has none)."""
    return isinstance(widget, QWidget) and widget.isWindow() and widget.windowType() in (
        Qt.WindowType.Window, Qt.WindowType.Dialog)


def match(window: QWidget) -> None:
    """Give the bar of `window` the colors of the theme."""
    if sys.platform != "win32" or QGuiApplication.platformName() != "windows":
        return
    try:
        handle = int(window.winId())
        for attribute, value in values(window).items():
            _set(handle, attribute, value)
    except (AttributeError, OSError):  # a Windows without it: the bar stays as it is
        pass


def match_all() -> None:
    """The theme changed."""
    for widget in QApplication.topLevelWidgets():
        if has_bar(widget) and widget.isVisible():
            match(widget)
