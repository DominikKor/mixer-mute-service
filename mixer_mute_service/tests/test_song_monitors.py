"""The song window on several monitors of one PC (app/songs.py and the
display agent).

Verifies: a screen's "monitors" are sorted and unique, "monitor" is the
first, one monitor is stored and answered as before; every monitor gets its
own layout for its size (one size per song per monitor, at least the
readable minimum) in ONE /song request per PC ("mirrors"); next, previous,
black, the title slide and hide reach every monitor at once; an older agent
that refuses "mirrors" gets the first monitor only (remembered, one request
per step after that, a note on the screen), and saving the settings warns
when the agent does not know several song monitors. The agent checks
"mirrors" and opens, keeps and closes one window per further monitor.

The service tests replace display_agent.call (no request leaves the
process); the agent tests use the real Tk window (skip without a display)
with the Windows calls mocked.

Run from mixer_mute_service:  python -m tests.test_song_monitors
"""

import ctypes
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from app import slide_layout as L
from app import songs
from app.songs import SongService, SongSettings, SongTarget
from tests.helpers import require_tk

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

PC, OTHER = "192.168.188.11", "192.168.188.20"
VERSE = "Erste Zeile der Strophe\nZweite Zeile der Strophe\nDritte Zeile"
REFRAIN = "Kurzer Refrain"
SIZES = {(PC, 1): (1920, 1080), (PC, 2): (1024, 768), (PC, 3): (3840, 2160), (OTHER, 1): (1280, 720)}


def fake_request(service):
    cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))


def service_with(*targets):
    service = SongService(Path(tempfile.mkdtemp()))
    service.songs = {"a.foil": {"title": "Lied", "copyright": "(c) Test", "books": [],
                                "slides": [{"key": "1", "text": VERSE}, {"key": "2", "text": REFRAIN}]}}
    service.settings = service.settings.model_copy(update={"targets": list(targets)})
    return service


class Agents:
    """Display agents: each monitor has its own size (SIZES); ``old`` IPs
    refuse "mirrors" with 400 (an agent from before several song monitors)."""

    def __init__(self, old=()):
        self.calls, self.old = [], set(old)

    async def __call__(self, cfg, ip, path, payload, timeout=3.0):
        self.calls.append((ip, path, payload))
        if path == "/song/metrics":
            w, h = SIZES[(ip, payload["monitor"])]
            return {"ok": True, "width": w, "height": h, "ref": 100, "widths": [60] * len(payload["chars"])}
        if path == "/song" and ip in self.old and "mirrors" in payload:
            raise songs.AgentError("bad request", 502, agent_status=400)
        return {"ok": True, "action": payload["action"]}

    def shows(self, ip=None):
        return [p for i, path, p in self.calls if path == "/song" and ip in (None, i)]


class TargetTests(unittest.TestCase):
    def test_monitors_are_sorted_and_the_first_is_the_monitor(self):
        target = SongTarget(ip=PC, monitor=1, monitors=[3, 2, 3])
        self.assertEqual((target.monitor, target.monitors, target.all_monitors()), (2, [2, 3], [2, 3]))
        self.assertEqual(target.model_dump(), {"ip": PC, "monitor": 2, "monitors": [2, 3]})

    def test_one_monitor_is_stored_as_before(self):
        target = SongTarget(ip=PC, monitor=1, monitors=[3])
        self.assertEqual(target.model_dump(), {"ip": PC, "monitor": 3})
        self.assertEqual(SongTarget(ip=PC, monitor=2).model_dump(), {"ip": PC, "monitor": 2})

    def test_bad_monitors_are_refused(self):
        for monitors in ([0, 1], [1, 9], [1, 2, 3, 4, 5], [1, "x"]):
            with self.assertRaises(ValueError, msg=monitors):
                SongTarget(ip=PC, monitor=1, monitors=monitors)

    def test_every_monitor_is_a_display_of_its_own(self):
        settings = SongSettings(targets=[{"ip": PC, "monitor": 1, "monitors": [1, 2]}, {"ip": OTHER, "monitor": 1}])
        self.assertEqual([(t.ip, t.monitor) for t in settings.displays()], [(PC, 1), (PC, 2), (OTHER, 1)])
        self.assertEqual(len(settings.targets), 2)   # still one screen per PC

    def test_saved_and_loaded_again(self):
        folder = Path(tempfile.mkdtemp())
        service = SongService(folder)
        service.save_settings(SongSettings(targets=[{"ip": PC, "monitor": 2, "monitors": [2, 3]}]))
        loaded = SongService(folder).settings.targets[0]
        self.assertEqual((loaded.monitor, loaded.monitors), (2, [2, 3]))


