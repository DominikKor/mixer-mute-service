"""Every visible source on several monitors of its PC (app/monitors.py, the
display agent's "several monitors"): saving per type, what the service
sends to a new and to an older agent, one mpv / browser / clock window per
monitor in the agent, sound only once, close and media dock acting on all.

Agents, players, browsers and windows are faked; nothing is started and no
device is contacted."""

import ctypes
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from app import monitors
from app.config import DesktopProfileConfig
from app.desktop_profiles import ProfileEditError, validate_profile
from desktop_agent import webpage
from tests.helpers import app_client, require_tk

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

BEAMER_PC = "192.168.188.11"
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}
PROFILES = (
    "desktop_display:\n  enabled: true\n  profiles:\n"
    f"    film:\n      title: Film\n      kind: file\n      path: 'D:\\Videos\\Intro.mp4'\n"
    f"      target_ip: {BEAMER_PC}\n      monitors: [1, 2, 3]\n"
    f"    seite:\n      title: Seite\n      kind: file\n      path: 'https://example.org/live'\n"
    f"      target_ip: {BEAMER_PC}\n      monitors: [1, 2]\n"
    f"    uhr:\n      title: Uhr\n      kind: image\n      path: 'clock:'\n      target_ip: {BEAMER_PC}\n"
    f"      monitors: [2, 3]\n"
    f"    qr:\n      title: QR\n      kind: image\n      path: 'C:\\Bilder\\qr.png'\n      target_ip: {BEAMER_PC}\n"
    f"      monitors: [1, 2]\n"
    f"    spot:\n      title: Spotlight\n      kind: file\n      path: ''\n      mission_spotlight: true\n"
    f"      target_ip: {BEAMER_PC}\n      monitors: [1, 2]\n"
    f"    einer:\n      title: Einer\n      kind: file\n      path: 'D:\\Videos\\Intro.mp4'\n"
    f"      target_ip: {BEAMER_PC}\n      monitor: 2\n"
)


def profile(**fields):
    return DesktopProfileConfig(**{"title": "K", "kind": "file", "path": r"C:\x\a.mp4", "monitors": [1, 2],
                                   **fields})


class SavingTests(unittest.TestCase):
    def test_every_visible_type_may_have_several_monitors(self):
        for fields in ({"kind": "image", "path": r"C:\x\a.png"}, {"path": r"C:\x\a.pdf"},
                       {"path": r"C:\x\Folien.pptx"}, {"path": r"C:\x\a.mp4"}, {"path": r"C:\x\a.MKV"},
                       {"path": "https://example.org/x"}, {"path": r"C:\x\Uhr.url"},
                       {"kind": "image", "path": "clock:"}, {"path": "", "mission_spotlight": True},
                       {"kind": "image", "path": "", "mission_spotlight": True}, {"path": r"C:\x\Intro*"}):
            with self.subTest(fields):
                validate_profile(profile(**fields))

    def test_one_window_sources_keep_one_monitor(self):
        for fields, reason in (({"kind": "program", "path": r"C:\x\obs.exe"}, "programs"),
                               ({"kind": "audio", "path": r"C:\x\a.mp3"}, "audio"),
                               ({"kind": "image", "path": "bible:"}, "Bible"),
                               ({"path": r"C:\x\Notiz.txt"}, "Windows app")):
            with self.subTest(fields), self.assertRaises(ProfileEditError) as caught:
                validate_profile(profile(**fields))
            self.assertIn(reason, str(caught.exception))

    def test_what_needs_a_new_agent(self):
        self.assertEqual([monitors.needs_feature(monitors.content(kind, path)) for kind, path in (
            ("image", r"C:\a.png"), ("file", r"C:\a.pdf"), ("file", r"C:\a.mp4"), ("file", "https://x.org/"),
            ("image", "clock:"), ("file", r"C:\a\01*"))], [False, False, True, True, True, True])

    def test_the_dialog_saves_a_video_on_three_monitors(self):
        with app_client("", env=ENV) as (client, folder):
            body = {"id": "intro", "title": "Intro", "type": "path", "path": r"D:\Videos\Intro.mp4",
                    "target_ip": BEAMER_PC, "monitor": 1, "monitors": [3, 1, 2], "fullscreen": True,
                    "position": "top-left"}
            self.assertEqual(client.post("/desktop/profiles", json=body).status_code, 200)
            self.assertIn("monitors: [1, 2, 3]", (folder / "config.yaml").read_text(encoding="utf-8"))
            clock = {**body, "id": "uhr", "type": "clock", "path": ""}
            self.assertEqual(client.post("/desktop/profiles", json=clock).status_code, 200)


