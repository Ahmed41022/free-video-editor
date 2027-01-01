"""Downloading what automatic captions need, from Settings: the work itself, which goes on when
the window is closed, and the row that shows it."""

from __future__ import annotations

import logging
import threading
import time
from pathlib import Path
from typing import Callable, Optional

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QHBoxLayout, QProgressBar, QPushButton, QVBoxLayout, QWidget

from ..core import ConversionCancelled
from ..i18n import isolate, join_parts, tr
from ..speech_models import MODELS, download_model, is_downloaded
from .parts import Note, faint, lead, repolish

log = logging.getLogger(__name__)

EVERY = 0.15  # seconds between two reports of how far it is
MEGABYTE = 1_048_576  # as in `SpeechModel.size_text`


class ModelDownloads(QObject):
    """Gets the models that were asked for, one after the other, in the background."""
    changed = Signal(str)  # the model whose state is another one now
    finished = Signal(str)  # it is on this PC now

    def __init__(self, parent: Optional[QObject] = None, download: Callable = download_model):
        super().__init__(parent)
        self._download = download
        self._lock = threading.Lock()
        self._asked: dict[str, threading.Event] = {}  # in order; the event stops it
        self._progress: dict[str, float] = {}  # of the one that is being downloaded
        self._problems: dict[str, str] = {}
        self._thread: Optional[threading.Thread] = None
        self._root: Optional[Path] = None

    def start(self, key: str, root: Optional[Path] = None) -> None:
        with self._lock:
            if key in self._asked:
                return
            self._root = root
            self._problems.pop(key, None)
            self._asked[key] = threading.Event()
            if self._thread is None:
                self._thread = threading.Thread(
                    target=self._work, name="model-download", daemon=True)
                self._thread.start()
        self.changed.emit(key)

    def cancel(self, key: str) -> None:
        """Stop it. What is here already is kept, so it carries on from there another time."""
        with self._lock:
            stop = self._asked.pop(key, None)
            self._progress.pop(key, None)
        if stop is not None:
            stop.set()
            self.changed.emit(key)

    def stop(self) -> None:
        """The app is closing."""
        for key in list(self._asked):
            self.cancel(key)

    def progress(self, key: str) -> Optional[float]:
        """How far it is, from 0 to 1; None when it isn't asked for."""
        with self._lock:
            return self._progress.get(key, 0.0) if key in self._asked else None

    def waiting(self, key: str) -> bool:
        """Whether another one comes first."""
        with self._lock:
            return key in self._asked and key not in self._progress

    def problem(self, key: str) -> str:
        return self._problems.get(key, "")

    def _work(self) -> None:
        while True:
            with self._lock:
                key = next(iter(self._asked), None)
                if key is None:
                    self._thread = None
                    return
                stop = self._asked[key]
                self._progress[key] = 0.0
            self._tell(self.changed, key)
            problem, done = "", False
            try:
                self._download(
                    MODELS[key], self._root, self._reporter(key, stop), cancel_event=stop)
                done = True
            except ConversionCancelled:
                pass
            except Exception as exc:  # said in the window, where it can be tried again
                log.info("Couldn't download the %s speech model: %s", key, exc)
                problem = str(exc) or tr("It didn't work, and the reason isn't known.")
            with self._lock:
                if self._asked.get(key) is stop:  # (not cancelled and asked for again meanwhile)
                    del self._asked[key]
                    self._progress.pop(key, None)
                    if problem:
                        self._problems[key] = problem
            self._tell(self.changed, key)
            if done and not stop.is_set():
                self._tell(self.finished, key)

    def _reporter(self, key: str, stop: threading.Event) -> Callable[[float, int, int], None]:
        last = 0.0

        def report(fraction: float, _done: int, _total: int) -> None:
            nonlocal last
            now = time.monotonic()
            with self._lock:
                if stop.is_set() or self._asked.get(key) is not stop:
                    return
                self._progress[key] = fraction
            if now - last >= EVERY:
                last = now
                self._tell(self.changed, key)

        return report

    @staticmethod
    def _tell(signal, key: str) -> None:
        try:
            signal.emit(key)
        except RuntimeError:  # the app has gone already
            pass


class ModelRow(QWidget):
    """One of them: what it is good for, whether it is here, and a button to get it, to stop that,
    or to delete it."""
    deleteRequested = Signal(str)

    def __init__(
            self, key: str, downloads: ModelDownloads, root: Optional[Path] = None,
            parent: Optional[QWidget] = None):
        super().__init__(parent)
        self.key, self.model, self.downloads, self.root = key, MODELS[key], downloads, root
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(16)
        words = QVBoxLayout()
        words.setSpacing(4)
        name = Note(join_parts([self.model.display_label, isolate(self.model.size_text)]))
        name.setObjectName("cardTitle")
        words.addWidget(lead(name))
        words.addWidget(faint(self.model.display_note))
        self.status = Note()
        words.addWidget(self.status)
        self.bar = QProgressBar()
        self.bar.setObjectName("thin")
        self.bar.setRange(0, 1000)
        self.bar.setTextVisible(False)
        self.bar.setFixedHeight(3)
        words.addWidget(self.bar)
        row.addLayout(words, 1)
        self.button = QPushButton()
        self.button.setAutoDefault(False)
        self.button.setMinimumWidth(96)
        self.button.clicked.connect(self._pressed)
        row.addWidget(self.button)
        downloads.changed.connect(self._changed)
        self.refresh()

    def _changed(self, key: str) -> None:
        if key == self.key:
            self.refresh()

    def _pressed(self) -> None:
        if self.downloads.progress(self.key) is not None:
            self.downloads.cancel(self.key)
        elif is_downloaded(self.model, self.root):
            self.deleteRequested.emit(self.key)
        else:
            self.downloads.start(self.key, self.root)

    def refresh(self) -> None:
        far = self.downloads.progress(self.key)
        problem = self.downloads.problem(self.key)
        here = far is None and is_downloaded(self.model, self.root)
        kind = "muted"
        if far is not None:
            if self.downloads.waiting(self.key):
                text = tr("Waiting")
            else:
                total = self.model.total_bytes / MEGABYTE
                text = join_parts(
                    [
                        tr("Downloading… {percent}", percent=isolate(f"{far:.0%}")),
                        tr("{done} of {total} MB", done=round(far * total), total=round(total))
                    ])
            does = tr("Cancel")
        elif here:
            text, kind, does = tr("On this PC"), "good", tr("Delete")
        else:
            text, does = problem, tr("Try again") if problem else tr("Download")
            kind = "error" if problem else "muted"
        self.status.setText(text)
        self.status.setVisible(bool(text))
        if self.status.objectName() != kind:
            self.status.setObjectName(kind)
            repolish(self.status)
        self.bar.setVisible(far is not None)
        self.bar.setValue(round((far or 0.0) * 1000))
        self.button.setText(does)
        self.button.setAccessibleName(f"{does}: {self.model.display_label}")