class LayoutAndStepTests(unittest.IsolatedAsyncioTestCase):
    async def test_each_monitor_gets_a_layout_for_its_size(self):
        service = service_with(SongTarget(ip=PC, monitor=1, monitors=[1, 2, 3]), SongTarget(ip=OTHER, monitor=1))
        agents = Agents()
        with patch("app.display_agent.call", agents):
            await songs.show_slide(fake_request(service), "a.foil", 1)
            sizes = {}
            for slide in (1, 2):
                if slide == 2:
                    await songs.song_next(fake_request(service))
                body = agents.shows(PC)[-1]
                self.assertEqual(len(agents.shows(PC)), slide)              # one request per PC and step
                self.assertEqual((body["monitor"], [m["monitor"] for m in body["mirrors"]]), (1, [2, 3]))
                layouts = {1: body["layout"], **{m["monitor"]: m["layout"] for m in body["mirrors"]}}
                for monitor, layout in layouts.items():
                    self.assertEqual(tuple(layout["screen"]), SIZES[(PC, monitor)])
                    self.assertGreaterEqual(layout["px"], L.SLIDE_MIN_PX)
                    sizes.setdefault(monitor, set()).add(layout["px"])
                other = agents.shows(OTHER)[-1]
                self.assertNotIn("mirrors", other)                          # one monitor: as before
                self.assertEqual(tuple(other["layout"]["screen"]), SIZES[(OTHER, 1)])
                self.assertEqual(other["text"], body["text"])
        self.assertTrue(all(len(px) == 1 for px in sizes.values()), sizes)   # one size per song per monitor
        self.assertLess(next(iter(sizes[2])), next(iter(sizes[3])))         # a small monitor: smaller text
        asked = sorted({(ip, p["monitor"]) for ip, path, p in agents.calls if path == "/song/metrics"})
        self.assertEqual(asked, [(PC, 1), (PC, 2), (PC, 3), (OTHER, 1)])     # each monitor measured

    async def test_next_previous_black_title_and_hide_reach_every_monitor(self):
        service = service_with(SongTarget(ip=PC, monitor=2, monitors=[2, 3]))
        agents = Agents()
        request = fake_request(service)
        with patch("app.display_agent.call", agents):
            steps = (("title", lambda: songs.show_slide(request, "a.foil", 0)),
                     ("next", lambda: songs.song_next(request)),
                     ("prev", lambda: songs.song_prev(request)),
                     ("black", lambda: songs.song_blank(request)),
                     ("hide", lambda: songs.song_hide(request)))
            for name, step in steps:
                before = len(agents.shows())
                await step()
                sent = agents.shows()[before:]
                self.assertEqual(len(sent), 1, name)
                body = sent[0]
                if name == "hide":
                    self.assertEqual(body, {"action": "hide"})              # hides the main and its mirrors
                    continue
                self.assertEqual([m["monitor"] for m in body["mirrors"]], [3], name)
                if name == "black":
                    self.assertEqual(body["action"], "blank")
                    self.assertEqual(body["mirrors"], [{"monitor": 3}])
                else:
                    self.assertEqual(body["action"], "show", name)
                    self.assertEqual(tuple(body["mirrors"][0]["layout"]["screen"]), SIZES[(PC, 3)], name)
                    self.assertEqual(tuple(body["layout"]["screen"]), SIZES[(PC, 2)], name)
        texts = [p.get("text") for p in agents.shows()[:3]]
        self.assertEqual(texts[0], "Lied")       # the title slide
        self.assertEqual(texts[2], "Lied")       # back to it


class OldAgentTests(unittest.IsolatedAsyncioTestCase):
    async def test_an_old_agent_gets_the_first_monitor_and_it_is_remembered(self):
        service = service_with(SongTarget(ip=PC, monitor=1, monitors=[1, 2]), SongTarget(ip=OTHER, monitor=1))
        agents = Agents(old=[PC])
        request = fake_request(service)
        with patch("app.display_agent.call", agents):
            answer = await songs.show_slide(request, "a.foil", 1)
            self.assertNotIn("failed", answer)
            first, second = agents.shows(PC)
            self.assertIn("mirrors", first)
            self.assertNotIn("mirrors", second)
            self.assertEqual(second["monitor"], 1)
            self.assertIn("layout", second)                        # its own layout kept
            self.assertEqual("subtitle" in first, "subtitle" in second)   # only the mirrors dropped
            self.assertEqual(service.agent_memory[(PC, "song_level")][0], songs.LEVEL_ONE_MONITOR)
            await songs.song_next(request)
        self.assertEqual(len(agents.shows(PC)), 3)                  # remembered: one request
        self.assertNotIn("mirrors", agents.shows(PC)[-1])
        self.assertNotIn((OTHER, "song_level"), service.agent_memory)
        screens = {s["ip"]: s for s in service.screens()}
        self.assertIn("nur Monitor 1", screens[PC]["note"])
        self.assertIn("UPDATE", screens[PC]["note"])
        self.assertNotIn("note", screens[OTHER])
        self.assertEqual(screens[PC]["monitors"], [1, 2])
        self.assertNotIn("monitors", screens[OTHER])

    async def test_saving_warns_when_the_agent_does_not_know_several_monitors(self):
        service = service_with(SongTarget(ip=PC, monitor=1))
        request = fake_request(service)
        asked = []

        async def missing(_request, ip, feature):
            asked.append((ip, feature))
            return "Der Display Service auf Anzeige PC (Version 1.0) kennt das noch nicht; bitte über UPDATE aktualisieren."

        with patch("app.display_agent.call", Agents()), patch("app.agent_features.missing_reason", missing):
            answer = await songs.set_song_settings(request, {"targets": [
                {"ip": PC, "monitor": 1, "monitors": [1, 2]}, {"ip": OTHER, "monitor": 1}]})
            self.assertTrue(answer["ok"], answer)
            self.assertEqual(asked, [(PC, songs.SONG_MONITORS_FEATURE)])   # only the PC with several
            self.assertEqual(len(answer["warnings"]), 1)
            self.assertIn("Bis dahin nur Monitor 1", answer["warnings"][0])
            self.assertEqual(answer["settings"]["targets"][0]["monitors"], [1, 2])

            asked.clear()
            answer = await songs.set_song_settings(request, {"targets": [{"ip": PC, "monitor": 2}]})
            self.assertNotIn("warnings", answer)
            self.assertEqual(asked, [])


