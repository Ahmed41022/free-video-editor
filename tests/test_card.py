"""Exports the graphics card does whole: which ones, their commands, that the picture is the one
the other way gives, and what happens when the card can't."""

import re
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from video_converter.captions import TextItem
from video_converter.core import (
    ConversionCancelled, ConversionError, MediaInfo, PausableEvent, find_ffmpeg, probe_media,
)
from video_converter.gpu import CPU_FALLBACK_NOTE, detect_encoders, encoder_codec
from video_converter.video import VideoEdit, VideoJob, convert_video, export
from video_converter.video.card import OnCard, next_way, with_card
from video_converter.video.commands import video_command

FFMPEG = find_ffmpeg()
NVENC = "h264_nvenc"


def recording(**changes):
    values = dict(
        duration=60.0, width=2560, height=1600, has_audio=True, fps=60.0, max_fps=60.0,
        codec="h264", pixels="yuv420p")
    return MediaInfo(**{**values, **changes})


def whole(**changes):
    """The edit of "Play on phone": the whole picture at up to 1080, with a steady rate."""
    return VideoEdit(**{**dict(aspect=None, resolution=-1080, frame_rate=30), **changes})


class ChoiceTests(unittest.TestCase):

    def on_card(self, edit, info=None, encoder=NVENC):
        return isinstance(with_card(encoder, edit, info or recording()), OnCard)

    def test_a_whole_picture_stays_on_the_card(self):
        for edit in (whole(), whole(resolution=None), whole(start=5.0, end=9.0), whole(speed=2.0),
                     whole(keep=[(0.0, 4.0), (8.0, 12.0)]), whole(video_format="hevc"),
                     whole(mute=True), whole(normalize=True, volume=3.0), whole(target_mb=10),
                     VideoEdit(), whole(zoom=1.5), VideoEdit(aspect=(1, 1), pos_x=0.2)):
            encoder = "hevc_nvenc" if edit.video_format == "hevc" else NVENC
            self.assertTrue(self.on_card(edit, encoder=encoder), edit)

    def test_anything_done_to_the_picture_does_not(self):
        text, logo = TextItem(text="hi"), whole()
        logo.logo.file = "logo.png"
        subtitles = whole()
        subtitles.subtitles.file = "a.srt"
        for edit in (whole(rotate=90), whole(rotate=180), whole(flip=True), whole(brightness=0.1),
                     whole(look="bw"), whole(sharpen=0.5), whole(denoise=2.0), whole(reverse=True),
                     whole(fade_in=1.0), whole(fade_out=1.0), whole(stabilize="light"),
                     whole(texts=[text]), logo, subtitles, VideoEdit(fit="blur"),
                     VideoEdit(fit="bars"), whole(resolution=480)):
            self.assertFalse(self.on_card(edit), edit)

    def test_only_videos_the_card_surely_reads(self):
        for changes in (dict(codec="vp9"), dict(codec=""), dict(pixels="yuv420p10le"),
                        dict(pixels="yuv444p"), dict(full_range=True), dict(display_rotation=90),
                        dict(width=None, height=None)):
            self.assertFalse(self.on_card(whole(), recording(**changes)), changes)
        self.assertTrue(self.on_card(whole(), recording(codec="hevc")))

    def test_only_nvidia(self):
        for encoder in (None, "h264_qsv", "h264_amf"):
            self.assertIs(with_card(encoder, whole(), recording()), encoder)

    def test_what_comes_next_when_it_fails(self):
        following = next_way(OnCard(NVENC))
        self.assertEqual(following, NVENC)
        self.assertNotIsInstance(following, OnCard)
        self.assertIsNone(next_way(following))
        self.assertEqual(encoder_codec(OnCard("hevc_nvenc")), "hevc")


