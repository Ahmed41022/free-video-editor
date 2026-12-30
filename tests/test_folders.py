"""Adding folders: looking in the subfolders, choosing files by name, and the window that asks.
The window tests run without a visible window and are skipped when PySide6 isn't installed."""

import os
import subprocess
import sys
import tempfile
import threading
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("VIDEO_EDITOR_NO_GPU_SEARCH", "1")  # see tests/__init__.py
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia*=false")

try:
    from PySide6.QtCore import QEvent, QMimeData, QPointF, QSettings, Qt, QUrl
    from PySide6.QtGui import QDropEvent
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialog, QFileDialog
except ImportError:  # pragma: no cover - depends on the environment
    QApplication = None

from video_converter import folders, i18n  # noqa: E402
from video_converter.core import find_ffmpeg  # noqa: E402
from video_converter.folders import NameFilter, find_media  # noqa: E402

from tests.test_ui import pump  # noqa: E402

FFMPEG = find_ffmpeg()
TIMEOUT = 30
FILES = (
    "b.mp4", "a.mp3", "notes.txt", "c.part.mp4", "day 2/match.mp4", "day 1/Match_final.MP4",
    "day 1/deep/er/song.wav", "day 1/match (phone-ready).mp4", "empty/readme.md",
    ".hidden/secret.mp4")
TOP = ["a.mp3", "b.mp4"]
ALL = TOP + [
    "day 1/Match_final.MP4", "day 1/match (phone-ready).mp4", "day 1/deep/er/song.wav",
    "day 2/match.mp4"
]


def make_tree(root: Path) -> Path:
    for name in FILES:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"")
    return root