LAYOUT = {"lines": ["Eins"], "px": 60.0, "screen": [1024, 768], "title_px": 50.0}


@unittest.skipIf(tkinter is None, "this Python has no tkinter; the desktop agent needs it")
class AgentTests(unittest.TestCase):
    def slide(self, **extra):
        return {"action": "show", "monitor": 1, "fullscreen": False, "text": "Eins", "title": "", "copyright": "",
                "style": {"font": "Arial", "font_size": 60, "text_color": "#ffffff", "background_color": "#000000"},
                **extra}

    def test_the_agent_knows_several_song_monitors(self):
        self.assertIn("song_monitors", agent.FEATURES)

    def test_mirrors_are_checked(self):
        layout = agent._valid_layout(LAYOUT) and LAYOUT
        good = [{"monitor": 2}, {"monitor": 3, **({"layout": layout} if layout else {})}]
        self.assertTrue(agent._valid_song_request(self.slide(mirrors=good)))
        for bad in ([], [{"monitor": 1}], [{"monitor": 2}, {"monitor": 2}], [{"monitor": 0}],
                    [{"monitor": 2, "extra": 1}], [{"monitor": "2"}], [{"monitor": 2, "layout": {"lines": 3}}],
                    {"monitor": 2}, [{"monitor": m} for m in range(2, 2 + agent.MAX_SONG_MIRRORS + 1)]):
            self.assertFalse(agent._valid_song_request(self.slide(mirrors=bad)), bad)

    def test_one_window_per_further_monitor_opened_kept_and_closed(self):
        try:
            root, _label, canvas = agent.create_root()
        except tkinter.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.addCleanup(root.destroy)
        agent._close_mirrors()
        self.addCleanup(agent._close_mirrors)
        windll = Mock()
        windll.user32.GetParent.return_value = 0
        drawn = []
        for target, value in (("_song_window", lambda monitor, _fs: (320, 200, 400 * (monitor - 1), 0)),
                              ("_place_song_window", Mock()), ("_song_place", None),
                              ("_draw_slide", lambda c, w, h, body: drawn.append((body["monitor"], body.get("layout"))))):
            patcher = patch.object(agent, target, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = patch.object(ctypes, "windll", windll, create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

        agent._show_song(root, canvas, self.slide(layout=LAYOUT, mirrors=[{"monitor": 2}, {"monitor": 3, "layout": LAYOUT}]))
        self.assertEqual([w.song_monitor for w in agent._mirrors], [2, 3])
        self.assertEqual([m for m, _ in drawn], [1, 2, 3])
        self.assertEqual([layout is not None for _, layout in drawn], [True, False, True])   # each its own
        windows = list(agent._mirrors)

        drawn.clear()
        agent._show_song(root, canvas, self.slide(text="Zwei", mirrors=[{"monitor": 2}, {"monitor": 3}]))
        self.assertEqual(agent._mirrors, windows)                  # the next slide: the same windows
        self.assertEqual([m for m, _ in drawn], [1, 2, 3])

        agent._show_song(root, canvas, self.slide(action="blank", mirrors=[{"monitor": 2}, {"monitor": 3}]))
        self.assertEqual(agent._mirrors, windows)                  # black on every monitor

        agent._show_song(root, canvas, self.slide(mirrors=[{"monitor": 2}]))
        self.assertEqual([w.song_monitor for w in agent._mirrors], [2])   # monitor 3 taken away

        agent._show_song(root, canvas, {"action": "hide"})
        self.assertEqual(agent._mirrors, [])                       # hide: all of them


if __name__ == "__main__":
    unittest.main()