class CommandTests(unittest.TestCase):

    def command(self, edit, info=None, encoder=NVENC):
        job = VideoJob(Path("in.mp4"), Path("out.mp4"), edit)
        return video_command("ffmpeg", job, info or recording(), encoder=encoder)

    def test_the_picture_is_never_brought_back_from_the_card(self):
        cmd = self.command(whole(), encoder=OnCard(NVENC))
        self.assertLess(cmd.index("-hwaccel"), cmd.index("-i"))
        graph = cmd[cmd.index("-filter_complex") + 1]
        self.assertIn("fps=30,scale_cuda=1728:1080:", graph)
        for word in ("crop", "scale=", "format", "hwdownload"):
            self.assertNotIn(word, graph)
        self.assertNotIn("-pix_fmt", cmd)

    def test_the_card_crops_while_it_reads(self):
        cmd = self.command(VideoEdit(pos_x=0.13, zoom=1.37), encoder=OnCard(NVENC))
        usual = self.command(VideoEdit(pos_x=0.13, zoom=1.37))
        graph = usual[usual.index("-filter_complex") + 1]
        w, h, x, y = map(int, re.search(r"crop=(\d+):(\d+):(\d+):(\d+)", graph).groups())
        top, bottom, left, right = map(int, cmd[cmd.index("-crop") + 1].split("x"))
        self.assertEqual((top % 2, left % 2), (0, 0))
        self.assertEqual((y - y % 2, x - x % 2), (top, left))
        self.assertEqual((2560 - left - right, 1600 - top - bottom), (w, h))
        self.assertLess(cmd.index("h264_cuvid"), cmd.index("-i"))
        self.assertNotIn("-crop", self.command(whole(), encoder=OnCard(NVENC)))

    def test_everything_else_in_the_command_is_the_same(self):
        for edit in (whole(), whole(mute=True), whole(target_mb=8), whole(volume=3, speed=1.5)):

            def rest(cmd):
                cmd = list(cmd)
                for option in ("-hwaccel", "-hwaccel_output_format", "-pix_fmt", "-threads"):
                    if option in cmd:
                        del cmd[cmd.index(option):cmd.index(option) + 2]
                at = cmd.index("-filter_complex") + 1
                cmd[at] = [part for part in cmd[at].split(";") if "[a]" in part]
                return cmd

            self.assertEqual(
                rest(self.command(edit, encoder=OnCard(NVENC))), rest(self.command(edit)))

    def test_it_shrinks_and_enlarges_the_way_that_looks_best(self):
        for resolution, way in ((-1080, "bilinear"), (None, "lanczos"), (2160, "lanczos")):
            cmd = self.command(whole(resolution=resolution), encoder=OnCard(NVENC))
            self.assertIn(f"interp_algo={way}:", cmd[cmd.index("-filter_complex") + 1])

    def test_the_card_gets_its_work_from_one_thread(self):
        # with one for each of 24 cores it refused to read anything
        cmd = self.command(whole(), recording(width=1920, height=1080), OnCard(NVENC))
        self.assertEqual(cmd[cmd.index("-threads") + 1], "1")
        self.assertLess(cmd.index("-threads"), cmd.index("-i"))

    def test_the_usual_way_is_unchanged(self):
        cmd = self.command(whole())
        self.assertNotIn("-hwaccel", cmd)
        self.assertIn("-pix_fmt", cmd)
        self.assertIn("flags=lanczos", cmd[cmd.index("-filter_complex") + 1])


