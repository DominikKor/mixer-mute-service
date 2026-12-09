"""Bible passages in program rows (app/api/program.py, app/api/bible.py,
app/row_files.py) and the web API fallback (app/bible/online.py).

Verifies: a row has one Bible step ("@bible", Bibeltext): a Bibeltext key
step (type "bible", path "bible:", from an older page or file) becomes it,
once even with both, and the key's monitor becomes a Bible output, logged.
A row with a Bibelverse field puts its passage live when it starts and the
step shows it on the outputs (in a form the agent takes); picture keys show
their own picture, sound keys still play; turning the page or clearing
follows; a row without a passage leaves the passage, and its step shows the
live one. A row's verse key shows its verse at once, the stop next to it
takes it off every output. A Bibeltext key pressed by hand shows the
live page (refused when nothing is live), follows paging, a new passage
from the Bibel panel and clearing, and its stop hides it. The step "@bible" shows the overlay in the
scene on air, whatever it is, without a cut (refused when that scene has no
Bible source). The keys under an open
row's field put one reference live. Rows check their references, shortcuts
carry none. The old Lower Third path is gone: its steps become "@bible"
(stored, from the API, from a program file) and the OBS fields of a Desktop
key are ignored with a log line. The web API is used only when configured,
over http(s), with a timeout, bounded and cached.

The display agents, OBS, the projector and the web API are faked; nothing
leaves the process.
"""

import asyncio
import io
import json
import os
import time
import unittest
import urllib.error
from unittest.mock import AsyncMock, patch

from tests.bible_fixture import translation
from tests.helpers import app_client
from tests.test_bible_overlay import FakeObs

from app.api import program as program_api
from app.bible import online
from app.bible.errors import BibleError
from app.bible.service import MIXER_SOURCE
from app.row_files import fold_legacy, fold_lower_third

BEAMER_PC, STREAMING_PC = "192.168.188.11", "192.168.188.20"
PROFILES = (
    "desktop_display:\n  enabled: true\n  profiles:\n"
    f"    beamer2:\n      title: Beamer Folie\n      kind: file\n      path: 'C:\\Folien\\leer.pptx'\n"
    f"      target_ip: {BEAMER_PC}\n      monitor: 2\n      fullscreen: true\n"
    f"      obs_output: true\n      obs_lower_third_source: Bibeltext\n"
    f"    monitor1:\n      title: Anzeige Monitor 1\n      kind: image\n      path: 'C:\\Bilder\\logo.png'\n"
    f"      target_ip: {BEAMER_PC}\n      monitor: 1\n      fullscreen: false\n"
    f"    musik:\n      title: Musik Streaming\n      kind: audio\n      path: 'C:\\Musik\\bg.mp3'\n"
    f"      target_ip: {STREAMING_PC}\n"
)
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}

try:  # the agent's own check of a /bible request (the agent needs tkinter)
    from desktop_agent.show_image_agent import _valid_bible_request
except Exception:  # noqa: BLE001
    _valid_bible_request = None


def row(title, **extra):
    return {"time": "10:00", "title": title, "person": "", "group": "", **extra}


# An old Bibeltext key (the type is gone: it becomes a Bible output at start).
BIBLE_KEY = (f"    bibel:\n      title: Bibeltext Beamer\n      kind: image\n      path: 'bible:'\n"
             f"      target_ip: {BEAMER_PC}\n      monitor: 2\n      fullscreen: true\n")


