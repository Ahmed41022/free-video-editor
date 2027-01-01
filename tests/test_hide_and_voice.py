"""Hiding a part of the picture, recordings over the video, the file's other sound tracks, and
sound that is moved: in the commands, when saved, and in real exports."""

import array
import math
import subprocess
import tempfile
import unittest
from pathlib import Path

from video_converter.core import (
    ConversionError, ConversionJob, MediaInfo, convert, find_ffmpeg, probe_media,
)
from video_converter.project import ClipSettings, apply_to
from video_converter.sound import Sound, VoiceClip
from video_converter.video import (
    JoinJob, JoinPart, VideoEdit, VideoJob, convert_video, join_clips,
)
from video_converter.video.card import OnCard, with_card
from video_converter.video.hide import HideArea, _pixels, hide_filters
from video_converter.video.preview import render_frame

FFMPEG = find_ffmpeg()


def run(*args):
    return subprocess.run(
        [FFMPEG, "-v", "error", *map(str, args)], check=True, capture_output=True).stdout


def make(path, *args):
    run("-y", *args, path)


class HideTests(unittest.TestCase):
    INFO = MediaInfo(10.0, 1919, 1081, True, fps=30.0, codec="h264", pixels="yuv420p")

    def test_an_area_is_never_smaller_than_asked_or_outside(self):
        for area in (HideArea(0.101, 0.203, 0.307,
                              0.109), HideArea(0, 0, 1, 1), HideArea(0.99, 0.99, 0.01,
                                                                     0.01), HideArea(0.5, 0.5, 0.5,
                                                                                     0.5)):
            w, h, x, y = _pixels(area, self.INFO)
            self.assertEqual([v % 2 for v in (w, h, x, y)], [0] * 4)
            self.assertLessEqual(x, area.x * 1919)
            self.assertTrue(x + w <= 1919 and y + h <= 1081, (w, h, x, y))
            self.assertGreaterEqual(x + w + 1, min((area.x + area.width) * 1919, 1918))

    def test_the_times_are_the_sources(self):
        areas = [HideArea(start=3.0, end=5.0), HideArea(start=1.0), HideArea()]
        text = ";".join(hide_filters("[in]", "[out]", areas, self.INFO, base=2.0))
        self.assertIn("gte(t,1.000)*lt(t,3.000)", text)
        self.assertEqual(text.count("enable"), 1)  # the others are on from the first frame
        self.assertEqual(len(hide_filters("[in]", "[out]", areas, self.INFO, at=4.0)), 9)
        self.assertEqual(hide_filters("[in]", "[out]", areas[:1], self.INFO, at=5.0), [])

    def test_the_card_leaves_it_to_the_processor(self):
        edit = VideoEdit(hides=[HideArea()])
        self.assertNotIsInstance(with_card("h264_nvenc", edit, self.INFO), OnCard)


