"""What the window of version 4 does that the earlier one didn't: several files at once, one video,
marking parts, hiding things, recordings, destinations, Find anything, and updates by itself."""

import dataclasses
import os
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("VIDEO_EDITOR_NO_GPU_SEARCH", "1")
os.environ.setdefault("QT_LOGGING_RULES", "qt.multimedia*=false")

try:
    from PySide6.QtCore import QEvent, QPoint, QRectF, QSettings, Qt
    from PySide6.QtGui import QImage
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication

    from video_converter.ui import dialogs
except ImportError:  # pragma: no cover - depends on the environment
    QApplication = None

from video_converter import autoupdate, destinations  # noqa: E402
from video_converter.core import (  # noqa: E402
    ConversionCancelled, MediaInfo, find_ffmpeg, probe_media,
)
from video_converter.destinations import BY_KEY, DESTINATIONS  # noqa: E402
from video_converter.project import OUTPUT_AUDIO, ClipSettings  # noqa: E402
from video_converter.sound import VoiceClip  # noqa: E402
from video_converter.updates import Release  # noqa: E402
from video_converter.video.hide import HideArea  # noqa: E402

from tests.test_ui import make_video, pump  # noqa: E402

FFMPEG = find_ffmpeg()


def setUpModule():
    if QApplication is None:
        raise unittest.SkipTest("PySide6 is not installed")
    global app
    app = QApplication.instance() or QApplication([])


class DestinationTests(unittest.TestCase):

    def test_every_destination_sets_everything_about_the_export_and_nothing_else(self):
        for destination in DESTINATIONS:
            with self.subTest(destination=destination.key):
                settings = ClipSettings()
                settings.edit.aspect, settings.edit.brightness = (1, 1), 0.2
                settings.edit.target_mb, settings.edit.video_format = 3.0, "webm"
                new = destinations.apply(destination, settings, shape=False)
                self.assertTrue(destinations.matches(destination, new))
                self.assertEqual((new.edit.aspect, new.edit.brightness), ((1, 1), 0.2))
                if destination.fields:
                    self.assertEqual(set(destination.fields), set(destinations.EXPORT_FIELDS))

    def test_a_shape_is_suggested_only_when_none_was_chosen(self):
        settings = ClipSettings()
        settings.edit.aspect = None
        self.assertTrue(destinations.suggests_shape(BY_KEY["reels"], settings))
        self.assertFalse(destinations.suggests_shape(BY_KEY["youtube"], settings))
        settings.edit.aspect = (1, 1)
        self.assertFalse(destinations.suggests_shape(BY_KEY["reels"], settings))

    def test_a_song_can_only_go_to_the_sound(self):
        song = MediaInfo(duration=10.0, has_audio=True)
        good = [d.key for d in DESTINATIONS if destinations.suits(d, song)]
        self.assertEqual(good, ["sound"])


class GeometryTests(unittest.TestCase):

    def test_an_area_turned_with_the_picture_and_back_is_the_same(self):
        from video_converter.ui.player import turn_share, turn_share_back

        area = QRectF(0.1, 0.2, 0.3, 0.15)
        for degrees in (0, 90, 180, 270):
            for mirror in (False, True):
                there = turn_share(area, degrees, mirror)
                back = turn_share_back(there, degrees, mirror)
                for a, b in zip(back.getRect(), area.getRect()):
                    self.assertAlmostEqual(a, b, places=9, msg=(degrees, mirror))

    def test_an_area_moves_with_the_pixels_it_covers(self):
        from video_converter.ui.player import orient_image, turn_share

        image = QImage(200, 100, QImage.Format.Format_RGB32)
        image.fill(Qt.GlobalColor.black)
        for x in range(20, 60):
            for y in range(10, 30):
                image.setPixelColor(x, y, Qt.GlobalColor.white)
        area = QRectF(0.1, 0.1, 0.2, 0.2)
        for degrees in (0, 90, 180, 270):
            for mirror in (False, True):
                turned = orient_image(image, degrees, mirror)
                share = turn_share(area, degrees, mirror)
                x = int((share.x() + share.width() / 2) * turned.width())
                y = int((share.y() + share.height() / 2) * turned.height())
                self.assertGreater(turned.pixelColor(x, y).red(), 200, (degrees, mirror))


