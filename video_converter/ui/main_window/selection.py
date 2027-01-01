"""Choosing a file: showing its settings, overlays and export state."""

from __future__ import annotations

from typing import Optional

from ...captions import Logo
from ...i18n import isolate, tr
from ...project import OUTPUT_VIDEO, ClipSettings
from ...timing import output_spans_to_source, output_to_source, source_to_output
from ...video import (
    fit_summary, format_warning, frame_rate_hint, plan_geometry, reverse_memory, reverse_warning,
)
from .items import MediaItem


class SelectionMixin:
    """What the window shows for the selected file."""

    def select(self, item: Optional[MediaItem], reload: bool = True) -> None:
        changed = item is not self.current
        if changed and self.whole:
            self.stop_whole()
        if changed and self.recorder is not None:
            self.stop_recording()
        self.current = item
        if changed:
            self.timeline.set_mark(None)
            self.statusBar().clearMessage()
            self._mark_dirty()  # the selected file is part of what a project keeps
        has_file = item is not None and not item.error
        for widget in (self.back_button, self.play_button, self.forward_button, self.in_button,
                       self.out_button, self.split_button, self.cut_button, self.compare_button,
                       self.more_button, self.zoom_in_button, self.zoom_out_button,
                       self.zoom_fit_button):
            widget.setEnabled(has_file)
        self._show_export_state(item)
        self.remove_action.setEnabled(item is not None)
        self.frame_action.setEnabled(False)  # until the file's details say it has a picture
        self._update_list_actions()
        self._sync_as_is_action()
        self._selection_changed()
        self._play_voices()
        if changed:
            # Don't keep a queue of big copies for files the user has already moved on from. A copy
            # that has started is only paused (see _apply_copy_priorities): it carries on later.
            for other in self.proxies.cancel_waiting(keep=item):
                other.proxy_progress = None
        if item is None:
            self._apply_copy_priorities()
            self.player.load(None)
            self._update_preview_status()
            self.view.clear("none")
            self.timeline.clear()
            self.inspector.set_settings(None, None)
            self.inspector.set_reverse_warning("")
            self.inspector.set_frame_rate_hint("")
            self._show_photo_controls(None)
            self._sync_tools()
            self._update_title()
            self._gate_for_home()
            return
        self._update_title()
        if changed or reload:
            self.view.clear("loading", isolate(item.path.name))
            self.compare_button.setChecked(False)
            self._begin_playback(item)
        info = item.info
        if self.whole:
            self._show_settings(item)
            return
        self.timeline.setDuration(info.duration or 0.0 if info else 0.0)
        self._show_time(self.player.position, info.duration or 0.0 if info else 0.0)
        self.timeline.sound_only = info is not None and not info.has_video
        self.timeline.setThumbnails(item.thumbs)
        self.timeline.setWaveform(item.waveform, loading=item.loading or item.wave_loading)
        self._sync_tools()
        if item.error:
            self.view.clear("broken", item.error, item.path.is_file())
        elif info is not None and not info.has_video:
            self.view.clear("sound")
        self._show_settings(item)
        self._prepare_preview_copy(item)
        self._gate_for_home()
        self._run_pending_job()

    def _show_export_state(self, item: Optional[MediaItem]) -> None:
        """Export is off for no file and for a file that couldn't be read, and its tooltip says
        why."""
        broken = item is not None and bool(item.error)
        self.export_button.setEnabled(item is not None and (not broken or len(self.items) > 1))
        self.export_button.setToolTip(
            tr("Can't export {name}: {error}", name=isolate(item.path.name), error=item.error
               ) if broken else tr("Choose where the video is going (Ctrl+E)"))

    def _show_photo_controls(self, item: Optional[MediaItem]) -> None:
        """A photo is shown for a time; a video is cut."""
        still = bool(item is not None and item.info is not None and item.info.still)
        for widget in (self.photo_label, self.photo_box):
            widget.setVisible(still)
        for widget in (self.split_button, self.cut_button, self.in_button, self.out_button,
                       self.more_button):
            widget.setVisible(not still)
        if still:
            self._showing_photo = True
            self.photo_box.setValue(item.settings.edit.end or item.info.duration)
            self._showing_photo = False

    def _show_export_options(self, item: MediaItem, settings: ClipSettings) -> None:
        """The panel's export options (and every other control) for `settings`."""
        info = item.info
        self.inspector.tracks.set_available(
            info.sound_tracks if info else 0, info is None or info.has_video)
        self.inspector.set_settings(settings, info.duration if info else None)
        self.inspector.set_has_picture(info is None or info.has_video or not info.has_audio)
        edit = settings.edit
        video_out = settings.output == OUTPUT_VIDEO
        self.inspector.set_reverse_warning(
            reverse_warning(reverse_memory(edit, info, sound_only=not video_out)) if info else "")
        self.inspector.set_frame_rate_hint(
            frame_rate_hint(info) if info and edit.frame_rate is None else "")
        has_picture = bool(info and info.has_video)
        self.inspector.set_size_note(
            *(fit_summary(edit, info) if has_picture and video_out else ("", False)))
        self.inspector.set_format_warning(
            format_warning(edit, info) if has_picture and video_out else "")

    def _show_settings(self, item: MediaItem) -> None:
        if self.export_window is not None:
            return  # it shows its own; they are shown again when it closes
        settings, info = item.settings, item.info
        self._show_export_options(item, settings)
        self._show_photo_controls(item)
        edit = settings.edit
        video_out = settings.output == OUTPUT_VIDEO
        self.frame_action.setEnabled(bool(info and info.has_video))
        if self.whole:  # the picture and the timeline are the whole video's
            return
        self.timeline.setTrim(edit.start, edit.end)
        self.timeline.setKeep(edit.keep)
        self.timeline.setSpeeds(edit.speeds)
        end = info.duration if info and info.duration else 0.0
        self.timeline.setLanes(
            [(h.start, end if h.end is None else h.end) for h in edit.hides],
            self._voice_spans(item))
        self.player.set_segments(edit.segments(info.duration if info else None))
        self.player.set_rate(edit.speed)
        self._show_time(self.player.position, info.duration or 0.0 if info else 0.0)
        self.compare_button.setEnabled(video_out and bool(info and info.has_video))
        if info is None or not info.has_video:
            self.view.set_crop(None, 1.0)
            self._clear_overlays()
            self.timeline.setTexts([])
            return
        self.view.set_orientation(
            info.display_rotation, edit.rotate if video_out else 0, edit.flip and video_out)
        if video_out and edit.crops:
            geometry = plan_geometry(info.width, info.height, edit)
            self.view.set_crop((geometry.width, geometry.height, *geometry.crop), edit.zoom)
        else:
            self.view.set_crop(None, edit.zoom)
        self.view.set_hides(edit.hides if video_out else [], self.player.position)
        self._show_overlays(item)
        self._show_caption()
        if self.compare_button.isChecked():
            self._after_timer.start()

    def _clear_overlays(self) -> None:
        self.view.set_caption(None)
        self.view.set_overlays([], Logo(), None, None)
        self.view.set_hides([], 0.0)

    def _voice_spans(self, item: MediaItem) -> list:
        """Where the recordings start, on the source's timeline (how long they are isn't known
        here: a short mark shows the place)."""
        edit, info = item.settings.edit, item.info
        if not edit.voices or info is None or not info.duration or self.one_video:
            return []
        segments = edit.segments(info.duration)
        starts = [
            output_to_source(clip.at, segments, edit.speed, edit.reverse) for clip in edit.voices
        ]
        return [
            (t, min(t + info.duration * 0.01 + 0.3, info.duration)) for t in starts
            if t is not None
        ]

    def _overlay_time(self, item: MediaItem) -> Optional[float]:
        """Where the playhead is on the export's timeline, or None when it is on a part that is cut
        out."""
        edit, info = item.settings.edit, item.info
        if info is None or not info.duration:
            return None
        return source_to_output(
            self.player.position, edit.segments(info.duration), edit.speed, edit.reverse)

    def _show_overlays(self, item: MediaItem) -> None:
        """Hand the texts and the logo to the preview, and the texts' times to the timeline."""
        edit, info = item.settings.edit, item.info
        if item.settings.output != OUTPUT_VIDEO:
            self._clear_overlays()
            self.timeline.setTexts([])
            return
        geometry = plan_geometry(info.width, info.height, edit)
        # In the fit modes the export's frame is bigger than the picture, so the preview shows the
        # frame.
        self.view.set_overlays(
            edit.texts, edit.logo, (geometry.out_width, geometry.out_height),
            self._overlay_time(item), canvas=not edit.crops
            and bool(edit.texts or edit.logo.file or edit.subtitles.file))
        if self.view.selected is None or self.view.selected[0] == "text":
            chosen = self.inspector.captions.selected
            self.view.set_selected_overlay(
                ("text", chosen) if 0 <= chosen < len(edit.texts) else None)
        self._show_text_spans(item)

    def _show_text_spans(self, item: MediaItem) -> None:
        edit, info = item.settings.edit, item.info
        segments = edit.segments(info.duration) if info and info.duration else []
        spans = [
            output_spans_to_source(t.start, t.end, segments, edit.speed, edit.reverse)
            if segments else [] for t in edit.texts
        ]
        self.timeline.setTexts(spans, self.inspector.captions.selected)
