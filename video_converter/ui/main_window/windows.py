"""The windows over the editor: Export, the list of exports, Find anything, Settings, and the small
ones."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QWidget

from ... import autoupdate, destinations, i18n
from ...core import format_time
from ...destinations import BY_KEY, EXPORT_FIELDS
from ...i18n import isolate, join_parts, ntr, tr, trc
from ...jobs import Clip, Job, JobState
from ...project import OUTPUT_AUDIO, OUTPUT_VIDEO, ClipSettings
from ...speech_models import MODELS, delete_model, is_downloaded
from ...timing import output_duration
from ...video import fit_summary, format_warning, plan_geometry
from ...video.fit import edit_fit
from ...video.quick import why_not
from .. import dialogs
from ..export_window import ExportWindow
from ..parts import repolish
from ..queue_panel import about
from ..search import Entry, SearchWindow
from ..settings_window import SettingsWindow
from .commands import SettingsCommand
from .items import MediaItem, new_settings

DESTINATION_KEY = "lastDestination"
GPU_KEY = "useGraphicsCard"


class WindowsMixin:
    """Opening the windows, and what is done with the answers."""

    def _init_windows(self) -> None:
        self.export_window: Optional[ExportWindow] = None
        self._plan: dict[MediaItem, ClipSettings] = {}  # the settings the Export window works on
        self._plan_key: Optional[str] = None
        self._export_this = False  # "Only this file" was chosen last time, in this work
        self._shaped: dict[MediaItem, bool] = {}  # files whose shape is only for this export
        self._continue: Optional[tuple[str, str]] = None  # back to Export after placing the crop
        self._batch: set[int] = set()  # the exports that are counted together

    # ----- Export

    def continue_export(self) -> None:
        """Back to the Export window, after the crop was placed."""
        destination, which = self._continue or ("", "")
        self.open_export(destination, which)

    def _stop_continuing(self) -> None:
        self._continue = None
        self.continue_button.hide()

    def open_export(self, destination: str = "", which: str = "") -> None:
        """Ask where the video is going, and export it. Nothing of the files changes until Export
        is pressed."""
        if self.at_home or self.current is None or self.export_window is not None:
            return
        self.player.pause()
        self._stop_continuing()
        window = self.build_export(destination if isinstance(destination, str) else "", which)
        accepted = window.exec() == QDialog.DialogCode.Accepted
        self.finish_export(accepted)

    def build_export(self, destination: str = "", which: str = "") -> ExportWindow:
        """The Export window, ready to be shown."""
        self._plan = {item: item.settings.copy() for item in self.items}
        window = self.export_window = ExportWindow(self.inspector.export_options, self)
        selected = self.selected_items()
        counts = {
            "all": len(self.items),
            "selected": len(selected) if 1 < len(selected) < len(self.items) else 0,
            "this": 1 if len(self.items) > 1 else 0
        }
        if len(self.items) == 1:
            counts = {"all": 0, "selected": 0, "this": 1}
        if not counts.get(which):  # all of them, unless some were picked out (or asked for before)
            which = "selected" if counts["selected"] else (
                "this"
                if self._export_this and counts["this"] else "all" if counts["all"] else "this")
        window.set_which(
            counts, which,
            self._one_video_text() if self.one_video else "", self.current.path.stem)
        window.set_own(list(self.user_presets))
        window.changed.connect(self._export_changed)
        window.presetChosen.connect(self._export_own)
        window.savePresetRequested.connect(self._save_own_destination)
        window.cropRequested.connect(self._export_crop)
        window.folderRequested.connect(
            lambda: self.choose_output_folder(window, window.folder_button))
        last = self._saved_text(DESTINATION_KEY, "phone")
        if not destination and last in BY_KEY and destinations.matches(BY_KEY[last],
                                                                       self.current.settings):
            destination = last  # (two of them can set the same)
        key = destination or next(
            (
                d.key
                for d in destinations.DESTINATIONS if d.key != "same" and destinations.matches(
                    d, self.current.settings) and destinations.suits(d, self.current.info)), "")
        if not key:
            plain = new_settings().edit
            plain = all(
                getattr(self.current.settings.edit, name) == getattr(plain, name)
                for name in EXPORT_FIELDS)
            key = (last if last in BY_KEY else "phone") if plain else ""
        if key and not destinations.suits(BY_KEY[key], self.current.info):
            key = "sound" if destinations.suits(BY_KEY["sound"], self.current.info) else ""
        window.choose(key or None)
        for name, card in window.cards.items():
            card.setEnabled(destinations.suits(BY_KEY[name], self.current.info))
        self._plan_key = None
        window.more_button.setChecked(not key)
        self._export_changed()
        return window

    def _export_files(self) -> list[MediaItem]:
        """The files the Export window is about."""
        if self.one_video and len(self.items) > 1:
            return list(self.items)
        which = self.export_window.which if self.export_window is not None else "this"
        return {
            "all": list(self.items),
            "selected": self.selected_items()
        }.get(which, [self.current])

    def _export_changed(self) -> None:
        """Another destination, set of files or switch: work the settings out again and say what
        would happen."""
        window = self.export_window
        if window is None:
            return
        chosen = window.destination
        if chosen is not None:
            if self._plan_key != chosen.key:
                window.shape_box.blockSignals(True)
                window.shape_box.setChecked(
                    any(destinations.suggests_shape(chosen, f.settings) for f in self.items))
                window.shape_box.blockSignals(False)
                self._plan_key = chosen.key
            shape = window.shape_box.isChecked()
            self._shaped = {}
            for item in self.items:
                if destinations.suits(chosen, item.info):
                    # A shape that was chosen for a file is never replaced.
                    own = shape and self._needs_shape(chosen, item)
                    self._shaped[item] = own
                    self._plan[item] = destinations.apply(chosen, self._base_of(item), own)
        self._show_plan()

    @staticmethod
    def _needs_shape(chosen, item: MediaItem) -> bool:
        return item.settings.edit.aspect is None and destinations.wants_other_shape(
            chosen, item.settings, item.info)

    def _base_of(self, item: MediaItem) -> ClipSettings:
        """A file's edits, with the options about exporting that were set in this window."""
        settings = item.settings.copy()
        settings.edit.use_gpu = self._plan[item].edit.use_gpu
        return settings

    def _export_edited(self, new: ClipSettings) -> None:
        """Something under All options was changed: it counts for every file that is exported."""
        old = self._plan[self.current]
        for item in self._export_files():
            plan = self._plan[item].copy()
            for name in (*EXPORT_FIELDS, "use_gpu"):
                setattr(plan.edit, name, getattr(new.edit, name))
            plan.audio_quality = new.audio_quality
            if item.info is None or item.info.has_video:
                plan.output = new.output
            self._plan[item] = plan
        if self.current not in self._export_files():
            self._plan[self.current] = new.copy()
        if old != new and self.export_window is not None:
            chosen = self.export_window.destination
            if chosen is not None and not destinations.matches(chosen, new):
                self.export_window.choose(None)
                self._plan_key = None
        self._show_plan()

    def _show_plan(self) -> None:
        window, item = self.export_window, self.current
        self._show_export_options(item, self._plan[item])
        files = self._export_files()
        problem = self._export_problem(files)
        chosen = window.destination
        shape = ""
        if chosen is not None and chosen.shape:
            without = sum(self._needs_shape(chosen, f) for f in files)
            upright = chosen.shape[0] < chosen.shape[1]
            if without == 1 and len(files) == 1:
                shape = tr("Make it vertical") if upright else tr("Make it wide")
            elif without:
                shape = ntr(without, "Make {n} file vertical",
                            "Make {n} files vertical") if upright else ntr(
                                without, "Make {n} file wide", "Make {n} files wide")
        quick: Optional[str] = None
        if chosen is not None and chosen.key == "same" and not self.one_video:
            reasons = [why_not(f.settings.edit, f.info, f.path) for f in files if f.info]
            if len(files) == 1:
                quick = reasons[0] if reasons else None
            elif "" in reasons:
                quick = ""
        joined = self.one_video and len(self.items) > 1
        fast = quick == "" and window.quick_box.isChecked()
        count = len(files) - len(self._too_long(files))
        if joined or len(self.items) == 1:
            button = tr("Export")
        elif len(files) == 1:
            button = tr("Export 1 of {n}", n=len(self.items))
        else:
            button = ntr(max(count, 1), "Export {n} file", "Export {n} files")
        if self.output_dir:
            folder = tr("Saved in {folder}", folder=isolate(str(self.output_dir)))
        else:
            folder = tr("Saved next to each original") if len(files) > 1 and not joined else tr(
                "Saved next to the original")
        warning = next(
            filter(
                None, (
                    self._about_file(f, format_warning(self._plan[f].edit, f.info), files)
                    for f in files
                    if f.info is not None and self._plan[f].output == OUTPUT_VIDEO)),
            "") if chosen is not None else ""
        window.show_state(
            self._plan_text(files, fast), problem, button, not problem, shape, quick, folder,
            warning)

    @staticmethod
    def _about_file(item: MediaItem, text: str, files: list[MediaItem]) -> str:
        """`text`, with the file's name before it when there are others."""
        return tr("{name}: {text}", name=isolate(item.path.stem),
                  text=text) if text and len(files) > 1 else text

    def _too_long(self, files: list[MediaItem]) -> list[MediaItem]:
        """The files that can't be made small enough; they are left out when there are others."""
        if self.one_video or len(files) < 2:
            return []
        return [
            f for f in files if f.info is not None and not f.error
            and self._plan[f].output == OUTPUT_VIDEO and fit_summary(self._plan[f].edit, f.info)[1]
        ]

    def _export_problem(self, files: list[MediaItem]) -> str:
        if not files:
            return tr("There is no file to export.")
        loading = sum(item.loading for item in files)
        if loading:
            return tr(
                "Reading the files: {n} of {total}…", n=len(files) - loading, total=len(files))
        for item in files:
            if item.error and (len(files) == 1 or self.one_video):
                return tr(
                    "Can't export {name}: {error}", name=isolate(item.path.name), error=item.error)
        if all(item.error for item in files):
            return tr("None of these files can be read.")
        plan = self._plan[files[0]]
        if self.one_video and len(files) > 1:
            if plan.output == OUTPUT_VIDEO and plan.edit.output_format.codec == "gif":
                return tr("One video from several files can't be a GIF.")
            silent = next((i for i in files if not i.info.has_video), None)
            if plan.output == OUTPUT_VIDEO and silent is not None:
                return tr(
                    "{name} has no picture, so it can't be part of a video.",
                    name=isolate(silent.path.name))
        elif plan.output == OUTPUT_VIDEO:
            good = [f for f in files if f.info is not None and not f.error]
            bad = [t for t, no in (fit_summary(self._plan[f].edit, f.info) for f in good) if no]
            if bad and len(bad) == len(good):
                return bad[0]
        elif len(files) == 1 and not files[0].info.has_audio and not plan.edit.voices:
            return tr("This file has no sound.")
        return ""

    def _one_video_text(self) -> str:
        lengths = self.whole_lengths()
        count = ntr(len(self.items), "One video from {n} file", "One video from {n} files")
        return join_parts([count, format_time(sum(lengths))]) if lengths else count

    def _plan_text(self, files: list[MediaItem], quick: bool) -> str:
        """What comes out: how long, how big, how large."""
        long = self._too_long(files)
        good = [f for f in files if f.info is not None and not f.error and f not in long]
        if not good:
            return ""
        plan, info = self._plan[good[0]], good[0].info
        joined = self.one_video and len(files) > 1
        if joined:
            length = sum(self.whole_lengths() or [0.0])
        else:
            length = sum(
                output_duration(
                    self._plan[f].edit.segments(f.info.duration), self._plan[f].edit.speed) or 0.0
                for f in good)
        parts = []
        if len(good) > 1 and not joined:
            parts.append(ntr(len(good), "{n} file", "{n} files"))
        parts.append(
            format_time(length) if length < 10 else format_time(round(length)).rsplit(".", 1)[0])
        copied = sum(not why_not(f.settings.edit, f.info, f.path) for f in good) if quick else 0
        if copied == len(good):
            parts.append(tr("copied in a few seconds"))
        elif copied:
            parts.append(ntr(copied, "{n} file is copied", "{n} files are copied"))
            parts.append(ntr(len(good) - copied, "{n} is made again", "{n} are made again"))
        elif plan.output == OUTPUT_AUDIO:
            parts.append("MP3")
        elif info.has_video:
            sizes = {
                (g.out_width, g.out_height)
                for g in (
                    plan_geometry(f.info.width, f.info.height, self._plan[f].edit)
                    for f in (good[:1] if joined else good) if f.info.has_video)
            }
            if len(sizes) == 1:
                parts.append(isolate("{} × {}".format(*sizes.pop())))
            if plan.edit.target_mb > 0:
                parts.append(
                    tr("under {n:g} MB each", n=plan.edit.target_mb) if len(good) > 1
                    and not joined else tr("under {n:g} MB", n=plan.edit.target_mb))
        smaller = [
            f for f in good
            if self._plan[f].output == OUTPUT_VIDEO and f.info.has_video and plan.edit.target_mb >
            0 and not joined and edit_fit(self._plan[f].edit, f.info)[1].short
        ]
        if smaller:
            parts.append(
                tr("made smaller to fit") if len(good) == 1 else ntr(
                    len(smaller), "{n} file gets a smaller picture to fit",
                    "{n} files get a smaller picture to fit"))
        chosen = self.export_window.destination
        if chosen is not None and chosen.shape and plan.output == OUTPUT_VIDEO:
            own = sum(
                f.settings.edit.aspect is not None
                and destinations.wants_other_shape(chosen, f.settings, f.info) for f in good)
            if own:
                parts.append(
                    ntr(
                        own, "{n} file keeps the shape you chose",
                        "{n} files keep the shape you chose"))
        if long:
            names = ", ".join(isolate(f.path.name) for f in long[:3])
            parts.append(
                ntr(
                    len(long), "{n} file is too long for that and is left out: {names}",
                    "{n} files are too long for that and are left out: {names}",
                    names=names + ("…" if len(long) > 3 else "")))
        broken = len(files) - len(good) - len(long)
        if broken:
            parts.append(
                ntr(
                    broken, "{n} file can't be read and is left out",
                    "{n} files can't be read and are left out"))
        return join_parts(parts)

    def _export_own(self, name: str) -> None:
        """One of the user's own destinations: only what is about exporting is taken from it."""
        own = ClipSettings.from_dict(self.user_presets.get(name, {}))
        self.export_window.choose(None)
        self._plan_key = None
        new = self._plan[self.current].copy()
        for field in EXPORT_FIELDS:
            setattr(new.edit, field, getattr(own.edit, field))
        new.output, new.audio_quality = own.output, own.audio_quality
        self._export_edited(new)

    def _save_own_destination(self) -> None:
        if self.current is not None:
            self.save_preset(self._plan[self.current])
            self.export_window.set_own(list(self.user_presets))

    def _export_crop(self) -> None:
        """Back to the picture, with the destination's shape, to place the crop."""
        chosen, files = self.export_window.destination, self._export_files()
        which = self.export_window.which
        needing = [item for item in files if self._needs_shape(chosen, item)]
        self.export_window.reject()
        changes = []
        for item in needing:
            new = item.settings.copy()
            new.edit.aspect = chosen.shape
            if new != item.settings:
                changes.append((item, item.settings, new))
        if changes:
            self.undo_stack.push(
                SettingsCommand(
                    self, *changes[0], tr("Change shape"), mergeable=False, reveal=False,
                    others=changes[1:]))
        self._continue = (chosen.key, which)
        self.continue_button.show()
        self.show_tool("shape")
        self.statusBar().showMessage(
            tr("Drag the box over what should be in the picture, then continue to export."), 8000)

    def finish_export(self, accepted: bool) -> None:
        """Take the options back from the window, and start the exports if it said so."""
        window = self.export_window
        if window is None:
            return
        files, chosen = self._export_files(), window.destination
        long = self._too_long(files)
        files = [item for item in files if item not in long]
        quick = (
            chosen is not None and chosen.key == "same" and not self.one_video
            and window.quick_box.isChecked() and window.quick_box.isEnabled())
        plan, self._plan = self._plan, {}
        shaped, self._shaped = self._shaped, {}
        which = window.which
        window.release()
        self.export_window = None
        window.deleteLater()
        if accepted:
            self._export_this = which == "this" and len(self.items) > 1
            if chosen is not None:
                self.store.setValue(DESTINATION_KEY, chosen.key)
            changes = []
            for item in files:
                kept = plan[item].copy()
                if shaped.get(item):  # the shape was for this export, not for the file
                    kept.edit.aspect = item.settings.edit.aspect
                if kept != item.settings:
                    changes.append((item, item.settings, kept))
            if changes:
                self.merge_open = False
                self.undo_stack.push(
                    SettingsCommand(
                        self, *changes[0], tr("Export options"), mergeable=False, reveal=False,
                        others=changes[1:]))
            self.export_files(files, quick, plan)
        if self.current is not None:
            self._show_settings(self.current)

    def export_files(
            self, files: list[MediaItem], quick: bool = False,
            plan: Optional[dict[MediaItem, ClipSettings]] = None) -> None:
        """Put `files` in the export queue: as one video in that mode, else each on its own. With
        `quick` the ones that can be are copied. `plan` has their settings for this export, when
        they are not just the files' own."""
        plan = plan or {item: item.settings for item in files}
        if self.one_video and len(files) > 1:
            clips = [Clip(item.path, plan[item].copy(), item.info) for item in files]
            jobs = [
                Job(
                    files[0].path, plan[files[0]].copy(), self.output_dir, files[0].info,
                    clips=clips)
            ]
        else:
            jobs = [
                Job(
                    item.path, plan[item].copy(), self.output_dir, item.info, quick=quick
                    and not why_not(item.settings.edit, item.info, item.path)) for item in files
                if not item.error and not item.loading
            ]
        queued = self._queue_jobs(jobs)
        if queued:
            self.exports_button.show()
        if queued and not any(job.state.finished for job in queued):  # (one can fail at once)
            self.statusBar().showMessage(
                tr("Exporting {name}…", name=isolate(queued[0].source.name)) if len(queued) == 1
                else ntr(len(queued), "Exporting {n} file…", "Exporting {n} files…"), 4000)

    # ----- the exports

    def open_exports(self) -> None:
        window, button = self.exports_window, self.exports_button
        width = min(680, self.width() - 24)
        window.setFixedWidth(width)
        window.setFixedHeight(min(self.queue_panel.wanted_height(), self.height() - 80))
        corner = button.mapToGlobal(QPoint(button.width() - width, button.height() + 6))
        left = self.mapToGlobal(QPoint(12, 0)).x()
        window.move(max(corner.x(), left), corner.y())
        window.show()

    def _show_export_status(self) -> None:
        """The button in the top bar: what the exports are doing, in words."""
        jobs = list(self.queue.jobs)
        self.exports_button.setVisible(bool(jobs))
        if not jobs:
            self._batch = set()
            self.exports_window.hide()
            return
        running = [j for j in jobs if j.state in (JobState.RUNNING, JobState.PAUSED)]
        waiting = sum(j.state is JobState.QUEUED for j in jobs)
        busy = bool(running or waiting)
        if busy:
            # Only what is exported in one go is counted, not what was finished before it.
            if not any(j.id in self._batch and not j.state.finished for j in jobs):
                self._batch = set()
            self._batch |= {j.id for j in jobs if not j.state.finished}
        batch = [j for j in jobs if j.id in self._batch] or jobs
        failed = sum(j.state is JobState.FAILED for j in batch)
        over = sum(j.state.finished for j in batch)
        icon, name = "export", "status"
        if self.queue.paused and busy:
            text, icon = tr("Exporting is paused"), "pause"
        elif busy:
            remaining = [t for j in running if (t := j.remaining_seconds()) is not None]
            text = tr("Exporting") if len(batch) == 1 else tr(
                "Exporting {n} of {total}", n=min(over + 1, len(batch)), total=len(batch))
            if remaining and not waiting:
                text = join_parts([text, tr("{time} left", time=about(max(remaining)))])
            elif running:
                share = (over + sum(j.progress for j in running)) / len(batch)
                text = join_parts([text, f"{share:.0%}"])
        elif failed:
            text = ntr(failed, "{n} export failed", "{n} exports failed")
            icon, name = "warning", "statusBad"
        else:
            text, icon = tr("Exported"), "check"
        if self.exports_button.objectName() != name:
            self.exports_button.setObjectName(name)
            repolish(self.exports_button)
        self.exports_button.setText(text)
        if self.exports_button.property("iconName") != icon:
            self.exports_button.setProperty("iconName", icon)
            self.refresh_icons()

    # ----- Find anything

    def search_entries(self) -> list[Entry]:
        """Everything that can be found by its name. The second text holds other words people use,
        in English and Arabic."""
        editing = not self.at_home and self.current is not None

        def tool(key: str, widget: str = ""):

            def run() -> None:
                self.show_tool(key)
                if widget:
                    target = self.inspector
                    for name in widget.split("."):
                        target = getattr(target, name)
                    target.setFocus()
                    self.inspector.ensureWidgetVisible(target, 0, 80)

            run.tool = key
            return run

        def export(key: str):
            return lambda: self.open_export(key)

        entries = [
            Entry(tr("Add files"), "open import فتح استيراد", "add", self.choose_files),
            Entry(tr("Add folder"), "import directory مجلد", "folder", self.choose_folder),
            Entry(
                tr("Settings"), "options preferences خيارات تفضيلات", "settings",
                self.open_settings),
            Entry(
                tr("Dark or light"), "theme mode night سمة ليلي فاتح داكن", "moon",
                self.toggle_theme),
            Entry(
                tr("Language"), "arabic english العربية الإنجليزية", "chat",
                lambda: self.open_settings("general")),
            Entry(
                tr("Keyboard shortcuts"), "keys hotkeys مفاتيح", "keyboard",
                lambda: self.open_settings("keys")),
            Entry(tr("Report a problem…"), "bug help خطأ مساعدة", "warning", self.report_problem),
        ]
        if not editing:
            return entries
        app, entries = entries, [  # the tools first: the app's own settings are needed less
            Entry(
                tr("Shape"), "crop vertical square phone portrait قص عمودي مربع", "crop",
                tool("shape")),
            Entry(
                tr("Turn and mirror"), "rotate flip orientation تدوير عكس", "rotate_right",
                tool("shape", "rotate_right")),
            Entry(tr("Zoom"), "scale magnify تكبير", "search", tool("shape", "zoom_slider")),
            Entry(
                tr("Picture"), "color colour brightness contrast light saturation سطوع تباين "
                "لون ألوان", "palette", tool("picture")),
            Entry(
                tr("Looks"), "filter black white vintage فلتر أبيض أسود", "palette",
                tool("picture")),
            Entry(
                tr("Steady shaky video"), "stabilize shake تثبيت اهتزاز", "palette",
                tool("picture", "stabilize_box")),
            Entry(
                tr("Hide something"), "blur pixelate censor mosaic face تمويه إخفاء وجه", "hide",
                tool("picture", "hides.add_button")),
            Entry(tr("Fade the picture in or out"), "fades تلاشي", "film", tool("picture")),
            Entry(tr("Fade the sound in or out"), "fades تلاشي", "volume", tool("sound")),
            Entry(tr("Text"), "title words write كتابة عنوان نص", "text", tool("text")),
            Entry(tr("Logo"), "watermark image شعار علامة مائية", "photo", tool("text")),
            Entry(
                tr("Captions"), "subtitles srt speech transcribe ترجمة كلام", "captions",
                tool("captions")),
            Entry(
                tr("Volume"), "louder quieter sound صوت أعلى", "volume",
                tool("sound", "volume_slider")),
            Entry(
                tr("Record your voice"), "voiceover microphone narration تسجيل ميكروفون", "mic",
                tool("sound", "voices.record_button")),
            Entry(
                tr("Music"), "song background أغنية خلفية", "music", tool("sound",
                                                                          "music_choose")),
            Entry(
                tr("Noise reduction"), "hiss fan denoise ضوضاء", "volume",
                tool("sound", "noise_box")),
            Entry(tr("Remove the sound"), "mute silent كتم", "mute", tool("sound", "mute_box")),
            Entry(
                tr("Sound tracks and sync"), "audio delay out of step late مسار تأخير مزامنة",
                "volume", tool("sound", "tracks.shift_box")),
            Entry(
                tr("Speed"), "slow motion fast timelapse بطيء سريع سرعة", "speed", tool("speed")),
            Entry(
                tr("Play backwards"), "reverse rewind عكسي", "back", tool("speed", "reverse_box")),
            Entry(tr("Remove silences…"), "pauses quiet صمت", "silence", self.remove_silences),
            Entry(
                tr("Exact times…"), "trim start end وقت بداية نهاية", "mark_in", self.open_times),
            Entry(
                tr("Save this picture…"), "screenshot frame image لقطة صورة", "camera",
                self.save_frame_image),
            Entry(tr("Export"), "save render تصدير حفظ", "export", self.open_export),
            Entry(tr("For my phone"), "iphone android iOS هاتف جوال", "phone", export("phone")),
            Entry(
                tr("Get the sound (MP3)"), "audio extract mp3 استخراج الصوت", "music",
                export("sound")),
            Entry(tr("Make a GIF"), "animated صورة متحركة", "gif", export("gif")),
            Entry(
                tr("Make the file smaller"), "compress size mb discord whatsapp email ضغط حجم "
                "تصغير واتساب", "size", export("discord")),
            Entry(
                tr("Format and quality"), "h264 h265 hevc webm mov 4k 1080p fps resolution "
                "صيغة جودة دقة", "film", lambda: self.open_export("same")),
        ]
        if len(self.items) > 1:
            entries += [
                Entry(
                    tr("One video"), "join merge combine دمج جمع", "join",
                    lambda: self.set_one_video(True)),
                Entry(
                    tr("Separate files"), "split unjoin فصل", "film",
                    lambda: self.set_one_video(False)),
            ]
        # (a tool that is off for this file isn't offered)
        entries = [entry for entry in entries if self._tool_is_on(getattr(entry.run, "tool", ""))]
        return [*entries, *app]

    def _tool_is_on(self, tool: str) -> bool:
        """Whether `tool` can be opened now; what isn't the name of a tool always can."""
        return tool not in self.tool_buttons or self.tool_buttons[tool].isEnabled()

    def open_search(self) -> None:
        window = SearchWindow(self.search_entries(), self)
        button = self.search_button
        corner = button.mapToGlobal(QPoint((button.width() - window.width()) // 2, 0))
        left = self.mapToGlobal(QPoint(8, 0)).x()
        window.move(max(corner.x(), left), corner.y())
        chosen = window.chosen if window.exec() else None
        window.deleteLater()
        if chosen is not None:
            chosen.run()

    # ----- Settings

    def open_settings(self, page: str = "general") -> None:
        window = self.build_settings(page if isinstance(page, str) else "general")
        window.exec()
        window.deleteLater()

    def build_settings(self, page: str = "general") -> SettingsWindow:
        window = SettingsWindow(page, self)
        window.choice(
            "general", tr("Colors"), [
                ("system", tr("Same as Windows")), ("dark", tr("Dark")),
                ("light", trc("colors", "Light"))
            ], self.theme_choice, self.set_theme_choice)
        window.choice(
            "general", tr("Language"),
            [(i18n.SYSTEM, tr("Same as Windows")), *i18n.LANGUAGES.items()],
            i18n.saved_choice(self.store), self.set_language_choice)
        window.switch("general", self.show_projects_action)
        window.switch("general", self.updates_action)
        if autoupdate.program_folder() is not None:
            window.switch("general", self.auto_update_action)

        label = window.button(
            "video", tr("Where finished videos go"), tr("Change…"),
            lambda: self.choose_output_folder(window), " ")[2]
        self._folder_labels.append(label)
        window.finished.connect(lambda _result: self._folder_labels.remove(label))
        self._show_output_folder()
        if self.inspector.gpu_box.isEnabled():
            window.switch("video", self.gpu_action, self.inspector.gpu_label.text())
        window.switch("video", self.smooth_action)
        if not self.inspector.gpu_box.isEnabled():
            window.remark("video", self.inspector.gpu_label.text())

        window.note(
            "captions",
            tr(
                "To write captions, the app uses one of these. Each works on this PC and is "
                "downloaded once, when you first need it."))
        for key, model in MODELS.items():
            ready = is_downloaded(model, self.models_root)
            text = join_parts([model.display_label, isolate(model.size_text)])
            _, button, hint = window.button(
                "captions", text, tr("Delete"), lambda: None,
                tr("On this PC") if ready else tr("Not downloaded yet"))
            button.setVisible(ready)
            button.clicked.connect(
                lambda _=False, key=key, button=button, hint=hint: self._delete_model(
                    key, button, hint, window))
        window.finish()
        return window

    def _delete_model(self, key: str, button: QPushButton, hint: QLabel, parent: QWidget) -> None:
        model = MODELS[key]
        if not dialogs.question(parent, tr("Delete “{name}”?", name=model.display_label),
                                tr("It is downloaded again when you need it."), tr("Delete"),
                                danger=True):
            return
        try:
            delete_model(model, self.models_root)
        except OSError as exc:
            dialogs.tell(parent, tr("Couldn't delete it"), str(exc.strerror or exc))
            return
        button.hide()
        hint.setText(tr("Not downloaded yet"))

    def set_gpu_choice(self, on: bool) -> None:
        """The graphics card for exports: for the files that are open, and every one after."""
        self.store.setValue(GPU_KEY, on)
        for item in self.items:
            item.settings.edit.use_gpu = on
        if self.current is not None:
            self._show_settings(self.current)
        self._mark_dirty()

    # ----- the exact times

    def open_times(self) -> None:
        if self.current is None:
            return
        window = dialogs.Dialog(tr("Exact times"), self, width=440)
        window.body.addWidget(self.inspector.times)
        self.inspector.times.show()
        window.foot(tr("Done"), cancel="").clicked.connect(window.accept)
        window.exec()
        self.inspector.times.setParent(None)
        window.deleteLater()
