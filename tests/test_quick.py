"""The fast trim: when it is allowed, and that a copy has the right pictures and sound."""

import tempfile
import time
import unittest
from pathlib import Path

from video_converter.captions import TextItem
from video_converter.core import ConversionError, MediaInfo, find_ffmpeg, probe_media
from video_converter.sound import VoiceClip
from video_converter.video import VideoEdit
from video_converter.video.hide import HideArea
from video_converter.video.quick import keyframe_before, quick_trim, why_not

from tests import test_hide_and_voice  # (not its tests, which would run again here)
from tests.test_hide_and_voice import make, run

FFMPEG = find_ffmpeg()
EARS = test_hide_and_voice.RealTests()
INFO = MediaInfo(10.0, 1920, 1080, True, fps=30.0)


class AllowedTests(unittest.TestCase):

    def test_only_cuts_and_trims(self):
        ok = VideoEdit(aspect=None, start=1.0, keep=[(0, 2), (3, 9)], crf=18)
        self.assertEqual(why_not(ok, INFO, Path("a.MP4")), "")
        for name, value in (("speed", 2.0), ("speeds", [
            (0, 1, 2.0)
        ]), ("rotate", 90), ("flip", True), ("mute", True), ("volume", 3.0), ("reverse", True),
                            ("brightness", 0.1), ("look", "bw"), ("zoom", 1.5), ("fade_in", 1.0),
                            ("aspect", (9, 16)), ("resolution", 720), ("frame_rate", 30),
                            ("texts", [TextItem()]), ("hides", [HideArea()]), ("target_mb", 10.0),
                            ("voices", [VoiceClip("a.wav")]), ("sound_shift",
                                                               0.5), ("sound_tracks",
                                                                      [1]), ("stabilize", "light"),
                            ("music", "a.mp3"), ("normalize", True), ("audio_denoise", "light")):
            edit = ok.copy()
            setattr(edit, name, value)
            self.assertIn("Only cutting", why_not(edit, INFO, Path("a.mp4")), name)
        self.assertTrue(why_not(ok, INFO, Path("a.avi")))
        self.assertTrue(why_not(VideoEdit(aspect=None), INFO, Path("a.mp4")))
        self.assertTrue(why_not(ok, MediaInfo(10.0, has_audio=True), Path("a.mp4")))


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class RealTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        cls.sources = {}
        # a keyframe every second; every second starts white, with a beep
        for name, extra in (("it's a clip.mp4", ["-bf", "2"]), ("عربي.mkv", ["-bf", "0"])):
            cls.sources[name] = cls.tmp / name
            make(
                cls.sources[name], "-f", "lavfi", "-i",
                "color=black:s=320x180:r=30:d=10,geq=lum='if(lt(mod(T,1),0.099),235,16)':cb=128:"
                "cr=128", "-f", "lavfi", "-i",
                "aevalsrc='if(lt(mod(t,1),0.1),0.5*sin(2*PI*500*t),0)':s=48000:d=10", "-c:v",
                "libx264", "-g", "30", "-keyint_min", "30", "-sc_threshold", "0", *extra,
                "-pix_fmt", "yuv420p", "-c:a", "aac")

    def flashes(self, path):
        data = run(
            "-i", path, "-vf", "fps=30:start_time=0,scale=1:1,format=gray", "-f", "rawvideo", "-")
        return [
            n / 30 for n in range(len(data)) if data[n] > 128 and (n == 0 or data[n - 1] <= 128)
        ]

    def test_the_keyframe_before(self):
        for source in self.sources.values():
            for at, expected in ((0.0, 0.0), (3.4, 3.0), (3.0, 3.0), (9.9, 9.0)):
                self.assertAlmostEqual(
                    keyframe_before(FFMPEG, source, at), expected, delta=0.035, msg=(source, at))

    def test_picture_and_sound_of_the_copy(self):
        cases = {
            "trim": (VideoEdit(aspect=None, start=2.0, end=5.5), [0, 1, 2, 3]),
            "cuts": (
                VideoEdit(aspect=None, keep=[(0, 1.8), (4, 6.5),
                                             (8, 10)]), [0, 1, 1.8, 2.8, 3.8, 4.3, 5.3]),
            "between": (VideoEdit(aspect=None, start=2.5, end=5.5), [0, 1, 2, 3])
        }
        for source in self.sources.values():
            for name, (edit, marks) in cases.items():
                with self.subTest(source=source.suffix, name=name):
                    out = self.tmp / f"{name}-out{source.suffix}"
                    self.assertEqual(quick_trim(FFMPEG, source, out, edit), out)
                    seen, heard = self.flashes(out), EARS.heard(out, 500)
                    self.assertEqual((len(seen), len(heard)), (len(marks), ) * 2, (seen, heard))
                    # (the first picture stands still until the sound that belongs to it)
                    for flash, beep, mark in list(zip(seen, heard, marks))[1:]:
                        self.assertAlmostEqual(flash, mark, delta=0.4)
                        self.assertAlmostEqual(beep, flash, delta=0.1)
                    self.assertEqual(probe_media(FFMPEG, out).codec, "h264")

    def test_it_is_quick_and_leaves_the_rest_alone(self):
        source = next(iter(self.sources.values()))
        before = source.read_bytes()
        started = time.monotonic()
        quick_trim(FFMPEG, source, self.tmp / "fast.mp4", VideoEdit(aspect=None, start=1.0))
        self.assertLess(time.monotonic() - started, 5)
        self.assertEqual(source.read_bytes(), before)
        with self.assertRaises(ConversionError):
            quick_trim(FFMPEG, source, self.tmp / "no.mp4", VideoEdit())
        self.assertFalse((self.tmp / "no.mp4").exists())


if __name__ == "__main__":
    unittest.main()
