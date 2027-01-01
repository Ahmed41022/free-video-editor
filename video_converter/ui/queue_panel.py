"""The export queue panel at the bottom of the window."""

from __future__ import annotations

from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QFrame, QHBoxLayout, QLabel, QMessageBox, QProgressBar, QPushButton, QScrollArea, QToolButton,
    QVBoxLayout, QWidget,
)

from .. import diagnostics, i18n
from ..core import format_time
from ..gpu import CPU_FALLBACK_NOTE
from ..i18n import isolate, join_parts, tr
from ..jobs import Job, JobQueue, JobState
from . import icons


class QueueBridge(QObject):
    """Carries JobQueue updates from its worker thread to the UI thread."""
    jobUpdated = Signal(object)


def status_text(job: Job) -> str:
    if job.state is JobState.RUNNING:
        remaining = job.remaining_seconds()
        parts = [f"{job.progress:.0%}"]
        if remaining is not None:
            parts.append(tr("{time} left", time=format_time(remaining)))
        if tr(CPU_FALLBACK_NOTE) in job.note:
            parts.append(tr("the graphics card failed, trying the CPU"))
        return join_parts(parts)
    if job.state is JobState.PAUSED:
        return join_parts([job.state.label, f"{job.progress:.0%}"])
    if job.state is JobState.FAILED:
        return tr(
            "Failed: {error}",
            error=job.error.splitlines()[-1] if job.error else tr("unknown error"))
    if job.state is JobState.DONE and job.output:
        return join_parts(
            [
                tr("Saved as {name}", name=isolate(job.output.name)),
                *([job.note] if job.note else [])
            ])
    return job.state.label


def details_box(job: Job, parent: Optional[QWidget] = None) -> QMessageBox:
    """A box telling what went wrong with a failed export and where the log is (not shown yet)."""
    box = QMessageBox(
        QMessageBox.Icon.Warning, tr("Export failed"),
        tr("{title} couldn't be exported.", title=job.title), QMessageBox.StandardButton.Close,
        parent)
    box.setInformativeText(
        job.error.strip().splitlines()[-1] if job.error.strip() else tr("The reason isn't known."))
    box.setDetailedText(
        f"{job.error.strip() or tr('No further details.')}\n\n" + tr(
            "The log file, which has the full ffmpeg command and output, is here:\n{path}",
            path=diagnostics.log_path()))
    box.addButton(tr("Open the log folder"), QMessageBox.ButtonRole.ActionRole).clicked.connect(
        lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(diagnostics.log_path().parent))))
    return box


