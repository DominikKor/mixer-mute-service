"""Web links and .url shortcuts in their own browser window, full screen on
the profile's monitor, and the display agent's own clock ("clock:"), which
replaces the "Uhrzeit" page (desktop_agent/webpage.py, show_image_agent.py,
app/agent_features.py, app/profile_kind.py).

Browsers, windows and the screen are faked; nothing is started. The agents
are faked through app.display_agent._post."""

import json
import os
import queue
import socket
import tempfile
import threading
import time
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from desktop_agent import webpage
from tests.helpers import app_client, require_tk

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

BEAMER_PC = "192.168.188.11"
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}
UHR_URL = r"C:\Users\eweah\Desktop\Uhr.url"
PROFILES = (
    "desktop_display:\n  enabled: true\n  profiles:\n"
    f"    uhrzeit:\n      title: Uhrzeit\n      kind: file\n      path: '{UHR_URL}'\n"
    f"      target_ip: {BEAMER_PC}\n      monitor: 2\n      fullscreen: true\n"
    f"    uhr:\n      title: Uhr\n      kind: image\n      path: 'clock:'\n      target_ip: {BEAMER_PC}\n      monitor: 2\n"
    f"    seite:\n      title: Seite\n      kind: file\n      path: 'https://example.org/live'\n"
    f"      target_ip: {BEAMER_PC}\n      monitor: 2\n"
)
SHORTCUT = "[{000214A0-0000-0000-C000-000000000046}]\nProp3=19,11\n[InternetShortcut]\nIDList=\nURL=https://www.lifeofriley.de/\n"


class UrlFileTests(unittest.TestCase):
    def write(self, folder, text, encoding="utf-8"):
        path = Path(folder, "Uhr.url")
        path.write_bytes(text.encode(encoding))
        return path

    def test_reads_the_link_of_a_windows_shortcut(self):
        with tempfile.TemporaryDirectory() as name:
            self.assertEqual(webpage.read_url_file(self.write(name, SHORTCUT)), "https://www.lifeofriley.de/")
            self.assertEqual(webpage.read_url_file(self.write(name, SHORTCUT, "utf-16")),
                             "https://www.lifeofriley.de/")
            self.assertEqual(webpage.read_url_file(self.write(name, "URL=http://example.org/a?b=1\n")),
                             "http://example.org/a?b=1", "no section header")
            self.assertIsNone(webpage.read_url_file(self.write(name, "[InternetShortcut]\nURL=file:///C:/x.bat\n")),
                              "only http(s): never a file or a program")
            self.assertIsNone(webpage.read_url_file(self.write(name, "nothing here")))
            self.assertIsNone(webpage.read_url_file(Path(name, "missing.url")))

    def test_the_clock_page(self):
        self.assertTrue(webpage.is_clock_url("https://www.lifeofriley.de/"))
        self.assertTrue(webpage.is_clock_url("http://LIFEOFRILEY.de"))
        self.assertFalse(webpage.is_clock_url("https://lifeofriley.de.example.org/"))
        self.assertFalse(webpage.is_clock_url("https://example.org/lifeofriley.de"))
        self.assertFalse(webpage.is_clock_url(None))

    def test_web_links(self):
        self.assertTrue(webpage.is_web_url("https://example.org/a?b=1#c"))
        for value in ("ftp://x", "javascript:alert(1)", "https://", "C:\\x.url", "https://x y", 5,
                      "https://example.org/\n", "https://example.org/\x01", "https://example.org/\x7f"):
            self.assertFalse(webpage.is_web_url(value), repr(value))
        from app.profile_kind import is_web_url
        for value in ("https://example.org/a", "https://example.org/\n", "https://", "https://x.org/\x01"):
            self.assertEqual(is_web_url(value), webpage.is_web_url(value), repr(value))


