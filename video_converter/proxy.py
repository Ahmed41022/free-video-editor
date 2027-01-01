"""Smooth previews: small, quick-to-play copies of big videos, made in the background.

Playing a 4K or very high bitrate video means decoding and converting every frame, which many PCs
can't do in real time. The editor plays a small copy instead. The copy is only for watching: crops,
the before/after picture, thumbnails and exports always use the original file.

Making the copy of a long video takes a while (over a minute for 10 minutes of 1080p at 60 fps), so
a draft comes first: only the keyframes, with the original sound. That takes a few seconds, and the
video can be listened to, scrubbed and cut with it until the smooth copy is ready."""

from __future__ import annotations

import itertools
import logging
import os
import re
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable, Hashable, Optional

from .core import (
    ConversionCancelled, ConversionError, MediaInfo, PausableEvent, remove_file, run_ffmpeg,
    total_memory,
)
from .gpu import known_encoder
from .procs import run_tracked
from .video.card import READ_ARGS, card_reads, shrink_filters

log = logging.getLogger(__name__)

BIG_PIXELS = 1920 * 1080  # a video with more pixels than a 1080p one gets a preview copy...
BIG_KBPS = 20_000  # ...and so does one with more than about 20 megabits per second
# a picture of at least HIGH_FPS_PIXELS that runs faster than this gets a copy too...
HIGH_FPS = 35
# (about 720p: game recordings at 60 or 120 fps cost the player far too much)
HIGH_FPS_PIXELS = 1280 * 720 - 1
PROXY_FPS = 30  # ...which is made at no more than this many frames per second
PROXY_LONG_SIDE = 960  # the copy's longer side, in pixels...
CARD_LONG_SIDE = 1280  # ...and when an NVIDIA card makes it, which has the time for a sharper one
KEYFRAME_SECONDS = 1  # a keyframe this often, so jumping around the timeline is quick
# A video with more pixels to decode than this, over its whole length, gets a draft first. (About
# 13 s of 1080p at 60 fps, whose copy takes 2 s on a fast PC: a shorter wait needs no draft.)
DRAFT_PIXELS = 1.5e9
DRAFT_FPS = 4  # each keyframe is repeated this often until the next one
CHECK_SECONDS = 2.0  # how much of a video is decoded to see which frames the copy can do without
# A copy that is put on hold (its file was left for another, or is played as it is) is frozen where
# it is, not thrown away, so it carries on later instead of starting again. A frozen ffmpeg keeps
# its memory and its files open, so only a few are kept, and one nobody comes back to is dropped.
# The copies on hold together may hold at most this share of the PC's memory (10%); when they hold
# more, the one on hold longest is dropped (also the one just paused, if it alone is over).
PAUSED_MEMORY_SHARE = 0.10
PAUSED_KEEP_SECONDS = 300.0  # a copy on hold this long (5 minutes) is dropped


def frame_rate_of(info: MediaInfo) -> float:
    """How fast the picture can run: its average rate, or for a variable-rate video (a game
    recording that averages 58 fps but declares 120) the highest rate it declares."""
    rate = info.fps or 0.0
    if info.variable_frame_rate and info.max_fps:
        rate = max(rate, info.max_fps)
    return rate


def needs_proxy(info: Optional[MediaInfo]) -> bool:
    """Whether a video is big enough, or fast enough, to be worth a preview copy."""
    if info is None or not info.has_video or not info.duration:
        return False
    pixels = info.width * info.height
    return (
        pixels > BIG_PIXELS or (info.bitrate or 0) > BIG_KBPS
        or (pixels > HIGH_FPS_PIXELS and frame_rate_of(info) > HIGH_FPS))


def proxy_size(width: int, height: int, long_side: int = 0) -> tuple[int, int]:
    """The size of the preview copy of a `width` x `height` video: the same shape, never bigger
    than the original, with even sides (which H.264 needs)."""
    scale = min((long_side or PROXY_LONG_SIDE) / max(width, height), 1.0)
    return max(2, round(width * scale / 2) * 2), max(2, round(height * scale / 2) * 2)


def needs_draft(info: MediaInfo) -> bool:
    """Whether making the preview copy takes long enough for a draft to be worth it."""
    pixels = info.width * info.height * (info.fps or PROXY_FPS) * (info.duration or 0.0)
    return pixels > DRAFT_PIXELS


