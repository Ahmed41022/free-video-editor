"""Changing the selected file's settings: from the panel, the preview and the timeline."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtWidgets import QInputDialog, QMenu, QMessageBox

from ...core import format_time
from ...i18n import ntr, tr, trc
from ...project import OUTPUT_AUDIO, ClipSettings
from ...timing import (
    MIN_PART, cut_range, normalize_speeds, part_index, remove_part_at, removed_parts,
    restore_part_at, split_at,
)
from ...video.hide import MAX_HIDES, SMALLEST_AREA, HideArea
from ..inspector.extras import PART_SPEEDS
from ..silence_dialog import SilenceDialog
from .commands import SettingsCommand
from .items import MediaItem


class EditingMixin:
    """Edits of the selected file's settings."""

    def apply_settings(self, item: MediaItem, settings: ClipSettings) -> None:
        """Set a file's settings and refresh whatever shows them (used by undo/redo too)."""
        item.settings = settings.copy()
        if item.info is not None and item.info.has_audio and not item.info.has_video:
            # a sound-only file has no picture to export, whatever an old undo step says
            item.settings.output = OUTPUT_AUDIO
        if item.list_item is not None:
            self._show_item_text(item)
        if item is self.current:
            self._show_settings(item)
        self.whole_changed()

    def push_settings(self, new: ClipSettings, label: str, final: bool = True) -> None:
        item = self.current
        if item is None or new == item.settings and final and not self.merge_open:
            return
        self.undo_stack.push(
            SettingsCommand(
                self, item, item.settings, new, label, mergeable=True,
                others=self._others_for(item.settings, new)))
        self.merge_open = not final

    def _edit_finished(self) -> None:
        self.merge_open = False
        if self.compare_button.isChecked():
            self._after_timer.start()

    def _inspector_edited(self, new: ClipSettings, label: str, final: bool) -> None:
        if self.export_window is not None:  # its options: nothing counts until Export is pressed
            self._export_edited(new)
            return
        self.push_settings(new, label, final)

    def _crop_moved(self, pos_x: float, pos_y: float) -> None:
        if self.current:
            new = self.current.settings.copy()
            new.edit.pos_x, new.edit.pos_y = pos_x, pos_y
            self.statusBar().clearMessage()
            self.push_settings(new, tr("Move crop"), final=False)

    def _overlay_picked(self, kind: str, index: int) -> None:
        if kind == "text":
            self.inspector.captions.select(index)
            if self.tool != "text":
                self.show_tool("text")
        elif kind == "hide" and self.tool != "picture":
            self.show_tool("picture")

    def _overlay_moved(self, kind: str, index: int, x: float, y: float) -> None:
        item = self.current
        if item is None:
            return
        new = item.settings.copy()
        if kind == "text" and index < len(new.edit.texts):
            new.edit.texts[index].x, new.edit.texts[index].y = x, y
            self.push_settings(new, tr("Move text"), final=False)
        elif kind == "logo":
            new.edit.logo.corner, new.edit.logo.x, new.edit.logo.y = "custom", x, y
            self.push_settings(new, tr("Move logo"), final=False)

    def _text_selected(self, index: int) -> None:
        self.view.set_selected_overlay(("text", index) if index >= 0 else None)
        if self.current is not None:
            self._show_text_spans(self.current)

    def text_time_at_playhead(self, which: str) -> None:
        """Make the playhead the start or end of the selected text."""
        item, index = self.current, self.inspector.captions.selected
        if item is None or self.whole or not 0 <= index < len(item.settings.edit.texts):
            return
        t = self._overlay_time(item)
        if t is None:
            self.statusBar().showMessage(tr("The playhead is on a part that is cut out."), 4000)
            return
        t = round(t, 3)
        new = item.settings.copy()
        text = new.edit.texts[index]
        if which == "start":
            if text.end is not None and t >= text.end:
                self.statusBar().showMessage(tr("The text has to start before it ends."), 4000)
                return
            text.start = t
        else:
            if t <= text.start:
                self.statusBar().showMessage(tr("The text has to end after it starts."), 4000)
                return
            text.end = t
        self.push_settings(new, tr("Text time"))

    def _zoom_changed(self, zoom: float) -> None:
        if self.current:
            new = self.current.settings.copy()
            new.edit.zoom = zoom
            self.push_settings(new, tr("Zoom"), final=False)

    def _timeline_trim(self, start: Optional[float], end: Optional[float]) -> None:
        if self.current and not self.whole:
            new = self.current.settings.copy()
            new.edit.start, new.edit.end = start, end
            self.push_settings(new, tr("Trim"), final=False)

    def _timeline_keep(self, keep: list) -> None:
        if self.current and not self.whole:
            new = self.current.settings.copy()
            new.edit.keep = list(keep)
            self.push_settings(new, trc("undo", "Cut"), final=False)

    def cut_at(self, action: str, t: Optional[float] = None) -> None:
        """Split, cut out ("remove") or put back ("restore") the part at `t` (default: the
        playhead), or put back every cut part ("restore_all")."""
        item = self.current
        if item is None or item.info is None or not item.info.duration or self.whole:
            return
        duration = item.info.duration
        t = self.player.position if t is None else t
        keep = item.settings.edit.keep
        if action == "split":
            new_keep, label = split_at(keep, t, duration), tr("Split")
            problem = (
                tr("This moment is cut out.") if part_index(keep, t, duration) is None else
                tr("Too close to the start or end of a part to split there."))
        elif action == "remove":
            new_keep, label = remove_part_at(keep, t, duration), tr("Cut out part")
            problem = (
                tr("This moment is already cut out.") if part_index(keep, t, duration) is None else
                tr("Drag over a part on the timeline to mark it, then cut it out."))
        elif action == "restore":
            new_keep, label, problem = restore_part_at(keep, t, duration), tr("Put back part"), ""
            self.statusBar().showMessage(tr("Put back. Ctrl+Z cuts it again."), 4000)
        else:
            new_keep, label, problem = [], tr("Put back all parts"), ""
        if new_keep == keep:
            if problem:
                self.statusBar().showMessage(problem, 4000)
            return
        new = item.settings.copy()
        new.edit.keep = new_keep
        self.push_settings(new, label)

    def remove_silences(self) -> None:
        """Ask how quiet and how long a pause is, then cut the pauses out as one undoable
        change."""
        item = self.current
        if item is None or item.info is None or not item.info.duration:
            return
        if not item.info.has_audio:
            self.statusBar().showMessage(
                tr("This file has no sound, so there are no silences to remove."), 4000)
            return
        edit = item.settings.edit
        dialog = SilenceDialog(
            self.ffmpeg, item.path, item.info.duration, edit.keep, edit.start, edit.end, self)
        accepted = dialog.exec() == SilenceDialog.DialogCode.Accepted
        dialog.deleteLater()
        if accepted and item is self.current:
            before = len(removed_parts(edit.keep, item.info.duration))
            new = item.settings.copy()
            new.edit.keep = dialog.keep
            self.push_settings(new, tr("Remove silences"))
            count = len(removed_parts(dialog.keep, item.info.duration)) - before
            if count > 0:
                self.statusBar().showMessage(
                    ntr(
                        count, "Cut out {n} pause. Ctrl+Z puts it back.",
                        "Cut out {n} pauses. Ctrl+Z puts them back."), 6000)

    def _timeline_menu(self, t: float, pos) -> None:
        item = self.current
        if item is None or item.info is None or not item.info.duration or self.whole:
            return
        keep, duration = item.settings.edit.keep, item.info.duration
        menu = QMenu(self)
        if part_index(keep, t, duration) is None:
            menu.addAction(tr("Put back this part"), lambda: self.cut_at("restore", t))
        else:
            split = menu.addAction(tr("Split here"), lambda: self.cut_at("split", t))
            split.setEnabled(split_at(keep, t, duration) != keep)
            remove = menu.addAction(tr("Cut out this part"), lambda: self.cut_at("remove", t))
            remove.setEnabled(remove_part_at(keep, t, duration) != keep)
        menu.addSeparator()
        menu.addAction(tr("Start here"), lambda: self.trim_at("start", t))
        menu.addAction(tr("End here"), lambda: self.trim_at("end", t))
        menu.addSeparator()
        restore = menu.addAction(tr("Put back all cut parts"), lambda: self.cut_at("restore_all"))
        restore.setEnabled(bool(keep))
        menu.exec(pos)

    # ----- the marked part

    def _mark_changed(self, mark) -> None:
        self.edit_row.setCurrentWidget(self.mark_row if mark else self.cut_row)
        if mark:
            self.mark_label.setText(tr("{seconds} marked", seconds=format_time(mark[1] - mark[0])))
            item = self.current
            self.mark_hide_button.setVisible(bool(item and item.info and item.info.has_video))

    def cut_out(self) -> None:
        """Cut out the marked part, or the piece under the playhead."""
        item, mark = self.current, self.timeline.mark
        if self.whole:
            return
        if mark is None:
            self.cut_at("remove")
            return
        if item is None or item.info is None or not item.info.duration:
            return
        keep = cut_range(item.settings.edit.keep, *mark, item.info.duration)
        self.timeline.set_mark(None)
        if not keep:
            self.statusBar().showMessage(tr("That would leave nothing of the video."), 4000)
        elif keep != item.settings.edit.keep:
            new = item.settings.copy()
            new.edit.keep = keep
            self.push_settings(new, tr("Cut out part"))

    def play_marked(self) -> None:
        """Play the marked part, and stop at its end."""
        if self.timeline.mark is not None:
            self.player.play_range(*self.timeline.mark)

    def keep_marked(self) -> None:
        """Cut off everything before and after the marked part."""
        item, mark = self.current, self.timeline.mark
        if item is None or mark is None or item.info is None or not item.info.duration:
            return
        new = item.settings.copy()
        new.edit.start = mark[0] if mark[0] > 0.05 else None
        new.edit.end = mark[1] if mark[1] < item.info.duration - 0.05 else None
        self.timeline.set_mark(None)
        self.push_settings(new, tr("Keep only this"))

    def speed_marked(self) -> None:
        """Ask for the marked part's speed."""
        mark = self.timeline.mark
        if self.current is None or mark is None:
            return
        menu = QMenu(self)
        for rate in PART_SPEEDS:
            name = tr("{rate}× slower",
                      rate=f"{1 / rate:g}") if rate < 1 and not (1 / rate) % 1 else f"{rate:g}×"
            menu.addAction(name, lambda rate=rate: self.set_part_speed(mark, rate))
        if any(a < mark[1] and b > mark[0] for a, b, _ in self.current.settings.edit.speeds):
            menu.addSeparator()
            menu.addAction(tr("Normal speed"), lambda: self.set_part_speed(mark, 1.0))
        button = self.mark_speed_button
        menu.exec(button.mapToGlobal(QPoint(0, button.height())))

    def set_part_speed(self, mark: tuple[float, float], rate: float) -> None:
        item = self.current
        if item is None:
            return
        new = item.settings.copy()
        speeds = []
        for a, b, old in new.edit.speeds:  # what is left of the others around the new part
            if a < mark[0]:
                speeds.append((a, min(b, mark[0]), old))
            if b > mark[1]:
                speeds.append((max(a, mark[1]), b, old))
        new.edit.speeds = normalize_speeds([*speeds, (*mark, rate)])
        self.timeline.set_mark(None)
        self.push_settings(new, tr("Speed of a part"))

    # ----- hidden areas

    def hide_marked(self) -> None:
        """Hide a part of the picture: during the marked part, or all the time. It starts in the
        middle of the picture, and is put in its place there."""
        item, mark = self.current, self.timeline.mark
        if item is None or item.info is None or not item.info.has_video or self.whole:
            return
        new = item.settings.copy()
        if len(new.edit.hides) >= MAX_HIDES:
            return
        area = HideArea()
        if mark is not None:
            area.start, area.end = mark
            self.timeline.set_mark(None)
            self.player.seek(area.start)
        new.edit.hides.append(area)
        self.push_settings(new, tr("Hide something"))
        self.show_tool("picture")
        self._show_hide(len(new.edit.hides) - 1)
        # once the panel has been laid out with the new area in it
        QTimer.singleShot(
            0, self, lambda: self.inspector.ensureWidgetVisible(
                (self.inspector.hides.rows or [self.inspector.hides])[-1], 0, 40))
        self.statusBar().showMessage(
            tr("Drag the box over what should be hidden, and its corners to change its size."),
            6000)

    def _show_hide(self, index: int) -> None:
        item = self.current
        if item is None or not 0 <= index < len(item.settings.edit.hides):
            return
        area = item.settings.edit.hides[index]
        if not area.shown_at(self.player.position):
            self.player.seek(area.start)
        self.view.set_selected_overlay(("hide", index))

    def _hide_moved(self, index: int, place) -> None:
        item = self.current
        if item is None or index >= len(item.settings.edit.hides):
            return
        new = item.settings.copy()
        area = new.edit.hides[index]
        area.x, area.y = round(max(place.x(), 0.0), 4), round(max(place.y(), 0.0), 4)
        area.width = round(min(max(place.width(), SMALLEST_AREA), 1 - area.x), 4)
        area.height = round(min(max(place.height(), SMALLEST_AREA), 1 - area.y), 4)
        self.statusBar().clearMessage()
        self.push_settings(new, tr("Move a hidden area"), final=False)

    def _hide_time(self, index: int, which: str) -> None:
        item = self.current
        if item is None or self.whole or index >= len(item.settings.edit.hides):
            return
        t, new = round(self.player.position, 3), item.settings.copy()
        area = new.edit.hides[index]
        if which == "start":
            if area.end is not None and t >= area.end:
                area.end = None
            area.start = t
        elif t <= area.start:
            self.statusBar().showMessage(tr("The end has to come after the start."), 4000)
            return
        else:
            area.end = t
        self.push_settings(new, tr("Hide"))

    # ----- photos

    def _photo_time_changed(self, seconds: float) -> None:
        item = self.current
        if item is None or item.info is None or not item.info.still or self._showing_photo:
            return
        new = item.settings.copy()
        new.edit.start, new.edit.end = None, round(seconds, 1)
        self.push_settings(new, tr("Time of a photo"))

    def clear_trim(self) -> None:
        if self.current is not None:
            new = self.current.settings.copy()
            new.edit.start = new.edit.end = None
            self.push_settings(new, tr("Clear trim"))

    def trim_at_playhead(self, which: str) -> None:
        item = self.current
        if item is None or item.info is None or not item.info.duration:
            return
        if self.whole:
            return
        mark, t = self.timeline.mark, self.player.position
        if mark is not None:  # while a part is marked, the keys move its ends
            a, b = (t, mark[1]) if which == "start" else (mark[0], t)
            if b - a >= MIN_PART:
                self.timeline.set_mark((a, b))
            return
        self.trim_at(which, t)

    def trim_at(self, which: str, t: float) -> None:
        item = self.current
        new = item.settings.copy()
        start, end = new.edit.start, new.edit.end
        if which == "start":
            if end is not None and t >= end:
                self.statusBar().showMessage(
                    tr("The start has to be before the end of the trim."), 4000)
                return
            new.edit.start = t if t > 0.05 else None
        else:
            if t <= (start or 0.0):
                self.statusBar().showMessage(
                    tr("The end has to be after the start of the trim."), 4000)
                return
            new.edit.end = t if t < item.info.duration - 0.05 else None
        self.push_settings(new, tr("Trim"))

    def save_preset(self, settings: Optional[ClipSettings] = None) -> None:
        """Keep the export options as a destination of the user's own."""
        settings = settings or (self.current.settings if self.current is not None else None)
        if settings is None:
            return
        parent = self.export_window or self
        name, ok = QInputDialog.getText(
            parent, tr("Save as my own"), tr("Name for these options:"))
        name = name.strip()
        if ok and name:
            if name in self.user_presets and QMessageBox.question(
                    parent, tr("Save as my own"), tr(
                        "You already have one called “{name}”. Replace it?",
                        name=name), QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                    QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            self.user_presets[name] = settings.to_dict()
            self._save_preferences()
            self.statusBar().showMessage(
                tr("Saved “{name}”. You find it under Export.", name=name), 4000)
