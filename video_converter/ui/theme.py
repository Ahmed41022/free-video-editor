"""Dark and light themes for the Qt interface."""

from __future__ import annotations

import hashlib
import tempfile
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

# One set of names for both themes. Blue ("accent") is for the one main button and for what is
# selected, red ("danger") for cutting and for errors; everything else is a shade of grey.
DARK = {
    "window": "#141518",  # behind everything
    "panel": "#1a1b1f",  # the timeline, panels and windows
    "base": "#101114",  # boxes to type in
    "raised": "#26282e",  # buttons and cards
    "hover": "#30333b",
    "pressed": "#3b3f49",  # also the chosen one of a few buttons side by side
    "border": "#33363e",
    "line": "#24262c",  # between two areas
    "text": "#ececf0",
    "muted": "#a2a4ae",
    "faint": "#6f727d",
    "accent": "#4f8cff",
    "accent_hover": "#6a9dff",
    "accent_text": "#08152e",
    "tint": "#22304d",  # behind something selected
    "tint_text": "#a9c5ff",
    "danger": "#ff8585",
    "warning": "#f5b840",
    "trim": "#f5b840",  # the handles at the ends of the timeline
    "success": "#4cc38a",
    "hidden": "#c49bff",  # hidden areas on the timeline
    "video_bg": "#0c0d0f",
    "track": "#33363e",
    "selection": "#2b4170",
    "focus": "#ffffff",
    "toast_link": "#1b47a8",  # on a message, which has the other theme's colors
}
LIGHT = {
    "window": "#f3f4f6",
    "panel": "#ffffff",
    "base": "#ffffff",
    "raised": "#eceef2",
    "hover": "#e0e3e9",
    "pressed": "#d0d4dd",
    "border": "#d3d6de",
    "line": "#e3e5ea",
    "text": "#1a1b1f",
    "muted": "#5c5f6a",
    "faint": "#8b8f9b",
    "accent": "#2563eb",
    "accent_hover": "#1d4fd0",
    "accent_text": "#ffffff",
    "tint": "#dde8ff",
    "tint_text": "#1b47a8",
    "danger": "#c62828",
    "warning": "#a86400",
    "trim": "#e39a12",
    "success": "#177a48",
    "hidden": "#7a3fc4",
    "video_bg": "#17181b",
    "track": "#cfd3db",
    "selection": "#cddcfb",
    "focus": "#1a1b1f",
    "toast_link": "#a9c5ff",
}

_current = dict(DARK)

_applied: dict[int, str] = {}  # the application (by id) the theme was last set on, and which one


def colors() -> dict[str, str]:
    """The active theme's colors, for widgets that paint themselves."""
    return _current


def icon_folder(c: dict[str, str]) -> str:
    """A folder with the few small pictures a style sheet needs as files (the arrow of a list, the
    tick of a box), in the colors of `c`. Made once for each theme, among the temporary files."""
    key = hashlib.sha256("|".join(c.values()).encode()).hexdigest()[:12]
    folder = Path(tempfile.gettempdir()) / f"free-video-editor-look-{key}"
    shapes = {
        "down": ("M6 9l6 6 6-6", c["muted"]),
        "up": ("M6 15l6-6 6 6", c["muted"]),
        "tick": ("M5 12.5l4.5 4.5L19 7.5", c["accent_text"])
    }
    try:
        folder.mkdir(exist_ok=True)
        for name, (path, color) in shapes.items():
            target = folder / f"{name}.svg"
            if not target.is_file():
                target.write_text(
                    f'<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24" fill="none" '
                    f'stroke="{color}" stroke-width="2.6" stroke-linecap="round" '
                    f'stroke-linejoin="round"><path d="{path}"/></svg>', encoding="utf-8")
    except OSError:
        pass  # the boxes are then drawn without their tick's picture, but still change color
    return folder.as_posix()


