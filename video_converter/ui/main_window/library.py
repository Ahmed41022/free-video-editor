"""The list of files: adding, removing, loading each one's details."""

from __future__ import annotations

import logging
import shutil
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QItemSelectionModel, Qt, QUrl
from PySide6.QtGui import QDesktopServices, QImage, QImageReader, QPixmap
from PySide6.QtWidgets import QFileDialog, QListWidgetItem, QMenu

from ...core import (
    probe_media, AUDIO_EXTENSIONS, PHOTO_EXTENSIONS, PHOTO_LENGTH, VIDEO_EXTENSIONS,
    ConversionCancelled, MediaInfo, format_time, is_media_file, is_photo_file,
)
from ...folders import find_media
from ...i18n import isolate, join_parts, ntr, tr
from ...media import ReadTimeout, extract_thumbnails, extract_waveform, probe_file
from ...project import OUTPUT_AUDIO
from ...timing import output_duration, removed_parts
from .. import dialogs
from ..folder_dialog import FolderDialog
from .commands import RemoveFilesCommand
from .graphics import GPU_SEARCH_DELAY_MS
from .items import MediaItem

log = logging.getLogger(__name__)

ALL_EXTENSIONS = VIDEO_EXTENSIONS + PHOTO_EXTENSIONS + AUDIO_EXTENSIONS


def file_filter() -> str:
    """The Add files dialog's filter, in the user's language."""
    patterns = " ".join(f"*{ext}" for ext in ALL_EXTENSIONS)
    return tr("Videos, photos and sound ({patterns})",
              patterns=patterns) + ";;" + tr("All files (*.*)")


