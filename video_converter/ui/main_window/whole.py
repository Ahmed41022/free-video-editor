"""Playing all files as the one video they will become: a small copy of it is put together in the
background and played. Also the transitions between the clips."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtWidgets import QMenu

from ...core import ConversionCancelled, format_time
from ...core.runner import PausableEvent
from ...gpu import choose_encoder
from ...i18n import isolate, tr

from ...timing import output_duration, output_to_source
from ...video import JoinJob, JoinPart, join_clips
from ...video.edit import TRANSITIONS
from ...video.join import join_overlaps
from .commands import SettingsCommand
from .items import MediaItem

log = logging.getLogger(__name__)

WHOLE_SIZE = 480  # the shorter side of the copy: enough to watch the order and the transitions
PICTURES = 60  # thumbnails across the whole timeline


class WholeMixin:
    """The whole video: a quick joined copy, made again after each change while it is shown."""

    def _init_whole(self) -> None:
        self.whole = False  # the whole video is shown, not one clip
        self._whole_file: Optional[Path] = None
        self._whole_token = 0
        self._whole_cancel: Optional[PausableEvent] = None
        self.record_when_ready = False  # Record was pressed before the copy was there
        self._whole_at = 0.0  # where to carry on after it was made again

    # ----- its length and its parts

    def whole_lengths(self) -> Optional[list[float]]:
        """How long each clip is in the joined video, less what overlaps the clip before; None
        while that isn't known."""
        lengths = []
        for item in self.items:
            if item.info is None or item.error or not item.info.duration:
                return None
            edit = item.settings.edit
            length = output_duration(edit.segments(item.info.duration), edit.speed)
            if not length:
                return None
            lengths.append(length)
        overlaps = join_overlaps([item.settings.edit for item in self.items], lengths)
        return [length - overlap for length, overlap in zip(lengths, overlaps)]

    # ----- showing it

    def show_whole(self, on: bool) -> None:
        """Show the whole video, or the selected clip again."""
        (self.whole_button if on else self.clip_button).setChecked(True)
        if on == self.whole:
            return
        if not on:
            self.stop_whole()
            if self.current is not None:
                self.select(self.current)
            return
        if len(self.items) < 2 or self.whole_lengths() is None:
            self.clip_button.setChecked(True)
            self.statusBar().showMessage(
                tr("The whole video can be shown once every file has loaded."), 4000)
            return
        self.whole = True
        self.compare_button.setChecked(False)
        self.view.set_after(None, False)
        self._whole_at = 0.0
        self._sync_whole_controls()
        self._make_whole()

    def stop_whole(self) -> None:
        """Forget the joined copy, and stop making it."""
        self._whole_timer.stop()
        if self._whole_cancel is not None:
            self._whole_cancel.set()
            self._whole_cancel = None
        self._whole_token += 1
        if self._whole_file is not None:
            if self.player.source == self._whole_file:
                self.player.load(None)
            self._delete_soon(self._whole_file)
            self._whole_file = None
        self.record_when_ready = False
        if self.whole:
            self.whole = False
            self.clip_button.setChecked(True)
            self.whole_note.setText("")
            self._sync_whole_controls()

    def _sync_whole_controls(self) -> None:
        """Cutting, comparing and most tools are for one clip."""
        clip = not self.whole
        self.timeline.set_read_only(self.whole)
        self.edit_row.setEnabled(clip)
        self.compare_button.setEnabled(clip and self.current is not None)
        self.whole_button.setChecked(self.whole)
        for key, button in self.tool_buttons.items():
            button.setEnabled(clip or key == "sound")
        if not clip and self.tool not in ("", "sound"):
            self.show_tool("")
        self._selection_changed()
        self._show_recording_state()

    def whole_changed(self) -> None:
        """Something the joined video is made of has changed: make the copy again, soon."""
        if self.whole:
            self._whole_timer.start()

    def _make_whole(self) -> None:
        if not self.whole or self.closed or self.whole_lengths() is None or len(self.items) < 2:
            return
        if self._whole_cancel is not None:
            self._whole_cancel.set()
        self._whole_token += 1
        token, cancel = self._whole_token, PausableEvent()
        self._whole_cancel = cancel
        self._whole_at = self.player.position if self._whole_file is not None else self._whole_at
        parts = []
        for item in self.items:
            edit = item.settings.edit.copy()
            edit.resolution, edit.frame_rate, edit.crf = WHOLE_SIZE, 30, 28
            edit.video_format, edit.target_mb = "mp4", 0.0
            edit.normalize, edit.stabilize = False, "off"  # slow, and little to see
            parts.append(JoinPart(item.path, edit, item.info))
        target = self.tmpdir / f"whole_{token}.mp4"
        self._show_whole_timeline()
        self.whole_note.setText(tr("Putting the preview together…"))
        self._show_recording_state()

        def work() -> None:
            path, problem = None, ""
            try:
                encoder = choose_encoder(self.ffmpeg, True, "h264")
                path = join_clips(
                    self.ffmpeg, JoinJob(parts, target),
                    lambda share: self.signals.wholeProgress.emit(token, share), cancel, encoder)
            except ConversionCancelled:
                pass
            except Exception as exc:  # the window must hear of it, whatever it is
                log.info("The preview of the whole video didn't work", exc_info=True)
                problem = str(exc) or type(exc).__name__
            if not self.closed:
                self.signals.wholeReady.emit(token, path, problem)
            self._remove_tmpdir_if_closed()

        threading.Thread(target=work, name="whole-preview", daemon=True).start()

    def _on_whole_progress(self, token: int, share: float) -> None:
        if token == self._whole_token and self.whole:
            self.whole_note.setText(
                tr("Putting the preview together… {percent:.0%}", percent=share))

    def _on_whole_ready(self, token: int, path: Optional[Path], problem: str) -> None:
        if token != self._whole_token or not self.whole or self.closed:
            if path is not None:
                self._delete_soon(path)
            return
        self._whole_cancel = None
        if path is None:
            self.record_when_ready = False
            self.whole_note.setText(problem.splitlines()[0] if problem else "")
            return
        old, self._whole_file = self._whole_file, path
        self.player.load(path, upright=True)
        self.player.set_segments([])
        self.player.set_rate(1.0)
        self.player.seek(self._whole_at)
        if old is not None:
            self._delete_soon(old)
        self.whole_note.setText("")
        self._show_whole_timeline()
        self._show_recording_state()
        if self.record_when_ready:
            self.record_when_ready = False
            self.start_recording()

    def _show_whole_timeline(self) -> None:
        """The clips one after the other, with their own pictures and sound."""
        lengths = self.whole_lengths()
        if lengths is None:
            return
        total, starts = sum(lengths), [0.0]
        for length in lengths[:-1]:
            starts.append(starts[-1] + length)
        pictures, levels = [], []
        for n in range(PICTURES * 10):
            t = (n + 0.5) / (PICTURES * 10) * total
            clip = max(k for k, start in enumerate(starts) if start <= t)
            item = self.items[clip]
            edit, duration = item.settings.edit, item.info.duration
            at = output_to_source(
                t - starts[clip], edit.segments(duration), edit.speed, edit.reverse) or 0.0
            share = min(max(at / duration, 0.0), 0.9999)
            if n % 10 == 5 and item.thumbs:
                pictures.append(item.thumbs[int(share * len(item.thumbs))])
            silent = edit.mute or not item.waveform
            levels.append(0.0 if silent else item.waveform[int(share * len(item.waveform))])
        self.timeline.setDuration(total)
        self.timeline.setTrim(None, None)
        self.timeline.setKeep(
            [(a, a + length) for a, length in zip(starts, lengths)] if len(starts) > 1 else [])
        self.timeline.setSpeeds([])
        self.timeline.setTexts([])
        self.timeline.setLanes([], [(clip.at, clip.at + 1.0) for clip in self._whole_voices()])
        self.timeline.setThumbnails(pictures)
        self.timeline.setWaveform(levels if any(levels) else [])
        self.view.set_crop(None, 1.0)
        self.view.set_hides([], 0.0)
        self.view.set_orientation(0, 0, False)
        self._clear_overlays()
        self.time_label.setText(f"{format_time(self.player.position)} / {format_time(total)}")

    def _whole_voices(self) -> list:
        return self.items[0].settings.edit.voices if self.items else []

    # ----- transitions

    def set_transition(self, item: MediaItem, kind: str, seconds: Optional[float] = None) -> None:
        """How `item` follows the clip before it."""
        new = item.settings.copy()
        new.edit.transition = kind
        if seconds is not None:
            new.edit.transition_seconds = seconds
        self._push_for([(item, item.settings, new)])

    def set_all_transitions(self, source: MediaItem) -> None:
        changes = []
        for item in self.items[1:]:
            new = item.settings.copy()
            new.edit.transition = source.settings.edit.transition
            new.edit.transition_seconds = source.settings.edit.transition_seconds
            if new != item.settings:
                changes.append((item, item.settings, new))
        self._push_for(changes)

    def _push_for(self, changes: list) -> None:
        changes = [change for change in changes if change[1] != change[2]]
        if changes:
            self.merge_open = False
            self.undo_stack.push(
                SettingsCommand(
                    self, *changes[0], tr("Transition"), mergeable=False, reveal=False,
                    others=changes[1:]))
            self.media_list.viewport().update()

    def transition_menu(self, item: MediaItem, menu: Optional[QMenu] = None) -> QMenu:
        """The ways `item` can follow the clip before it."""
        menu = menu or QMenu(self)
        edit = item.settings.edit
        menu.addSection(tr("How {name} starts", name=isolate(item.path.stem)))
        for key, (name, _) in TRANSITIONS.items():
            act = menu.addAction(tr(name), lambda key=key: self.set_transition(item, key))
            act.setCheckable(True)
            act.setChecked(edit.transition == key)
        if edit.transition != "none":
            menu.addSeparator()
            for seconds in (0.5, 1.0, 2.0):
                act = menu.addAction(
                    tr("{n:g} seconds", n=seconds),
                    lambda seconds=seconds: self.set_transition(item, edit.transition, seconds))
                act.setCheckable(True)
                act.setChecked(edit.transition_seconds == seconds)
        if len(self.items) > 2:
            menu.addSeparator()
            menu.addAction(
                tr("The same between all clips"), lambda: self.set_all_transitions(item))
        return menu
