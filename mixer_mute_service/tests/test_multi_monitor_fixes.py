"""Follow-ups to "several monitors" in the display agent and the song window.

Verifies: when the first monitor's mpv (sound, media dock) ends by itself,
its muted copies end too (by its watcher, and by the dock's next look), a
newer start keeps its own copies; only the first instance takes the
foreground (video and web), a web copy is never brought to the front; a
close during a web start on several monitors ends every instance, the first
monitor's too; one monitor failing to start leaves the others playing;
old browser folders are cleaned up once per start, keeping every monitor's
folder; each mpv has its own log; a missing further monitor is skipped for
the clock and images, the others still show it; song monitors take the
agent's range (1 to 5), and a current agent refusing a further monitor's
value (422) gets the slide on its first monitor without being taken for an
old agent.

Players, browsers, windows and agents are faked; nothing is started and no
device is contacted.

Run from mixer_mute_service:  python -m tests.test_multi_monitor_fixes
"""

import gc
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import songs
from app.config import MAX_DESKTOP_MONITORS
from app.songs import SongService, SongTarget
from desktop_agent import webpage
from tests.helpers import require_tk
from tests.test_multi_monitor import FakeIpc, Process, end_watched_players

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

VIDEO = {"id": "film", "title": "Film", "monitor": 1, "monitors": [1, 2, 3], "fullscreen": True,
         "position": "top-left"}
PAGE = {"id": "seite", "title": "Seite", "monitor": 1, "monitors": [1, 2, 3], "fullscreen": True}


def until(condition, seconds=2.0):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if condition():
            return True
        time.sleep(0.01)
    return condition()


