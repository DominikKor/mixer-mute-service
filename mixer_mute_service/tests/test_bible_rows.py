"""Bible verses in program rows (app/bible.py, app/api/program.py).

Verifies: the verse API is asked with a timeout, off the event loop, only
over http(s), its answer bounded and cached; errors become a clear reason. A
row's verses are looked up once per start and shown through the row's
picture keys in the agent's song window (in a form the agent takes: the song
look, #rrggbb colours), sound keys still play; with "OBS output" on a key the
verses also go into its OBS text source, and the step "lower-third:<key>"
sets or toggles that source. The verse keys of an open row show one verse
now. Rows refuse more than 20 references, shortcuts never carry verses, the
program file names a lower-third step's key; the OBS fields of a key are
checked on save and never reach the display agent.

The verse API, the display agents and OBS are faked; nothing leaves the process.
"""

import asyncio
import io
import json
import os
import time
import unittest
import urllib.error
from unittest.mock import AsyncMock, patch

from tests.helpers import app_client

from app import bible
from app.api import program as program_api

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
VERSES = {"Johannes 1,1": "Am Anfang war das Wort.", "Johannes 3,16": "Denn also hat Gott die Welt geliebt."}

try:  # the agent's own check of a /song request (the agent needs tkinter)
    from desktop_agent.show_image_agent import _valid_song_request
except Exception:  # noqa: BLE001
    _valid_song_request = None


def row(title, **extra):
    return {"time": "10:00", "title": title, "person": "", "group": "", **extra}


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()


class BibleApiTests(unittest.TestCase):
    def setUp(self):
        bible._cache.clear()
        self.addCleanup(bible._cache.clear)
        self.calls = []

    def urlopen(self, answer=None, error=None):
        def opened(request, timeout):
            self.calls.append((request.full_url, timeout))
            if error is not None:
                raise error
            return FakeResponse(answer if isinstance(answer, bytes) else json.dumps(answer).encode())
        return patch("app.bible.urllib.request.urlopen", side_effect=opened)

    def test_default_url_timeout_and_cache(self):
        with patch.dict(os.environ, {"BIBLE_API_URL": ""}), \
                self.urlopen({"reference": "John 3:16", "text": "  For God\n so loved  "}):
            verse = bible.fetch_verse("Johannes 3,16")
            again = bible.fetch_verse("Johannes 3,16")
        self.assertEqual(verse, {"reference": "John 3:16", "text": "For God so loved"})
        self.assertEqual(again, verse)
        self.assertEqual(self.calls, [("https://bible-api.com/Johannes%203%2C16", bible.REQUEST_TIMEOUT_SECONDS)])

    def test_configured_url_with_and_without_placeholder(self):
        with self.urlopen({"text": "Vers"}):
            with patch.dict(os.environ, {"BIBLE_API_URL": "http://bibel.example/api?v=lut&q={reference}"}):
                self.assertEqual(bible.fetch_verse("Röm 8,28")["reference"], "Röm 8,28")  # none in the answer
            with patch.dict(os.environ, {"BIBLE_API_URL": "https://bibel.example/api?v=lut"}):
                bible.fetch_verse("Ps 23")
        self.assertEqual([url for url, _ in self.calls], [
            "http://bibel.example/api?v=lut&q=R%C3%B6m%208%2C28",
            "https://bibel.example/api?v=lut&reference=Ps%2023",
        ])

    def test_only_http_urls(self):
        for url in ("file:///C:/bibel.json", "ftp://bibel.example/{reference}", "bibel.example/{reference}"):
            with self.subTest(url=url), patch.dict(os.environ, {"BIBLE_API_URL": url}), self.urlopen({"text": "x"}):
                with self.assertRaisesRegex(bible.BibleError, "http"):
                    bible.fetch_verse("Ps 23")
        self.assertEqual(self.calls, [])

    def test_errors_become_a_reason(self):
        cases = [
            (dict(error=urllib.error.URLError("timed out")), "nicht erreichbar"),
            (dict(answer=b"<html>"), "nicht erreichbar"),
            (dict(answer={"error": "not found"}), "keinen Vers"),
            (dict(answer=b" " * (bible.MAX_RESPONSE_BYTES + 1)), "zu groß"),
        ]
        for kwargs, reason in cases:
            with self.subTest(reason=reason), self.urlopen(**kwargs):
                with self.assertRaisesRegex(bible.BibleError, reason):
                    bible.fetch_verse("Ps 23")
        self.assertEqual(bible._cache, {})  # nothing wrong is kept

    def test_references_and_length(self):
        with self.assertRaises(bible.BibleError):
            bible.check_references(" ;\n ")
        with self.assertRaises(bible.BibleError):
            bible.check_references("x" * (bible.MAX_REFERENCE_LENGTH + 1))
        self.assertEqual(len(bible.check_references("\n".join(["Ps 23", ""] * 20))), 20)  # blank lines don't count
        with self.assertRaisesRegex(bible.BibleError, "zu lang"):
            bible.combined([{"reference": "Ps 119", "text": "x" * (bible.MAX_TEXT_LENGTH + 1)}])

    def test_async_lookup_has_a_deadline(self):
        def slow(_value):
            time.sleep(0.5)
            return []
        with patch.object(bible, "TOTAL_TIMEOUT_SECONDS", 0.05), patch.object(bible, "fetch_verses", slow):
            with self.assertRaisesRegex(bible.BibleError, "antwortet nicht"):
                asyncio.run(bible.fetch_verses_async("Ps 23"))


