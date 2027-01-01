"""Photos in a joined video, and the transitions between its clips."""

import tempfile
import unittest
from pathlib import Path

from video_converter.core import find_ffmpeg, probe_media
from video_converter.video import (
    JoinJob, JoinPart, VideoEdit, VideoJob, convert_video, join_clips,
)
from video_converter.video.card import card_reads
from video_converter.video.join import join_overlaps

from tests import test_hide_and_voice
from tests.test_hide_and_voice import make, run

FFMPEG = find_ffmpeg()
EARS = test_hide_and_voice.RealTests()


class OverlapTests(unittest.TestCase):

    def test_a_transition_takes_at_most_half_of_a_clip(self):

        def edit(kind="none", seconds=0.5):
            return VideoEdit(transition=kind, transition_seconds=seconds)

        self.assertEqual(
            join_overlaps(
                [edit("fade"), edit("fade"),
                 edit(), edit("black", 3.0)], [5.0, 4.0, 2.0, 1.0]), [0.0, 0.5, 0.0, 0.5])
        self.assertEqual(join_overlaps([edit(), edit("odd")], [5.0, 5.0]), [0.0, 0.0])


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class RealTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        cls.clips = {}
        for name, grey, tone, rate in (("dark", "0x404040", 500, 30), ("light", "0xc0c0c0", 1500,
                                                                       25)):
            cls.clips[name] = cls.tmp / f"{name}.mp4"
            make(
                cls.clips[name], "-f", "lavfi", "-i", f"color={grey}:s=320x180:r={rate}:d=3", "-f",
                "lavfi", "-i", f"sine=f={tone}:d=3", "-af", "volume=10dB", "-c:v", "libx264",
                "-pix_fmt", "yuv420p", "-c:a", "aac")
        cls.photo = cls.tmp / "صورة photo.jpg"
        make(
            cls.photo, "-f", "lavfi", "-i",
            "color=white:s=300x402,format=rgb24,crop=300:401:0:0:exact=1", "-frames:v", "1",
            "-pix_fmt", "yuvj420p")

    def part(self, path, **edit):
        edit = {**dict(aspect=None, use_gpu=False), **edit}
        return JoinPart(path, VideoEdit(**edit))

    def brightness(self, path):
        """The brightness of the middle of every frame, at 30 a second."""
        return run(
            "-i", path, "-vf", "fps=30,crop=20:20,scale=1:1,format=gray", "-f", "rawvideo", "-")

    def test_a_photo_is_a_still_video(self):
        info = probe_media(FFMPEG, self.photo)
        self.assertEqual(
            (info.width, info.height, info.has_audio, info.still), (300, 401, False, True))
        self.assertEqual((info.duration, info.fps), (60.0, 30.0))
        self.assertFalse(card_reads(info))
        out = self.tmp / "alone.mp4"
        convert_video(
            FFMPEG, VideoJob(self.photo, out, VideoEdit(aspect=(16, 9), fit="blur", end=2.0)))
        made = probe_media(FFMPEG, out)
        self.assertAlmostEqual(made.duration, 2.0, delta=0.05)
        self.assertEqual(made.pixels, "yuv420p")

    def test_photos_and_videos_in_one(self):
        out = self.tmp / "mixed.mp4"
        join_clips(
            FFMPEG,
            JoinJob(
                [
                    self.part(self.clips["dark"]),
                    self.part(self.photo, end=1.5),
                    self.part(self.clips["light"])
                ], out))
        self.assertAlmostEqual(probe_media(FFMPEG, out).duration, 7.5, delta=0.08)
        grey = self.brightness(out)
        self.assertLess(grey[45], 90)
        self.assertGreater(grey[int(3.7 * 30)], 225)
        self.assertTrue(150 < grey[int(6 * 30)] < 210)
        self.assertAlmostEqual(EARS.heard(out, 1500)[0], 4.5, delta=0.05)

    def test_transitions(self):
        for kind, middle in (("fade", (100, 160)), ("black", (0, 60))):
            with self.subTest(kind):
                out = self.tmp / f"{kind}.mp4"
                join_clips(
                    FFMPEG,
                    JoinJob(
                        [
                            self.part(self.clips["dark"]),
                            self.part(
                                self.clips["light"], transition=kind, transition_seconds=1.0),
                            self.part(self.clips["dark"]),
                            self.part(
                                self.photo, end=2.0, transition=kind, transition_seconds=0.5)
                        ], out))
                self.assertAlmostEqual(probe_media(FFMPEG, out).duration, 9.5, delta=0.08)
                grey = self.brightness(out)
                self.assertTrue(middle[0] <= grey[int(2.5 * 30)] <= middle[1], grey[75])
                self.assertTrue(150 < grey[int(4 * 30)] < 210)
                self.assertLess(grey[int(6.5 * 30)], 90)
                self.assertGreater(grey[int(9.2 * 30)], 225)
                self.assertAlmostEqual(EARS.heard(out, 500)[-1], 5.0, delta=0.06)

    def test_with_music_speed_and_a_file_size(self):
        music = self.tmp / "music.wav"
        make(music, "-f", "lavfi", "-i", "sine=f=3000:d=1")
        out = self.tmp / "all.mp4"
        join_clips(
            FFMPEG,
            JoinJob(
                [
                    self.part(
                        self.clips["dark"], music=str(music), music_volume=0.0, normalize=True,
                        target_mb=1.0, speed=2.0),
                    self.part(self.clips["light"], transition="fade", speeds=[(0, 2, 0.5)])
                ], out))
        made = probe_media(FFMPEG, out)
        self.assertAlmostEqual(made.duration, 1.5 + 5.0 - 0.5, delta=0.1)
        self.assertLess(out.stat().st_size, 1_000_000)
        self.assertTrue(EARS.heard(out, 3000))

    def test_an_mp3_of_it(self):
        out = self.tmp / "sound.mp3"
        join_clips(
            FFMPEG,
            JoinJob(
                [
                    self.part(self.clips["dark"]),
                    self.part(self.clips["light"], transition="fade", transition_seconds=1.0)
                ], out, audio_only=True))
        self.assertAlmostEqual(probe_media(FFMPEG, out).duration, 5.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
