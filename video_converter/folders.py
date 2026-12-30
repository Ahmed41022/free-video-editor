"""Finding the videos and audio files of a folder, with its subfolders if wanted, and choosing
among them by name."""

from __future__ import annotations

import logging
import os
import re
import stat
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from .core import AUDIO_EXTENSIONS, VIDEO_EXTENSIONS, is_media_file

log = logging.getLogger(__name__)

SEPARATORS = re.compile("[,;\u060c\u061b\n]")  # commas and semicolons, the Arabic ones too
JUNCTION = 0xA0000003  # Windows' tag of a folder that only points to another one


@dataclass
class FolderFiles:
    """What was found in a folder."""

    files: list[Path] = field(default_factory=list)
    unreadable: list[Path] = field(default_factory=list)  # folders that couldn't be opened


def _is_plain_folder(entry: os.DirEntry) -> bool:
    """Whether to look inside `entry`: a folder that is neither hidden (the recycle bin is) nor a
    link to somewhere else, which could lead back to a folder it is in."""
    if not entry.is_dir(follow_symlinks=False) or entry.name.startswith("."):
        return False
    info = entry.stat(follow_symlinks=False)
    hidden = getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_HIDDEN
    return not hidden and getattr(info, "st_reparse_tag", 0) != JUNCTION


def find_media(
        folder: Path, subfolders: bool = False, cancelled: Callable[[], bool] = lambda: False,
        on_found: Optional[Callable[[int], None]] = None) -> FolderFiles:
    """The videos and audio files in `folder`, by name; with `subfolders`, then those of each
    folder inside it, however deep. A folder that can't be opened is noted and passed over.
    `on_found(count)` hears how many there are after each folder that has some. Once `cancelled()`
    is true it stops, with what it has."""
    found = FolderFiles()
    waiting = [Path(folder)]
    while waiting and not cancelled():
        current = waiting.pop()
        files, inside = [], []
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if cancelled():
                        break
                    path = Path(entry.path)
                    try:
                        if is_media_file(path) and entry.is_file():
                            files.append(path)
                        elif subfolders and _is_plain_folder(entry):
                            inside.append(path)
                    except OSError:  # it went away, or its drive did
                        log.info("Couldn't look at %s", path, exc_info=True)
        except OSError as exc:
            log.warning("Couldn't open the folder %s: %s", current, exc)
            found.unreadable.append(current)
        found.files += sorted(files)
        waiting += sorted(inside, reverse=True)  # the last one is looked at first
        if files and on_found is not None:
            on_found(len(found.files))
    return found


def _plain(text: str) -> str:
    """`text` for comparing: capital letters don't matter, nor how an accent is stored."""
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())


def _pattern(word: str) -> re.Pattern:
    """A test for one piece of a filter. A plain one may be anywhere in the name; one with * (any
    text) or ? (any one character) describes the whole name, whose ending (".mp4") may be left
    out."""
    if "*" not in word and "?" not in word:
        return re.compile(re.escape(word))
    parts = {"*": ".*", "?": "."}
    ending = "" if word.endswith(VIDEO_EXTENSIONS + AUDIO_EXTENSIONS) else r"(\.[^.]*)?"
    body = "".join(parts.get(c, re.escape(c)) for c in word)
    return re.compile(rf"\A{body}{ending}\Z", re.DOTALL)


class NameFilter:
    """Which file names to take: those with any of the `include` pieces (every name, when there are
    none) and none of the `exclude` ones. Both are typed text, its pieces separated by commas."""

    def __init__(self, include: str = "", exclude: str = ""):
        self.include = self._patterns(include)
        self.exclude = self._patterns(exclude)

    @staticmethod
    def _patterns(text: str) -> list[re.Pattern]:
        words = (_plain(word.strip()) for word in SEPARATORS.split(text))
        return [_pattern(word) for word in words if word]

    def __bool__(self) -> bool:
        return bool(self.include or self.exclude)

    def matches(self, path: Path) -> bool:
        name = _plain(path.name)
        return (not self.include or any(p.search(name) for p in self.include)) \
            and not any(p.search(name) for p in self.exclude)
