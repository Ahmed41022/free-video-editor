"""Pausing the export queue: what stands still, what carries on, and that the result is the
same."""

import os
import re
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - depends on the environment
    QApplication = None

from video_converter import i18n  # noqa: E402
from video_converter.core import find_ffmpeg  # noqa: E402
from video_converter.jobs import Job, JobQueue, JobState  # noqa: E402
from video_converter.project import OUTPUT_AUDIO, ClipSettings  # noqa: E402
from video_converter.video import VideoEdit  # noqa: E402

from tests.test_jobs import TIMEOUT, QueueTestCase, make_job  # noqa: E402

FFMPEG = find_ffmpeg()
LONG = 90


def wait_for(condition, seconds=TIMEOUT):
    end = time.monotonic() + seconds
    while not condition() and time.monotonic() < end:
        time.sleep(0.01)
    return condition()


class PauseTests(QueueTestCase):

    def running_and_waiting(self):
        queue = self.make_queue()
        running, waiting = make_job("a.mp4"), make_job("b.mp4")
        self.rec.block[running.id] = threading.Event()
        queue.add(running)
        self.wait_started(running)
        queue.add(waiting)
        return queue, running, waiting

    def test_pausing_freezes_the_running_job_and_starts_no_other(self):
        queue, running, waiting = self.running_and_waiting()
        queue.pause()
        self.assertTrue(queue.paused and queue.busy)
        self.assertIs(running.state, JobState.PAUSED)
        self.assertTrue(running.cancel_event.paused)
        self.assertIs(self.rec.states_of(running.id)[-1], JobState.PAUSED)
        self.rec.block[running.id].set()  # it was just done all the same
        self.assertTrue(wait_for(lambda: running.state is JobState.DONE))
        time.sleep(0.1)
        self.assertEqual(self.rec.order, [running.id])
        self.assertTrue(queue.paused)
        queue.resume()
        self.wait_all()
        self.assertEqual(self.rec.order, [running.id, waiting.id])
        self.assertFalse(queue.paused)

    def test_resuming_carries_on_with_the_same_job(self):
        queue, running, _ = self.running_and_waiting()
        queue.pause()
        queue.resume()
        self.assertIs(running.state, JobState.RUNNING)
        self.assertFalse(running.cancel_event.paused)
        self.rec.block[running.id].set()
        self.wait_all()
        self.assertEqual(self.rec.calls[running.id], 1)

    def test_the_time_paused_is_not_counted(self):
        job = make_job()
        job.state, job.started_at, job.progress = JobState.RUNNING, 100.0, 0.5
        self.assertEqual(job.remaining_seconds(110.0), 10.0)
        job.state, job.paused_at = JobState.PAUSED, 110.0
        self.assertIsNone(job.remaining_seconds(500.0))
        self.assertEqual(job.working_seconds(500.0), 10.0)
        job.state, job.paused_at, job.paused_seconds = JobState.RUNNING, None, 390.0
        self.assertEqual(job.remaining_seconds(500.0), 10.0)

    def test_the_time_is_right_after_a_real_pause(self):
        queue, running, _ = self.running_and_waiting()
        queue.pause()
        time.sleep(0.4)
        queue.resume()
        self.rec.block[running.id].set()
        self.wait_all()
        self.assertGreaterEqual(running.paused_seconds, 0.35)
        self.assertLess(running.working_seconds(), running.finished_at - running.started_at - 0.35)

    def test_a_paused_job_can_be_cancelled_and_the_queue_stays_paused(self):
        queue, running, waiting = self.running_and_waiting()
        queue.pause()
        queue.cancel(running.id)
        self.assertTrue(wait_for(lambda: running.state is JobState.CANCELLED))
        time.sleep(0.05)
        self.assertIs(waiting.state, JobState.QUEUED)
        self.assertTrue(queue.paused)

    def test_a_queue_with_nothing_left_is_no_longer_paused(self):
        for first in (0, 1):  # whichever is cancelled last
            with self.subTest(first=first):
                queue, *jobs = self.running_and_waiting()
                queue.pause()
                queue.cancel(jobs[first].id)
                self.assertTrue(wait_for(lambda: jobs[first].state is JobState.CANCELLED))
                self.assertTrue(queue.paused)
                queue.cancel(jobs[1 - first].id)
                self.assertTrue(wait_for(lambda: not queue.busy))
                self.assertFalse(queue.paused)
                later = make_job("later.mp4")
                queue.add(later)
                self.wait_all()
                self.assertIs(later.state, JobState.DONE)

    def test_nothing_to_pause(self):
        queue = self.make_queue()
        queue.pause()
        self.assertFalse(queue.paused)
        queue.resume()

    def test_what_is_added_while_paused_waits_and_the_app_can_close(self):
        queue, running, _ = self.running_and_waiting()
        queue.pause()
        added = queue.add(make_job("c.mp4"))
        time.sleep(0.05)
        self.assertIs(added.state, JobState.QUEUED)
        started = time.monotonic()
        queue.shutdown(TIMEOUT)
        self.assertLess(time.monotonic() - started, 3)
        self.assertIs(running.state, JobState.CANCELLED)
        self.assertIs(added.state, JobState.CANCELLED)

    def test_closing_with_no_job_running_ends_the_waiting_worker(self):
        queue, running, waiting = self.running_and_waiting()
        queue.pause()
        self.rec.block[running.id].set()
        self.assertTrue(wait_for(lambda: running.state is JobState.DONE))
        worker = queue._workers[-1]
        queue.shutdown(TIMEOUT)
        self.assertFalse(worker.is_alive())
        self.assertIs(waiting.state, JobState.CANCELLED)

    def test_pausing_and_resuming_quickly_many_times_loses_nothing(self):
        queue = self.make_queue()
        jobs = [queue.add(make_job(f"{n}.mp4")) for n in range(40)]
        for _ in range(200):
            queue.pause()
            queue.resume()
        self.wait_all()
        self.assertEqual(self.rec.order, [job.id for job in jobs])
        self.assertTrue(all(job.state is JobState.DONE for job in jobs))
        self.assertTrue(all(job.paused_at is None for job in jobs))


