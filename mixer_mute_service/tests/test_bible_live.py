"""The Bible text, "Antippen ist live" (app/api/bible.py, app/bible/service.py,
static/overlay/bible.html, app/companion_buttons.py v15).

Verifies:
- OBS in studio mode with "Duplicate Scene" (its program is a copy of the
  scene, a switched item would show only in the preview until the next
  transition): showing and hiding never switch anything in OBS; the overlay
  page shows the passage or is transparent ("obs" of /bible/live). Items
  the old key left hidden are enabled once (said, logged, remembered);
  "OBS einrichten" adds the source enabled and enables hidden ones.
- Choosing a passage shows it at once on every output; a new one replaces
  it; "Ausblenden" hides it everywhere and keeps it; "Bibel ein/aus" shows
  the last one again; paging; recently shown passages; nothing to show or
  no output is refused.
- The chips: an output left out for the moment (not saved) follows at once.
- Companion v15: "Bibel ein/aus", "Bibel ◀ / ▶"; the old Bible keys are
  aliases of "Bibel ein/aus".
- Bibeltext keys are gone: at start their monitors become outputs and the
  keys are deleted (logged); the type is refused.
- The agent gets the page in a form it takes (numbers, marks).

The display agents and OBS are faked; nothing leaves the process.
"""

import json
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from tests.helpers import require_tk
from tests.test_bible_overlay import FakeObs
from tests.test_bible_rows import BEAMER_PC, BIBLE_KEY, PROFILES, STREAMING_PC, Fixture

from app.bible.service import LEGACY_SOURCE, MIXER_SOURCE
from app.jsonstore import flush_writes

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent
else:
    agent = None

OVERLAY = Path(__file__).resolve().parents[1] / "app" / "static" / "overlay" / "bible.html"
WRITES = ("SetSceneItemEnabled", "SetCurrentProgramScene", "SetCurrentPreviewScene", "TriggerStudioModeTransition")


class StudioObs(FakeObs):
    """OBS in studio mode with "Duplicate Scene": the program output is a
    copy of the scene taken at the last transition; switching an item
    changes the scene (seen in the preview), not that copy."""

    def __init__(self, enabled=False):
        super().__init__()
        for scene in ("Cam 1", "Cam 2"):
            self.items[scene].append({"sceneItemId": 30, "sourceName": MIXER_SOURCE, "sceneItemEnabled": enabled})
        self.inputs[MIXER_SOURCE] = {"kind": "browser_source", "settings": {}}
        self.transition()

    def transition(self):
        self.copy = deepcopy(self.items[self.program])

    def handle(self, request_type, data):
        if request_type == "TriggerStudioModeTransition":
            self.log.append((request_type, data or {}))
            return {}
        return super().handle(request_type, data)

    def on_program(self, source=MIXER_SOURCE):
        return next((i["sceneItemEnabled"] for i in self.copy if i["sourceName"] == source), None)

    def writes(self):
        return [kind for kind, _ in self.log if kind in WRITES]


class Live(Fixture):
    obs_enabled = False

    def __init__(self, test, install=True):
        super().__init__(test, install)
        self.obs = StudioObs(self.obs_enabled)

    def outputs(self, value):
        r = self.client.put("/bible/settings", json={"outputs": value})
        self.test.assertEqual(r.status_code, 200, r.text)

    def post(self, path, body=None):
        return self.client.post(path, json=body if body is not None else {})

    def press(self, button_id):
        return self.client.post(f"/companion/buttons/{button_id}/press")

    def overlay_shows(self):
        """What the overlay page draws: the passage only with "obs" true."""
        live = self.live()
        return live["current"] is not None and live["obs"] is not False


class LiveObs(Live):
    obs_enabled = True