def draft_command(ffmpeg: str, source: Path, output: Path, info: MediaInfo) -> list[str]:
    """Make the draft: the keyframes, each shown until the next, with the sound as it is in the
    file. Only the keyframes are decoded, which takes a tenth of the time the smooth copy does (or
    less). They are repeated DRAFT_FPS times a second, up to the end of the video: the player shows
    nothing for a moment that no frame covers, and repeats cost next to nothing."""
    width, height = proxy_size(info.width, info.height)
    length = f"{info.duration:.3f}"
    return [
        ffmpeg,
        "-hide_banner",
        "-nostdin",
        "-loglevel",
        "error",
        "-y",
        "-skip_frame",
        "nokey",
        "-i",
        str(source),
        "-map",
        "0:v:0",
        "-map",
        "0:a:0?",
        "-sn",
        "-dn",
        "-vf",
        # (the fps filter drops the last frame it gets, so that is given to it twice)
        f"scale={width}:{height}:flags=fast_bilinear,setsar=1,tpad=stop_mode=clone:stop=1,"
        f"fps={DRAFT_FPS}:eof_action=pass,tpad=stop_mode=clone:stop_duration={length}",
        "-t",
        length,
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-crf",
        "28",
        "-pix_fmt",
        "yuv420p",
        "-g",
        str(5 * DRAFT_FPS),
        "-c:a",
        "copy",
        "-movflags",
        "+faststart",
        "-progress",
        "pipe:1",
        "-nostats",
        str(output),
    ]


def spare_frames(ffmpeg: str, source: Path, info: MediaInfo, background: bool = True) -> bool:
    """Whether the frames that no other frame is built on can be left undecoded and still leave
    the copy its PROXY_FPS. In most 60 fps videos every other frame is like that, and leaving them
    out makes the same copy in 30% less time; where too few would be left, the copy would stutter.
    A moment from the middle of the video is decoded to find out."""
    if not info.duration or frame_rate_of(info) < 1.5 * PROXY_FPS:
        return False
    seconds = min(CHECK_SECONDS, info.duration / 2)
    cmd = [
        ffmpeg, "-hide_banner", "-nostdin", "-skip_frame", "noref", "-ss",
        f"{info.duration / 2:.3f}", "-t", f"{seconds:.3f}", "-i",
        str(source), "-map", "0:v:0", "-fps_mode", "passthrough", "-f", "null", "-"
    ]
    try:
        result = run_tracked(cmd, 15, text=True, background=background)
    except (ConversionError, ConversionCancelled, subprocess.TimeoutExpired):
        return False
    counts = re.findall(r"frame=\s*(\d+)", result.stderr or "")
    return bool(counts) and int(counts[-1]) >= 0.95 * PROXY_FPS * seconds


def proxy_command(
        ffmpeg: str, source: Path, output: Path, info: MediaInfo,
        skip_spare: bool = False) -> list[str]:
    """Make a small, fast-to-decode copy: superfast x264, a keyframe every second, and the sound
    as AAC. (Ultrafast takes as long here, for a bigger file that looks worse: most of the time
    goes into reading the original.) ffmpeg turns phone videos upright while reading them, so the
    copy has no rotation to apply. With `skip_spare` the frames `spare_frames` is about aren't
    decoded."""
    width, height = proxy_size(info.width, info.height)
    # Cap the rate before shrinking, so the scaler only sees the frames that are kept.
    slow_down = f"fps={PROXY_FPS}," if frame_rate_of(info) > PROXY_FPS + 0.5 else ""
    return [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y",
        *(["-skip_frame", "noref"] if skip_spare else []), "-i",
        str(source), "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-vf",
        f"{slow_down}scale={width}:{height}:flags=fast_bilinear,setsar=1", "-c:v", "libx264",
        "-preset", "superfast", "-crf", "26", "-pix_fmt", "yuv420p", "-force_key_frames",
        f"expr:gte(t,n_forced*{KEYFRAME_SECONDS})", "-c:a", "aac", "-b:a", "96k", "-ac", "2",
        "-movflags", "+faststart", "-progress", "pipe:1", "-nostats",
        str(output),
    ]


def card_proxy_command(ffmpeg: str, source: Path, output: Path, info: MediaInfo) -> list[str]:
    """The same copy made by an NVIDIA card alone: sharper, in less time, and the processor is
    free for the video being played. (15 s of fast 1080p60: 2.2 s instead of 3.6, SSIM 0.909
    instead of 0.888 for what the processor made before.)"""
    size = proxy_size(info.width, info.height, CARD_LONG_SIDE)
    slow_down = [f"fps={PROXY_FPS}"] if frame_rate_of(info) > PROXY_FPS + 0.5 else []
    filters = [*slow_down, *shrink_filters((info.width, info.height), size), "setsar=1"]
    return [
        ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y", *READ_ARGS, "-i",
        str(source), "-map", "0:v:0", "-map", "0:a:0?", "-sn", "-dn", "-vf", ",".join(filters),
        "-c:v", "h264_nvenc", "-preset", "p2", "-rc", "vbr", "-cq", "28", "-b:v", "0", "-bf", "0",
        "-forced-idr", "1", "-force_key_frames", f"expr:gte(t,n_forced*{KEYFRAME_SECONDS})",
        "-c:a", "aac", "-b:a", "96k", "-ac", "2", "-movflags", "+faststart", "-progress", "pipe:1",
        "-nostats",
        str(output),
    ]