class FakeAgents:
    """/info with or without "monitors", /display and /audio answering like the agent."""

    def __init__(self, features=("clock", "web", "monitors")):
        self.calls, self.features = [], features

    def post(self, url, _token, payload, _timeout):
        path = "/" + url.split("/", 3)[3]
        self.calls.append((path, payload))
        if path == "/info":
            return {"ok": True, "version": "1.2.1-999", "features": list(self.features)}
        return {"ok": True}

    def displays(self):
        return [payload for path, payload in self.calls if path == "/display"]


class ServiceTests(unittest.TestCase):
    def test_a_new_agent_gets_every_monitor(self):
        agents = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            for key, expected in (("film", [1, 2, 3]), ("seite", [1, 2]), ("uhr", [2, 3]), ("qr", [1, 2])):
                answer = client.post(f"/desktop/{key}/open").json()
                self.assertTrue(answer["ok"], answer)
                self.assertNotIn("warning", answer)
                sent = agents.displays()[-1]
                self.assertEqual((sent["monitor"], sent["monitors"]), (expected[0], expected), key)
            client.post("/desktop/einer/open")
            self.assertNotIn("monitors", agents.displays()[-1], "one monitor: as before")

    def test_an_older_agent_gets_the_first_monitor_and_a_warning(self):
        old = FakeAgents(features=("clock", "web"))
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", old.post):
            for key, first in (("film", 1), ("seite", 1), ("uhr", 2)):
                answer = client.post(f"/desktop/{key}/open").json()
                self.assertTrue(answer["ok"], answer)
                self.assertNotIn("monitors", old.displays()[-1], key)
                self.assertEqual(old.displays()[-1]["monitor"], first)
                self.assertIn(f"Nur auf Monitor {first} gezeigt", answer["warning"])
                self.assertIn("UPDATE", answer["warning"])
            infos = len([p for p, _ in old.calls if p == "/info"])
            answer = client.post("/desktop/qr/open").json()
            self.assertEqual(old.displays()[-1]["monitors"], [1, 2], "images: every agent knows them")
            self.assertNotIn("warning", answer)
            self.assertEqual(len([p for p, _ in old.calls if p == "/info"]), infos, "not asked for an image")

    def test_mission_spotlight_on_several_monitors(self):
        agents = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            self.assertEqual(client.put("/desktop/spotlight", json={"folder": r"I:\Spot"}).status_code, 200)
            self.assertTrue(client.post("/desktop/spot/open").json()["ok"])
            sent = agents.displays()[-1]
            self.assertTrue(sent["path"].endswith("*"))
            self.assertEqual(sent["monitors"], [1, 2], "the agent finds the week's file and shows it on both")

    def test_a_row_step_uses_the_keys_monitors(self):
        from app.actions import run_via
        from app.row_files import start_id

        agents = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            request = type("Request", (), {"app": client.app})()
            import asyncio

            result, status = asyncio.run(run_via(request, r"via:seite|D:\Videos\Predigt.mp4"))
            self.assertEqual(status, 200, result)
            sent = agents.displays()[-1]
            self.assertEqual((sent["id"], sent["monitors"]), (start_id("seite", r"D:\Videos\Predigt.mp4"), [1, 2]))
            asyncio.run(run_via(request, r"via:seite|D:\Texte\Notiz.txt"))
            self.assertNotIn("monitors", agents.displays()[-1], "opens in its Windows app: one window")
        old = FakeAgents(features=())
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", old.post):
            request = type("Request", (), {"app": client.app})()
            result, _status = asyncio.run(run_via(request, r"via:film|D:\Videos\Predigt.mp4"))
            self.assertNotIn("monitors", old.displays()[-1])
            self.assertIn("Nur auf Monitor 1", result["warning"])