class StudioModeTests(unittest.TestCase):
    def test_on_air_without_switching_anything_in_obs(self):
        with Live(self) as f:
            f.outputs([{"kind": "obs", "mode": "lower"}])
            with self.assertLogs("mixer.bible", "INFO") as logs:
                r = f.post("/bible/show", {"ref": "Joh 3,16"})
            self.assertEqual(r.status_code, 200, r.text)
            # Once: the items the old key left hidden are enabled for good (said and logged)
            self.assertIn("einmalig", r.json()["warning"])
            self.assertIn("enabled for good", "\n".join(logs.output))
            self.assertEqual({s: f.obs.shown(s, MIXER_SOURCE) for s in ("Cam 1", "Cam 2")}, {"Cam 1": True, "Cam 2": True})
            self.assertTrue(f.state.bible.settings["obs_items_on"])
            self.assertFalse(f.obs.on_program(), "OBS's own copy until the operator's next cut")
            f.obs.transition()
            before = len(f.obs.log)
            # From now on: shown and hidden by the page alone, on air at once
            for _ in range(2):
                self.assertTrue(f.overlay_shows())
                self.assertEqual(f.post("/bible/hide").status_code, 200)
                self.assertFalse(f.overlay_shows())
                r = f.post("/bible/toggle")
                self.assertEqual((r.status_code, r.json()["shown"]), (200, True), r.text)
                self.assertNotIn("warning", r.json())
            self.assertTrue(f.obs.on_program())
            self.assertEqual([k for k, _ in f.obs.log[before:] if k in WRITES], [], "nothing switched in OBS")
            self.assertEqual(f.obs.sent("SetCurrentProgramScene"), [], "never a cut")

    def test_set_up_obs_never_switches_at_all(self):
        with LiveObs(self) as f:
            f.outputs([{"kind": "obs", "mode": "full"}])
            r = f.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual((r.status_code, "warning" in r.json()), (200, False), r.text)
            self.assertTrue(f.overlay_shows())
            f.post("/bible/page", {"delta": 1})
            f.post("/bible/hide")
            self.assertEqual(f.obs.writes(), [])
            # The old way (switching the item) only reaches OBS's preview copy: the cause of the report
            f.obs.handle("SetSceneItemEnabled", {"sceneName": "Cam 2", "sceneItemId": 30, "sceneItemEnabled": False})
            self.assertEqual((f.obs.shown("Cam 2", MIXER_SOURCE), f.obs.on_program()), (False, True))

    def test_scene_on_air_without_the_source(self):
        with LiveObs(self) as f:
            f.obs.program = "PC2"
            f.outputs([{"kind": "obs", "mode": "lower"}])
            r = f.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual(r.status_code, 503)
            self.assertIn("hat keine Quelle", r.json()["reason"])
            self.assertFalse(r.json()["on_air"], "shown nowhere: nothing changed")
            # With a monitor as well: shown there, OBS said
            f.outputs([{"kind": "obs", "mode": "lower"}, {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full"}])
            r = f.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("hat keine Quelle", r.json()["warning"])

    def test_obs_setup_adds_the_source_enabled(self):
        with Live(self) as f:
            f.obs.items["PC2"] = []
            plan = f.client.get("/bible/obs-setup").json()
            self.assertTrue({"enable", "add"} <= {s["do"] for s in plan["steps"]}, plan)
            with patch("app.api.bible._from_this_pc", return_value=True):
                r = f.post("/bible/obs-setup", {"plan": plan["id"]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual({s: f.obs.shown(s, MIXER_SOURCE) for s in ("Cam 1", "Cam 2", "PC2")},
                             {"Cam 1": True, "Cam 2": True, "PC2": True})
            self.assertTrue(f.state.bible.settings["obs_items_on"])

    def test_the_overlay_page_is_transparent_unless_shown_on_obs(self):
        page = OVERLAY.read_text(encoding="utf-8")
        self.assertIn("const page = state.obs === false ? null : state.current;", page)


class OverlayReloadTests(unittest.TestCase):
    """The item is always enabled: a page that failed to load (OBS started
    before the service) is reloaded once per OBS connection, when OBS
    answers the first time (GET /obs/status) and before the first show."""

    def reloads(self, f):
        return [d for kind, d in f.obs.log if kind == "PressInputPropertiesButton"]

    def test_reloaded_when_obs_comes_up_and_before_the_first_show(self):
        with LiveObs(self) as f:
            f.outputs([{"kind": "obs", "mode": "lower"}])
            with self.assertLogs("mixer.bible", "INFO") as logs:
                self.assertEqual(f.post("/bible/show", {"ref": "Joh 3,16"}).status_code, 200)
            self.assertEqual(self.reloads(f), [{"inputName": MIXER_SOURCE, "propertyName": "refreshnocache"}])
            self.assertIn("Bible overlay page reloaded in OBS (first show since OBS connected)", "\n".join(logs.output))
            f.post("/bible/hide")
            f.post("/bible/show", {"ref": "Ps 23"})
            f.client.get("/obs/status")
            self.assertEqual(len(self.reloads(f)), 1, "once per connection")
            # OBS away, then back (restarted): reloaded again as soon as it answers
            f.obs.down = True
            f.state.obs_status.invalidate()
            self.assertFalse(f.client.get("/obs/status").json()["ok"])
            f.obs.down = False
            f.state.obs_status.invalidate()
            self.assertTrue(f.client.get("/obs/status").json()["ok"])
            deadline = time.monotonic() + 5   # the reload runs in the background
            while len(self.reloads(f)) < 2 and time.monotonic() < deadline:
                time.sleep(0.02)
            self.assertEqual(len(self.reloads(f)), 2)

    def test_bibleshow_mode_and_no_source_reload_nothing(self):
        with Live(self, install=False) as f:   # no translation: BibleShow
            f.client.get("/obs/status")
            self.assertEqual(self.reloads(f), [])


class ObsStatusHookTests(unittest.TestCase):
    def test_up_and_down(self):
        import asyncio
        from app.native_controls import NativeControlError
        from app.obs_status import ObsStatus
        answers = [NativeControlError("weg"), {"program": "Cam 1"}, {"program": "Cam 1"}, NativeControlError("weg"),
                   {"program": "Cam 2"}]

        def fetch():
            answer = answers.pop(0)
            if isinstance(answer, Exception):
                raise answer
            return answer
        status, calls = ObsStatus(fetch, clock=lambda: 0.0), []
        status.on_up, status.on_down = (lambda: calls.append("up")), (lambda: calls.append("down"))
        for _ in range(5):
            status.invalidate()
            asyncio.run(status.get())
        self.assertEqual(calls, ["up", "down", "up"])


class TapIsLiveTests(unittest.TestCase):
    OUTPUTS = [{"kind": "obs", "mode": "lower"},
               {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "lower"},
               {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"}]

    def test_choosing_shows_at_once_and_replaces(self):
        with LiveObs(self) as f:
            f.outputs(self.OUTPUTS)
            r = f.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["on_air"], r.json()["obs"], r.json()["recent"]), (True, True, ["Ps 23"]))
            (pc, payload), = f.sent("/bible")
            self.assertEqual((pc, payload["screens"]), (BEAMER_PC, [{"monitor": 1, "band": True},
                                                                    {"monitor": 2, "band": False}]))
            page = payload["page"]
            self.assertEqual((page["label"], page["part"], page["numbers"]), ("Psalm 23,1–2", 1, True))
            self.assertEqual(page["parts"], f.live()["pages"])
            self.assertEqual(page["verses"][0]["n"], 1)
            if agent is not None:
                self.assertTrue(agent._valid_bible_request(payload), payload)
            # A new choice replaces the one shown
            f.agent.clear()
            r = f.post("/bible/show", {"ref": "Joh 3,16"})
            self.assertEqual([p["page"]["label"] for _, p in f.sent("/bible")], ["Johannes 3,16"])
            self.assertEqual(r.json()["recent"], ["Joh 3,16", "Ps 23"])
            self.assertEqual(r.json()["value"], "Joh 3,16")

    def test_hide_toggle_paging_and_the_companion_keys(self):
        with LiveObs(self) as f:
            f.outputs(self.OUTPUTS)
            f.post("/bible/show", {"ref": "Ps 23"})
            f.agent.clear()
            r = f.post("/bible/hide")
            self.assertEqual((r.status_code, r.json()["on_air"], r.json()["obs"], r.json()["value"]),
                             (200, False, False, "Ps 23"), "hidden, the passage stays")
            self.assertEqual(f.sent("/bible"), [(BEAMER_PC, {"action": "hide"})])
            # "Bibel ein/aus": the last passage again, then hidden
            f.agent.clear()
            r = f.press("native-bible-toggle")
            self.assertEqual((r.status_code, r.json()["shown"]), (200, True), r.text)
            self.assertEqual(len(f.sent("/bible")), 1)
            # "Bibel ▶ / ◀" page on every output
            f.agent.clear()
            self.assertEqual(f.press("native-bible-next").status_code, 200)
            self.assertEqual([p["page"]["label"] for _, p in f.sent("/bible")], ["Psalm 23,3–4"])
            self.assertEqual(f.live()["page"], 1)
            last = f.live()["pages"] - 1
            f.post("/bible/page", {"index": last})
            self.assertEqual(f.press("native-bible-next").status_code, 409, "the last page")
            self.assertEqual(f.press("native-bible-prev").status_code, 200)
            self.assertEqual(f.live()["page"], last - 1)
            # The old Bible keys are "Bibel ein/aus"
            for old in ("native-obs-bible-live", "native-obs-bible-cam1", "native-obs-bible-cam2"):
                before = f.live()["on_air"]
                r = f.press(old)
                self.assertEqual((r.status_code, f.live()["on_air"]), (200, not before), old)
            self.assertEqual(f.obs.sent("SetCurrentProgramScene"), [])

    def test_the_chips_leave_an_output_out_for_the_moment(self):
        with LiveObs(self) as f:
            f.outputs(self.OUTPUTS)
            f.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual([o["key"] for o in f.live()["targets"]], ["obs", f"{BEAMER_PC}:1", f"{BEAMER_PC}:2"])
            f.agent.clear()
            r = f.post("/bible/output", {"key": f"{BEAMER_PC}:2", "on": False})
            self.assertEqual((r.status_code, r.json()["off"]), (200, [f"{BEAMER_PC}:2"]))
            (pc, payload), = f.sent("/bible")
            self.assertEqual(payload["screens"], [{"monitor": 1, "band": True}], "monitor 2 closes, 1 stays")
            f.agent.clear()
            f.post("/bible/output", {"key": f"{BEAMER_PC}:1", "on": False})
            self.assertEqual(f.sent("/bible"), [(BEAMER_PC, {"action": "hide"})])
            f.post("/bible/output", {"key": "obs", "on": False})
            self.assertFalse(f.live()["obs"], "the overlay page goes transparent")
            # Nothing on: a new choice is refused; an output back on shows the passage at once
            self.assertEqual(f.post("/bible/show", {"ref": "Joh 3,16"}).status_code, 409)
            f.agent.clear()
            f.post("/bible/output", {"key": f"{BEAMER_PC}:2", "on": True})
            self.assertEqual([p.get("screens") for _, p in f.sent("/bible")], [[{"monitor": 2, "band": False}]])
            self.assertEqual(f.post("/bible/output", {"key": "1.2.3.4:1", "on": False}).status_code, 404)
            self.assertEqual(f.post("/bible/output", {"key": "obs"}).status_code, 400)
            self.assertEqual(len(f.client.get("/bible/status").json()["settings"]["outputs"]), 3, "not saved")

    def test_nothing_to_show(self):
        with LiveObs(self) as f:
            r = f.post("/bible/toggle")
            self.assertEqual(r.status_code, 409)
            self.assertIn("Erst eine Bibelstelle", r.json()["reason"])
            f.outputs([])
            r = f.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual(r.status_code, 409)
            self.assertIn("Keine Ausgabe", r.json()["reason"])


class RobustOutputsTests(unittest.TestCase):
    SCREEN = [{"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"}]

    def test_old_agent_by_its_features_gets_the_song_window(self):
        with Live(self) as f:
            f.outputs(self.SCREEN)
            f.features = ["clock", "web"]   # an agent from before the Bible windows
            r = f.post("/bible/show", {"ref": "Joh 3,16"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("Display Service zu alt", r.json()["warning"])
            self.assertEqual([path for _, path, _ in f.agent], ["/song"])

    def test_a_refusal_of_an_up_to_date_agent_is_no_fallback(self):
        from app.display_agent import AgentError
        with Live(self) as f:
            f.outputs(self.SCREEN)
            post = f.post_agent

            def refusing(url, token, payload, timeout):
                if url.endswith("/bible"):
                    raise AgentError("bad request", 502, agent_status=400, body={"reason": "monitor 2 fehlt"})
                return post(url, token, payload, timeout)
            with patch("app.display_agent._post", refusing):
                r = f.post("/bible/show", {"ref": "Joh 3,16"})
            self.assertEqual(r.status_code, 503, r.text)
            self.assertEqual(f.sent("/song"), [], "no song window for a refusal")
            # Shown nowhere: not on air, not in "Zuletzt gezeigt"
            self.assertEqual((f.live()["on_air"], f.live()["recent"]), (False, []))

    def test_a_hanging_obs_does_not_hold_up_the_monitors(self):
        import time
        from app.api import bible as bible_api
        with LiveObs(self) as f:
            f.outputs([{"kind": "obs", "mode": "lower"}, *self.SCREEN])

            def hanging(*_args):
                time.sleep(1.0)
                return {"ok": True}
            with patch.object(bible_api, "_obs_ready_blocking", hanging), \
                    patch.object(bible_api, "OBS_TIMEOUT_SECONDS", 0.2):
                started = time.monotonic()
                r = f.post("/bible/show", {"ref": "Joh 3,16"})
                took = time.monotonic() - started
            self.assertEqual(r.status_code, 200, r.text)
            self.assertLess(took, 0.9)
            self.assertIn("OBS: keine Antwort", r.json()["warning"])
            self.assertEqual(len(f.sent("/bible")), 1, "the monitor shows it")

    def test_windows_left_open_by_the_last_run_are_closed_at_start(self):
        with Live(self) as f:
            f.outputs(self.SCREEN)
            f.post("/bible/show", {"ref": "Joh 3,16"})
            flush_writes()   # written in the background
            screens = json.loads((f.folder / "bible_screens.json").read_text(encoding="utf-8"))
            self.assertEqual(screens, {BEAMER_PC: "bible"})
            # A service started on this data folder knows them
            from app.bible.service import BibleService
            self.assertEqual(BibleService(f.folder).agent_shown, {BEAMER_PC: "bible"})
        # ... and closes them at start, best effort
        with Live(self) as f:
            f.state.bible.agent_shown = {BEAMER_PC: "bible"}
            from app.api.bible import hide_left_over
            with self.assertLogs("mixer.bible", "INFO") as logs:
                f.client.portal.call(hide_left_over, f.state)
            self.assertEqual(f.sent("/bible"), [(BEAMER_PC, {"action": "hide"})])
            self.assertIn("left open by the last run closed on 192.168.188.11", "\n".join(logs.output))
            self.assertEqual(f.state.bible.agent_shown, {})


class CatalogV15Tests(unittest.TestCase):
    def test_keys_and_aliases(self):
        from app.companion_buttons import (BUTTON_ALIASES, COMPANION_BUTTONS_BY_ID, COMPANION_BUTTONS,
                                           CompanionButtonStore, DEFAULT_CATEGORIES)
        self.assertEqual({COMPANION_BUTTONS_BY_ID[k]["label"] for k in
                          ("native-bible-toggle", "native-bible-prev", "native-bible-next")},
                         {"Bibel ein/aus", "Bibel ◀", "Bibel ▶"})
        for old in ("native-obs-bible-live", "native-obs-bible-cam1", "native-obs-bible-cam2"):
            self.assertEqual(BUTTON_ALIASES[old], "native-bible-toggle")
        import tempfile
        old_live = {"id": "native-obs-bible-live", "label": "Bibeltext live", "kind": "native", "category_id": "obs",
                    "native_action": {"type": "obs-overlay-toggle", "scene": "@live", "source": "@bibel"}}
        own = {"id": "user-1", "label": "Bibel", "category_id": "obs", "kind": "companion",
               "target_button_id": "native-obs-bible-live"}
        for version, buttons in ((14, [old_live, own]), (13, [dict(old_live, id="native-obs-bible-cam1",
                                                                       label="Bibel Cam1 Beamer")])):
            with self.subTest(version=version), tempfile.TemporaryDirectory() as name:
                path = Path(name) / "buttons.json"
                path.write_text(json.dumps({"categories": deepcopy(DEFAULT_CATEGORIES), "buttons": deepcopy(buttons),
                                            "native_catalog_version": version}), encoding="utf-8")
                CompanionButtonStore(path, COMPANION_BUTTONS)
                stored = json.loads(path.read_text(encoding="utf-8"))
                CompanionButtonStore(path, COMPANION_BUTTONS)   # twice: nothing more happens
                self.assertEqual(json.loads(path.read_text(encoding="utf-8")), stored)
                ids = [b["id"] for b in stored["buttons"]]
                self.assertEqual(stored["native_catalog_version"], 16)
                self.assertEqual(ids[0], "native-bible-toggle", "in the old key's place")
                self.assertEqual(ids.count("native-bible-toggle"), 1)
                self.assertTrue({"native-bible-prev", "native-bible-next"} <= set(ids))
                self.assertFalse({"native-obs-bible-live", "native-obs-bible-cam1"} & set(ids))
                self.assertEqual(stored["buttons"][0]["native_action"], {"type": "bible-toggle"})
                if version == 14:
                    self.assertEqual(next(b for b in stored["buttons"] if b["id"] == "user-1")["target_button_id"],
                                     "native-bible-toggle")


class OldKeys(Live):
    profiles = PROFILES + BIBLE_KEY


class BibleKeyMigrationTests(unittest.TestCase):
    def test_keys_become_outputs_and_are_deleted(self):
        with self.assertLogs("mixer.bible", "INFO") as logs:
            with OldKeys(self) as f:
                outputs = f.client.get("/bible/status").json()["settings"]["outputs"]
                self.assertIn({"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"}, outputs)
                self.assertNotIn("bibel", {p["id"] for p in f.client.get("/desktop/profiles").json()["profiles"]})
                self.assertNotIn("bible:", (f.folder / "config.yaml").read_text(encoding="utf-8"))
                # The type is refused
                r = f.client.post("/desktop/profiles", json={"id": "b", "title": "B", "type": "bible",
                                                             "target_ip": BEAMER_PC, "monitor": 1})
                self.assertEqual(r.status_code, 400)
                r = f.client.post("/desktop/profiles", json={"id": "b", "title": "B", "kind": "image", "path": "bible:",
                                                             "target_ip": BEAMER_PC, "monitor": 1})
                self.assertEqual(r.status_code, 400)
                self.assertIn("Bibeltext-Tasten gibt es nicht mehr", r.json()["reason"])
                # The full entry is kept in a backup file of its own next to config.yaml
                backup = json.loads((f.folder / "bibeltext_keys_backup.json").read_text(encoding="utf-8"))
                self.assertEqual([(e["id"], e["profile"]["path"], e["profile"]["target_ip"]) for e in backup],
                                 [("bibel", "bible:", BEAMER_PC)])
                self.assertIn("deleted", backup[0])
        text = "\n".join(logs.output)
        self.assertIn("Bibeltext key bibel: monitor 2 on 192.168.188.11 is now a Bible output", text)
        self.assertIn("Bibeltext key bibel deleted (backup in bibeltext_keys_backup.json)", text)

    def test_an_old_program_file_step_of_a_deleted_key_becomes_the_bible_step(self):
        with OldKeys(self) as f:
            payload = f.client.get("/program/export").json()   # the file format of this version
            payload["items"] = [{"time": "10:00", "title": "Lesung", "bible": "Joh 3,16", "desktop": ["bibel", "musik"]},
                                {"time": "10:10", "title": "Lesung 2", "desktop": ["lesung-alt", "@bible"],
                                 "desktop_names": ["Bibeltext Beamer", "Bibeltext"]}]
            with self.assertLogs("mixer.program_file", "INFO") as logs:
                r = f.client.post("/program/import", json=payload)
            self.assertEqual((r.status_code, r.json()["warnings"]), (200, []), r.text)
            self.assertEqual([i["desktop"] for i in f.client.get("/program/items").json()],
                             [["@bible", "musik"], ["@bible"]])   # by its ID, or by its title; once
            self.assertIn("'bibel' -> '@bible'", "\n".join(logs.output))

    def test_a_key_whose_outputs_are_not_saved_stays(self):
        from app.bible.errors import BibleError
        from app.bible.service import BibleService
        with self.assertLogs("mixer.bible", "INFO") as logs, \
                patch.object(BibleService, "save_settings", side_effect=BibleError("zu viele Ausgaben")):
            with OldKeys(self) as f:
                self.assertIn("bibel", {p["id"] for p in f.client.get("/desktop/profiles").json()["profiles"]})
                self.assertIn("bible:", (f.folder / "config.yaml").read_text(encoding="utf-8"))
                self.assertFalse((f.folder / "bibeltext_keys_backup.json").exists())
        text = "\n".join(logs.output)
        self.assertIn("Bible outputs of the Bibeltext keys bibel not saved: zu viele Ausgaben", text)
        self.assertIn("Bibeltext key bibel kept", text)
        self.assertNotIn("deleted", text)


if __name__ == "__main__":
    unittest.main()