@unittest.skipUnless(FFMPEG, "ffmpeg is not installed")
class RealPauseTests(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tmp = Path(cls._tmp.name)
        cls.source = cls.tmp / "clip.mp4"
        subprocess.run(
            [
                FFMPEG, "-v", "error", "-f", "lavfi", "-i", "testsrc2=d=8:s=1280x720:r=30", "-f",
                "lavfi", "-i", "sine=d=8", "-c:v", "libx264", "-preset", "ultrafast", "-c:a",
                "aac",
                str(cls.source)
            ], check=True)

    def frames(self, path):
        """When each picture is shown, and a checksum of every piece of the sound."""
        text = subprocess.run(
            [FFMPEG, "-v", "error", "-i",
             str(path), "-f", "framemd5", "-"], check=True, capture_output=True, text=True).stdout
        lines = [line.split(",") for line in text.splitlines() if not line.startswith("#")]
        return [line[2] for line in lines
                if line[0] == "0"], [line[2:] for line in lines if line[0] == "1"]

    def likeness(self, a, b):
        """How alike the two videos are at the picture where they differ most (1 = the same)."""
        text = subprocess.run(
            [
                FFMPEG, "-v", "error", "-i",
                str(a), "-i",
                str(b), "-lavfi", "[0:v][1:v]ssim=stats_file=-", "-f", "null", "-"
            ], check=True, capture_output=True, text=True).stdout
        return min(float(value) for value in re.findall(r"All:([\d.]+)", text))

    def export(self, settings, name, pauses=0):
        folder = self.tmp / name
        progress = []
        queue = JobQueue(FFMPEG, on_update=lambda job: progress.append(job.progress))
        self.addCleanup(queue.shutdown)
        job = queue.add(Job(self.source, settings, folder))
        for n in range(pauses):
            self.assertTrue(
                wait_for(lambda: job.state.finished or job.progress > (n + 1) * 0.15, LONG))
            queue.pause()
            if job.state.finished:
                break
            time.sleep(0.3)  # what was already printed arrives
            before = job.progress
            time.sleep(0.5)
            self.assertEqual(job.progress, before, "it went on while paused")
            self.assertIs(job.state, JobState.PAUSED)
            queue.resume()
        self.assertTrue(queue.wait(LONG))
        self.assertIs(job.state, JobState.DONE, job.error)
        self.assertEqual(progress, sorted(progress))
        self.assertEqual([p.name for p in folder.iterdir()], [job.output.name])
        return job

    def compare(self, settings, name):
        """Export with and without pauses. Not one picture may be missing, late or different to
        the eye, nor any of the sound. (The pictures are not compared byte by byte: x264 doesn't
        always make the same ones twice on a small PC. On GitHub's 4 cores 9 of 14 exports without
        a pause differed a little from the first, just like the paused ones.)"""
        whole = self.export(settings, f"{name}-whole")
        paused = self.export(settings, f"{name}-paused", pauses=3)
        self.assertGreater(paused.paused_seconds, 0.7)
        before, after = self.frames(whole.output), self.frames(paused.output)
        self.assertEqual(len(before[0]), 240)
        self.assertEqual(before, after)
        # (a video that is one picture late gets 0.92)
        self.assertGreater(self.likeness(whole.output, paused.output), 0.95)

    def test_a_paused_export_makes_the_same_video(self):
        self.compare(ClipSettings(edit=VideoEdit(use_gpu=False, fit="blur")), "one")

    def test_the_loudness_pass_can_be_paused(self):
        self.compare(ClipSettings(edit=VideoEdit(use_gpu=False, normalize=True)), "loud")

    def test_every_pass_for_a_file_size_can_be_paused(self):
        self.compare(
            ClipSettings(edit=VideoEdit(use_gpu=False, normalize=True, target_mb=1.5)), "passes")

    def test_a_stabilized_export_can_be_paused(self):
        self.compare(ClipSettings(edit=VideoEdit(use_gpu=False, stabilize="light")), "steady")

    def test_a_paused_export_that_is_cancelled_leaves_nothing_behind(self):
        folder = self.tmp / "cancelled"
        queue = JobQueue(FFMPEG)
        self.addCleanup(queue.shutdown)
        job = queue.add(
            Job(self.source, ClipSettings(edit=VideoEdit(use_gpu=False, fit="blur")), folder))
        self.assertTrue(wait_for(lambda: job.progress > 0.1, LONG))
        queue.pause()
        proc = job.cancel_event._proc
        queue.cancel(job.id)
        self.assertTrue(queue.wait(LONG))
        self.assertIs(job.state, JobState.CANCELLED)
        self.assertIsNotNone(proc.poll())
        self.assertEqual(list(folder.iterdir()), [])

    def test_an_mp3_paused_before_it_starts_waits(self):
        queue = JobQueue(FFMPEG)
        self.addCleanup(queue.shutdown)
        job = Job(self.source, ClipSettings(output=OUTPUT_AUDIO), self.tmp / "sound")
        job.cancel_event.pause()  # as when Pause comes between two passes
        queue.add(job)
        time.sleep(1.5)
        self.assertIs(job.state, JobState.RUNNING)
        job.cancel_event.resume()
        self.assertTrue(queue.wait(LONG))
        self.assertIs(job.state, JobState.DONE, job.error)


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class PausePanelTests(unittest.TestCase):

    def setUp(self, language="en"):
        self.addCleanup(i18n.set_language, i18n.language())
        i18n.set_language(language)
        from video_converter.ui.queue_panel import QueueBridge, QueuePanel
        self.app = QApplication.instance() or QApplication([])
        self.gate, self.started = threading.Event(), threading.Event()

        def runner(ffmpeg, job, progress):
            progress(0.25)
            self.started.set()
            self.gate.wait(TIMEOUT)
            return Path("x.mp4")

        bridge = self.bridge = QueueBridge()  # (the queue alone doesn't keep it)
        self.queue = JobQueue("ffmpeg", on_update=bridge.jobUpdated.emit, runner=runner)
        self.panel = QueuePanel(self.queue, bridge)
        self.addCleanup(self.panel.deleteLater)
        self.addCleanup(self.queue.shutdown)
        self.addCleanup(self.gate.set)

    def pump(self, condition):

        def check():
            self.app.processEvents()
            return condition()

        self.assertTrue(wait_for(check))

    def start(self):
        jobs = [self.queue.add(make_job(name)) for name in ("a.mp4", "b.mp4")]
        self.assertTrue(self.started.wait(TIMEOUT))
        row = None

        def ready():
            nonlocal row
            row = self.panel.rows.get(jobs[0].id)
            return row is not None and "25%" in row.status.text()

        self.pump(ready)
        return row, self.panel.rows[jobs[1].id]

    def test_the_buttons_pause_and_resume(self):
        self.assertFalse(self.panel.pause_button.isEnabled())
        row, waiting = self.start()
        self.assertTrue(self.panel.pause_button.isEnabled())
        self.assertTrue(waiting.pause_button.isHidden())
        self.assertEqual(row.pause_button.toolTip(), "Pause the whole queue")
        row.pause_button.click()
        self.pump(lambda: self.panel.pause_button.text() == "Resume")
        self.assertEqual(row.status.text(), "Paused · 25%")
        self.assertEqual(self.panel.summary.text(), "Paused, 1 waiting")
        self.assertEqual(row.pause_button.toolTip(), "Resume the whole queue")
        self.assertEqual(row.pause_button.property("iconName"), "play")
        self.panel.pause_button.click()
        self.pump(lambda: self.panel.pause_button.text() == "Pause")
        self.assertEqual(self.panel.summary.text(), "Exporting, 1 waiting")
        self.assertIn("25%", row.status.text())
        self.gate.set()
        self.pump(lambda: self.panel.summary.text() == "2 done")
        self.assertFalse(self.panel.pause_button.isEnabled())
        self.assertTrue(row.pause_button.isHidden())

    def test_cancelling_everything_while_paused_frees_the_button(self):
        self.start()
        self.panel.pause_button.click()
        self.queue.cancel_all()
        self.gate.set()
        self.pump(lambda: not self.queue.busy)
        self.pump(lambda: self.panel.pause_button.text() == "Pause")
        self.assertFalse(self.panel.pause_button.isEnabled())

    def test_it_is_in_arabic(self):
        from tests.test_i18n import english_words
        self.setUp("ar")  # the window is made in its language
        row, _ = self.start()
        row.pause_button.click()
        self.pump(lambda: self.queue.paused and row.pause_button.property("iconName") == "play")
        for text in (row.status.text(), row.pause_button.toolTip(), self.panel.summary.text(),
                     self.panel.pause_button.text(), self.panel.pause_button.toolTip()):
            self.assertTrue(text)
            self.assertEqual(english_words(text, ()), [], text)


if __name__ == "__main__":
    unittest.main()
