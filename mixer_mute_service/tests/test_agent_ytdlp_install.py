"""The display agent fetches yt-dlp itself when the PC has none
(desktop_agent "yt-dlp of its own"): HTTPS to GitHub only, checked against
the release's SHA2-256SUMS, written atomically, a user's yt-dlp always wins,
a YouTube start meanwhile answers "being installed", its own copy is checked
once a day. Nothing here reaches GitHub: _github_get is replaced, and a real
opener fails the test.
"""

import hashlib
import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from tests.helpers import require_tk

tkinter = require_tk()

if tkinter is not None:
    from desktop_agent import show_image_agent as agent

RELEASES = "https://github.com/yt-dlp/yt-dlp/releases"
EXE = b"MZ yt-dlp 2026.11.30"
NEW_EXE = b"MZ yt-dlp 2026.12.08"


def sums(data: bytes, name: str = "yt-dlp.exe") -> bytes:
    return (f"{'0' * 64}  yt-dlp\n{hashlib.sha256(data).hexdigest()}  {name}\n"
            f"{'1' * 64}  yt-dlp_macos\n").encode()


class FakeGitHub:
    """_github_get: "latest" leads to the tag's download URL; every URL fetched is noted."""

    def __init__(self, exe=EXE, listed=None, tag="2026.11.30", fail=None):
        self.exe, self.listed, self.tag, self.fail, self.urls = exe, listed, tag, fail, []

    def __call__(self, url, limit, sink=None):
        self.urls.append(url)
        agent._check_github_url(url)
        if self.fail and self.fail in url:
            raise OSError("network down")
        name = url.rsplit("/", 1)[-1]
        seen = [url, f"{RELEASES}/download/{self.tag}/{name}"] if "/latest/" in url else [url]
        body = sums(self.listed if self.listed is not None else self.exe) if name == "SHA2-256SUMS" else self.exe
        if sink is None:
            return seen, body
        for start in range(0, len(body), 7):
            sink(body[start:start + 7])
        return seen, None


