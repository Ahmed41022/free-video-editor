"""Exporting, joining, the output folder and saving a frame."""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QPoint, QTimer
from PySide6.QtGui import QCursor
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu, QMessageBox, QWidget

from ...core import ConversionError
from ...i18n import isolate, ntr, tr
from ...jobs import Job, JobState
from ...stills import IMAGE_EXTENSIONS, save_frame
from ...video import REVERSE_WARN_BYTES, format_memory
from ..queue_panel import show_in_folder


class ExportingMixin:
    """Export jobs, the output folder and saving a frame."""

    def choose_output_folder(
            self, parent: Optional[QWidget] = None, button: Optional[QWidget] = None) -> None:
        menu = QMenu(parent or self)
        menu.addAction(tr("Choose a folder…"), lambda: self._pick_output_folder(parent))
        reset = menu.addAction(
            tr("Next to each original file"), lambda: self._set_output_folder(None))
        reset.setEnabled(self.output_dir is not None)
        # Under the button that was pressed, by mouse or keyboard.
        button = button or (QApplication.focusWidget() if parent else self.inspector.change_button)
        menu.exec(
            button.mapToGlobal(QPoint(0, button.height())) if button is not None else QCursor.pos(
            ))

    def _pick_output_folder(self, parent: Optional[QWidget] = None) -> None:
        folder = QFileDialog.getExistingDirectory(
            parent or self.export_window or self, tr("Save exports to"),
            str(self.output_dir or ""))
        if folder:
            self._set_output_folder(Path(folder))

    def _set_output_folder(self, folder: Optional[Path]) -> None:
        self.output_dir = folder
        self._show_output_folder()
        self._save_preferences()

    def _show_output_folder(self) -> None:
        text = isolate(str(
            self.output_dir)) if self.output_dir else tr("Next to each original file")
        self.inspector.set_output_folder(text)
        for label in self._folder_labels:
            label.setText(text)
        if self.export_window is not None:
            self._show_plan()

    def _confirm_heavy(self, jobs: list[Job]) -> bool:
        """Ask whether to go ahead with exports that play something backwards and need a lot of
        memory."""
        if not self.confirm_heavy_exports:
            return True
        if len(jobs) == 1:
            text = tr(
                "Reversing {title} needs about {memory} of memory.", title=jobs[0].title,
                memory=format_memory(jobs[0].reverse_memory))
        else:
            lines = "\n".join(
                tr(
                    "{title}: about {memory}", title=job.title, memory=format_memory(
                        job.reverse_memory)) for job in jobs[:6])
            more = "\n" + tr("and {n} more", n=len(jobs) - 6) if len(jobs) > 6 else ""
            text = tr(
                "These exports play clips backwards, which needs a lot of memory:"
            ) + f"\n\n{lines}{more}"
        answer = QMessageBox.question(
            self, tr("This needs a lot of memory"), text + "\n\n" +
            tr("If your PC has less, the export can fail or make everything slow. Export anyway?"),
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        return answer == QMessageBox.StandardButton.Yes

    def _queue_jobs(self, jobs: list[Job]) -> list[Job]:
        """Add `jobs` to the export queue, after checking with the user about the ones that need
        a lot of memory. Returns the jobs that were queued."""
        heavy = [job for job in jobs if job.reverse_memory > REVERSE_WARN_BYTES]
        if heavy and not self._confirm_heavy(heavy):
            skipped = {job.id for job in heavy}
            jobs = [job for job in jobs if job.id not in skipped]
            self.statusBar().showMessage(
                tr("Left out the exports that need a lot of memory."), 6000)
        return [self.queue.add(job) for job in jobs]

    def _job_updated(self, job: Job) -> None:
        self.proxies.set_background(self.queue.paused or not self.queue.busy)
        self._show_export_status()
        if job.id in self._told:
            return
        if job.state is JobState.FAILED:
            self._told.add(job.id)
            self.messages.offer(
                tr("{name} couldn't be exported.", name=isolate(job.source.name)), tr("See why"),
                self.open_exports)
        elif job.state is JobState.DONE:
            # A moment later, when the queue knows whether that was the last one.
            QTimer.singleShot(200, self, self._say_done)

    def _say_done(self) -> None:
        """One message when everything is exported, not one for each file."""
        if self.closed or self.queue.busy:
            return
        done = [
            j for j in self.queue.jobs
            if j.state is JobState.DONE and j.output is not None and j.id not in self._told
        ]
        if not done:
            return
        self._told |= {j.id for j in done}
        output = done[-1].output
        text = tr("{name} is ready.", name=isolate(output.name)) if len(done) == 1 else ntr(
            len(done), "{n} file is ready.", "{n} files are ready.")
        self.messages.offer(text, tr("Show in folder"), lambda: show_in_folder(output))

    def save_frame_image(self) -> None:
        """Ask where, then save the frame at the playhead as a PNG or JPG: at the size the export
        has, with every edit applied (not the smaller picture the preview shows)."""
        item = self.current
        if item is None or item.info is None or not item.info.has_video:
            self.statusBar().showMessage(tr("Open a video to save a frame of it."), 4000)
            return
        at = self.player.position
        folder = self._saved_text("lastFrameDir") or str(self.output_dir or item.path.parent)
        name = f"{item.path.stem} (frame {at:.1f} s).png"
        path, _ = QFileDialog.getSaveFileName(
            self, tr("Save frame as image"), str(Path(folder) / name),
            tr("PNG image (*.png)") + ";;" + tr("JPEG image (*.jpg *.jpeg)"))
        if not path:
            return
        target = Path(path)
        if target.suffix.lower() not in IMAGE_EXTENSIONS:
            target = Path(f"{path}.png")
        self.store.setValue("lastFrameDir", str(target.parent))
        edit, info, source = item.settings.copy().edit, item.info, item.path
        self.statusBar().showMessage(tr("Saving the frame…"))

        def work() -> None:
            try:
                save_frame(self.ffmpeg, source, target, at, edit, info)
                self.signals.frameSaved.emit(str(target), "")
            except (ConversionError, OSError, subprocess.SubprocessError) as exc:
                self.signals.frameSaved.emit("", str(exc))
            self._remove_tmpdir_if_closed()

        threading.Thread(target=work, name="save-frame", daemon=True).start()

    def _on_frame_saved(self, path: str, error: str) -> None:
        if self.closed:
            return
        if path:
            self.statusBar().showMessage(
                tr("Saved the frame as {name}.", name=isolate(Path(path).name)), 8000)
        else:
            self.statusBar().showMessage(
                tr(
                    "Couldn't save the frame: {error}",
                    error=error.splitlines()[-1] if error else tr("unknown error")), 8000)
