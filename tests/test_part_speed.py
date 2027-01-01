"""A part of a video with a speed of its own: the times, saving it, and real exports."""

import array
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

from video_converter.captions.retime import map_span
from video_converter.core import ConversionJob, MediaInfo, convert, find_ffmpeg, probe_media
from video_converter.project import ClipSettings, apply_to
from video_converter.timing import (
    Part, normalize_speeds, output_duration, output_spans_to_source, output_to_source, rate_of,
    source_to_output, with_speeds,
)
from video_converter.video import VideoEdit, VideoJob, convert_video
from video_converter.video.card import OnCard, with_card

FFMPEG = find_ffmpeg()


class TimingTests(unittest.TestCase):
    # 0-2 as it is, 2-4 at half speed (4 s long), 4-6 cut out, 6-10 twice as fast (2 s long)
    EDIT = VideoEdit(keep=[(0, 4), (6, 10)], speeds=[(2, 4, 0.5), (6, 10, 2.0)])

    def setUp(self):
        self.segments = self.EDIT.segments(10.0)

    def test_the_kept_parts_are_divided_where_the_speed_changes(self):
        self.assertEqual(self.segments, [(0, 2), (2, 4), (6, 10)])
        self.assertEqual([rate_of(s) for s in self.segments], [1.0, 0.5, 2.0])
        self.assertEqual(output_duration(self.segments), 8.0)
        self.assertEqual(output_duration(self.segments, 2.0), 4.0)

    def test_times_go_there_and_back(self):
        for source, output in ((0.0, 0.0), (1.0, 1.0), (2.0, 2.0), (3.0, 4.0), (6.0, 6.0),
                               (8.0, 7.0), (10.0, 8.0)):
            self.assertAlmostEqual(source_to_output(source, self.segments), output, msg=source)
            if output < 8.0:
                self.assertAlmostEqual(
                    output_to_source(output, self.segments), source, places=5, msg=output)
        self.assertIsNone(source_to_output(5.0, self.segments))
        self.assertAlmostEqual(source_to_output(3.0, self.segments, 2.0), 2.0)
        self.assertAlmostEqual(source_to_output(3.0, self.segments, reverse=True), 4.0)

    def test_spans_cover_the_right_parts(self):
        self.assertEqual(output_spans_to_source(1.0, 4.0, self.segments), [(1.0, 3.0)])
        self.assertEqual(output_spans_to_source(5.0, 7.0, self.segments), [(3.5, 4.0), (6.0, 8.0)])
        self.assertEqual(map_span(1.0, 3.0, self.segments), [(1.0, 4.0)])
        self.assertEqual(map_span(3.0, 8.0, self.segments), [(4.0, 7.0)])

    def test_whole_frames_keep_the_speeds(self):
        snapped = VideoEdit(speeds=[(1.01, 2.02, 2.0)]).segments(4.0, 25.0)
        self.assertEqual([rate_of(s) for s in snapped], [1.0, 2.0, 1.0])
        self.assertTrue(all(abs(t * 25 - round(t * 25)) < 1e-6 for s in snapped for t in s))

    def test_an_open_end(self):
        parts = with_speeds([(0.0, None)], [(1.0, 2.0, 2.0)])
        self.assertEqual(parts, [(0.0, 1.0), (1.0, 2.0), (2.0, None)])
        self.assertIsNone(output_duration(parts))

    def test_setting_a_speed_over_others(self):
        self.assertEqual(
            normalize_speeds([(0, 10, 2.0), (4, 6, 0.5)]), [(0, 4, 2.0), (4, 6, 0.5), (6, 10, 2)])
        self.assertEqual(normalize_speeds([(0, 4, 2.0), (1, 4, 1.0)]), [(0, 1, 2.0)])
        self.assertEqual(normalize_speeds([(0, 2, 2.0), (2, 4, 2.0)]), [(0, 4, 2.0)])
        self.assertEqual(normalize_speeds([(0, 4, 9.0)]), [(0, 4, 4.0)])

    def test_it_is_saved_and_stays_with_its_file(self):
        settings = ClipSettings(edit=self.EDIT.copy())
        back = ClipSettings.from_dict(settings.to_dict())
        self.assertEqual(back, settings)
        for bad in ([(3, 2, 2.0)], [(0, 1)], [(0, 1, 99)], "x", [(0, 1, "2")]):
            data = settings.to_dict()
            data["edit"]["speeds"] = bad
            self.assertEqual(ClipSettings.from_dict(data).edit.speeds, [], bad)
        self.assertEqual(apply_to(ClipSettings(), settings).edit.speeds, [])
        copy = settings.copy()
        copy.edit.speeds.append((0, 1, 3.0))
        self.assertNotEqual(copy, settings)

    def test_the_card_leaves_it_to_the_processor(self):
        info = MediaInfo(10.0, 1920, 1080, True, fps=30.0, codec="h264", pixels="yuv420p")
        self.assertIsInstance(with_card("h264_nvenc", VideoEdit(), info), OnCard)
        self.assertNotIsInstance(with_card("h264_nvenc", self.EDIT, info), OnCard)

    def test_a_part_is_a_segment(self):
        self.assertEqual(Part(1, 2, 2.0), (1, 2))


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class ExportTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        # Every second starts with a white picture and a beep, 0.1 s long: they must stay together.
        cls.source = cls.tmp / "beeps.mp4"
        subprocess.run(
            [
                FFMPEG, "-v", "error", "-f", "lavfi", "-i",
                "color=black:s=160x90:r=30:d=10,geq=lum='if(lt(mod(T,1),0.099),235,16)':cb=128:"
                "cr=128", "-f", "lavfi", "-i",
                "aevalsrc='if(lt(mod(t,1),0.1),0.8*sin(2*PI*1000*t),0)':s=48000:d=10", "-c:v",
                "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
                str(cls.source)
            ], check=True)

    def run_out(self, path, *args):
        return subprocess.run(
            [FFMPEG, "-v", "error", "-i", str(path), *args, "-"], check=True,
            capture_output=True).stdout

    def flashes(self, path, fps=30):
        data = self.run_out(path, "-vf", f"fps={fps},scale=1:1,format=gray", "-f", "rawvideo")
        return [
            n / fps for n in range(len(data)) if data[n] > 128 and (n == 0 or data[n - 1] <= 128)
        ]

    def beeps(self, path):
        sound = array.array("h")
        sound.frombytes(self.run_out(path, "-ac", "1", "-ar", "8000", "-f", "s16le"))
        loud = [
            math.sqrt(sum(s * s for s in sound[i:i + 80]) / 80) > 2000
            for i in range(0,
                           len(sound) - 80, 80)
        ]
        found = [n / 100 for n in range(len(loud)) if loud[n] and not any(loud[max(n - 15, 0):n])]
        return found

    def test_picture_and_sound_stay_together(self):
        cases = {
            "parts":
            VideoEdit(
                aspect=None, keep=[(0, 4), (6, 10)], speeds=[(2, 4, 0.5), (6, 10, 2.0)],
                use_gpu=False),
            "one":
            VideoEdit(aspect=None, speeds=[(0, 10, 0.5)], use_gpu=False),
            "phone":
            VideoEdit(aspect=None, speeds=[(3, 7, 2.0)], frame_rate=30, use_gpu=False),
            "both":
            VideoEdit(aspect=None, speeds=[(3, 7, 0.5)], speed=2.0, use_gpu=False),
            "steady":
            VideoEdit(aspect=None, speeds=[(3, 5, 0.5)], stabilize="light", use_gpu=False),
        }
        for name, edit in cases.items():
            with self.subTest(name):
                out = self.tmp / f"{name}.mp4"
                convert_video(FFMPEG, VideoJob(self.source, out, edit))
                segments = edit.segments(10.0, 30.0)
                self.assertAlmostEqual(
                    probe_media(FFMPEG, out).duration, output_duration(segments, edit.speed),
                    delta=0.08)
                expected = [
                    t for second in range(10)
                    if (t := source_to_output(second, segments, edit.speed)) is not None
                ]
                beeps = self.beeps(out)
                self.assertEqual(len(beeps), len(expected), (beeps, expected))
                for heard, should in zip(beeps, expected):
                    self.assertAlmostEqual(heard, should, delta=0.07)
                if name != "steady":  # (its edges move, so the flashes aren't flat)
                    seen = self.flashes(out)
                    self.assertEqual(len(seen), len(expected), (seen, expected))
                    for flash, should in zip(seen, expected):
                        self.assertAlmostEqual(flash, should, delta=0.07)

    def test_an_mp3_has_the_speeds_too(self):
        out = self.tmp / "sound.mp3"
        convert(FFMPEG, ConversionJob(self.source, out, speeds=[(2, 4, 0.5), (6, 10, 2.0)]))
        self.assertAlmostEqual(probe_media(FFMPEG, out).duration, 10.0, delta=0.1)
        self.assertAlmostEqual(self.beeps(out)[3], 4.0, delta=0.08)


if __name__ == "__main__":
    unittest.main()
