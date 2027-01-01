"""A background export queue: jobs run in order, two at once where that is faster, and can be
paused. Independent of any UI toolkit."""

from __future__ import annotations

import itertools
import logging
import os
import threading
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Callable, Optional

from .core import (
    ConversionCancelled, ConversionError, ConversionJob, MediaInfo, PausableEvent, convert,
    total_memory, output_path_for,
)
from .gpu import choose_encoder, known_encoder
from .i18n import N_, tr
from .project import OUTPUT_AUDIO, ClipSettings, describe, describe_join, output_file_for
from .video.quick import quick_trim
from .video import (
    DEFAULT_FPS, JoinJob, JoinPart, VideoEdit, VideoJob, convert_video, join_clips, reverse_memory,
)

log = logging.getLogger(__name__)


class JobState(Enum):
    QUEUED = N_("Queued")
    RUNNING = N_("Exporting")
    PAUSED = N_("Paused")  # it had started, and carries on from there
    DONE = N_("Done")
    FAILED = N_("Failed")
    CANCELLED = N_("Cancelled")

    @property
    def label(self) -> str:
        """The state's name in the user's language (the value is the English name)."""
        return tr(self.value)

    @property
    def finished(self) -> bool:
        return self in (JobState.DONE, JobState.FAILED, JobState.CANCELLED)


_ids = itertools.count(1)


@dataclass
class Clip:
    """One file in a joined export."""
    source: Path
    settings: ClipSettings
    info: Optional[MediaInfo] = None


@dataclass
class Job:
    source: Path
    settings: ClipSettings  # a snapshot; later edits in the UI don't affect it
    output_dir: Optional[Path] = None  # None = next to the source file
    info: Optional[MediaInfo] = None
    id: int = field(default_factory=lambda: next(_ids))
    state: JobState = JobState.QUEUED
    progress: float = 0.0
    output: Optional[Path] = None
    error: str = ""
    note: str = ""  # something worth telling the user about how the export went
    started_at: Optional[float] = None
    finished_at: Optional[float] = None
    paused_at: Optional[float] = None  # while it is paused: since when
    paused_seconds: float = 0.0  # how long it was paused before that
    cancel_event: PausableEvent = field(default_factory=PausableEvent, repr=False)
    quick: bool = False  # copy the kept parts, without encoding them again (see video/quick.py)
    # Set for a joined export: every clip in order, starting with `source`.
    clips: list[Clip] = field(default_factory=list)

    @property
    def title(self) -> str:
        more = len(self.clips) - 1
        return tr(
            "{name} + {n} more", name=self.source.name, n=more) if more > 0 else self.source.name

    @property
    def summary(self) -> str:
        if self.quick:
            return tr("Cut without encoding again")
        return describe_join(self.settings, len(self.clips)) if self.clips else describe(
            self.settings, self.info.duration if self.info else None)

    @property
    def reverse_memory(self) -> int:
        """About how many bytes ffmpeg needs to play this export backwards (0 if nothing is
        reversed). In a join each clip is reversed on its own, so this is the biggest clip's."""
        sound_only = self.settings.output == OUTPUT_AUDIO
        if self.clips:
            fps = (self.clips[0].info.fps if self.clips[0].info else None) or DEFAULT_FPS
            return max(
                (
                    reverse_memory(c.settings.edit, c.info, fps, sound_only)
                    for c in self.clips if c.info), default=0)
        return reverse_memory(
            self.settings.edit, self.info, sound_only=sound_only) if self.info else 0

    def working_seconds(self, now: Optional[float] = None) -> float:
        """How long it has been worked on: the time since it started, less the time paused."""
        if self.started_at is None:
            return 0.0
        end = self.finished_at or (now if now is not None else time.monotonic())
        paused = self.paused_seconds
        if self.paused_at is not None:
            paused += end - self.paused_at
        return max(end - self.started_at - paused, 0.0)

    def remaining_seconds(self, now: Optional[float] = None) -> Optional[float]:
        """Estimated time left, once there's enough progress to guess."""
        if self.state is not JobState.RUNNING or self.started_at is None or self.progress < 0.02:
            return None
        elapsed = self.working_seconds(now)
        return max(elapsed * (1 - self.progress) / self.progress, 0.0)


