"""The Help menu: the log folder, reporting a problem, About."""

from __future__ import annotations

from PySide6.QtCore import QUrl
from PySide6.QtGui import QDesktopServices

from ... import diagnostics
from ...i18n import tr
from .. import dialogs


class HelpMixin:
    """Help menu actions."""

    def open_log_folder(self) -> None:
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(diagnostics.log_path().parent)))

    def problem_report_url(self) -> str:
        """The link that opens a new GitHub issue with this PC's details and the end of the log
        filled in."""
        return diagnostics.issue_url(
            diagnostics.system_lines(self.ffmpeg, self.gpu_encoders),
            diagnostics.recent_log_lines())

    def report_problem(self) -> None:
        """Open GitHub's new-issue page in the browser, once the user has seen what it will
        contain."""
        if dialogs.question(self, tr("Report a problem"), tr(
                "GitHub opens in your browser with a report filled in: the app and Windows "
                "versions and the end of the log, which can name files you worked on. Nothing "
                "is sent until you press Submit there. You need a GitHub account."),
                            tr("Open GitHub")):
            QDesktopServices.openUrl(QUrl(self.problem_report_url()))

    def show_about(self) -> None:
        dialogs.about(self)