class TreeCase(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = make_tree(Path(tmp.name) / "videos")

    def names(self, files, root=None):
        return [path.relative_to(root or self.root).as_posix() for path in files]


class FindMediaTests(TreeCase):

    def test_only_the_folder_itself_unless_asked(self):
        self.assertEqual(self.names(find_media(self.root).files), TOP)

    def test_subfolders_however_deep_each_after_the_folder_it_is_in(self):
        self.assertCountEqual(self.names(find_media(self.root, True).files), ALL)
        found = self.names(find_media(self.root, True).files)
        self.assertEqual(found[:2], TOP)
        self.assertEqual(found[-1], "day 2/match.mp4")
        self.assertEqual(found[-2], "day 1/deep/er/song.wav")

    @unittest.skipUnless(sys.platform == "win32", "Windows marks hidden folders")
    def test_a_folder_windows_hides_is_passed_over(self):
        subprocess.run(["attrib", "+h", str(self.root / "day 1")], check=True)
        self.assertEqual(self.names(find_media(self.root, True).files), TOP + ["day 2/match.mp4"])

    def test_a_link_back_to_the_folder_does_not_go_round_in_circles(self):
        link = self.root / "day 2" / "loop"
        if sys.platform == "win32":
            subprocess.run(
                ["cmd", "/c", "mklink", "/J",
                 str(link), str(self.root)], check=True, capture_output=True)
            self.addCleanup(os.rmdir, link)  # only the link, before the folder is removed
        else:
            link.symlink_to(self.root, target_is_directory=True)
        self.assertCountEqual(self.names(find_media(self.root, True).files), ALL)

    def test_a_folder_that_cannot_be_opened_is_noted_and_the_rest_is_found(self):
        real, locked = os.scandir, self.root / "day 1"

        def scandir(path):
            if Path(path) == locked:
                raise PermissionError("no")
            return real(path)

        with mock.patch.object(folders.os, "scandir", scandir), \
                self.assertLogs("video_converter.folders", "WARNING"):
            found = find_media(self.root, True)
        self.assertEqual(self.names(found.files), TOP + ["day 2/match.mp4"])
        self.assertEqual(found.unreadable, [locked])

    def test_a_folder_that_is_gone_gives_nothing(self):
        with self.assertLogs("video_converter.folders", "WARNING"):
            found = find_media(self.root / "nowhere")
        self.assertEqual((found.files, len(found.unreadable)), ([], 1))

    def test_it_says_how_far_it_is_and_stops_when_told(self):
        counts = []
        find_media(self.root, True, on_found=counts.append)
        self.assertEqual(counts, [2, 4, 5, 6])
        counts.clear()
        found = find_media(self.root, True, lambda: bool(counts), counts.append)
        self.assertEqual(self.names(found.files), TOP)


class NameFilterTests(unittest.TestCase):

    def check(self, include, exclude, yes=(), no=()):
        wanted = NameFilter(include, exclude)
        for name in yes:
            self.assertTrue(wanted.matches(Path("folder") / name), name)
        for name in no:
            self.assertFalse(wanted.matches(Path("folder") / name), name)

    def test_nothing_typed_takes_everything(self):
        for text in ("", "  ", " , ,; "):
            self.assertFalse(NameFilter(text, text))
            self.check(text, text, yes=["a.mp4", "ب.mp3"])
        self.assertTrue(NameFilter("", "x"))

    def test_text_anywhere_in_the_name_in_any_case(self):
        self.check("Match", "", yes=["my MATCH 1.mp4", "rematch.mov"], no=["game.mp4"])

    def test_one_of_several_words_is_enough(self):
        for text in ("cat, dog", "cat;dog", "cat، dog", ",cat,,dog,"):
            self.check(text, "", yes=["cat.mp4", "hotdog.mp4"], no=["bird.mp4"])

    def test_leaving_out_wins_over_taking(self):
        self.check(
            "match", "(phone-ready), test", yes=["match.mp4"],
            no=["match (phone-ready).mp4", "Test match.mp4", "other.mp4"])

    def test_a_pattern_describes_the_whole_name_with_or_without_the_ending(self):
        self.check("*_final", "", yes=["a_final.mp4"], no=["a_final2.mp4"])
        self.check("*.mov", "", yes=["a.MOV"], no=["a.mov.mp4"])
        self.check("day ?", "", yes=["day 1.mp4"], no=["day 12.mp4", "my day 1.mp4"])

    def test_signs_that_mean_something_in_patterns_elsewhere_are_plain_text(self):
        self.check("[1080p]", "", yes=["clip [1080p].mp4"], no=["clip 1.mp4"])
        self.check("*[a]*", "", yes=["x [a] y.mp4"], no=["xay.mp4"])
        self.check("a.b+(c", "", yes=["a.b+(c.mp4"], no=["aXbb(c.mp4"])

    def test_only_the_file_name_counts_not_its_folder(self):
        self.check("folder", "", no=["a.mp4"])
        self.check("", "folder", yes=["a.mp4"])

    def test_an_accent_matches_however_it_is_stored(self):
        for typed, stored in (("NFC", "NFD"), ("NFD", "NFC")):
            self.check(
                unicodedata.normalize(typed, "CAFÉ"), "",
                yes=[unicodedata.normalize(stored, "café.mp4")])


def setUpModule():
    global app
    if QApplication is not None:
        app = QApplication.instance() or QApplication([])


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class FolderDialogTests(TreeCase):

    def open(self, *roots, subfolders=False, wait=True):
        from video_converter.ui.folder_dialog import FolderDialog
        dialog = FolderDialog(list(roots) or [self.root], subfolders)
        self.addCleanup(dialog.deleteLater)
        self.addCleanup(dialog.reject)
        if wait:
            self.wait(dialog)
        return dialog

    def wait(self, dialog):
        self.assertTrue(pump(TIMEOUT, lambda: dialog.found is not None), "it never finished")

    def test_it_lists_the_folder_and_then_the_subfolders_too(self):
        dialog = self.open()
        self.assertEqual(self.names(dialog.files), TOP)
        self.assertEqual(dialog.names.stringList(), TOP)
        self.assertEqual(dialog.add_button.text(), "Add 2 files")
        dialog.subfolders_box.setChecked(True)
        self.assertFalse(dialog.add_button.isEnabled())  # not with half of the files
        self.wait(dialog)
        self.assertCountEqual(self.names(dialog.files), ALL)
        self.assertIn(str(Path("day 2/match.mp4")), dialog.names.stringList())
        self.assertEqual(dialog.count_label.text(), "Files found: 6")
        dialog.subfolders_box.setChecked(False)
        self.wait(dialog)
        self.assertEqual(self.names(dialog.files), TOP)

    def test_typing_names_narrows_the_list_at_once(self):
        dialog = self.open(subfolders=True)
        QTest.keyClicks(dialog.include_edit, "match")
        self.assertEqual(len(dialog.files), 3)
        QTest.keyClicks(dialog.exclude_edit, "phone-ready, final")
        self.assertEqual(self.names(dialog.files), ["day 2/match.mp4"])
        self.assertEqual(dialog.count_label.text(), "Files that match: 1 of 6")
        self.assertEqual(dialog.add_button.text(), "Add 1 file")
        dialog.include_edit.setText("nothing like it")
        self.assertFalse(dialog.add_button.isEnabled())
        dialog.accept()  # Enter in a box: there is nothing to add
        self.assertEqual(dialog.result(), QDialog.DialogCode.Rejected)

    def test_the_names_typed_stay_when_the_subfolders_are_added(self):
        dialog = self.open()
        dialog.include_edit.setText("match")
        self.assertEqual(dialog.files, [])
        dialog.subfolders_box.setChecked(True)
        self.wait(dialog)
        self.assertEqual(len(dialog.files), 3)

    def test_an_empty_folder_says_where_the_files_may_be(self):
        dialog = self.open(self.root / "empty")
        self.assertIn("subfolders", dialog.count_label.text())
        self.assertFalse(dialog.add_button.isEnabled())
        dialog.subfolders_box.setChecked(True)
        self.wait(dialog)
        self.assertEqual(dialog.count_label.text(), "No video or audio files here.")

    def test_a_folder_that_cannot_be_opened_is_mentioned(self):
        with self.assertLogs("video_converter.folders", "WARNING"):
            dialog = self.open(self.root / "nowhere")
        self.assertIn("couldn't be opened: 1", dialog.count_label.text())

    def test_a_folder_inside_another_is_not_counted_twice(self):
        dialog = self.open(self.root, self.root / "day 1", subfolders=True)
        self.assertCountEqual(self.names(dialog.files), ALL)
        self.assertIn(str(Path("videos/b.mp4")), dialog.names.stringList())

    def test_a_search_given_up_changes_nothing_and_ends(self):
        started, go_on, ended = threading.Event(), threading.Event(), threading.Event()

        def slow(folder, subfolders, cancelled, on_found):
            if not subfolders:
                return find_media(folder)
            started.set()
            go_on.wait(TIMEOUT)
            self.stopped = cancelled()
            on_found(99)
            ended.set()
            return find_media(folder, True)

        with mock.patch("video_converter.ui.folder_dialog.find_media", slow):
            dialog = self.open(subfolders=True, wait=False)
            self.assertTrue(started.wait(TIMEOUT))
            dialog.subfolders_box.setChecked(False)
            self.wait(dialog)
            go_on.set()
            self.assertTrue(ended.wait(TIMEOUT))
            pump(0.2)
        self.assertTrue(self.stopped)
        self.assertEqual(self.names(dialog.files), TOP)
        self.assertEqual(dialog.count_label.text(), "Files found: 2")

    def test_closing_stops_the_search(self):
        dialog = self.open(wait=False)
        cancel = dialog._cancel
        dialog.reject()
        self.assertTrue(cancel.is_set())

    def test_it_is_in_arabic(self):
        from tests.test_i18n import english_words, visible_texts
        self.addCleanup(i18n.set_language, i18n.language())
        i18n.set_language("ar")
        dialog = self.open(subfolders=True)
        for state in ("", "match", "nothing like it"):
            dialog.include_edit.setText(state)
            left = [
                text for _, text in visible_texts(dialog) if english_words(
                    text, ("videos", "final", "match", "nothing like it", str(self.root)))
            ]
            self.assertEqual(left, [])


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class AddFolderTests(TreeCase):

    def setUp(self):
        super().setUp()
        from video_converter.ui.main_window import MainWindow
        self.ini = self.root.parent / "settings.ini"
        with mock.patch("video_converter.gpu.detect_encoders", return_value=()), \
                mock.patch("video_converter.gpu.gpu_name", return_value=None):
            self.window = MainWindow(FFMPEG, QSettings(str(self.ini), QSettings.Format.IniFormat))
        # The files here are empty: nothing is to be read from them.
        patcher = mock.patch.object(self.window.loader, "submit")
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window.show()
        self.asked = []  # what the window that asks started with

    def tearDown(self):
        self.window.close()
        self.window.loader.shutdown(wait=True)
        self.window.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pump(0.1)

    def answer(self, subfolders=None, include="", exclude="", ok=True):
        """Stand in for the user in the window that asks."""

        def fake_exec(dialog):
            self.asked.append((dialog.folders, dialog.subfolders))
            if subfolders is not None:
                dialog.subfolders_box.setChecked(subfolders)
            dialog.include_edit.setText(include)
            dialog.exclude_edit.setText(exclude)
            self.assertTrue(pump(TIMEOUT, lambda: dialog.found is not None))
            dialog.accept() if ok else dialog.reject()
            return dialog.result()

        return mock.patch("video_converter.ui.folder_dialog.FolderDialog.exec", fake_exec)

    def choose(self, **answers):
        with mock.patch.object(QFileDialog, "getExistingDirectory", return_value=str(self.root)), \
                self.answer(**answers):
            self.window.folder_action.trigger()

    def listed(self):
        return self.names(item.path for item in self.window.items)

    def test_add_folder_adds_what_was_chosen_and_remembers_the_subfolders(self):
        self.choose(subfolders=True, include="match", exclude="phone-ready")
        self.assertEqual(self.listed(), ["day 1/Match_final.MP4", "day 2/match.mp4"])
        self.choose()  # the names start empty again, so no old filter hides files
        self.assertEqual([subfolders for _, subfolders in self.asked], [False, True])
        self.assertCountEqual(self.listed(), ALL)  # and nothing twice

    def test_cancelling_adds_and_remembers_nothing(self):
        self.choose(subfolders=True, ok=False)
        self.assertEqual(self.window.items, [])
        self.assertIsNone(self.window.store.value("folderSubfolders"))

    def drop(self, *paths):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        self.window.dropEvent(
            QDropEvent(
                QPointF(50, 50), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.NoModifier))

    def test_a_dropped_folder_asks_too_once_the_drop_is_over(self):
        with self.answer(subfolders=True):
            self.drop(self.root / "b.mp4", self.root / "day 1")
            self.assertEqual(self.asked, [])
            self.assertTrue(pump(TIMEOUT, lambda: self.window.items))
        self.assertEqual(self.asked, [([self.root / "day 1"], False)])
        self.assertEqual(self.listed()[0], "b.mp4")
        self.assertEqual(len(self.window.items), 4)

    def test_dropped_files_are_added_without_asking(self):
        with self.answer():
            self.drop(self.root / "b.mp4", self.root / "a.mp3")
        self.assertEqual((self.listed(), self.asked), (["b.mp4", "a.mp3"], []))


if __name__ == "__main__":
    unittest.main()