Runner = Callable[[str, Job, Callable[[float], None]], Path]


def run_job(ffmpeg: str, job: Job, on_progress: Callable[[float], None]) -> Path:
    """Export one job with ffmpeg. The output name is chosen now, so queued jobs for
    the same file never collide. Video goes through the graphics card when the job's settings
    allow it and there is one that works; if it fails, the job is done again on the CPU."""

    def note(text: str) -> None:
        # A job can have more to say than one thing (made smaller to fit, and then the card
        # failed).
        job.note = f"{job.note} · {text}" if job.note and text not in job.note else (
            job.note or text)

    if job.clips:
        # The result never takes the name of one of the clips (or of the music), and the name is
        # made again if another program takes it before the export starts (overwrite=False).
        output = output_file_for(
            job.source, job.settings, job.output_dir, joined=True,
            avoid=[clip.source for clip in job.clips])
        parts = [JoinPart(clip.source, clip.settings.edit, clip.info) for clip in job.clips]
        join = JoinJob(
            parts, output, job.settings.output == OUTPUT_AUDIO, job.settings.audio_quality,
            overwrite=False)
        encoder = None if join.audio_only else choose_encoder(
            ffmpeg, job.settings.edit.use_gpu, hardware_codec(job.settings.edit))
        return join_clips(ffmpeg, join, on_progress, job.cancel_event, encoder, note)
    edit = job.settings.edit
    if job.quick:
        output = output_path_for(
            job.source, job.output_dir, suffix=job.source.suffix.lower(), name_tag=" (cut)")
        return quick_trim(
            ffmpeg, job.source, output, edit, on_progress, job.cancel_event, job.info,
            overwrite=False)
    output = output_file_for(job.source, job.settings, job.output_dir)
    if job.settings.output == OUTPUT_AUDIO:
        audio = ConversionJob(
            job.source, output, job.settings.audio_quality, edit.start, edit.end, edit.keep,
            edit.speed, edit.reverse, edit.audio_fade_in, edit.audio_fade_out, edit.sound,
            overwrite=False, speeds=edit.speeds)
        return convert(ffmpeg, audio, on_progress, job.cancel_event)
    return convert_video(
        ffmpeg, VideoJob(job.source, output, edit, overwrite=False), on_progress, job.cancel_event,
        job.info, choose_encoder(ffmpeg, edit.use_gpu, hardware_codec(edit)), note)


def hardware_codec(edit: VideoEdit) -> str:
    """Which graphics card encoders suit `edit`'s format: "h264" or "hevc" (WebM and GIF have
    none)."""
    return edit.output_format.codec


# Two exports at once: while one starts, ends or waits for the disk the other goes on. Measured
# with an RTX 4060 (2560x1600 recordings made phone-ready): 1.55 times as fast for clips of 8 s,
# 1.23 for 60 s. Each can take over 1 GB and several cores: a small PC does one at a time.
PAIR_MEMORY = 12e9
PAIR_CORES = 8


def pairs_allowed() -> bool:
    """Whether this PC is big enough for two exports at once."""
    return (os.cpu_count() or 1) >= PAIR_CORES and total_memory() >= PAIR_MEMORY


def can_pair(ffmpeg: str, job: Job) -> bool:
    """Whether `job` may run beside another: a video an NVIDIA card encodes. The processor's
    encoders use every core by themselves, and what holds many frames in memory or takes several
    passes on the processor stays alone. (Quick: the queue asks with its lock held.)"""
    edit = job.settings.edit
    return (
        not job.clips and not job.quick and job.settings.output != OUTPUT_AUDIO and edit.use_gpu
        and not edit.reverse and edit.stabilize == "off"
        and (known_encoder(ffmpeg, hardware_codec(edit)) or "").endswith("_nvenc"))


