"""Zurück, the mirror of Weiter (POST /program/back, app/program_steps.py).

Verifies: in the running row's song Zurück shows the previous slide, from
black the slide it hid (after the end the last one), and on the first slide
it stays (200 with a hint, nothing sent); without a song the row before
becomes "Als Nächstes" (next_chosen, back_id) and nothing starts, a second
Zurück goes one more row back, at the first row 409 "nothing before", the
next Weiter starts the chosen row and ends the choice; PLAY ends it too;
hidden rows are skipped; two devices pressing at once (same
"expected_step") step once; a song whose window does not answer hands
Zurück on to the program; the catalog keys "Programm weiter" / "Programm
zurück" run the same calls and are refused as a row step (they would wait
for the program, which waits for the row). No request leaves the process
(display_agent._post is replaced).

Run from mixer_mute_service:  python -m tests.test_program_back
"""

import os
import threading
import unittest
import urllib.error

from tests.helpers import use_app_config  # noqa: E402

_tmp = use_app_config("mixer_program_back_",
    "desktop_display:\n  enabled: true\n  token_env: PROGRAM_BACK_TOKEN\n  profiles: {}\n")
os.environ["PROGRAM_BACK_TOKEN"] = "test-token"

from fastapi.testclient import TestClient  # noqa: E402

import app.display_agent as display_agent  # noqa: E402
from app.main import app  # noqa: E402

SONG = """<?xml version="1.0" encoding="UTF-8"?>
<foilpresenterfolie version="00300.000105"><titel><titelstring>Testlied</titelstring></titel>
<strophen><strophe><key>1</key><text>Eins</text></strophe><strophe><key>2</key><text>Zwei</text></strophe>
<strophe><key>3</key><text>Drei</text></strophe></strophen>
</foilpresenterfolie>"""
ANZEIGE = "192.168.188.11"
SONG_ID = "Testlied.foil"


class FakeAgents:
    def __init__(self):
        self.calls = []
        self.down = False
        self.lock = threading.Lock()

    def __call__(self, url, token, payload, timeout):
        with self.lock:
            self.calls.append((url.rsplit("/", 1)[-1], payload))
        if self.down and url.endswith("/song"):
            raise urllib.error.URLError("down")
        if url.endswith("/songs/library"):
            return {"ok": True, "files": [{"name": SONG_ID, "xml": SONG}], "truncated": False}
        return {"ok": True, "action": payload.get("action")}

    def song_calls(self):
        return [payload for path, payload in self.calls if path == "song"]


class ProgramBackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agents = FakeAgents()
        cls._post = display_agent._post
        display_agent._post = cls.agents
        cls.client = TestClient(app).__enter__()
        r = cls.client.put("/songs/settings", json={
            "library_path": "C:\\Lieder", "title_slide": False, "targets": [{"ip": ANZEIGE, "monitor": 2}]})
        assert r.status_code == 200, r.text
        assert cls.client.post("/songs/library/reload").status_code == 200

    @classmethod
    def tearDownClass(cls):
        cls.client.__exit__(None, None, None)
        display_agent._post = cls._post

    def setUp(self):
        self.agents.down = False
        for item in self.client.get("/program/items").json():
            self.client.delete(f"/program/items/{item['id']}")
        self.client.post("/program/reset")
        self.client.post("/songs/hide")
        self.agents.calls.clear()
        self.a = self.add("10:00", "Begrüßung")
        self.b = self.add("10:05", "Lied", song=SONG_ID)
        self.c = self.add("10:10", "Predigt")
        self.d = self.add("10:20", "Segen")

    def add(self, time, title, **fields):
        r = self.client.post("/program/items", json={"time": time, "title": title, **fields})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["item"]["id"]

    def status(self):
        return self.client.get("/program/status").json()

    def live(self):
        body = self.client.get("/songs/live").json()
        return body["song_id"], body["slide"], body["blank"]

    def weiter(self, **body):
        return self.client.post("/program/next", json=body or None)

    def back(self, **body):
        return self.client.post("/program/back", json=body or None)

    def played_at(self, item_id):
        return next(i["last_played_at"] for i in self.client.get("/program/items").json() if i["id"] == item_id)

    def to_song(self):
        self.weiter()
        self.assertEqual(self.weiter().json()["program_item_id"], self.b)
        self.assertEqual(self.live(), (SONG_ID, 0, False))

    def test_back_through_the_song(self):
        self.to_song()
        self.weiter()
        self.weiter()
        self.assertEqual(self.live(), (SONG_ID, 2, False))
        zurueck = self.status()["zurueck"]
        self.assertEqual((zurueck["step"], zurueck["slide"], zurueck["by"]), ("slide", 1, "song"))
        r = self.back()
        self.assertEqual((r.status_code, r.json()["zurueck_step"], r.json()["slide"]), (200, "slide", 1))
        self.assertEqual(self.back().json()["slide"], 0)
        # First slide: it stays (no jump into the row before), with a hint; nothing sent.
        self.assertEqual(self.status()["zurueck"]["step"], "start")
        sent = len(self.agents.song_calls())
        r = self.back()
        self.assertEqual((r.status_code, r.json()["zurueck_step"]), (200, "start"))
        self.assertIn("Erste Folie", r.json()["hint"])
        self.assertEqual((self.live(), len(self.agents.song_calls())), ((SONG_ID, 0, False), sent))
        self.assertEqual(self.status()["current_id"], self.b)

    def test_back_from_black(self):
        self.to_song()
        for _ in range(3):
            self.weiter()
        self.assertEqual(self.live(), (SONG_ID, 2, True))       # black after the end
        self.assertEqual(self.back().json()["slide"], 2)         # the last slide again
        self.client.post("/songs/prev")
        self.client.post("/songs/blank")                          # black mid-song
        self.assertEqual((self.back().json()["slide"], self.live()), (1, (SONG_ID, 1, False)))

    def test_back_without_a_song_chooses_the_row_before(self):
        self.to_song()
        self.client.post("/songs/hide")                           # the song is gone: Zurück is the program's
        self.assertEqual(self.weiter().json()["program_item_id"], self.c)
        status = self.status()
        self.assertEqual((status["current_id"], status["next_id"], status["back_id"]), (self.c, self.d, self.b))
        self.assertEqual(status["zurueck"], {"step": "row", "key": f"row:{self.d}", "back_id": self.b})
        played = self.played_at(self.b)
        r = self.back()
        self.assertEqual((r.status_code, r.json()["zurueck_step"], r.json()["next_id"]), (200, "row", self.b))
        status = self.status()
        self.assertEqual((status["current_id"], status["next_id"], status["next_chosen"], status["back_id"]),
                         (self.c, self.b, True, self.a))
        self.assertEqual(self.played_at(self.b), played)          # nothing started
        self.assertEqual(self.back().json()["next_id"], self.a)
        r = self.back()
        self.assertEqual((r.status_code, r.json()["reason"]), (409, "nothing before"))
        self.assertEqual(self.status()["zurueck"]["step"], "none")
        # Weiter starts the chosen row and ends the choice.
        self.assertEqual(self.weiter().json()["program_item_id"], self.a)
        status = self.status()
        self.assertEqual((status["current_id"], status["next_id"], status["next_chosen"]), (self.a, self.b, False))

    def test_play_ends_the_choice_and_hidden_rows_are_skipped(self):
        self.client.post(f"/program/items/{self.d}/play")
        self.client.post(f"/program/items/{self.c}/hidden", json={"hidden": True})
        self.assertEqual(self.status()["back_id"], self.b)       # C hidden: B
        self.back()
        self.assertEqual(self.status()["next_id"], self.b)
        self.client.post(f"/program/items/{self.a}/play")
        status = self.status()
        self.assertEqual((status["current_id"], status["next_id"], status["next_chosen"]), (self.a, self.b, False))

    def test_two_devices_press_back_at_once_step_once(self):
        self.client.post(f"/program/items/{self.d}/play")
        key = self.status()["zurueck"]["key"]
        barrier, results = threading.Barrier(2, timeout=5), []

        def press():
            barrier.wait()
            r = self.back(expected_step=key)
            results.append((r.status_code, r.json()))

        threads = [threading.Thread(target=press) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        self.assertEqual(next(body for code, body in results if code == 409)["reason"], "program moved on")
        self.assertEqual(self.status()["next_id"], self.c)       # one row back, not two

    def test_two_devices_press_back_in_the_song_step_once(self):
        self.to_song()
        self.weiter()
        self.weiter()
        key = self.status()["zurueck"]["key"]
        barrier, results = threading.Barrier(2, timeout=5), []

        def press():
            barrier.wait()
            results.append(self.back(expected_step=key).status_code)

        threads = [threading.Thread(target=press) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(self.live(), (SONG_ID, 1, False))

    def test_dead_song_window_hands_back_to_the_program(self):
        self.to_song()
        self.weiter()
        self.agents.down = True
        self.client.post("/songs/prev")                          # fails: every song screen is down
        zurueck = self.status()["zurueck"]
        self.assertEqual((zurueck["step"], zurueck["back_id"]), ("row", self.a))
        self.assertIn("Liedfenster nicht erreichbar", zurueck["song_down"])
        self.assertEqual(self.back().json()["next_id"], self.a)

    def test_catalog_keys_run_weiter_and_zurueck(self):
        keys = {b["id"]: b for b in self.client.get("/companion/buttons").json()["buttons"]}
        self.assertEqual(keys["native-program-next"]["label"], "Programm weiter")
        self.assertEqual(keys["native-program-back"]["label"], "Programm zurück")
        r = self.client.post("/companion/buttons/native-program-next/press")
        self.assertEqual((r.status_code, r.json()["program_item_id"]), (200, self.a), r.text)
        self.client.post("/companion/buttons/native-program-next/press")   # the song row
        r = self.client.post("/companion/buttons/native-program-next/press")
        self.assertEqual((r.status_code, r.json()["weiter_step"]), (200, "slide"))
        r = self.client.post("/companion/buttons/native-program-back/press")
        self.assertEqual((r.status_code, r.json()["zurueck_step"], r.json()["slide"]), (200, "slide", 0))

    def test_program_keys_are_refused_as_a_row_step(self):
        row = self.add("10:30", "Schleife", desktop=["key:native-program-next"])
        r = self.client.post(f"/program/items/{row}/play")
        self.assertEqual(r.status_code, 200, r.text)               # the row runs, that step does not
        failed = [entry for entry in r.json().get("linked_actions", []) if entry.get("ok") is False]
        self.assertTrue(any("Programm weiter/zurück" in str(entry.get("reason")) for entry in failed), r.text)
        self.assertEqual(self.status()["current_id"], row)

    def test_bad_expected_step(self):
        self.assertEqual(self.back(expected_step=["x"]).status_code, 400)


if __name__ == "__main__":
    unittest.main()
