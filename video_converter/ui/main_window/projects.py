"""Projects, autosave and recovery: keeping the work between runs."""

from __future__ import annotations

import logging
import shutil
import time
import uuid
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QSettings, QSize, QTimer
from PySide6.QtGui import QImageReader
from PySide6.QtWidgets import QInputDialog, QMessageBox

from ... import APP_NAME
from ...core import is_photo_file
from ...i18n import isolate, tr
from ...media import extract_still, probe_file
from ...project import ClipSettings
from ...projects import (
    DuplicateName, FileEntry, InvalidName, ProjectData, ProjectError, ProjectInfo, ProjectStore,
    Recovery, clean_name, default_folder, format_date_time,
)
from .items import MediaItem

log = logging.getLogger(__name__)

CARD_PICTURE = 640  # a project's picture: pixels on its longer side
AUTOSAVE_SECONDS = 30.0  # a project is written at most this often
AUTOSAVE_QUIET = 1.5  # ...but the first change after a rest is written after this long
SAVED_AFTER_MS = 400  # how long "Saving…" shows before "Saved" (the write itself is instant)
SAVED_SHOWN_MS = 5000


def projects_folder(explicit: Optional[Path], settings: Optional[QSettings]) -> Path:
    """Where the projects are kept. A window made with its own settings file (the tests do that)
    keeps them next to that file, so nothing but the real app ever uses the real folder."""
    if explicit is not None:
        return Path(explicit)
    if settings is not None and settings.format() != QSettings.Format.NativeFormat:
        name = Path(settings.fileName())
        return name.with_name(name.stem + "-projects")
    return default_folder()


