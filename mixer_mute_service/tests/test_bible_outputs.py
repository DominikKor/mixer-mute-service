"""Bible outputs (app/bible/outputs.py, app/api/bible.py) and the display
agent's Bible windows (desktop_agent/show_image_agent.py, POST /bible).

Verifies: the outputs setting (OBS and PC monitors, each Bauchbinde or
Vollbild) is checked, settings from before it become the OBS output in
their "layout", an old page's "layout" still sets the OBS form, the page
size follows the outputs, and a PC's new address moves its monitors.
"Bibeltext live" shows the passage on every output at once with one call
per PC, best effort (a PC that is off or OBS without the source is
reported, the others show it), paging follows, pressing again hides all,
nothing is shown without an output or a passage, and the key's colour
comes from the service when OBS is no output. An agent from before
/bible gets the page full screen in its song window on one monitor, with
a hint to update it. A program row's verse key (and the Bibel panel's
chips, which use it) puts the passage live on all outputs at once; a new
row's passage follows while it is live. The agent takes only valid /bible
requests (unknown fields 400, bad values 422), names "bible" in its
features, lays a band out to fit and opens a window per monitor (the band
at the bottom), keeps them for the next page and closes them on hide.
Stored rows with a Bibeltext key step get the one Bible step at service
start, and the key's monitors become outputs, once.

The display agents, OBS and the projector are faked; nothing leaves the
process.
"""

import email.message
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from tests.helpers import require_tk
from tests.test_bible_rows import BEAMER_PC, STREAMING_PC, Fixture

from app.bible import outputs
from app.bible.errors import BibleError
from app.bible.service import BibleService

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent
else:  # the validation needs no Tk window, but the module imports tkinter
    agent = None

OTHER_PC = "192.168.188.30"
STYLE = {"font": "Verdana", "font_size": 72, "text_color": "#ffffff", "background_color": "#000000"}


def http_error(url, code):
    return urllib.error.HTTPError(url, code, "refused", email.message.Message(), None)


class Agents(Fixture):
    """The test_bible_rows fixture with agents that can be off or old."""

    def __init__(self, test, install=True):
        super().__init__(test, install)
        self.off, self.old = set(), set()

    def post_agent(self, url, token, payload, timeout):
        pc = url.removeprefix("http://").split(":", 1)[0]
        path = "/" + url.split("/", 3)[3]
        if pc in self.off:
            raise urllib.error.URLError("no route to host")
        if pc in self.old and path == "/bible":
            raise http_error(url, 404)
        return super().post_agent(url, token, payload, timeout)

    def outputs(self, value):
        r = self.client.put("/bible/settings", json={"outputs": value})
        self.test.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def press(self):
        return self.client.post("/companion/buttons/native-obs-bible-live/press")