class Fixture:
    profiles = PROFILES

    def __init__(self, test, install=True):
        self.test = test
        self.install = install
        self.agent = []         # (pc, path, payload)
        self.features = ["clock", "web", "monitors", "song_monitors", "bible"]   # an up-to-date agent
        self.obs = FakeObs()

    def post_agent(self, url, _token, payload, timeout):
        pc, path = url.removeprefix("http://").split(":", 1)
        path = "/" + path.split("/", 1)[1]
        if path == "/info":   # what the agent can show (app/agent_features.py)
            return {"ok": True, "version": "dev", "features": list(self.features)}
        self.agent.append((pc, path, payload))
        return {"ok": True}

    def __enter__(self):
        self.logs = self.test.assertLogs("mixer.config", "INFO")
        self.config_log = self.logs.__enter__()
        self.ctx = app_client(self.profiles, env=ENV)
        self.client, self.folder = self.ctx.__enter__()
        self.state = self.client.app.state
        self.patches = [patch("app.display_agent._post", self.post_agent),
                        patch.object(program_api, "SETTLE_SECONDS", 0.0),
                        patch("app.native_controls._obs_request", self.obs.request),
                        patch("app.native_controls._obs_batch", self.obs.batch),
                        patch.object(self.state.native_controls, "_set_beamer_mode", AsyncMock())]
        for p in self.patches:
            p.start()
        if self.install:
            self.state.bible.library.save(translation())
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        result = self.ctx.__exit__(*exc)
        self.logs.__exit__(None, None, None)
        return result

    def create(self, **fields):
        r = self.client.post("/program/items", json=row("Lesung", **fields))
        self.test.assertEqual(r.status_code, 200, r.text)
        return r.json()["item"]

    def play(self, item):
        return self.client.post(f"/program/items/{item['id']}/play").json()

    def sent(self, path):
        return [(pc, payload) for pc, p, payload in self.agent if p == path]

    def live(self):
        return self.client.get("/bible/live").json()


