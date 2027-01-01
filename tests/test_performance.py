"""The shortcuts that keep the app quick, and that they change nothing but the waiting: thumbnails
from keyframes, files that are ready before their pictures are read, the draft of a smooth preview,
low-priority background work, and the timeline's kept picture."""

import dataclasses
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtCore import QEvent, QSettings
    from PySide6.QtGui import QColor, QPixmap
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - depends on the environment
    QApplication = None

from video_converter import diagnostics, media, proxy  # noqa: E402
from video_converter.captions import TextItem  # noqa: E402
from video_converter.core import (  # noqa: E402
    ConversionError, MediaInfo, PausableEvent, find_ffmpeg, probe_media, run_ffmpeg, start_process,
)
from video_converter.media import extract_thumbnails  # noqa: E402
from video_converter.project import ClipSettings  # noqa: E402
from video_converter.proxy import (  # noqa: E402
    ProxyMaker, draft_command, needs_draft, proxy_command, spare_frames,
)
from video_converter.video import VideoEdit  # noqa: E402

FFMPEG = find_ffmpeg()
TIMEOUT = 30


def setUpModule():
    global app
    app = QApplication.instance() or QApplication([]) if QApplication is not None else None
    # The copies made here are the processor's, also on a PC whose graphics card could make them
    # (those are in test_card_previews.py).
    patcher = mock.patch.object(proxy, "known_encoder", return_value=None)
    patcher.start()
    unittest.addModuleCleanup(patcher.stop)


def pump(seconds, until=lambda: False):
    """Process Qt events until `until()` is true or time runs out. Returns until()."""
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        if QApplication is not None:
            QApplication.processEvents()
        time.sleep(0.01)
    return until()


