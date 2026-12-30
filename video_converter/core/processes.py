"""Starting and stopping ffmpeg and anything it starts."""

from __future__ import annotations

import logging
import os
import signal
import subprocess
import sys
import time
from typing import Optional

from ..i18n import tr
from .errors import ConversionError
from .winproc import (
    _NO_WINDOW, SETTLE_SECONDS, ProcessJob, physical_memory, resume_processes, set_priority_class,
    suspend_processes, working_set,
)

log = logging.getLogger(__name__)

BELOW_NORMAL_PRIORITY = 0x4000  # Windows' BELOW_NORMAL_PRIORITY_CLASS
NORMAL_PRIORITY = 0x20  # and its NORMAL_PRIORITY_CLASS
BACKGROUND_NICENESS = 5  # about the same elsewhere


def start_process(cmd: list[str], background: bool = False, **kwargs) -> subprocess.Popen:
    """`subprocess.Popen(cmd, **kwargs)`, with the process put in its own job on Windows (see
    ProcessJob). A program that can't be started (not there, or a command line longer than Windows
    allows) is a ConversionError with a message to show. A `background` process gives way to
    everything else that wants the processor (the window, and the video being played)."""
    if background and sys.platform == "win32":
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | BELOW_NORMAL_PRIORITY
    try:
        proc = subprocess.Popen(cmd, **kwargs)
    except OSError as exc:
        log.error("Couldn't start %s: %s", cmd[0] if cmd else "?", exc)
        if getattr(exc, "winerror", None) == 206 or len(subprocess.list2cmdline(cmd)) > 32000:
            raise ConversionError(
                tr(
                    "This export is too complicated to start (too many cuts or texts at once). "
                    "Try fewer, or export in parts.")) from exc
        raise ConversionError(tr("Couldn't start ffmpeg: {error}", error=exc)) from exc
    if background and sys.platform != "win32":
        try:
            os.setpriority(os.PRIO_PROCESS, proc.pid, BACKGROUND_NICENESS)
        except OSError:
            pass  # it is over already, or not allowed: it just runs as usual
    job = ProcessJob.create()
    if job is not None and not job.add(proc):
        job.close()
        job = None
    proc.fve_job = job  # type: ignore[attr-defined]
    proc.fve_background = background  # type: ignore[attr-defined]
    return proc


def set_background(proc: subprocess.Popen, background: bool) -> None:
    """Make `proc`, started with `start_process`, a background process or a usual one from now on.
    Only on Windows, where a background process gets nothing at all while others use every
    processor core. Elsewhere it still gets a share, and may not be given more of it later."""
    if getattr(proc, "fve_background", background) == background or proc.poll() is not None:
        return
    proc.fve_background = background  # type: ignore[attr-defined]
    if sys.platform == "win32":
        job: Optional[ProcessJob] = getattr(proc, "fve_job", None)
        set_priority_class(
            (job.pids() if job is not None else []) or [proc.pid],
            BELOW_NORMAL_PRIORITY if background else NORMAL_PRIORITY)


def _descendants(pid: int) -> list[int]:
    """The ids of everything `pid` started, and what those started (Linux; elsewhere none)."""
    parents: dict[int, list[int]] = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return []
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", encoding="utf-8", errors="replace") as stat:
                # "pid (name) state ppid ...": the name may hold spaces and brackets
                parent = int(stat.read().rpartition(")")[2].split()[1])
        except (OSError, ValueError, IndexError):
            continue
        parents.setdefault(parent, []).append(int(name))
    found, queue = [], [pid]
    while queue:
        for child in parents.get(queue.pop(), []):
            found.append(child)
            queue.append(child)
    return found


_memory_failed = False  # a failed measurement is logged once, not every time


def _measure_failed(what: str, exc: Exception) -> int:
    global _memory_failed
    if not _memory_failed:
        _memory_failed = True
        log.warning("Couldn't measure %s (counted as 0): %s", what, exc)
    return 0