class BibleRowTests(unittest.TestCase):
    def test_a_row_chooses_its_passage_and_its_step_shows_it(self):
        with Fixture(self) as f:
            f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": BEAMER_PC, "monitor": 2,
                                                               "mode": "full"}]})
            item = f.create(bible="Ps 23", desktop=["monitor1", "musik", "@bible"])
            answer = f.play(item)
            self.assertTrue(answer["ok"], answer)
            self.assertEqual(answer["areas"]["bible"], {"ok": True})
            live = f.live()
            self.assertEqual((live["value"], live["row"], live["page"], live["on_air"]), ("Ps 23", item["id"], 0, True))
            shown = f.sent("/bible")
            self.assertEqual([(pc, p["screens"]) for pc, p in shown], [(BEAMER_PC, [{"monitor": 2, "band": False}])])
            page = shown[0][1]["page"]
            labels = live["labels"]   # Vollbild pages only (no Bauchbinde among the outputs)
            self.assertEqual((page["label"], page["translation"], labels[0]), (labels[0], "TEST", "Psalm 23,1–4"))
            self.assertEqual((page["verses"][0]["n"], page["verses"][0]["text"][:25]), (1, "Ein Psalm Davids. Der HER"))
            if _valid_bible_request is not None:
                self.assertTrue(_valid_bible_request(shown[0][1]), shown[0][1])  # the agent takes it
            # A picture key shows its own picture, also in a row with a passage.
            self.assertEqual([(p["id"], p["path"]) for _, p in f.sent("/display")], [("monitor1", "C:\\Bilder\\logo.png")])
            self.assertEqual([p["path"] for _, p in f.sent("/audio")], ["C:\\Musik\\bg.mp3"])  # sound still plays
            # The next page follows on that screen, clearing hides it
            f.agent.clear()
            self.assertEqual(f.client.post("/bible/page", json={"delta": 1}).status_code, 200)
            self.assertEqual([p["page"]["label"] for _, p in f.sent("/bible")], [labels[1]])
            f.agent.clear()
            f.client.post("/bible/clear")
            self.assertEqual([p for _, p in f.sent("/bible")], [{"action": "hide"}])

    def test_a_row_without_its_step_only_chooses(self):
        with Fixture(self) as f:
            f.play(f.create(bible="Joh 3,16"))
            self.assertEqual((f.live()["value"], f.live()["on_air"]), ("Joh 3,16", False), "chosen, not shown")
            f.agent.clear()
            self.assertTrue(f.play(f.create(desktop=["monitor1"]))["ok"])
            self.assertEqual((len(f.sent("/display")), f.sent("/bible")), (1, []))
            self.assertEqual(f.live()["value"], "Joh 3,16", "the passage stays")
            # The step in a row without a passage shows the one chosen
            f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": BEAMER_PC, "monitor": 1,
                                                               "mode": "lower"}]})
            self.assertTrue(f.play(f.create(desktop=["@bible"]))["ok"])
            self.assertEqual([(p["page"]["label"], p["screens"]) for _, p in f.sent("/bible")],
                             [("Johannes 3,16", [{"monitor": 1, "band": True}])])
            # A Bibeltext key is gone: pressing an old one is refused
            self.assertEqual(f.client.post("/desktop/bibel/open").status_code, 404)

    def test_a_wrong_reference_is_reported_and_the_other_steps_run(self):
        with Fixture(self) as f:
            answer = f.play(f.create(bible="Joh 22,1", desktop=["monitor1", "musik"]))
            self.assertFalse(answer["ok"])
            self.assertIn("Johannes hat 21 Kapitel", json.dumps(answer, ensure_ascii=False))
            self.assertEqual(f.sent("/bible"), [])
            self.assertEqual(len(f.sent("/audio")), 1)

    def test_bible_step_shows_the_overlay_in_the_scene_on_air(self):
        with Fixture(self) as f:
            with patch("app.api.bible._from_this_pc", return_value=True):
                plan = f.client.get("/bible/obs-setup").json()["id"]
                self.assertEqual(f.client.post("/bible/obs-setup", json={"plan": plan}).status_code, 200)
            # Whatever scene is on air (not just a camera), never a cut
            f.obs.program = "PC2"
            answer = f.play(f.create(bible="Joh 3,16", desktop=["@bible"]))
            self.assertTrue(answer["ok"], answer)
            self.assertEqual((f.obs.shown("PC2", MIXER_SOURCE), f.obs.shown("Cam 1", MIXER_SOURCE)), (True, True))
            self.assertEqual((f.obs.program, f.obs.sent("SetCurrentProgramScene")), ("PC2", []))
            self.assertEqual(f.live()["current"]["label"], "Johannes 3,16")
            # Shown already: stays shown (a step never hides it)
            self.assertTrue(f.play(f.create(bible="Röm 8,28", desktop=["@bible"]))["ok"])
            self.assertTrue(f.obs.shown("PC2", MIXER_SOURCE))
            # A scene on air without the source: refused, nothing changes
            f.obs.items["Ende"] = []
            f.obs.program = "Ende"
            answer = f.play(f.create(bible="Joh 3,16", desktop=["@bible"]))
            self.assertFalse(answer["ok"])
            self.assertIn("„Ende“ hat keine Quelle „Bibel (Mixer)“", answer["reason"])
            self.assertEqual(f.obs.program, "Ende")

    def test_key_under_an_open_rows_field_and_its_stop(self):
        with Fixture(self) as f:
            item = f.create(bible="Joh 1,1\nJoh 3,16", desktop=["monitor1", "musik"])
            f.client.put("/bible/settings", json={"outputs": [{"kind": "obs", "mode": "lower"},
                                                              {"kind": "screen", "ip": BEAMER_PC, "monitor": 2,
                                                               "mode": "full"}]})
            r = f.client.post(f"/program/items/{item['id']}/bible/show", json={"reference": "Joh 3,16"})
            # Live at once: OBS (not set up here: said in the answer) and the outputs
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["current"]["label"], r.json()["on_air"]), ("Johannes 3,16", True))
            self.assertIn("hat keine Quelle", r.json()["warning"])
            (pc, payload), = f.sent("/bible")
            self.assertEqual((pc, payload["page"]["label"]), (BEAMER_PC, "Johannes 3,16"))
            # The stop next to the verses: off on every output, the passage stays
            f.agent.clear()
            r = f.client.post("/bible/hide")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["shown"], r.json()["on_air"], r.json()["value"]), (False, False, "Joh 3,16"))
            self.assertEqual(f.sent("/bible"), [(BEAMER_PC, {"action": "hide"})])
            self.assertEqual(f.client.post("/program/items/nix/bible/show", json={"reference": "Ps 23"}).status_code, 404)
            self.assertEqual(f.client.post(f"/program/items/{item['id']}/bible/show", json={}).status_code, 400)
            f.client.put("/bible/settings", json={"outputs": [{"kind": "obs", "mode": "lower"}]})
            sound = f.create(bible="Ps 23", desktop=["musik", "monitor1"])
            r = f.client.post(f"/program/items/{sound['id']}/bible/show", json={"reference": "Ps 23"})
            self.assertEqual(r.status_code, 503, "OBS only, and it is not set up")
            self.assertIn("hat keine Quelle", r.json()["reason"])

    def test_rows_and_shortcuts(self):
        with Fixture(self) as f:
            many = "\n".join(f"Johannes 1,{n}" for n in range(1, 22))
            self.assertEqual(f.client.post("/program/items", json=row("x", bible=many)).status_code, 400)
            r = f.client.post("/program/items", json=row("x", bible="Xyz 1"))
            self.assertEqual(r.status_code, 400)
            self.assertIn("Unbekanntes Buch", r.json()["reason"])
            item = f.create(bible="  Johannes 3,16\n", desktop=["monitor1"])
            self.assertEqual(item["bible"], "Johannes 3,16")
            self.assertIsNone(f.create(bible="  ")["bible"])
            r = f.client.post(f"/program/items/{item['id']}/shortcut")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("bible", r.json()["shortcut"])  # a reading belongs to its row