class JobRow(QFrame):
    cancelRequested = Signal(int)
    detailsRequested = Signal(int)
    pauseRequested = Signal()

    def __init__(self, job: Job, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.job_id = job.id
        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 4, 8, 4)
        text = QVBoxLayout()
        text.setSpacing(2)
        self.title = QLabel(join_parts([job.title, job.summary], "  ·  "))
        self.status = QLabel()
        self.status.setObjectName("muted")
        if i18n.is_rtl():
            # A title that starts with Latin letters and a status in Arabic must line up on the
            # same edge.
            side = (
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignAbsolute
                | Qt.AlignmentFlag.AlignVCenter)
            self.title.setAlignment(side)
            self.status.setAlignment(side)
        text.addWidget(self.title)
        text.addWidget(self.status)
        layout.addLayout(text, 3)
        self.bar = QProgressBar()
        self.bar.setRange(0, 1000)
        self.bar.setFixedHeight(6)
        layout.addWidget(self.bar, 2)
        self.details_button = QPushButton(tr("Details"))
        self.details_button.setToolTip(tr("See what went wrong and where the log is"))
        self.details_button.clicked.connect(lambda: self.detailsRequested.emit(self.job_id))
        self.open_button = QToolButton()
        self.open_button.setIcon(icons.icon("open"))
        self.open_button.setToolTip(tr("Show in folder"))
        self.open_button.clicked.connect(self._open)
        self.pause_button = QToolButton()
        self.pause_button.clicked.connect(self.pauseRequested)
        self.cancel_button = QToolButton()
        self.cancel_button.setIcon(icons.icon("close"))
        self.cancel_button.setToolTip(tr("Cancel"))
        self.cancel_button.clicked.connect(lambda: self.cancelRequested.emit(self.job_id))
        # The buttons sit in a box of one fixed width, so the progress bars of all rows start and
        # end in the same places whether a row shows Details, the folder button, Cancel or nothing.
        actions = QWidget()
        actions_row = QHBoxLayout(actions)
        actions_row.setContentsMargins(0, 0, 0, 0)
        actions_row.setSpacing(4)
        for button in (self.details_button, self.open_button, self.pause_button,
                       self.cancel_button):
            actions_row.addWidget(button)
        actions_row.addStretch(1)
        actions.setFixedWidth(
            max(
                self.details_button.sizeHint().width(),
                self.open_button.sizeHint().width() + self.cancel_button.sizeHint().width() + 4))
        layout.addWidget(actions)
        self.output: Optional[Path] = None
        self.update_job(job)

    def update_job(self, job: Job) -> None:
        self.bar.setValue(int(job.progress * 1000))
        self.status.setText(status_text(job))
        self.status.setObjectName("error" if job.state is JobState.FAILED else "muted")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        if job.state is JobState.FAILED:
            self.status.setToolTip(job.error)
        self.output = job.output
        self.details_button.setVisible(job.state is JobState.FAILED)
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

    def _open(self) -> None:
        if self.output and self.output.exists():
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.output.parent)))


class QueuePanel(QFrame):

    def __init__(self, queue: JobQueue, bridge: QueueBridge, parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.setObjectName("panel")
        self.queue = queue
        self.rows: dict[int, JobRow] = {}
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        header = QHBoxLayout()
        title = QLabel(tr("Exports"))
        title.setObjectName("panelTitle")
        self.summary = QLabel(tr("Nothing is exporting."))
        self.summary.setObjectName("muted")
        header.addWidget(title)
        header.addWidget(self.summary, 1)
        clear = QPushButton(tr("Clear finished"))
        clear.clicked.connect(self.clear_finished)
        self.pause_button = QPushButton(tr("Pause"))
        self.pause_button.setToolTip(
            tr(
                "Stop exporting for now, so the PC is free for something else. It carries on "
                "from the same point, as long as the app stays open."))
        self.pause_button.setEnabled(False)
        self.pause_button.clicked.connect(self.toggle_pause)
        cancel_all = QPushButton(tr("Cancel all"))
        cancel_all.clicked.connect(self.queue.cancel_all)
        header.addWidget(self.pause_button)
        header.addWidget(clear)
        header.addWidget(cancel_all)
        layout.addLayout(header)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        holder = QWidget()
        self.list_layout = QVBoxLayout(holder)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(2)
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
            self.rows[job.id] = row
            self.list_layout.insertWidget(self.list_layout.count() - 1, row)
        row.update_job(job)
        self._update_summary()

    def wanted_height(self) -> int:
        """High enough for what is in the list, up to seven rows."""
        rows = list(self.rows.values())
        each = max((row.sizeHint().height() for row in rows), default=40) + 2
        return 76 + each * min(max(len(rows), 1), 7)

    def toggle_pause(self) -> None:
        if self.queue.paused:
            self.queue.resume()
        else:
            self.queue.pause()

    def show_details(self, job_id: int) -> None:
        job = next((j for j in self.queue.jobs if j.id == job_id), None)
        if job is not None:
            details_box(job, self).exec()

    def clear_finished(self) -> None:
        for job in self.queue.clear_finished():
            row = self.rows.pop(job.id, None)
            if row is not None:
                row.deleteLater()
        self._update_summary()

    def _update_summary(self) -> None:
        jobs = self.queue.jobs
        paused = self.queue.paused
        self.pause_button.setText(tr("Resume") if paused else tr("Pause"))
        self.pause_button.setEnabled(self.queue.busy)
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