def process_memory(proc: subprocess.Popen) -> int:
    """The memory in bytes that `proc` and everything it started hold in RAM (the working set on
    Windows, the resident size on Linux). 0 when it can't be measured: that is logged once, and
    never an error."""
    try:
        if sys.platform == "win32":
            job: Optional[ProcessJob] = getattr(proc, "fve_job", None)
            pids = job.pids() if job is not None else []
            return working_set(pids or [proc.pid])
        page = os.sysconf("SC_PAGE_SIZE")
        total = 0
        for pid in [proc.pid] + _descendants(proc.pid):
            try:
                with open(f"/proc/{pid}/statm", encoding="utf-8") as statm:
                    total += int(statm.read().split()[1]) * page
            except (OSError, ValueError, IndexError):
                continue  # gone since the list was made
        return total
    except (OSError, ValueError, AttributeError) as exc:
        return _measure_failed("the memory of a process", exc)


def total_memory() -> int:
    """The PC's physical memory in bytes, or 0 when it can't be read (logged once)."""
    try:
        if sys.platform == "win32":
            return physical_memory()
        return os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")
    except (OSError, ValueError, AttributeError) as exc:
        return _measure_failed("the PC's memory", exc)


def pause_process(proc: subprocess.Popen) -> bool:
    """Freeze `proc` and anything it started, so that it uses no processor time and writes
    nothing, and `resume_process` carries on from the same point. On Windows every process in
    the job is suspended (an ffmpeg behind a launcher or shim is a different process from the one
    started); elsewhere SIGSTOP goes to the process and what it started. A frozen process can
    still be ended with `stop_process`. Returns whether it is frozen."""
    if proc.poll() is not None:
        return False
    if getattr(proc, "fve_frozen", None) is not None:
        return True
    job: Optional[ProcessJob] = getattr(proc, "fve_job", None)
    if job is not None and job.suspend():
        proc.fve_frozen = job  # type: ignore[attr-defined]
        return True
    if sys.platform == "win32":
        held = suspend_processes([proc.pid])
        proc.fve_frozen = held  # type: ignore[attr-defined]
        return bool(held)
    frozen: list[int] = []
    seen: set[int] = set()
    # (again until nothing new has turned up, as in ProcessJob.suspend)
    while new := [pid for pid in [proc.pid] + _descendants(proc.pid) if pid not in seen]:
        seen.update(new)
        for pid in new:
            try:
                os.kill(pid, signal.SIGSTOP)
                frozen.append(pid)
            except OSError:
                pass
        time.sleep(SETTLE_SECONDS)
    proc.fve_frozen = frozen  # type: ignore[attr-defined]
    return bool(frozen)


def resume_process(proc: subprocess.Popen) -> None:
    """Let a process frozen by `pause_process` run again."""
    frozen = getattr(proc, "fve_frozen", None)
    if frozen is None:
        return
    proc.fve_frozen = None  # type: ignore[attr-defined]
    if isinstance(frozen, ProcessJob):
        frozen.resume()
    elif sys.platform == "win32":
        resume_processes(frozen)
    else:
        for pid in frozen:
            try:
                os.kill(pid, signal.SIGCONT)
            except OSError:
                pass


def stop_process(proc: subprocess.Popen) -> None:
    """Stop `proc` and anything it started. An ffmpeg found through a launcher (a Chocolatey or
    Scoop shim, say) is only the launcher: ending it alone leaves the real ffmpeg running with its
    files open. A process started with `start_process` is in a job, which ends all of them at once;
    any other one on Windows has its whole tree ended with taskkill."""
    job: Optional[ProcessJob] = getattr(proc, "fve_job", None)
    if job is not None and job.terminate():
        try:
            proc.wait(timeout=1.0)
            if job.wait_until_empty(timeout=2.0):
                return
        except subprocess.TimeoutExpired:
            pass  # something got out of the job: do it the slow way
    if sys.platform == "win32":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"], capture_output=True,
                stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass
    if proc.poll() is None:
        if sys.platform != "win32":
            for pid in _descendants(proc.pid):  # a launcher's ffmpeg must not be left running
                try:
                    os.kill(pid, signal.SIGKILL)
                except OSError:
                    pass
        proc.kill()