class WebFolderTests(unittest.TestCase):
    def test_each_monitor_has_its_own_folder_and_no_prefix_matches(self):
        base = Path("C:/agent/browser")
        first = webpage.profile_folder(base, "uhr")
        second = webpage.profile_folder(base, "uhr--abc", 2)
        self.assertEqual((first.name, second.name), ("uhr", "uhr.m2"))
        self.assertNotEqual(second, webpage.profile_folder(base, "uhr-m2"))
        self.assertNotEqual(second, webpage.profile_folder(base, "uhr_m2"))
        line = f'msedge.exe --user-data-dir="{second}" --kiosk'
        self.assertTrue(webpage.uses_folder(line, second))
        self.assertFalse(webpage.uses_folder(line, first), "the key's own folder is not the second monitor's")
        self.assertFalse(webpage.uses_folder(f'msedge.exe --user-data-dir="{first}"', second))

    def test_only_the_first_browser_plays_sound(self):
        command = webpage.browser_command("edge.exe", "edge", "https://x.org/", (0, 0, 10, 10), True,
                                          Path("C:/b/k.m2"), muted=True)
        self.assertIn("--mute-audio", command)
        self.assertNotIn("--mute-audio", webpage.browser_command("edge.exe", "edge", "https://x.org/",
                                                                 (0, 0, 10, 10), True, Path("C:/b/k")))


class Process:
    """A started player or browser that runs until it is ended."""

    count = 100

    def __init__(self, command=None, **_kwargs):
        Process.count += 1
        self.pid, self.command, self.done = Process.count, command, threading.Event()

    @property
    def ended(self):
        return self.done.is_set()

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.done.set()

    kill = terminate

    def wait(self, timeout=None):
        """Until it ends (as a real process: the agent's watcher waits here)."""
        if not self.done.wait(timeout):
            raise subprocess.TimeoutExpired("fake", timeout)
        return 0


def end_watched_players():
    """Every player still registered ends and the watcher threads finish:
    none outlives the test (a thread ending later could free a test's Tk
    window outside the Tk thread)."""
    if tkinter is None:
        return
    with agent._opened_lock:
        running = [*agent._video_processes.values(), *(p for ps in agent._mirror_processes.values() for p in ps)]
    for process in running:
        process.terminate()
    for thread in threading.enumerate():
        if thread.name.startswith("video-"):
            thread.join(2)