@unittest.skipIf(tkinter is None, "the desktop agent needs tkinter")
class AgentTests(unittest.TestCase):
    def setUp(self):
        self.reset()
        self.addCleanup(self.reset)

    def reset(self):
        end_watched_players()
        for table in (agent._video_processes, agent._video_ipc, agent._mirror_processes, agent._mirror_ipc,
                      agent._opened_windows, agent._unknown_windows, agent._cancelled, agent._closes,
                      agent._opened_stamps, agent._launching, agent._media_busy):
            table.clear()
        FakeIpc.sent, FakeIpc.places = {}, {}

    def launch_video(self, profile=VIDEO, watch=None, popen=None, screens=None, foreground=None):
        started = []

        def start(command, **kwargs):
            if popen is not None:
                popen(command)
            started.append(Process(command))
            return started[-1]

        addresses = iter(f"/tmp/mpv-{n}" for n in range(100))
        screen = screens or (lambda m: (m + 10, f"\\\\.\\DISPLAY{m}"))
        with patch.object(agent, "mpv_screen", side_effect=screen), \
                patch.object(agent, "agent_log_directory", return_value=Path("/logs")), \
                patch.object(agent, "_ipc_address", side_effect=lambda: next(addresses)), \
                patch.object(agent, "_allow_foreground", foreground or Mock()), \
                patch.object(agent, "_close_remembered"):
            agent._launch_video("mpv.exe", Path("D:/Videos/Intro.mp4"), profile, set(), popen=start,
                                remember=lambda *args, **kwargs: None, sync=lambda _id: 0, watch=watch)
        return started

    # -- the first mpv ends by itself ---------------------------------------
    def test_copies_end_when_the_first_mpv_ends(self):
        started = self.launch_video()
        self.assertEqual(len(agent._mirror_processes["film"]), 2)
        started[0].terminate()   # quit or crashed
        self.assertTrue(until(lambda: all(p.ended for p in started[1:])), "no copy plays on without control")
        self.assertNotIn("film", agent._mirror_processes)
        self.assertNotIn("film", agent._video_processes)
        listed = agent.media_command({"action": "list"}, ipc_factory=FakeIpc, window_pid=lambda hwnd: 0)[1]
        self.assertEqual(listed["media"], [])

    def test_the_media_dock_ends_copies_of_a_dead_first_mpv(self):
        started = self.launch_video(watch=lambda *args: None)   # no watcher: the dock's look is enough
        started[0].terminate()
        agent.media_command({"action": "list"}, ipc_factory=FakeIpc, window_pid=lambda hwnd: 0)
        self.assertTrue(all(p.ended for p in started))
        self.assertNotIn("film", agent._mirror_processes)

    def test_a_newer_start_keeps_its_own_copies(self):
        first = self.launch_video()
        again = self.launch_video()        # ends the earlier start, whose watcher then wakes
        self.assertTrue(until(lambda: all(p.ended for p in first)))
        time.sleep(0.05)
        self.assertFalse(any(p.ended for p in again), "the earlier watcher leaves the new start alone")
        self.assertEqual(agent._mirror_processes["film"], again[1:])
        with patch.object(agent, "_window_process_id", return_value=0):
            agent._close_profile_windows("film")   # closed: its watcher finds nothing to do
        self.assertTrue(until(lambda: all(p.ended for p in again)))

    def test_one_monitor_failing_leaves_the_others_playing(self):
        def popen(command):
            if "--screen=12" in command:
                raise OSError("mpv did not start")

        started = self.launch_video(popen=popen)
        self.assertEqual([[a for a in p.command if a.startswith("--screen=")] for p in started],
                         [["--screen=11"], ["--screen=13"]])
        self.assertEqual(agent._mirror_processes["film"], started[1:])

        def screens(monitor):
            if monitor == 3:
                raise RuntimeError("Display 3 not found")
            return monitor + 10, f"\\\\.\\DISPLAY{monitor}"

        started = self.launch_video(screens=screens)
        self.assertEqual(len(started), 2, "a missing further monitor is skipped")

    # -- focus, logs ---------------------------------------------------------
    def test_only_the_first_video_takes_the_foreground_and_each_has_its_own_log(self):
        foreground = Mock()
        started = self.launch_video(foreground=foreground)
        self.assertEqual(foreground.call_count, 1)
        logs = [next(a for a in p.command if a.startswith("--log-file=")) for p in started]
        self.assertEqual(logs, [f"--log-file={Path('/logs') / name}"
                                for name in ("mpv-video.log", "mpv-video-m2.log", "mpv-video-m3.log")])

    def launch_web(self, monitor, mirror, folder, remember, foreground, closes=None):
        return agent._launch_web("edge.exe", "edge", "https://x.org/", PAGE, set(),
                                 popen=lambda command, **kw: Process(command), remember=remember,
                                 bounds_of=lambda m: (1920 * (m - 1), 0, 1920 * m, 1080),
                                 leftovers=lambda folder: [], end=lambda pids: [], monitor=monitor, mirror=mirror,
                                 end_earlier=False, closes=closes)

    def test_a_web_copy_does_not_take_the_foreground(self):
        remember, foreground = Mock(), Mock()
        with tempfile.TemporaryDirectory() as folder, \
                patch.object(agent, "web_profile_directory", return_value=Path(folder)), \
                patch.object(agent, "_allow_foreground", foreground):
            self.launch_web(1, False, folder, remember, foreground)
            self.launch_web(2, True, folder, remember, foreground)
        self.assertEqual(foreground.call_count, 1)
        self.assertEqual([call.kwargs["front"] for call in remember.call_args_list], [True, False])

        brought = Mock()
        for front in (True, False):
            with patch.object(agent, "_remember_if_own", return_value=True), \
                    patch.object(agent, "_close_if_cancelled", return_value=False), \
                    patch.object(agent, "_web_on_monitor"), patch.object(agent, "_bring_to_front", brought):
                agent._remember_web_window("seite", 7, set(), (0, 0, 10, 10), True, find=lambda *a: 99,
                                           front=front)
        self.assertEqual(brought.call_count, 1, "only the first monitor's page comes to the front")

    # -- a close while a web page starts on several monitors -----------------
    def test_a_close_during_a_web_start_ends_every_instance(self):
        started, remember = [], Mock()
        closed = threading.Event()
        lock = threading.Lock()

        def launch(browser, kind, url, page, before, **kwargs):
            with lock:
                if not closed.is_set():   # POST /close while the browsers start
                    agent._close_profile_windows("seite", window_pid=lambda hwnd: 0)
                    closed.set()
            process = agent._launch_web(browser, kind, url, page, before,
                                        popen=lambda command, **kw: started.append(Process(command)) or started[-1],
                                        remember=remember, bounds_of=lambda m: (0, 0, 10, 10),
                                        leftovers=lambda folder: [], end=lambda pids: [], **kwargs)
            return process

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(agent, "web_profile_directory", return_value=Path(folder)), \
                patch.object(agent, "_allow_foreground"), patch.object(agent, "_close_remembered"):
            agent._launch_web_on_monitors("edge.exe", "edge", "https://x.org/", PAGE, set(), launch=launch)
        self.assertEqual(len(started), 3)
        self.assertTrue(all(p.ended for p in started), "the first monitor's browser too")
        self.assertNotIn("seite", agent._video_processes)
        self.assertNotIn("seite", agent._mirror_processes)
        remember.assert_not_called()

    def test_a_web_monitor_failing_leaves_the_others(self):
        def launch(browser, kind, url, page, before, **kwargs):
            if kwargs["monitor"] == 2:
                raise OSError("browser did not start")
            return f"browser on {kwargs['monitor']}"

        with tempfile.TemporaryDirectory() as folder, \
                patch.object(agent, "web_profile_directory", return_value=Path(folder)), \
                patch.object(agent, "_close_remembered"):
            results = agent._launch_web_on_monitors("edge.exe", "edge", "https://x.org/", PAGE, set(), launch=launch)
        self.assertEqual(results, ["browser on 1", None, "browser on 3"])

    def test_old_folders_are_cleaned_up_once_keeping_every_monitors(self):
        cleaned = []
        with tempfile.TemporaryDirectory() as name:
            base = Path(name)
            old = time.time() - webpage.FOLDER_KEEP_SECONDS - 60
            for folder in ("seite", "seite.m2", "seite.m3", "alt"):
                (base / folder).mkdir()
                os.utime(base / folder, (old, old))

            original = webpage.remove_stale_folders

            def remove(where, keep):
                cleaned.append(sorted(Path(k).name for k in keep))
                return original(where, keep)

            launched = []
            with patch.object(agent, "web_profile_directory", return_value=base), \
                    patch.object(agent.webpage, "remove_stale_folders", side_effect=remove), \
                    patch.object(agent, "_close_remembered"):
                agent._launch_web_on_monitors(
                    "edge.exe", "edge", "https://x.org/", PAGE, set(),
                    launch=lambda *args, **kwargs: launched.append(kwargs["clean_up"]))
            self.assertEqual(cleaned, [["seite", "seite.m2", "seite.m3"]], "once, before the starts")
            self.assertEqual(launched, [False, False, False])
            self.assertEqual(sorted(p.name for p in base.iterdir()), ["seite", "seite.m2", "seite.m3"])

    # -- clock and images: a missing further monitor -------------------------
    def test_clock_and_image_skip_a_missing_further_monitor(self):
        try:
            root = tkinter.Tk()
        except tkinter.TclError:
            self.skipTest("no display here")
        root.withdraw()
        self.addCleanup(gc.collect)   # freed here, on the Tk thread
        self.addCleanup(root.destroy)

        def window(monitor, _fullscreen):
            if monitor == 3:
                raise RuntimeError("Display 3 not found")
            return 640, 360, 700 * (monitor - 1), 0

        try:
            with patch.object(agent, "_song_window", side_effect=window), patch.object(agent.os, "name", "posix"):
                agent._show_clock(root, {"id": "uhr", "monitor": 1, "monitors": [1, 2, 3], "fullscreen": False})
                self.assertEqual([w.monitor for w in agent._mirrors], [2], "shown on the monitors there")
                self.assertIsNotNone(agent._clock["place"])
                with self.assertRaises(RuntimeError):   # the first one missing: as before
                    agent._show_clock(root, {"id": "uhr", "monitor": 3, "monitors": [3, 1], "fullscreen": False})
        finally:
            agent._stop_clock(root)
            agent._close_mirrors()
            agent._clock.update(canvas=None, items=[])

        def bounds(monitor):
            if monitor == 4:
                raise RuntimeError("Display 4 not found")
            return 0, 0, 100, 100

        placed = []
        label = agent.tk.Label(root)
        try:
            with patch.object(agent, "monitor_bounds", side_effect=bounds), \
                    patch.object(agent, "_show_image_on", side_effect=lambda w, _l, _p, m: placed.append(m)):
                agent._show_image(root, label, {"id": "qr", "path": "x.png", "monitor": 1, "monitors": [1, 2, 4],
                                                "fullscreen": False, "position": "center"})
            self.assertEqual(placed, [1, 2])
            self.assertEqual([w.monitor for w in agent._mirrors], [2])
        finally:
            agent._close_mirrors()

    # -- song monitors: one range on both sides ------------------------------
    def test_song_monitors_take_the_agents_range(self):
        self.assertEqual(songs.MAX_SONG_MONITOR_NUMBER, agent.MAX_MONITORS)
        self.assertEqual(MAX_DESKTOP_MONITORS, agent.MAX_MONITORS)
        self.assertLessEqual(songs.MAX_SONG_MONITORS - 1, agent.MAX_SONG_MIRRORS)
        target = SongTarget(ip="192.168.188.11", monitor=1, monitors=[4, agent.MAX_MONITORS])
        with self.assertRaises(ValueError):
            SongTarget(ip="192.168.188.11", monitor=1, monitors=[1, agent.MAX_MONITORS + 1])
        slide = {"action": "show", "monitor": target.monitors[0], "fullscreen": True, "text": "Eins", "title": "",
                 "copyright": "", "style": {"font": "Arial", "font_size": 60, "text_color": "#ffffff",
                                            "background_color": "#000000"},
                 "mirrors": [{"monitor": m} for m in target.monitors[1:]]}
        self.assertTrue(agent._valid_song_request(slide))
        beyond = {**slide, "mirrors": [{"monitor": agent.MAX_MONITORS + 1}]}
        self.assertFalse(agent._valid_song_request(beyond))
        self.assertTrue(agent._known_song_fields(beyond), "a value it refuses: 422, not 400 (old agent)")