class Fixture:
    def __init__(self, test):
        self.test = test
        self.agent = []         # (pc, path, payload)
        self.lookups = []

    def post(self, url, _token, payload, timeout):
        pc, path = url.removeprefix("http://").split(":", 1)
        self.agent.append((pc, "/" + path.split("/", 1)[1], payload))
        return {"ok": True}

    def fetch(self, reference):
        self.lookups.append(reference)
        if reference not in VERSES:
            raise bible.BibleError(f"Bibel-API lieferte keinen Vers für {reference}")
        return {"reference": reference, "text": VERSES[reference]}

    def __enter__(self):
        self.ctx = app_client(PROFILES, env=ENV)
        self.client, self.folder = self.ctx.__enter__()
        self.obs = AsyncMock(return_value={"ok": True, "shown": True})
        self.patches = [patch("app.display_agent._post", self.post),
                        patch("app.bible.fetch_verse", self.fetch),
                        patch.object(program_api, "SETTLE_SECONDS", 0.0),
                        patch.object(self.client.app.state.native_controls, "press", self.obs)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        return self.ctx.__exit__(*exc)

    def create(self, **fields):
        r = self.client.post("/program/items", json=row("Lesung", **fields))
        self.test.assertEqual(r.status_code, 200, r.text)
        return r.json()["item"]

    def play(self, item):
        return self.client.post(f"/program/items/{item['id']}/play").json()

    def sent(self, path):
        return [(pc, payload) for pc, p, payload in self.agent if p == path]


class BibleRowTests(unittest.TestCase):
    def test_a_row_shows_its_verses_through_its_picture_keys(self):
        with Fixture(self) as f:
            item = f.create(bible="Johannes 1,1\nJohannes 3,16", desktop=["monitor1", "musik", "beamer2"])
            answer = f.play(item)
            self.assertTrue(answer["ok"], answer)
            self.assertEqual(f.lookups, ["Johannes 1,1", "Johannes 3,16"])  # once per start, not per key
            shown = f.sent("/song")
            self.assertEqual([(pc, payload["monitor"], payload["fullscreen"]) for pc, payload in shown],
                             [(BEAMER_PC, 1, False), (BEAMER_PC, 2, True)])
            payload = shown[0][1]
            self.assertEqual(payload["title"], "Johannes 1,1; Johannes 3,16")
            self.assertEqual(payload["text"], "Am Anfang war das Wort.\nDenn also hat Gott die Welt geliebt.")
            if _valid_song_request is not None:
                self.assertTrue(_valid_song_request(payload), payload)  # the agent takes it
            self.assertEqual(f.sent("/display"), [])                      # instead of the keys' own files
            self.assertEqual([p["path"] for _, p in f.sent("/audio")], ["C:\\Musik\\bg.mp3"])  # sound still plays
            # beamer2 has its OBS output on: the verses also go into its text source
            f.obs.assert_awaited_once_with({"type": "obs-text-set", "source": "Bibeltext",
                                            "text": f"{payload['title']}\n{payload['text']}"})

    def test_a_row_without_verses_runs_its_keys_as_before(self):
        with Fixture(self) as f:
            self.assertTrue(f.play(f.create(desktop=["monitor1"]))["ok"])
            self.assertEqual(len(f.sent("/display")), 1)
            self.assertEqual((f.sent("/song"), f.lookups), ([], []))

    def test_a_failed_lookup_is_reported_and_the_other_steps_run(self):
        with Fixture(self) as f:
            answer = f.play(f.create(bible="Unbekannt 99", desktop=["monitor1", "musik"]))
            self.assertFalse(answer["ok"])
            self.assertIn("keinen Vers für Unbekannt 99", json.dumps(answer, ensure_ascii=False))
            self.assertEqual(f.sent("/song"), [])
            self.assertEqual(len(f.sent("/audio")), 1)

    def test_lower_third_step(self):
        with Fixture(self) as f:
            plain = f.create(desktop=["lower-third:beamer2"])
            self.assertTrue(f.play(plain)["ok"])
            f.obs.assert_awaited_once_with({"type": "obs-text-toggle", "source": "Bibeltext"})
            f.obs.reset_mock()
            with_verse = f.create(bible="Johannes 3,16", desktop=["lower-third:beamer2"])
            self.assertTrue(f.play(with_verse)["ok"])
            f.obs.assert_awaited_once_with({"type": "obs-text-set", "source": "Bibeltext",
                                            "text": "Johannes 3,16\nDenn also hat Gott die Welt geliebt."})
            self.assertEqual(f.sent("/song"), [])
            # A key without OBS output: refused with a reason, nothing sent
            f.obs.reset_mock()
            answer = f.play(f.create(desktop=["lower-third:monitor1"]))
            self.assertFalse(answer["ok"])
            self.assertIn("OBS-Ausgabe", json.dumps(answer, ensure_ascii=False))
            f.obs.assert_not_awaited()
            r = f.client.post("/program/items", json=row("x", desktop=["lower-third:weg"]))
            self.assertEqual(r.status_code, 400)

    def test_verse_key_of_an_open_row(self):
        with Fixture(self) as f:
            item = f.create(bible="Johannes 1,1\nJohannes 3,16", desktop=["monitor1", "musik"])
            r = f.client.post(f"/program/items/{item['id']}/bible/show", json={"reference": "Johannes 3,16"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["destinations"], ["monitor1"])
            (pc, payload), = f.sent("/song")
            self.assertEqual((pc, payload["title"]), (BEAMER_PC, "Johannes 3,16"))
            f.obs.assert_not_awaited()  # monitor1 has no OBS output
            self.assertEqual(f.client.post("/program/items/nix/bible/show", json={"reference": "Ps 23"}).status_code, 404)
            self.assertEqual(f.client.post(f"/program/items/{item['id']}/bible/show", json={}).status_code, 400)
            sound = f.create(bible="Ps 23", desktop=["musik"])
            r = f.client.post(f"/program/items/{sound['id']}/bible/show", json={"reference": "Johannes 1,1"})
            self.assertEqual(r.status_code, 400)
            self.assertIn("Desktop-Taste", r.json()["reason"])

    def test_verse_lookup_route(self):
        with Fixture(self) as f:
            r = f.client.get("/bible/verse", params={"reference": "Johannes 1,1; Johannes 3,16"})
            self.assertEqual(r.status_code, 200)
            self.assertEqual(r.json()["reference"], "Johannes 1,1; Johannes 3,16")
            self.assertEqual(f.client.get("/bible/verse", params={"reference": "Nix 1"}).status_code, 400)

    def test_rows_and_shortcuts(self):
        with Fixture(self) as f:
            many = "\n".join(f"Johannes 1,{n}" for n in range(1, 22))
            self.assertEqual(f.client.post("/program/items", json=row("x", bible=many)).status_code, 400)
            item = f.create(bible="  Johannes 3,16\n", desktop=["monitor1"])
            self.assertEqual(item["bible"], "Johannes 3,16")
            self.assertIsNone(f.create(bible="  ")["bible"])
            r = f.client.post(f"/program/items/{item['id']}/shortcut")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertNotIn("bible", r.json()["shortcut"])  # a reading belongs to its row

    def test_program_file_names_the_lower_third_key(self):
        with Fixture(self) as f:
            f.create(bible="Johannes 3,16", desktop=["monitor1", "lower-third:beamer2"])
            payload = f.client.get("/program/export").json()
            exported = payload["items"][0]
            self.assertEqual(exported["bible"], "Johannes 3,16")
            self.assertEqual(exported["desktop_names"], ["Anzeige Monitor 1", "Beamer Folie"])
            # A file from a PC whose key has another ID: found by its name
            exported["desktop"] = ["monitor1", "lower-third:anders"]
            r = f.client.post("/program/import", json=payload)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(r.json()["warnings"], [])
            now = f.client.get("/program/items").json()[0]
            self.assertEqual((now["desktop"], now["bible"]), (["monitor1", "lower-third:beamer2"], "Johannes 3,16"))


class ProfileObsFieldTests(unittest.TestCase):
    def test_obs_output_needs_a_source_and_stays_in_the_service(self):
        base = {"title": "Lesung", "path": "C:\\Bilder\\hg.png", "target_ip": BEAMER_PC}
        with Fixture(self) as f:
            r = f.client.post("/desktop/profiles", json={"id": "lesung", **base, "obs_output": True})
            self.assertEqual(r.status_code, 400)
            self.assertIn("OBS", r.json()["reason"])
            r = f.client.post("/desktop/profiles", json={"id": "lesung", **base, "obs_output": True,
                                                         "obs_lower_third_source": "Bibeltext"})
            self.assertEqual(r.status_code, 200, r.text)
            listed = {p["id"]: p for p in f.client.get("/desktop/profiles").json()["profiles"]}
            self.assertEqual((listed["lesung"]["obs_output"], listed["lesung"]["obs_lower_third_source"]),
                             (True, "Bibeltext"))
            self.assertIn("obs_lower_third_source: Bibeltext", (f.folder / "config.yaml").read_text(encoding="utf-8")
                          .replace('"', ""))
            self.assertEqual(f.client.post("/desktop/lesung/open").status_code, 200)
            (_pc, payload), = f.sent("/display")
            self.assertFalse({"obs_output", "obs_lower_third_source"} & set(payload))  # an agent refuses unknown keys


if __name__ == "__main__":
    unittest.main()
