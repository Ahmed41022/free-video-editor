"""The fast trim: taking parts out of a video without encoding it again. It takes about as long as
copying the file, and the picture is exactly the original's. The price is that a part can only
start at a keyframe, so it may start a little before the place that was chosen."""

from __future__ import annotations

import re
import threading
from pathlib import Path
from typing import Callable, Optional

from ..core import (
    ConversionError, MediaInfo, check_trim, never_back, probe_media, run_ffmpeg, scaled,
    staged_output, work_folder,
)
from ..i18n import tr
from ..procs import run_tracked
from .edit import VideoEdit

# What a copied video can be put in: its own kind of file. (An .avi or .wmv copies badly.)
COPY_EXTENSIONS = (".mp4", ".m4v", ".mov", ".mkv", ".webm", ".ts")
SEEK_AHEAD = 0.2  # seconds
_LEAVE_ALONE = ("start", "end", "keep")  # the edits a copy can have
# settings that say how to encode, which a copy doesn't
_ENCODING = (
    "crf", "use_gpu", "target_mb", "gif_fps", "gif_width", "video_format", "pos_x", "pos_y", "fit",
    "zoom", "transition", "transition_seconds", "music_volume", "music_duck", "voice_duck", "logo",
    "subtitles")


def why_not(edit: VideoEdit, info: MediaInfo, source: Path) -> str:
    """Why this export can't be a copy, in a sentence for the user; "" when it can."""
    if not info.has_video or info.still:
        return tr("This file has no picture.")
    if source.suffix.lower() not in COPY_EXTENSIONS:
        return tr("This kind of file can't be cut without encoding it again.")
    plain = VideoEdit(aspect=None)
    changed = [
        name for name in VideoEdit.__dataclass_fields__
        if name not in (*_LEAVE_ALONE, *_ENCODING) and getattr(edit, name) != getattr(plain, name)
    ]
    if changed or edit.zoom != 1.0 or edit.logo.file or edit.subtitles.file or edit.target_mb:
        return tr("Only cutting and trimming work without encoding the video again.")
    if not edit.keep and edit.start is None and edit.end is None:
        return tr("There is nothing cut off this video yet.")
    return ""


def keyframe_before(ffmpeg: str, source: Path, at: float) -> float:
    """The time of the last keyframe at or before `at` (or `at` when it can't be found out): where
    a copied part that should start there really starts.

    (Asking ffmpeg to seek there doesn't tell: it goes a little further back on purpose.)"""
    if at <= 0:
        return 0.0
    for back in (12.0, 120.0, at):  # most videos have one every few seconds
        start = max(at - back, 0.0)
        result = run_tracked(
            [
                ffmpeg, "-hide_banner", "-nostdin", "-skip_frame", "nokey", "-ss", f"{start:.6f}",
                "-copyts", "-to", f"{at + 0.01:.6f}", "-i",
                str(source), "-map", "0:v:0", "-vf", "showinfo", "-f", "null", "-"
            ], 120, text=True)
        times = [float(t) for t in re.findall(r"pts_time:\s*(-?[\d.]+)", result.stderr or "")]
        found = [t for t in times if t <= at + 0.005]
        if found:
            return max(found[-1], 0.0)
        if start == 0.0:
            break
    return 0.0


def quick_trim(
        ffmpeg: str, source: Path, output: Path, edit: VideoEdit,
        on_progress: Optional[Callable[[float], None]] = None,
        cancel_event: Optional[threading.Event] = None, info: Optional[MediaInfo] = None,
        overwrite: bool = True) -> Path:
    """Copy the kept parts of `source` into `output`, which has the source's extension."""
    if not source.is_file():
        raise ConversionError(tr("File not found: {path}", path=source))
    check_trim(edit.start, edit.end)
    info = info or probe_media(ffmpeg, source)
    problem = why_not(edit, info, source)
    if problem:
        raise ConversionError(problem)
    segments = edit.segments(info.duration)
    if not segments:
        raise ConversionError(tr("Nothing is left: the trim and cuts remove all of it."))
    # Every part starts at the keyframe before it, so that is where its copy begins.
    parts = [(keyframe_before(ffmpeg, source, a), b) for a, b in segments]
    total = None if parts[-1][1] is None else sum(b - a for a, b in parts)
    front = ["-movflags", "+faststart"] if output.suffix.lower() in (".mp4", ".m4v",
                                                                     ".mov") else []
    head = [ffmpeg, "-hide_banner", "-nostdin", "-loglevel", "error", "-y"]
    copy = ["-map", "0:v:0", "-map", "0:a?", "-c", "copy", "-avoid_negative_ts", "make_zero"]
    tail = ["-progress", "pipe:1", "-nostats"]

    def copy_part(a: float, b: Optional[float], to: Path, options: list[str], report) -> None:
        # ffmpeg looks for a keyframe up to 0.13 s before the time it is given (it allows for
        # frames that are stored out of order), so it is given a little more than the keyframe's.
        ahead = 0.0 if a <= 0 else min(SEEK_AHEAD, (b - a) / 2 if b is not None else SEEK_AHEAD)
        length = ["-t", f"{b - a - ahead:.6f}"] if b is not None else []
        run_ffmpeg(
            [
                *head, "-ss", f"{a + ahead:.6f}", *length, "-i",
                str(source.resolve()), *copy, *options, *tail,
                str(to)
            ], to, None if b is None else b - a, report, cancel_event)

    with staged_output(output, [source], overwrite) as staged:
        if len(parts) == 1:
            copy_part(*parts[0], staged.part, front, on_progress)
        else:
            # The pieces are as big as the result: they go beside it, where there is room for it.
            with work_folder("fve-trim-", staged.part.parent) as folder:
                report, done, names = never_back(on_progress), 0.0, []
                for n, (a, b) in enumerate(parts):
                    piece = Path(folder) / f"part{n}{output.suffix}"
                    share = (b - a) / total * 0.7 if total else 0.0
                    copy_part(a, b, piece, [], scaled(report, done, share))
                    done += share
                    names.append(f"file '{piece.name}'")
                listing = Path(folder) / "parts.txt"
                listing.write_text("\n".join(names) + "\n", encoding="utf-8")
                run_ffmpeg(
                    [
                        *head, "-f", "concat", "-safe", "0", "-i",
                        str(listing), "-map", "0", "-c", "copy", *front, *tail,
                        str(staged.part)
                    ], staged.part, total, scaled(report, 0.7, 0.3), cancel_event)
    return staged.final
