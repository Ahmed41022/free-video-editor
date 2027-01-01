"""The one look of every window that asks something: a title, a few words, what there is to choose,
and below a line Cancel and then the button that does it, named after what it does."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QVBoxLayout, QWidget,
)

from .. import APP_NAME, __version__, diagnostics
from ..i18n import isolate, tr
from .parts import Note, faint, lead, rule

WEBSITE = "https://ahmed41022.github.io/free-video-editor/"


class Dialog(QDialog):
    """The frame. What it asks goes into `body`; `foot` ends it."""

    def __init__(
            self, title: str, parent: Optional[QWidget] = None, intro: str = "", width: int = 460,
            bar: str = ""):
        super().__init__(parent)
        self.setWindowTitle(bar or title)
        self.setModal(True)
        self.setMinimumWidth(width)
        self._outer = QVBoxLayout(self)
        self._outer.setContentsMargins(0, 0, 0, 0)
        self._outer.setSpacing(0)
        holder = QWidget()
        self.body = QVBoxLayout(holder)
        self.body.setContentsMargins(24, 20, 24, 18)
        self.body.setSpacing(12)
        self._outer.addWidget(holder, 1)
        self.title = Note(title)
        self.title.setObjectName("windowTitle")
        self.title.setWordWrap(True)
        self.body.addWidget(lead(self.title))
        self.intro = faint(intro)
        self.intro.setVisible(bool(intro))
        self.body.addWidget(self.intro)
        if intro:
            self.body.addSpacing(6)
        self.foot_words = QLabel()  # at the start of the foot, when there is something to say
        self.foot_words.setObjectName("muted")
        self.cancel_button: Optional[QPushButton] = None
        self._fitted = False

    def showEvent(self, event) -> None:
        """Just high enough for its words at the width it has."""
        if not self._fitted and not self.testAttribute(Qt.WidgetAttribute.WA_Resized):
            high = self.layout().totalHeightForWidth(self.width())
            if high > 0:
                self.resize(self.width(), high)
        self._fitted = True
        super().showEvent(event)

    def foot(self, does: str, danger: bool = False, cancel: Optional[str] = None) -> QPushButton:
        """Cancel (called `cancel`; "" leaves it out) and the button that `does` it, which is
        returned. Nothing is connected to that one."""
        if not any(self.body.stretch(n) for n in range(self.body.count())):
            self.body.addStretch(1)  # what is left over goes below, not between the words
        self._outer.addWidget(rule())
        row = self.foot_row = QHBoxLayout()
        row.setContentsMargins(24, 12, 24, 14)
        row.setSpacing(10)
        row.addWidget(lead(self.foot_words), 1)
        if cancel != "":
            self.cancel_button = QPushButton(cancel or tr("Cancel"))
            self.cancel_button.setAutoDefault(False)
            self.cancel_button.setMinimumHeight(36)
            self.cancel_button.clicked.connect(self.reject)
            row.addWidget(self.cancel_button)
        button = QPushButton(does)
        button.setObjectName("dangerFill" if danger else "primary")
        button.setMinimumHeight(36)
        button.setDefault(not danger)  # Enter never destroys anything
        button.setAutoDefault(not danger)
        row.addWidget(button)
        self._outer.addLayout(row)
        return button


def question(
        parent: Optional[QWidget], title: str, text: str, yes: str, no: str = "",
        danger: bool = False) -> bool:
    """Ask whether to do something. `yes` says what is done."""
    window = Dialog(title, parent, text, 420, APP_NAME)
    window.foot(yes, danger, no or None).clicked.connect(window.accept)
    agreed = window.exec() == QDialog.DialogCode.Accepted
    window.deleteLater()
    return agreed


def tell(parent: Optional[QWidget], title: str, text: str) -> None:
    """Say that something didn't work."""
    window = Dialog(title, parent, text, 420, APP_NAME)
    window.foot(tr("Close"), cancel="").clicked.connect(window.accept)
    window.exec()
    window.deleteLater()


def save_changes(parent: Optional[QWidget], text: str) -> str:
    """Whether to keep what was changed: "save", "drop" or "" (carry on)."""
    window = Dialog(tr("Save your changes?"), parent, text, 420, APP_NAME)
    answer = []
    save = window.foot(tr("Save"))
    drop = QPushButton(tr("Don't save"))
    drop.setMinimumHeight(36)
    drop.setAutoDefault(False)
    window.foot_row.insertWidget(window.foot_row.count() - 1, drop)
    for button, name in ((save, "save"), (drop, "drop")):
        button.clicked.connect(lambda _=False, name=name: (answer.append(name), window.accept()))
    window.exec()
    window.deleteLater()
    return answer[0] if answer else ""


def ask_text(parent: Optional[QWidget], title: str, does: str, text: str = "",
             hint: str = "") -> tuple[str, bool]:
    """Ask for a name. Returns it, and whether it was given."""
    window = Dialog(title, parent, hint, 380, APP_NAME)
    box = QLineEdit(text)
    box.setAccessibleName(title)
    box.selectAll()
    window.body.addWidget(box)
    does_it = window.foot(does)
    does_it.clicked.connect(window.accept)
    does_it.setEnabled(bool(text.strip()))
    box.textChanged.connect(lambda now: does_it.setEnabled(bool(now.strip())))
    box.setFocus()
    given = window.exec() == QDialog.DialogCode.Accepted
    window.deleteLater()
    return box.text(), given


def about(parent: Optional[QWidget]) -> None:
    window = QDialog(parent)
    window.setWindowTitle(tr("About {app}", app=APP_NAME))
    window.setMinimumWidth(380)
    column = QVBoxLayout(window)
    column.setContentsMargins(24, 28, 24, 20)
    column.setSpacing(6)
    center = Qt.AlignmentFlag.AlignHCenter
    picture = QLabel()
    picture.setPixmap(QApplication.windowIcon().pixmap(64, 64))
    column.addWidget(picture, 0, center)
    column.addSpacing(8)
    for text, name in ((APP_NAME, "windowTitle"), (tr("Version {version}",
                                                      version=isolate(__version__)), "muted"),
                       (tr("A free video editor. Everything happens on this PC."), "")):
        label = QLabel(text)
        label.setObjectName(name)
        column.addWidget(label, 0, center)
    column.addSpacing(8)
    thanks = faint(diagnostics.credits_text())
    thanks.setAlignment(Qt.AlignmentFlag.AlignCenter)
    column.addWidget(thanks)
    row = QHBoxLayout()
    row.addStretch(1)
    for text, address in ((tr("Website and help"), WEBSITE), (tr("Source code"),
                                                              diagnostics.REPO_URL),
                          (tr("Third-party licenses"), diagnostics.licenses_link())):
        link = QPushButton(text)
        link.setObjectName("link")
        link.setAutoDefault(False)
        link.clicked.connect(
            lambda _=False, address=address: QDesktopServices.openUrl(QUrl(address)))
        row.addWidget(link)
    row.addStretch(1)
    column.addSpacing(8)
    column.addLayout(row)
    column.addSpacing(8)
    close = QPushButton(tr("Close"))
    close.setMinimumHeight(36)
    close.clicked.connect(window.accept)
    column.addWidget(close)
    window.exec()
    window.deleteLater()
