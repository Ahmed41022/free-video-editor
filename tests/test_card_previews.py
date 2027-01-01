"""Smooth previews made by an NVIDIA card: when, how, and that they can take the place of the
processor's: the same times, sound and picture."""

import re
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from video_converter import proxy
from video_converter.core import ConversionError, MediaInfo, find_ffmpeg, probe_media
from video_converter.gpu import detect_encoders
from video_converter.proxy import ProxyMaker, card_proxy_command, proxy_command
from video_converter.video.card import shrink_filters

FFMPEG = find_ffmpeg()
TIMEOUT = 60


def recording(**changes):
    values = dict(
        duration=60.0, width=3840, height=2160, has_audio=True, fps=60.0, codec="h264",
        pixels="yuv420p")
    return MediaInfo(**{**values, **changes})


class CommandTests(unittest.TestCase):

    def test_it_never_shrinks_to_less_than_half_in_one_step(self):
        for size, target, steps in (((3840, 2160), (1280, 720), 2), ((1920, 1080), (1280, 720), 1),
                                    ((7680, 4320), (1280, 720), 3), ((2560, 1600), (1280, 800), 1),
                                    ((1280, 720), (1280, 720), 1)):
            sizes = [
                tuple(map(int,
                          re.search(r"=(\d+):(\d+):", f).groups()))
                for f in shrink_filters(size, target)
            ]
            self.assertEqual((len(sizes), sizes[-1]), (steps, target))
            for (w, h), (to_w, to_h) in zip([size, *sizes], sizes):
                self.assertTrue(w >= to_w >= w / 2 and h >= to_h >= h / 2, sizes)

    def test_the_rate_comes_down_before_the_picture_is_resized(self):
        cmd = card_proxy_command("ffmpeg", Path("a.mp4"), Path("b.mp4"), recording())
        self.assertTrue(cmd[cmd.index("-vf") + 1].startswith("fps=30,scale_cuda="))
        cmd = card_proxy_command("ffmpeg", Path("a.mp4"), Path("b.mp4"), recording(fps=24.0))
        self.assertNotIn("fps=", cmd[cmd.index("-vf") + 1])


class ChoiceTests(unittest.TestCase):

    def make(self, info, encoder="h264_nvenc", card_fails=False):
        """Make a copy with a stand-in for ffmpeg. Returns who was asked ("card" or "cpu")."""
        asked, result, done = [], [], threading.Event()

        def run(cmd, output, *_args):
            asked.append("card" if "h264_nvenc" in cmd else "cpu")
            if card_fails and asked[-1] == "card":
                raise ConversionError("no")
            Path(output).write_bytes(b"x")

        def finished(_key, path, _error):
            result.append(path)
            done.set()

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(proxy, "known_encoder", return_value=encoder), \
                mock.patch.object(proxy, "spare_frames", return_value=False), \
                mock.patch.object(proxy, "run_ffmpeg", run):
            maker = ProxyMaker("ffmpeg", Path(tmp), lambda *_: None, finished)
            maker.request("a", Path("a.mp4"), info)
            self.assertTrue(done.wait(TIMEOUT))
            maker.shutdown()
        self.assertIsNotNone(result[0])
        return asked

    def test_the_card_makes_what_it_surely_reads(self):
        self.assertEqual(self.make(recording()), ["card"])
        self.assertEqual(self.make(recording(codec="hevc")), ["card"])

    def test_the_processor_makes_the_rest(self):
        for changes in (dict(codec="av1"), dict(pixels="yuv420p10le"), dict(full_range=True),
                        dict(display_rotation=90)):
            self.assertEqual(self.make(recording(**changes)), ["cpu"], changes)
        for encoder in (None, "h264_qsv", "h264_amf"):
            self.assertEqual(self.make(recording(), encoder), ["cpu"], encoder)

    def test_the_processor_takes_over_when_the_card_fails(self):
        with self.assertLogs("video_converter.proxy", "WARNING"):
            self.assertEqual(self.make(recording(), card_fails=True), ["card", "cpu"])


@unittest.skipUnless(
    FFMPEG and "h264_nvenc" in (detect_encoders(FFMPEG) if FFMPEG else ()), "needs an NVIDIA card")
class RealCopyTests(unittest.TestCase):

    def frames(self, path, kind):
        text = subprocess.run(
            [
                FFMPEG, "-v", "error", "-i",
                str(path), "-map", f"0:{kind}", "-c", "copy", "-f", "framecrc", "-"
            ], check=True, capture_output=True, text=True).stdout
        return [line.split(",") for line in text.splitlines() if line[0] != "#"]

    def test_the_two_copies_can_take_each_others_place(self):
        cases = {
            "fast": ["testsrc2=d=4:s=1920x1080:r=60"],
            "4k": ["testsrc2=d=3:s=3840x2160:r=30"],
            "changing": [
                "testsrc2=d=4:s=2560x1528:r=60", "-vf",
                "select='not(between(t,1,2.5))+not(mod(n,3))'", "-fps_mode", "vfr"
            ]
        }
        with tempfile.TemporaryDirectory() as tmp:
            for name, (source_filter, *options) in cases.items():
                with self.subTest(name):
                    source = Path(tmp) / f"{name}.mkv"
                    subprocess.run(
                        [
                            FFMPEG, "-v", "error", "-f", "lavfi", "-i", source_filter, "-f",
                            "lavfi", "-i", "sine=d=4", *options, "-c:v", "libx264", "-preset",
                            "ultrafast", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest",
                            str(source)
                        ], check=True)
                    info = probe_media(FFMPEG, source)
                    made = {}
                    for way, command in (("card", card_proxy_command), ("cpu", proxy_command)):
                        made[way] = Path(tmp) / f"{name}-{way}.mp4"
                        subprocess.run(
                            command(FFMPEG, source, made[way], info), check=True,
                            capture_output=True)
                    times = {
                        way: sorted(int(line[2]) / 1 for line in self.frames(path, "v"))
                        for way, path in made.items()
                    }
                    self.assertEqual(len(times["card"]), len(times["cpu"]))
                    card, cpu = (probe_media(FFMPEG, made[way]) for way in ("card", "cpu"))
                    self.assertAlmostEqual(card.duration, cpu.duration, delta=0.05)
                    self.assertEqual(self.frames(made["card"], "a"), self.frames(made["cpu"], "a"))
                    keys = subprocess.run(
                        [
                            FFMPEG, "-v", "info", "-skip_frame", "nokey", "-i",
                            str(made["card"]), "-vf", "showinfo", "-an", "-f", "null", "-"
                        ], capture_output=True, text=True).stderr
                    self.assertGreaterEqual(
                        keys.count("pts_time:"), int(card.duration), "a keyframe every second")
                    likeness = subprocess.run(
                        [
                            FFMPEG, "-hide_banner", "-i",
                            str(made["card"]), "-i",
                            str(made["cpu"]), "-lavfi",
                            f"[0:v]scale={cpu.width}:{cpu.height}[a];[a][1:v]ssim", "-f", "null",
                            "-"
                        ], capture_output=True, text=True).stderr
                    self.assertGreater(float(re.search(r"All:([\d.]+)", likeness)[1]), 0.93)


if __name__ == "__main__":
    unittest.main()
