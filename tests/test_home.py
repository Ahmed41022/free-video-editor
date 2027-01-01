"""The start page: the quick jobs, what is hidden on it, and how the app starts."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("VIDEO_EDITOR_NO_GPU_SEARCH", "1")
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia*=false")

try:
    from PySide6.QtCore import QEvent, QMimeData, QPointF, QSettings, Qt, QUrl
    from PySide6.QtGui import (
        QDragEnterEvent, QDragLeaveEvent, QDragMoveEvent, QDropEvent, QImage, QImageReader,
    )
    from PySide6.QtWidgets import (QApplication, QDialog, QLabel, QMenu, QPushButton, )

    from video_converter.ui import dialogs
except ImportError:  # pragma: no cover - depends on the environment
    QApplication = None

from video_converter import i18n  # noqa: E402
from video_converter.core import find_ffmpeg  # noqa: E402

from tests.test_ui import make_video, pump  # noqa: E402

FFMPEG = find_ffmpeg()


def setUpModule():
    if QApplication is None:
        raise unittest.SkipTest("PySide6 is not installed")
    global app
    app = QApplication.instance() or QApplication([])


class HomeCase(unittest.TestCase):
    """A fresh window per test, with its own settings and projects folder."""

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.video = cls.tmp / "clip.mp4"
        cls.second = cls.tmp / "second.mp4"
        cls.song = cls.tmp / "song.mp3"
        if FFMPEG:
            make_video(cls.video)
            make_video(cls.second)
            subprocess.run(
                [
                    FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                    "sine=duration=2",
                    str(cls.song)
                ], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def new_window(self, load=True, home=False, files=None):
        from video_converter.ui.main_window import MainWindow

        name = self.id().split(".")[-1]
        ini = self.tmp / f"{name}.ini"
        with mock.patch("video_converter.gpu.detect_encoders", return_value=()), \
                mock.patch("video_converter.gpu.gpu_name", return_value=None):
            window = MainWindow(
                FFMPEG, QSettings(str(ini), QSettings.Format.IniFormat), self.tmp / f"{name}-p")
        self.window = window
        window.resize(1300, 820)
        window.show()
        if load:
            window.add_paths(files or [self.video])
            self.assertTrue(pump(30, lambda: all(not i.loading for i in window.items)))
        if home:
            window.show_home()
            window.home.finish()  # the cards are normally made a few at a time
        return window

    def tearDown(self):
        window = getattr(self, "window", None)
        if window is not None:
            window.close()
            window.loader.shutdown(wait=True)
            window.deleteLater()
            self.window = None
            QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
            pump(0.1)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class QuickJobTests(HomeCase):
    """The six things on the start page: each asks for files and goes straight to the point."""

    def start(self, key, files=None):
        window = self.new_window(load=False, home=True)
        opened = []
        window.open_export = opened.append
        names = [str(path) for path in (files or [self.video])]
        with mock.patch("video_converter.ui.main_window.library.QFileDialog.getOpenFileNames",
                        return_value=(names, "")) as dialog:
            window.home.job_buttons[key].click()
        dialog.assert_called_once()
        self.assertFalse(window.at_home)
        self.assertTrue(pump(30, lambda: window.items and not window.items[0].loading))
        pump(0.2)
        return window, opened

    def test_the_jobs_that_are_exports_open_the_export_window_on_their_destination(self):
        for key, destination in (("phone", "phone"), ("smaller", "discord"), ("sound", "sound")):
            with self.subTest(job=key):
                window, opened = self.start(key)
                self.assertEqual(opened, [destination])
                self.tearDown()

    def test_make_it_vertical_really_does_and_can_be_undone(self):
        window, _ = self.start("vertical")
        self.assertEqual(window.current.settings.edit.aspect, (9, 16))
        self.assertEqual(window.tool, "shape")
        window.undo_stack.undo()
        self.assertIsNone(window.current.settings.edit.aspect)

    def test_captions_open_their_tool(self):
        window, _ = self.start("captions")
        self.assertEqual(window.tool, "captions")

    def test_cut_it_says_how(self):
        window, _ = self.start("cut")
        self.assertIn("Cut out", window.statusBar().currentMessage())

    def test_a_picture_job_says_so_for_a_sound_file(self):
        window, _ = self.start("vertical", [self.song])
        self.assertIn("no picture", window.statusBar().currentMessage())
        self.assertIsNone(window.current.settings.edit.aspect)

    def test_giving_up_on_the_files_forgets_the_job(self):
        window = self.new_window(load=False, home=True)
        with mock.patch("video_converter.ui.main_window.library.QFileDialog.getOpenFileNames",
                        return_value=([], "")):
            window.home.job_buttons["vertical"].click()
        self.assertTrue(window.at_home)
        window.add_paths([self.video])
        self.assertTrue(pump(30, lambda: not window.items[0].loading))
        self.assertIsNone(window.current.settings.edit.aspect)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class DropOnAJobTests(HomeCase):
    """Files can be dropped on the tile of a job, which starts it."""

    def event(self, window, kind, where, paths):
        """A drag or drop event at the middle of the widget `where`."""
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path)) for path in paths])
        self.data = data  # (an event doesn't keep it alive)
        at = where.mapTo(window, where.rect().center())
        place = QPointF(at) if kind is QDropEvent else at
        return kind(
            place, Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton,
            Qt.KeyboardModifier.NoModifier)

    def test_the_tile_under_the_files_stands_out_and_the_page_says_what_to_do(self):
        window = self.new_window(load=False, home=True)
        page = window.home
        tile = page.job_buttons["captions"]
        window.dragEnterEvent(self.event(window, QDragEnterEvent, page.drop.title, [self.video]))
        self.assertTrue(page.drop.property("over"))
        self.assertEqual(page.drop.title.plain, "Let go to add them")
        self.assertIn("drop them on a job", page.jobs_note.plain)
        window.dragMoveEvent(self.event(window, QDragMoveEvent, tile, [self.video]))
        self.assertTrue(tile.property("over"))
        self.assertFalse(page.drop.property("over"))
        window.dragLeaveEvent(QDragLeaveEvent())
        self.assertFalse(tile.property("over"))
        self.assertEqual(page.drop.title.plain, "Drop your videos here")

    def test_dropping_on_a_job_starts_it(self):
        window = self.new_window(load=False, home=True)
        tile = window.home.job_buttons["vertical"]
        window.dropEvent(self.event(window, QDropEvent, tile, [self.video]))
        self.assertTrue(pump(30, lambda: window.items and not window.items[0].loading))
        pump(0.2)
        self.assertEqual(window.current.settings.edit.aspect, (9, 16))

    def test_dropping_beside_the_jobs_only_adds_the_files(self):
        window = self.new_window(load=False, home=True)
        window.dropEvent(self.event(window, QDropEvent, window.home.drop.title, [self.video]))
        self.assertTrue(pump(30, lambda: window.items and not window.items[0].loading))
        self.assertIsNone(window.current.settings.edit.aspect)
        self.assertEqual(window._pending_job, "")

    def test_a_job_is_forgotten_when_nothing_was_added(self):
        window = self.new_window(load=False, home=True)
        text = self.tmp / "notes.txt"
        text.write_text("not a video", encoding="utf-8")
        tile = window.home.job_buttons["vertical"]
        window.dropEvent(self.event(window, QDropEvent, tile, [text]))
        self.assertEqual(window._pending_job, "")
        folder = self.tmp / "a folder"
        folder.mkdir(exist_ok=True)
        with mock.patch.object(window, "add_folders", return_value=0) as ask:
            window.dropEvent(self.event(window, QDropEvent, tile, [folder]))
            self.assertTrue(pump(5, lambda: ask.called))
        self.assertEqual(window._pending_job, "")
        self.assertTrue(window.at_home)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class CardPictureTests(HomeCase):
    """The pictures of the recent work are read from the videos themselves, once."""

    def project(self, window, source):
        from video_converter.projects import FileEntry

        project = window.projects.create("Trip")
        project.files = [FileEntry(str(source))]
        window.projects.save(project)
        return project

    def size(self, window, project):
        return QImageReader(str(window.projects.thumbnail_path(project.id))).size()

    def test_a_small_picture_is_replaced_by_a_good_one_and_the_card_shows_it(self):
        big = self.tmp / "big.mp4"
        make_video(big, 1280, 720)
        window = self.new_window(load=False)
        project = self.project(window, big)
        QImage(72, 40, QImage.Format.Format_RGB32).save(
            str(window.projects.thumbnail_path(project.id)), "JPG")
        window.show_home()
        window.home.finish()
        self.assertTrue(pump(20, lambda: self.size(window, project).width() == 640))
        card = window.home.project_cards[0]
        self.assertEqual(card.picture.path, window.projects.thumbnail_path(project.id))
        self.assertEqual(card.picture.pixmap().size(), card.picture.size())
        with mock.patch.object(window.loader, "submit") as submit:
            window.refresh_home()  # it is good enough now: not read again
        submit.assert_not_called()

    def test_a_photo_gives_a_picture_and_a_missing_file_or_a_sound_none(self):
        photo = self.tmp / "photo.png"
        QImage(900, 600, QImage.Format.Format_RGB32).save(str(photo))
        window = self.new_window(load=False)
        projects = [self.project(window, photo)]
        window.show_home()
        self.assertTrue(pump(20, lambda: self.size(window, projects[0]).width() == 640))
        for source in (self.song, self.tmp / "gone.mp4"):
            self.assertFalse(
                window._read_project_picture(window.ffmpeg, source, self.tmp / "none.jpg"))

    def test_a_project_deleted_in_the_meantime_gets_no_picture(self):
        window = self.new_window(load=False)
        project = self.project(window, self.video)
        made = self.tmp / "made.jpg"
        QImage(640, 360, QImage.Format.Format_RGB32).save(str(made))
        window.projects.delete(project.id)
        window._on_project_picture(project.id, str(self.video), str(made))
        self.assertFalse(window.projects.thumbnail_path(project.id).exists())
        self.assertFalse(made.exists())


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class TitleBarTests(HomeCase):
    """The bar Windows draws has the app's colors, not those of Windows."""

    def test_it_has_the_color_of_what_is_below_it_in_both_themes(self):
        from video_converter.ui import theme, title_bar

        window = self.new_window(load=False)
        for mode, colors in (("light", theme.LIGHT), ("dark", theme.DARK)):
            window.set_theme_choice(mode)
            red, green, blue = (int(colors["window"][n:n + 2], 16) for n in (1, 3, 5))
            values = title_bar.values(window)
            self.assertEqual(values[title_bar.CAPTION], blue << 16 | green << 8 | red)
            self.assertEqual(values[title_bar.DARK], int(mode == "dark"))

    def test_every_window_gets_it_when_it_is_shown_and_when_the_theme_changes(self):
        from video_converter.ui import title_bar

        window = self.new_window(load=False)
        dialog, menu = QDialog(window), QMenu(window)
        with mock.patch.object(title_bar, "match") as match:
            dialog.show()
            menu.popup(window.pos())
            pump(0.1)
            menu.close()
            self.assertEqual([call.args[0] for call in match.call_args_list], [dialog])
            match.reset_mock()
            window.set_theme_choice("light")
            self.assertEqual({call.args[0] for call in match.call_args_list}, {window, dialog})
            window.set_theme_choice("dark")
        dialog.close()


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class HomePageTests(HomeCase):

    def test_the_menu_button_only_has_the_keyboard_when_the_user_went_there(self):
        window = self.new_window()
        for page in (window.view, None):
            if page is None:
                window.show_home()
                page = window.home
            for reason in (Qt.FocusReason.ActiveWindowFocusReason,
                           Qt.FocusReason.OtherFocusReason):
                window.menu_button.setFocus(reason)
                pump(0.1)
                self.assertIs(QApplication.focusWidget(), page)
            window.menu_button.setFocus(Qt.FocusReason.BacktabFocusReason)
            pump(0.1)
            self.assertIs(QApplication.focusWidget(), window.menu_button)

    def test_without_recent_work_the_place_to_drop_files_takes_its_room(self):
        window = self.new_window(load=False, home=True)
        page = window.home
        window.resize(1700, 950)
        pump(0.1)
        empty = page.drop.height()
        self.assertFalse(page._above_recent.isVisible() and page.project_grid.cards)
        window.projects.create("Trip")
        page = window.home
        window.refresh_home()
        page.finish()
        pump(0.1)
        self.assertLess(page.drop.height(), empty)
        window.set_show_projects(False)
        pump(0.1)
        self.assertEqual(page.drop.height(), empty)

    def test_only_one_button_stands_out(self):
        from video_converter.projects import FileEntry, ProjectData

        window = self.new_window(load=False, home=True)
        self.assertEqual(window.home.files_button.objectName(), "primary")
        window.projects.write_recovery("crashed", ProjectData("", "", files=[FileEntry("a.mp4")]))
        window.refresh_home()
        self.assertEqual(window.home.files_button.objectName(), "")
        window.home.set_recoveries([])
        self.assertEqual(window.home.files_button.objectName(), "primary")

    def test_the_home_page_hides_what_needs_a_file(self):
        window = self.new_window(home=True)
        self.assertTrue(window.at_home)
        for widget in (window.export_button, window.undo_button, window.redo_button,
                       window.title_button):
            self.assertFalse(widget.isVisible())
        for action in (window.remove_action, window.undo_action, window.redo_action,
                       window.frame_action):
            self.assertFalse(action.isEnabled(), action.text())
        self.assertFalse(window.as_is_action.isEnabled())
        for action in window.editor_shortcuts:
            self.assertFalse(action.isEnabled())
        self.assertTrue(window.add_action.isEnabled())
        self.assertTrue(window.settings_action.isEnabled())
        self.assertFalse(window.home_action.isVisible())

    def test_they_come_back_in_the_editor_as_they_were(self):
        window = self.new_window()
        window.cut_at("split", 1.0)  # an edit, so that Undo is on
        self.assertTrue(window.undo_action.isEnabled())
        window.show_home()
        window.show_editor()
        for widget in (window.export_button, window.undo_button, window.redo_button,
                       window.title_button):
            self.assertTrue(widget.isVisible())
        self.assertTrue(window.undo_action.isEnabled())
        self.assertFalse(window.redo_action.isEnabled())
        self.assertTrue(window.export_button.isEnabled())
        self.assertTrue(window.remove_action.isEnabled())

    def test_a_file_that_finishes_loading_on_the_home_page_does_not_bring_them_back(self):
        window = self.new_window(load=False)
        window.add_paths([self.video])
        window.show_home()
        self.assertTrue(pump(30, lambda: not window.items[0].loading))
        self.assertFalse(window.remove_action.isEnabled())
        self.assertFalse(window.export_button.isEnabled())
        self.assertFalse(window.frame_action.isEnabled())

    def test_the_menu_only_offers_what_applies(self):
        window = self.new_window(home=True)
        self.assertFalse(window.home_action.isVisible())
        self.assertFalse(window.rename_action.isVisible())
        window.show_editor()
        self.assertTrue(window.home_action.isVisible())
        self.assertTrue(window.rename_action.isVisible())

    def test_the_home_button_and_the_menu_lead_home(self):
        window = self.new_window()
        self.assertFalse(window.at_home)
        window.home_action.trigger()
        self.assertTrue(window.at_home)
        self.assertIs(window.stack.currentWidget(), window.home)
        window.home.back_button.click()
        self.assertFalse(window.at_home)
        self.assertIs(window.stack.currentWidget(), window.main_split)

    def test_home_offers_a_way_back_only_when_work_is_open(self):
        window = self.new_window(load=False, home=True)
        self.assertTrue(window.home.back_button.isHidden())
        window.add_paths([self.video])
        window.show_home()
        self.assertFalse(window.home.back_button.isHidden())

    def test_files_given_at_launch_skip_the_home_page(self):
        window = self.new_window(load=False)
        window.start_up({}, [self.video])
        self.assertFalse(window.at_home)
        self.assertIsNone(window.home)
        self.assertEqual(len(window.items), 1)

    def test_no_files_at_launch_shows_the_home_page(self):
        window = self.new_window(load=False)
        window.start_up({}, [])
        self.assertTrue(window.at_home)

    def test_forwarded_files_go_straight_to_the_editor(self):
        window = self.new_window(load=False, home=True)
        window.open_forwarded([str(self.video)])
        self.assertFalse(window.at_home)
        self.assertEqual(len(window.items), 1)

    def test_added_files_leave_the_home_page(self):
        window = self.new_window(load=False, home=True)
        window.add_paths([self.second])
        self.assertFalse(window.at_home)

    def test_the_window_title_names_the_work_only_in_the_editor(self):
        window = self.new_window()
        self.assertIn("clip", window.windowTitle())
        window.show_home()
        self.assertNotIn("clip", window.windowTitle())

    def test_everything_follows_the_width_and_never_holds_the_page_wider(self):
        window = self.new_window(load=False)
        for n in range(5):
            window.projects.create(f"Work {n}")
        window.show_home()
        window.home.finish()
        page = window.home
        for width, height, in_row in ((2560, 1400, 6), (1600, 900, 6), (1300, 820, 6),
                                      (960, 600, 3), (1700, 950, 6)):
            with self.subTest(width=width):
                window.resize(width, height)
                pump(0.1)
                self.assertEqual(page.horizontalScrollBar().maximum(), 0)
                self.assertEqual(page.verticalScrollBar().maximum(), 0)
                self.assertLessEqual(page.widget().width(), page.viewport().width())
                self.assertEqual(page.jobs.columns, in_row)
                # the last of a row ends where the page does
                edges = [
                    w.mapTo(page,
                            w.rect().topRight()).x()
                    for w in (
                        page.drop, list(page.job_buttons.values())[-1], page.project_cards[-1])
                ]
                self.assertEqual(len(set(edges)), 1, edges)
                self.assertLessEqual(page.drop.width(), 1560)

    def test_the_home_page_is_made_only_when_it_is_first_shown(self):
        window = self.new_window(load=False)
        self.assertIsNone(window.home)
        window.show_home()
        self.assertIsNotNone(window.home)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class HideProjectsTests(HomeCase):
    """The setting that hides the projects on the home page."""

    def with_projects(self, count=3):
        window = self.new_window(load=False)
        for n in range(count):
            window.projects.create(f"Project {n}")
        window.show_home()
        self.assertTrue(pump(10, lambda: not window.home.loading))
        return window

    def test_hiding_removes_the_section_and_showing_brings_it_back(self):
        window = self.with_projects()
        page = window.home
        self.assertEqual(len(page.project_cards), 3)
        self.assertFalse(page.projects_header.isHidden())
        page.hide_button.click()
        self.assertTrue(page.projects_header.isHidden())
        self.assertTrue(page.project_grid.isHidden())
        self.assertFalse(page.show_button.isHidden())
        self.assertEqual(page.project_cards, [])
        page.show_button.click()
        self.assertTrue(pump(10, lambda: not page.loading and len(page.project_cards) == 3))
        self.assertFalse(page.projects_header.isHidden())
        self.assertTrue(page.show_button.isHidden())

    def test_hiding_changes_nothing_on_disk(self):
        window = self.with_projects()
        before = sorted(p.name for p in window.projects.folder.iterdir())
        window.home.hide_button.click()
        window.home.show_button.click()
        self.assertEqual(sorted(p.name for p in window.projects.folder.iterdir()), before)
        self.assertEqual(len(window.projects.list()), 3)

    def test_the_setting_is_saved_and_a_new_window_starts_hidden(self):
        first = self.with_projects()
        first.set_show_projects(False)
        first.store.sync()
        self.assertEqual(first.store.value("showProjects"), False)
        second = self.new_window(load=False)  # the same settings file
        self.assertFalse(second.show_projects)
        self.assertFalse(second.show_projects_action.isChecked())
        second.show_home()
        self.assertFalse(second.home.show_button.isHidden())
        self.assertEqual(second.home.project_cards, [])
        first.set_show_projects(True)
        first.store.sync()
        third = self.new_window(load=False)
        self.assertTrue(third.show_projects)
        for extra in (first, second, third):
            extra.close()
            extra.loader.shutdown(wait=True)
        self.window = None

    def test_it_is_on_by_default(self):
        window = self.new_window(load=False, home=True)
        self.assertTrue(window.show_projects)
        self.assertTrue(window.show_projects_action.isChecked())

    def test_the_menu_action_and_the_page_link_stay_in_step(self):
        window = self.with_projects()
        window.show_projects_action.trigger()
        self.assertFalse(window.show_projects)
        self.assertFalse(window.home.show_button.isHidden())
        window.home.show_button.click()
        self.assertTrue(window.show_projects)
        self.assertTrue(window.show_projects_action.isChecked())
        self.assertFalse(window.home.projects_header.isHidden())
        window.home.hide_button.click()
        self.assertFalse(window.show_projects_action.isChecked())
        window.show_projects_action.trigger()
        self.assertTrue(window.show_projects)
        self.assertTrue(window.home.show_button.isHidden())

    def test_nothing_kept_yet_shows_no_heading(self):
        window = self.with_projects(0)
        self.assertTrue(window.home.projects_header.isHidden())

    def test_recovered_work_is_still_offered_while_hidden(self):
        from video_converter.projects import FileEntry, ProjectData

        window = self.new_window(load=False)
        window.projects.write_recovery("crashed", ProjectData("", "", files=[FileEntry("a.mp4")]))
        window.set_show_projects(False)
        window.show_home()
        self.assertFalse(window.home.recovery_box.isHidden())
        row = window.home.recovery_layout.itemAt(0).widget()
        self.assertIn("Recover the work from", row.label.plain)

    def test_no_picture_is_loaded_while_hidden(self):
        from video_converter.ui import home as home_module

        window = self.with_projects()
        window.set_show_projects(False)
        with mock.patch.object(home_module, "QImageReader") as reader:
            window.show_home()
            window.home.finish()
            pump(0.2)
        reader.assert_not_called()
        self.assertEqual(window.home.project_cards, [])

    def use_arabic(self):
        from video_converter.ui import language

        i18n.set_language("ar")
        language.apply_to_app(app)

        def restore():
            i18n.set_language("en")
            language.apply_to_app(app)

        self.addCleanup(restore)

    def test_the_way_back_is_in_arabic_at_the_right(self):
        self.use_arabic()
        window = self.with_projects()
        window.set_show_projects(False)
        window.resize(1320, 840)
        pump(0.3)
        button = window.home.show_button
        self.assertEqual(button.text(), "إظهار أعمالي الأخيرة")
        self.assertGreater(button.mapTo(window.home, button.rect().center()).x(), 660)

    def test_deleting_says_only_the_project_goes_and_the_videos_stay(self):
        window = self.with_projects(1)
        seen = []

        def question(parent, title, text, *args, **kwargs):
            seen.append(text)
            return False

        ident = window.projects.list()[0].id
        with mock.patch.object(dialogs, "question", side_effect=question):
            window.delete_project(ident)
        self.assertEqual(len(window.projects.list()), 1)  # answering No keeps it
        self.assertIn("videos are not deleted", seen[0])
        self.assertIn("removes the work from the app", seen[0])
        self.use_arabic()
        with mock.patch.object(dialogs, "question", side_effect=question):
            window.delete_project(ident)
        self.assertIn("لا تُحذف مقاطع الفيديو", seen[1])


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class OpenProjectStaysOpenTests(HomeCase):
    """Hiding the projects, cancelling a new project and the like never close the open one."""

    def open_project_on_home(self, files=None):
        window = self.new_window(files=files)
        self.assertTrue(window._keep_as_project("Click test"))
        window.show_home()
        return window

    def assert_still_open(self, window, what):
        self.assertIsNotNone(window.project, what)
        self.assertEqual(window.project.name, "Click test", what)
        self.assertGreater(len(window.items), 0, what)
        self.assertFalse(window.home.back_button.isHidden(), what)
        self.assertEqual(window.home.back_button.text(), "Back to Click test", what)

    def test_hiding_and_showing_the_projects_keeps_the_open_project(self):
        window = self.open_project_on_home(files=[self.video, self.second])
        self.assert_still_open(window, "before")
        window.home.hide_button.click()  # the link on the page
        self.assert_still_open(window, "after Hide")
        window.home.show_button.click()
        self.assert_still_open(window, "after Show them")
        window.show_projects_action.trigger()  # the Project menu
        self.assert_still_open(window, "after the menu hid them")
        window.show_projects_action.trigger()
        self.assert_still_open(window, "after the menu showed them")
        window.show_editor()  # and back in the editor everything is as it was
        self.assertEqual(len(window.items), 2)
        self.assertTrue(window.rename_action.isVisible())
        self.assertIn("Click test", window.windowTitle())

    def test_a_project_that_cannot_be_opened_leaves_the_open_one_alone(self):
        window = self.open_project_on_home()
        (window.projects.folder / "broken.json").write_text(
            '{"format": 99, "id": "broken", "name": "Broken"}', encoding="utf-8")
        with mock.patch.object(dialogs, "tell") as warning:
            window.open_project("broken")
        warning.assert_called_once()
        self.assert_still_open(window, "after a failed open")

    def test_the_project_menu_is_right_while_it_is_closed(self):
        window = self.open_project_on_home()
        # (nobody opened the menu since Home was pressed: what is read from it must be right)
        for action in (window.rename_action, window.home_action):
            self.assertFalse(action.isVisible(), action.text())
        window.show_editor()
        self.assertTrue(window.rename_action.isVisible())
        self.assertTrue(window.home_action.isVisible())

    def test_the_duplicate_name_message_names_the_existing_project_as_saved(self):
        window = self.new_window()
        window.projects.create("Click test")
        answers = iter([("click test", True), ("Other", True)])
        with mock.patch.object(dialogs, "ask_text", side_effect=answers), \
                mock.patch.object(dialogs, "tell") as warning:
            window.rename_project()
        text = warning.call_args_list[0].args[2]
        self.assertIn("Click test", text)
        self.assertNotIn("click test", text)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class HomeLanguageTests(HomeCase):

    def use(self, code):
        from video_converter.ui import language

        i18n.set_language(code)
        language.apply_to_app(app)

        def restore():
            i18n.set_language("en")
            language.apply_to_app(app)

        self.addCleanup(restore)

    @staticmethod
    def differs(color, background):
        return abs(color.red() - background.red()) + abs(color.green() - background.green()) + abs(
            color.blue() - background.blue()) > 60

    def ink_lines(self, label):
        """The lines of text a label really paints: for each, the first and last column with ink.
        (Found in the picture of the label, so it is what the person sees.)"""
        image = label.grab().toImage()
        step = label.fontMetrics().lineSpacing()
        block = label.heightForWidth(label.width()) if label.wordWrap() else step
        top = max(0, (label.height() - block) // 2)  # the text is centred in its label
        background = image.pixelColor(0, 0)  # the corner has no text in it
        lines = []
        for index in range(max(1, round(block / step))):
            columns = [
                x
                for y in range(top + index * step, min(top + (index + 1) * step, image.height()))
                for x in range(image.width()) if self.differs(image.pixelColor(x, y), background)
            ]
            if columns:
                lines.append((min(columns), max(columns)))
        return lines

    def check_flush_right(self, label):
        """Every line the label paints starts at its right edge (a right-to-left paragraph: also
        one that begins with a Latin word like MP4), none is pushed a space's width out of line
        (which cut the last letters off at the left edge), and the label is tall enough for its
        lines."""
        text = getattr(label, "plain", label.text())[:50]
        lines = self.ink_lines(label)
        self.assertTrue(lines, text)
        edges = [last for _first, last in lines]
        self.assertLessEqual(max(edges) - min(edges), 2, f"ragged right edge {edges}: {text!r}")
        self.assertGreaterEqual(min(edges), label.width() - 8, f"not at the right: {text!r}")
        if label.wordWrap():
            self.assertGreaterEqual(
                label.height(), label.heightForWidth(label.width()), f"text cut off: {text!r}")

    def test_arabic_text_on_the_home_page_is_right_to_left_flush_right_and_not_clipped(self):
        self.use("ar")
        window = self.new_window(load=False)
        window.projects.create("MP4 رحلة")
        window.projects.create("رحلة")
        window.show_home()
        window.home.finish()
        window.resize(1320, 840)
        pump(0.3)
        checked = 0
        for label in window.home.findChildren(QLabel):
            centered = label.alignment() & Qt.AlignmentFlag.AlignHCenter
            if label.text() and label.isVisibleTo(window.home) and not centered:
                self.check_flush_right(label)
                checked += 1
        self.assertGreaterEqual(checked, 5)

    def test_the_home_page_is_right_to_left_and_all_arabic(self):
        from tests.test_i18n import english_words

        self.use("ar")
        window = self.new_window(load=False, home=True)
        self.assertEqual(window.home.layoutDirection(), Qt.LayoutDirection.RightToLeft)
        texts = [
            w.text()
            for w in [*window.home.findChildren(QLabel), *window.home.findChildren(QPushButton)]
        ]
        left = [t for t in texts if t and english_words(t, ("Free Video Editor", "MP3", "GIF"))]
        self.assertEqual(left, [])
        window.home.resize(1000, 700)
        pump(0.2)
        first = window.home.job_buttons["cut"]
        second = window.home.job_buttons["smaller"]
        # the first is at the right, and the next one is to its left
        self.assertGreater(
            first.mapTo(window.home,
                        first.rect().topLeft()).x(),
            second.mapTo(window.home,
                         second.rect().topLeft()).x())


if __name__ == "__main__":
    unittest.main()