class BrowserTests(unittest.TestCase):
    ENV = {"ProgramFiles(x86)": r"C:\Program Files (x86)", "ProgramFiles": r"C:\Program Files",
           "LOCALAPPDATA": r"C:\Users\eweah\AppData\Local"}
    EDGE = r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe"
    CHROME = r"C:\Program Files\Google\Chrome\Application\chrome.exe"

    def test_edge_first_then_chrome(self):
        with patch.object(webpage.shutil, "which", return_value=None):
            self.assertEqual(webpage.find_browser(self.ENV, {self.EDGE, self.CHROME}.__contains__), (self.EDGE, "edge"))
            self.assertEqual(webpage.find_browser(self.ENV, {self.CHROME}.__contains__), (self.CHROME, "chrome"))
            self.assertIsNone(webpage.find_browser(self.ENV, lambda _p: False))

    def test_full_screen_kiosk_on_the_monitor_with_its_own_profile(self):
        folder = Path(r"C:\Users\eweah\AppData\Local\MixerMuteDisplayAgent\browser\uhrzeit")
        command = webpage.browser_command(self.EDGE, "edge", "https://example.org/", (1920, 0, 3840, 1080), True,
                                          folder)
        self.assertEqual(command[0], self.EDGE)
        self.assertIn(f"--user-data-dir={folder}", command, "a separate instance: never the user's browser")
        for flag in ("--window-position=1920,0", "--window-size=1920,1080", "--kiosk", "--no-first-run",
                     "--disable-features=Translate", "--edge-kiosk-type=fullscreen", "--disable-background-mode"):
            self.assertIn(flag, command)
        self.assertEqual(command[-1], "https://example.org/")

    def test_a_window_of_the_monitors_size(self):
        command = webpage.browser_command(self.CHROME, "chrome", "https://example.org/", (0, 0, 1280, 800), False,
                                          Path("p"))
        self.assertEqual(command[-1], "--app=https://example.org/")
        self.assertNotIn("--kiosk", command)
        self.assertNotIn("--edge-kiosk-type=fullscreen", command)

    def test_one_profile_folder_per_desktop_key(self):
        self.assertEqual(webpage.profile_folder(Path("b"), "seite").name, "seite")
        self.assertEqual(webpage.profile_folder(Path("b"), "seite--1a2b").name, "seite", "a step uses its key's")
        self.assertEqual(webpage.profile_folder(Path("b"), "../x").name, "___x")

    def test_old_folders_are_cleaned_up(self):
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            old, recent, current = base / "alt", base / "neu", base / "seite"
            for folder in (old, recent, current):
                folder.mkdir()
            day = 86400
            os.utime(old, (time.time() - 40 * day, time.time() - 40 * day))
            os.utime(current, (time.time() - 40 * day, time.time() - 40 * day))
            self.assertEqual(webpage.remove_stale_folders(base, current), [old])
            self.assertEqual(sorted(p.name for p in base.iterdir()), ["neu", "seite"], "never the one in use")

    def test_browsers_still_using_a_folder(self):
        from pathlib import PureWindowsPath

        base = r"C:\Users\eweah\AppData\Local\MixerMuteDisplayAgent\browser"
        uhr = PureWindowsPath(base, "uhr")
        listed = "\r\n".join([
            "4711\t" + rf'"C:\Edge\msedge.exe" "--user-data-dir={base}\uhr" --kiosk https://x.org/',
            "4712\t" + rf'C:\Edge\msedge.exe --type=renderer --user-data-dir="{base}\uhr" --lang=de',
            "815\t" + rf'"C:\Edge\msedge.exe" "--user-data-dir={base}\uhrzeit" --kiosk https://y.org/',
            "816\t" + rf'"C:\Edge\msedge.exe" "--user-data-dir={base}\uhr-2" --kiosk',
            "900\t" + rf'C:\Edge\msedge.exe --user-data-dir={base}\UHR',
            "junk line",
        ]).encode()
        seen = {}

        def run(command, **kwargs):
            seen.update(command=command, kwargs=kwargs)
            return SimpleNamespace(stdout=listed, returncode=0)

        self.assertEqual(webpage.processes_using_folder(uhr, run=run), [900, 4711, 4712],
                         "ending key uhr never hits uhrzeit or uhr-2 (another page on another monitor)")
        self.assertNotIn("env", seen["kwargs"], "the script takes no input at all")
        self.assertFalse(webpage.uses_folder(rf"--user-data-dir={base}\uhrzeit", uhr))
        self.assertTrue(webpage.uses_folder(rf'--user-data-dir="{base}\uhr\" --x', uhr))
        killed = []
        self.assertEqual(webpage.end_processes([815], run=lambda command, **k: killed.append(command)), [815])
        self.assertEqual(killed[0][:5], ["taskkill", "/PID", "815", "/T", "/F"])


