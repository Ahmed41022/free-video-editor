"""Dropped files, other copies of the app, closing."""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from PySide6.QtCore import QTimer
from PySide6.QtWidgets import QApplication

from ...i18n import tr
from .. import dialogs


class LifecycleMixin:
    """Dropped files, other copies of the app, and closing."""

    def watch_for_other_copies(self, instance) -> None:
        """Take the files that another start of the app hands over (see single_instance.py)."""
        self.instance = instance
        instance.pathsReceived.connect(self.open_forwarded)

    def open_forwarded(self, paths: list) -> None:
        """Another copy of the app was started (for example "Open with" on some files): add its
        files and come to the front."""
        if self.closed:
            return
        if self.isMinimized():
            self.showNormal()
        self.raise_()
        self.activateWindow()
        if paths:
            self.add_paths([Path(p) for p in paths])

    def dragEnterEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            if self.home is not None:
                self.home.set_drop_target(True, self._job_under(event))

    def dragMoveEvent(self, event) -> None:
        if event.mimeData().hasUrls():
            event.acceptProposedAction()
            if self.home is not None:
                self.home.set_drop_target(True, self._job_under(event))

    def _job_under(self, event) -> str:
        """The job on the start page that files are dragged over, or ""."""
        if not self.at_home or self.home is None:
            return ""
        return self.home.job_at(self.mapToGlobal(event.position().toPoint()))

    def dragLeaveEvent(self, event) -> None:
        if self.home is not None:
            self.home.set_drop_target(False)
        super().dragLeaveEvent(event)

    def dropEvent(self, event) -> None:
        job = self._job_under(event)
        if self.home is not None:
            self.home.set_drop_target(False)
        paths = [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]
        if paths:
            event.acceptProposedAction()
            if any(path.is_dir() for path in paths):
                # The questions about folders wait until the drop is over: the program the files
                # come from stands still until then.
                QTimer.singleShot(0, self, lambda: self._add_dropped(paths, job))
            else:
                self.add_for_job(job, lambda: self.add_paths(paths))

    def _add_dropped(self, paths: list[Path], job: str = "") -> None:
        folders = [path for path in paths if path.is_dir()]
        if self.closed:
            return
        if folders:
            files = [path for path in paths if path not in folders]
            self.add_for_job(job, lambda: self.add_folders(folders, files))
        else:  # gone since they were dropped
            self.add_for_job(job, lambda: self.add_paths(paths))

    def closeEvent(self, event) -> None:
        if self.recorder is not None and not self._restarting:
            self._close_after_recording = True  # keep what was said, then close
            self.stop_recording()
            event.ignore()
            return
        if self.queue.busy and not self._restarting:
            if not dialogs.question(self, tr("Stop the exports?"),
                                    tr("Some exports haven't finished."), tr("Stop them"),
                                    danger=True):
                event.ignore()
                return
        if not self._restarting and not self._finish_work():
            event.ignore()  # no clear decision about the work: the app stays open
            return
        self._save_preferences()
        if self.recorder is not None:
            self._let_go_of_microphone()
        self.stop_whole()
        self._drop_voice_players()
        self._install_on_close()
        QApplication.instance().removeEventFilter(self)
        self.queue.shutdown()
        self.model_downloads.stop()
        self.player.load(None)  # lets go of the preview copy's file
        self.closed = True
        if self.instance is not None:
            self.instance.close(
            )  # free the name at once, so a restart's new copy doesn't hand its files to this one
        self.loader.shutdown(wait=False, cancel_futures=True)
        self.procs.kill_all(
        )  # the ffmpeg runs reading files would otherwise keep going for a long time
        self.proxies.shutdown()
        self._remove_tmpdir()
        event.accept()

    def _remove_tmpdir(self) -> None:
        """Remove the temp folder. The player lets go of a preview copy a moment after it is told
        to, and Windows won't delete a file that is still open, so keep trying briefly."""
        for _ in range(40):
            shutil.rmtree(self.tmpdir, ignore_errors=True)
            if not self.tmpdir.exists():
                return
            QApplication.processEvents()
            time.sleep(0.05)

    def _remove_tmpdir_if_closed(self) -> None:
        """A background job still running when the window closed may have made its folder again."""
        if self.closed:
            shutil.rmtree(self.tmpdir, ignore_errors=True)