WAITING, RUNNING, PAUSED = "waiting", "running", "paused"


def paused_memory(job: "_Job") -> int:
    """The memory in bytes a paused copy holds (0 when it can't be measured)."""
    return job.cancel.memory()


class _Job:
    """One copy: waiting for its turn (never started), running, or paused part-way."""

    def __init__(
            self, key: Hashable, source: Path, info: MediaInfo, target: Path, draft: bool = False,
            background: bool = True):
        self.key, self.source, self.info, self.target = key, source, info, target
        self.draft = draft  # make a draft first
        # set to stop it; it also freezes and releases the run, which gives way to the playback
        self.cancel = PausableEvent(background)
        self.state = WAITING
        self.paused_order = 0  # when it was paused, counted (a clock can tie)
        self.timer: Optional[threading.Timer] = None  # drops it if it stays paused too long
        self.thread: Optional[threading.Thread] = None


class ProxyMaker:
    """Makes preview copies in the background, one at a time.

    `on_progress(key, fraction)` and `on_done(key, path, error)` are called from the worker thread
    (`path` is None and `error` says why when a copy couldn't be made). A copy that is cancelled
    reports nothing and leaves no file behind. With `on_draft`, a copy that will take a while is
    preceded by a draft (see `draft_command`), handed over with `on_draft(key, path)`; a draft that
    can't be made is only logged.

    Which copy gets the work: the one `focus` names, then the others in the order they were asked
    for, then the ones that were paused (the latest first). Moving the focus to a copy that is
    waiting or paused freezes the one that is running: its ffmpeg stays in memory and carries on
    from the same point when it gets its turn. `park` keeps a copy frozen whatever the focus is,
    and `focus(..., hold=True)` lets nothing but the focused copy run. The copies kept
    paused may hold PAUSED_MEMORY_SHARE of the PC's memory together (the one paused longest is
    dropped first) and each is dropped after PAUSED_KEEP_SECONDS (`on_dropped(key)` says so)."""

    def __init__(
            self, ffmpeg: str, folder: Path, on_progress: Callable[[Hashable, float], None],
            on_done: Callable[[Hashable, Optional[Path], str],
                              None], on_dropped: Optional[Callable[[Hashable], None]] = None,
            on_draft: Optional[Callable[[Hashable, Path], None]] = None):
        self.ffmpeg, self.folder = ffmpeg, folder
        self.on_progress, self.on_done, self.on_dropped = on_progress, on_done, on_dropped
        self.on_draft = on_draft
        self._lock = threading.RLock()
        self._jobs: dict[Hashable, _Job] = {}  # in the order they were asked for
        self._front: Optional[Hashable] = None
        self._hold = False
        self._parked: set[Hashable] = set()
        self._threads: list[threading.Thread] = []
        self._closed = False
        self._background_runs = True  # see set_background
        self._counter = 0
        self._pauses = itertools.count(1)  # numbers the pauses; only used with the lock held

    def request(self, key: Hashable, source: Path, info: MediaInfo, draft: bool = True) -> bool:
        """Ask for a copy for `key`, unless one is already on its way (running or paused). Returns
        whether it was asked for. `draft` is False when there is a draft already."""
        with self._lock:
            if self._closed or key in self._jobs:
                return False
            self._counter += 1
            target = self.folder / f"preview-{self._counter}.mp4"
            draft = draft and self.on_draft is not None and needs_draft(info)
            self._jobs[key] = _Job(key, source, info, target, draft, self._background_runs)
        self._balance()
        return True

    def active(self, key: Hashable) -> bool:
        """Whether a copy for `key` is waiting, running or paused."""
        with self._lock:
            return key in self._jobs

    def state(self, key: Hashable) -> Optional[str]:
        """"waiting" (not started), "running" or "paused" for `key`'s copy; None when there is
        none."""
        with self._lock:
            job = self._jobs.get(key)
            return job.state if job is not None else None

    def paused(self, key: Hashable) -> bool:
        return self.state(key) == PAUSED

    def focus(self, key: Optional[Hashable], hold: bool = False) -> None:
        """Give `key`'s copy (if there is or will be one) the work first. With `hold`, nothing else
        runs: copies that are paused stay paused and waiting ones wait."""
        with self._lock:
            self._front, self._hold = key, hold
        self._balance()

    def set_background(self, background: bool) -> None:
        """Whether the copies give way to everything else that wants the processor, as they do at
        first: the video being played needs it more. While an export runs they mustn't, because
        it can use every core for as long as it takes and the copies would stand still."""
        with self._lock:
            if background != self._background_runs:
                self._background_runs = background
                for job in self._jobs.values():
                    job.cancel.set_background(background)

    def park(self, key: Hashable, parked: bool = True) -> None:
        """Freeze `key`'s copy and keep it frozen, whatever else is going on, until it is parked
        no more."""
        with self._lock:
            (self._parked.add if parked else self._parked.discard)(key)
        self._balance()

    def cancel(self, key: Hashable) -> None:
        """Stop making (or waiting to make) the copy for `key`, running or paused."""
        self._end(key)
        self._balance()

    def cancel_waiting(self, keep: Optional[Hashable] = None) -> list[Hashable]:
        """Cancel the copies that haven't started yet, except `keep`'s. Returns whose they were."""
        with self._lock:
            waiting = [
                key for key, job in self._jobs.items() if key != keep and job.state == WAITING
            ]
        for key in waiting:
            self._end(key)
        self._balance()
        return waiting

    def cancel_all(self) -> None:
        with self._lock:
            keys = list(self._jobs)
        for key in keys:
            self._end(key)

    def shutdown(self, timeout: float = 10.0) -> None:
        """Stop everything and wait (a little) for ffmpeg to let go of its files."""
        with self._lock:
            self._closed = True
            threads = list(self._threads)
        self.cancel_all()
        deadline = time.monotonic() + timeout
        for thread in threads:
            thread.join(max(0.0, deadline - time.monotonic()))

    # ----- who runs ----------------------------------------------------------

    def _end(self, key: Hashable) -> None:
        """Forget `key`'s copy and tell its ffmpeg (running or frozen) to stop."""
        with self._lock:
            job = self._jobs.pop(key, None)
            self._parked.discard(key)
        if job is not None:
            if job.timer is not None:
                job.timer.cancel()
            job.cancel.set()

    def _balance(self) -> None:
        """Decide which copy runs now, and freeze the one that shouldn't."""
        dropped: list[Hashable] = []
        with self._lock:
            if not self._closed:
                self._decide(dropped)
        self._tell_dropped(dropped)

    def _tell_dropped(self, keys: list[Hashable]) -> None:
        if self.on_dropped is not None:
            for key in keys:
                self.on_dropped(key)

    def _decide(self, dropped: list[Hashable]) -> None:
        front = self._jobs.get(self._front)
        if front is not None and front.key in self._parked:
            front = None
        running = next((job for job in self._jobs.values() if job.state == RUNNING), None)
        if running is not None and (running.key not in self._parked
                                    and not (self._hold and running is not front) and
                                    (front is None or front is running)):
            return  # it carries on
        pick = front
        if pick is None and not self._hold:
            pick = self._background()
        if running is not None:
            self._pause(running, dropped, keep=pick)
        if pick is not None:
            self._run(pick)

    def _background(self) -> Optional[_Job]:
        """The copy to work on when none is in front: the oldest request, else the one paused
        most recently."""
        free = [job for job in self._jobs.values() if job.key not in self._parked]
        for job in free:
            if job.state == WAITING:
                return job
        paused = [job for job in free if job.state == PAUSED]
        return max(paused, key=lambda job: job.paused_order) if paused else None

    def _run(self, job: _Job) -> None:
        if job.timer is not None:
            job.timer.cancel()
            job.timer = None
        if job.state == PAUSED:
            job.state = RUNNING
            job.cancel.resume()
        elif job.state == WAITING:
            job.state = RUNNING
            # a daemon thread: a copy still running never holds up quitting
            job.thread = threading.Thread(
                target=self._make,
                args=(job.key, job.source, job.info, job.target, job.cancel, job.draft),
                daemon=True, name="preview-copy")
            self._threads = [t for t in self._threads if t.is_alive()] + [job.thread]
            job.thread.start()

    def _pause(self, job: _Job, dropped: list[Hashable], keep: Optional[_Job] = None) -> None:
        job.cancel.pause()
        job.state = PAUSED
        job.paused_order = next(self._pauses)
        job.timer = threading.Timer(PAUSED_KEEP_SECONDS, self._expire, (job.key, job.cancel))
        job.timer.daemon = True
        job.timer.start()
        # (the copy that is about to carry on doesn't count: it is not going to stay paused)
        paused = [
            other for other in self._jobs.values() if other.state == PAUSED and other is not keep
        ]
        limit = PAUSED_MEMORY_SHARE * total_memory()
        if limit <= 0:  # the PC's memory is unknown: no limit is better than dropping everything
            return
        held = {id(other): paused_memory(other) for other in paused}
        while paused and sum(held[id(other)] for other in paused) > limit:
            oldest = min(paused, key=lambda other: other.paused_order)
            paused.remove(oldest)
            del self._jobs[oldest.key]
            self._parked.discard(oldest.key)
            if oldest.timer is not None:
                oldest.timer.cancel()
            oldest.cancel.set()
            dropped.append(oldest.key)
            log.info(
                "Dropped the oldest paused smooth preview: the paused ones held over %s%% of the "
                "memory", round(PAUSED_MEMORY_SHARE * 100))

    def _expire(self, key: Hashable, token: threading.Event) -> None:
        """A copy has been paused for too long: drop it."""
        with self._lock:
            job = self._jobs.get(key)
            if job is None or job.cancel is not token or job.state != PAUSED:
                return
            del self._jobs[key]
            self._parked.discard(key)
        token.set()
        log.info("Dropped a smooth preview that was paused for %s seconds", PAUSED_KEEP_SECONDS)
        self._tell_dropped([key])
        self._balance()

    # ----- worker -------------------------------------------------------------

    def _make(
            self, key: Hashable, source: Path, info: MediaInfo, target: Path,
            cancel: PausableEvent, draft: bool = False) -> None:
        if draft:
            self._make_draft(key, source, info, target, cancel)
        if cancel.is_set():
            return
        part = target.with_name(target.stem + ".part.mp4")

        def progress(fraction: float) -> None:
            if not cancel.is_set():
                self.on_progress(key, fraction)

        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            log.info("Making a smooth preview of %s (%sx%s)", source.name, info.width, info.height)
            if not self._card_copy(source, info, part, progress, cancel):
                skip_spare = spare_frames(self.ffmpeg, source, info, cancel.background)
                run_ffmpeg(
                    proxy_command(self.ffmpeg, source, part, info, skip_spare), part,
                    info.duration, progress, cancel)
            if cancel.is_set():
                remove_file(part)
                return
            os.replace(part, target)
        except ConversionCancelled:
            remove_file(part)
            return
        except (ConversionError, OSError) as exc:
            remove_file(part)
            log.warning("Couldn't make a smooth preview of %s: %s", source.name, exc)
            self._finished(key, cancel)
            if not cancel.is_set():
                self.on_done(key, None, str(exc))
            return
        self._finished(key, cancel)
        if cancel.is_set():
            remove_file(target)
            return
        log.info("Smooth preview of %s is ready", source.name)
        self.on_done(key, target, "")

    def _card_copy(
            self, source: Path, info: MediaInfo, part: Path, progress: Callable[[float], None],
            cancel: PausableEvent) -> bool:
        """Have the graphics card make the copy, if there is one that can. False when the processor
        has to."""
        if known_encoder(self.ffmpeg) != "h264_nvenc" or not card_reads(info):
            return False
        try:
            run_ffmpeg(
                card_proxy_command(self.ffmpeg, source, part, info), part, info.duration, progress,
                cancel)
            return True
        except ConversionCancelled:
            raise
        except ConversionError as exc:
            if cancel.is_set():
                raise ConversionCancelled() from None
            log.warning("The graphics card couldn't make the preview (%s); using the CPU", exc)
            return False

    def _make_draft(
            self, key: Hashable, source: Path, info: MediaInfo, target: Path,
            cancel: threading.Event) -> None:
        """The draft of the copy that will be `target`. Whatever goes wrong, the copy is still
        made."""
        draft = target.with_name(target.stem + ".draft.mp4")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            run_ffmpeg(
                draft_command(self.ffmpeg, source, draft, info), draft, info.duration, None,
                cancel)
        except ConversionCancelled:
            remove_file(draft)
            return
        except (ConversionError, OSError) as exc:
            remove_file(draft)
            log.info("No draft preview of %s: %s", source.name, exc)
            return
        if cancel.is_set():
            remove_file(draft)
        else:
            self.on_draft(key, draft)

    def _finished(self, key: Hashable, cancel: threading.Event) -> None:
        with self._lock:
            job = self._jobs.get(key)
            if job is not None and job.cancel is cancel:
                del self._jobs[key]
                self._parked.discard(key)
        self._balance()  # the next copy gets its turn