@unittest.skipIf(tkinter is None, "this Python has no tkinter; the desktop agent needs it")
class AgentYtdlpInstallTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.tools = self.root / "tools"
        for patcher in (patch.object(agent, "own_tools_directory", lambda: self.tools),
                        patch.object(agent, "AGENT_DIR", self.root / "agent"),
                        patch.dict(agent._ytdlp_own, {"state": "none", "error": None, "tag": None,
                                                      "checked_at": None, "failed_at": 0.0}),
                        patch.dict(os.environ, {"YTDLP_AUTO_INSTALL": ""}),
                        # Nothing may reach the network: only the fake GitHub answers.
                        patch.object(agent.urllib.request, "build_opener",
                                     side_effect=AssertionError("a test tried to reach GitHub"))):
            patcher.start()
            self.addCleanup(patcher.stop)
        agent._ytdlp_busy.clear()
        self.addCleanup(agent._ytdlp_busy.clear)

    def install(self, github, force=False):
        with patch.object(agent, "_github_get", github):
            started = agent.start_ytdlp_install(force=force)
            deadline = time.monotonic() + 5
            while agent._ytdlp_busy.is_set() and time.monotonic() < deadline:
                time.sleep(0.01)
        self.assertFalse(agent._ytdlp_busy.is_set(), "the fetch did not finish")
        return started

    def env(self, **extra):
        return {"PATH": str(self.root / "empty"), "LOCALAPPDATA": str(self.root / "Local"),
                "PROGRAMFILES": str(self.root / "PF"), "PROGRAMDATA": str(self.root / "PD"), **extra}

    def find(self, **extra):
        return agent.find_tool("yt-dlp", "YTDLP_PATH", "yt-dlp", "yt-dlp", env=self.env(**extra),
                               last=(self.tools,))

    def test_fetches_the_release_checks_it_and_find_tool_takes_it(self):
        github = FakeGitHub()
        with patch.dict(agent._tool_cache, {"at": 123.0}):
            self.assertTrue(self.install(github))
            self.assertEqual(agent._tool_cache["at"], 0.0)  # the next play searches again
        target = self.tools / "yt-dlp.exe"
        self.assertEqual(target.read_bytes(), EXE)
        self.assertEqual(github.urls, [f"{RELEASES}/latest/download/SHA2-256SUMS",
                                       f"{RELEASES}/download/2026.11.30/yt-dlp.exe"])
        self.assertTrue(all(url.startswith("https://github.com/") for url in github.urls))
        self.assertEqual(sorted(p.name for p in self.tools.iterdir()), ["yt-dlp.exe", "yt-dlp.json"])
        meta = json.loads((self.tools / "yt-dlp.json").read_text())
        self.assertEqual((meta["tag"], meta["sha256"]), ("2026.11.30", hashlib.sha256(EXE).hexdigest()))
        status = agent.ytdlp_own_status()
        self.assertEqual((status["state"], status["tag"], status["path"], status["error"]),
                         ("installed", "2026.11.30", str(target), None))
        found, searched = self.find()
        self.assertEqual(Path(found), target)
        self.assertEqual(searched[-1], "the agent's own copy")

    def test_a_file_that_fails_the_checksum_is_never_kept(self):
        for github in (FakeGitHub(listed=b"something else"), FakeGitHub(exe=EXE, listed=EXE + b"x")):
            with self.subTest(listed=github.listed):
                self.install(github)
                self.assertFalse((self.tools / "yt-dlp.exe").exists())
                self.assertEqual(list(self.tools.iterdir()), [])  # no temporary file left either
                status = agent.ytdlp_own_status()
                self.assertEqual(status["state"], "failed")
                self.assertIn("does not match SHA2-256SUMS", status["error"])
                self.assertIsNone(self.find()[0])
                agent._ytdlp_own["failed_at"] = 0.0

    def test_sums_without_the_exe_or_a_failed_download(self):
        self.install(_NoExeListed())
        self.assertIn("names no yt-dlp.exe", agent.ytdlp_own_status()["error"])
        agent._ytdlp_own["failed_at"] = 0.0
        self.install(FakeGitHub(fail="yt-dlp.exe"))
        status = agent.ytdlp_own_status()
        self.assertEqual((status["state"], status["error"]), ("failed", "network down"))
        self.assertFalse(self.tools.exists() and any(self.tools.iterdir()))
        # It waits before trying again, a YouTube start tries again at once.
        self.assertFalse(self.install(FakeGitHub()))
        self.assertTrue(self.install(FakeGitHub(), force=True))
        self.assertEqual((self.tools / "yt-dlp.exe").read_bytes(), EXE)

    def test_https_to_github_only(self):
        for url in ("http://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe",
                    "https://evil.example/yt-dlp.exe", "https://github.com.evil.example/x",
                    "ftp://github.com/x"):
            with self.subTest(url=url), self.assertRaises(OSError):
                agent._check_github_url(url)
        for url in ("https://github.com/yt-dlp/yt-dlp/releases/download/2026.11.30/yt-dlp.exe",
                    "https://objects.githubusercontent.com/github-production-release-asset/1",
                    "https://release-assets.githubusercontent.com/github-production-release-asset/1"):
            agent._check_github_url(url)
        seen = []
        handler = agent._GitHubOnly(seen)
        with self.assertRaises(OSError):
            handler.redirect_request(None, None, 302, "Found", {}, "http://github.com/x")
        self.assertEqual(seen, [])
        with patch.object(agent.urllib.request, "build_opener", side_effect=AssertionError("network")):
            with self.assertRaises(OSError):  # refused before anything is opened
                agent._github_get("http://github.com/yt-dlp/yt-dlp/releases/latest/download/SHA2-256SUMS", 10)

    def test_a_youtube_start_while_it_loads_and_after_it_failed(self):
        agent._ytdlp_busy.set()
        error = agent.ytdlp_missing(["PATH"])
        self.assertIsInstance(error, agent.ToolPendingError)
        self.assertIsInstance(error, FileNotFoundError)  # /audio answers 503 with it
        self.assertEqual(str(error), agent.YTDLP_PENDING)
        agent._ytdlp_busy.clear()
        # A start finds no yt-dlp: the fetch starts and the start answers at once.
        with patch.object(agent, "_github_get", FakeGitHub()):
            self.assertIsInstance(agent.ytdlp_missing(["PATH"]), agent.ToolPendingError)
            self.wait()
        (self.tools / "yt-dlp.exe").unlink()
        # It failed a moment ago: why, not "being installed".
        agent._ytdlp_own.update(error="network down", failed_at=time.monotonic())
        with patch.object(agent, "_github_get", side_effect=AssertionError("no new fetch")):
            error = agent.ytdlp_missing(["PATH"])
        self.assertNotIsInstance(error, agent.ToolPendingError)
        self.assertTrue(str(error).startswith("yt-dlp was not found on this PC"))
        self.assertTrue(str(error).endswith("; fetching it automatically failed: network down"))

    def wait(self):
        deadline = time.monotonic() + 5
        while agent._ytdlp_busy.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertFalse(agent._ytdlp_busy.is_set(), "the fetch did not finish")

    def test_an_offline_pc_says_why_instead_of_loading_forever(self):
        # Review of 44ef376: every start answered "being installed" for ever.
        offline = FakeGitHub(fail="SHA2-256SUMS")
        with patch.object(agent, "_github_get", offline):
            self.assertIsInstance(agent.ytdlp_missing(["PATH"]), agent.ToolPendingError)  # first start: fetch
            self.wait()
            for _ in range(3):  # the next starts: why, and no new fetch
                error = agent.ytdlp_missing(["PATH"])
                self.assertNotIsInstance(error, agent.ToolPendingError)
                self.assertTrue(str(error).startswith("yt-dlp was not found on this PC"))
                self.assertTrue(str(error).endswith("; fetching it automatically failed: network down"))
                self.assertFalse(agent._ytdlp_busy.is_set())
            self.assertEqual(len(offline.urls), 1)
            # A minute later a start tries again.
            agent._ytdlp_own["failed_at"] -= agent.YTDLP_START_RETRY_SECONDS + 1
            self.assertIsInstance(agent.ytdlp_missing(["PATH"]), agent.ToolPendingError)
            self.wait()
            self.assertEqual(len(offline.urls), 2)
        # Back online: the next retry installs it.
        agent._ytdlp_own["failed_at"] -= agent.YTDLP_START_RETRY_SECONDS + 1
        with patch.object(agent, "_github_get", FakeGitHub()):
            self.assertIsInstance(agent.ytdlp_missing(["PATH"]), agent.ToolPendingError)
            self.wait()
        self.assertEqual((self.tools / "yt-dlp.exe").read_bytes(), EXE)

    def test_no_thread_means_not_busy(self):
        with patch.object(agent.threading, "Thread", side_effect=RuntimeError("can't start new thread")):
            self.assertFalse(agent.start_ytdlp_install(force=True))
        self.assertFalse(agent._ytdlp_busy.is_set())
        status = agent.ytdlp_own_status()
        self.assertEqual(status["state"], "none")
        self.assertIn("can't start new thread", status["error"])
        self.assertNotIsInstance(agent.ytdlp_missing(["PATH"]), agent.ToolPendingError)

    def test_leftovers_go_at_start_and_the_file_is_synced(self):
        self.tools.mkdir()
        for name in ("yt-dlp.exe.download-123", "yt-dlp.exe.download-9"):
            (self.tools / name).write_bytes(b"half")
        (self.tools / "keep.txt").write_bytes(b"")
        with patch.dict(os.environ, {"YTDLP_AUTO_INSTALL": "0"}):
            agent.ytdlp_at_start()
        self.assertEqual([p.name for p in self.tools.iterdir()], ["keep.txt"])
        with patch.object(agent.os, "fsync", wraps=os.fsync) as fsync:
            self.install(FakeGitHub())
        fsync.assert_called_once()

    def test_its_own_copy_runs_only_with_its_hash(self):
        self.install(FakeGitHub())
        target = self.tools / "yt-dlp.exe"
        env = self.env()
        with patch.object(agent, "_windows_environment", return_value=env), \
                patch.object(agent, "_installed_locations", return_value=[]):
            self.assertEqual(Path(agent._find_ytdlp(None)), target)
            target.write_bytes(b"MZ changed on disk")
            with patch.object(agent, "start_ytdlp_install") as start:
                self.assertIsNone(agent._find_ytdlp(None))
            start.assert_called_once_with(force=True)
            # Fetched again: found again.
            self.install(FakeGitHub(), force=True)
            self.assertEqual(target.read_bytes(), EXE)
            self.assertEqual(Path(agent._find_ytdlp(None)), target)
            (self.tools / "yt-dlp.json").unlink()
            with patch.object(agent, "start_ytdlp_install"):
                self.assertIsNone(agent._find_ytdlp(None))

    def test_the_whole_download_has_a_time_limit(self):
        class Response:
            def __init__(self):
                self.left = 5

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

            def geturl(self):
                return f"{RELEASES}/download/2026.11.30/yt-dlp.exe"

            def read(self, _size):
                self.left -= 1
                return b"x" if self.left > 0 else b""

        class Opener:
            def open(self, _request, timeout):
                return Response()

        with patch.object(agent.urllib.request, "build_opener", return_value=Opener()), \
                patch.object(agent, "YTDLP_TOTAL_SECONDS", -1):
            with self.assertRaisesRegex(OSError, "took longer than"):
                agent._github_get(f"{RELEASES}/download/2026.11.30/yt-dlp.exe", 100, lambda _chunk: None)
        with patch.object(agent.urllib.request, "build_opener", return_value=Opener()):
            seen, body = agent._github_get(f"{RELEASES}/download/2026.11.30/yt-dlp.exe", 100)
        self.assertEqual(body, b"xxxx")

    def test_a_users_yt_dlp_wins_and_is_never_touched(self):
        self.install(FakeGitHub())
        user = self.root / "Local/Microsoft/WinGet/Links/yt-dlp.exe"
        user.parent.mkdir(parents=True)
        user.write_bytes(b"winget's")
        self.assertEqual(Path(self.find()[0]), user)
        configured = self.root / "mine.exe"
        configured.write_bytes(b"mine")
        self.assertEqual(Path(self.find(YTDLP_PATH=str(configured))[0]), configured)
        # At start: a yt-dlp the user installed means no fetch and no check.
        with patch.object(agent, "_find_mpv", return_value=None), \
                patch.object(agent, "_find_ytdlp", return_value=str(user)), \
                patch.object(agent, "start_ytdlp_install") as start:
            agent.ytdlp_at_start()
        start.assert_not_called()
        self.assertEqual(user.read_bytes(), b"winget's")

    def test_at_start_without_yt_dlp_and_switched_off(self):
        with patch.object(agent, "_find_mpv", return_value=None), \
                patch.object(agent, "_find_ytdlp", return_value=None), \
                patch.object(agent, "start_ytdlp_install") as start:
            agent.ytdlp_at_start()
            start.assert_called_once_with()
            start.reset_mock()
            with patch.dict(os.environ, {"YTDLP_AUTO_INSTALL": "0"}):
                agent.ytdlp_at_start()
                start.assert_not_called()
        with patch.dict(os.environ, {"YTDLP_AUTO_INSTALL": "0"}):
            self.assertFalse(agent.start_ytdlp_install(force=True))
            self.assertFalse(agent._ytdlp_busy.is_set())
            self.assertIsInstance(agent.ytdlp_missing(["PATH"]), FileNotFoundError)
            self.assertFalse(agent.ytdlp_own_status()["enabled"])

    def test_its_own_copy_is_checked_once_a_day(self):
        self.install(FakeGitHub())
        target = self.tools / "yt-dlp.exe"
        # Checked just now: nothing is fetched.
        with patch.object(agent, "start_ytdlp_install") as start:
            agent.ytdlp_daily_check()
        start.assert_not_called()
        # The same release a day later: only the sums are read, the file stays.
        agent._ytdlp_own["checked_at"] = time.time() - agent.YTDLP_CHECK_SECONDS - 1
        github = FakeGitHub()
        with patch.object(agent, "_github_get", github):
            agent.ytdlp_daily_check()
            while agent._ytdlp_busy.is_set():
                time.sleep(0.01)
        self.assertEqual(github.urls, [f"{RELEASES}/latest/download/SHA2-256SUMS"])
        self.assertEqual(target.read_bytes(), EXE)
        # A new release a day later: replaced.
        agent._ytdlp_own["checked_at"] = time.time() - agent.YTDLP_CHECK_SECONDS - 1
        github = FakeGitHub(exe=NEW_EXE, tag="2026.12.08")
        with patch.object(agent, "_github_get", github):
            agent.ytdlp_daily_check()
            while agent._ytdlp_busy.is_set():
                time.sleep(0.01)
        self.assertEqual(target.read_bytes(), NEW_EXE)
        self.assertEqual(agent.ytdlp_own_status()["tag"], "2026.12.08")
        # A failed check keeps the copy that works.
        agent._ytdlp_own.update(checked_at=time.time() - agent.YTDLP_CHECK_SECONDS - 1)
        self.install(FakeGitHub(fail="SHA2-256SUMS"))
        self.assertEqual(target.read_bytes(), NEW_EXE)
        self.assertEqual(agent.ytdlp_own_status()["state"], "installed")
        # After a restart the time of the last check comes from yt-dlp.json.
        agent._ytdlp_own["checked_at"] = None
        meta = json.loads((self.tools / "yt-dlp.json").read_text())
        self.assertEqual(agent._own_ytdlp_checked_at(), meta["checked_at"])

    def test_no_own_copy_no_daily_check(self):
        with patch.object(agent, "start_ytdlp_install") as start:
            agent.ytdlp_daily_check()
        start.assert_not_called()

    def test_reported_in_info(self):
        self.assertIn("ytdlp_install", agent.FEATURES)
        status = agent.ytdlp_own_status()
        self.assertEqual(set(status), {"state", "error", "tag", "checked_at", "enabled", "busy", "path"})
        json.dumps(status)


class _NoExeListed(FakeGitHub):
    def __call__(self, url, limit, sink=None):
        seen, body = super().__call__(url, limit, sink)
        if url.endswith("SHA2-256SUMS"):
            body = f"{'0' * 64}  yt-dlp\n".encode()
        return seen, body


if __name__ == "__main__":
    unittest.main()