class FakeIpc:
    """mpv's control channel: the first answers with its place, all note their commands."""

    sent = {}
    places = {}

    def __init__(self, address):
        self.address = address

    def connect(self, _process, _timeout):
        pass

    def command(self, *args):
        FakeIpc.sent.setdefault(self.address, []).append(args)
        if args[0] == "get_property":
            return {"time-pos": FakeIpc.places.get(self.address, 0.0), "duration": 300.0, "pause": False,
                    "eof-reached": False, "media-title": "Intro"}.get(args[1])
        return None

    def close(self):
        pass


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class AgentPlayerTests(unittest.TestCase):
    def setUp(self):
        self.reset()

    def tearDown(self):
        self.reset()

    def reset(self):
        end_watched_players()
        for table in (agent._video_processes, agent._video_ipc, agent._mirror_processes, agent._mirror_ipc,
                      agent._opened_windows, agent._unknown_windows, agent._cancelled, agent._closes,
                      agent._opened_stamps, agent._launching, agent._media_busy):
            table.clear()
        FakeIpc.sent, FakeIpc.places = {}, {}

    def launch_video(self, monitors, remember=None):
        started = []

        def popen(command, **kwargs):
            started.append(Process(command))
            return started[-1]

        addresses = iter(f"/tmp/mpv-{n}" for n in range(10))
        video = {"id": "film", "title": "Film", "monitor": monitors[0], "monitors": monitors, "fullscreen": True,
                 "position": "top-left"}
        synced = []
        with patch.object(agent, "mpv_screen", side_effect=lambda m: (m + 10, f"\\\\.\\DISPLAY{m}")), \
                patch.object(agent, "agent_log_directory", return_value=Path(tempfile.gettempdir())), \
                patch.object(agent, "_ipc_address", side_effect=lambda: next(addresses)), \
                patch.object(agent, "_allow_foreground"), patch.object(agent, "_close_remembered"):
            agent._launch_video("mpv.exe", Path("D:/Videos/Intro.mp4"), video, set(), popen=popen,
                                remember=remember or (lambda *args, **kwargs: None), sync=synced.append)
        return started, synced

    def test_one_mpv_per_monitor_and_sound_only_once(self):
        started, synced = self.launch_video([1, 2, 3])
        self.assertEqual(len(started), 3)
        screens = [[arg for arg in p.command if arg.startswith("--screen=")] for p in started]
        self.assertEqual(screens, [["--screen=11"], ["--screen=12"], ["--screen=13"]])
        self.assertEqual(["--no-audio" in p.command for p in started], [False, True, True])
        self.assertIs(agent._video_processes["film"], started[0])
        self.assertEqual(agent._mirror_processes["film"], started[1:])
        self.assertEqual(agent._video_ipc["film"][:2], (started[0], "/tmp/mpv-0"))
        self.assertEqual([address for _p, address in agent._mirror_ipc["film"]], ["/tmp/mpv-1", "/tmp/mpv-2"])
        self.assertEqual(synced, ["film"], "the copies go to the first one's place once started")
        again, _ = self.launch_video([1, 2, 3])
        self.assertTrue(all(p.ended for p in started), "a new start ends every earlier mpv")
        self.assertFalse(any(p.ended for p in again))

    def test_a_single_monitor_stays_as_before(self):
        started, synced = self.launch_video([2])
        self.assertEqual((len(started), synced), (1, []))
        self.assertNotIn("--no-audio", started[0].command)
        self.assertNotIn("film", agent._mirror_processes)

    def test_close_ends_every_instance_and_ignores_late_ones(self):
        started, _ = self.launch_video([1, 2])
        with patch.object(agent, "_window_process_id", return_value=0):
            closed = agent._close_profile_windows("film")
        self.assertEqual(closed, 2)
        self.assertTrue(all(p.ended for p in started))
        self.assertNotIn("film", agent._mirror_processes)
        self.assertNotIn("film", agent._mirror_ipc)
        late = Process()
        before = agent._close_count("film") - 1
        self.assertFalse(agent._register_process("film", late, True, before), "started before the close")
        self.assertTrue(late.ended)

    def test_media_dock_acts_on_every_monitor(self):
        started, _ = self.launch_video([1, 2])
        FakeIpc.places["/tmp/mpv-0"] = 42.5
        status, answer = agent.media_command({"action": "pause", "id": "film"}, ipc_factory=FakeIpc,
                                             window_pid=lambda hwnd: 0)
        self.assertEqual(status, 200, answer)
        self.assertIn(("set_property", "pause", True), FakeIpc.sent["/tmp/mpv-0"])
        mirror = FakeIpc.sent["/tmp/mpv-1"]
        self.assertIn(("seek", 42.5, "absolute"), mirror, "the copy goes to the first one's place")
        self.assertIn(("set_property", "pause", False), mirror, "and its state (the fake stays playing)")
        FakeIpc.sent = {}
        agent.media_command({"action": "seek", "id": "film", "seconds": 10}, ipc_factory=FakeIpc,
                            window_pid=lambda hwnd: 0)
        self.assertIn(("seek", 10, "relative"), FakeIpc.sent["/tmp/mpv-0"])
        self.assertTrue(any(c[0] == "seek" and c[2] == "absolute" for c in FakeIpc.sent["/tmp/mpv-1"]))
        listed = agent.media_command({"action": "list"}, ipc_factory=FakeIpc, window_pid=lambda hwnd: 0)[1]
        self.assertEqual([entry["id"] for entry in listed["media"]], ["film"], "one line in the dock")
        with patch.object(agent, "requests"), patch.object(agent, "CLOSE_REPLY_SECONDS", 0.01), \
                patch.object(agent, "_window_process_id", return_value=0):
            status, answer = agent.media_command({"action": "stop", "id": "film"}, ipc_factory=FakeIpc,
                                                 window_pid=lambda hwnd: 0)
        self.assertEqual((status, answer["stopped"]), (200, True))
        self.assertTrue(all(p.ended for p in started), "stop ends the copies too")

    def test_one_browser_per_monitor_with_own_folders(self):
        calls = []

        def launch(browser, kind, url, page, before, **kwargs):
            calls.append((kwargs["monitor"], kwargs["mirror"], kwargs["end_earlier"]))

        page = {"id": "seite", "title": "Seite", "monitor": 1, "monitors": [1, 3], "fullscreen": True}
        earlier = Process()
        agent._mirror_processes["seite"] = [earlier]
        with patch.object(agent, "_close_remembered"):
            agent._launch_web_on_monitors("edge.exe", "edge", "https://x.org/", page, set(), launch=launch)
        self.assertEqual(sorted(calls), [(1, False, False), (3, True, False)])
        self.assertTrue(earlier.ended, "the earlier start ends once, before")

        started = []
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(agent, "web_profile_directory", return_value=Path(folder)), \
                patch.object(agent, "_allow_foreground"):
            agent._launch_web("edge.exe", "edge", "https://x.org/", page, set(),
                              popen=lambda command, **kw: started.append(Process(command)) or started[-1],
                              remember=lambda *args, **kwargs: None, bounds_of=lambda m: (1920 * (m - 1), 0, 1920 * m, 1080),
                              leftovers=lambda folder: [], end=lambda pids: [], monitor=3, mirror=True,
                              end_earlier=False)
            self.assertTrue(any(arg == f"--user-data-dir={Path(folder) / 'seite.m3'}" for arg in started[0].command))
        self.assertIn("--mute-audio", started[0].command)
        self.assertIn("--window-position=3840,0", started[0].command)
        self.assertEqual(agent._mirror_processes["seite"], [started[0]])
        self.assertNotIn("seite", agent._video_processes, "a copy is never the first monitor's")

    def test_display_requests_with_monitors(self):
        base = {"id": "k", "title": "K", "args": [], "fullscreen": True, "monitor": 1, "monitors": [1, 2],
                "position": "top-left"}
        for kind, path in (("file", r"C:\a.mp4"), ("file", "https://x.org/"), ("image", "clock:"),
                           ("file", r"C:\a\01*"), ("image", r"C:\a.png")):
            self.assertTrue(agent._valid_monitors({**base, "kind": kind, "path": path}), (kind, path))
        self.assertFalse(agent._valid_monitors({**base, "kind": "program", "path": r"C:\a.exe"}))
        self.assertIn("monitors", agent.FEATURES)


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class AgentClockTests(unittest.TestCase):
    def test_one_clock_window_per_monitor_closed_together(self):
        try:
            root = tkinter.Tk()
        except tkinter.TclError:
            self.skipTest("no display here")
        root.withdraw()
        windows = {1: (640, 360, 0, 0), 2: (640, 360, 700, 0), 3: (640, 360, 1400, 0)}
        profile = {"id": "uhr", "monitor": 1, "monitors": [1, 2, 3], "fullscreen": False}
        try:
            with patch.object(agent, "_song_window", side_effect=lambda m, full: windows[m]), \
                    patch.object(agent.os, "name", "posix"):
                agent._show_clock(root, profile)
                self.assertEqual([w.monitor for w in agent._mirrors], [2, 3])
                self.assertTrue(all(w.state() == "normal" for w in agent._mirrors))
                agent._clock_draw(0.0)
                texts = [[w.clock_canvas.itemcget(i, "text") for i in w.clock_items] for w in agent._mirrors]
                main = [agent._clock["canvas"].itemcget(i, "text") for i in agent._clock["items"]]
                self.assertTrue(all(text == main for text in texts), "the same time on every monitor")
                kept = list(agent._mirrors)
                agent._show_clock(root, profile)
                self.assertEqual(agent._mirrors, kept, "shown again: the windows stay")
                agent._show_clock(root, {**profile, "monitors": [1, 2]})
                self.assertEqual([w.monitor for w in agent._mirrors], [2])
                windll = Mock()
                windll.user32.SetWindowPos.return_value = 1
                with patch.object(agent, "monitor_bounds", return_value=(0, 0, 640, 360)), \
                        patch.object(agent, "monitor_work_area", return_value=(0, 0, 640, 360)), \
                        patch.object(ctypes, "windll", windll, create=True), tempfile.TemporaryDirectory() as folder:
                    image = Path(folder) / "qr.png"
                    from PIL import Image
                    Image.new("RGB", (8, 8)).save(image)
                    agent._show_image(root, agent.tk.Label(root),
                                      {"id": "qr", "path": str(image), "monitor": 1, "monitors": [1, 2],
                                       "fullscreen": False, "position": "center"})
                    self.assertTrue(all(hasattr(w, "image_label") for w in agent._mirrors),
                                    "an image never draws into the clock's windows")
                agent._show_clock(root, profile)
                agent._hide_all(root)
                self.assertEqual(agent._mirrors, [], "hidden on every monitor")
                self.assertEqual(agent._clock["place"], None)
        finally:
            agent._stop_clock(root)
            agent._close_mirrors()
            agent._clock.update(canvas=None, items=[])
            root.destroy()


if __name__ == "__main__":
    unittest.main()