class OutputsSettingTests(unittest.TestCase):
    def test_check(self):
        good = [{"kind": "obs", "mode": "lower"}, {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"}]
        self.assertEqual(outputs.clean(good), good)
        self.assertEqual(outputs.clean([]), [])
        for bad in ("obs", [{"kind": "obs"}], [{"kind": "obs", "mode": "half"}],
                    [{"kind": "screen", "ip": "8.8.8.8", "monitor": 1, "mode": "full"}],
                    [{"kind": "screen", "ip": BEAMER_PC, "monitor": 9, "mode": "full"}],
                    [{"kind": "screen", "ip": BEAMER_PC, "monitor": True, "mode": "full"}],
                    [{"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full", "x": 1}],
                    [{"kind": "obs", "mode": "full"}, {"kind": "obs", "mode": "lower"}],
                    [good[1], dict(good[1], mode="lower")]):
            with self.subTest(bad=bad), self.assertRaises(BibleError):
                outputs.clean(bad)

    def test_page_size_and_new_addresses(self):
        full = [{"kind": "obs", "mode": "full"}, {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full"}]
        self.assertEqual(outputs.page_layout(full), "full")
        self.assertEqual(outputs.page_layout([*full[:1], dict(full[1], mode="lower")]), "lower")
        self.assertEqual(outputs.page_layout([]), "lower")
        moved = outputs.retarget([*full, dict(full[1], ip=OTHER_PC)], {BEAMER_PC: OTHER_PC})
        self.assertEqual(moved, [full[0], dict(full[1], ip=OTHER_PC)], "two on one monitor become one")

    def test_settings_from_before_outputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "bible_settings.json").write_text(json.dumps({"layout": "full", "numbers": False}))
            service = BibleService(folder)
            self.assertEqual(service.outputs(), [{"kind": "obs", "mode": "full"}])
            self.assertEqual(service.page_layout(), "full")
            # A stored list is taken; a broken one falls back to OBS
            (folder / "bible_settings.json").write_text(json.dumps({"layout": "lower", "outputs": [
                {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full"}]}))
            self.assertEqual(BibleService(folder).outputs()[0]["ip"], BEAMER_PC)
            (folder / "bible_settings.json").write_text(json.dumps({"layout": "full", "outputs": "kaputt"}))
            with self.assertLogs("mixer.bible", "ERROR"):
                self.assertEqual(BibleService(folder).outputs(), [{"kind": "obs", "mode": "full"}])

    def test_api(self):
        with Agents(self) as f:
            self.assertEqual(f.client.get("/bible/status").json()["settings"]["outputs"],
                             [{"kind": "obs", "mode": "lower"}])
            status = f.outputs([{"kind": "obs", "mode": "full"},
                                {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "lower"}])
            self.assertEqual(status["settings"]["layout"], "full", "the overlay page reads the OBS form")
            r = f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": "1.1.1.1", "monitor": 1,
                                                                   "mode": "full"}]})
            self.assertEqual(r.status_code, 400)
            # An older page sets "layout": the OBS output's form
            settings = f.client.put("/bible/settings", json={"layout": "lower"}).json()["settings"]
            self.assertEqual(settings["outputs"][0], {"kind": "obs", "mode": "lower"})
            # A PC's new address (Ziel-PCs) moves its monitors
            pcs = f.client.get("/target-pcs").json()["pcs"]
            moved = [dict(pc, ip=OTHER_PC) if pc["ip"] == BEAMER_PC else pc for pc in pcs]
            self.assertEqual(f.client.put("/target-pcs", json={"pcs": moved}).status_code, 200)
            self.assertEqual(f.client.get("/bible/status").json()["settings"]["outputs"][1]["ip"], OTHER_PC)


class OneBibleStepTests(unittest.TestCase):
    def test_stored_rows_at_service_start(self):
        """Rows saved with a Bibeltext key step (and "@bible") get the one step;
        the key's monitors become outputs (Vollbild); once only, logged."""
        import asyncio
        from types import SimpleNamespace

        from app import row_files
        from app.program_items import ProgramItemStore

        key = SimpleNamespace(path="bible:", target_ip=BEAMER_PC, monitor=2, monitors=[2, 3])
        picture = SimpleNamespace(path="C:\\Bilder\\logo.png", target_ip=BEAMER_PC, monitor=1, monitors=[])
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            store = ProgramItemStore(folder / "program_items.json")
            asyncio.run(store.create({"time": "10:00", "title": "Lesung", "person": "", "group": "",
                                      "bible": "Joh 3,16", "desktop": ["bibel", "monitor1", "@bible"]}))
            state = SimpleNamespace(cfg=SimpleNamespace(desktop_display=SimpleNamespace(
                profiles={"bibel": key, "monitor1": picture})), program_items=store, program_templates=None,
                shortcuts=None, target_pcs=None, bible=BibleService(folder))
            with self.assertLogs("mixer.row_files", "INFO") as logs, self.assertLogs("mixer.bible", "INFO"):
                first = asyncio.run(row_files.migrate_stores(state))
            self.assertEqual((first["program"], first["bible_outputs"]), (1, 2))
            self.assertIn("'bibel' -> '@bible'", "\n".join(logs.output))
            self.assertEqual(asyncio.run(store.list())[0]["desktop"], ["monitor1", "@bible"])
            self.assertEqual(state.bible.outputs(), [
                {"kind": "obs", "mode": "lower"},
                {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"},
                {"kind": "screen", "ip": BEAMER_PC, "monitor": 3, "mode": "full"}])
            self.assertEqual(asyncio.run(row_files.migrate_stores(state))["program"], 0, "once")
            self.assertEqual(len(BibleService(folder).outputs()), 3, "saved")


    def test_the_stored_vollbild_of_a_key_is_ignored_and_logged(self):
        from types import SimpleNamespace

        from app.api.bible import log_key_fullscreen

        profiles = {"bibel": SimpleNamespace(path="bible:", fullscreen=False),
                    "bibel2": SimpleNamespace(path="bible:", fullscreen=True),
                    "bild": SimpleNamespace(path="C:\\a.png", fullscreen=False)}
        with self.assertLogs("mixer.bible", "INFO") as logs:
            self.assertEqual(log_key_fullscreen(profiles), ["bibel"])
        self.assertIn("Vollbild=off is ignored", logs.output[0])


class LiveOnAllOutputsTests(unittest.TestCase):
    def test_best_effort_on_every_output(self):
        with Agents(self) as f:
            f.outputs([{"kind": "obs", "mode": "lower"},
                       {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "lower"},
                       {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"},
                       {"kind": "screen", "ip": OTHER_PC, "monitor": 1, "mode": "full"}])
            r = f.press()
            self.assertEqual(r.status_code, 409)
            self.assertIn("Erst eine Bibelstelle", r.json()["reason"])
            self.assertEqual(f.sent("/bible"), [], "nothing live: nothing sent")
            f.client.post("/bible/show", json={"ref": "Ps 23"})
            self.assertEqual(f.sent("/bible"), [], "a passage alone is not on air")
            f.off.add(OTHER_PC)
            r = f.press()
            self.assertEqual(r.status_code, 200, r.text)
            answer = r.json()
            self.assertTrue(answer["shown"])
            # OBS (not set up here) and the PC that is off are said; the other PC shows it on both monitors
            self.assertIn("hat keine Quelle", answer["warning"])
            self.assertIn(OTHER_PC, answer["warning"])
            self.assertEqual({e["output"]: e["ok"] for e in answer["outputs"]},
                             {"OBS": False, "Anzeige PC": True, OTHER_PC: False})
            (pc, payload), = f.sent("/bible")
            self.assertEqual((pc, payload["screens"]), (BEAMER_PC, [{"monitor": 1, "band": True},
                                                                    {"monitor": 2, "band": False}]))
            if agent is not None:
                self.assertTrue(agent._valid_bible_request(payload), payload)
            self.assertEqual(f.live()["on_air"], True)
            bible = f.client.get("/obs/status").json()["bible"]
            self.assertEqual(bible, {"on_air": True, "obs": True})
            # Paging follows on every PC (the one that is off is tried again)
            f.agent.clear()
            f.off.clear()
            f.client.post("/bible/page", json={"delta": 1})
            self.assertEqual(sorted(pc for pc, _ in f.sent("/bible")), [BEAMER_PC, OTHER_PC])
            self.assertEqual({p["title"] for _, p in f.sent("/bible")}, {"Psalm 23,3–4"})
            # Pressing again hides it everywhere
            f.agent.clear()
            r = f.press()
            self.assertEqual((r.status_code, r.json()["shown"]), (200, False))
            self.assertEqual(sorted(f.sent("/bible")), [(BEAMER_PC, {"action": "hide"}), (OTHER_PC, {"action": "hide"})])
            self.assertFalse(f.live()["on_air"])

    def test_without_obs_and_without_outputs(self):
        with Agents(self) as f:
            f.outputs([{"kind": "screen", "ip": BEAMER_PC, "monitor": 3, "mode": "full"}])
            f.client.post("/bible/show", json={"ref": "Joh 3,16"})
            r = f.press()
            self.assertEqual((r.status_code, r.json()["shown"]), (200, True))
            self.assertEqual(f.obs.sent("SetSceneItemEnabled"), [], "OBS is no output")
            self.assertEqual(f.client.get("/obs/status").json()["bible"], {"on_air": True, "obs": False})
            # Clearing hides every output
            f.agent.clear()
            f.client.post("/bible/clear")
            self.assertEqual(f.sent("/bible"), [(BEAMER_PC, {"action": "hide"})])
            self.assertFalse(f.client.get("/obs/status").json()["bible"]["on_air"])
            f.outputs([])
            f.client.post("/bible/show", json={"ref": "Joh 3,16"})
            r = f.press()
            self.assertEqual(r.status_code, 409)
            self.assertIn("Keine Ausgabe", r.json()["reason"])

    def test_all_outputs_failing_changes_nothing(self):
        with Agents(self) as f:
            f.outputs([{"kind": "screen", "ip": OTHER_PC, "monitor": 1, "mode": "full"}])
            f.client.post("/bible/show", json={"ref": "Joh 3,16"})
            f.off.add(OTHER_PC)
            r = f.press()
            self.assertEqual(r.status_code, 503)
            self.assertIn(OTHER_PC, r.json()["reason"])
            self.assertFalse(f.live()["on_air"])

    def test_an_agent_from_before_bible_windows(self):
        with Agents(self) as f:
            f.outputs([{"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "lower"},
                       {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"}])
            f.old.add(BEAMER_PC)
            f.client.post("/bible/show", json={"ref": "Joh 3,16"})
            r = f.press()
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("zu alt", r.json()["warning"])
            (pc, payload), = f.sent("/song")
            self.assertEqual((pc, payload["monitor"], payload["fullscreen"], payload["title"]),
                             (BEAMER_PC, 2, True, "Johannes 3,16"), "full screen, the Vollbild monitor")
            if agent is not None:
                self.assertTrue(agent._valid_song_request(payload), payload)
            f.agent.clear()
            f.press()
            self.assertEqual(f.sent("/song"), [(BEAMER_PC, {"action": "hide"})])

    def test_a_rows_verse_key_goes_live_at_once(self):
        with Agents(self) as f:
            f.outputs([{"kind": "screen", "ip": STREAMING_PC, "monitor": 1, "mode": "lower"},
                       {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full"}])
            item = f.create(bible="Joh 1,1\nJoh 3,16", desktop=["bibel"])
            r = f.client.post(f"/program/items/{item['id']}/bible/show", json={"reference": "Joh 3,16"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["on_air"], r.json()["current"]["label"]), (True, "Johannes 3,16"))
            shown = dict(f.sent("/bible"))
            self.assertEqual(shown[STREAMING_PC]["screens"], [{"monitor": 1, "band": True}])
            # The row's Bibeltext key (monitor 2 of that PC) shows it full screen too, in the same call
            self.assertEqual(shown[BEAMER_PC]["screens"], [{"monitor": 1, "band": False}, {"monitor": 2, "band": False}])
            # The next row's passage follows on the outputs while it is live
            f.agent.clear()
            self.assertTrue(f.play(f.create(bible="Ps 23"))["ok"])
            self.assertEqual({p["title"] for _, p in f.sent("/bible")}, {"Psalm 23,1–2"})


@unittest.skipIf(agent is None, "this Python has no tkinter; the desktop agent needs it")
class AgentBibleTests(unittest.TestCase):
    BODY = {"action": "show", "screens": [{"monitor": 1, "band": True}, {"monitor": 2, "band": False}],
            "style": STYLE, "text": "1 Im Anfang war das Wort", "title": "Johannes 1,1", "copyright": "TEST"}

    def test_requests(self):
        self.assertIn("bible", agent.FEATURES)
        self.assertTrue(agent._valid_bible_request(self.BODY))
        self.assertTrue(agent._valid_bible_request({"action": "hide"}))
        for bad in ({**self.BODY, "screens": []}, {**self.BODY, "screens": [{"monitor": 1, "band": True}] * 2},
                    {**self.BODY, "screens": [{"monitor": 9, "band": True}]},
                    {**self.BODY, "screens": [{"monitor": 1, "band": "ja"}]},
                    {**self.BODY, "text": 5}, {**self.BODY, "title": "x" * 201},
                    {**self.BODY, "style": {**STYLE, "text_color": "red"}}, {"action": "hide", "screens": []}):
            with self.subTest(bad=bad):
                self.assertFalse(agent._valid_bible_request(bad))
                self.assertTrue(agent._known_bible_fields(bad), "a bad value: 422, not 400")
        for newer in ({**self.BODY, "next": ""}, {**self.BODY, "screens": [{"monitor": 1, "band": True, "x": 1}]}):
            self.assertFalse(agent._known_bible_fields(newer), "a newer field: 400")

    def test_band_layout_fits(self):
        def measure(text, px):
            return len(text) * px * 0.5

        px, lines = agent._band_layout(measure, "wort " * 20, 1920, 324, 60)
        self.assertLessEqual(len(lines) * px * agent.SLIDE_LINE, 324 * (1 - agent.BIBLE_BAND_TITLE) * 0.9)
        self.assertLessEqual(px, 60)
        self.assertTrue(all(measure(line, px) <= 1920 * (1 - 2 * agent.BIBLE_BAND_PAD) for line in lines))
        self.assertEqual(agent._band_layout(measure, "kurz", 1920, 324, 60), (60, ["kurz"]))

    def test_windows(self):
        try:
            root, _label, _canvas = agent.create_root()
        except tkinter.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.addCleanup(root.destroy)
        self.addCleanup(agent._close_bible_windows)
        bounds = {1: (0, 0, 800, 600), 2: (800, 0, 1600, 600)}
        with patch.object(agent, "monitor_bounds", lambda m: bounds[m]), patch.object(agent, "_place_song_window"):
            agent.handle_request(root, None, None, {"kind": "bible", "id": "bible", **self.BODY})
            root.update_idletasks()
            windows = dict(agent._bible_windows)
            self.assertEqual(sorted(windows), [1, 2])
            self.assertEqual(windows[1].bible_place, (True, 800, 180, 0, 420), "the band at the bottom")
            self.assertEqual(windows[2].bible_place, (False, 800, 600, 800, 0))
            self.assertTrue(windows[1].canvas.find_all())
            # The next page: the same windows; a monitor no longer listed closes
            agent.handle_request(root, None, None, {"kind": "bible", "id": "bible", **self.BODY,
                                                    "screens": [{"monitor": 1, "band": True}], "title": "Johannes 1,2"})
            self.assertEqual(list(agent._bible_windows), [1])
            self.assertIs(agent._bible_windows[1], windows[1])
            agent.handle_request(root, None, None, {"kind": "bible", "id": "bible", "action": "hide"})
            self.assertEqual(agent._bible_windows, {})


if __name__ == "__main__":
    unittest.main()