def ffmpeg(*args):
    result = subprocess.run(
        [FFMPEG, "-hide_banner", "-nostdin", "-y", *map(str, args)], capture_output=True,
        text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise AssertionError(result.stderr[-2000:])
    return result.stderr


def make_video(path, seconds=4, size="320x180", rate=30, x264="keyint=30:scenecut=0", audio=True):
    """A video whose picture changes with every frame, with the keyframes `x264` asks for."""
    sound = ["-f", "lavfi", "-i", f"sine=duration={seconds}", "-c:a", "aac"] if audio else []
    ffmpeg(
        "-f", "lavfi", "-i", f"testsrc2=duration={seconds}:size={size}:rate={rate}", *sound,
        "-c:v", "libx264", "-preset", "veryfast", "-x264-params", x264, "-pix_fmt", "yuv420p",
        "-shortest", path)


def frame_times(path):
    text = ffmpeg(
        "-i", path, "-an", "-vf", "showinfo", "-fps_mode", "passthrough", "-f", "null", "-")
    return [float(t) for t in re.findall(r"pts_time:\s*([\d.]+)", text)]


class FolderCase(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)


# ----- thumbnails ------------------------------------------------------------------------------


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class KeyframeThumbnailTests(FolderCase):

    def runs(self, source, seconds, count):
        """The thumbnails, and for each ffmpeg run whether it read keyframes only."""
        seen = []
        real = media.run_tracked

        def watch(cmd, *args, **kwargs):
            seen.append(("nokey" in cmd, cmd.count("-i")))
            return real(cmd, *args, **kwargs)

        with mock.patch.object(media, "run_tracked", side_effect=watch):
            paths = extract_thumbnails(
                FFMPEG, source, self.tmp / f"{source.stem}-{count}", seconds, count=count)
        return paths, seen

    def test_thumbnails_far_apart_come_from_keyframes_and_all_differ(self):
        source = self.tmp / "often.mp4"
        make_video(source, seconds=24)
        paths, seen = self.runs(source, 24.0, 12)
        self.assertEqual(len({p.read_bytes() for p in paths}), 12)
        self.assertEqual(seen, [(True, 4)] * 3, "no exact (slow) seek was needed")

    def test_a_video_with_hardly_any_keyframes_still_gets_different_pictures(self):
        # One keyframe at the start: no quick seek finds another, so all are read exactly.
        source = self.tmp / "once.mp4"
        make_video(source, seconds=24, x264="keyint=9999:min-keyint=9999:scenecut=0")
        paths, seen = self.runs(source, 24.0, 12)
        self.assertEqual(len({p.read_bytes() for p in paths}), 12)
        self.assertEqual(sum(n for quick, n in seen if not quick), 12)

    def test_only_the_repeated_pictures_are_read_again(self):
        # A keyframe every 4 s and a thumbnail every 2: every other one repeats the one before it
        # (and the last two have no keyframe after them).
        source = self.tmp / "rarely.mp4"
        make_video(source, seconds=24, x264="keyint=120:min-keyint=120:scenecut=0")
        paths, seen = self.runs(source, 24.0, 12)
        self.assertEqual(len({p.read_bytes() for p in paths}), 12)
        self.assertEqual(sum(n for quick, n in seen if not quick), 7)

    def test_thumbnails_close_together_are_exact(self):
        source = self.tmp / "short.mp4"
        make_video(source, seconds=6)
        paths, seen = self.runs(source, 6.0, 12)
        self.assertEqual(len({p.read_bytes() for p in paths}), 12)
        self.assertFalse(any(quick for quick, _ in seen))


# ----- low priority ----------------------------------------------------------------------------


class BackgroundTests(unittest.TestCase):
    SAY_PRIORITY = (
        "import ctypes, os, sys\n"
        "if sys.platform == 'win32':\n"
        "    k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p\n"
        "    print(k.GetPriorityClass(ctypes.c_void_p(k.GetCurrentProcess())))\n"
        "else:\n"
        "    import time; time.sleep(0.5); print(os.getpriority(os.PRIO_PROCESS, 0))\n")

    def priority(self, **kwargs):
        proc = start_process(
            [sys.executable, "-c", self.SAY_PRIORITY], stdout=subprocess.PIPE, text=True, **kwargs)
        out, _ = proc.communicate(timeout=TIMEOUT)
        if proc.fve_job is not None:
            proc.fve_job.close()
        return int(out)

    def test_a_background_process_runs_below_the_others(self):
        usual, background = self.priority(), self.priority(background=True)
        if sys.platform == "win32":
            self.assertEqual(background, 0x4000)
        else:
            self.assertGreater(background, usual)

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_only_a_run_with_a_background_event_is_one(self):
        from video_converter.core import runner
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "a.mp4"
            cmd = [
                FFMPEG, "-y", "-f", "lavfi", "-i", "testsrc2=duration=0.2:size=64x64", "-progress",
                "pipe:1", "-nostats",
                str(out)
            ]
            for event, expected in ((PausableEvent(background=True), True),
                                    (PausableEvent(), False), (threading.Event(), False), (None,
                                                                                           False)):
                with self.subTest(event=event), \
                        mock.patch.object(runner, "start_process", wraps=start_process) as start:
                    run_ffmpeg(cmd, out, 0.2, None, event)
                    self.assertIs(start.call_args.kwargs["background"], expected)

    @unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
    def test_an_export_does_not_hold_up_the_thumbnails_and_the_waveform(self):
        # Below the usual priority they got nothing done while an export used every core (3.2.0).
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "clip.mp4"
            make_video(source, seconds=2)
            with mock.patch("video_converter.procs.start_process", wraps=start_process) as start:
                self.assertTrue(extract_thumbnails(FFMPEG, source, Path(tmp) / "exact", 2.0))
                self.assertTrue(
                    extract_thumbnails(FFMPEG, source,
                                       Path(tmp) / "quick", 2.0, count=2))
                self.assertTrue(media.extract_waveform(FFMPEG, source, 2.0))
            self.assertGreaterEqual(start.call_count, 4)
            for call in start.call_args_list:
                self.assertFalse(call.kwargs["background"], call.args[0])

    WAIT_AND_SAY = "import sys; sys.stdin.readline()\n" + SAY_PRIORITY

    @unittest.skipUnless(sys.platform == "win32", "only Windows starves background processes")
    def test_a_run_can_become_a_usual_one_and_a_background_one_again(self):
        for changes, expected in (((False, ), 0x20), ((False, True), 0x4000), ((), 0x4000)):
            with self.subTest(changes=changes):
                event = PausableEvent(background=True)
                proc = start_process(
                    [sys.executable, "-c", self.WAIT_AND_SAY], background=True,
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
                event.attach(proc)
                for background in changes:
                    event.set_background(background)
                out, _ = proc.communicate("go\n", timeout=TIMEOUT)
                proc.fve_job.close()
                self.assertEqual(int(out), expected)

    @unittest.skipUnless(sys.platform == "win32", "only Windows starves background processes")
    def test_a_change_made_while_the_run_was_starting_is_not_lost(self):
        event = PausableEvent(background=True)
        proc = start_process(
            [sys.executable, "-c", self.WAIT_AND_SAY], background=True, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, text=True)
        event.set_background(False)
        event.attach(proc)
        out, _ = proc.communicate("go\n", timeout=TIMEOUT)
        proc.fve_job.close()
        self.assertEqual(int(out), 0x20)


# ----- the draft and the copy ------------------------------------------------------------------


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class DraftTests(FolderCase):

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.source = cls.tmp / "source.mp4"
        make_video(cls.source, seconds=8, x264="keyint=60:min-keyint=60:scenecut=0")
        cls.info = probe_media(FFMPEG, cls.source)

    def test_only_a_copy_that_takes_a_while_gets_a_draft(self):

        def video(seconds, width=1920, height=1080, fps=60.0):
            return MediaInfo(duration=seconds, width=width, height=height, fps=fps)

        self.assertFalse(needs_draft(video(5.0)))
        self.assertTrue(needs_draft(video(60.0)))
        self.assertTrue(needs_draft(video(5.0, 3840, 2160)))
        self.assertFalse(needs_draft(video(None)))

    def test_a_draft_shows_each_keyframe_until_the_next_and_has_all_of_the_sound(self):
        out = self.tmp / "draft.mp4"
        run_ffmpeg(draft_command(FFMPEG, self.source, out, self.info), out, 8.0)
        times = frame_times(out)
        self.assertEqual(len(times), 8 * proxy.DRAFT_FPS, "a moment without a frame shows nothing")
        for moment, keyframe in ((0.5, 0), (1.5, 0), (3.0, 2), (5.5, 4), (7.7, 6)):
            with self.subTest(moment=moment):
                self.assertGreater(self.likeness(out, moment, keyframe), 35)
                other = 2 if keyframe != 2 else 4
                self.assertLess(self.likeness(out, moment, other), 25)
        info = probe_media(FFMPEG, out)
        self.assertTrue(info.has_audio)
        self.assertAlmostEqual(info.duration, self.info.duration, delta=0.1)

    def likeness(self, copy, moment, keyframe):
        """How much (PSNR, in dB) `copy` at `moment` looks like the source at `keyframe`."""
        stills = []
        for path, at in ((copy, moment), (self.source, keyframe)):
            stills.append(self.tmp / f"{path.stem}-{at}.png")
            if not stills[-1].exists():
                ffmpeg("-ss", at, "-i", path, "-frames:v", "1", "-update", "1", stills[-1])
        text = ffmpeg("-i", stills[0], "-i", stills[1], "-lavfi", "psnr", "-f", "null", "-")
        return float(re.search(r"average:([\d.]+|inf)", text).group(1))

    def maker(self, **kwargs):
        events, done = [], threading.Event()
        folder = self.tmp / f"copies-{self.id().split('.')[-1]}"

        def on_done(key, path, error):
            events.append(("done", path))
            done.set()

        maker = ProxyMaker(FFMPEG, folder, lambda key, fraction: None, on_done, **kwargs)
        self.addCleanup(maker.shutdown)
        return maker, events, done

    def test_the_draft_comes_before_the_copy(self):
        events = []
        maker, done_events, done = self.maker(
            on_draft=lambda key, path: events.append((key, path, path.is_file())))
        with mock.patch.object(proxy, "DRAFT_PIXELS", 1):
            maker.request("a", self.source, self.info)
        self.assertTrue(done.wait(TIMEOUT))
        self.assertEqual([(key, there) for key, _, there in events], [("a", True)])
        self.assertTrue(done_events[0][1].is_file())
        self.assertNotEqual(events[0][1], done_events[0][1])

    def test_no_draft_is_made_when_there_is_one_already(self):
        drafts = []
        maker, _, done = self.maker(on_draft=lambda key, path: drafts.append(path))
        with mock.patch.object(proxy, "DRAFT_PIXELS", 1):
            maker.request("a", self.source, self.info, draft=False)
        self.assertTrue(done.wait(TIMEOUT))
        self.assertEqual(drafts, [])

    def test_the_copies_give_way_or_not_as_told_the_running_one_too(self):
        started, go_on = threading.Event(), threading.Event()
        seen = []

        def run(cmd, output, duration, progress, cancel):
            seen.append(cancel)
            started.set()
            go_on.wait(TIMEOUT)
            output.write_bytes(b"x")

        maker, _, done = self.maker()
        with mock.patch.object(proxy, "run_ffmpeg", run), \
                mock.patch.object(proxy, "spare_frames", return_value=False):
            maker.request("a", self.source, self.info)
            self.assertTrue(started.wait(TIMEOUT))
            self.assertTrue(seen[0].background)
            maker.set_background(False)
            self.assertFalse(seen[0].background)
            maker.request("b", self.source, self.info)  # one asked for from now on
            self.assertFalse(maker._jobs["b"].cancel.background)
            maker.set_background(True)
            self.assertTrue(seen[0].background and maker._jobs["b"].cancel.background)
            go_on.set()
            self.assertTrue(done.wait(TIMEOUT))
            self.assertTrue(pump(TIMEOUT, lambda: not maker.active("b")))

    def test_a_draft_that_fails_does_not_stop_the_copy(self):
        drafts = []
        maker, events, done = self.maker(on_draft=lambda key, path: drafts.append(path))
        real = proxy.run_ffmpeg

        def no_draft(cmd, output, *args):
            if "nokey" in cmd:
                raise ConversionError("this sound can't be copied")
            return real(cmd, output, *args)

        with mock.patch.object(proxy, "DRAFT_PIXELS", 1), \
                mock.patch.object(proxy, "run_ffmpeg", side_effect=no_draft):
            maker.request("a", self.source, self.info)
            self.assertTrue(done.wait(TIMEOUT))
        self.assertEqual(drafts, [])
        self.assertTrue(events[0][1].is_file())


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class SpareFramesTests(FolderCase):
    """Which 60 fps videos can be copied without decoding all of their frames."""

    def clip(self, name, x264, rate=60):
        path = self.tmp / f"{name}.mp4"
        make_video(path, seconds=4, rate=rate, x264=x264)
        return path, probe_media(FFMPEG, path)

    def test_every_other_frame_can_be_spared_and_the_copy_stays_the_same(self):
        path, info = self.clip("pyramid", "keyint=60:scenecut=0:bframes=3:b-adapt=0:b-pyramid=2")
        self.assertTrue(spare_frames(FFMPEG, path, info))
        copies = []
        for skip in (False, True):
            out = self.tmp / f"copy-{skip}.mp4"
            run_ffmpeg(proxy_command(FFMPEG, path, out, info, skip), out, 4.0)
            copies.append(out)
        self.assertEqual(frame_times(copies[0]), frame_times(copies[1]))
        likeness = ffmpeg("-i", copies[0], "-i", copies[1], "-lavfi", "ssim", "-f", "null", "-")
        self.assertGreater(float(re.search(r"All:([\d.]+)", likeness).group(1)), 0.97)

    def test_a_video_that_would_be_left_with_too_few_frames_is_decoded_whole(self):
        # Three frames out of four aren't built on: leaving them out would make it 15 fps.
        path, info = self.clip("sparse", "keyint=60:scenecut=0:bframes=3:b-adapt=0:b-pyramid=0")
        self.assertFalse(spare_frames(FFMPEG, path, info))

    def test_a_30_fps_video_is_not_even_looked_at(self):
        info = MediaInfo(duration=60.0, width=3840, height=2160, fps=30.0)
        with mock.patch.object(proxy, "run_tracked") as run:
            self.assertFalse(spare_frames(FFMPEG, Path("a.mp4"), info))
        run.assert_not_called()

    def test_a_check_that_fails_means_no(self):
        info = MediaInfo(duration=60.0, width=1920, height=1080, fps=60.0)
        self.assertFalse(spare_frames(FFMPEG, self.tmp / "nope.mp4", info))
        with mock.patch.object(proxy, "run_tracked",
                               side_effect=subprocess.TimeoutExpired("ffmpeg", 15)):
            self.assertFalse(spare_frames(FFMPEG, Path("a.mp4"), info))


# ----- the window ------------------------------------------------------------------------------


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class WindowTests(FolderCase):
    LIBRARY = "video_converter.ui.main_window.library"

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.files = [cls.tmp / f"{name}.mp4" for name in ("first", "second", "third")]
        for path in cls.files:
            make_video(path, seconds=8, x264="keyint=60:min-keyint=60:scenecut=0")

    def setUp(self):
        from video_converter.ui.main_window import MainWindow
        ini = self.tmp / f"{self.id().split('.')[-1]}.ini"
        self.window = MainWindow(FFMPEG, QSettings(str(ini), QSettings.Format.IniFormat))
        self.window.resize(1200, 800)
        self.window.show()

    def tearDown(self):
        window, tmpdir = self.window, self.window.tmpdir
        window.close()
        window.loader.shutdown(wait=True)
        self.assertFalse(tmpdir.exists(), "the window left its temp folder behind")
        window.deleteLater()
        self.window = None
        QApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
        pump(0.05)

    def hold(self, name):
        """Make a reading function of the library wait. Returns the gate and who was read."""
        from video_converter.ui.main_window import library
        gate, read = threading.Event(), []
        real = getattr(library, name)

        def wait(ffmpeg, source, *args, **kwargs):
            read.append(Path(source).stem)
            gate.wait(TIMEOUT)
            return real(ffmpeg, source, *args, **kwargs)

        patcher = mock.patch(f"{self.LIBRARY}.{name}", side_effect=wait)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(gate.set)
        return gate, read

    def test_previews_only_give_way_while_nothing_is_exported(self):
        from video_converter.jobs import Job
        go_on = threading.Event()
        self.addCleanup(go_on.set)

        def runner(ffmpeg, job, progress):
            go_on.wait(TIMEOUT)
            raise ConversionError("it ends badly, which is an end too")

        self.window.queue.runner = runner
        self.assertTrue(self.window.proxies._background_runs)
        for _ in range(2):
            self.window.queue.add(Job(self.files[0], ClipSettings(), self.tmp))
        self.assertTrue(pump(TIMEOUT, lambda: not self.window.proxies._background_runs))
        go_on.set()
        self.assertTrue(pump(TIMEOUT, lambda: self.window.proxies._background_runs))
        self.assertFalse(self.window.queue.busy)

    def test_a_file_can_be_played_and_edited_before_its_pictures_are_read(self):
        thumbs, _ = self.hold("extract_thumbnails")
        wave, _ = self.hold("extract_waveform")
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(pump(TIMEOUT, lambda: not item.loading))
        self.assertTrue(item.reading)
        self.assertEqual(self.window.player.source, item.path)
        self.assertTrue(pump(TIMEOUT, lambda: self.window.view.raw is not None))
        self.assertEqual(self.window.timeline.duration, item.info.duration)
        self.assertIn("320", item.list_item.text())
        self.assertEqual(self.window.timeline.wave_message(), "Loading…")
        wave.set()
        self.assertTrue(pump(TIMEOUT, lambda: self.window.timeline.waveform))
        self.assertEqual(self.window.timeline.thumbnails, [])
        thumbs.set()
        self.assertTrue(pump(TIMEOUT, lambda: len(self.window.timeline.thumbnails) == 12))
        self.assertFalse(item.reading)

    def test_the_selected_file_is_read_before_the_ones_that_were_added_earlier(self):
        gate, read = self.hold("extract_thumbnails")
        self.hold("extract_waveform")[0].set()
        self.window.loader.shutdown(wait=True)
        from video_converter.procs import DaemonPool
        self.window.loader = DaemonPool(1, "one-at-a-time")
        self.window.add_paths(self.files)
        self.assertTrue(pump(TIMEOUT, lambda: not any(i.loading for i in self.window.items)))
        self.assertTrue(pump(TIMEOUT, lambda: read))
        self.window.media_list.setCurrentRow(2)
        gate.set()
        self.assertTrue(pump(TIMEOUT, lambda: not any(i.reading for i in self.window.items)))
        self.assertEqual(read, ["first", "third", "second"])

    def test_a_file_removed_while_it_is_read_and_brought_back_is_read_after_all(self):
        gate, _ = self.hold("extract_thumbnails")
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(pump(TIMEOUT, lambda: not item.loading))
        self.window.remove_selected()
        gate.set()
        pump(0.3)
        self.window.undo_stack.undo()
        self.assertTrue(pump(TIMEOUT, lambda: not item.reading), "the file was never read")
        self.assertEqual(len(item.thumbs), 12)
        self.assertTrue(item.waveform)

    def test_a_file_removed_before_its_details_are_read_and_brought_back_loads(self):
        gate, _ = self.hold("probe_file")
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.window.remove_selected()
        gate.set()
        pump(0.3)
        self.window.undo_stack.undo()
        self.assertTrue(pump(TIMEOUT, lambda: not item.reading), "stuck on Loading…")
        self.assertEqual(item.error, "")

    # ----- the draft of a smooth preview

    def big_videos(self):
        """Every video counts as big, and as one whose copy takes a while. The smooth copies wait
        until the returned event is set; the drafts don't."""
        for name, value in (("BIG_PIXELS", 100), ("DRAFT_PIXELS", 1), ("PROXY_LONG_SIDE", 160)):
            patcher = mock.patch.object(proxy, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        release, real = threading.Event(), proxy.run_ffmpeg

        def run(cmd, output, duration, on_progress, cancel_event, cwd=None):
            while "nokey" not in cmd and not release.is_set() and not cancel_event.is_set():
                time.sleep(0.01)
            return real(cmd, output, duration, on_progress, cancel_event, cwd)

        patcher = mock.patch.object(proxy, "run_ffmpeg", side_effect=run)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(release.set)
        return release

    def draft_plays(self, item):
        return pump(TIMEOUT, lambda: item.draft and self.window.player.source == item.draft)

    def shows(self, seconds):
        """Seek, and return the picture that is shown there."""
        window, seen = self.window, []
        window.view.framePainted.connect(lambda: seen.append(1))
        window.player.seek(seconds)
        self.assertTrue(pump(TIMEOUT, lambda: seen), f"no picture at {seconds} s")
        pump(0.15)
        return window.view.raw.copy()

    def test_the_draft_plays_until_the_smooth_copy_replaces_it_at_the_same_moment(self):
        release = self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item), "the draft never played")
        self.assertIsNone(item.proxy)
        self.assertIn("Preparing", self.window.preview_status.text())
        draft = item.draft
        self.assertTrue(pump(TIMEOUT, lambda: self.window.view.raw is not None))
        early, late = self.shows(3.0), self.shows(7.5)  # keyframes at 2 s and at 6 s
        self.assertNotEqual(early, late, "scrubbing the draft always shows the same picture")
        release.set()
        self.assertTrue(
            pump(TIMEOUT, lambda: item.proxy and self.window.player.source == item.proxy))
        self.assertTrue(pump(TIMEOUT, lambda: self.window.player._resume is None))
        self.assertAlmostEqual(self.window.player.position, 7.5, delta=0.1)
        self.assertIsNone(item.draft)
        self.assertTrue(pump(TIMEOUT, lambda: not draft.exists()), "the draft was left behind")

    def test_the_draft_plays_with_its_sound_to_the_end(self):
        self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item))
        self.window.player.seek(7.0)
        pump(0.3)
        self.window.player.toggle()
        self.assertTrue(self.window.player.playing)
        self.assertTrue(
            pump(TIMEOUT, lambda: self.window.player.position > 7.6), "the draft doesn't play")

    def test_going_back_to_a_file_plays_the_draft_it_has(self):
        self.big_videos()
        self.window.add_paths(self.files[:2])
        first, second = self.window.items
        self.assertTrue(self.draft_plays(first))
        self.window.media_list.setCurrentRow(1)
        self.assertTrue(self.draft_plays(second))
        self.window.media_list.setCurrentRow(0)
        self.assertEqual(self.window.player.source, first.draft)

    def test_without_the_smooth_copy_the_original_plays_not_the_draft(self):
        self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item))
        self.window.proxies.cancel(item)
        self.window._on_proxy_done(item, None, "no space")
        self.assertEqual(self.window.player.source, item.path)
        self.assertIsNone(item.draft)

    def test_play_as_it_is_and_back(self):
        self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item))
        self.window.set_play_original(item, True)
        self.assertEqual(self.window.player.source, item.path)
        self.window.set_play_original(item, False)
        self.assertEqual(self.window.player.source, item.draft)

    def test_smooth_previews_off_and_on_still_ends_with_the_smooth_copy(self):
        release = self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item))
        self.window.set_smooth_previews(False)
        self.assertEqual(self.window.player.source, item.path)
        self.window.set_smooth_previews(True)
        self.assertEqual(self.window.player.source, item.draft)
        release.set()
        self.assertTrue(
            pump(TIMEOUT, lambda: item.proxy and self.window.player.source == item.proxy))

    def test_a_draft_that_will_not_play_gives_way_to_the_first_picture(self):
        self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item))
        self.window._on_player_error("decoder said no")
        self.assertIsNone(self.window.player.source)
        self.assertIsNone(item.draft)
        self.assertFalse(item.proxy_failed, "the smooth copy is still wanted")

    def test_removing_the_file_deletes_its_draft(self):
        self.big_videos()
        self.window.add_paths(self.files[:1])
        item = self.window.items[0]
        self.assertTrue(self.draft_plays(item))
        draft = item.draft
        self.window.remove_selected()
        self.assertTrue(pump(TIMEOUT, lambda: not draft.exists()), "the draft was left behind")