class ProjectsMixin:
    """The open project (if any), writing it, and the recovery copy of work outside a project."""

    def _init_projects(self, folder: Path) -> None:
        self.projects = ProjectStore(folder)
        self.session = uuid.uuid4().hex  # names this run's recovery file
        self.project: Optional[ProjectData] = None
        self.autosave_interval = AUTOSAVE_SECONDS
        self.autosave_quiet = AUTOSAVE_QUIET
        self._dirty = False
        self._last_save = float("-inf")
        self._suspend_dirty = False  # a project is being opened: that is not a change
        self._keep_work = False  # it was recovered: worth keeping as it is
        self._work_handed_over = False  # a restarted copy took the work: write nothing more
        self._recovery_written = False
        self._pictures_tried: set[tuple[str, str]] = set()  # (project, file), in this run
        self._autosave_timer = QTimer(self, singleShot=True, timeout=self._autosave)
        self._saved_timer = QTimer(self, singleShot=True, timeout=self._show_saved)
        self._clear_timer = QTimer(self, singleShot=True, timeout=self._clear_saved)

    # ----- what is saved

    def _snapshot(self) -> ProjectData:
        base = self.project or ProjectData("", "")
        files = [
            FileEntry(str(item.path), item.settings.to_dict(), item.play_original)
            for item in self.items
        ]
        selected = self.items.index(self.current) if self.current in self.items else -1
        return ProjectData(
            base.id, base.name, base.created, base.saved, selected, files, base.thumbnail_of,
            self.one_video)

    def _write_thumbnail(self, data: ProjectData) -> None:
        """The project's picture is one of the thumbnails the first file already has: copied (not
        decoded), once, and again only when the first file changes."""
        first = next((item for item in self.items if item.thumb_paths), None)
        if first is None or (data.thumbnail_of == str(first.path)
                             and self.projects.thumbnail_path(data.id).is_file()):
            return
        middle = first.thumb_paths[len(first.thumb_paths) // 2]
        target = self.projects.thumbnail_path(data.id)
        temp = target.with_name(target.name + ".tmp")
        try:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(middle, temp)
            temp.replace(target)
            data.thumbnail_of = str(first.path)
        except OSError as exc:
            log.info("Could not keep the project picture: %s", exc)

    def make_project_pictures(self, projects: list[ProjectInfo]) -> None:
        """What is copied from the timeline (see `_write_thumbnail`) is far too small for a card
        on the start page: read a good picture from the video itself, in the background, once."""
        wanted = [
            info for info in projects
            if info.source and (info.id, info.source) not in self._pictures_tried
            and not self._big_enough(info.thumbnail)
        ]
        if not wanted or self.closed:
            return
        self._pictures_tried.update((info.id, info.source) for info in wanted)

        def work() -> None:
            for info in wanted:
                if self.closed:
                    break
                target = self.tmpdir / f"picture-{info.id}.jpg"
                if self._optionally(self._read_project_picture, self.ffmpeg, Path(info.source),
                                    target) and not self.closed:
                    self.signals.projectPictureReady.emit(info.id, info.source, str(target))
            self._remove_tmpdir_if_closed()

        try:
            self.loader.submit(work)
        except RuntimeError:  # the loader is already shut down
            pass

    @staticmethod
    def _big_enough(picture: Optional[Path]) -> bool:
        size = QImageReader(str(picture)).size() if picture is not None else QSize()
        return max(size.width(), size.height()) >= CARD_PICTURE

    def _read_project_picture(self, ffmpeg: str, source: Path, target: Path) -> bool:
        """(On a worker thread.) Returns whether there is a picture."""
        if not source.is_file():
            return False
        if is_photo_file(source):
            target.parent.mkdir(parents=True, exist_ok=True)
            return self._photo_picture(source, CARD_PICTURE).save(str(target), "JPG", 88)
        info = probe_file(ffmpeg, source, self.procs)
        return info.has_video and extract_still(
            ffmpeg, source, target, (info.duration or 0) / 2, CARD_PICTURE, self.procs)

    def _on_project_picture(self, ident: str, source: str, made: str) -> None:
        if self.closed:
            return
        target = self.projects.thumbnail_path(ident)
        try:
            # (it may have been deleted, or its first file may be another one, in the meantime)
            if self.projects.load(ident).picture_source() != source:
                return
            temp = target.with_name(target.name + ".tmp")
            shutil.copyfile(made, temp)
            temp.replace(target)
        except (OSError, ProjectError) as exc:
            log.info("Could not keep the project picture: %s", exc)
            return
        finally:
            Path(made).unlink(missing_ok=True)
        if self.home is not None:
            self.home.set_picture(ident, target)

    def _thumbnails_ready(self, item: MediaItem) -> None:
        """A file's thumbnails exist now: a project that has no picture yet gets one."""
        if self.project is not None and not self.projects.thumbnail_path(
                self.project.id).is_file():
            self._mark_dirty()

    # ----- when it is saved

    def _mark_dirty(self) -> None:
        """Something changed that a project keeps: write it soon, but not more than every
        `autosave_interval` seconds. Nothing is scheduled when nothing changed."""
        if self.closed or self._work_handed_over or self._suspend_dirty:
            return
        if self.project is None and not self.items:
            if self._recovery_written:
                self.save_work_now(feedback=False)  # no work left: nothing to recover
            return
        self._dirty = True
        if self._autosave_timer.isActive():
            return
        wait = max(
            self.autosave_quiet, self._last_save + self.autosave_interval - time.monotonic())
        self._autosave_timer.start(int(wait * 1000))

    def _autosave(self) -> None:
        if self._dirty:
            self.save_work_now()

    def save_work_now(self, feedback: bool = True) -> bool:
        """Write the open project, or (outside a project) the recovery copy. True if it worked
        (or there was nothing to write). With `feedback` the status bar says Saving… and Saved."""
        if self._work_handed_over:
            return True
        self._autosave_timer.stop()
        if self.project is None and not self.items:
            self.projects.remove_recovery(self.session)
            self._recovery_written = False
            self._dirty = False
            return True
        if self.project is None and self._worth_keeping():
            self._keep_as_project()
        if feedback:
            self._set_save_label(tr("Saving…"))
        try:
            data = self._snapshot()
            if self.project is not None:
                self._write_thumbnail(data)
                self.projects.save(data)
                self.project.saved, self.project.thumbnail_of = data.saved, data.thumbnail_of
            else:
                self.projects.write_recovery(self.session, data)
                self._recovery_written = True
        except OSError as exc:
            log.error("Couldn't save the work", exc_info=True)
            self._set_save_label(tr("Couldn't save"))
            self.statusBar().showMessage(
                tr("Couldn't save your work: {reason}", reason=exc.strerror or exc), 8000)
            self._dirty = True
            return False
        self._dirty = False
        self._last_save = time.monotonic()
        if feedback:
            self._saved_timer.start(SAVED_AFTER_MS)
        return True

    def _set_save_label(self, text: str) -> None:
        self._saved_timer.stop()
        self._clear_timer.stop()
        self.save_label.setText(text)

    def _show_saved(self) -> None:
        self.save_label.setText(tr("Saved on this PC") if self.project is not None else "")
        self._clear_timer.start(SAVED_SHOWN_MS)

    def _clear_saved(self) -> None:
        self.save_label.setText("")

    def say_saved(self) -> None:
        """Ctrl+S: there is nothing to do, because work is kept by itself. Say so."""
        if self.at_home or not self.items:
            return
        if self.save_work_now():
            self.statusBar().showMessage(
                tr("Saved. Your work is kept by itself, so you never have to save."), 4000)

    def _worth_keeping(self) -> bool:
        """Files that were only opened are not kept as work: something has to be changed first."""
        return bool(
            self.items) and (self._keep_work or self.undo_stack.count() > 0 or self.one_video)

    def _keep_as_project(self, name: str = "") -> bool:
        """Keep the open work from here on, under the name of its first file."""
        base = name or self.items[0].path.stem.strip()[:70] or tr("My video")
        for attempt in (base, tr("My video")):
            try:
                self.project = self.projects.create(
                    name if name == attempt else self.projects.suggest_name(attempt))
                break
            except (ProjectError, OSError) as exc:
                log.info("Couldn't keep the work as “%s”: %s", attempt, exc)
        else:
            return False  # the recovery copy is still written
        self.projects.remove_recovery(self.session)
        self._recovery_written = False
        self._update_title()
        return True

    def _ask_name(self, title: str, default: str, exclude: Optional[str] = None) -> Optional[str]:
        """Ask for a project name until it is usable (not empty, not another project's name, in
        any capitals). None if the person gave up."""
        while True:
            text, ok = QInputDialog.getText(self, title, tr("Project name"), text=default)
            if not ok:
                return None
            default = text
            try:
                name = clean_name(text)
            except InvalidName:
                QMessageBox.warning(
                    self, APP_NAME, tr("Type a name for the project (up to 80 characters)."))
                continue
            existing = self.projects.existing_name(name, exclude)
            if existing is not None:
                QMessageBox.warning(
                    self, APP_NAME,
                    tr(
                        "There is already a project called {name}. Two projects can't have "
                        "the same name, so choose another.", name=isolate(existing)))
                continue
            return name

    # ----- making, opening, renaming, deleting

    def _warn_not_saved(self, exc: Exception) -> None:
        QMessageBox.warning(
            self, APP_NAME,
            tr("Couldn't save your work: {reason}", reason=getattr(exc, "strerror", None) or exc))

    def new_work(self) -> None:
        """Put away what is open and start with an empty window."""
        if self._leave_work():
            self.show_home()

    def open_project(self, ident: str) -> None:
        if self.project is not None and self.project.id == ident:
            self.show_editor()
            return
        try:  # read it first: a project that can't be read must change nothing
            data = self.projects.load(ident)
        except ProjectError as exc:
            QMessageBox.warning(
                self, APP_NAME, tr("Couldn't open this project: {reason}", reason=exc))
            self.refresh_home()
            return
        if not self._leave_work():
            return
        self._open_data(data)

    def _open_data(self, data: ProjectData, project: bool = True) -> None:
        """Show a project's files (or recovered work, with `project` False): each goes through the
        same loading as an added file, with its saved settings in place from the start."""
        self._suspend_dirty = True
        try:
            self._clear_work()
            self.project = data if project else None
            for entry in data.files:
                item = MediaItem(Path(entry.path))
                item.settings = ClipSettings.from_dict(entry.settings)
                item.play_original = entry.play_original
                item.restored = True
                self._add_item(item)
            self.show_editor()
            if self.items:
                row = data.selected if 0 <= data.selected < len(self.items) else 0
                self.media_list.setCurrentRow(row)
            self._update_title()
            self._update_list_actions()
            self.use_mode(data.one_video and len(self.items) > 1)
            self.share_whole(self.items[1:])
        finally:
            self._suspend_dirty = False
        self._keep_work = not project
        self._dirty = False
        self.save_label.setText("")
        self.statusBar().showMessage(
            tr("Opened {name}.", name=isolate(data.name))
            if project else tr("The work was recovered."), 4000)

    def _clear_work(self) -> None:
        """Close the files without asking (the caller has dealt with unsaved work)."""
        items = list(self.items)
        suspended, self._suspend_dirty = self._suspend_dirty, True
        try:
            if items:
                self.take_items(items)
        finally:
            self._suspend_dirty = suspended
        for item in items:
            self._remove_folder(self._thumb_folder(item))
        self.undo_stack.clear()
        self.project = None
        self._keep_work = False
        self._export_this = False
        self._stop_continuing()
        self.use_mode(False)
        self._autosave_timer.stop()
        self._dirty = False

    def rename_project(self, ident: Optional[str] = None) -> None:
        ident = ident or (self.project.id if self.project else None)
        if ident is None:
            if self.items:  # not kept yet: giving it a name is a reason to
                base = self.projects.suggest_name(self.items[0].path.stem[:70])
                name = self._ask_name(tr("Name this work"), base)
                if name is not None and self._keep_as_project(name):
                    self.save_work_now()
            return
        current = next((i.name for i in self.projects.list() if i.id == ident), "")
        name = self._ask_name(tr("Rename the project"), current, exclude=ident)
        if name is None or name == current:
            return
        try:
            self.projects.rename(ident, name)
        except DuplicateName:
            QMessageBox.warning(self, APP_NAME, tr("That name was just taken. Try another."))
            return
        except (ProjectError, OSError) as exc:
            self._warn_not_saved(exc)
            return
        if self.project is not None and self.project.id == ident:
            self.project.name = name
        self._update_title()
        if self.at_home:
            self.refresh_home()

    def delete_project(self, ident: str) -> None:
        name = next((i.name for i in self.projects.list() if i.id == ident), "")
        answer = QMessageBox.question(
            self, tr("Delete the project"),
            tr(
                "Delete the project {name} from your history? This removes only the project "
                "(its list of files, its settings and its picture). Your videos are not "
                "deleted or changed.", name=isolate(name)))
        if answer != QMessageBox.StandardButton.Yes:
            return
        if self.project is not None and self.project.id == ident:
            self._clear_work()
        self.projects.delete(ident)
        if self.at_home:
            self.refresh_home()

    # ----- leaving work, quitting

    def _leave_work(self) -> bool:
        """Put away what is open before something else is opened: it is saved first. False if that
        didn't work and the person wants to stay."""
        if self.items and not self.save_work_now(feedback=False) and not self._leave_unsaved():
            return False
        self.projects.remove_recovery(self.session)
        self._recovery_written = False
        self._clear_work()
        return True

    def _leave_unsaved(self) -> bool:
        answer = QMessageBox.question(
            self, tr("Couldn't save"),
            tr("Your last changes couldn't be saved. Leave without them?"))
        return answer == QMessageBox.StandardButton.Yes

    def _finish_work(self) -> bool:
        """The window is closing: save the work. False keeps the window open."""
        self._autosave_timer.stop()
        if self.items and not self.save_work_now(feedback=False) and not self._leave_unsaved():
            return False
        self.projects.remove_recovery(self.session)  # a clean exit leaves nothing to recover
        self._recovery_written = False
        return True

    # ----- recovery

    def recover_work(self, recovery: Recovery) -> None:
        """Open work a run left behind (it was not in a project)."""
        try:
            data = self.projects.load_recovery(recovery.path)
        except ProjectError as exc:
            QMessageBox.warning(
                self, APP_NAME, tr("Couldn't recover this work: {reason}", reason=exc))
            return
        if not self._leave_work():
            return
        self._open_data(data, project=False)
        # This run keeps its own copy now; the old one can go once that is written.
        if self.save_work_now(feedback=False):
            self.projects.remove_recovery(self.projects.recovery_session(recovery.path))
        if self.at_home:
            self.refresh_home()

    def discard_recovery(self, recovery: Recovery) -> None:
        answer = QMessageBox.question(
            self, tr("Discard recovered work"),
            tr(
                "Discard the work from {date}? It can't be brought back.",
                date=isolate(format_date_time(recovery.saved))))
        if answer == QMessageBox.StandardButton.Yes:
            self.projects.remove_recovery(self.projects.recovery_session(recovery.path))
            if self.at_home:
                self.refresh_home()
