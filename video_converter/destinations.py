"""Where a video is going: the choices of the Export window, and what each one sets."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

from .core import MediaInfo
from .i18n import N_
from .output import GIF_FPS, GIF_WIDTH
from .project import OUTPUT_AUDIO, OUTPUT_VIDEO, ClipSettings
from .video import UP_TO_1080, VIDEO_QUALITY

# What belongs to the export and not to the edit: a destination sets all of these.
EXPORT_FIELDS = (
    "resolution", "crf", "frame_rate", "video_format", "target_mb", "gif_fps", "gif_width")


@dataclass(frozen=True)
class Destination:
    key: str
    icon: str
    name: str
    hint: str
    fields: dict
    output: str = OUTPUT_VIDEO
    shape: Optional[tuple[int, int]] = None  # the shape it wants, when it wants one
    each: bool = False  # its size limit is for each file


def _video(**changes) -> dict:
    """The export's settings: a good H.264 video of the source's size, with `changes`."""
    plain = {
        "resolution": None,
        "crf": VIDEO_QUALITY["Balanced"],
        "frame_rate": None,
        "video_format": "mp4",
        "target_mb": 0.0,
        "gif_fps": GIF_FPS,
        "gif_width": GIF_WIDTH
    }
    return {**plain, **changes}


DESTINATIONS = (
    Destination(
        "phone", "phone", N_("My phone"), N_("Plays on any phone"),
        _video(resolution=UP_TO_1080, frame_rate=60, crf=VIDEO_QUALITY["High"])),
    Destination(
        "reels", "crop", N_("Reels, TikTok, Shorts"), N_("Vertical, 1080 × 1920"),
        _video(resolution=1080, frame_rate=30), shape=(9, 16)),
    Destination(
        "youtube", "tv", N_("YouTube"), N_("Wide, high quality"),
        _video(crf=VIDEO_QUALITY["High"]), shape=(16, 9)),
    Destination(
        "discord", "chat", N_("Discord"), N_("Under 10 MB each"), _video(target_mb=10.0),
        each=True),
    Destination(
        "whatsapp", "whatsapp", N_("WhatsApp"), N_("Under 16 MB each"),
        _video(target_mb=16.0, frame_rate=30), each=True),
    Destination(
        "email", "mail", N_("Email"), N_("Under 25 MB each"), _video(target_mb=25.0), each=True),
    Destination("sound", "music", N_("Just the sound"), N_("MP3"), {}, OUTPUT_AUDIO),
    Destination("gif", "gif", N_("GIF"), N_("Short, without sound"), _video(video_format="gif")),
    Destination(
        "same", "same", N_("Same size and shape"), N_("High quality"),
        _video(crf=VIDEO_QUALITY["High"])),
)
BY_KEY = {d.key: d for d in DESTINATIONS}


def apply(destination: Destination, settings: ClipSettings, shape: bool) -> ClipSettings:
    """`settings` for an export to `destination`. Its shape is only taken with `shape`: a shape
    the user chose is never changed without asking."""
    new = settings.copy()
    new.output = destination.output
    for name, value in destination.fields.items():
        setattr(new.edit, name, value)
    if shape and destination.shape:
        new.edit.aspect = destination.shape
    return new


def matches(destination: Destination, settings: ClipSettings) -> bool:
    """Whether `settings` are still what `destination` sets (nothing was changed since)."""
    return settings.output == destination.output and all(
        getattr(settings.edit, name) == value for name, value in destination.fields.items())


def wants_other_shape(
        destination: Destination, settings: ClipSettings, info: Optional[MediaInfo]) -> bool:
    """Whether the video has another shape than `destination` asks for."""
    if destination.shape is None or info is None or not info.has_video:
        return False
    edit = settings.edit
    width, height = edit.aspect or (
        (info.height, info.width) if edit.rotate in (90, 270) else (info.width, info.height))
    wanted = destination.shape[0] / destination.shape[1]
    return abs(width / height - wanted) > 0.02


def suggests_shape(destination: Destination, settings: ClipSettings) -> bool:
    """Whether its shape is suggested from the start: only for a tall one, and only when the user
    has not chosen a shape."""
    return (
        destination.shape is not None and destination.shape[0] < destination.shape[1]
        and settings.edit.aspect is None)


def suits(destination: Destination, info: Optional[MediaInfo]) -> bool:
    """Whether a file can go there: a file without a picture can only be sound, and one without
    sound can't be that."""
    if info is None:
        return True
    return info.has_audio if destination.output == OUTPUT_AUDIO else info.has_video
