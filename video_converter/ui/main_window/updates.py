"""Looking for a newer version, and the banner that tells about it."""

from __future__ import annotations

import logging
import threading
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QWidget

from ... import autoupdate, updates
from ...i18n import tr

log = logging.getLogger(__name__)


class UpdatesMixin:
    """Checking for a newer version."""

    def _build_update_banner(self) -> None:
        """A small line in the top bar when a newer version is out. It never blocks anything."""
        self.update_ready: Optional[Path] = None  # the new version's installer, checked
        self._update_cancel = threading.Event()
        self.update_banner = QWidget()
        row = QHBoxLayout(self.update_banner)
        row.setContentsMargins(0, 0, 4, 0)
        row.setSpacing(2)
        self.update_label = QLabel()
        self.update_label.setObjectName("muted")
        self.update_download = QPushButton(tr("Download"))
        self.update_download.setToolTip(tr("Open the download page in your browser"))
        self.update_download.clicked.connect(self._download_update)
        self.update_restart = QPushButton(tr("Restart now"))
        self.update_restart.setToolTip(
            tr("Installs it and opens the app again with the same work. It takes about a minute."))
        self.update_restart.clicked.connect(self.install_update)
        self.update_skip = QPushButton(tr("Not now"))
        self.update_skip.clicked.connect(self._skip_update)
        for button in (self.update_download, self.update_restart, self.update_skip):
            button.setObjectName("link")
        for widget in (self.update_label, self.update_download, self.update_restart,
                       self.update_skip):
            row.addWidget(widget)
        self.update_slot.addWidget(self.update_banner)
        self.update_banner.hide()

    def set_auto_update(self, on: bool) -> None:
        """Get new versions by itself, or only say that there is one."""
        self.store.setValue(autoupdate.AUTO_KEY, on)
        if not on:
            self._update_cancel.set()
        elif self.update_release is not None and self.update_ready is None:
            self._fetch_update(self.update_release)

    def set_check_updates(self, on: bool) -> None:
        """The Help menu's switch: look for a newer version once a day, or never."""
        if on == self.check_updates:
            return
        self.check_updates = on
        self.store.setValue(updates.ENABLED_KEY, on)
        if not on:
            self.update_banner.hide()

    def start_update_check(self, fetch=None) -> None:
        """Look for a newer version in the background (at most once a day, and never if the Help
        menu's switch is off). Whatever goes wrong is only logged. `fetch` stands in for the
        request in tests."""
        if not self.check_updates or self.closed:
            return
        last = self.store.value(updates.LAST_CHECK_KEY, 0.0)
        skipped = self._saved_text(updates.SKIPPED_KEY)
        try:
            last = float(last)
        except (TypeError, ValueError):
            last = 0.0
        # The check works on a copy of the settings: only this thread touches the real ones.
        copy = updates.MemoryStore(
            {
                updates.ENABLED_KEY: True,
                updates.LAST_CHECK_KEY: last,
                updates.SKIPPED_KEY: skipped
            })

        def work() -> None:
            release = updates.check_for_update(copy, fetch)
            made = copy.values[updates.LAST_CHECK_KEY]
            self.signals.updateChecked.emit(made if made != last else None, release)

        threading.Thread(target=work, name="update-check", daemon=True).start()

    def _on_update_checked(self, made, release) -> None:
        if self.closed:
            return
        if made is not None:
            self.store.setValue(updates.LAST_CHECK_KEY, made)
        if release is not None and self.check_updates:
            self.update_release = release
            if self._updates_itself(release):
                self._fetch_update(release)
            else:
                self._offer_download(release)

    def _updates_itself(self, release) -> bool:
        """Whether this copy can install `release` (the portable one can't) and may."""
        return (
            self.auto_update_action.isChecked() and release.installer is not None
            and autoupdate.program_folder() is not None)

    def _offer_download(self, release) -> None:
        self.update_label.setText(tr("Version {version} is out", version=release.version))
        self.update_download.show()
        self.update_restart.hide()
        self.update_skip.setToolTip(tr("Don't mention this version again"))
        self.update_banner.show()

    def _fetch_update(self, release, fetch=autoupdate.fetch) -> None:
        """Download and check the new version in the background."""
        self._update_cancel = cancel = threading.Event()

        def work() -> None:
            installer = None
            try:
                installer = fetch(release, cancel=cancel)
            except autoupdate.UpdateError as exc:
                log.info("Version %s couldn't be downloaded: %s", release.version, exc)
            if not self.closed:
                self.signals.updateFetched.emit(release, installer)

        threading.Thread(target=work, name="update-download", daemon=True).start()

    def _on_update_fetched(self, release, installer: Optional[Path]) -> None:
        if self.closed or not self.auto_update_action.isChecked():
            return
        if installer is None:  # tried again another day
            return
        self.update_ready = installer
        self.update_label.setText(tr("Version {version} is ready", version=release.version))
        self.update_download.hide()
        self.update_restart.show()
        self.update_skip.setText(tr("When I close the app"))
        self.update_skip.setToolTip(tr("It is installed when you close the app"))
        self.update_banner.show()

    def install_update(self) -> None:
        """Install the new version now: save the work, start the installer, and close. The
        installer waits for that, and opens the app again on the same work."""
        if self.update_ready is None:
            return
        if self.queue.busy:
            self.statusBar().showMessage(
                tr(
                    "Something is still exporting. The new version is installed when you close "
                    "the app."), 6000)
            self.update_banner.hide()
            return
        resume = self._hand_over_work()
        if resume is False:
            return
        try:
            autoupdate.start_install(self.update_ready, self.update_release, True, resume)
        except autoupdate.UpdateError as exc:
            log.warning("The new version couldn't be installed: %s", exc)
            self._work_handed_over = False
            self.update_ready = None
            self._offer_download(self.update_release)
            return
        self.update_ready = None
        self._restarting = True
        if not self.close():
            self._restarting = False
            self._work_handed_over = False

    def _install_on_close(self) -> None:
        """The app is closing: install the new version that is ready, without opening it again."""
        self._update_cancel.set()
        installer, self.update_ready = self.update_ready, None
        if installer is None or self._restarting or not self.auto_update_action.isChecked():
            return
        try:
            autoupdate.start_install(installer, self.update_release, False)
        except autoupdate.UpdateError as exc:
            log.warning("The new version couldn't be installed: %s", exc)

    def _download_update(self) -> None:
        if self.update_release is not None:
            QDesktopServices.openUrl(QUrl(self.update_release.url))
        self.update_banner.hide()

    def _skip_update(self) -> None:
        if self.update_release is not None and self.update_ready is None:
            self.store.setValue(updates.SKIPPED_KEY, self.update_release.version)
        self.update_banner.hide()