def _describe_for_log(job: Job) -> str:
    return (
        f"{job.title} ({job.summary}); graphics card: "
        f"{'allowed' if job.settings.edit.use_gpu else 'off'}")


class JobQueue:
    """Runs jobs in order on worker threads: one at a time, or with `pair(job)` two at once when
    it says yes to both (they still start in order).

    While it is paused the job that was running stands still (its ffmpeg is frozen: it uses no
    processor and carries on from the same frame) and no other one starts.

    `on_update(job)` is called from the worker threads whenever a job changes
    (UI code should hand it over to its own thread).
    """

    def __init__(
            self, ffmpeg: str, on_update: Optional[Callable[[Job], None]] = None,
            runner: Runner = run_job, pair: Optional[Callable[[Job], bool]] = None):
        self.ffmpeg = ffmpeg
        self.on_update = on_update or (lambda job: None)
        self.runner = runner
        self.pair = pair
        self.jobs: list[Job] = []
        self._lock = threading.Lock()
        self._wake = threading.Condition(self._lock)
        self._workers: list[threading.Thread] = []
        self._working = 0  # guarded by _lock; avoids racing a worker that is exiting
        self._closed = False
        self._paused = False

    def _notify(self, job: Job) -> None:
        # A broken listener must never stop the queue.
        try:
            self.on_update(job)
        except Exception:
            pass

    # ----- public API ---------------------------------------------------------

    def add(self, job: Job) -> Job:
        with self._lock:
            if self._closed:
                raise RuntimeError("The queue has been shut down.")
            self.jobs.append(job)
            if self._working < (2 if self.pair else 1):
                self._working += 1
                worker = threading.Thread(target=self._work, name="export-queue", daemon=True)
                self._workers = [w for w in self._workers if w.is_alive()] + [worker]
                worker.start()
            self._wake.notify_all()
        self._notify(job)
        return job

    def cancel(self, job_id: int) -> None:
        with self._lock:
            job = next((j for j in self.jobs if j.id == job_id), None)
            if job is None or job.state.finished:
                return
            job.cancel_event.set()
            notify = job.state is JobState.QUEUED
            if notify:
                job.state = JobState.CANCELLED
                job.finished_at = time.monotonic()
                self._unpause_if_done()
                self._wake.notify_all()
        if notify:
            self._notify(job)

    def cancel_all(self) -> None:
        for job in list(self.jobs):
            self.cancel(job.id)

    @property
    def paused(self) -> bool:
        with self._lock:
            return self._paused

    def pause(self) -> None:
        """Freeze the export that is running and start no other until `resume`. Does nothing when
        there is nothing to export."""
        with self._lock:
            unfinished = [j for j in self.jobs if not j.state.finished]
            if self._paused or self._closed or not unfinished:
                return
            self._paused = True
            changed = [j for j in unfinished if j.state is JobState.RUNNING]
            for job in changed:
                job.state, job.paused_at = JobState.PAUSED, time.monotonic()
                # (a pass that is only starting now is frozen as soon as it has)
                job.cancel_event.pause()
                log.info("Export %d paused at %.0f%%", job.id, job.progress * 100)
        for job in changed or unfinished[:1]:
            self._notify(job)

    def resume(self) -> None:
        """Carry on after `pause`."""
        with self._lock:
            if not self._paused:
                return
            self._paused = False
            unfinished = [j for j in self.jobs if not j.state.finished]
            changed = [j for j in unfinished if j.state is JobState.PAUSED]
            for job in changed:
                self._end_pause(job)
                job.state = JobState.RUNNING
                job.cancel_event.resume()
                log.info("Export %d resumed", job.id)
            self._wake.notify_all()
        for job in changed or unfinished[:1]:
            self._notify(job)

    @staticmethod
    def _end_pause(job: Job) -> None:
        if job.paused_at is not None:
            job.paused_seconds += time.monotonic() - job.paused_at
            job.paused_at = None

    def _unpause_if_done(self) -> None:
        """With nothing left to export there is nothing to pause: what is added next starts. (The
        lock is held.)"""
        if all(j.state.finished for j in self.jobs):
            self._paused = False

    def remove(self, job_id: int) -> None:
        """Forget a job that is over."""
        with self._lock:
            self.jobs = [j for j in self.jobs if j.id != job_id or not j.state.finished]

    def clear_finished(self) -> list[Job]:
        with self._lock:
            removed = [j for j in self.jobs if j.state.finished]
            self.jobs = [j for j in self.jobs if not j.state.finished]
        return removed

    @property
    def busy(self) -> bool:
        with self._lock:
            return any(not j.state.finished for j in self.jobs)

    def wait(self, timeout: Optional[float] = None) -> bool:
        """Block until every job has finished. Returns False on timeout."""
        deadline = None if timeout is None else time.monotonic() + timeout
        with self._lock:
            while any(not j.state.finished for j in self.jobs):
                remaining = None if deadline is None else deadline - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._wake.wait(remaining if remaining is not None else 0.5)
        return True

    def shutdown(self, timeout: float = 5.0) -> None:
        """Cancel everything and stop the worker (used when the app closes)."""
        self.cancel_all()
        with self._lock:
            self._closed = True
            self._wake.notify_all()
            workers = list(self._workers)
        deadline = time.monotonic() + timeout
        for worker in workers:
            worker.join(max(deadline - time.monotonic(), 0.0))

    # ----- worker -------------------------------------------------------------

    def _may_start(self, job: Job) -> bool:
        """Whether `job`, the next in line, may start now. (The lock is held.)"""
        if self._paused:
            return False
        running = [j for j in self.jobs if j.state in (JobState.RUNNING, JobState.PAUSED)]
        if not running:
            return True
        return bool(self.pair) and len(running) < 2 and all(map(self.pair, [*running, job]))

    def _next_job(self) -> Optional[Job]:
        with self._lock:
            while True:
                job = next((j for j in self.jobs if j.state is JobState.QUEUED), None)
                if job is None or self._closed or self._may_start(job):
                    break
                # (which encoder works is only known a moment after the first export has started)
                self._wake.wait(0.5 if self.pair else None)
            if job is None or self._closed:
                # Idle: let the thread end; add() starts a new one when needed.
                self._working -= 1
                self._wake.notify_all()
                return None
            job.state = JobState.RUNNING
            job.started_at = time.monotonic()
            return job

    @staticmethod
    def _log_finish(job: Job, state: JobState) -> None:
        seconds = job.working_seconds()
        if state is JobState.DONE:
            log.info(
                "Export %d finished in %.1f s: %s%s", job.id, seconds, job.output,
                f" ({job.note})" if job.note else "")
        elif state is JobState.FAILED:
            log.error("Export %d failed after %.1f s: %s", job.id, seconds, job.error)
        else:
            log.info("Export %d cancelled after %.1f s", job.id, seconds)

    def _work(self) -> None:
        while True:
            job = self._next_job()
            if job is None:
                return
            log.info("Export %d started: %s", job.id, _describe_for_log(job))
            self._notify(job)

            def progress(fraction: float, job: Job = job) -> None:
                job.progress = fraction
                self._notify(job)

            try:
                job.output = self.runner(self.ffmpeg, job, progress)
                state = JobState.DONE
            except ConversionCancelled:
                state = JobState.CANCELLED
            except (ConversionError, OSError) as exc:
                job.error = str(exc)
                state = JobState.FAILED
            except Exception as exc:  # never let one bad job kill the queue
                log.exception("Export %d crashed", job.id)
                job.error = tr("Unexpected error: {error}", error=exc)
                state = JobState.FAILED
            self._log_finish(job, state)
            with self._lock:
                self._end_pause(job)  # cancelled while paused, or it was just done
                job.state = state
                job.finished_at = time.monotonic()
                self._unpause_if_done()
                if state is JobState.DONE:
                    job.progress = 1.0
                self._wake.notify_all()
            self._notify(job)
