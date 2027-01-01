"""Updating the installed app: fetching the new installer in the background, making sure it is the
file that belongs to the release, and running it when the user says so.

Only a copy put there by the installer updates itself. The portable file, a copy run from source
and other systems show the download page, as before."""

from __future__ import annotations

import hashlib
import logging
import os
import subprocess
import sys
import threading
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from . import APP_NAME, REPO_URL, __version__
from .core.winproc import _NO_WINDOW
from .updates import Release, parse_version

log = logging.getLogger(__name__)

AUTO_KEY = "updateAutomatically"  # a setting: fetch new versions without being asked
MAX_INSTALLER = 400_000_000  # bytes; ours is under 100 MB
CHUNK = 256 * 1024
TIMEOUT = 20.0  # seconds without an answer
RUNNING_MUTEX = "FreeVideoEditor.Running"  # the installer waits until nobody holds it any more


class UpdateError(Exception):
    """The new version can't be fetched or started; the text is for the log."""


@dataclass(frozen=True)
class Asset:
    """The installer of a release."""
    url: str
    size: int
    sha256: str


def installer_of(data: dict) -> Optional[Asset]:
    """The installer in GitHub's description of a release, or None when there is none that can be
    checked. Its address is always one of this project's own downloads."""
    name = f"FreeVideoEditor-Setup-{str(data.get('tag_name')).strip().lstrip('vV')}.exe"
    for asset in data.get("assets") or []:
        if not isinstance(asset, dict) or asset.get("name") != name:
            continue
        url, size, digest = (asset.get(k) for k in ("browser_download_url", "size", "digest"))
        if (isinstance(url, str) and url.startswith(f"{REPO_URL}/releases/download/")
                and isinstance(size, int) and 0 < size <= MAX_INSTALLER and isinstance(digest, str)
                and digest.startswith("sha256:") and len(digest) == 71):
            return Asset(url, size, digest[7:].lower())
    return None


# ----- this copy of the app ------------------------------------------------------------------


def program_folder() -> Optional[Path]:
    """Where the installer put this copy, or None when it wasn't installed by it."""
    if sys.platform != "win32" or not getattr(sys, "frozen", False):
        return None
    folder = Path(sys.executable).resolve().parent
    return folder if (folder / "unins000.exe").is_file() else None


def for_all_users(folder: Path) -> bool:
    """Whether the copy in `folder` is everybody's on this PC (Windows then asks for permission to
    change it)."""
    own = os.environ.get("LOCALAPPDATA")
    if not own:
        return True
    return os.path.normcase(str(Path(own).resolve())) not in os.path.normcase(str(folder))


def updates_folder() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home())
    return Path(base) / APP_NAME / "updates"


_mutex = None  # held for as long as the app runs


def say_running() -> None:
    """Hold a name that the installer can see, so it waits until the app has closed."""
    global _mutex
    if sys.platform == "win32" and _mutex is None:
        import ctypes
        create = ctypes.windll.kernel32.CreateMutexW
        create.restype = ctypes.c_void_p
        _mutex = create(None, False, RUNNING_MUTEX)


# ----- fetching it ---------------------------------------------------------------------------


def _digest(path: Path) -> str:
    total = hashlib.sha256()
    with open(path, "rb") as file:
        while chunk := file.read(1 << 20):
            total.update(chunk)
    return total.hexdigest()


def is_intact(path: Path, asset: Asset) -> bool:
    """Whether `path` is exactly the file the release describes."""
    try:
        return path.stat().st_size == asset.size and _digest(path) == asset.sha256
    except OSError:
        return False


def fetch(
        release: Release, folder: Optional[Path] = None, cancel: Optional[threading.Event] = None,
        on_progress: Optional[Callable[[float], None]] = None,
        opener: Callable = urllib.request.urlopen) -> Path:
    """Download the installer of `release` (nothing happens when it is there already) and return
    it. What doesn't match the release is deleted. Raises UpdateError."""
    asset = release.installer
    if asset is None or parse_version(release.version) is None:
        raise UpdateError("the release has no installer that can be checked")
    folder = folder or updates_folder()
    target = folder / f"FreeVideoEditor-Setup-{release.version}.exe"
    part = target.with_suffix(".part")
    try:
        folder.mkdir(parents=True, exist_ok=True)
        for old in folder.iterdir():  # of earlier versions, or half a download
            if old != target and old.name.startswith("FreeVideoEditor-Setup-"):
                old.unlink(missing_ok=True)
        if is_intact(target, asset):
            return target
        target.unlink(missing_ok=True)
        request = urllib.request.Request(
            asset.url, headers={"User-Agent": f"{APP_NAME.replace(' ', '-')}/{__version__}"})
        done = 0
        with opener(request, timeout=TIMEOUT) as answer, open(part, "wb") as file:
            while chunk := answer.read(CHUNK):
                if cancel is not None and cancel.is_set():
                    raise UpdateError("cancelled")
                done += len(chunk)
                if done > asset.size:
                    raise UpdateError("the download is longer than the release says")
                file.write(chunk)
                if on_progress:
                    on_progress(done / asset.size)
        if not is_intact(part, asset):
            raise UpdateError("the download isn't the file the release describes")
        os.replace(part, target)
        log.info("Version %s is downloaded and checked", release.version)
        return target
    except (OSError, ValueError) as exc:
        raise UpdateError(str(exc)) from exc
    finally:
        try:
            part.unlink(missing_ok=True)
        except OSError:
            pass


# ----- installing it -------------------------------------------------------------------------


def install_command(installer: Path, everybody: bool, reopen: bool,
                    resume: Optional[dict] = None) -> list[str]:
    """Run the installer without questions: a small window shows how far it is. It waits for the
    app to close, and opens it again with `reopen`: on the same project (`{"project": id}`) or
    unsaved work (`{"work": file}`), as a restart does."""
    again = [f"/{kind.upper()}={value}"
             for kind, value in (resume or {}).items()] if reopen else []
    return [
        str(installer), "/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART",
        "/ALLUSERS" if everybody else "/CURRENTUSER", "/WAITFORAPP=1",
        *(["/REOPEN=1"] if reopen else []), *again
    ]


def start_install(
        installer: Path, release: Release, reopen: bool, resume: Optional[dict] = None,
        start: Callable = subprocess.Popen) -> None:
    """Start the installer, after one more look that it is still the right file. The app has to
    close right after this. Raises UpdateError."""
    folder = program_folder()
    if folder is None:
        raise UpdateError("this copy wasn't installed by the installer")
    if release.installer is None or not is_intact(installer, release.installer):
        raise UpdateError("the downloaded installer has changed")
    try:
        start(
            install_command(installer, for_all_users(folder), reopen, resume), close_fds=True,
            creationflags=_NO_WINDOW, cwd=str(installer.parent))
    except OSError as exc:
        raise UpdateError(str(exc)) from exc