class LibraryMixin:
    """Adding, removing and loading files."""

    def choose_files(self) -> int:
        """Ask for files and add them. Returns how many were new."""
        last = self._saved_text("lastDir")
        names, _ = QFileDialog.getOpenFileNames(self, tr("Add files"), last, file_filter())
        if names:
            self.store.setValue("lastDir", str(Path(names[0]).parent))
            return self.add_paths([Path(n) for n in names])
        return 0

    def choose_folder(self) -> None:
        folder = QFileDialog.getExistingDirectory(
            self, tr("Add a folder of videos or audio"), self._saved_text("lastDir"))
        if folder:
            self.store.setValue("lastDir", folder)
            self.add_folders([Path(folder)])

    def add_folders(self, folders: list[Path], files: Optional[list[Path]] = None) -> int:
        """Ask what to take from `folders` (the subfolders too? which names?) and add that, after
        the `files` that came with them. Nothing is added if the user cancels."""
        dialog = FolderDialog(folders, self._saved_bool("folderSubfolders", False), self)
        try:
            if not dialog.exec():
                return 0
            self.store.setValue("folderSubfolders", dialog.subfolders)
            return self.add_paths([*(files or []), *dialog.files])
        finally:
            dialog.deleteLater()

    def add_paths(self, paths: list[Path]) -> int:
        """Add files (and the videos and audio files directly inside any folders). Returns how many
        were new."""
        files: list[Path] = []
        skipped: list[Path] = []  # files dropped or chosen that are not a video or audio file
        for path in paths:
            if path.is_dir():
                files.extend(find_media(path).files)
            elif path.is_file():
                known_kind = is_media_file(path) or is_photo_file(path)
                (files if known_kind else skipped).append(path)
        if files and self.at_home and self.items and not self._leave_work():
            return 0  # the start page starts something new; what was open is saved first
        files = self._with_photos(files)
        known = {
            item.resolved
            for item in self.items
        }  # each item resolves its path once, not on every add
        added = 0
        for path in files:
            item = MediaItem(path)
            if item.resolved in known:
                continue
            known.add(item.resolved)
            self._add_item(item)
            added += 1
        note = ""
        if skipped:
            names = ", ".join(isolate(p.name) for p in skipped[:3])
            more = " " + tr("and {n} more", n=len(skipped) - 3) if len(skipped) > 3 else ""
            note = tr(
                "Skipped, not a video, photo or sound: {names}{more}", names=names, more=more)
        if added:
            self.show_editor()  # files added on the home page are worked on in the editor
            self._mark_dirty()
            self._update_list_actions()
            new = self.items[-added:]
            self.share_whole(new)
            self._show_files_label()
            self.media_list.setCurrentItem(
                new[0].list_item, QItemSelectionModel.SelectionFlag.ClearAndSelect)
            if added > 1 and not self.one_video:
                for item in new:  # what comes in together is changed together
                    item.list_item.setSelected(True)
            self.statusBar().showMessage(
                " ".join(filter(None, [ntr(added, "Added {n} file.", "Added {n} files."), note])),
                8000 if note else 4000)
        elif skipped:
            self.statusBar().showMessage(note, 8000)
        elif paths:
            self.statusBar().showMessage(tr("No new video or audio files there."), 4000)
        return added

    def _with_photos(self, files: list[Path]) -> list[Path]:
        """Photos are only good in one video: turn that on for them, after asking when videos that
        are separate now would become part of it. Returns the files to add."""
        photos = [path for path in files if is_photo_file(path)]
        if not photos or self.one_video:
            return files
        if self.items:
            agreed = dialogs.question(
                self, tr("Make one video from all your files?"),
                tr(
                    "Photos go in one video. They play one after the other. You can go back to "
                    "separate files at any time."), tr("One video"), tr("Leave the photos out"))
            if not agreed:
                return [path for path in files if path not in photos]
        if self.items:
            self.set_one_video(True)
        else:
            self.use_mode(True)
        return files

    def _media_item(self, list_item: Optional[QListWidgetItem]) -> Optional[MediaItem]:
        """The file of a line in the list."""
        if list_item is None:
            return None
        key = list_item.data(Qt.ItemDataRole.UserRole)
        return next((item for item in self.items if id(item) == key), None)

    def _add_item(self, item: MediaItem) -> None:
        """Put `item` at the end of the list and start reading the file (the one way a file is
        added, whether it was chosen or comes back with a project)."""
        item.list_item = QListWidgetItem()
        item.settings.edit.use_gpu = item.settings.edit.use_gpu and self.gpu_action.isChecked()
        self._show_item_text(item)
        item.list_item.setData(Qt.ItemDataRole.UserRole, id(item))
        self.items.append(item)
        self.media_list.addItem(item.list_item)
        self.loader.submit(self._load_item, item)

    def _update_list_actions(self) -> None:
        """Enable the buttons that work on the whole list."""
        self._show_files_label()
        self.whole_bar.setVisible(self.one_video and len(self.items) > 1)
        self._gate_for_home()

    def _item_at(self, row: int) -> Optional[MediaItem]:
        """The file shown in list row `row` (the list can be reordered by dragging)."""
        return self._media_item(self.media_list.item(row))

    def _rows_moved(self, *_args) -> None:
        """Keep `items` in the same order as the list after a drag."""
        moved = [self._item_at(row) for row in range(self.media_list.count())]
        if all(moved) and len(moved) == len(self.items):
            self.items = moved
            self._mark_dirty()
            self.media_list.viewport().update()
            self.whole_changed()

    def remove_selected(self) -> None:
        """Take the selected files (or the current one) out of the list. It is an undoable step, so
        the history of the other files is kept and Undo brings the files back."""
        rows = sorted(
            {self.media_list.row(selected)
             for selected in self.media_list.selectedItems()})
        entries = [
            (row, item) for row in (rows or [self.media_list.currentRow()])
            if (item := self._item_at(row)) is not None
        ]
        if entries:
            self.undo_stack.push(RemoveFilesCommand(self, entries, tr("Remove from list")))

    def remove_current(self) -> None:
        """Take only the file on screen out of the list, whatever else is selected."""
        if self.current in self.items:
            entries = [(self.items.index(self.current), self.current)]
            self.undo_stack.push(RemoveFilesCommand(self, entries, tr("Remove from list")))

    def take_items(self, items: list[MediaItem]) -> None:
        """Take `items` out of the list (the redo of RemoveFilesCommand). The last row goes first,
        so the selection never lands on a file that is about to go too."""
        first_row = min(self.media_list.row(item.list_item) for item in items)
        for item in sorted(items, key=lambda i: self.media_list.row(i.list_item), reverse=True):
            self.items.remove(item)
            self.media_list.takeItem(self.media_list.row(item.list_item))
            self._drop_preview_copy(item)
        self._update_list_actions()
        if self.current in items:
            self.current = None
            self.select(self.items[min(first_row, len(self.items) - 1)] if self.items else None)

    def restore_items(self, entries: list[tuple[int, MediaItem]]) -> None:
        """Put removed files back, each at the row it had (the undo of RemoveFilesCommand), and
        show the first."""
        ordered = sorted(entries, key=lambda entry: entry[0])
        for row, item in ordered:
            self.items.insert(min(row, len(self.items)), item)
            self.media_list.insertItem(min(row, self.media_list.count()), item.list_item)
            # one that was removed before everything of it was read: carry on
            if item.loading:
                self.loader.submit(self._load_item, item)
            elif item.reading:
                self._read_extras(item)
        self.share_whole([item for _, item in ordered])
        self._update_list_actions()
        self.media_list.setCurrentRow(self.items.index(ordered[0][1]))
        self.whole_changed()

    def reveal(self, item: MediaItem) -> None:
        """Select `item` in the list, so that a change undo or redo made to it is seen."""
        if item is not self.current and item in self.items:
            self.media_list.setCurrentRow(self.items.index(item))

    def _media_menu(self, point) -> None:
        clicked = self._media_item(self.media_list.itemAt(point))
        if clicked is None:
            return
        menu = self.media_menu(clicked)
        menu.exec(self.media_list.mapToGlobal(point))
        menu.deleteLater()

    def media_menu(self, clicked: MediaItem) -> QMenu:
        """What can be done with a file of the list."""
        menu = QMenu(self)
        menu.addAction(tr("Export…"), lambda: self.open_export())
        if len(self.items) > 1:
            menu.addAction(tr("Select all"), self.select_all_files)
            menu.addAction(
                tr("Copy this file's edits to the others"),
                lambda: self.copy_settings_to_selected(clicked))
        if self.one_video and self.items.index(clicked) > 0:
            self.transition_menu(clicked, menu.addMenu(tr("Transition")))
        menu.addSeparator()
        as_is = menu.addAction(tr("Play this file as it is"))
        as_is.setCheckable(True)
        as_is.setChecked(clicked.play_original)
        as_is.setEnabled(self.smooth_previews)
        as_is.setToolTip(self.as_is_action.toolTip())
        as_is.toggled.connect(lambda on: self.set_play_original(clicked, on))
        menu.addAction(tr("Show in folder"), lambda: self._open_folder(clicked.path))
        menu.addSeparator()
        menu.addAction(tr("Remove from list"), self.remove_selected)
        return menu

    def _transition_pressed(self, item: MediaItem, where) -> None:
        menu = self.transition_menu(item)
        menu.exec(where)
        menu.deleteLater()

    def _open_folder(self, path: Path) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))

    def _show_item_text(self, item: MediaItem) -> None:
        """What the list says about a file: its length, and what was changed."""
        info, edit = item.info, item.settings.edit
        item.length_text = ""
        if item.error:
            item.note = item.error
        elif item.loading or info is None:
            item.note = tr("Loading…")
        else:
            length = output_duration(
                edit.segments(info.duration), edit.speed) if info.duration else None
            item.length_text = format_time(length or 0.0).split(".")[0]
            item.note = self._what_changed(item)
        text = f"{item.path.stem}. {item.note}"
        item.list_item.setData(Qt.ItemDataRole.AccessibleTextRole, text)
        item.list_item.setToolTip(f"{item.path}\n{item.note}")
        self.media_list.viewport().update()

    def _what_changed(self, item: MediaItem) -> str:
        """A few words about a file's edits, or its size when there are none."""
        edit, info = item.settings.edit, item.info
        words = []
        if info.still:
            return tr("Photo")
        if edit.aspect and info.has_video:
            words.append(isolate("{}:{}".format(*edit.aspect)))
        cuts = len(removed_parts(edit.keep, info.duration))
        if cuts:
            words.append(ntr(cuts, "{n} cut", "{n} cuts"))
        if edit.start is not None or edit.end is not None:
            words.append(tr("trimmed"))
        if edit.speed != 1.0 or edit.speeds:
            words.append(tr("speed"))
        if edit.texts:
            words.append(tr("text"))
        if edit.subtitles.file:
            words.append(tr("captions"))
        if edit.logo.file:
            words.append(tr("logo"))
        if (edit.volume or edit.normalize or edit.music or edit.voices or edit.sound_shift
                or edit.audio_denoise != "off"):
            words.append(tr("sound"))
        if edit.zoom > 1.0 and edit.crops and info.has_video:
            words.append(tr("zoomed"))
        if edit.hides:
            words.append(tr("area hidden"))
        if edit.mute:
            words.append(tr("no sound"))
        if words:
            return join_parts(words)
        if not info.has_video:
            return tr("Sound only")
        return isolate(f"{info.width} × {info.height}")

    def _thumb_folder(self, item: MediaItem) -> Path:
        """Where `item`'s thumbnails are kept: a folder of its own, named by numbers that are never
        reused."""
        return self.tmpdir / f"thumbs-{item.serial}-{item.folder_no}"

    def _load_item(self, item: MediaItem) -> None:
        """Background thread: read the file's details, which is all it takes to play and edit it.
        However it goes, the window is told (with an error to show when the file couldn't be
        read), so a file is never left on "Loading…". The thumbnails and the waveform come
        after."""
        # the window closed, or the file was removed while it waited
        if self.closed or item not in self.items:
            return
        info = MediaInfo(duration=None)
        try:
            if item.restored and not item.path.exists():
                # A file of a project that was moved or deleted: it stays in the list (and in the
                # project), marked, so it isn't lost when the project is saved again.
                item.missing = True
                item.error = tr("File not found: it was moved or deleted")
            elif is_photo_file(item.path):
                info = probe_media(self.ffmpeg, item.path)
            else:
                info = probe_file(self.ffmpeg, item.path, self.procs)
        except ConversionCancelled:  # the window is closing
            self._remove_tmpdir_if_closed()
            return
        except ReadTimeout as exc:
            item.error = str(exc)
        except Exception as exc:  # whatever it was, the file must not stay on "Loading…"
            log.error("Couldn't read %s", item.path, exc_info=True)
            item.error = tr("Can't read this file ({error})", error=exc)
        try:
            if not self.closed and item in self.items:
                self.signals.loaded.emit(item, info)
        finally:
            self._remove_tmpdir_if_closed()

    def _read_extras(self, item: MediaItem) -> None:
        """Read what is still missing of a file whose details are known, in the background: its
        thumbnails and its waveform, side by side."""
        readings = []
        if item.thumbs_loading:
            readings.append((item, lambda: self._read_thumbs(item)))
        if item.wave_loading:
            readings.append((item, lambda: self._read_wave(item)))
        with self._readings_lock:
            self._readings += readings
        try:
            for _ in readings:
                self.loader.submit(self._read_next)
        except RuntimeError:  # the loader is already shut down
            pass

    def _read_next(self) -> None:
        """Background thread: one of the readings that are left, the selected file's first."""
        with self._readings_lock:
            if not self._readings:
                return
            at = next((n for n, (item, _) in enumerate(self._readings) if item is self.current), 0)
            item, read = self._readings.pop(at)
        if self.closed or item not in self.items:
            return
        try:
            read()
        except ConversionCancelled:  # the window is closing
            pass
        finally:
            self._remove_tmpdir_if_closed()

    def _read_thumbs(self, item: MediaItem) -> None:
        folder = self._thumb_folder(item)
        thumbs = self._optionally(
            extract_thumbnails, self.ffmpeg, item.path, folder, item.info.duration,
            registry=self.procs) or []
        if self.closed or item not in self.items or folder != self._thumb_folder(item):
            # removed while it was being read (and maybe brought back, which reads it again)
            self._remove_folder(folder)
        else:
            self.signals.thumbsRead.emit(item, thumbs)

    def _read_wave(self, item: MediaItem) -> None:
        wave = self._optionally(
            extract_waveform, self.ffmpeg, item.path, item.info.duration,
            registry=self.procs) or []
        if not self.closed:
            self.signals.waveRead.emit(item, wave)

    def _optionally(self, read, *args, **kwargs):
        """Run one of the readings that only add to the picture (thumbnails, waveform): if it fails
        or takes too long the file is still fine, just shown without them."""
        try:
            return read(*args, **kwargs)
        except ConversionCancelled:
            raise
        except Exception as exc:
            log.info(
                "%s for %s didn't work (%s: %s)", getattr(read, "__name__", "reading"), args[1],
                type(exc).__name__, exc)
            return None

    def _remove_folder(self, folder: Path) -> None:
        shutil.rmtree(folder, ignore_errors=True)

    def _on_loaded(self, item: MediaItem, info: MediaInfo) -> None:
        if self.closed or item not in self.items:
            return
        item.info, item.loading = info, False
        if not self._gpu_started:
            self._gpu_timer.start(
                GPU_SEARCH_DELAY_MS)  # a few seconds from now, not while playback begins
        if not item.error and not info.has_video and not info.has_audio:
            item.error = tr("Not a video or audio file")
        if not info.has_video and info.has_audio:
            item.settings.output = OUTPUT_AUDIO
        if info.still:
            self._photo_loaded(item)
        item.thumbs_loading = bool(info.has_video and info.duration and not info.still)
        item.wave_loading = info.has_audio
        if item.list_item is not None:
            self._show_item_text(item)
        if item is self.current:
            self._begin_playback(
                item)  # the file's details are known now: the right file to play can be chosen
            self.select(item, reload=False)
        self._show_files_label()
        if self.export_window is not None:
            self._plan[item] = item.settings.copy()
            self._plan_key = None
            self._export_changed()
        self._read_extras(item)

    def _photo_loaded(self, item: MediaItem) -> None:
        """A photo: shown for 5 seconds unless the work says otherwise, and its own thumbnail."""
        edit = item.settings.edit
        if edit.end is None or edit.end > PHOTO_LENGTH:
            edit.start, edit.end = None, 5.0
        picture = self._photo_picture(item.path, 480)
        if not picture.isNull():
            item.thumbs = [QPixmap.fromImage(picture)]

    @staticmethod
    def _photo_picture(path: Path, longest: int) -> QImage:
        """A photo, turned upright and no bigger than it has to be."""
        reader = QImageReader(str(path))
        reader.setAutoTransform(True)
        size = reader.size()
        if size.isValid() and max(size.width(), size.height()) > longest:
            reader.setScaledSize(size.scaled(longest, longest, Qt.AspectRatioMode.KeepAspectRatio))
        return reader.read()

    def _on_thumbs_read(self, item: MediaItem, thumbs: list[Path]) -> None:
        if self.closed or item not in self.items:
            self._remove_folder(self._thumb_folder(item))
            return
        item.thumbs_loading = False
        item.thumbs = [QPixmap(str(p)) for p in thumbs]
        item.thumb_paths = list(thumbs)
        self._thumbnails_ready(item)
        self.media_list.viewport().update()
        if item is self.current and not self.whole:
            self.timeline.setThumbnails(item.thumbs)

    def _on_wave_read(self, item: MediaItem, wave: list[float]) -> None:
        if self.closed:
            return
        item.waveform, item.wave_loading = wave, False
        if item is self.current and not self.whole:
            self.timeline.setWaveform(wave)