def fake_request(service):
    cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))


class SongRefusalTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_refused_further_monitor_is_not_an_old_agent(self):
        service = SongService(Path(tempfile.mkdtemp()))
        service.songs = {"a.foil": {"title": "Lied", "copyright": "", "books": [],
                                    "slides": [{"key": "1", "text": "Eins"}, {"key": "2", "text": "Zwei"}]}}
        service.settings = service.settings.model_copy(update={"targets": [
            SongTarget(ip="192.168.188.11", monitor=1, monitors=[1, 2])]})
        calls = []

        async def current_agent(cfg, ip, path, payload, timeout=3.0):
            calls.append((path, payload))
            if path == "/song/metrics":
                return {"ok": True, "width": 1920, "height": 1080, "ref": 100, "widths": [60] * len(payload["chars"])}
            if path == "/song" and "mirrors" in payload:
                raise songs.AgentError("invalid song request", 502, agent_status=422)
            return {"ok": True, "action": payload["action"]}

        request = fake_request(service)
        with patch("app.display_agent.call", current_agent):
            answer = await songs.show_slide(request, "a.foil", 1)
            self.assertNotIn("failed", answer)
            shows = [p for path, p in calls if path == "/song"]
            self.assertIn("mirrors", shows[0])
            self.assertNotIn("mirrors", shows[-1], "the slide on its first monitor")
            self.assertEqual(shows[-1]["monitor"], 1)
            self.assertNotIn(("192.168.188.11", "song_level"), service.agent_memory, "not taken for an old agent")
            self.assertNotIn("note", service.screens()[0])
            calls.clear()
            await songs.song_next(request)
            self.assertIn("mirrors", [p for path, p in calls if path == "/song"][0], "the next slide tries again")


if __name__ == "__main__":
    unittest.main()