class TimelineMarkTests(unittest.TestCase):
    """500 px of track from x=14 for 10 s: 50 px to a second."""

    def setUp(self):
        from video_converter.ui.timeline import Timeline

        self.timeline = Timeline()
        self.timeline.resize(528, 170)
        self.timeline.setDuration(10.0)
        self.timeline.show()
        self.marks, self.seeks, self.keeps, self.trims, self.back = [], [], [], [], []
        self.timeline.markChanged.connect(self.marks.append)
        self.timeline.seekRequested.connect(self.seeks.append)
        self.timeline.keepChanged.connect(self.keeps.append)
        self.timeline.trimChanged.connect(lambda *ends: self.trims.append(ends))
        self.timeline.restoreRequested.connect(self.back.append)
        self.addCleanup(self.timeline.deleteLater)

    def drag(self, a, b, y=60):
        left, none = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
        QTest.mousePress(self.timeline, left, none, QPoint(a, y))
        for x in (a + (b - a) // 2, b):
            QTest.mouseMove(self.timeline, QPoint(x, y))
        QTest.mouseRelease(self.timeline, left, none, QPoint(b, y))

    def test_dragging_marks_a_part_and_a_click_forgets_it(self):
        self.drag(114, 214)
        self.assertAlmostEqual(self.timeline.mark[0], 2.0, delta=0.05)
        self.assertAlmostEqual(self.timeline.mark[1], 4.0, delta=0.05)
        self.assertEqual((self.keeps, self.trims), ([], []))
        self.drag(414, 414)
        self.assertIsNone(self.timeline.mark)

    def test_the_ends_of_the_mark_can_be_moved(self):
        self.timeline.set_mark((2.0, 4.0))
        self.drag(214, 314)
        self.assertAlmostEqual(self.timeline.mark[0], 2.0, delta=0.05)
        self.assertAlmostEqual(self.timeline.mark[1], 6.0, delta=0.05)
        self.drag(114, 64)
        self.assertAlmostEqual(self.timeline.mark[0], 1.0, delta=0.05)

    def test_only_the_words_put_a_cut_back(self):
        self.timeline.setKeep([(0.0, 3.0), (7.0, 10.0)])
        area = self.timeline._put_back_area((3.0, 7.0))
        self.assertFalse(area.isEmpty())
        self.drag(200, 200, y=30)  # in the gap, not on the words
        self.assertEqual(self.back, [])
        point = area.center().toPoint()
        self.drag(point.x(), point.x(), y=point.y())
        self.assertEqual(len(self.back), 1)

    def test_read_only_moves_the_playhead_and_nothing_else(self):
        self.timeline.setKeep([(0.0, 4.0), (4.0, 10.0)])
        self.timeline.set_read_only(True)
        for a, b in ((14, 200), (514, 300), (214, 300), (100, 400)):
            self.drag(a, b)
        self.assertEqual((self.keeps, self.trims), ([], []))
        self.assertIsNone(self.timeline.mark)
        self.assertGreater(len(self.seeks), 4)

    def test_looking_closer_keeps_the_place_and_fit_shows_it_all(self):
        self.timeline.setPosition(5.0)
        before = self.timeline._x(5.0)
        self.timeline.zoom_by(2.0)
        self.assertAlmostEqual(self.timeline.visible_span, 5.0)
        self.assertAlmostEqual(self.timeline._x(5.0), before, delta=1)
        self.assertFalse(self.timeline.scroll.isHidden())
        self.assertAlmostEqual(self.timeline._t(self.timeline._x(6.0)), 6.0, delta=0.02)
        self.timeline.zoom_by(0.1)
        self.assertEqual(self.timeline.visible_span, 10.0)
        self.assertTrue(self.timeline.scroll.isHidden())

    def test_playing_past_the_side_turns_the_page(self):
        self.timeline.zoom_by(4.0, 0.0)
        self.timeline.setPosition(9.0)
        self.assertLessEqual(self.timeline.origin, 9.0)
        self.assertGreaterEqual(self.timeline.origin + self.timeline.visible_span, 9.0)


@unittest.skipUnless(FFMPEG, "needs ffmpeg")
class WindowCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.a, cls.b, cls.c = (cls.tmp / f"{name}.mp4" for name in ("first", "second", "third"))
        make_video(cls.a, seconds=3)
        make_video(cls.b, seconds=2)
        make_video(cls.c, 180, 320, seconds=2)
        cls.photo = cls.tmp / "photo.png"
        cls.song = cls.tmp / "song.mp3"
        quiet = [FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi", "-i"]
        subprocess.run(
            [*quiet, "color=red:s=320x180:d=1", "-frames:v", "1",
             str(cls.photo)], check=True)
        subprocess.run([*quiet, "sine=duration=1", str(cls.song)], check=True)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def setUp(self):
        from video_converter.ui.main_window import MainWindow

        name = self.id().split(".")[-1]
        self.window = MainWindow(
            FFMPEG, QSettings(str(self.tmp / f"{name}.ini"), QSettings.Format.IniFormat),
            self.tmp / f"{name}-p")
        self.window.resize(1300, 820)
        self.window.show()

    def tearDown(self):
        window = self.window
        window.queue.cancel_all()
        pump(20, lambda: not window.queue.busy)
        window.close()
        window.loader.shutdown(wait=True)
        window.deleteLater()
        self.window = None
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pump(0.1)

    def load(self, *paths):
        self.window.add_paths(list(paths))
        self.assertTrue(pump(30, lambda: all(not i.reading for i in self.window.items)))
        return self.window.items

    def hold_exports(self):
        self.window.queue.pause()

    def jobs(self):
        return self.window.queue.jobs


class SeveralFilesTests(WindowCase):

    def test_a_change_goes_to_the_selected_files_in_one_step(self):
        first, second, third = self.load(self.a, self.b, self.c)
        window = self.window
        second.settings.edit.contrast = 1.3
        third.list_item.setSelected(False)
        window.inspector.adjust_sliders["brightness"][0].setValue(20)
        self.assertEqual([i.settings.edit.brightness for i in window.items], [0.2, 0.2, 0.0])
        self.assertEqual(second.settings.edit.contrast, 1.3)  # only what was changed goes along
        self.assertEqual(window.undo_stack.count(), 1)
        window.undo_stack.undo()
        self.assertEqual([i.settings.edit.brightness for i in window.items], [0.0, 0.0, 0.0])

    def test_cuts_crop_and_captions_stay_with_their_file(self):
        first, second = self.load(self.a, self.b)
        window = self.window
        new = first.settings.copy()
        new.edit.start, new.edit.pos_x, new.edit.zoom = 0.5, 0.1, 1.5
        new.edit.subtitles.file = "a.srt"
        new.edit.hides = [HideArea()]
        new.edit.volume = 3.0
        window.push_settings(new, "Several things")
        edit = second.settings.edit
        self.assertEqual(
            (edit.start, edit.pos_x, edit.zoom, edit.subtitles.file, edit.hides),
            (None, 0.5, 1.0, "", []))
        self.assertEqual(edit.volume, 3.0)

    def test_a_text_is_added_to_files_that_say_something_else(self):
        from video_converter.captions import TextItem

        first, second = self.load(self.a, self.b)
        second.settings.edit.texts = [TextItem(text="own")]
        new = first.settings.copy()
        new.edit.texts = [TextItem(text="shared")]
        self.window.push_settings(new, "Add text")
        self.assertEqual([t.text for t in second.settings.edit.texts], ["own", "shared"])
        new = first.settings.copy()
        new.edit.texts[0].text = "changed"
        self.window.push_settings(new, "Edit text")  # the other's list is another one: left alone
        self.assertEqual([t.text for t in second.settings.edit.texts], ["own", "shared"])

    def test_files_added_later_are_the_only_ones_selected(self):
        self.load(self.a, self.b)
        self.load(self.a, self.b, self.c)
        window = self.window
        self.assertEqual([i.path for i in window.selected_items()], [self.c])
        self.assertIs(window.current, window.items[2])

    def test_different_values_say_mixed(self):
        first, second = self.load(self.a, self.b)
        second.settings.edit.brightness = 0.25
        self.window._selection_changed()
        label = self.window.inspector.adjust_sliders["brightness"][1]
        self.assertEqual(label.text(), "Mixed")
        self.window.select_only_current()
        self.assertEqual(self.window.scope_bar.isHidden(), True)
        self.window._show_settings(first)
        self.assertEqual(label.text(), "0")

    def test_the_tick_takes_one_file_out_and_back(self):
        self.load(self.a, self.b, self.c)
        files = self.window.media_list

        def tick(row):
            QTest.mouseClick(
                files.viewport(), Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier,
                files.tick_place(row).center())

        tick(1)
        self.assertEqual([i.path for i in self.window.selected_items()], [self.a, self.c])
        tick(1)
        self.assertEqual(len(self.window.selected_items()), 3)


class OneVideoTests(WindowCase):

    def test_the_whole_video_takes_the_settings_of_the_file_on_screen(self):
        first, second = self.load(self.a, self.b)
        window = self.window
        window.media_list.setCurrentRow(1)
        window.select_only_current()
        window.inspector.shape_group.button(1).click()  # 9:16, on the second only
        self.assertIsNone(first.settings.edit.aspect)
        window.one_button.click()
        self.assertEqual([i.settings.edit.aspect for i in window.items], [(9, 16)] * 2)
        window.undo_stack.undo()
        self.assertFalse(window.one_video)
        self.assertIsNone(first.settings.edit.aspect)
        self.assertTrue(window.separate_button.isChecked())

    def test_recordings_keep_their_moment_and_come_back_to_their_clip(self):
        first, second = self.load(self.a, self.b)
        first.settings.edit.voices = [VoiceClip("one.m4a", 1.0)]
        second.settings.edit.voices = [VoiceClip("two.m4a", 0.5)]
        window = self.window
        window.set_one_video(True)
        length = window.whole_lengths()[0]
        for item in window.items:  # whichever is first, the whole video has both
            clips = [(c.file, c.at) for c in item.settings.edit.voices]
            self.assertEqual(clips, [("one.m4a", 1.0), ("two.m4a", round(length + 0.5, 2))])
        window.set_one_video(False)
        self.assertEqual([c.at for c in first.settings.edit.voices], [1.0])
        self.assertEqual([c.at for c in second.settings.edit.voices], [0.5])

    def test_a_clip_that_joins_later_or_is_moved_first_changes_nothing(self):
        from PySide6.QtCore import QModelIndex

        self.load(self.a, self.b)
        window = self.window
        window.set_one_video(True)
        new = window.current.settings.copy()
        new.edit.music, new.edit.aspect = str(self.song), (1, 1)
        window.push_settings(new, "Music and shape")
        self.load(self.c)
        window.media_list.model().moveRow(QModelIndex(), 2, QModelIndex(), 0)
        self.assertEqual(window.items[0].path, self.c)
        for item in window.items:
            self.assertEqual(
                (item.settings.edit.music, item.settings.edit.aspect), (str(self.song), (1, 1)))

    def test_photos_turn_it_on_and_get_five_seconds(self):
        items = self.load(self.photo, self.a)
        self.assertTrue(self.window.one_video)
        self.assertEqual(items[0].settings.edit.end, 5.0)
        self.assertIsNotNone(self.window.view.raw)  # the photo is shown
        self.assertTrue(self.window.photo_box.isVisible())
        self.assertFalse(self.window.split_button.isVisible())
        self.window.photo_box.setValue(2.0)
        self.assertEqual(items[0].settings.edit.end, 2.0)

    def test_photos_added_to_separate_videos_ask_first(self):
        self.load(self.a)
        window = self.window

        with mock.patch.object(dialogs, "question", return_value=False) as asked:
            self.assertEqual(window.add_paths([self.photo]), 0)
        self.assertIn("Leave the photos out", asked.call_args.args)
        self.assertFalse(window.one_video)
        self.assertEqual(len(window.items), 1)

    def test_the_whole_video_is_put_together_and_only_looked_at(self):
        first, second = self.load(self.a, self.b)
        window = self.window
        window.set_one_video(True)
        window.set_transition(second, "fade", 0.5)
        keep = [i.settings.copy() for i in window.items]
        window.show_whole(True)
        self.assertTrue(pump(60, lambda: window._whole_file is not None), window.whole_note.text())
        info = probe_media(FFMPEG, window._whole_file)
        self.assertAlmostEqual(info.duration, 4.5, delta=0.3)
        self.assertAlmostEqual(window.timeline.duration, 4.5, delta=0.3)
        # nothing of a clip can be changed from here
        window._timeline_trim(1.0, 2.0)
        window._timeline_keep([(0.0, 1.0)])
        window.timeline.mark = (0.5, 1.0)
        window.cut_out()
        window.cut_at("split", 1.0)
        window.trim_at_playhead("start")
        self.assertEqual([i.settings for i in window.items], keep)
        self.assertFalse(window.tool_buttons["picture"].isEnabled())
        self.assertTrue(window.tool_buttons["sound"].isEnabled())
        window.media_list.setCurrentRow(1)  # choosing a clip goes back to clips
        self.assertFalse(window.whole)
        self.assertFalse(window.timeline.read_only)
        self.assertEqual(window.timeline.keep, [])

    def test_transitions_are_undone_in_one_step(self):
        items = self.load(self.a, self.b, self.c)
        window = self.window
        window.set_one_video(True)
        window.set_transition(items[1], "black", 1.0)
        window.set_all_transitions(items[1])
        self.assertEqual(
            [(i.settings.edit.transition, i.settings.edit.transition_seconds) for i in items],
            [("none", 0.5), ("black", 1.0), ("black", 1.0)])
        window.undo_stack.undo()
        self.assertEqual(items[2].settings.edit.transition, "none")


class MarkedPartTests(WindowCase):

    def setUp(self):
        super().setUp()
        self.load(self.a)
        self.edit = lambda: self.window.current.settings.edit

    def test_cut_keep_speed_and_hide_work_on_the_marked_part(self):
        window = self.window
        window.timeline.set_mark((1.0, 2.0))
        self.assertIs(window.edit_row.currentWidget(), window.mark_row)
        window.mark_cut_button.click()
        gaps = self.edit().keep
        self.assertEqual([round(t, 2) for pair in gaps for t in pair][1:3], [1.0, 2.0])
        self.assertIsNone(window.timeline.mark)
        window.undo_stack.undo()
        window.timeline.set_mark((1.0, 2.0))
        window.mark_keep_button.click()
        self.assertEqual((self.edit().start, self.edit().end), (1.0, 2.0))
        window.undo_stack.undo()
        window.set_part_speed((1.0, 2.0), 2.0)
        self.assertEqual(self.edit().speeds, [(1.0, 2.0, 2.0)])
        window.set_part_speed((1.5, 2.5), 0.5)
        self.assertEqual(self.edit().speeds, [(1.0, 1.5, 2.0), (1.5, 2.5, 0.5)])
        window.set_part_speed((0.0, 3.0), 1.0)
        self.assertEqual(self.edit().speeds, [])
        window.timeline.set_mark((1.0, 2.0))
        window.mark_hide_button.click()
        area = self.edit().hides[0]
        self.assertEqual((area.start, area.end), (1.0, 2.0))
        self.assertEqual(window.tool, "picture")
        self.assertEqual(window.view.selected, ("hide", 0))

    def test_i_and_o_move_the_ends_of_the_mark(self):
        window = self.window
        window.timeline.set_mark((1.0, 2.0))
        window.player.seek(1.5)
        pump(2, lambda: abs(window.player.position - 1.5) < 0.05)
        window.trim_at_playhead("start")
        self.assertAlmostEqual(window.timeline.mark[0], 1.5, delta=0.05)
        self.assertIsNone(self.edit().start)

    def test_the_mark_goes_with_its_file(self):
        self.window.timeline.set_mark((1.0, 2.0))
        self.load(self.b)
        self.assertIsNone(self.window.timeline.mark)

    def test_the_player_plays_each_part_at_its_own_speed(self):
        window = self.window
        window.set_part_speed((1.0, 2.0), 2.0)
        player = window.player
        for at, rate in ((0.5, 1.0), (1.5, 2.0), (2.5, 1.0)):
            player._use_rate(at)
            self.assertAlmostEqual(player.media.playbackRate(), rate, msg=at)


class PictureTests(WindowCase):

    def setUp(self):
        super().setUp()
        self.load(self.a)
        self.assertTrue(pump(20, lambda: self.window.view.raw is not None))

    def press(self, point):
        QTest.mouseClick(
            self.window.view, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, point)

    def test_a_click_plays_and_never_moves_the_crop(self):
        window = self.window
        window.inspector.shape_group.button(1).click()
        corner = window.view.frame_rect().topLeft().toPoint() + QPoint(5, 5)
        before = window.current.settings.copy()
        with mock.patch.object(window.player, "toggle") as toggle:
            window.view.playRequested.disconnect()
            window.view.playRequested.connect(toggle)
            self.press(corner)
            window.show_tool("sound")
            self.press(window.view.rect().center())
        self.assertEqual(toggle.call_count, 2)
        self.assertEqual(window.current.settings, before)

    def test_a_hidden_area_is_moved_with_the_keys_while_its_tool_is_open(self):
        window = self.window
        window.hide_marked()
        x = window.current.settings.edit.hides[0].x
        self.assertTrue(window.view.move_by_key(1, 0, False))
        self.assertAlmostEqual(window.current.settings.edit.hides[0].x, x + 0.01, places=3)
        width = window.current.settings.edit.hides[0].width
        window.view.move_by_key(1, 0, True)
        self.assertGreater(window.current.settings.edit.hides[0].width, width)
        window.show_tool("sound")
        self.assertFalse(window.view.takes_arrows())

    def test_what_is_hidden_cannot_be_made_out_in_the_preview(self):
        window = self.window
        new = window.current.settings.copy()
        new.edit.hides = [HideArea(0.3, 0.3, 0.4, 0.4, "black")]
        window.push_settings(new, "Hide")
        window.show_tool("")
        image = window.view.grab().toImage()
        center = window.view.frame_rect().center()
        ratio = image.devicePixelRatio()
        color = image.pixelColor(int(center.x() * ratio), int(center.y() * ratio))
        self.assertLess(color.lightness(), 10)

    def test_the_caption_of_the_moment_is_on_the_picture(self):
        srt = self.tmp / "words.srt"
        srt.write_text("1\n00:00:00,000 --> 00:00:01,000\nHello there\n", encoding="utf-8")
        new = self.window.current.settings.copy()
        new.edit.subtitles.file = str(srt)
        self.window.push_settings(new, "Captions")
        self.assertEqual(self.window.view.caption.text, "Hello there")
        self.window.player.seek(2.0)
        pump(3, lambda: self.window.view.caption is None)
        self.assertIsNone(self.window.view.caption)


class ExportWindowTests(WindowCase):

    def setUp(self):
        super().setUp()
        self.hold_exports()

    def test_it_starts_with_all_files_unless_some_were_picked_out(self):
        self.load(self.a, self.b, self.c)
        window = self.window
        window.select_only_current()
        export = window.build_export("phone")
        self.assertEqual(export.which, "all")
        self.assertEqual(export.export_button.text(), "Export 3 files")
        export.which_buttons["this"].click()
        self.assertEqual(export.export_button.text(), "Export 1 of 3")
        window.finish_export(True)
        self.assertEqual(len(self.jobs()), 1)
        export = window.build_export("phone")  # the answer is remembered in this work
        self.assertEqual(export.which, "this")
        window.finish_export(False)
        window.items[1].list_item.setSelected(True)
        export = window.build_export("phone")
        self.assertEqual(export.which, "selected")
        window.finish_export(False)

    def test_reels_make_only_the_files_vertical_that_have_no_shape_of_their_own(self):
        first, second, third = self.load(self.a, self.b, self.c)
        first.settings.edit.aspect = (1, 1)
        window = self.window
        export = window.build_export("reels")
        self.assertTrue(export.shape_box.isChecked())
        self.assertIn("1 file keeps the shape you chose", export.summary.text())
        window.finish_export(True)
        self.assertEqual(
            [job.settings.edit.aspect for job in self.jobs()], [(1, 1), (9, 16), None])
        # the third is vertical already; and the shape was for this export only
        self.assertEqual([i.settings.edit.aspect for i in window.items], [(1, 1), None, None])

    def test_setting_the_crop_leads_back_to_the_same_export(self):
        self.load(self.a)
        window = self.window
        export = window.build_export("reels")
        export.crop_button.click()
        window.finish_export(False)
        self.assertEqual(window.current.settings.edit.aspect, (9, 16))
        self.assertFalse(window.continue_button.isHidden())
        with mock.patch.object(type(window), "open_export") as opened:
            window.continue_button.click()
        opened.assert_called_once_with("reels", "this")

    def test_files_that_are_too_long_for_the_limit_are_named_and_left_out(self):
        first, second = self.load(self.a, self.b)
        first.info = MediaInfo(duration=7200.0, width=1920, height=1080, has_audio=True, fps=30.0)
        window = self.window
        export = window.build_export("discord")
        self.assertIn("first.mp4", export.summary.text())
        self.assertIn("too long", export.summary.text())
        self.assertEqual(export.export_button.text(), "Export 1 file")
        window.finish_export(True)
        self.assertEqual([job.source for job in self.jobs()], [self.b])
        second.info = first.info
        export = window.build_export("discord")
        self.assertFalse(export.export_button.isEnabled())
        self.assertIn("fits in 10 MB", export.problem.text())
        window.finish_export(False)

    def test_it_wakes_up_when_the_last_file_has_loaded(self):
        window = self.window
        gate = threading.Event()
        from video_converter.ui.main_window import library

        real = library.probe_file

        def slow(ffmpeg, path, registry=None):
            if path == self.b:
                gate.wait(20)
            return real(ffmpeg, path, registry)

        with mock.patch.object(library, "probe_file", slow):
            window.add_paths([self.a, self.b])
            self.assertTrue(pump(20, lambda: not window.items[0].loading))
            export = window.build_export("phone")
            self.assertFalse(export.export_button.isEnabled())
            self.assertIn("1 of 2", export.problem.text())
            gate.set()
            self.assertTrue(pump(20, export.export_button.isEnabled))
        window.finish_export(False)

    def test_cancel_changes_nothing(self):
        item, = self.load(self.a)
        before = item.settings.copy()
        window = self.window
        export = window.build_export("discord")
        export.cards["gif"].click()
        window.inspector.gif_fps_box.setCurrentIndex(0)
        window.finish_export(False)
        self.assertEqual(item.settings, before)
        self.assertEqual(window.undo_stack.count(), 0)
        self.assertEqual(window.inspector.format_box.currentData(), "mp4")  # the panel is its own

    def test_changing_an_option_makes_it_your_own_mix(self):
        self.load(self.a, self.b)
        window = self.window
        export = window.build_export("phone")
        window.inspector.crf_box.setCurrentIndex(2)
        self.assertIsNone(export.destination)
        window.finish_export(True)
        self.assertEqual([job.settings.edit.crf for job in self.jobs()], [28, 28])
        self.assertEqual([job.settings.edit.frame_rate for job in self.jobs()], [60, 60])

    def test_the_fast_way_copies_what_it_can(self):
        first, second = self.load(self.a, self.b)
        first.settings.edit.start = 1.0
        window = self.window
        window._set_output_folder(self.tmp / "fast")
        export = window.build_export("same")
        export.quick_box.click()
        self.assertIn("1 file is copied", export.summary.text())
        window.finish_export(True)
        self.assertEqual([job.quick for job in self.jobs()], [True, False])
        window.queue.resume()
        self.assertTrue(pump(60, lambda: not window.queue.busy))
        self.assertEqual([job.state.value for job in self.jobs()], ["Done", "Done"])
        self.assertEqual(self.jobs()[0].output.name, "first (cut).mp4")

    def test_one_video_is_one_job_in_the_order_of_the_list(self):
        self.load(self.a, self.b)
        window = self.window
        window.set_one_video(True)
        export = window.build_export("phone")
        self.assertIn("One video from 2 files", export.what_label.text())
        self.assertTrue(export.which_bar.isHidden())
        window.finish_export(True)
        job, = self.jobs()
        self.assertEqual([clip.source for clip in job.clips], [self.a, self.b])
        self.assertEqual(job.settings.edit.frame_rate, 60)

    def test_a_failed_export_can_be_tried_again(self):
        self.load(self.a)
        window = self.window
        window.queue.resume()
        with mock.patch.object(window.queue, "runner", side_effect=OSError("disk full")):
            window.export_files(window.items)
            self.assertTrue(pump(20, lambda: not window.queue.busy))
            pump(0.2)
        self.assertEqual(window.exports_button.objectName(), "statusBad")
        self.assertIn("couldn't be exported", window.messages.words.text())
        window.queue.pause()
        row = next(iter(window.queue_panel.rows.values()))
        self.assertFalse(row.retry_button.isHidden())
        row.retry_button.click()
        self.assertEqual(len(self.jobs()), 1)
        self.assertNotEqual(self.jobs()[0].state.value, "Failed")

    def test_a_finished_export_says_where_it_is(self):
        self.load(self.a)
        window = self.window
        window._set_output_folder(self.tmp / "done")
        window.queue.resume()
        window.export_files(window.items)
        self.assertTrue(pump(60, lambda: not window.queue.busy))
        self.assertTrue(pump(3, lambda: "is ready" in window.messages.words.text()))
        with mock.patch("video_converter.ui.main_window.exporting.show_in_folder") as show:
            window.messages.button.click()
        show.assert_called_once_with(self.jobs()[0].output)


class VoiceTests(WindowCase):

    def test_a_recording_stays_with_the_file_it_was_made_for(self):
        first, second = self.load(self.a, self.b)
        window = self.window
        window._recording_for, window._recording_at = first, 0.75
        window.media_list.setCurrentRow(1)
        window._recording_done(self.song, 1.0)
        self.assertEqual([c.at for c in first.settings.edit.voices], [0.75])
        self.assertEqual(second.settings.edit.voices, [])
        window.undo_stack.undo()
        self.assertEqual(first.settings.edit.voices, [])

    def test_a_slip_is_not_kept(self):
        item, = self.load(self.a)
        self.window.add_recording(self.song, 0.0, 0.1)
        self.assertEqual(item.settings.edit.voices, [])
        self.assertIn("Nothing was recorded", self.window.statusBar().currentMessage())

    def test_recording_over_one_video_waits_for_the_whole_of_it(self):
        self.load(self.a, self.b)
        window = self.window
        window.set_one_video(True)
        with mock.patch.object(type(window), "_open_microphone"):
            window.start_recording()
            self.assertTrue(window.whole and window.record_when_ready)
            self.assertFalse(window._countdown.isActive())
            self.assertTrue(pump(60, lambda: window._countdown.isActive()))
            self.assertIs(window.player.source, window._whole_file)
            window.toggle_recording()  # thought better of it
            self.assertFalse(window._countdown.isActive())

    def test_closing_while_recording_keeps_what_was_said(self):
        item, = self.load(self.a)
        window = self.window
        window.recorder = mock.Mock()
        window._recording_for = item
        self.assertFalse(window.close())
        window.recorder.stop.assert_called_once()
        window.recorder.deleteLater = lambda: None
        window._recording_done(self.song, 1.0)
        self.assertTrue(window.closed)
        self.assertEqual(len(item.settings.edit.voices), 1)


class StartPageTests(WindowCase):

    def test_files_from_the_start_page_are_new_work(self):
        self.load(self.a)
        window = self.window
        window.cut_at("split", 1.0)
        window.show_home()
        window.add_paths([self.b])
        self.assertEqual([i.path for i in window.items], [self.b])
        self.assertEqual([p.name for p in window.projects.list()], ["first"])

    def test_a_job_is_for_the_file_that_was_just_chosen(self):
        self.load(self.a)
        window = self.window
        window.show_home()
        with mock.patch("video_converter.ui.main_window.library.QFileDialog.getOpenFileNames",
                        return_value=([str(self.b)], "")):
            window.home.job_buttons["vertical"].click()
        self.assertTrue(pump(20, lambda: window.current and not window.current.loading))
        self.assertEqual(window.current.path, self.b)
        self.assertEqual(window.current.settings.edit.aspect, (9, 16))


class SearchTests(WindowCase):

    def names(self, word):
        from video_converter.ui.search import rank

        entries = self.window.search_entries()
        found = [(r, n, e.name) for n, e in enumerate(entries) if (r := rank(e, word)) is not None]
        return [name for _, _, name in sorted(found)]

    def test_everyday_words_find_the_tool(self):
        self.load(self.a)
        for word, name in (("mp3", "Get the sound (MP3)"), ("blur", "Hide something"),
                           ("dark", "Dark or light"), ("subtitles", "Captions"), ("slow", "Speed"),
                           ("compress", "Make the file smaller"), ("MICRO", "Record your voice"),
                           ("rotate", "Turn and mirror"), ("صمت", "Remove silences…"),
                           ("تدوير", "Turn and mirror")):
            self.assertIn(name, self.names(word), word)
        self.assertEqual(self.names("zzzz"), [])

    def test_every_entry_leads_somewhere(self):
        self.load(self.a, self.b)
        window = self.window
        no_windows = mock.patch.multiple(
            type(window), choose_files=mock.DEFAULT, choose_folder=mock.DEFAULT,
            open_settings=mock.DEFAULT, report_problem=mock.DEFAULT, open_export=mock.DEFAULT,
            remove_silences=mock.DEFAULT, open_times=mock.DEFAULT, save_frame_image=mock.DEFAULT)
        with no_windows:
            for entry in window.search_entries():
                entry.run()

    def test_every_control_of_the_tools_can_be_reached(self):
        """Nothing of the panels is left without a place in the window."""
        self.load(self.a)
        inspector = self.window.inspector
        places = [
            *inspector.pages.values(), inspector.shape_bar, inspector.export_options,
            inspector.times
        ]
        for section in inspector.sections:
            self.assertTrue(
                any(place is section or place.isAncestorOf(section) for place in places),
                section.objectName())


class UpdateTests(WindowCase):

    RELEASE = Release(
        "99.0.0", "https://example.invalid/r",
        autoupdate.Asset("https://example.invalid/i.exe", 10, "0" * 64))

    def offered(self, folder=Path("C:/App"), fetched=Path("new.exe"), **patches):
        window = self.window
        with mock.patch.object(autoupdate, "program_folder", return_value=folder), \
                mock.patch.object(type(window), "_fetch_update") as fetch:
            window._on_update_checked(None, self.RELEASE)
        if fetch.called and fetched is not None:
            window._on_update_fetched(self.RELEASE, fetched)
        return window, fetch

    def test_an_installed_copy_fetches_it_and_then_asks(self):
        window, fetch = self.offered(fetched=None)
        fetch.assert_called_once()
        self.assertTrue(window.update_banner.isHidden())  # nothing to say until it is there
        window._on_update_fetched(self.RELEASE, Path("new.exe"))
        self.assertFalse(window.update_banner.isHidden())
        self.assertIn("99.0.0 is ready", window.update_label.text())
        self.assertFalse(window.update_restart.isHidden())
        window.update_ready = None

    def test_the_portable_copy_offers_the_download(self):
        window, fetch = self.offered(folder=None)
        fetch.assert_not_called()
        self.assertFalse(window.update_download.isHidden())
        self.assertTrue(window.update_restart.isHidden())

    def test_switched_off_it_only_says_so(self):
        self.window.auto_update_action.setChecked(False)
        window, fetch = self.offered()
        fetch.assert_not_called()
        self.assertFalse(window.update_download.isHidden())

    def test_restart_now_saves_the_work_and_hands_it_over(self):
        self.load(self.a)
        self.window.cut_at("split", 1.0)
        window, _ = self.offered()
        with mock.patch.object(autoupdate, "start_install") as start:
            window.update_restart.click()
        self.assertTrue(window.closed)
        start.assert_called_once()
        installer, release, reopen, resume = start.call_args.args
        self.assertEqual((installer, reopen), (Path("new.exe"), True))
        self.assertEqual(resume, {"project": window.project.id})

    def test_never_during_an_export(self):
        window, _ = self.offered()
        busy = mock.patch.object(
            type(window.queue), "busy", new_callable=mock.PropertyMock, return_value=True)
        with mock.patch.object(autoupdate, "start_install") as start, busy:
            window.install_update()
        start.assert_not_called()
        self.assertFalse(window.closed)
        window.update_ready = None

    def test_otherwise_it_is_installed_when_the_app_closes(self):
        window, _ = self.offered()
        window.update_skip.click()
        with mock.patch.object(autoupdate, "start_install") as start:
            window.close()
        start.assert_called_once_with(Path("new.exe"), self.RELEASE, False)

    def test_an_installer_that_will_not_start_leaves_the_app_open(self):
        window, _ = self.offered()
        problem = autoupdate.UpdateError("changed")
        with mock.patch.object(autoupdate, "start_install", side_effect=problem):
            window.install_update()
        self.assertFalse(window.closed)
        self.assertFalse(window.update_download.isHidden())


class SettingsTests(WindowCase):

    def test_changes_count_at_once_and_are_kept(self):
        item, = self.load(self.a)
        window = self.window
        window.build_settings("video")
        window.gpu_action.setChecked(False)
        self.assertFalse(item.settings.edit.use_gpu)
        self.assertFalse(window._saved_bool("useGraphicsCard", True))
        window.set_theme_choice("light")
        self.assertEqual(window.store.value("theme"), "light")
        window.set_theme_choice("dark")

    def test_a_speech_model_can_be_deleted(self):
        from video_converter import speech_models

        root = self.tmp / "models"
        model = next(iter(speech_models.MODELS.values()))
        folder = speech_models.model_path(model, root)
        folder.mkdir(parents=True)
        (folder / "x.bin").write_bytes(b"1")
        speech_models.delete_model(model, root)
        self.assertFalse(folder.exists())
        speech_models.delete_model(model, root)  # nothing there: nothing happens


class ModelDownloadTests(WindowCase):
    """Getting a speech model from Settings. The network is a stand-in."""

    def setUp(self):
        super().setUp()
        from tests.test_speech_models import FakeServer, tiny_model
        from video_converter import speech_models

        self.root = self.tmp / f"models-{self.id().split('.')[-1]}"
        self.server, self.gate = FakeServer(), threading.Event()
        self.gate.set()
        models = {
            "fast": tiny_model(),
            "balanced": dataclasses.replace(tiny_model(), folder="two")
        }

        def download(model, root, report, cancel_event):
            report(0.5, 1, 2)
            while not self.gate.wait(0.02):
                if cancel_event.is_set():
                    raise ConversionCancelled()
            return speech_models.download_model(
                model, root, report, cancel_event, open_=self.server)

        patch = mock.patch.dict(speech_models.MODELS, models)
        patch.start()
        self.addCleanup(patch.stop)
        self.window.models_root = self.root
        self.window.model_downloads._download = download
        self.addCleanup(self.gate.set)

    def rows(self, settings):
        from video_converter.ui.model_downloads import ModelRow

        return {row.key: row for row in settings.findChildren(ModelRow)}

    def test_it_is_downloaded_checked_and_can_be_deleted_again(self):
        settings = self.window.build_settings("captions")
        row = self.rows(settings)["fast"]
        self.assertEqual(row.button.text(), "Download")
        self.gate.clear()
        row.button.click()
        self.assertTrue(pump(5, lambda: "50%" in row.status.text()))
        self.assertEqual(row.button.text(), "Cancel")
        self.assertFalse(row.bar.isHidden())
        self.gate.set()
        self.assertTrue(pump(10, lambda: row.button.text() == "Delete"))
        self.assertEqual(row.status.text(), "On this PC")
        self.assertTrue(row.bar.isHidden())
        self.assertIn("make captions now", self.window.messages.words.text())
        with mock.patch.object(dialogs, "question", return_value=True):
            row.button.click()
        self.assertEqual(row.button.text(), "Download")
        self.assertFalse((self.root / "tiny").exists())

    def test_it_goes_on_while_settings_is_closed_and_is_shown_when_it_opens_again(self):
        first = self.window.build_settings("captions")
        self.gate.clear()
        self.rows(first)["fast"].button.click()
        self.rows(first)["balanced"].button.click()
        self.assertTrue(pump(5, lambda: "50%" in self.rows(first)["fast"].status.text()))
        self.assertEqual(self.rows(first)["balanced"].status.text(), "Waiting")
        first.reject()
        first.deleteLater()
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        again = self.rows(self.window.build_settings("captions"))
        self.assertEqual(again["fast"].button.text(), "Cancel")
        self.gate.set()
        self.assertTrue(
            pump(
                10, lambda: all(
                    r.button.text() == "Delete" for r in (again["fast"], again["balanced"]))))

    def test_cancelling_and_trying_again_after_a_problem(self):
        row = self.rows(self.window.build_settings("captions"))["fast"]
        self.gate.clear()
        row.button.click()
        self.assertTrue(pump(5, lambda: "50%" in row.status.text()))
        row.button.click()
        self.assertEqual(row.button.text(), "Download")
        self.assertTrue(pump(5, lambda: self.window.model_downloads._thread is None))
        self.assertFalse((self.root / "tiny").exists())
        self.gate.set()
        working, self.server.fail_after = self.server.fail_after, 1
        row.button.click()
        self.assertTrue(pump(10, lambda: row.button.text() == "Try again"))
        self.assertIn("internet", row.status.text())
        self.server.fail_after = working
        row.button.click()
        self.assertTrue(pump(10, lambda: row.button.text() == "Delete"))

    def test_closing_the_app_stops_it(self):
        row = self.rows(self.window.build_settings("captions"))["fast"]
        self.gate.clear()
        row.button.click()
        self.assertTrue(pump(5, lambda: "50%" in row.status.text()))
        thread = self.window.model_downloads._thread
        self.window.close()
        thread.join(5)
        self.assertFalse(thread.is_alive())


class ToolTests(WindowCase):
    """Only what can be used for the file on screen is on, and the open tool is not forgotten."""

    def on(self):
        return {key for key, button in self.window.tool_buttons.items() if button.isEnabled()}

    def test_a_tool_comes_back_with_a_file_it_can_be_used_for(self):
        window = self.window
        self.assertEqual(self.on(), set())
        bad = self.tmp / "bad.mp4"
        bad.write_bytes(b"x" * 900)
        self.load(self.a, bad)
        window.media_list.setCurrentRow(0)
        window.show_tool("shape")
        window.media_list.setCurrentRow(1)
        self.assertEqual(self.on(), set())
        self.assertEqual(window.tool, "")
        self.assertFalse(window.shape_bar.isVisible())
        self.assertEqual(window.view.nothing.state, "broken")
        self.assertFalse(window.play_button.isEnabled())
        window.media_list.setCurrentRow(0)
        self.assertEqual(window.tool, "shape")
        self.assertTrue(window.shape_bar.isVisible())
        self.assertEqual(self.on(), set(window.tool_buttons))

    def test_the_shape_bar_is_only_there_while_its_tool_is_open(self):
        item, = self.load(self.a)
        window = self.window
        window.show_tool("picture")
        new = item.settings.copy()
        new.edit.brightness = 0.1
        window.push_settings(new, "x")  # (showing the settings again used to bring it back)
        self.assertFalse(window.shape_bar.isVisible())

    def test_what_is_off_is_not_found_by_search_either(self):
        item, song = self.load(self.a, self.song)
        window = self.window
        window.media_list.setCurrentRow(0)
        names = {entry.name for entry in window.search_entries()}
        self.assertIn("Steady shaky video", names)
        window.media_list.setCurrentRow(1)
        names = {entry.name for entry in window.search_entries()}
        self.assertNotIn("Steady shaky video", names)
        self.assertIn("Volume", names)

    def test_nothing_is_cut_while_it_records(self):
        item, = self.load(self.a)
        window = self.window
        window.cut_at("split", 1.0)
        keep = list(item.settings.edit.keep)
        window.player.seek(2.0)
        window.media_list.setFocus()
        window._countdown.start()
        self.assertTrue(window.recording)
        window.inspector.voices.set_recording(True, "Recording… 0:01")
        for key in (Qt.Key.Key_S, Qt.Key.Key_X, Qt.Key.Key_I, Qt.Key.Key_O, Qt.Key.Key_Delete):
            QTest.keyClick(window.media_list, key)
        self.assertEqual(item.settings.edit.keep, keep)
        self.assertIsNone(item.settings.edit.start)
        self.assertEqual(len(window.items), 1)
        self.assertFalse(window.timeline.isEnabled())
        self.assertFalse(window.undo_action.isEnabled())
        self.assertEqual(window.view.note, "Recording… 0:01")
        window._countdown.stop()
        window.inspector.voices.set_recording(False)
        self.assertTrue(window.timeline.isEnabled())
        self.assertTrue(window.undo_action.isEnabled())
        self.assertEqual(window.view.note, "")

    def test_a_file_that_cannot_be_read_is_not_counted(self):
        bad = self.tmp / "bad.mp4"
        bad.write_bytes(b"x" * 900)
        self.load(self.a, self.b, bad)
        self.window.select_all_files()
        self.assertEqual(self.window.scope_label.text(), "Changing 2 files")

    def test_removing_a_file_that_cannot_be_read_leaves_the_other_selected_ones(self):
        bad = self.tmp / "bad.mp4"
        bad.write_bytes(b"x" * 900)
        self.load(self.a, self.b, bad)
        window = self.window
        window.media_list.setCurrentRow(2)
        window.select_all_files()
        window.view.nothing.buttons["remove"].click()
        self.assertEqual([item.path for item in window.items], [self.a, self.b])
        window.undo_stack.undo()
        self.assertEqual(len(window.items), 3)


class SoundOnlyTests(WindowCase):

    def test_a_song_beside_videos_stays_an_mp3(self):
        items = self.load(self.a, self.song)
        self.hold_exports()
        window = self.window
        window.media_list.setCurrentItem(items[0].list_item)
        window.build_export("phone")
        window.finish_export(True)
        outputs = {job.source.name: job.settings.output for job in self.jobs()}
        self.assertEqual(outputs["song.mp3"], OUTPUT_AUDIO)


class SliderTests(unittest.TestCase):
    """The slider that shows how far a value is from normal."""

    def setUp(self):
        from video_converter.ui.slider import Slider

        self.slider = Slider(100)
        self.addCleanup(self.slider.deleteLater)
        self.slider.setRange(50, 200)
        self.slider.resize(200, 24)

    def test_normal_is_in_the_middle_whatever_the_ends_are(self):
        self.assertEqual([self.slider.share(v) for v in (50, 100, 200)], [0.0, 0.5, 1.0])
        for value in range(50, 201, 10):
            self.assertEqual(self.slider.value_at(self.slider.share(value)), value)

    def test_it_follows_the_mouse_and_a_double_click_brings_normal_back(self):
        QTest.mousePress(self.slider, Qt.MouseButton.LeftButton, pos=QPoint(190, 12))
        self.assertEqual(self.slider.value(), 200)
        self.assertTrue(self.slider.isSliderDown())
        QTest.mouseMove(self.slider, QPoint(10, 12))
        QTest.mouseRelease(self.slider, Qt.MouseButton.LeftButton, pos=QPoint(10, 12))
        self.assertFalse(self.slider.isSliderDown())
        QTest.mouseDClick(self.slider, Qt.MouseButton.LeftButton, pos=QPoint(10, 12))
        self.assertEqual(self.slider.value(), 100)

    def test_it_runs_from_the_right_in_arabic(self):
        self.slider.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        QTest.mousePress(self.slider, Qt.MouseButton.LeftButton, pos=QPoint(190, 12))
        QTest.mouseRelease(self.slider, Qt.MouseButton.LeftButton, pos=QPoint(190, 12))
        self.assertEqual(self.slider.value(), 50)


class CaptionLayoutTests(unittest.TestCase):
    """Live captions are laid out like those of the export."""

    def test_lines_are_evened_out_like_libass_does(self):
        from video_converter.ui.caption_paint import balanced_lines

        self.assertEqual(
            balanced_lines("and the beach was still empty", len, 24),
            ["and the beach", "was still empty"])
        self.assertEqual(balanced_lines("one\ntwo words", len, 40), ["one", "two words"])
        self.assertEqual(balanced_lines("", len, 40), [""])


class QueueReasonTests(unittest.TestCase):

    def test_common_problems_say_what_to_do_and_others_what_happened(self):
        from video_converter.jobs import Job
        from video_converter.project import ClipSettings
        from video_converter.ui.queue_panel import reason

        with tempfile.TemporaryDirectory() as folder:
            clip = Path(folder) / "clip.mp4"
            clip.write_bytes(b"x")
            job = Job(clip, ClipSettings())
            for error, words in (("av_write: No space left on device", "disk is full"),
                                 ("out.mp4: Permission denied", "another folder"),
                                 ("song.mp3: No such file or directory",
                                  "needs is missing"), ("Unexpected error: something odd",
                                                        "something odd"), ("", "isn't known")):
                job.error = error
                self.assertIn(words, reason(job))
                self.assertNotIn("Unexpected error", reason(job))
            job.output_dir = Path(folder) / "gone"
            self.assertIn("folder it is saved in", reason(job))
            clip.unlink()
            self.assertIn(
                "clip.mp4 isn't where it was",
                reason(job).replace("\u2068", "").replace("\u2069", ""))


if __name__ == "__main__":
    unittest.main()
