"""The list of exports: what is waiting, running, done or failed."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QEvent, QObject, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPainter
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QPushButton, QScrollArea,
    QSizePolicy, QToolButton, QVBoxLayout, QWidget,
)

from .. import APP_NAME, diagnostics, i18n
from ..core import format_time
from ..gpu import CPU_FALLBACK_NOTE
from ..i18n import N_, isolate, join_parts, tr
from ..jobs import Job, JobQueue, JobState
from . import icons, theme
from .dialogs import Dialog
from .parts import repolish

ROW_HEIGHT, HEAD_HEIGHT = 64, 52


class QueueBridge(QObject):
    """Carries JobQueue updates from its worker thread to the UI thread."""
    jobUpdated = Signal(object)


def about(seconds: float) -> str:
    """A time that is a guess: without tenths, and in words when it is nearly over."""
    return tr("a few seconds") if seconds < 5 else format_time(round(seconds)).rsplit(".", 1)[0]


def status_text(job: Job) -> str:
    if job.state is JobState.RUNNING:
        remaining = job.remaining_seconds()
        parts = [f"{job.progress:.0%}"]
        if remaining is not None:
            parts.append(tr("{time} left", time=about(remaining)))
        if tr(CPU_FALLBACK_NOTE) in job.note:
            parts.append(tr("the graphics card failed, trying the CPU"))
        return join_parts(parts)
    if job.state is JobState.PAUSED:
        return join_parts([job.state.label, f"{job.progress:.0%}"])
    if job.state is JobState.FAILED:
        return reason(job)
    if job.state is JobState.QUEUED:
        return tr("Waiting")
    if job.state is JobState.DONE and job.output:
        name, folder = isolate(job.output.name), job.output.parent.name
        saved = tr("Saved as {name} in {folder}", name=name,
                   folder=isolate(folder)) if folder else tr("Saved as {name}", name=name)
        return join_parts([saved, *([job.note] if job.note else [])])
    return job.state.label


def reason(job: Job) -> str:
    """Why an export failed, in words that help. (Details has the rest.)"""
    missing = next(
        (clip for clip in [job.source, *(c.path for c in job.clips)] if not clip.is_file()), None)
    if missing is not None:
        return tr(
            "{name} isn't where it was. Put it back, then press Try again.",
            name=isolate(missing.name))
    if job.output_dir is not None and not job.output_dir.is_dir():
        return tr("The folder it is saved in isn't there. Choose another one, then try again.")
    text = job.error.lower()
    for signs, words in REASONS:
        if any(sign in text for sign in signs):
            return tr(words)
    lines = [line for line in job.error.strip().splitlines() if line.strip()]
    if not lines:
        return tr("It didn't work, and the reason isn't known.")
    start = tr("Unexpected error: {error}", error="")
    return lines[-1].removeprefix(start).strip()


# What ffmpeg or Windows say when something common is wrong, and what to tell the user.
REASONS = (
    (
        ("no space left", "disk is full", "disk full", "errno 28", "winerror 112"),
        N_("The disk is full. Make room, then press Try again.")), (
            ("permission denied", "access is denied", "errno 13", "winerror 5"),
            N_("Windows doesn't let the app write there. Choose another folder in Settings.")), (
                ("no such file or directory", "errno 2]", "winerror 2]", "winerror 3]"),
                N_("A file this video needs is missing. Details says which.")))


def details_box(job: Job, parent: Optional[QWidget] = None) -> Dialog:
    """A window with what went wrong with a failed export and where the log is (not shown yet)."""
    window = Dialog(
        tr("{name} wasn't exported", name=isolate(job.title)), parent, reason(job), 560, APP_NAME)
    text = QPlainTextEdit(
        f"{job.error.strip() or tr('No further details.')}\n\n" + tr(
            "The log file, which has the full ffmpeg command and output, is here:\n{path}",
            path=diagnostics.log_path()))
    text.setReadOnly(True)
    text.setMinimumHeight(160)
    text.setAccessibleName(tr("Details"))
    window.body.addWidget(text, 1)
    window.details = text
    folder = window.log_button = QPushButton(tr("Open the log folder"))
    folder.setMinimumHeight(36)
    folder.setAutoDefault(False)
    folder.clicked.connect(
        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(diagnostics.log_path().parent))))
    window.foot(tr("Close"), cancel="").clicked.connect(window.accept)
    window.foot_row.insertWidget(window.foot_row.count() - 1, folder)
    return window


def show_in_folder(path: Path) -> None:
    """Open the folder `path` is in, with the file chosen where that is possible."""
    if sys.platform == "win32" and path.exists():
        subprocess.Popen(f'explorer /select,"{path}"')
    else:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path.parent)))


class Elided(QLabel):
    """A line that is shortened with dots when it doesn't fit: in the middle, so that the start
    of a file's name and its ending both stay, or at the end."""

    def __init__(self, name: str = "", middle: bool = False, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName(name)
        mode = Qt.TextElideMode
        self._mode = mode.ElideMiddle if middle else mode.ElideRight
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        words = self.fontMetrics().elidedText(self.text(), self._mode, self.width())
        painter.drawText(self.rect(), self.alignment() | Qt.AlignmentFlag.AlignVCenter, words)


# What a row starts with: its picture and the color of it.
SIGNS = {
    JobState.QUEUED: ("minus", "faint"),
    JobState.RUNNING: ("export", "accent"),
    JobState.PAUSED: ("pause", "muted"),
    JobState.DONE: ("check", "success"),
    JobState.FAILED: ("warning", "danger"),
    JobState.CANCELLED: ("close", "faint")
}


class JobRow(QFrame):
    """One export: what it is and how it goes, on two lines, and what can be done with it."""
    cancelRequested = Signal(int)
    detailsRequested = Signal(int)
    pauseRequested = Signal()
    retryRequested = Signal(int)

    def __init__(self, job: Job, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.job_id = job.id
        self.setObjectName("jobRow")
        self.setFixedHeight(ROW_HEIGHT)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(16, 0, 16, 0)
        layout.setSpacing(12)
        self.sign = QLabel()
        self.sign.setFixedSize(20, 20)
        layout.addWidget(self.sign)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = Elided("cardTitle", middle=True)
        self.title.setText(isolate(job.title))
        self.title.setToolTip(join_parts([job.title, job.summary]))
        self.status = Elided("muted")
        text.addStretch(1)
        for label in (self.title, self.status):
            if i18n.is_rtl():
                # A title that starts with Latin letters and a status in Arabic must line up on
                # the same edge.
                label.setAlignment(
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                    | Qt.AlignmentFlag.AlignVCenter)
            text.addWidget(label)
        text.addStretch(1)
        layout.addLayout(text, 1)
        self.details_button = QPushButton(tr("Details"))
        self.details_button.setToolTip(tr("See what went wrong and where the log is"))
        self.details_button.clicked.connect(lambda: self.detailsRequested.emit(self.job_id))
        self.retry_button = QPushButton(tr("Try again"))
        self.retry_button.clicked.connect(lambda: self.retryRequested.emit(self.job_id))
        self.open_button = QPushButton(tr("Show in folder"))
        self.open_button.clicked.connect(self._open)
        self.pause_button = QToolButton()
        self.pause_button.clicked.connect(self.pauseRequested)
        self.cancel_button = QToolButton()
        self.cancel_button.setProperty("iconName", "close")
        self.cancel_button.setIcon(icons.icon("close"))
        self.cancel_button.setToolTip(tr("Cancel"))
        self.cancel_button.clicked.connect(lambda: self.cancelRequested.emit(self.job_id))
        actions = QHBoxLayout()
        actions.setSpacing(6)
        for button in (self.retry_button, self.details_button, self.open_button, self.pause_button,
                       self.cancel_button):
            actions.addWidget(button)
        layout.addLayout(actions)
        # How far it is: a thin line along the bottom, only while there is something to wait for.
        self.bar = QProgressBar(self)
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setObjectName("thin")
        self.output: Optional[Path] = None
        self.update_job(job)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.bar.setGeometry(16, self.height() - 4, self.width() - 32, 3)

    def update_job(self, job: Job) -> None:
        self.bar.setValue(int(job.progress * 1000))
        self.bar.setVisible(job.state in (JobState.RUNNING, JobState.PAUSED))
        self.state = job.state
        self._draw_sign()
        self.status.setText(status_text(job))
        kind = "error" if job.state is JobState.FAILED else "muted"
        if self.status.objectName() != kind:
            self.status.setObjectName(kind)
            repolish(self.status)
        self.status.setToolTip(job.error if job.state is JobState.FAILED else self.status.text())
        self.output = job.output
        self.details_button.setVisible(job.state is JobState.FAILED)
        self.retry_button.setVisible(job.state is JobState.FAILED)
        self.open_button.setVisible(job.state is JobState.DONE)
        self.cancel_button.setVisible(not job.state.finished)
        paused = job.state is JobState.PAUSED
        self.pause_button.setVisible(paused or job.state is JobState.RUNNING)
        icon = "play" if paused else "pause"
        if self.pause_button.property("iconName") != icon:
            self.pause_button.setProperty("iconName", icon)  # (a change of theme draws it again)
            self.pause_button.setIcon(icons.icon(icon))
            self.pause_button.setToolTip(
                tr("Resume the whole queue") if paused else tr("Pause the whole queue"))

    def _draw_sign(self) -> None:
        name, tone = SIGNS[self.state]
        self.sign.setPixmap(
            icons.icon(name,
                       theme.colors()[tone]).pixmap(QSize(20, 20), self.devicePixelRatioF()))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.StyleChange and hasattr(self, "state"):
            self._draw_sign()  # another theme

    def _open(self) -> None:
        if self.output:
            show_in_folder(self.output)


class QueuePanel(QFrame):

    def __init__(self, queue: JobQueue, bridge: QueueBridge, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.queue = queue
        self.rows: dict[int, JobRow] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        head = QWidget()
        head.setFixedHeight(HEAD_HEIGHT)
        header = QHBoxLayout(head)
        header.setContentsMargins(16, 0, 16, 0)
        header.setSpacing(8)
        title = QLabel(tr("Exports"))
        title.setObjectName("panelTitle")
        self.summary = QLabel(tr("Nothing is exporting."))
        self.summary.setObjectName("muted")
        header.addWidget(title)
        header.addWidget(self.summary, 1)
        clear = self.clear_button = QPushButton(tr("Clear finished"))
        clear.clicked.connect(self.clear_finished)
        self.pause_button = QPushButton(tr("Pause"))
        self.pause_button.setToolTip(
            tr(
                "Stop exporting for now, so the PC is free for something else. It carries on "
                "from the same point, as long as the app stays open."))
        self.pause_button.setEnabled(False)
        self.pause_button.clicked.connect(self.toggle_pause)
        cancel_all = self.cancel_button = QPushButton(tr("Cancel all"))
        cancel_all.clicked.connect(self.queue.cancel_all)
        self.retry_button = QPushButton()
        self.retry_button.clicked.connect(self._retry_all)
        self.retry_button.hide()
        header.addWidget(self.retry_button)
        header.addWidget(self.pause_button)
        header.addWidget(clear)
        header.addWidget(cancel_all)
        layout.addWidget(head)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        holder = QWidget()
        self.list_layout = QVBoxLayout(holder)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(0)
        self.list_layout.addStretch(1)
        scroll.setWidget(holder)
        layout.addWidget(scroll, 1)
        bridge.jobUpdated.connect(self.on_job_updated)

    def on_job_updated(self, job: Job) -> None:
        if not any(known.id == job.id for known in list(self.queue.jobs)):
            # An update that was still on its way when "Clear finished" removed the job: don't
            # bring its row back (nothing could clear it again).
            stale = self.rows.pop(job.id, None)
            if stale is not None:
                stale.deleteLater()
            self._update_summary()
            return
        row = self.rows.get(job.id)
        if row is None:
            row = JobRow(job)
            row.cancelRequested.connect(self.queue.cancel)
            row.detailsRequested.connect(self.show_details)
            row.pauseRequested.connect(self.toggle_pause)
            row.retryRequested.connect(self.retry)
            self.rows[job.id] = row
            self.list_layout.insertWidget(self.list_layout.count() - 1, row)
        row.update_job(job)
        self._update_summary()

    def wanted_height(self) -> int:
        """High enough for what is in the list, up to seven rows."""
        return HEAD_HEIGHT + ROW_HEIGHT * min(max(len(self.rows), 1), 7) + 10

    def toggle_pause(self) -> None:
        if self.queue.paused:
            self.queue.resume()
        else:
            self.queue.pause()

    def _retry_all(self) -> None:
        self.retry()

    def retry(self, job_id: Optional[int] = None) -> None:
        """Export again what failed: one job, or all of them."""
        for job in list(self.queue.jobs):
            if job.state is JobState.FAILED and job_id in (None, job.id):
                again = Job(
                    job.source, job.settings.copy(), job.output_dir, job.info, quick=job.quick,
                    clips=list(job.clips))
                self.queue.remove(job.id)
                row = self.rows.pop(job.id, None)
                if row is not None:
                    row.deleteLater()
                self.queue.add(again)
        self._update_summary()

    def show_details(self, job_id: int) -> None:
        job = next((j for j in self.queue.jobs if j.id == job_id), None)
        if job is not None:
            window = details_box(job, self)
            window.exec()
            window.deleteLater()

    def clear_finished(self) -> None:
        for job in self.queue.clear_finished():
            row = self.rows.pop(job.id, None)
            if row is not None:
                row.deleteLater()
        self._update_summary()

    def _update_summary(self) -> None:
        jobs = self.queue.jobs
        failures = sum(j.state is JobState.FAILED for j in jobs)
        self.retry_button.setVisible(failures > 1)
        self.retry_button.setText(tr("Try the {n} failed again", n=failures))
        paused = self.queue.paused
        self.pause_button.setText(tr("Resume") if paused else tr("Pause"))
        self.pause_button.setEnabled(self.queue.busy)
        # Only what there is something to do for.
        self.pause_button.setVisible(self.queue.busy)
        self.cancel_button.setVisible(self.queue.busy)
        self.clear_button.setVisible(any(j.state.finished for j in jobs))
        if not jobs:
            self.summary.setText(tr("Nothing is exporting."))
            return
        waiting = sum(j.state is JobState.QUEUED for j in jobs)
        running = sum(j.state is JobState.RUNNING for j in jobs)
        done = sum(j.state is JobState.DONE for j in jobs)
        failed = sum(j.state is JobState.FAILED for j in jobs)
        parts = []
        if paused:
            parts.append(tr("paused"))
        elif running:
            parts.append(tr("exporting"))
        if waiting:
            parts.append(tr("{n} waiting", n=waiting))
        if done:
            parts.append(tr("{n} done", n=done))
        if failed:
            parts.append(tr("{n} failed", n=failed))
        self.summary.setText(tr(", ").join(parts).capitalize() if parts else tr("All cancelled."))