class SavedTests(unittest.TestCase):

    def test_bad_data_is_left_out(self):
        good = ClipSettings(
            edit=VideoEdit(
                hides=[HideArea(0.1, 0.2, 0.3, 0.4, "blocks", 1.0, 2.0)],
                voices=[VoiceClip("a.wav", 1.5, -3.0)], sound_tracks=[0, 2], sound_shift=-0.4))
        self.assertEqual(ClipSettings.from_dict(good.to_dict()), good)
        for name, bad in (("hides", [dict(x=2, y=0, width=1, height=1, start=0)
                                     ]), ("hides", [dict(x=0, y=0, width=0, height=1,
                                                         start=0)]), ("hides", [5, "x",
                                                                                dict(x="a")]),
                          ("hides", 7), ("voices", [dict(at=1)]), ("voices", [dict(file="a",
                                                                                   at=-1)]),
                          ("voices", "a"), ("sound_tracks", [1.5]), ("sound_tracks", [-1]),
                          ("sound_tracks", [True]), ("sound_shift", 99), ("sound_shift", "1")):
            data = ClipSettings().to_dict()
            data["edit"][name] = bad
            self.assertEqual(ClipSettings.from_dict(data), ClipSettings(), (name, bad))

    def test_they_stay_with_their_file(self):
        source = ClipSettings(
            edit=VideoEdit(
                hides=[HideArea()], voices=[VoiceClip("a.wav")], sound_shift=1.0, sound_tracks=[1
                                                                                                ]))
        result = apply_to(ClipSettings(), source).edit
        self.assertEqual((result.hides, result.voices, result.sound_shift), ([], [], 0.0))
        self.assertEqual(result.sound_tracks, [1])  # recordings of one game are all alike

    def test_a_copy_is_independent(self):
        edit = VideoEdit(hides=[HideArea()], voices=[VoiceClip("a.wav")], sound_tracks=[1])
        other = edit.copy()
        other.hides[0].x, other.voices[0].at = 0.9, 9.0
        other.sound_tracks.append(2)
        self.assertEqual((edit.hides[0].x, edit.voices[0].at, edit.sound_tracks), (0.4, 0.0, [1]))


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class RealTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        # Track 1 beeps at 500 Hz at the start of every second, track 2 at 2000 Hz half-way.
        beep = "aevalsrc='if(lt(mod(t+{0},1),0.1),0.5*sin(2*PI*{1}*t),0)':s=48000:d=6"
        cls.source = cls.tmp / "tracks.mkv"
        make(
            cls.source, "-f", "lavfi", "-i", "testsrc2=d=6:s=320x180:r=30", "-f", "lavfi", "-i",
            beep.format(0, 500), "-f", "lavfi", "-i", beep.format(0.5, 2000), "-map", "0", "-map",
            "1", "-map", "2", "-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p",
            "-c:a", "aac")
        cls.voice = cls.tmp / "voice.wav"
        make(cls.voice, "-f", "lavfi", "-i", "sine=f=1000:d=0.5:r=44100")
        cls.silent = cls.tmp / "silent.mp4"
        make(
            cls.silent, "-f", "lavfi", "-i", "testsrc2=d=4:s=320x180:r=30", "-c:v", "libx264",
            "-pix_fmt", "yuv420p")

    def export(self, name, source=None, **edit):
        out = self.tmp / f"{name}.mp4"
        edit = VideoEdit(**{**dict(aspect=None, use_gpu=False), **edit})
        convert_video(FFMPEG, VideoJob(source or self.source, out, edit))
        return out

    def heard(self, path, frequency):
        """When a tone starts (seconds)."""
        sound = array.array("h")
        sound.frombytes(run("-i", path, "-ac", "1", "-ar", "8000", "-f", "s16le", "-"))
        step, times, on = 160, [], False
        for i in range(0, len(sound) - step, step):
            part = sound[i:i + step]
            c = sum(s * math.cos(2 * math.pi * frequency * n / 8000) for n, s in enumerate(part))
            d = sum(s * math.sin(2 * math.pi * frequency * n / 8000) for n, s in enumerate(part))
            loud = math.hypot(c, d) / step > 400
            if loud and not on:
                times.append(i / 8000)
            on = loud
        return times

    def check_times(self, found, expected):
        self.assertEqual(len(found), len(expected), (found, expected))
        for a, b in zip(found, expected):
            self.assertAlmostEqual(a, b, delta=0.045)

    def picture(self, path, at):
        return run(
            "-ss", at, "-i", path, "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "gray", "-")

    def test_the_tracks_are_counted_and_chosen(self):
        self.assertEqual(probe_media(FFMPEG, self.source).sound_tracks, 2)
        for name, tracks, low, high in (("first", [], 6, 0), ("second", [1], 0, 6),
                                        ("both", [0, 1], 6, 6), ("gone", [7], 6, 0)):
            out = self.export(f"track-{name}", sound_tracks=tracks)
            self.assertEqual(
                (len(self.heard(out, 500)), len(self.heard(out, 2000))), (low, high), name)

    def test_moved_sound_has_nothing_missing_at_the_edges_of_a_trim(self):
        self.check_times(
            self.heard(self.export("plain", start=1.5, end=4.5), 500), [0.5, 1.5, 2.5])
        self.check_times(
            self.heard(self.export("later", start=1.5, end=4.5, sound_shift=0.3), 500),
            [0.8, 1.8, 2.8])
        self.check_times(
            self.heard(self.export("earlier", start=1.5, end=4.5, sound_shift=-0.3), 500),
            [0.2, 1.2, 2.2])
        self.check_times(
            self.heard(self.export("from-start", end=3.0, sound_shift=0.4), 500), [0.4, 1.4, 2.4])
        self.check_times(
            self.heard(self.export("cuts", keep=[(0.5, 2.5), (3.5, 5.5)], sound_shift=0.25), 500),
            [0.75, 1.75, 2.75, 3.75])

    def test_a_recording_over_the_video(self):
        clips = [VoiceClip(str(self.voice), 1.25), VoiceClip(str(self.voice), 3.0, -6.0)]
        out = self.export("voice", voices=clips)
        self.check_times(self.heard(out, 1000), [1.25, 3.0])
        self.assertAlmostEqual(probe_media(FFMPEG, out).duration, 6.0, delta=0.07)
        self.assertEqual(len(self.heard(out, 500)), 6)

    def test_a_recording_is_heard_when_the_videos_own_sound_is_off_or_missing(self):
        clip = [VoiceClip(str(self.voice), 1.0)]
        for name, source, mute in (("muted", self.source, True), ("no-sound", self.silent, False)):
            out = self.export(name, source, voices=clip, mute=mute)
            self.check_times(self.heard(out, 1000), [1.0])
            self.assertEqual(self.heard(out, 500), [])

    def test_a_recording_that_is_gone_is_named(self):
        with self.assertRaisesRegex(ConversionError, "gone.wav"):
            self.export("gone", voices=[VoiceClip(str(self.tmp / "gone.wav"))])

    def test_with_music_loudness_and_speed(self):
        music = self.tmp / "music.wav"
        make(music, "-f", "lavfi", "-i", "sine=f=3000:d=2")
        out = self.export(
            "all", voices=[VoiceClip(str(self.voice), 1.0)], music=str(music), music_volume=0.0,
            normalize=True, speed=2.0, sound_shift=0.2, sound_tracks=[0, 1])
        self.check_times(self.heard(out, 1000), [1.0])
        self.assertTrue(self.heard(out, 3000))
        self.assertAlmostEqual(probe_media(FFMPEG, out).duration, 3.0, delta=0.07)

    def test_an_mp3(self):
        out = self.tmp / "sound.mp3"
        convert(
            FFMPEG,
            ConversionJob(
                self.source, out, start=1.5, end=4.5,
                sound=Sound(voices=[VoiceClip(str(self.voice), 2.0)], tracks=[1], shift=0.3)))
        self.check_times(self.heard(out, 1000), [2.0])
        self.check_times(self.heard(out, 2000), [0.3, 1.3, 2.3])

    def test_a_join(self):
        parts = [
            JoinPart(
                self.source,
                VideoEdit(
                    aspect=None, use_gpu=False, end=2.0, sound_shift=0.3,
                    voices=[VoiceClip(str(self.voice), 2.5)])),
            JoinPart(self.silent, VideoEdit(aspect=None, use_gpu=False, end=1.0)),
            JoinPart(
                self.source,
                VideoEdit(aspect=None, use_gpu=False, end=2.0, sound_tracks=[1], sound_shift=-0.2))
        ]
        out = self.tmp / "joined.mp4"
        join_clips(FFMPEG, JoinJob(parts, out))
        self.check_times(self.heard(out, 500), [0.3, 1.3])
        self.check_times(self.heard(out, 1000), [2.5])
        self.check_times(self.heard(out, 2000), [3.3, 4.3])

    def test_a_hidden_area_is_hidden_there_and_then_only(self):
        for mode in ("blur", "blocks", "black"):
            with self.subTest(mode):
                area = HideArea(0.25, 0.25, 0.25, 0.5, mode, 2.0, 4.0)
                out = self.export(f"hide-{mode}", start=1.0, hides=[area], crf=10)
                plain = self.export("seen", start=1.0, crf=10)
                for at, hidden in ((0.5, False), (2.0, True), (3.5, False)):
                    a, b = self.picture(out, at), self.picture(plain, at)
                    inside = outside = 0
                    for y in range(0, 180, 3):
                        for x in range(0, 320, 3):
                            d = abs(a[y * 320 + x] - b[y * 320 + x])
                            if 84 <= x < 156 and 50 <= y < 130:
                                inside += d
                            elif not (72 <= x < 168 and 38 <= y < 142):
                                outside += d
                    self.assertEqual(inside > 5000, hidden, (at, inside))
                    self.assertLess(outside, 20000, (at, outside))

    def test_the_still_shows_it_too(self):
        info = probe_media(FFMPEG, self.source)
        edit = VideoEdit(aspect=None, hides=[HideArea(0, 0, 1, 1, "black", 2.0, 4.0)])
        for at, black in ((1.0, False), (3.0, True), (4.5, False)):
            png = render_frame(
                FFMPEG, self.source, self.tmp / "still.png", at, (320, 180), edit, info)
            pixels = run("-i", png, "-f", "rawvideo", "-pix_fmt", "gray", "-")
            self.assertEqual(max(pixels) < 20, black, at)


if __name__ == "__main__":
    unittest.main()
