"""The sound beside the video's own first track: recordings of the user's voice, other sound tracks
of the file, and sound that is moved to be in step with the picture."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from .sound import (LIMITER, STEREO_48K, Loudness, Sound, VoiceClip, master_filters, music_args, )
from .timing import Segment

MAX_VOICES = 200
VOICE_VOLUME_RANGE = (-20.0, 20.0)  # dB
SHIFT_RANGE = (-10.0, 10.0)  # seconds
MAX_TRACKS = 32
# The video's own sound goes down to about a quarter while somebody talks over it.
_UNDER_VOICE = "sidechaincompress=threshold=0.02:ratio=8:attack=20:release=400"


def load_voices(value: Any) -> Optional[list[VoiceClip]]:
    """Recordings from saved data, or None if it isn't a list. A bad one is left out."""
    if not isinstance(value, (list, tuple)):
        return None
    clips = []
    for data in list(value)[:MAX_VOICES]:
        if not isinstance(data, dict) or not isinstance(data.get("file"), str) or not data["file"]:
            continue
        at, volume = data.get("at", 0.0), data.get("volume", 0.0)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in (at, volume)):
            continue
        if 0 <= at < 1e7 and VOICE_VOLUME_RANGE[0] <= volume <= VOICE_VOLUME_RANGE[1]:
            clips.append(VoiceClip(data["file"], float(at), float(volume)))
    return clips


def dump_voices(clips: list[VoiceClip]) -> list[dict]:
    return [asdict(clip) for clip in clips]


def voice_args(clips: list[VoiceClip]) -> list[str]:
    """The input options that open the recordings (ffmpeg may run in another folder)."""
    return [arg for clip in clips for arg in ("-i", str(Path(clip.file).resolve()))]


def voiceover_filters(
        main: Optional[str], clips: list[VoiceClip], first_input: int, total: float, duck: bool,
        out: str) -> list[str]:
    """Filters that lay `clips` (inputs `first_input` and on) over the sound `main`, or over
    silence when that is None, for exactly `total` seconds. With `duck` the other sound goes down
    while a recording is heard."""
    steps, labels = [], []
    for n, clip in enumerate(clips):
        label = f"[take{n}]"
        delay = f"adelay={round(clip.at * 1000)}:all=1," if clip.at >= 0.0005 else ""
        steps.append(
            f"[{first_input + n}:a:0]{STEREO_48K},volume={clip.volume:.2f}dB,{delay}"
            f"apad=whole_dur={total:.3f},atrim=duration={total:.3f}{label}")
        labels.append(label)
    spoken = labels[0]
    if len(labels) > 1:
        spoken = "[takes]"
        steps.append(
            f"{''.join(labels)}amix=inputs={len(labels)}:duration=longest:normalize=0{spoken}")
    if main is None:
        steps.append(f"{spoken}{LIMITER}{out}")
        return steps
    under = "[under]"
    if duck:
        steps.append(f"{spoken}asplit=2[said][key]")
        steps.append(f"{main}{STEREO_48K}[own]")
        steps.append(f"[own][key]{_UNDER_VOICE}{under}")
        spoken = "[said]"
    else:
        steps.append(f"{main}{STEREO_48K}{under}")
    steps.append(
        f"{under}{spoken}amix=inputs=2:duration=first:dropout_transition=0:normalize=0,"
        f"{LIMITER}{out}")
    return steps


@dataclass
class OwnSound:
    """Where a clip's own sound comes from: the input options of an input of its own (none when it
    is read with the picture), and the filters that lead to `label`."""
    args: list[str]
    filters: list[str]
    label: str


def own_sound(
        source: Path, segments: list[Segment], tracks: list[int], shift: float, video_input: int,
        extra_input: int, tag: str = "", available: int = 1) -> OwnSound:
    """The sound of a clip whose input `video_input` starts at the first of `segments`.

    `tracks` are the sound tracks to hear, mixed (none = the first). With a `shift` the sound is
    heard that many seconds later (or earlier, when it is negative): it is read by an input of its
    own, number `extra_input`, which starts that much sooner or later, so nothing is missing at the
    edges of a trim."""
    chosen = sorted({t for t in tracks if 0 <= t < max(available, 1)}) or [0]
    args, number, delay = [], video_input, 0.0
    if abs(shift) >= 0.001:
        number = extra_input
        start = segments[0][0] - shift
        end = segments[-1][1]
        delay = max(-start, 0.0)
        args = ["-ss", f"{max(start, 0.0):.6f}"] if start > 0 else []
        if end is not None:
            args += ["-to", f"{max(end - shift, 0.01):.6f}"]
        args += ["-vn", "-i", str(source)]
    label = f"[{number}:a:{chosen[0]}]"
    filters = []
    if len(chosen) > 1:
        mixed = f"[tracks{tag}]"
        filters.append(
            "".join(f"[{number}:a:{t}]" for t in chosen) +
            f"amix=inputs={len(chosen)}:duration=longest:normalize=0,{LIMITER}{mixed}")
        label = mixed
    if delay >= 0.001:
        moved = f"[moved{tag}]"
        filters.append(f"{label}adelay={round(delay * 1000)}:all=1{moved}")
        label = moved
    return OwnSound(args, filters, label)


def needs_mix(
        sound: Sound, music: Optional[str], loudness: Optional[Loudness],
        measure: bool = False) -> bool:
    """Whether the finished sound of an export goes through `mix`: there is something to lay over
    it, or a loudness to apply or to measure."""
    return bool(music or sound.voices or (sound.normalize and (measure or loudness is not None)))


def mix(
        sound: Sound, own: Optional[str], music: Optional[str], total: Optional[float],
        first_input: int, loudness: Optional[Loudness] = None,
        measure: bool = False) -> tuple[list[str], list[str]]:
    """The input options and the filters that turn an export's own sound `own` (None when it has
    none) into "[a]": the recordings over it, the music under both, and an even loudness. The
    inputs are numbered from `first_input`."""
    args: list[str] = []
    filters: list[str] = []
    if sound.voices:
        args += voice_args(sound.voices)
        filters += voiceover_filters(
            own, sound.voices, first_input, total or 0.0, sound.voice_duck, "[spoken]")
        own = "[spoken]"
        first_input += len(sound.voices)
    if music:
        args += music_args(music)
    filters += master_filters(
        sound, own, first_input if music else None, total, "[a]", loudness, measure)
    return args, filters
