"""The windows over the editor: Export, the list of exports, Find anything, Settings, and the small
ones."""

from __future__ import annotations

from typing import Optional

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QDialog, QMessageBox, QPushButton, QVBoxLayout, QWidget

from ... import autoupdate, destinations, i18n
from ...core import format_time
from ...destinations import BY_KEY, EXPORT_FIELDS
from ...i18n import isolate, join_parts, ntr, tr
from ...jobs import Clip, Job, JobState
from ...project import OUTPUT_AUDIO, OUTPUT_VIDEO, ClipSettings
from ...speech_models import MODELS, delete_model, is_downloaded
from ...timing import output_duration
from ...video import fit_summary, plan_geometry
from ...video.quick import why_not
from ..export_window import ExportWindow
from ..search import Entry, SearchWindow
from ..settings_window import SettingsWindow
from .commands import SettingsCommand
from .items import MediaItem

DESTINATION_KEY = "lastDestination"
GPU_KEY = "useGraphicsCard"


class WindowsMixin:
    """Opening the windows, and what is done with the answers."""

    def _init_windows(self) -> None:
        self.export_window: Optional[ExportWindow] = None
        self._plan: dict[MediaItem, ClipSettings] = {}  # the settings the Export window works on
        self._plan_key: Optional[str] = None

    # ----- Export

    def open_export(self, destination: str = "", which: str = "") -> None:
        """Ask where the video is going, and export it. Nothing of the files changes until Export
        is pressed."""
        if self.at_home or self.current is None or self.export_window is not None:
            return
        self.player.pause()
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
        if which not in counts or not counts[which]:
            which = "all" if len(selected) == len(self.items) > 1 else (
                "selected" if counts["selected"] else "this")
        window.set_which(counts, which, self._one_video_text() if self.one_video else "")
        window.set_own(list(self.user_presets))
        window.changed.connect(self._export_changed)
        window.presetChosen.connect(self._export_own)
        window.savePresetRequested.connect(self._save_own_destination)
        window.cropRequested.connect(self._export_crop)
        key = destination or next(
            (
                d.key
                for d in destinations.DESTINATIONS if d.key != "same" and destinations.matches(
                    d, self.current.settings) and destinations.suits(d, self.current.info)), "")
        if not key:
            plain = destinations.matches(BY_KEY["same"], self.current.settings)
            last = self._saved_text(DESTINATION_KEY, "phone")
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
                    destinations.suggests_shape(chosen, self.current.settings))
                window.shape_box.blockSignals(False)
                self._plan_key = chosen.key
            shape = window.shape_box.isChecked()
            for item in self.items:
                if destinations.suits(chosen, item.info):
                    self._plan[item] = destinations.apply(chosen, self._base_of(item), shape)
        self._show_plan()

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
        if chosen is not None and any(destinations.wants_other_shape(chosen, f.settings, f.info)
                                      for f in files):
            shape = tr("Make it {shape}", shape=isolate("{}:{}".format(*chosen.shape)))
        quick: Optional[str] = None
        if chosen is not None and chosen.key == "same" and not self.one_video:
            reasons = [why_not(f.settings.edit, f.info, f.path) for f in files if f.info]
            if len(files) == 1 or "" in reasons:
                quick = next((why for why in reasons if why), "")
        joined = self.one_video and len(self.items) > 1
        window.show_state(
            self._plan_text(
                files, quick is not None and window.quick_box.isChecked() and not quick), problem,
            tr("Export") if joined or len(files) == 1 else ntr(
                len(files), "Export {n} file", "Export {n} files"), not problem, shape, quick)

    def _export_problem(self, files: list[MediaItem]) -> str:
        if not files:
            return tr("There is no file to export.")
        for item in files:
            if item.loading:
                return tr(
                    "{name} is still loading; try again in a moment.",
                    name=isolate(item.path.name))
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
            text, bad = fit_summary(plan.edit, files[0].info) if files[0].info else ("", False)
            if bad:
                return text
        elif len(files) == 1 and not files[0].info.has_audio and not plan.edit.voices:
            return tr("This file has no sound.")
        return ""

    def _one_video_text(self) -> str:
        lengths = self.whole_lengths()
        count = ntr(len(self.items), "One video from {n} file", "One video from {n} files")
        return join_parts([count, format_time(sum(lengths))]) if lengths else count

    def _plan_text(self, files: list[MediaItem], quick: bool) -> str:
        """What comes out: how long, how big, how large."""
        good = [f for f in files if f.info is not None and not f.error]
        if not good:
            return ""
        plan, info = self._plan[good[0]], good[0].info
        joined = self.one_video and len(files) > 1
        if joined:
            length = sum(self.whole_lengths() or [0.0])
        else:
            length = sum(
                output_duration(self._plan[f].edit.segments(f.info.duration), plan.edit.speed)
                or 0.0 for f in good)
        parts = []
        if len(good) > 1 and not joined:
            parts.append(ntr(len(good), "{n} file", "{n} files"))
        parts.append(format_time(length))
        if quick:
            parts.append(tr("copied in a few seconds"))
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
        broken = len(files) - len(good)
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
        self.export_window.reject()
        changes = []
        for item in files:
            new = item.settings.copy()
            new.edit.aspect = chosen.shape
            if new != item.settings:
                changes.append((item, item.settings, new))
        if changes:
            self.undo_stack.push(
                SettingsCommand(
                    self, *changes[0], tr("Change shape"), mergeable=False, reveal=False,
                    others=changes[1:]))
        self.store.setValue(DESTINATION_KEY, chosen.key)
        self.show_tool("shape")

    def finish_export(self, accepted: bool) -> None:
        """Take the options back from the window, and start the exports if it said so."""
        window = self.export_window
        if window is None:
            return
        files, chosen = self._export_files(), window.destination
        quick = (
            chosen is not None and chosen.key == "same" and not self.one_video
            and window.quick_box.isChecked() and window.quick_box.isEnabled())
        plan, self._plan = self._plan, {}
        window.release()
        self.export_window = None
        window.deleteLater()
        if accepted:
            if chosen is not None:
                self.store.setValue(DESTINATION_KEY, chosen.key)
            changes = [
                (item, item.settings, plan[item]) for item in files if plan[item] != item.settings
            ]
            if changes:
                self.merge_open = False
                self.undo_stack.push(
                    SettingsCommand(
                        self, *changes[0], tr("Export options"), mergeable=False, reveal=False,
                        others=changes[1:]))
            self.export_files(files, quick)
        if self.current is not None:
            self._show_settings(self.current)

    def export_files(self, files: list[MediaItem], quick: bool = False) -> None:
        """Put `files` in the export queue: as one video in that mode, else each on its own."""
        if self.one_video and len(files) > 1:
            clips = [Clip(item.path, item.settings.copy(), item.info) for item in files]
            jobs = [
                Job(
                    files[0].path, files[0].settings.copy(), self.output_dir, files[0].info,
                    clips=clips)
            ]
        else:
            jobs = [
                Job(item.path, item.settings.copy(), self.output_dir, item.info, quick=quick)
                for item in files if not item.error and not item.loading
            ]
        queued = self._queue_jobs(jobs)
        if queued:
            self.exports_button.show()
            self.statusBar().showMessage(
                tr("Exporting {name}…", name=isolate(queued[0].source.name)) if len(queued) == 1
                else ntr(len(queued), "Exporting {n} file…", "Exporting {n} files…"), 4000)

    # ----- the exports

    def open_exports(self) -> None:
        window, button = self.exports_window, self.exports_button
        width = min(620, self.width() - 24)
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
            self.exports_window.hide()
            return
        running = [j for j in jobs if j.state in (JobState.RUNNING, JobState.PAUSED)]
        waiting = sum(j.state is JobState.QUEUED for j in jobs)
        failed = sum(j.state is JobState.FAILED for j in jobs)
        over = sum(j.state.finished for j in jobs)
        icon = "export"
        if self.queue.paused and (running or waiting):
            text, icon = tr("Exporting is paused"), "pause"
        elif running or waiting:
            remaining = [t for j in running if (t := j.remaining_seconds()) is not None]
            text = tr("Exporting") if len(jobs) == 1 else tr(
                "Exporting {n} of {total}", n=min(over + 1, len(jobs)), total=len(jobs))
            if remaining and not waiting:
                text = join_parts([text, tr("{time} left", time=format_time(max(remaining)))])
            elif running:
                share = (over + sum(j.progress for j in running)) / len(jobs)
                text = join_parts([text, f"{share:.0%}"])
        elif failed:
            text, icon = ntr(failed, "{n} export failed", "{n} exports failed"), "warning"
        else:
            text, icon = tr("Exported"), "check"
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
                tr("Keyboard shortcuts"), "keys hotkeys مفاتيح", "settings",
                lambda: self.open_settings("keys")),
            Entry(tr("Report a problem…"), "bug help خطأ مساعدة", "warning", self.report_problem),
        ]
        if not editing:
            return entries
        entries += [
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
            Entry(tr("Fades"), "fade in out تلاشي", "film", tool("picture")),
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
        return entries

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
            "general", tr("Colors"),
            [("system", tr("Same as Windows")), ("dark", tr("Dark")),
             ("light", tr("Light"))], self.theme_choice, self.set_theme_choice)
        window.choice(
            "general", tr("Language"),
            [(i18n.SYSTEM, tr("Same as Windows")), *i18n.LANGUAGES.items()],
            i18n.saved_choice(self.store), self.set_language_choice)
        window.switch("general", self.show_projects_action)
        window.switch("general", self.updates_action)
        if autoupdate.program_folder() is not None:
            window.switch("general", self.auto_update_action)

        label, _ = window.button(
            "exports", "", tr("Change…"), lambda: self.choose_output_folder(window),
            tr("Where your finished videos go"))
        self._folder_labels.append(label)
        window.finished.connect(lambda _result: self._folder_labels.remove(label))
        self._show_output_folder()
        window.switch("exports", self.gpu_action, self.inspector.gpu_label.text())

        window.switch("previews", self.smooth_action)

        for key, model in MODELS.items():
            ready = is_downloaded(model, self.models_root)
            text = f"{model.display_label} ({isolate(model.size_text)})"
            name, button = window.button(
                "captions", text,
                tr("Delete") if ready else tr("Not on this PC"), lambda: None)
            button.setEnabled(ready)
            button.clicked.connect(
                lambda _=False, key=key, button=button: self._delete_model(key, button, window))
        window.note(
            "captions",
            tr(
                "These listen to the speech and write it down, on this PC. One is downloaded "
                "the first time you need it, and again if you delete it."))
        window.finish()
        return window

    def _delete_model(self, key: str, button: QPushButton, parent: QWidget) -> None:
        model = MODELS[key]
        answer = QMessageBox.question(
            parent, tr("Delete"),
            tr(
                "Delete “{model}” from this PC? It is downloaded again when you need it.",
                model=model.display_label))
        if answer != QMessageBox.StandardButton.Yes:
            return
        try:
            delete_model(model, self.models_root)
        except OSError as exc:
            QMessageBox.warning(
                parent, tr("Delete"),
                tr("Couldn't delete it: {reason}", reason=exc.strerror or exc))
            return
        button.setEnabled(False)
        button.setText(tr("Not on this PC"))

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
        window = QDialog(self)
        window.setWindowTitle(tr("Exact times"))
        window.setMinimumWidth(420)
        column = QVBoxLayout(window)
        column.addWidget(self.inspector.times)
        self.inspector.times.show()
        done = QPushButton(tr("Done"))
        done.setObjectName("primary")
        done.clicked.connect(window.accept)
        column.addWidget(done, 0, Qt.AlignmentFlag.AlignRight)
        window.exec()
        self.inspector.times.setParent(None)
        window.deleteLater()