class BibleWeiterTests(unittest.TestCase):
    """Weiter (POST /program/next) while the running row's Bible text shows:
    every page, then Ausblenden, then the next row; as with a song, the
    step's "key" (GET /program/status "weiter") guards a double press."""

    def weiter(self, f):
        return f.client.get("/program/status").json()["weiter"]

    def test_pages_then_hides_then_the_next_row(self):
        with Fixture(self) as f:
            f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": BEAMER_PC, "monitor": 2,
                                                               "mode": "full"}]})
            first = f.create(bible="Ps 23", desktop=["@bible"])
            second = f.create()
            self.assertTrue(f.play(first)["ok"])
            pages = f.live()["pages"]
            self.assertGreater(pages, 1)
            for page in range(1, pages):
                step = self.weiter(f)
                self.assertEqual((step["step"], step["page"], step["page_count"]), ("page", page, pages))
                f.agent.clear()
                r = f.client.post("/program/next", json={"expected_step": step["key"]})
                self.assertEqual((r.status_code, r.json()["weiter_step"]), (200, "page"), r.text)
                self.assertEqual((f.live()["page"], r.json()["bible"]["page"]), (page, page))
                self.assertEqual(len(f.sent("/bible")), 1, "the next page on the monitor")
            # A second press with the old key (another iPad, a double tap): refused, nothing skipped
            r = f.client.post("/program/next", json={"expected_step": step["key"]})
            self.assertEqual((r.status_code, r.json()["reason"]), (409, "program moved on"))
            step = self.weiter(f)
            self.assertEqual(step["step"], "hide")
            f.agent.clear()
            r = f.client.post("/program/next", json={"expected_step": step["key"]})
            self.assertEqual((r.status_code, r.json()["weiter_step"], f.live()["on_air"]), (200, "hide", False), r.text)
            self.assertEqual(f.sent("/bible"), [(BEAMER_PC, {"action": "hide"})])
            # Then the next row
            self.assertEqual(self.weiter(f), {"step": "row", "key": f"row:{second['id']}", "next_id": second["id"]})
            r = f.client.post("/program/next", json={"expected_step": f"row:{second['id']}"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(f.client.get("/program/status").json()["current_id"], second["id"])

    def test_zurueck_pages_back_and_stays_on_the_first(self):
        """Zurück (POST /program/back) in the running row's Bible text: the
        page before, guarded by its key; on the first page it stays (hint,
        nothing sent); hidden, Zurück chooses the row before as before."""
        with Fixture(self) as f:
            f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": BEAMER_PC, "monitor": 2,
                                                               "mode": "full"}]})
            before = f.create()
            first = f.create(bible="Ps 23", desktop=["@bible"])
            f.play(first)
            self.assertGreater(f.live()["pages"], 1)
            zurueck = lambda: f.client.get("/program/status").json()["zurueck"]
            self.assertEqual((zurueck()["step"], zurueck()["by"]), ("start", "bible"))
            f.client.post("/program/next", json={"expected_step": self.weiter(f)["key"]})
            self.assertEqual(f.live()["page"], 1)
            step = zurueck()
            self.assertEqual((step["step"], step["page"], step["by"]), ("page", 0, "bible"))
            f.agent.clear()
            r = f.client.post("/program/back", json={"expected_step": step["key"]})
            self.assertEqual((r.status_code, r.json()["zurueck_step"], r.json()["bible"]["page"]), (200, "page", 0), r.text)
            self.assertEqual((f.live()["page"], len(f.sent("/bible"))), (0, 1))
            # The same press again (a second device): refused, nothing paged
            r = f.client.post("/program/back", json={"expected_step": step["key"]})
            self.assertEqual((r.status_code, r.json()["reason"]), (409, "program moved on"))
            # On the first page it stays, with a hint
            f.agent.clear()
            r = f.client.post("/program/back", json={"expected_step": zurueck()["key"]})
            self.assertEqual((r.status_code, r.json()["zurueck_step"]), (200, "start"), r.text)
            self.assertIn("Erste Seite", r.json()["hint"])
            self.assertEqual((f.live()["page"], f.live()["on_air"], f.sent("/bible")), (0, True, []))
            self.assertEqual(f.client.get("/program/status").json()["current_id"], first["id"])
            # Hidden: Zurück chooses the row before (nothing starts)
            f.client.post("/bible/hide")
            self.assertEqual(zurueck(), {"step": "row", "key": "end", "back_id": before["id"]})
            r = f.client.post("/program/back")
            self.assertEqual((r.status_code, r.json()["next_id"]), (200, before["id"]), r.text)
            self.assertEqual(f.client.get("/program/status").json()["current_id"], first["id"])

    def test_another_passage_or_none_shown_starts_the_next_row(self):
        with Fixture(self) as f:
            f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": BEAMER_PC, "monitor": 2,
                                                               "mode": "full"}]})
            first = f.create(bible="Ps 23")   # chosen, not shown (no Bibeltext step)
            second = f.create()
            f.play(first)
            self.assertEqual(self.weiter(f)["step"], "row")
            f.client.post("/bible/show", json={"ref": "Joh 3,16"})   # shown by hand: not the row's
            self.assertEqual(self.weiter(f)["step"], "row")
            self.assertEqual(f.client.post("/program/next").status_code, 200)
            self.assertEqual(f.client.get("/program/status").json()["current_id"], second["id"])