def style_sheet(c: dict[str, str], pictures: str) -> str:
    """The look of every control. (Sizes are in the 4 pixel steps the whole window uses.)"""
    return f"""
        QWidget {{ font-size: 10pt; }}
        QMainWindow {{ background: {c['window']}; }}
        QDialogButtonBox, QMessageBox {{ button-layout: 3; }}
        QDialog, QMenu, QMessageBox {{ background: {c['panel']}; }}
        QToolTip {{ background: {c['raised']}; color: {c['text']};
                    border: 1px solid {c['border']}; padding: 5px 8px; }}
        QMenu {{ border: 1px solid {c['border']}; border-radius: 10px; padding: 6px; }}
        QMenu::item {{ padding: 7px 28px 7px 12px; border-radius: 6px; }}
        QMenu::item:selected {{ background: {c['hover']}; }}
        QMenu::item:disabled {{ color: {c['faint']}; }}
        QMenu::separator {{ height: 1px; background: {c['border']}; margin: 6px 8px; }}
        QMenu::indicator {{ width: 14px; height: 14px; }}
        QMenu::indicator:checked {{ image: url({pictures}/tick.svg); background: {c['accent']};
                                    border-radius: 4px; }}

        QPushButton {{ background: {c['raised']}; border: 2px solid transparent;
                       border-radius: 8px; padding: 5px 12px; color: {c['text']}; }}
        QPushButton:hover {{ background: {c['hover']}; }}
        QPushButton:pressed {{ background: {c['pressed']}; }}
        QPushButton:checked {{ background: {c['tint']}; color: {c['tint_text']};
                               border-color: {c['accent']}; }}
        QPushButton:disabled {{ color: {c['faint']}; background: {c['raised']}; }}
        QPushButton[keys="true"]:focus, QToolButton[keys="true"]:focus {{
            border: 2px solid {c['focus']}; }}
        QPushButton#primary {{ background: {c['accent']}; color: {c['accent_text']};
                               font-weight: 600; padding: 6px 18px; }}
        QPushButton#primary:hover {{ background: {c['accent_hover']}; }}
        QPushButton#primary[keys="true"]:focus {{ border-color: {c['focus']}; }}
        QPushButton#primary:disabled {{ background: {c['raised']}; color: {c['faint']}; }}
        QPushButton#search {{ background: {c['panel']}; color: {c['muted']}; }}
        QPushButton#search:hover {{ background: {c['hover']}; }}
        QPushButton#quiet {{ background: transparent; }}
        QPushButton#quiet:hover {{ background: {c['hover']}; }}
        QPushButton#danger {{ background: transparent; color: {c['danger']}; }}
        QPushButton#danger:hover {{ background: {c['hover']}; }}
        QPushButton#dangerFill {{ background: {c['danger']}; color: {c['window']};
                                  font-weight: 600; padding: 6px 18px; }}
        QPushButton#dangerFill:hover {{ background: {c['danger']}; }}
        QPushButton#dangerFill[keys="true"]:focus {{ border-color: {c['focus']}; }}
        QPushButton#danger:disabled {{ color: {c['faint']}; background: transparent; }}
        QPushButton#status {{ background: {c['tint']}; color: {c['tint_text']}; }}
        QPushButton#statusBad {{ background: {c['raised']}; color: {c['danger']};
                                 border-color: {c['danger']}; }}
        QPushButton#onCard {{ background: {c['hover']}; }}
        QPushButton#onCard:hover {{ background: {c['pressed']}; }}
        QPushButton#chip {{ padding: 4px 8px; }}
        QPushButton#link {{ background: transparent; color: {c['tint_text']}; padding: 4px 6px; }}
        QPushButton#link[start="true"] {{ padding: 4px 0; border: none; text-align: left; }}
        QPushButton#link[start="true"][keys="true"]:focus {{ text-decoration: underline; }}
        QPushButton#link:checked {{ background: transparent; color: {c['tint_text']};
                                    border-color: transparent; }}
        QPushButton#link:hover {{ text-decoration: underline; }}
        QPushButton#card, QFrame#card {{ background: {c['raised']}; border-radius: 12px;
                                         padding: 0; text-align: left; }}
        QPushButton#card:checked {{ background: {c['tint']}; border-color: {c['accent']}; }}
        QPushButton#card[keys="true"]:focus {{ border-color: {c['focus']}; }}
        QPushButton#job {{ background: {c['raised']}; border-radius: 12px; padding: 0; }}
        QPushButton#job:hover, QPushButton#card:hover {{ background: {c['hover']};
                                                         border-color: {c['border']}; }}
        QPushButton#job:pressed {{ background: {c['pressed']}; }}
        QPushButton#job[keys="true"]:focus {{ border-color: {c['focus']}; }}
        QPushButton#job[over="true"] {{ background: {c['tint']}; border-color: {c['accent']}; }}

        QToolButton {{ background: transparent; border: 2px solid transparent; border-radius: 8px;
                       padding: 5px; color: {c['text']}; }}
        QToolButton:hover {{ background: {c['hover']}; }}
        QToolButton:checked {{ background: {c['tint']}; color: {c['tint_text']}; }}
        QToolButton:disabled {{ color: {c['faint']}; }}
        QToolButton::menu-indicator {{ image: none; }}
        QToolButton#tool {{ border-radius: 12px; padding: 8px 2px; color: {c['muted']};
                            font-size: 9pt; }}
        QToolButton#tool[compact="true"] {{ padding: 2px; }}
        QToolButton#tool:hover {{ color: {c['text']}; }}
        QToolButton#tool:checked {{ color: {c['tint_text']}; }}
        QToolButton#tool:disabled {{ color: {c['faint']}; background: transparent; }}
        QToolButton#play {{ background: {c['text']}; border-radius: 22px; }}
        QToolButton#play:hover {{ background: {c['muted']}; }}
        QToolButton#play:disabled {{ background: {c['raised']}; }}
        QToolButton#sectionHeader {{ font-weight: 600; padding: 6px 0; text-align: left; }}
        QToolButton#sectionHeader:hover, QToolButton#sectionHeader:checked {{
            background: transparent; color: {c['text']}; }}

        QFrame#segments {{ background: {c['raised']}; border-radius: 9px; }}
        QFrame#segments QPushButton {{ background: transparent; border-radius: 7px;
                                       padding: 3px 10px; }}
        QFrame#segments QPushButton:hover {{ background: {c['hover']}; }}
        QFrame#segments QPushButton:checked {{ background: {c['tint']}; color: {c['tint_text']};
                                               border-color: {c['accent']}; }}
        QFrame#segments QPushButton[keys="true"]:focus {{ border-color: {c['focus']}; }}

        QLineEdit, QPlainTextEdit, QTextEdit, QAbstractSpinBox, QComboBox {{
            background: {c['base']}; border: 1px solid {c['border']}; border-radius: 8px;
            padding: 5px 9px; color: {c['text']}; selection-background-color: {c['accent']};
            selection-color: {c['accent_text']}; }}
        QLineEdit:hover, QAbstractSpinBox:hover, QComboBox:hover {{ border-color: {c['faint']}; }}
        QLineEdit:focus, QPlainTextEdit:focus, QTextEdit:focus, QAbstractSpinBox:focus,
        QComboBox:focus {{ border: 2px solid {c['accent']}; padding: 4px 8px; }}
        QLineEdit:disabled, QAbstractSpinBox:disabled, QComboBox:disabled {{
            color: {c['faint']}; }}
        QComboBox::drop-down {{ border: none; width: 24px; }}
        QComboBox::down-arrow {{ image: url({pictures}/down.svg); width: 14px; height: 14px; }}
        QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['border']};
            border-radius: 8px; padding: 4px; outline: none;
            selection-background-color: {c['hover']}; selection-color: {c['text']}; }}
        QAbstractSpinBox::up-button, QAbstractSpinBox::down-button {{
            background: transparent; border: none; width: 20px; }}
        QAbstractSpinBox::up-arrow {{ image: url({pictures}/up.svg); width: 11px; height: 11px; }}
        QAbstractSpinBox::down-arrow {{ image: url({pictures}/down.svg); width: 11px;
                                        height: 11px; }}

        QCheckBox, QRadioButton {{ spacing: 9px; padding: 3px 0; }}
        QCheckBox::indicator {{ width: 17px; height: 17px; border-radius: 5px;
                                border: 2px solid {c['faint']}; background: transparent; }}
        QCheckBox::indicator:hover {{ border-color: {c['text']}; }}
        QCheckBox::indicator:checked {{ background: {c['accent']}; border-color: {c['accent']};
                                        image: url({pictures}/tick.svg); }}
        QCheckBox::indicator:disabled {{ border-color: {c['border']}; }}
        QCheckBox::indicator:checked:disabled {{ background: {c['pressed']};
                                                 border-color: {c['pressed']}; }}
        QCheckBox[keys="true"]::indicator:focus {{ border-color: {c['focus']}; }}
        QCheckBox:disabled {{ color: {c['faint']}; }}

        QSlider {{ min-height: 24px; }}
        QSlider::groove:horizontal {{ height: 4px; background: {c['track']}; border-radius: 2px; }}
        QSlider::sub-page:horizontal {{ background: {c['accent']}; border-radius: 2px; }}
        QSlider::handle:horizontal {{ background: {c['text']}; width: 16px; height: 16px;
                                      margin: -6px 0; border-radius: 8px; }}
        QSlider::handle:horizontal:focus {{ border: 3px solid {c['accent']}; width: 14px;
                                            height: 14px; margin: -8px 0; border-radius: 10px; }}
        QSlider::sub-page:horizontal:disabled {{ background: {c['track']}; }}
        QSlider::handle:horizontal:disabled {{ background: {c['faint']}; }}

        QScrollBar:vertical {{ background: transparent; width: 10px; margin: 2px; }}
        QScrollBar:horizontal {{ background: transparent; height: 10px; margin: 2px; }}
        QScrollBar::handle {{ background: {c['pressed']}; border-radius: 3px; }}
        QScrollBar::handle:vertical {{ min-height: 32px; }}
        QScrollBar::handle:horizontal {{ min-width: 32px; }}
        QScrollBar::handle:hover {{ background: {c['faint']}; }}
        QScrollBar::add-line, QScrollBar::sub-line {{ width: 0; height: 0; }}
        QScrollBar::add-page, QScrollBar::sub-page {{ background: transparent; }}

        QListView, QTreeView, QTableView {{ background: transparent; border: none;
                                            outline: none; }}
        QListView#boxed {{ background: {c['base']}; border: 1px solid {c['border']};
                           border-radius: 8px; padding: 6px; }}
        QListWidget::item {{ border-radius: 8px; padding: 5px; }}
        QListWidget::item:hover {{ background: {c['hover']}; }}
        QListWidget::item:selected {{ background: {c['tint']}; color: {c['text']}; }}
        QHeaderView::section {{ background: {c['panel']}; color: {c['muted']}; border: none;
                                padding: 6px; }}
        QTableView#captions::item {{ padding: 0 6px; border-bottom: 1px solid {c['line']}; }}
        QTableView#captions::item:selected {{ background: {c['tint']}; color: {c['text']}; }}
        QScrollArea {{ background: transparent; border: none; }}
        QScrollArea > QWidget > QWidget {{ background: transparent; }}
        QSplitter::handle {{ background: {c['line']}; }}
        QSplitter::handle:horizontal {{ width: 1px; }}
        QSplitter::handle:vertical {{ height: 1px; }}
        QProgressBar {{ background: {c['track']}; border: none; border-radius: 3px; height: 6px;
                        text-align: center; color: transparent; }}
        QProgressBar::chunk {{ background: {c['accent']}; border-radius: 3px; }}

        QLabel {{ background: transparent; }}
        QLabel#muted {{ color: {c['muted']}; }}
        QLabel#heading {{ font-weight: 600; }}
        QLabel#recording {{ color: {c['muted']}; }}
        QLabel#recording[on="true"] {{ color: {c['text']}; font-size: 12pt; font-weight: 600; }}
        QLabel#panelTitle {{ font-size: 12pt; font-weight: 600; }}
        QLabel#windowTitle {{ font-size: 16pt; font-weight: 600; }}
        QLabel#homeTitle {{ font-size: 18pt; font-weight: 600; }}
        QLabel#homeTitle[look="tall"] {{ font-size: 22pt; }}
        QLabel#homeTitle[look="low"] {{ font-size: 14pt; }}
        QLabel#jobTitle {{ font-size: 11pt; font-weight: 600; }}
        QLabel#nothingTitle {{ color: {DARK['text']}; font-size: 14pt; font-weight: 600; }}
        QLabel#nothingLine {{ color: {DARK['muted']}; }}
        QLabel#onTint {{ color: {c['tint_text']}; font-weight: 600; }}
        QLabel#cardTitle {{ font-weight: 600; }}
        QLabel#cardPicture {{ background: {c['video_bg']}; border-radius: 10px; }}
        QLabel#good {{ color: {c['success']}; }}
        QLabel#warning {{ color: {c['warning']}; }}
        QLabel#key {{ background: {c['raised']}; border-radius: 5px; padding: 2px 7px; }}
        QLabel#error {{ color: {c['danger']}; }}
        QLabel#notice {{ background: {c['tint']}; color: {c['tint_text']}; border-radius: 8px;
                         padding: 7px 10px; }}
        QFrame#toast {{ background: {c['text']}; border-radius: 10px;
                        border: 1px solid {c['muted']}; }}
        QFrame#toast QLabel {{ color: {c['window']}; }}
        QFrame#toast QPushButton {{ background: transparent; color: {c['toast_link']};
                                    font-weight: 600; padding: 2px 8px; }}
        QFrame#panelHead {{ background: {c['panel']}; border: none;
                            border-bottom: 1px solid {c['panel']}; }}
        QFrame#panelHead[scrolled="true"] {{ border-bottom-color: {c['line']}; }}
        QFrame#panel, QWidget#panel {{ background: {c['panel']}; }}
        QFrame#section {{ background: transparent; border: none; }}
        QFrame#floating {{ background: {c['panel']}; border: 1px solid {c['border']};
                           border-radius: 14px; }}
        QFrame#jobRow {{ background: transparent; border: none;
                         border-top: 1px solid {c['line']}; }}
        QProgressBar#thin {{ border-radius: 1px; height: 3px; }}
        QProgressBar#thin::chunk {{ border-radius: 1px; }}
        QFrame#drop {{ background: {c['panel']}; border: 2px dashed {c['border']};
                       border-radius: 20px; }}
        QFrame#drop[over="true"] {{ border-color: {c['accent']}; background: {c['tint']}; }}
        QFrame#recovery {{ background: {c['tint']}; border-radius: 12px; }}
        QFrame#rule {{ background: {c['line']}; max-height: 1px; min-height: 1px; border: none; }}
    """


