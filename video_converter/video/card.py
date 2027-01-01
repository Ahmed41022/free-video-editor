"""Exports that never leave the graphics card: an NVIDIA card reads the video, crops and resizes it
and encodes it. Otherwise the processor reads every frame at its full size, which is most of the
work of exporting a big recording, while the part of the card made for that does nothing."""

from __future__ import annotations

from fractions import Fraction
from typing import Optional

from ..core import MediaInfo
from ..timing import Segment, frame_margin, relative, select_filters
from .edit import STABILIZE, VideoEdit
from .filters import picture_filters, tempo_filters
from .geometry import Geometry, plan_geometry

# What the card is asked to read. Every card with a working NVENC reads these two in 8 bits; for
# the rest (10 bits, 4:4:4, full-range colors) the processor's path is the one known to be right.
CODECS = ("h264", "hevc")
PIXELS = "yuv420p"
# How the card resizes. Compared with the processor's Lanczos, on detailed and on noisy pictures:
# the card's bilinear looks the same down to half the size (SSIM within 0.012, and a file that is
# a little smaller), and is worse beyond that, as it then skips pixels. Its Lanczos and bicubic
# skip some at any smaller size (a bigger file that looks worse), but Lanczos is good at enlarging.
SMALLEST = 0.5
# (the one thread is explained in card_input_args)
READ_ARGS = ["-hwaccel", "cuda", "-hwaccel_output_format", "cuda", "-threads", "1"]


class OnCard(str):
    """The name of a hardware encoder ("h264_nvenc") that gets its pictures on the card too."""


def card_reads(info: MediaInfo) -> bool:
    """Whether the card surely reads this video right."""
    return bool(
        not info.still and info.width and info.height and info.codec in CODECS
        and info.pixels == PIXELS and not info.full_range and not info.display_rotation)


def shrink_filters(size: tuple[int, int], target: tuple[int, int]) -> list[str]:
    """The card's filters that make a picture of `size` as small as `target`: in steps of at most
    a half, as it skips pixels in a bigger one."""
    steps = [target]
    while steps[0][0] < SMALLEST * size[0] or steps[0][1] < SMALLEST * size[1]:
        steps.insert(0, (min(2 * steps[0][0], size[0]), min(2 * steps[0][1], size[1])))
    return [f"scale_cuda={w}:{h}:interp_algo=bilinear:passthrough=0" for w, h in steps]


def next_way(encoder: Optional[str]) -> Optional[str]:
    """What to try when an export with `encoder` failed: the same encoder with the processor
    reading the video, then the processor alone (None)."""
    return str(encoder) if isinstance(encoder, OnCard) else None


def _card_can(edit: VideoEdit, info: MediaInfo) -> bool:
    """Whether the card can do all that `edit` asks: cuts, speed, crop, size and frame rate."""
    if edit.rotate or edit.flip or edit.reverse or edit.fade_in or edit.fade_out:
        return False
    if picture_filters(edit) or STABILIZE.get(edit.stabilize):
        return False
    if edit.speeds or edit.hides or edit.texts or edit.logo.file or edit.subtitles.file:
        return False
    geometry = plan_geometry(info.width, info.height, edit)
    if geometry.crop is None:  # bars or a blurred background
        return False
    width, height = geometry.crop[:2]
    return geometry.out_width >= SMALLEST * width and geometry.out_height >= SMALLEST * height


def with_card(encoder: Optional[str], edit: VideoEdit, info: MediaInfo) -> Optional[str]:
    """`encoder`, as an OnCard when the card can do the whole of this export."""
    if (encoder and encoder.endswith("_nvenc") and card_reads(info) and _card_can(edit, info)):
        return OnCard(encoder)
    return encoder


def _cut_off(geometry: Geometry) -> Optional[str]:
    """What the crop takes off, as the card's decoder is told it: top, bottom, left and right."""
    width, height, x, y = geometry.crop
    x, y = x // 2 * 2, y // 2 * 2  # as the crop filter does: colors are stored for pairs of pixels
    edges = (y, geometry.height - height - y, x, geometry.width - width - x)
    return "x".join(map(str, edges)) if any(edges) else None


def card_input_args(edit: VideoEdit, info: MediaInfo) -> list[str]:
    """The input options that have the card read the video, and crop it.

    One thread hands the card its work: each more keeps one of the few frames (32) that the card
    can have in hand, and with a thread for every core of a big processor it won't start."""
    args = list(READ_ARGS)
    edges = _cut_off(plan_geometry(info.width, info.height, edit))
    # No filter crops in the card's memory; its other decoder does it while reading.
    return [*args, "-c:v", f"{info.codec}_cuvid", "-crop", edges] if edges else args


def card_filters(
        edit: VideoEdit, info: MediaInfo, segments: list[Segment],
        fps: Optional[float | Fraction]) -> list[str]:
    """The picture's filters, from [0:v:0] to [v]: the same cuts, speed, frame rate and size as
    `clip_graph` gives, on frames that stay in the card's memory."""
    geometry = plan_geometry(info.width, info.height, edit)
    way = "bilinear" if geometry.out_width < geometry.crop[0] else "lanczos"
    # Frames are dropped before they are resized. Always a new picture (passthrough=0): the encoder
    # holds on to its last ones, and the decoder has only a few to lend.
    steps = tempo_filters(edit, info, fps) + [
        f"scale_cuda={geometry.out_width}:{geometry.out_height}:interp_algo={way}:passthrough=0",
        "setsar=1"
    ]
    return [
        *select_filters(
            "[0:v:0]", "[t0]", relative(segments), audio=False, tag="0", margin=frame_margin(
                info.fps)), f"[t0]{','.join(steps)}[v]"
    ]
