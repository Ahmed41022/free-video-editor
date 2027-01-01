"""Hiding a part of the picture (a face, a number plate, a name) for as long as it is there."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Optional

from ..core import MediaInfo
from ..i18n import N_

HIDE_MODES = {"blur": N_("Blur"), "blocks": N_("Blocks"), "black": N_("Black")}
MAX_HIDES = 50
SMALLEST_AREA = 0.01  # of the picture's width or height
# What is left of an area's shorter side before it is drawn large again. So few pixels can't be
# made readable by sharpening them, which a mild blur of big letters sometimes can.
PIXELS_LEFT = 7


@dataclass
class HideArea:
    """An area of the source's picture (turned upright, before any crop), as shares of its size,
    hidden between two moments of the source."""
    x: float = 0.4
    y: float = 0.4
    width: float = 0.2
    height: float = 0.2
    mode: str = "blur"  # a HIDE_MODES key
    start: float = 0.0
    end: Optional[float] = None  # None = to the end

    def shown_at(self, t: float) -> bool:
        return self.start <= t and (self.end is None or t < self.end)


def _pixels(area: HideArea, info: MediaInfo) -> tuple[int, int, int, int]:
    """Width, height, x and y in the picture: even numbers, never smaller than what was asked for
    and never outside."""
    left, top = int(area.x * info.width) // 2 * 2, int(area.y * info.height) // 2 * 2
    left, top = max(min(left, info.width - 4), 0), max(min(top, info.height - 4), 0)
    right = min(-(-(area.x + area.width) * info.width // 2) * 2, info.width // 2 * 2)
    bottom = min(-(-(area.y + area.height) * info.height // 2) * 2, info.height // 2 * 2)
    return max(int(right) - left, 4), max(int(bottom) - top, 4), left, top


def _cover(area: HideArea, w: int, h: int) -> str:
    """The filters that make an area of `w` x `h` unreadable."""
    shrink = max(min(w, h) / PIXELS_LEFT, 1.0)
    small = f"scale={max(round(w / shrink), 2)}:{max(round(h / shrink), 2)}:flags=area"
    if area.mode == "blocks":
        return f"{small},scale={w}:{h}:flags=neighbor"
    if area.mode == "black":
        return "drawbox=t=fill:c=black"
    return f"{small},scale={w}:{h}:flags=bicubic,gblur=sigma={max(shrink / 3, 0.5):.2f}"


def hide_filters(
        src: str, out: str, areas: list[HideArea], info: MediaInfo, base: float = 0.0,
        tag: str = "", at: Optional[float] = None) -> list[str]:
    """Filters that hide `areas` of `src`, whose time 0 is the source's time `base`. With `at` it
    is for one frame, the one at that moment."""
    if at is not None:
        areas = [area for area in areas if area.shown_at(at)]
    filters, current = [], src
    for n, area in enumerate(areas):
        w, h, x, y = _pixels(area, info)
        following = out if n == len(areas) - 1 else f"[hid{tag}_{n}]"
        when = ""
        if at is None and (area.start > base or area.end is not None):
            start = max(area.start - base, 0.0)
            when = f":enable='gte(t,{start:.3f})" + (
                f"*lt(t,{area.end - base:.3f})'" if area.end is not None else "'")
        filters += [
            f"{current}split=2[all{tag}_{n}][part{tag}_{n}]",
            f"[part{tag}_{n}]crop={w}:{h}:{x}:{y},{_cover(area, w, h)}[cover{tag}_{n}]",
            f"[all{tag}_{n}][cover{tag}_{n}]overlay={x}:{y}{when}{following}"
        ]
        current = following
    return filters


def load_hides(value: Any) -> Optional[list[HideArea]]:
    """Areas from saved data, or None if it isn't a list. A bad one is left out."""
    if not isinstance(value, (list, tuple)):
        return None
    areas = []
    for data in list(value)[:MAX_HIDES]:
        if not isinstance(data, dict):
            continue
        area = HideArea()
        numbers = {k: data.get(k) for k in ("x", "y", "width", "height", "start")}
        end = data.get("end")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not 0 <= v < 1e7
               for v in (*numbers.values(), *(() if end is None else (end, )))):
            continue
        for name, number in numbers.items():
            setattr(area, name, float(number))
        area.end = None if end is None else float(end)
        if area.width < SMALLEST_AREA or area.height < SMALLEST_AREA or max(
                area.x + area.width, area.y + area.height) > 1.001:
            continue
        if area.end is not None and area.end <= area.start:
            continue
        area.mode = data["mode"] if data.get("mode") in HIDE_MODES else "blur"
        areas.append(area)
    return areas


def dump_hides(areas: list[HideArea]) -> list[dict]:
    return [asdict(area) for area in areas]