# ----- the timeline ----------------------------------------------------------------------------


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class TimelinePictureTests(unittest.TestCase):
    """The timeline keeps everything but the playhead as a picture: moving the playhead must not
    paint the rest again, and every other change must."""

    def setUp(self):
        from video_converter.ui.timeline import Timeline
        self.timeline = self.new(Timeline)
        self.painted = 0
        real = self.timeline._paint_layer

        def count(*args):
            self.painted += 1
            return real(*args)

        self.timeline._paint_layer = count
        self.timeline.show()
        self.timeline.grab()

    def new(self, kind):
        timeline = kind()
        self.addCleanup(timeline.deleteLater)
        timeline.resize(800, 160)
        timeline.setDuration(100.0)
        timeline.setKeep([(k * 1.0, k + 0.6) for k in range(100)])
        timeline.setWaveform([0.5, 1.0] * 300)
        return timeline

    def test_moving_the_playhead_paints_nothing_else(self):
        before = self.painted
        for k in range(30):
            self.timeline.setPosition(k * 3.0)
            self.timeline.grab()
        self.assertEqual(self.painted, before)

    def test_after_moving_it_looks_like_one_painted_from_scratch(self):
        from video_converter.ui.timeline import Timeline
        self.timeline.setPosition(20.0)
        self.timeline.repaint()
        self.timeline.setPosition(71.3)
        fresh = self.new(Timeline)
        fresh.setPosition(71.3)
        self.assertEqual(self.timeline.grab().toImage(), fresh.grab().toImage())

    def test_every_other_change_shows(self):
        from video_converter.ui import theme
        red = QPixmap(80, 46)
        red.fill(QColor("red"))
        changes = {
            "duration":
            lambda t: t.setDuration(50.0),
            "trim":
            lambda t: t.setTrim(5.0, 40.0),
            "cuts":
            lambda t: t.setKeep([(0.0, 10.0)]),
            "texts":
            lambda t: t.setTexts([[(1.0, 9.0)]], 0),
            "selected text":
            lambda t: t.setTexts([[(1.0, 9.0)]], -1),
            "thumbnails":
            lambda t: t.setThumbnails([red] * 3),
            "waveform":
            lambda t: t.setWaveform([0.1] * 600),
            "size":
            lambda t: t.resize(640, 160),
            "colors":
            lambda t: self.enterContext(mock.patch.dict(theme._current, {"track": "#123456"})),
            "nothing left":
            lambda t: t.clear(),
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                before = self.timeline.grab().toImage()
                change(self.timeline)
                self.assertNotEqual(self.timeline.grab().toImage(), before)

    def test_settings_that_are_the_same_as_before_paint_nothing(self):
        self.timeline.setTrim(5.0, 40.0)
        self.timeline.setTexts([[(1.0, 9.0)]], 0)
        self.timeline.grab()
        before = self.painted
        self.timeline.setTrim(5.0, 40.0)
        self.timeline.setTexts([[(1.0, 9.0)]], 0)
        self.timeline.setKeep(list(self.timeline.keep))
        self.timeline.grab()
        self.assertEqual(self.painted, before)


# ----- settings and start-up -------------------------------------------------------------------


class SettingsCopyTests(unittest.TestCase):

    def shared(self, one, other, path="settings"):
        """The parts that can be changed in place and are the same object in both."""
        found = []
        if dataclasses.is_dataclass(one):
            found += [path] if one is other else []
            for f in dataclasses.fields(one):
                found += self.shared(
                    getattr(one, f.name), getattr(other, f.name), f"{path}.{f.name}")
        elif isinstance(one, (list, dict, set)):
            found += [path] if one is other else []
            values = zip(one, other) if isinstance(one, list) else ()
            for n, (a, b) in enumerate(values):
                found += self.shared(a, b, f"{path}[{n}]")
        return found

    def test_a_copy_is_equal_and_shares_nothing_that_can_change(self):
        # (it walks every field, so a list added to the settings later is checked too)
        settings = ClipSettings(edit=VideoEdit(keep=[(0.0, 1.0), (2.0, 3.0)]))
        settings.edit.texts = [TextItem("one"), TextItem("two")]
        twin = settings.copy()
        self.assertEqual(twin, settings)
        self.assertEqual(self.shared(settings, twin), [])
        twin.edit.texts[0].text = "changed"
        twin.edit.keep.append((4.0, 5.0))
        twin.edit.logo.file = "logo.png"
        twin.edit.subtitles.file = "a.srt"
        self.assertEqual(settings.edit.texts[0].text, "one")
        self.assertEqual(len(settings.edit.keep), 2)
        self.assertEqual((settings.edit.logo.file, settings.edit.subtitles.file), ("", ""))


class StartupTests(unittest.TestCase):

    def test_the_start_does_not_wait_for_ffmpeg_to_say_its_version(self):
        gate = threading.Event()
        self.addCleanup(gate.set)

        def slow(_ffmpeg):
            gate.wait(TIMEOUT)
            return "9.9-slow"

        with mock.patch.object(diagnostics, "ffmpeg_version", side_effect=slow), \
                self.assertLogs(diagnostics.log, "INFO") as logged:
            started = time.monotonic()
            diagnostics.log_startup("ffmpeg.exe", background=True)
            self.assertLess(time.monotonic() - started, 5)
            self.assertFalse(any("9.9-slow" in line for line in logged.output))
            gate.set()
            self.assertTrue(
                pump(TIMEOUT, lambda: any("9.9-slow" in line for line in logged.output)))


if __name__ == "__main__":
    unittest.main()