class FailureTests(unittest.TestCase):

    def run_with(self, fails, event=None):
        """Encode with an `_encode` whose ways in `fails` go wrong. Returns the ways tried and the
        notes."""
        tried, notes = [], []

        def run(cmd, output, duration, on_progress, cancel_event, cwd):
            way = cmd[0]
            tried.append((type(way).__name__, way))
            if way is not None and type(way) in fails:
                raise ConversionError("no")
            return output

        with mock.patch.object(export, "run_ffmpeg", run), \
                self.assertLogs("video_converter", "WARNING") as logs:
            export._encode(
                lambda enc: [enc], OnCard(NVENC), Path("x.mp4"), 1.0, None, event,
                on_note=notes.append)
        return tried, notes, logs.output

    def test_the_processor_reads_the_video_when_the_card_can_not(self):
        tried, notes, _ = self.run_with({OnCard})
        self.assertEqual(tried, [("OnCard", NVENC), ("str", NVENC)])
        self.assertEqual(notes, [])  # the card still did the encoding: nothing to tell

    def test_and_does_everything_when_the_encoder_fails_too(self):
        tried, notes, _ = self.run_with({OnCard, str})
        self.assertEqual([way for _, way in tried], [NVENC, NVENC, None])
        self.assertEqual(notes, [CPU_FALLBACK_NOTE])

    def test_a_cancelled_export_is_not_tried_again(self):
        event = PausableEvent()
        event.set()
        with mock.patch.object(export, "run_ffmpeg", side_effect=ConversionError("no")) as run, \
                self.assertRaises(ConversionCancelled):
            export._encode(lambda enc: [enc], OnCard(NVENC), Path("x.mp4"), 1.0, None, event)
        self.assertEqual(run.call_count, 1)


@unittest.skipUnless(
    FFMPEG and NVENC in (detect_encoders(FFMPEG) if FFMPEG else ()), "needs an NVIDIA card")
class RealCardTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        cls.sources = {}
        for codec, args in (("h264", ["libx264"]), ("hevc", ["libx265", "-tag:v", "hvc1"])):
            path = cls.sources[codec] = cls.tmp / f"{codec}.mp4"
            subprocess.run(
                [
                    FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=d=4:s=2560x1600:r=60",
                    "-f", "lavfi", "-i", "sine=d=4", "-c:v", *args, "-preset", "ultrafast",
                    "-pix_fmt", "yuv420p", "-c:a", "aac",
                    str(path)
                ], check=True, capture_output=True)

    def export(self, source, edit, name, card):
        """Export one way; returns the file and the encoders really used."""
        used = []
        real = export.run_ffmpeg

        def run(cmd, *args, **kwargs):
            used.append("cuda" in cmd)
            return real(cmd, *args, **kwargs)

        out = self.tmp / f"{name}-{'card' if card else 'usual'}.mp4"
        encoder = f"{edit.output_format.codec}_nvenc"
        patches = [mock.patch.object(export, "run_ffmpeg", run)]
        if not card:
            patches.append(mock.patch.object(export, "with_card", lambda enc, *_: enc))
        for patch in patches:
            patch.start()
        try:
            convert_video(FFMPEG, VideoJob(source, out, edit), encoder=encoder)
        finally:
            mock.patch.stopall()
        self.assertEqual(used[-1], card)
        return out

    def likeness(self, a, b):
        text = subprocess.run(
            [
                FFMPEG, "-hide_banner", "-i",
                str(a), "-i",
                str(b), "-lavfi", "[0:v][1:v]ssim", "-f", "null", "-"
            ], check=True, capture_output=True, text=True).stderr
        return float(re.search(r"All:([\d.]+)", text)[1])

    def times(self, path):
        text = subprocess.run(
            [
                FFMPEG, "-v", "error", "-i",
                str(path), "-map", "0:v", "-c", "copy", "-f", "framecrc", "-"
            ], check=True, capture_output=True, text=True).stdout
        return sorted(int(line.split(",")[2]) for line in text.splitlines() if line[0] == "0")

    def test_the_card_makes_the_same_video(self):
        cases = {
            "phone": ("h264", whole()),
            "from-hevc": ("hevc", whole()),
            "to-hevc": ("h264", whole(video_format="hevc")),
            "same-size": ("h264", whole(resolution=None, frame_rate=None)),
            "trimmed": ("h264", whole(start=1.23, end=3.1)),
            "cuts": ("h264", whole(keep=[(0.2, 0.9), (1.5, 2.2), (3.0, 3.7)])),
            "fast": ("h264", whole(speed=2.0)),
            "sized": ("h264", whole(target_mb=2)),
            "vertical": ("h264", VideoEdit(pos_x=0.13, zoom=1.37)),
            "square-hevc": ("hevc", VideoEdit(aspect=(1, 1), pos_x=0.9, frame_rate=30)),
            "vertical-cuts": ("h264", VideoEdit(keep=[(0.2, 0.9), (1.5, 2.2)], speed=1.5))
        }
        for name, (codec, edit) in cases.items():
            with self.subTest(name):
                card = self.export(self.sources[codec], edit, name, True)
                usual = self.export(self.sources[codec], edit, name, False)
                a, b = probe_media(FFMPEG, card), probe_media(FFMPEG, usual)
                self.assertEqual(
                    (a.width, a.height, a.fps, a.codec, a.pixels, a.has_audio, a.full_range),
                    (b.width, b.height, b.fps, b.codec, b.pixels, b.has_audio, b.full_range))
                self.assertAlmostEqual(a.duration, b.duration, delta=0.05)
                self.assertEqual(self.times(card), self.times(usual))
                self.assertGreater(self.likeness(card, usual), 0.95)

    def test_a_recording_whose_rate_changes_and_whose_height_is_unusual(self):
        # 60 frames a second, then 20, then 60 again; 1528 is not a whole number of 16-line blocks
        source = self.tmp / "changing.mkv"
        subprocess.run(
            [
                FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=d=4:s=2560x1528:r=60", "-vf",
                "select='not(between(t,1,2.5))+not(mod(n,3))'", "-fps_mode", "vfr", "-c:v",
                "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
                str(source)
            ], check=True)
        for name, edit in (("steady", whole()), ("as-is", whole(frame_rate=None)),
                           ("upright",
                            VideoEdit(pos_x=0.3)), ("cut", whole(keep=[(0.5, 1.7), (2.2, 3.4)]))):
            with self.subTest(name):
                card = self.export(source, edit, f"changing-{name}", True)
                usual = self.export(source, edit, f"changing-{name}", False)
                self.assertEqual(self.times(card), self.times(usual))
                self.assertGreater(self.likeness(card, usual), 0.95)

    def test_a_card_that_can_not_falls_back_and_the_export_is_made(self):
        # What it says about the file is wrong: 4:4:4 pictures, which the card doesn't read.
        source = self.tmp / "444.mp4"
        subprocess.run(
            [
                FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=d=1:s=640x360:r=30", "-c:v",
                "libx264", "-pix_fmt", "yuv444p",
                str(source)
            ], check=True)
        info = probe_media(FFMPEG, source)
        info.pixels = "yuv420p"
        out, notes = self.tmp / "444-out.mp4", []
        with self.assertLogs("video_converter", "WARNING"):
            convert_video(
                FFMPEG, VideoJob(source, out, whole()), info=info, encoder=NVENC,
                on_note=notes.append)
        self.assertEqual(probe_media(FFMPEG, out).height, 360)
        self.assertEqual(notes, [])


class DetailsTests(unittest.TestCase):

    def test_the_kind_of_picture_is_read(self):
        from video_converter.core import parse_media_info
        lines = {
            "h264 (High) (avc1 / 0x31637661), yuv420p(tv, bt709, progressive), 2560x1600":
            ("h264", "yuv420p", False),
            "hevc (Main 10) (hvc1 / 0x3), yuv420p10le(tv, bt2020nc/smpte2084), 3840x2160":
            ("hevc", "yuv420p10le", False),
            "h264 (High), yuvj420p(pc, bt470bg/unknown/unknown), 1920x1080":
            ("h264", "yuvj420p", True),
            "h264 (High), yuv420p(pc), 1920x1080": ("h264", "yuv420p", True),
            "vp9 (Profile 0), yuv420p, 1920x1080": ("vp9", "yuv420p", False)
        }
        for line, expected in lines.items():
            info = parse_media_info(f"  Stream #0:0: Video: {line}, 60 fps\n")
            self.assertEqual((info.codec, info.pixels, info.full_range), expected, line)
            self.assertEqual(info.fps, 60.0)


if __name__ == "__main__":
    unittest.main()
