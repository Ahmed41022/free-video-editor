"""Recording your voice over the video, and hearing the recordings while it plays."""

from __future__ import annotations

import logging
import time
from pathlib import Path
from typing import Optional

from PySide6.QtCore import Qt, QTimer, QUrl
from PySide6.QtMultimedia import (
    QAudioInput, QAudioOutput, QMediaCaptureSession, QMediaDevices, QMediaFormat, QMediaPlayer,
    QMediaRecorder,
)

from ...core import format_time
from ...i18n import tr
from ...sound import VoiceClip
from .commands import SettingsCommand
from .items import MediaItem

log = logging.getLogger(__name__)

SHORTEST = 0.3  # seconds: a shorter recording was a slip
OUT_OF_STEP = 0.25  # seconds a recording may be off before it is put right


class VoiceMixin:
    """The microphone and the recordings."""

    def _init_voice(self) -> None:
        self.recorder: Optional[QMediaRecorder] = None
        self._capture: Optional[QMediaCaptureSession] = None
        self._recording_at = 0.0
        self._recording_for: Optional[MediaItem] = None
        self._voice_players: dict[str, QMediaPlayer] = {}
        self._close_after_recording = False
        self._count = 0
        self._countdown = QTimer(self, interval=800, timeout=self._count_down)

    # ----- recording

    def _show_microphones(self) -> None:
        box = self.inspector.voices.device_box
        devices = QMediaDevices.audioInputs()
        names = [device.description() for device in devices]
        shown = [box.itemData(i, Qt.ItemDataRole.ToolTipRole) for i in range(box.count())]
        if shown != names:
            chosen = box.currentData(Qt.ItemDataRole.ToolTipRole)
            box.clear()
            for device in devices:
                name = device.description()
                box.addItem(name, device)
                box.setItemData(box.count() - 1, name, Qt.ItemDataRole.ToolTipRole)
            default = chosen or QMediaDevices.defaultAudioInput().description()
            box.setCurrentIndex(max(box.findData(default, Qt.ItemDataRole.ToolTipRole), 0))
        box.setVisible(len(devices) > 1)
        self.inspector.voices.set_recording(
            self.recorder is not None, "" if devices else
            tr("No microphone found. Plug one in, or allow it in Windows' privacy settings."))
        self.inspector.voices.record_button.setEnabled(bool(devices) or self.recorder is not None)

    def _recording_shown(self, on: bool, text: str) -> None:
        """Say on the picture that it records, and keep the cuts as they are meanwhile."""
        self.view.set_note(text if on else "")
        self.edit_row.setEnabled(not on and not self.whole)
        # Moving the playhead or cutting would put the recording in another place.
        for widget in (self.timeline, self.back_button, self.forward_button):
            widget.setEnabled(not on)
        self.undo_action.setEnabled(not on and self.undo_stack.canUndo())
        self.redo_action.setEnabled(not on and self.undo_stack.canRedo())
        self._sync_undo()

    @property
    def recording(self) -> bool:
        """Whether the microphone is open, or about to be."""
        return self.recorder is not None or self._countdown.isActive()

    def _recordings_folder(self) -> Path:
        """Kept with the saved work, because the work needs them."""
        return self.projects.folder / "recordings"

    def _voice_time(self) -> Optional[float]:
        """Where the playhead is on the video the recordings are heard over."""
        if self.whole:
            return self.player.position
        return self._overlay_time(self.current) if self.current is not None else None

    def _show_recording_state(self) -> None:
        """What the Record button can do now."""
        if self.recorder is None and not self._countdown.isActive():
            waiting = self.whole and self._whole_file is None
            self.inspector.voices.set_recording(
                False,
                tr("Putting the preview together…") if waiting else "")

    def toggle_recording(self) -> None:
        if self._countdown.isActive():
            self._countdown.stop()
            self._show_recording_state()
        elif self.recorder is not None:
            self.stop_recording()
        else:
            self.start_recording()

    def start_recording(self) -> None:
        """Record from the microphone while the video plays from the playhead, without its sound
        (which the microphone would hear too)."""
        item = self.current
        if item is None or item.info is None:
            return
        if self.one_video and len(self.items) > 1 and (not self.whole or self._whole_file is None):
            self.show_whole(True)
            # It starts by itself once the whole video can be played.
            self.record_when_ready = self.whole
            self._show_recording_state()
            return
        at = self._voice_time()
        if at is None or self.player.source is None:
            self.statusBar().showMessage(
                tr("Put the playhead where your voice should start."), 4000)
            return
        self.player.pause()
        self._recording_at, self._recording_for = at, item
        self._count = 3
        self._countdown.start()
        self.inspector.voices.set_recording(True, tr("Starting in {n}…", n=self._count))

    def _count_down(self) -> None:
        self._count -= 1
        if self._count > 0:
            self.inspector.voices.set_recording(True, tr("Starting in {n}…", n=self._count))
            return
        self._countdown.stop()
        self._open_microphone()

    def _open_microphone(self) -> None:
        device = self.inspector.voices.device_box.currentData()
        folder = self._recordings_folder()
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            self.statusBar().showMessage(
                tr("Couldn't record: {reason}", reason=exc.strerror or exc), 6000)
            return
        target = folder / f"voice-{time.strftime('%Y%m%d-%H%M%S')}.m4a"
        self._capture = QMediaCaptureSession(self)
        microphone = QAudioInput(self._capture)
        if device is not None:
            microphone.setDevice(device)
        self._capture.setAudioInput(microphone)
        recorder = self.recorder = QMediaRecorder(self._capture)
        self._capture.setRecorder(recorder)
        media = QMediaFormat(QMediaFormat.FileFormat.Mpeg4Audio)
        media.setAudioCodec(QMediaFormat.AudioCodec.AAC)
        recorder.setMediaFormat(media)
        recorder.setQuality(QMediaRecorder.Quality.HighQuality)
        recorder.setOutputLocation(QUrl.fromLocalFile(str(target)))
        recorder.errorOccurred.connect(lambda _error, text: self._recording_failed(text))
        recorder.recorderStateChanged.connect(self._recorder_changed)
        recorder.durationChanged.connect(self._show_recording_time)
        self.inspector.voices.set_recording(True, tr("Starting…"))
        recorder.record()

    def _recorder_changed(self, state) -> None:
        recorder = self.recorder
        if recorder is None:
            return
        if state == QMediaRecorder.RecorderState.RecordingState:
            self.player.set_muted(True)
            if not self.player.playing:
                self.player.toggle()
            return
        if state == QMediaRecorder.RecorderState.StoppedState:
            self._recording_done(
                Path(recorder.actualLocation().toLocalFile()),
                recorder.duration() / 1000)

    def _show_recording_time(self, ms: int) -> None:
        if self.recorder is not None:
            self.inspector.voices.set_recording(
                True, tr("Recording… {time}", time=format_time(ms / 1000)))

    def stop_recording(self) -> None:
        self._countdown.stop()
        if self.recorder is not None:
            self.player.pause()
            self.recorder.stop()

    def _let_go_of_microphone(self) -> None:
        recorder, capture = self.recorder, self._capture
        self.recorder = self._capture = None
        if recorder is not None:
            recorder.deleteLater()
        if capture is not None:
            capture.deleteLater()
        self.player.pause()
        self.player.set_muted(self.mute_button.isChecked())
        self._show_microphones()

    def _recording_failed(self, text: str) -> None:
        if self.recorder is None:
            return
        log.info("Recording didn't work: %s", text)
        self._let_go_of_microphone()
        self.statusBar().showMessage(tr("Couldn't record: {reason}", reason=text), 8000)

    def _recording_done(self, path: Path, length: float) -> None:
        item, at = self._recording_for, self._recording_at
        self._let_go_of_microphone()
        if item in self.items:
            self.add_recording(path, at, length, item)
        if self._close_after_recording:
            self.close()

    def add_recording(
            self, path: Path, at: float, length: float, item: Optional[MediaItem] = None) -> None:
        """Keep a recording with the file it was made for, whichever is shown now."""
        item = item or self.current
        if length < SHORTEST or not path.is_file():
            self.statusBar().showMessage(tr("Nothing was recorded."), 4000)
            return
        changes = []
        for other in self.items if self.one_video else [item]:  # (one video: for the whole of it)
            new = other.settings.copy()
            new.edit.voices.append(VoiceClip(str(path), round(max(at, 0.0), 2)))
            changes.append((other, other.settings, new))
        self.merge_open = False
        self.undo_stack.push(
            SettingsCommand(
                self, *changes[0], tr("Record your voice"), mergeable=False, reveal=False,
                others=changes[1:]))
        self.statusBar().showMessage(
            tr("Recorded {time}. Play the video to hear it.", time=format_time(length)), 6000)

    # ----- hearing them

    def _voices_now(self) -> list[VoiceClip]:
        if self.whole:
            return []  # the joined copy has them already
        if self.current is None or self.one_video and len(self.items) > 1:
            return []
        return self.current.settings.edit.voices

    def _play_voices(self) -> None:
        """Keep the recordings in step with the video (called while it plays, and when it
        stops)."""
        clips = self._voices_now()
        playing = self.player.playing and self.recorder is None
        now = self._voice_time() if clips and playing else None
        wanted = {clip.file: clip for clip in clips}
        for file in [f for f in self._voice_players if f not in wanted]:
            self._voice_players.pop(file).deleteLater()
        for file, clip in wanted.items():
            player = self._voice_players.get(file)
            if player is None:
                if not Path(file).is_file():
                    continue
                player = self._voice_players[file] = QMediaPlayer(self)
                player.setAudioOutput(QAudioOutput(player))
                player.setSource(QUrl.fromLocalFile(file))
            inside = now is not None and now >= clip.at and (
                player.duration() <= 0 or now - clip.at < player.duration() / 1000)
            output = player.audioOutput()
            output.setVolume(min(10**(clip.volume / 20), 1.0))
            output.setMuted(self.mute_button.isChecked())
            running = player.playbackState() == QMediaPlayer.PlaybackState.PlayingState
            if not inside:
                if running:
                    player.pause()
                continue
            at = now - clip.at
            if abs(player.position() / 1000 - at) > OUT_OF_STEP:
                player.setPosition(round(at * 1000))
            if not running:
                player.play()

    def _drop_voice_players(self) -> None:
        for player in self._voice_players.values():
            player.setSource(QUrl())
            player.deleteLater()
        self._voice_players.clear()