PROFILE = {"id": "seite", "title": "Seite", "kind": "file", "path": "https://example.org/live", "args": [],
           "fullscreen": True, "monitor": 2, "position": "top-left"}


class FakeProcess:
    def __init__(self, pid=4242):
        self.pid, self.ended, self.code = pid, False, None

    def poll(self):
        return self.code

    def terminate(self):
        self.ended, self.code = True, 0

    def wait(self, _timeout=None):
        return 0

    def kill(self):
        self.ended = True


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class AgentWebTests(unittest.TestCase):
    def setUp(self):
        for store in (agent._opened_windows, agent._unknown_windows, agent._opened_stamps, agent._cancelled,
                      agent._video_processes, agent._launching):
            store.clear()
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        patcher = patch.object(agent, "web_profile_directory", lambda: Path(folder.name))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_special_paths(self):
        self.assertEqual(agent._special_path({"kind": "image", "path": "clock:"}), "clock")
        self.assertEqual(agent._special_path({"kind": "file", "path": "https://example.org/"}), "web")
        self.assertIsNone(agent._special_path({"kind": "image", "path": "https://example.org/"}))
        self.assertIsNone(agent._special_path({"kind": "file", "path": "clock:"}))
        self.assertIsNone(agent._special_path({"kind": "file", "path": r"C:\x.url"}))

    def test_what_opens_in_the_browser(self):
        self.assertEqual(agent._web_target(PROFILE), "https://example.org/live")
        with tempfile.TemporaryDirectory() as name:
            shortcut = Path(name, "Stream.url")
            shortcut.write_text("[InternetShortcut]\nURL=https://example.org/stream\n", encoding="utf-8")
            self.assertEqual(agent._web_target({**PROFILE, "path": str(shortcut)}), "https://example.org/stream")
            shortcut.write_text("[InternetShortcut]\nURL=file:///C:/Windows/x.exe\n", encoding="utf-8")
            self.assertIsNone(agent._web_target({**PROFILE, "path": str(shortcut)}))
            with patch.object(agent, "_shell_open_file", side_effect=AssertionError("never the default app")), \
                    patch.object(agent, "_visible_windows", return_value={}), self.assertLogs(agent.logger, "WARNING"):
                agent._launch_profile({**PROFILE, "path": str(shortcut)})
        self.assertIsNone(agent._web_target({**PROFILE, "path": r"D:\Folien\Predigt.pptx"}))
        self.assertIsNone(agent._web_target({**PROFILE, "kind": "image", "path": "https://x.org/a.png"}))

    def test_the_browser_starts_on_the_monitor_and_is_remembered(self):
        started, remembered = [], []
        process = FakeProcess()

        def popen(command, **_kwargs):
            started.append(command)
            return process

        earlier = FakeProcess(pid=1)
        agent._video_processes["seite"] = earlier
        ended = []
        with patch.object(agent, "_allow_foreground"), self.assertLogs(agent.logger, "WARNING") as logs:
            agent._launch_web(BrowserTests.EDGE, "edge", PROFILE["path"], PROFILE, set(), popen=popen,
                              remember=lambda *args, **kwargs: remembered.append(args),
                              bounds_of={2: (1920, 0, 3840, 1080)}.get,
                              leftovers=lambda folder: [9999] if folder.name == "seite" else [], end=ended.extend)
        self.assertTrue(earlier.ended, "never two browsers for one profile (same profile folder)")
        self.assertEqual(ended, [9999], "one left over from before (a close, an agent restart) ends first")
        self.assertIn("still ran", "\n".join(logs.output))
        command = started[0]
        self.assertIn("--window-position=1920,0", command)
        self.assertIn("--kiosk", command)
        self.assertEqual(agent._video_processes["seite"], process)
        self.assertEqual(remembered, [("seite", 4242, set(), (1920, 0, 3840, 1080), True)])

    def test_close_ends_the_browser(self):
        process = FakeProcess()
        agent._video_processes["seite"] = process
        posted, later = [], []
        agent._remember_window("seite", 77, 4242, {77: 4242}.get)
        with patch.object(agent, "_end_after_close", lambda profile_id, proc: later.append(proc)):
            self.assertEqual(agent._close_profile_windows("seite", {77: 4242}.get,
                                                          lambda h: posted.append(h) or True), 1)
            time.sleep(0.05)
        self.assertEqual(posted, [77], "its window closes as by its close button")
        self.assertEqual(later, [process], "and the process is checked afterwards")
        agent._video_processes["seite"] = process
        self.assertEqual(agent._close_profile_windows("seite", {}.get, lambda h: True), 1)
        self.assertTrue(process.ended, "no window known: the agent's own browser process ends")

    def test_a_browser_still_running_after_its_close_ends(self):
        class Lingering(FakeProcess):
            def wait(self, timeout=None):
                if self.code is None:
                    raise agent.subprocess.TimeoutExpired("msedge", timeout)
                return 0

        stays = Lingering()
        with self.assertLogs(agent.logger, "INFO"):
            self.assertTrue(agent._end_after_close("seite", stays, grace=0.01))
        self.assertTrue(stays.ended)
        gone = FakeProcess()
        self.assertFalse(agent._end_after_close("seite", gone, grace=0.01))
        self.assertFalse(gone.ended)

    def test_without_a_browser_the_tab_is_not_tracked(self):
        with patch.object(agent, "_visible_windows", return_value={}), \
                patch.object(agent.os, "startfile", lambda url: None, create=True), \
                self.assertLogs(agent.logger, "WARNING"):
            agent._open_web(PROFILE, PROFILE["path"], find=lambda: None)
        self.assertIn("seite", agent._unknown_windows)

    def test_the_window_is_found_checked_and_brought_to_the_front(self):
        calls = []
        with patch.object(agent, "_window_process_id", {77: 4242}.get), \
                patch.object(agent, "_web_on_monitor", lambda hwnd, bounds: calls.append(("monitor", hwnd))), \
                patch.object(agent, "_bring_to_front", lambda hwnd, pid: calls.append(("front", hwnd))):
            agent._remember_web_window("seite", 4242, set(), (0, 0, 10, 10), True, find=lambda pid, before: 77)
            agent._remember_web_window("seite", 4242, set(), (0, 0, 10, 10), False, find=lambda pid, before: 77)
        self.assertEqual(calls, [("monitor", 77), ("front", 77), ("monitor", 77)],
                         "a window (not full screen) is not made topmost")
        self.assertIn((77, 4242), agent._opened_windows["seite"])

    def test_a_window_on_the_wrong_monitor_is_moved(self):
        moved = []
        api = SimpleNamespace(MonitorFromPoint=lambda point, flag: 2, MonitorFromWindow=lambda hwnd, flag: 1,
                              SetWindowPos=lambda *args: moved.append(args))
        try:
            import ctypes.wintypes  # noqa: F401 - POINT exists on every platform
        except ImportError:
            self.skipTest("no ctypes.wintypes here")
        with self.assertLogs(agent.logger, "WARNING"):
            self.assertFalse(agent._web_on_monitor(77, (1920, 0, 3840, 1080), api=api))
        self.assertEqual(moved[0][1:6], (0, 1920, 0, 1920, 1080))
        api.MonitorFromWindow = lambda hwnd, flag: 2
        self.assertTrue(agent._web_on_monitor(77, (1920, 0, 3840, 1080), api=api))

    def test_without_edge_or_chrome_the_default_app(self):
        opened = []
        with patch.object(agent, "_visible_windows", return_value={}), \
                patch.object(agent.os, "startfile", opened.append, create=True), self.assertLogs(agent.logger,
                                                                                                  "WARNING"):
            agent._open_web(PROFILE, PROFILE["path"], find=lambda: None)
        self.assertEqual(opened, ["https://example.org/live"])


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class AgentDisplayRequestTests(unittest.TestCase):
    """POST /display of a link, the clock and a .url to the clock page."""

    def post(self, body):
        jobs = queue.Queue()
        with patch.dict(os.environ, {"DESKTOP_AGENT_TOKEN": "t"}), patch.object(agent, "requests", jobs):
            server = ThreadingHTTPServer(("127.0.0.1", 0), agent.DisplayHandler)
            threading.Thread(target=server.serve_forever, daemon=True).start()
            try:
                data = json.dumps(body).encode()
                with socket.create_connection(server.server_address, timeout=5) as sock:
                    sock.sendall(b"POST /display HTTP/1.1\r\nHost: x\r\nX-Display-Token: t\r\n"
                                 b"Content-Type: application/json\r\nContent-Length: " + str(len(data)).encode()
                                 + b"\r\nConnection: close\r\n\r\n" + data)
                    raw = b""
                    while chunk := sock.recv(4096):
                        raw += chunk
            finally:
                server.shutdown()
                server.server_close()
        head, _sep, payload = raw.partition(b"\r\n\r\n")
        answer = json.loads(payload) if payload.startswith(b"{") else None
        return int(head.split()[1]), answer, [jobs.get_nowait() for _ in range(jobs.qsize())]

    def test_a_link_is_accepted_as_it_is(self):
        status, answer, jobs = self.post({**PROFILE, "stamp": "s1"})
        self.assertEqual((status, answer["ok"]), (202, True))
        self.assertEqual(jobs[0]["path"], "https://example.org/live")
        self.assertEqual(self.post({**PROFILE, "path": "javascript:alert(1)"})[0], 400)
        self.assertEqual(self.post({**PROFILE, "kind": "program", "path": "https://example.org/"})[0], 400)

    def test_the_clock(self):
        status, answer, jobs = self.post({**PROFILE, "id": "uhr", "kind": "image", "path": "clock:"})
        self.assertEqual((status, jobs[0]["kind"], jobs[0]["path"]), (202, "clock", "clock:"))

    def test_a_shortcut_to_the_clock_page_shows_the_own_clock(self):
        with tempfile.TemporaryDirectory() as name:
            shortcut = Path(name, "Uhr.url")
            shortcut.write_text(SHORTCUT, encoding="utf-8")
            with self.assertLogs(agent.logger, "INFO") as logs:
                status, answer, jobs = self.post({**PROFILE, "id": "uhrzeit", "path": str(shortcut), "stamp": "s1"})
            self.assertEqual((status, answer["clock"]), (202, True), "the service is told (it switches the profile)")
            self.assertEqual((jobs[0]["kind"], jobs[0]["monitor"], jobs[0]["fullscreen"]), ("clock", 2, True))
            self.assertIn("own clock", "\n".join(logs.output))
            shortcut.write_text("[InternetShortcut]\nURL=https://example.org/\n", encoding="utf-8")
            self.assertNotIn("uhrzeit", agent._launching, "the clock leaves no start pending")
            shortcut.write_text("[InternetShortcut]\nURL=https://example.org/\n", encoding="utf-8")
            status, answer, jobs = self.post({**PROFILE, "id": "uhrzeit", "path": str(shortcut)})
            self.assertNotIn("clock", answer)
            self.assertEqual(jobs[0]["kind"], "file", "another page: the browser (on the launch thread)")
            shortcut.write_text("[InternetShortcut]\nURL=file:///C:/Windows/System32/calc.exe\n", encoding="utf-8")
            with self.assertLogs(agent.logger, "WARNING"):
                status, answer, jobs = self.post({**PROFILE, "id": "boese", "path": str(shortcut)})
            self.assertEqual((status, answer["ok"], jobs), (422, False, []), "never opened with the default app")
            self.assertEqual(answer["reason"], "the shortcut holds no http(s) link")

    def test_info_names_the_features(self):
        self.assertEqual(set(agent.FEATURES), {"clock", "web", "monitors", "song_monitors"})


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class ClockTests(unittest.TestCase):
    def test_text_and_timing(self):
        noon = time.mktime((2026, 12, 9, 12, 3, 7, 0, 0, -1))
        self.assertEqual(agent.clock_text(noon + 0.4), "12:03:07")
        self.assertEqual(agent.clock_delay_ms(noon + 0.25), 765, "just after the next full second")
        self.assertIn(agent.clock_delay_ms(noon + 0.999), (15, 16, 17))

    def test_the_line_is_half_the_width(self):
        # Widths of the page's font at 100 px (digit box 65.58, colon 24.0,
        # line height 133): the line HH:MM:SS is half the window, a quarter
        # empty on each side.
        metrics = (100, 65.58, 24.0, 133)
        for width, height in ((1920, 1080), (1280, 720), (1376, 1032), (1024, 768)):
            with self.subTest(size=(width, height)):
                px = agent.clock_font_px(width, height, *metrics)
                line = agent.clock_line_width(px, 65.58 * px / 100, 24.0 * px / 100)
                self.assertAlmostEqual(line, width / 2, delta=width * 0.01)
                self.assertLessEqual(133 * px / 100, height * 0.6, "fits the window's height")
                centres, _y = agent.clock_positions(width, height, px, 65.58 * px / 100, 24.0 * px / 100)
                spacing = agent.CLOCK_LETTER_SPACING * px
                left = centres[0] - 65.58 * px / 200 + spacing / 2
                self.assertAlmostEqual(left, width / 4, delta=width * 0.01, msg="a quarter empty on the left")

    def test_a_very_wide_window_caps_the_height(self):
        px = agent.clock_font_px(3840, 800, 100, 65.58, 24.0, 133)
        self.assertAlmostEqual(133 * px / 100, 800 * agent.CLOCK_HEIGHT_SHARE, delta=2, msg="at most 60 % high")
        line = agent.clock_line_width(px, 65.58 * px / 100, 24.0 * px / 100)
        self.assertLess(line, 3840 / 2, "narrower than half then")

    def test_layout_as_on_the_clock_page(self):
        # Measured there at 1920 x 1080: digits in 94.43 px boxes, the line
        # 650 px wide from x = 635, its box from y = 438 (170 high).
        centres, y = agent.clock_positions(1920, 1080, 144, 94.43, 34.6)
        spacing = 7.2
        left = centres[0] - 94.43 / 2 + spacing / 2
        right = centres[-1] + 94.43 / 2 + spacing / 2
        self.assertAlmostEqual(left, 635, delta=1)
        self.assertAlmostEqual(right - left, 650, delta=1)
        self.assertAlmostEqual(y, 438 + 170 / 2, delta=2, msg="a little above the middle (the hidden date)")
        self.assertAlmostEqual(centres[1] - centres[0], 94.43, places=6, msg="every digit as wide as the widest")
        self.assertAlmostEqual(centres[2], 635 + 2 * 94.43 + 34.6 / 2, delta=1)

    def test_colours_and_font(self):
        self.assertEqual((agent.CLOCK_BACKGROUND, agent.CLOCK_COLOR), ("#0d1117", "#e6edf3"))
        self.assertEqual(agent._clock_family(["Arial", "segoe ui", "Roboto"]), "segoe ui", "Segoe UI on Windows")
        self.assertEqual(agent._clock_family(["Arial"]), "Arial")
        self.assertEqual(agent._clock_family([]), "TkDefaultFont")

    def test_clock_requests_are_shown_and_closed_like_an_image(self):
        shown = []
        with patch.object(agent, "_show_clock", lambda root, profile: shown.append(profile["id"])), \
                patch.object(agent, "_show_image", lambda *a: self.fail("not an image file")):
            agent.handle_request(None, None, None, {"kind": "image", "id": "uhr", "path": "clock:", "stamp": "s1"})
            self.assertEqual((agent._shown_image, agent._shown_image_stamp), ("uhr", "s1"))
            agent.handle_request(None, None, None, {"kind": "clock", "id": "uhrzeit", "path": "clock:"})
        self.assertEqual(shown, ["uhr", "uhrzeit"])
        hidden = []
        with patch.object(agent, "_hide_all", lambda root: hidden.append(True)), \
                patch.object(agent, "_hide_document", return_value=False):
            agent.handle_request(None, None, None, {"kind": "close", "id": "uhrzeit"})
        self.assertEqual(hidden, [True])

    def test_the_clock_keeps_running_maximised_or_minimised(self):
        scheduled = []
        canvas = SimpleNamespace(itemconfigure=lambda *a, **k: None)

        class Root:
            state_now = "zoomed"

            def pack_slaves(self):
                return [canvas]

            def state(self):
                return self.state_now

            def after(self, ms, *args):
                scheduled.append(ms)
                return "job"

        root = Root()
        saved = dict(agent._clock)
        try:
            agent._clock.update(canvas=canvas, items=list(range(8)), place=(1, False, 640, 360, 0, 0), ticks=0)
            for state in ("zoomed", "iconic", "normal"):
                root.state_now = state
                agent._clock_tick(root)
            self.assertEqual(len(scheduled), 3, "maximised or minimised it keeps ticking")
            root.state_now = "withdrawn"
            agent._clock_tick(root)
            self.assertEqual((len(scheduled), agent._clock["place"]), (3, None), "hidden: it stops")
        finally:
            agent._clock.clear()
            agent._clock.update(saved)

    def test_a_real_clock_window_ticks_on_the_second(self):
        try:
            root = tkinter.Tk()
        except tkinter.TclError:
            self.skipTest("no display here")
        root.withdraw()
        profile = {"id": "uhr", "monitor": 1, "fullscreen": False}
        try:
            with patch.object(agent, "_song_window", return_value=(640, 360, 10, 10)), \
                    patch.object(agent.os, "name", "posix"):
                agent._show_clock(root, profile)
                canvas = agent._clock["canvas"]
                text = "".join(canvas.itemcget(item, "text") for item in agent._clock["items"])
                self.assertRegex(text, r"^\d\d:\d\d:\d\d$")
                self.assertEqual(canvas.cget("background"), "#0d1117")
                self.assertEqual(canvas.itemcget(agent._clock["items"][0], "fill"), "#e6edf3")
                self.assertIsNotNone(agent._clock["job"], "the next second is scheduled")
                agent._show_clock(root, profile)  # shown again where it runs: nothing redone
                font = agent._clock_layout(root, 1000, 400)  # resized (a framed window maximised)
                self.assertEqual(font[2], "bold")
                self.assertLessEqual(-font[1], 400 * 0.6, "never taller than the window allows")
                xs = [canvas.coords(item)[0] for item in agent._clock["items"]]
                self.assertTrue(0.38 * 1000 < xs[-1] - xs[0] < 0.5 * 1000, "the line about half the width")
                self.assertAlmostEqual((xs[0] + xs[-1]) / 2, 500, delta=4, msg="centred again")
                root.withdraw()  # a song's "hide" took the window away
                agent._show_clock(root, profile)
                self.assertEqual(root.state(), "normal", "shown again, not taken for still on screen")
                agent._hide_all(root)
                self.assertEqual((agent._clock["job"], agent._clock["place"]), (None, None), "stops when hidden")
        finally:
            agent._stop_clock(root)
            agent._clock.update(canvas=None, items=[])
            root.destroy()


