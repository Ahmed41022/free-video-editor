"""Automatic updates: only the right file is fetched, kept and started."""

import hashlib
import io
import re
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from video_converter import REPO_URL, autoupdate, updates
from video_converter.autoupdate import (
    Asset, UpdateError, fetch, install_command, installer_of, is_intact, start_install,
)
from video_converter.updates import Release, release_from

CONTENT = b"MZ the new installer" * 5000
GOOD = Asset(
    f"{REPO_URL}/releases/download/v9.1.0/FreeVideoEditor-Setup-9.1.0.exe", len(CONTENT),
    hashlib.sha256(CONTENT).hexdigest())
RELEASE = Release("9.1", f"{REPO_URL}/releases/tag/v9.1.0", GOOD)


def answer(**changes):
    asset = dict(
        name="FreeVideoEditor-Setup-9.1.0.exe", browser_download_url=GOOD.url, size=GOOD.size,
        digest=f"sha256:{GOOD.sha256}")
    return {
        "tag_name": "v9.1.0",
        "html_url": RELEASE.url,
        "assets": [{
            "name": "FreeVideoEditor.exe"
        }, {
            **asset,
            **changes
        }]
    }


class AssetTests(unittest.TestCase):

    def test_the_installer_is_found_by_the_full_version(self):
        self.assertEqual(release_from(answer()), RELEASE)

    def test_one_that_can_not_be_checked_is_not_taken(self):
        for changes in (dict(digest=None), dict(digest="md5:1"), dict(digest="sha256:12"),
                        dict(size=0), dict(size="5"), dict(size=10**10),
                        dict(name="FreeVideoEditor-Setup-9.2.0.exe"),
                        dict(browser_download_url="https://example.com/x.exe"),
                        dict(browser_download_url=f"{REPO_URL}.evil/releases/download/x.exe"),
                        dict(browser_download_url=None)):
            self.assertIsNone(installer_of(answer(**changes)), changes)
        for data in ({}, {"tag_name": "v9.1.0"}, {"tag_name": "v9.1.0", "assets": [5, None]}):
            self.assertIsNone(installer_of(data))


class FolderCase(unittest.TestCase):

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name) / "updates"
        self.asked = []

    def opener(self, content=CONTENT):

        def open_it(request, timeout):
            self.asked.append(request)
            return io.BytesIO(content)

        return open_it


class FetchTests(FolderCase):

    def test_it_is_fetched_once_and_checked(self):
        seen = []
        path = fetch(RELEASE, self.folder, on_progress=seen.append, opener=self.opener())
        self.assertEqual(path.read_bytes(), CONTENT)
        self.assertEqual((seen[-1], seen), (1.0, sorted(seen)))
        self.assertEqual(fetch(RELEASE, self.folder, opener=self.opener()), path)
        self.assertEqual(len(self.asked), 1)
        self.assertEqual([p.name for p in self.folder.iterdir()], [path.name])
        headers = dict(self.asked[0].header_items())
        self.assertEqual(list(headers), ["User-agent"])  # nothing about the user is sent

    def test_what_does_not_match_is_thrown_away(self):
        for content in (CONTENT[:-1], CONTENT + b"x", b"X" + CONTENT[1:], b""):
            with self.assertRaises(UpdateError):
                fetch(RELEASE, self.folder, opener=self.opener(content))
            self.assertEqual(list(self.folder.iterdir()), [])

    def test_a_damaged_file_from_before_is_fetched_again(self):
        path = fetch(RELEASE, self.folder, opener=self.opener())
        path.write_bytes(b"damaged")
        self.assertTrue(is_intact(fetch(RELEASE, self.folder, opener=self.opener()), GOOD))

    def test_older_ones_are_cleared_away_and_nothing_else(self):
        self.folder.mkdir()
        for name in ("FreeVideoEditor-Setup-9.0.exe", "FreeVideoEditor-Setup-9.1.part",
                     "mine.txt"):
            (self.folder / name).write_bytes(b"x")
        path = fetch(RELEASE, self.folder, opener=self.opener())
        self.assertEqual({p.name for p in self.folder.iterdir()}, {path.name, "mine.txt"})

    def test_trouble_is_one_kind_of_error(self):
        cancel = threading.Event()
        cancel.set()
        with self.assertRaises(UpdateError):
            fetch(RELEASE, self.folder, cancel, opener=self.opener())
        with self.assertRaises(UpdateError):
            fetch(RELEASE, self.folder, opener=mock.Mock(side_effect=OSError("offline")))
        with self.assertRaises(UpdateError):
            fetch(Release("9.1", "x"), self.folder, opener=self.opener())
        self.assertEqual(list(self.folder.iterdir()), [])


class InstallTests(FolderCase):

    def test_the_command(self):
        cmd = install_command(Path("s.exe"), False, True, {"project": "42"})
        for part in ("/SILENT", "/CURRENTUSER", "/WAITFORAPP=1", "/REOPEN=1", "/PROJECT=42"):
            self.assertIn(part, cmd)
        cmd = install_command(Path("s.exe"), True, False, {"work": "a b.json"})
        self.assertIn("/ALLUSERS", cmd)
        self.assertFalse([part for part in cmd if "REOPEN" in part or "WORK" in part])

    def test_only_the_checked_file_is_started(self):
        path = fetch(RELEASE, self.folder, opener=self.opener())
        start = mock.Mock()
        with mock.patch.object(autoupdate, "program_folder", return_value=Path("C:/x")):
            start_install(path, RELEASE, True, start=start)
            self.assertEqual(start.call_args.args[0][0], str(path))
            path.write_bytes(CONTENT[::-1])
            with self.assertRaises(UpdateError):
                start_install(path, RELEASE, True, start=start)
        self.assertEqual(start.call_count, 1)

    def test_a_copy_that_was_not_installed_is_left_alone(self):
        path = fetch(RELEASE, self.folder, opener=self.opener())
        self.assertIsNone(autoupdate.program_folder())  # run from source
        with self.assertRaises(UpdateError):
            start_install(path, RELEASE, True, start=mock.Mock())

    def test_whose_copy_it_is(self):
        with mock.patch.dict("os.environ", {"LOCALAPPDATA": str(self.folder)}):
            self.assertFalse(autoupdate.for_all_users(self.folder.resolve() / "Programs" / "App"))
            self.assertTrue(autoupdate.for_all_users(Path("C:/Program Files/App")))

    def test_the_installer_knows_the_same_words(self):
        script = (Path(__file__).parents[1] / "installer/FreeVideoEditor.iss").read_text("utf-8")
        self.assertIn(f"CheckForMutexes('{autoupdate.RUNNING_MUTEX}')", script)
        asked = set(re.findall(r"\{param:(\w+)\|", script))
        self.assertEqual(asked, {"WAITFORAPP", "REOPEN", "PROJECT", "WORK"})
        self.assertIn("'--project \"'", script)
        self.assertIn("'--work \"'", script)


class CheckTests(unittest.TestCase):

    def test_the_daily_check_brings_the_installer_along(self):
        found = updates.check_for_update(updates.MemoryStore(), lambda: RELEASE)
        self.assertEqual(found.installer, GOOD)


if __name__ == "__main__":
    unittest.main()