class LowerThirdMigrationTests(unittest.TestCase):
    def test_steps_become_the_bible_step(self):
        self.assertEqual(fold_lower_third(["monitor1", "lower-third:beamer2", "@song"])[0], ["monitor1", "@bible", "@song"])
        self.assertEqual(fold_lower_third(["lower-third:a", "lower-third:b", "@bible"])[0], ["@bible"])
        stored = {"desktop": ["lower-third:beamer2", "monitor1"]}
        notes = fold_legacy(stored, {})
        self.assertEqual(stored["desktop"], ["@bible", "monitor1"])
        self.assertIn("'lower-third:beamer2' -> '@bible'", notes[0])
        self.assertEqual(fold_legacy(stored, {}), [], "once")

    def test_api_and_program_file(self):
        with Fixture(self) as f:
            item = f.create(bible="Joh 3,16", desktop=["monitor1", "lower-third:beamer2"])
            self.assertEqual(item["desktop"], ["monitor1", "@bible"])
            payload = f.client.get("/program/export").json()
            self.assertEqual(payload["items"][0]["desktop_names"], ["Anzeige Monitor 1", "Bibeltext"])
            payload["items"][0]["desktop"] = ["monitor1", "lower-third:beamer2"]   # a file from v1.2
            with self.assertLogs("mixer.program_file", "INFO") as logs:
                r = f.client.post("/program/import", json=payload)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["warnings"], [])
            self.assertIn("'@bible'", "\n".join(logs.output))
            now = f.client.get("/program/items").json()[0]
            self.assertEqual((now["desktop"], now["bible"]), (["monitor1", "@bible"], "Joh 3,16"))
            # A file with a Bibeltext key step (and the Bible step): the one step
            payload = f.client.get("/program/export").json()
            payload["items"][0]["desktop"] = ["bibel", "monitor1", "@bible"]
            payload["items"][0].pop("desktop_names", None)
            r = f.client.post("/program/import", json=payload)
            # The Bibeltext key is gone here: its step is dropped (said), the Bible step stays
            self.assertEqual((r.status_code, len(r.json()["warnings"])), (200, 1), r.text)
            self.assertEqual(f.client.get("/program/items").json()[0]["desktop"], ["monitor1", "@bible"])

    def test_obs_fields_of_a_desktop_key_are_ignored_with_a_log_line(self):
        with Fixture(self) as f:
            self.assertTrue(any("obs_lower_third_source ignored" in line and "Beamer Folie" in line
                                for line in f.config_log.output), f.config_log.output)
            listed = {p["id"]: p for p in f.client.get("/desktop/profiles").json()["profiles"]}
            self.assertFalse({"obs_output", "obs_lower_third_source"} & set(listed["beamer2"]))
            base = {"title": "Lesung", "path": "C:\\Bilder\\hg.png", "target_ip": BEAMER_PC}
            r = f.client.post("/desktop/profiles", json={"id": "lesung", **base, "obs_output": True})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(f.client.post("/desktop/lesung/open").status_code, 200)
            (_pc, payload), = f.sent("/display")
            self.assertFalse({"obs_output", "obs_lower_third_source"} & set(payload))  # an agent refuses unknown keys


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class OnlineTests(unittest.TestCase):
    def setUp(self):
        online._cache.clear()
        self.addCleanup(online._cache.clear)
        self.calls = []

    def urlopen(self, answer=None, error=None):
        def opened(request, timeout):
            self.calls.append((request.full_url, timeout))
            if error is not None:
                raise error
            return FakeResponse(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
        return patch("app.bible.online.urllib.request.urlopen", side_effect=opened)

    def test_only_when_configured(self):
        with patch.dict(os.environ, {"BIBLE_API_URL": ""}), self.urlopen({"text": "x"}):
            self.assertFalse(online.configured())
            with self.assertRaisesRegex(BibleError, "BIBLE_API_URL"):
                online.fetch_verse("Ps 23")
        self.assertEqual(self.calls, [])

    def test_configured_url_timeout_and_cache(self):
        with self.urlopen({"text": "  Vers\n eins  "}):
            with patch.dict(os.environ, {"BIBLE_API_URL": "http://bibel.example/api?v=lut&q={reference}"}):
                self.assertEqual(online.fetch_verse("Römer 8,28"), {"reference": "Römer 8,28", "text": "Vers eins"})
                online.fetch_verse("Römer 8,28")
            with patch.dict(os.environ, {"BIBLE_API_URL": "https://bibel.example/api?v=lut"}):
                online.fetch_verse("Psalm 23")
        self.assertEqual(self.calls, [
            ("http://bibel.example/api?v=lut&q=R%C3%B6mer%208%2C28", online.REQUEST_TIMEOUT_SECONDS),
            ("https://bibel.example/api?v=lut&reference=Psalm%2023", online.REQUEST_TIMEOUT_SECONDS),
        ])

    def test_only_http_urls(self):
        for url in ("file:///C:/bibel.json", "ftp://bibel.example/{reference}", "bibel.example/{reference}"):
            with self.subTest(url=url), patch.dict(os.environ, {"BIBLE_API_URL": url}), self.urlopen({"text": "x"}):
                with self.assertRaisesRegex(BibleError, "http"):
                    online.fetch_verse("Ps 23")
        self.assertEqual(self.calls, [])

    def test_errors_become_a_reason(self):
        cases = [
            (dict(error=urllib.error.URLError("timed out")), "nicht erreichbar"),
            (dict(answer=b"<html>"), "nicht erreichbar"),
            (dict(answer={"error": "not found"}), "keinen Vers"),
            (dict(answer=b" " * (online.MAX_RESPONSE_BYTES + 1)), "zu groß"),
        ]
        with patch.dict(os.environ, {"BIBLE_API_URL": "https://bibel.example/{reference}"}):
            for kwargs, reason in cases:
                with self.subTest(reason=reason), self.urlopen(**kwargs):
                    with self.assertRaisesRegex(BibleError, reason):
                        online.fetch_verse("Ps 23")
        self.assertEqual(online._cache, {})  # nothing wrong is kept

    def test_deadline(self):
        def slow(_reference):
            time.sleep(0.5)
            return {"reference": "x", "text": "x"}
        with patch.object(online, "TOTAL_TIMEOUT_SECONDS", 0.05), patch.object(online, "fetch_verse", slow):
            with self.assertRaisesRegex(BibleError, "antwortet nicht"):
                asyncio.run(online.fetch_verse_async("Ps 23"))

    def test_used_without_a_translation(self):
        with Fixture(self, install=False) as f, \
                patch.dict(os.environ, {"BIBLE_API_URL": "https://bibel.example/{reference}"}), \
                patch.object(online, "fetch_verse", lambda ref: {"reference": ref, "text": f"Text von {ref}"}):
            status = f.client.get("/bible/status").json()
            self.assertEqual((status["online"], status["hint"], status["overlay_source"]), (True, None, MIXER_SOURCE))
            live = f.client.post("/bible/show", json={"ref": "joh 3,16-18"}).json()
            self.assertEqual((live["current"]["label"], live["translation"]), ("Johannes 3,16–18", "Online"))
            self.assertEqual(live["current"]["verses"][0]["text"], "Text von Johannes 3,16–18")


if __name__ == "__main__":
    unittest.main()