class FakeAgents:
    """/info with or without the features, /display answering like the agent."""

    def __init__(self, features=("clock", "web"), clock_answer=False):
        self.calls, self.features, self.clock_answer = [], features, clock_answer

    def post(self, url, _token, payload, _timeout):
        path = "/" + url.split("/", 3)[3]
        self.calls.append((path, payload))
        if path == "/info":
            answer = {"ok": True, "version": "1.2.1-999"}
            if self.features is not None:
                answer["features"] = list(self.features)
            return answer
        if path == "/display":
            return {"ok": True, **({"clock": True} if self.clock_answer else {})}
        return {"ok": True}

    def displays(self):
        return [payload for path, payload in self.calls if path == "/display"]


class ServiceTests(unittest.TestCase):
    def test_the_clock_goes_only_to_an_agent_that_knows_it(self):
        old = FakeAgents(features=None)
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", old.post):
            answer = client.post("/desktop/uhr/open")
            self.assertEqual(answer.status_code, 409)
            self.assertIn("kennt die eigene Uhr noch nicht", answer.json()["reason"])
            self.assertIn("UPDATE", answer.json()["reason"])
            self.assertEqual(old.displays(), [], "nothing sent to an old agent")
            web = client.post("/desktop/seite/open")
            self.assertIn("Webseiten", web.json()["reason"])
        new = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", new.post):
            self.assertTrue(client.post("/desktop/uhr/open").json()["ok"])
            sent = new.displays()[0]
            self.assertEqual((sent["kind"], sent["path"], sent["monitor"]), ("image", "clock:", 2))
            client.post("/desktop/uhr/open")
            self.assertEqual([p for p, _ in new.calls].count("/info"), 1, "the answer is remembered a while")

    def test_the_uhrzeit_shortcut_becomes_the_own_clock(self):
        agents = FakeAgents(clock_answer=True)
        with app_client(PROFILES, env=ENV) as (client, folder), patch("app.display_agent._post", agents.post):
            with self.assertLogs("mixer.actions", "INFO") as logs:
                self.assertTrue(client.post("/desktop/uhrzeit/open").json()["ok"])
            self.assertIn("switched to the own clock", "\n".join(logs.output))
            profile = client.app.state.cfg.desktop_display.profiles["uhrzeit"]
            self.assertEqual((profile.path, profile.kind, profile.target_ip, profile.monitor, profile.fullscreen),
                             ("clock:", "image", BEAMER_PC, 2, True))
            self.assertIn("clock:", (folder / "config.yaml").read_text(encoding="utf-8"))
        plain = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", plain.post):
            client.post("/desktop/uhrzeit/open")
            self.assertEqual(client.app.state.cfg.desktop_display.profiles["uhrzeit"].path, UHR_URL,
                             "another page stays a link (it opens in the browser window)")

    def test_a_refused_shortcut_says_why(self):
        import urllib.error

        def post(url, _token, payload, _timeout):
            if url.endswith("/display"):
                raise urllib.error.HTTPError(url, 422, "x", {}, __import__("io").BytesIO(
                    b'{"ok": false, "reason": "the shortcut holds no http(s) link"}'))
            return {"ok": True}

        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", post):
            answer = client.post("/desktop/uhrzeit/open")
            self.assertEqual(answer.status_code, 422)
            self.assertIn("zeigt auf keine Webseite", answer.json()["reason"])

    def test_profiles_with_the_clock_or_a_link(self):
        with app_client(PROFILES, env=ENV) as (client, _folder):
            clock = {"id": "uhr2", "title": "Uhr 2", "path": "clock:", "target_ip": BEAMER_PC, "monitor": 2}
            self.assertEqual(client.post("/desktop/profiles", json=clock).status_code, 200)
            self.assertEqual(client.app.state.cfg.desktop_display.profiles["uhr2"].kind, "image")
            # The clock on several monitors: one clock window on each (app/monitors.py).
            several = client.post("/desktop/profiles", json={**clock, "id": "uhr3", "monitors": [1, 2]})
            self.assertEqual(several.status_code, 200, several.text)
            link = {"id": "web2", "title": "Web", "path": "https://example.org/x", "target_ip": BEAMER_PC}
            self.assertEqual(client.post("/desktop/profiles", json=link).status_code, 200)
            self.assertEqual(client.app.state.cfg.desktop_display.profiles["web2"].kind, "file")
            spot = client.post("/desktop/profiles", json={**link, "id": "web3", "mission_spotlight": True})
            self.assertEqual(spot.status_code, 400)

    def test_a_step_can_open_a_link_through_its_desktop_key(self):
        from app.row_files import parse_via, via_error

        self.assertEqual(parse_via("via:seite|https://example.org/a"), ("seite", "https://example.org/a"))
        self.assertIsNotNone(via_error("via:seite|javascript:alert(1)"))
        agents = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            item = client.post("/program/items", json={"time": "10:00", "title": "Live", "person": "", "group": "",
                                                       "desktop": ["via:seite|https://example.org/stream"]}).json()
            self.assertTrue(item["ok"], item)
            played = client.post(f"/program/items/{item['item']['id']}/play").json()
            self.assertTrue(played["ok"], played)
            sent = agents.displays()[0]
            self.assertEqual((sent["kind"], sent["path"], sent["monitor"]), ("file", "https://example.org/stream", 2))


if __name__ == "__main__":
    unittest.main()
