"""Editing several files at once, and the two ways files can be together: each a video of its own,
or all of them one video."""

from __future__ import annotations

import copy
from dataclasses import replace
from typing import Optional

from PySide6.QtCore import QItemSelectionModel

from ...i18n import join_parts, ntr, tr
from ...project import FRAMING_FIELDS, OUTPUT_AUDIO, ClipSettings
from .commands import ModeCommand, SettingsCommand
from .items import MediaItem

# What a change never takes to the other selected files: how each is framed and cut, and the words
# that are only about one of them.
OWN_FIELDS = (*FRAMING_FIELDS, "subtitles")
STRIP_MIN, STRIP_MANY = 168, 244  # how narrow the list of files may be
# In one video these belong to the whole of it, not to a clip: a change goes to every clip (the
# export takes them from the first).
WHOLE_FIELDS = (
    "aspect", "fit", "music", "music_volume", "music_duck", "normalize", "voices", "voice_duck",
    "resolution", "crf", "use_gpu", "frame_rate", "video_format", "target_mb", "gif_fps",
    "gif_width")


def changed_fields(old: ClipSettings, new: ClipSettings) -> list[str]:
    return [
        name for name in new.edit.__dataclass_fields__
        if getattr(old.edit, name) != getattr(new.edit, name)
    ]


def carry_over(
        target: ClipSettings, old: ClipSettings, new: ClipSettings, whole: bool = False,
        others: bool = True) -> ClipSettings:
    """`target` (another file's settings) with the change from `old` to `new`: what was changed,
    and nothing else. In one video (`whole`) the settings of the whole video always go along, the
    rest only to the files that are selected too (`others`)."""
    result = target.copy()
    for name in changed_fields(old, new):
        if whole and name in WHOLE_FIELDS:
            pass
        elif not others or name in OWN_FIELDS:
            continue
        value = copy.deepcopy(getattr(new.edit, name))
        if name == "texts" and target.edit.texts != old.edit.texts:
            # It says something else: only a text that was added goes along.
            if new.edit.texts[:len(old.edit.texts)] != old.edit.texts:
                continue
            value = [*result.edit.texts, *value[len(old.edit.texts):]]
        setattr(result.edit, name, value)
    if others or whole:
        if old.output != new.output:
            result.output = new.output
        if old.audio_quality != new.audio_quality:
            result.audio_quality = new.audio_quality
    return result


