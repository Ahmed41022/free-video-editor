"""The start page inside the window: showing it, and starting with one of its quick jobs."""

from __future__ import annotations

from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QStackedWidget

from ... import APP_NAME, __version__
from ...i18n import isolate, tr
from ...projects import Recovery
from ..home import HomePage


class HomeMixin:
    """The window is a stack of two pages: the start page (made the first time it is shown) and
    the editor."""

    def _init_home(self) -> None:
        self.at_home = False
        self.home: Optional[HomePage] = None
        self.show_projects = True  # the recent work is shown on the start page (a setting)
        self._pending_job = ""  # a quick job chosen before its file was open

    def _build_stack(self) -> QStackedWidget:
        self.stack = QStackedWidget()
        self.stack.addWidget(self.main_split)
        return self.stack

    def _ensure_home(self) -> HomePage:
        if self.home is None:
            page = self.home = HomePage()
            page.filesRequested.connect(self.choose_files)
            page.folderRequested.connect(self.choose_folder)
            page.jobChosen.connect(self.start_job)
            page.openProjectRequested.connect(self.open_project)
            page.renameProjectRequested.connect(self.rename_project)
            page.deleteProjectRequested.connect(self.delete_project)
            page.recoverRequested.connect(self.recover_work)
            page.discardRecoveryRequested.connect(self.discard_recovery)
            page.backToEditorRequested.connect(self.show_editor)
            page.showProjectsRequested.connect(self.set_show_projects)
            page.picturesWanted.connect(self.make_project_pictures)
            self.stack.addWidget(page)
        return self.home

    # ----- the two pages

    def show_home(self) -> None:
        """Go to the start page. The open work (if any) is saved first, so its card is right."""
        if self.closed:
            return
        if self.items or self.project is not None:
            self.save_work_now(feedback=False)
        self.player.pause()
        page = self._ensure_home()
        self.at_home = True
        self.refresh_home()
        self.stack.setCurrentWidget(page)
        self._apply_mode()
        self._update_title()
        page.setFocus()

    def refresh_home(self) -> None:
        page = self._ensure_home()
        page.set_work(self.project.name if self.project else "" if self.items else None)
        page.set_recoveries(self.projects.recoveries(self.session))
        page.set_projects_shown(self.show_projects)
        page.set_projects(self.projects.list() if self.show_projects else [])

    def set_show_projects(self, on: bool) -> None:
        """Show or hide the recent work on the start page (a setting, and the page's own link).
        Only the page changes: nothing is deleted."""
        self.show_projects = bool(on)
        self.store.setValue("showProjects", self.show_projects)
        if self.show_projects_action.isChecked() != self.show_projects:
            self.show_projects_action.setChecked(self.show_projects)
        if self.home is not None:
            self.refresh_home()

    def show_editor(self) -> None:
        """Go to the editor (from the start page)."""
        if self.at_home or self.stack.currentWidget() is not self.main_split:
            self.at_home = False
            self.stack.setCurrentWidget(self.main_split)
            self._apply_mode()
            self._update_title()
            self.media_list.setFocus()

    def _apply_mode(self) -> None:
        """Show what the page being shown needs: the start page has no undo, name or Export."""
        home = self.at_home
        for widget in (self.title_button, self.save_label, self.undo_button, self.redo_button,
                       self.export_button):
            widget.setVisible(not home)
        self._gate_for_home()
        if not home:
            self._restore_editor_state()

    def _gate_for_home(self) -> None:
        """While the start page is shown, keep the editor's actions (and their shortcuts) off."""
        if not self.at_home:
            return
        for action in (*self.editor_only_actions, *self.editor_shortcuts, self.as_is_action):
            action.setEnabled(False)
        self.export_button.setEnabled(False)

    def _restore_editor_state(self) -> None:
        item = self.current
        self._show_export_state(item)
        self.remove_action.setEnabled(item is not None)
        self.frame_action.setEnabled(bool(item and item.info and item.info.has_video))
        self.undo_action.setEnabled(self.undo_stack.canUndo())
        self.redo_action.setEnabled(self.undo_stack.canRedo())
        for action in self.editor_shortcuts:
            action.setEnabled(True)
        self._update_list_actions()
        self._sync_as_is_action()

    def work_name(self) -> str:
        """What the open work is called: its own name, or its first file's until it has one."""
        if self.project is not None:
            return self.project.name
        return self.items[0].path.stem if self.items else ""

    def _update_title(self) -> None:
        name = "" if self.at_home else self.work_name()
        metrics = self.title_button.fontMetrics()
        self.title_button.setText(
            metrics.elidedText(name, Qt.TextElideMode.ElideMiddle, self._name_room))
        self.title_button.setVisible(bool(name))
        parts = [name] if name else []
        self.setWindowTitle(" · ".join([*parts, f"{APP_NAME} {__version__}"]))
        self._sync_project_menu()  # (also kept right while the menu is closed)

    # ----- the quick jobs

    def start_job(self, key: str) -> None:
        """Ask for files, and go straight to what the person came for."""
        self.add_for_job(key, self.choose_files)

    def add_for_job(self, key: str, add: Callable[[], int]) -> None:
        """Add files with `add`, and start the job `key` (if any) on them. It is forgotten when
        nothing was added."""
        self._pending_job = key
        if not add():
            self._pending_job = ""

    def _run_pending_job(self) -> None:
        """Called each time a file is shown: the job starts once its details are known."""
        item = self.current
        if not self._pending_job or item is None or item.loading or self.at_home:
            return
        key, self._pending_job = self._pending_job, ""
        if item.error:
            return
        if key in ("phone", "sound"):
            QTimer.singleShot(0, self, lambda: self.open_export(key))
        elif key == "smaller":
            QTimer.singleShot(0, self, lambda: self.open_export("discord"))
        elif key == "vertical" and item.info.has_video:
            new = item.settings.copy()
            new.edit.aspect = (9, 16)
            self.push_settings(new, tr("Change shape"))
            self.show_tool("shape")
            self.statusBar().showMessage(
                tr("Drag the box over what should be in the picture."), 6000)
        elif key == "captions" and item.info.has_video:
            self.show_tool("captions")
        elif key == "cut":
            self.show_tool("")
            self.statusBar().showMessage(
                tr("Drag over the part you don't want on the timeline, then press Cut out."), 8000)
        elif not item.info.has_video:
            self.statusBar().showMessage(
                tr("{name} has no picture.", name=isolate(item.path.name)), 6000)

    # ----- starting the app

    def start_up(self, options: dict, files: list) -> None:
        """What the window shows when the app starts: the project or work a restarted copy was
        asked to reopen, else the files it was given (which go straight to the editor), else
        the start page."""
        if options.get("project"):
            self.open_project(options["project"])
            if self.project is None:
                self.show_home()
        elif options.get("work"):
            path = Path(options["work"])
            self.recover_work(Recovery(path, None, 0))
            if not self.items:
                self.show_home()
        elif files:
            self.add_paths(files)
            if not self.items:
                self.show_home()
        else:
            self.show_home()
