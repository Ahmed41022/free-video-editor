"""The "Add a folder" window: whether to look in the subfolders, which names to take or leave out,
and the files that gives."""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QStringListModel, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox, QFormLayout, QLabel, QLineEdit,
    QListView, QVBoxLayout, QWidget,
)

from ..folders import FolderFiles, NameFilter, find_media
from ..i18n import isolate, is_rtl, ntr, tr

WIDTH = 520


class FolderDialog(QDialog):
    """Looks through the folders in the background and lists the files that would be added.

    After `accept()`, `files` holds them."""

    progressed = Signal(int, int)  # which search it was, how many files it has found so far
    searched = Signal(int, object)  # which search it was, what it found in each folder

    def __init__(
            self, folders: list[Path], subfolders: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setWindowTitle(tr("Add folder"))
        self.setModal(True)
        self.resize(WIDTH, 460)
        self.folders = list(folders)
        self.files: list[Path] = []  # the ones that match
        self.found: Optional[list[FolderFiles]] = None  # None while still looking
        self._run = 0
        self._cancel: Optional[threading.Event] = None

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        names = ", ".join(isolate(folder.name or folder) for folder in self.folders)
        title = QLabel()
        title.setObjectName("heading")
        title.setTextFormat(Qt.TextFormat.PlainText)
        title.ensurePolished()
        title.setText(
            title.fontMetrics().elidedText(names, Qt.TextElideMode.ElideMiddle, WIDTH - 40))
        title.setToolTip("\n".join(str(folder) for folder in self.folders))
        # Where the window's text starts, not where a Latin name would.
        side = Qt.AlignmentFlag.AlignRight if is_rtl() else Qt.AlignmentFlag.AlignLeft
        title.setAlignment(side | Qt.AlignmentFlag.AlignAbsolute | Qt.AlignmentFlag.AlignVCenter)
        layout.addWidget(title)

        self.subfolders_box = QCheckBox(tr("Include files in subfolders"))
        self.subfolders_box.setChecked(subfolders)
        layout.addWidget(self.subfolders_box)

        form = QFormLayout()
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self.include_edit = QLineEdit()
        self.include_edit.setPlaceholderText(tr("Any name"))
        self.exclude_edit = QLineEdit()
        self.exclude_edit.setPlaceholderText(tr("Nothing left out"))
        for edit in (self.include_edit, self.exclude_edit):
            edit.setClearButtonEnabled(True)
        form.addRow(tr("Name contains"), self.include_edit)
        form.addRow(tr("Name doesn't contain"), self.exclude_edit)
        layout.addLayout(form)
        hint = QLabel(
            tr(
                "Put commas between several words; a file needs only one of them to match. "
                "Use * for any text: {example} finds names that end in {ending}.",
                example=isolate("*_final"), ending=isolate("_final")))
        hint.setObjectName("muted")
        hint.setWordWrap(True)
        layout.addWidget(hint)

        self.count_label = QLabel()
        self.count_label.setWordWrap(True)
        layout.addWidget(self.count_label)
        self.names = QStringListModel(self)
        self.list = QListView()
        self.list.setModel(self.names)
        self.list.setUniformItemSizes(True)  # stays quick with thousands of files
        self.list.setLayoutDirection(Qt.LayoutDirection.LeftToRight)  # they are paths
        self.list.setTextElideMode(Qt.TextElideMode.ElideMiddle)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        layout.addWidget(self.list, 1)

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        self.add_button = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.buttons.button(QDialogButtonBox.StandardButton.Cancel).setText(tr("Cancel"))
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        layout.addWidget(self.buttons)

        self.progressed.connect(self._show_progress)
        self.searched.connect(self._show_found)
        self.subfolders_box.toggled.connect(self._search)
        self.include_edit.textChanged.connect(self._refresh)
        self.exclude_edit.textChanged.connect(self._refresh)
        self.include_edit.setFocus()
        self._search()

    @property
    def subfolders(self) -> bool:
        return self.subfolders_box.isChecked()

    # ----- looking through the folders ----------------------------------------

    def _search(self) -> None:
        self._stop()
        run, cancel, subfolders = self._run, threading.Event(), self.subfolders
        self._cancel = cancel
        self.found = None
        self._refresh()

        def tell(signal, *args) -> None:
            try:
                if not cancel.is_set():
                    signal.emit(run, *args)
            except RuntimeError:  # the window is already gone
                cancel.set()

        def work() -> None:
            found: list[FolderFiles] = []
            for folder in self.folders:
                before = sum(len(result.files) for result in found)
                found.append(
                    find_media(
                        folder, subfolders, cancel.is_set,
                        lambda count, before=before: tell(self.progressed, before + count)))
            tell(self.searched, found)

        threading.Thread(target=work, name="folder-search", daemon=True).start()

    def _stop(self) -> None:
        """Give up the search that is running: what it still says is ignored."""
        self._run += 1
        if self._cancel is not None:
            self._cancel.set()

    def _show_progress(self, run: int, count: int) -> None:
        if run == self._run and self.found is None:
            self.count_label.setText(tr("Looking for files… {n} so far", n=count))

    def _show_found(self, run: int, found: list[FolderFiles]) -> None:
        if run == self._run:
            self.found = found
            self._refresh()

    # ----- the files ----------------------------------------------------------

    def _refresh(self) -> None:
        """Show the files that match what is typed."""
        if self.found is None:
            self.files = []
            self.count_label.setText(tr("Looking for files…"))
        else:
            wanted = NameFilter(self.include_edit.text(), self.exclude_edit.text())
            # (a folder can be inside another one that was dropped with it)
            every = list(dict.fromkeys(path for one in self.found for path in one.files))
            self.files = [path for path in every if wanted.matches(path)]
            self.count_label.setText(self._summary(len(every), bool(wanted)))
        self.names.setStringList([self._shown(path) for path in self.files])
        count = len(self.files)
        self.add_button.setText(
            ntr(count, "Add {n} file", "Add {n} files") if count else tr("Add"))
        self.add_button.setEnabled(count > 0)

    def _summary(self, total: int, filtered: bool) -> str:
        if not total:
            text = tr("No video or audio files here.")
            if not self.subfolders:
                text += " " + tr("They may be in the subfolders.")
        elif filtered:
            text = tr("Files that match: {n} of {total}", n=len(self.files), total=total)
        else:
            text = tr("Files found: {n}", n=total)
        unreadable = sum(len(one.unreadable) for one in self.found)
        if unreadable:
            text += "\n" + tr("Folders that couldn't be opened: {n}", n=unreadable)
        return text

    def _shown(self, path: Path) -> str:
        """The file's name, with the subfolders it is in."""
        for folder in self.folders:
            if path.is_relative_to(folder):
                shown = path.relative_to(folder)
                return str(folder.name / shown if len(self.folders) > 1 else shown)
        return str(path)

    # ----- closing ------------------------------------------------------------

    def accept(self) -> None:
        if self.files:
            super().accept()

    def done(self, result: int) -> None:
        self._stop()
        super().done(result)