class SeveralMixin:
    """Several files: which are edited, and whether they are one video."""

    def _init_several(self) -> None:
        self.one_video = False
        self._showing_photo = False

    # ----- which files a change goes to

    def selected_items(self) -> list[MediaItem]:
        """The selected files, in the order of the list; the current one is always one of them."""
        chosen = [
            item for item in self.items
            if item.list_item is not None and item.list_item.isSelected()
        ]
        if self.current is not None and self.current not in chosen:
            return [self.current]
        return chosen

    def _others_for(self, old: ClipSettings,
                    new: ClipSettings) -> list[tuple[MediaItem, ClipSettings, ClipSettings]]:
        """The files besides the current one that a change goes to, with their settings before and
        after it."""
        selected = self.selected_items()
        result = []
        for item in self.items:
            if item is self.current or not (self.one_video or item in selected):
                continue
            after = carry_over(item.settings, old, new, self.one_video, item in selected)
            if item.info is not None and not item.info.has_video:
                after.output = OUTPUT_AUDIO
            if after != item.settings:
                result.append((item, item.settings, after))
        return result

    def _selection_changed(self) -> None:
        count = sum(not item.error for item in self.selected_items())
        broken = self.current is not None and bool(self.current.error)
        self.scope_bar.setVisible(count > 1 and not self.whole and not broken)
        if count > 1:
            self.scope_label.setText(ntr(count, "Changing {n} file", "Changing {n} files"))
            self.scope_label.setToolTip(
                tr(
                    "The look, the shape, the sound, the speed, texts and the logo change in all "
                    "of them. Cuts, hidden areas, captions and recordings are only for the file "
                    "on screen."))
        self._show_mixed()
        self.select_all_button.setVisible(
            len(self.items) > 1 and len(self.selected_items()) < len(self.items))
        self.media_list.viewport().update()

    def _show_mixed(self) -> None:
        """Say so where the selected files have different values."""
        first, *others = self.selected_items() or [None]
        self.inspector.show_mixed(
            {name
             for other in others
             for name in changed_fields(first.settings, other.settings)} if others else set())

    def select_all_files(self) -> None:
        self.media_list.selectAll()

    def select_only_current(self) -> None:
        if self.current is not None and self.current.list_item is not None:
            self.media_list.setCurrentItem(
                self.current.list_item, QItemSelectionModel.SelectionFlag.ClearAndSelect)

    def _show_files_label(self) -> None:
        count = len(self.items)
        broken = sum(bool(item.error) for item in self.items)
        self.files_label.setText(
            join_parts(
                [
                    ntr(count, "{n} file", "{n} files") if count else "",
                    *([tr("{n} can't be read", n=broken)] if broken else [])
                ]))
        self.mode_bar.setVisible(count > 1)
        # Rows of many files need room for their names.
        self.strip.setMinimumWidth(STRIP_MANY if self.media_list.compact else STRIP_MIN)
        self._selection_changed()

    # ----- one video

    def set_one_video(self, on: bool) -> None:
        """All files as one video, in the order of the list, or each on its own again: a step that
        can be undone, because settings change with it."""
        on = bool(on)
        if on == self.one_video:
            (self.one_button if on else self.separate_button).setChecked(True)
            return
        changes = self._joining() if on else self._separating()
        self.merge_open = False
        self.undo_stack.push(
            ModeCommand(self, on, changes,
                        tr("One video") if on else tr("Separate files")))

    def _joining(self) -> list:
        """What changes when the files become one video: the settings of the whole are the current
        file's, for every clip, and recordings keep the moment they were made for."""
        source = self.current or (self.items[0] if self.items else None)
        if source is None:
            return []
        lengths = self.whole_lengths()
        voices, start = [], 0.0
        for n, item in enumerate(self.items):
            for clip in item.settings.edit.voices:
                if lengths is not None:
                    voices.append(replace(clip, at=round(clip.at + start, 2)))
                elif item is source:
                    voices.append(replace(clip))
            start += lengths[n] if lengths is not None else 0.0
        changes = []
        for item in self.items:
            new = item.settings.copy()
            for name in WHOLE_FIELDS:
                setattr(new.edit, name, copy.deepcopy(getattr(source.settings.edit, name)))
            new.edit.voices = [replace(clip) for clip in voices]
            if new != item.settings:
                changes.append((item, item.settings.copy(), new))
        return changes

    def _separating(self) -> list:
        """The other way: each recording goes to the clip it is heard over."""
        lengths = self.whole_lengths()
        voices = self.items[0].settings.edit.voices if self.items else []
        changes, start = [], 0.0
        for n, item in enumerate(self.items):
            new = item.settings.copy()
            if lengths is None:
                new.edit.voices = [replace(clip) for clip in voices] if n == 0 else []
            else:
                end = start + lengths[n] if n + 1 < len(self.items) else float("inf")
                new.edit.voices = [
                    replace(clip, at=round(clip.at - start, 2)) for clip in voices
                    if start <= clip.at < end
                ]
                start += lengths[n]
            if new != item.settings:
                changes.append((item, item.settings.copy(), new))
        return changes

    def use_mode(self, on: bool) -> None:
        """Turn One video on or off, without touching the files' settings (the undo step, and
        opening work, do that)."""
        (self.one_button if on else self.separate_button).setChecked(True)
        self.media_list.numbered = on
        self.media_list.viewport().update()
        if on == self.one_video:
            return
        self.one_video = on
        self.stop_whole()
        self._mark_dirty()
        self._show_mode()
        if self.current is not None:
            self._show_settings(self.current)

    def share_whole(self, items: list[MediaItem]) -> None:
        """Files that join one video take over the settings of the whole from the others."""
        source = next((item for item in self.items if item not in items), None)
        if not self.one_video or source is None:
            return
        for item in items:
            for name in WHOLE_FIELDS:
                value = copy.deepcopy(getattr(source.settings.edit, name))
                setattr(item.settings.edit, name, value)

    def _show_mode(self) -> None:
        self.whole_bar.setVisible(self.one_video and len(self.items) > 1)
        for item in self.items:
            if item.list_item is not None:
                self._show_item_text(item)

    def copy_settings_to_selected(self, source: Optional[MediaItem] = None) -> None:
        """Give the other selected files (or all others) the settings of `source`."""
        from ...project import apply_to

        source = source or self.current
        targets = [item for item in self.selected_items() if item is not source
                   ] or [item for item in self.items if item is not source]
        if source is None or not targets:
            return
        changes = []
        for item in targets:
            new = apply_to(item.settings, source.settings)
            if item.info is not None and not item.info.has_video:
                new.output = OUTPUT_AUDIO
            changes.append((item, item.settings, new))
        first, rest = changes[0], changes[1:]
        self.undo_stack.push(
            SettingsCommand(
                self, *first, tr("Copy the edits"), mergeable=False, reveal=False, others=rest))
        self.merge_open = False
        self.statusBar().showMessage(
            ntr(
                len(targets), "Copied the settings to {n} other file.",
                "Copied the settings to {n} other files."), 4000)