def resolve(mode: str, app: QApplication) -> str:
    """Turn "system" into "dark" or "light" using the Windows setting."""
    if mode in ("dark", "light"):
        return mode
    scheme = app.styleHints().colorScheme()
    return "light" if scheme == Qt.ColorScheme.Light else "dark"


def apply_theme(app: QApplication, mode: str = "system") -> str:
    """Apply a theme and return the resolved mode ("dark" or "light")."""
    resolved = resolve(mode, app)
    c = DARK if resolved == "dark" else LIGHT
    _current.clear()
    _current.update(c)

    palette = QPalette()
    role = QPalette.ColorRole
    for r, key in ((role.Window, "window"), (role.Base, "base"), (role.AlternateBase, "panel"),
                   (role.Button, "raised"), (role.Text, "text"), (role.WindowText, "text"),
                   (role.ButtonText, "text"), (role.ToolTipBase, "raised"),
                   (role.ToolTipText, "text"), (role.Highlight, "accent"),
                   (role.HighlightedText, "accent_text"), (role.PlaceholderText,
                                                           "muted"), (role.Link, "accent")):
        palette.setColor(r, QColor(c[key]))
    disabled = QPalette.ColorGroup.Disabled
    for r in (role.Text, role.WindowText, role.ButtonText):
        palette.setColor(disabled, r, QColor(c["muted"]))
    sheet = style_sheet(c, icon_folder(c))
    # Measured in the test suite (Windows): setting these on the application for every new window
    # took seconds per window once many widgets were alive, which fits Qt styling every live widget
    # again (not checked in Qt's own code). So with the same theme already in place (a second
    # window, or the same choice made again) nothing is set. What counts as "in place" is read back
    # from the application, so a change made by anything else is put right as before.
    if _applied.get(
            id(app)) == resolved and app.styleSheet() == sheet and app.palette() == palette:
        return resolved
    app.setStyle("Fusion")
    app.setPalette(palette)
    app.setStyleSheet(sheet)
    _applied.clear()
    _applied[id(app)] = resolved
    return resolved
