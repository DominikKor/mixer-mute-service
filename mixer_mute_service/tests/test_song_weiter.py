"""Weiter in a program row's song (app/songs.py song_weiter, POST /program/next).

Verifies: while the running row's song is on screen, Weiter shows its next
slide, after the last one black (the song window stays), and only the press
after black starts the next row; GET /program/status "weiter" says what the
next press does (slide, blank, row, end); a blanked slide comes back first;
PLAY on another row still jumps at once; a song that is not the running
row's (shown by hand, or the window closed) does not hold Weiter up; two
presses at once from two devices (same "expected_step") step once, the
other gets 409 "program moved on"; two presses without it step twice but
never skip past black into the next row in one go; old pages
(expected_next_id only) still work; a song window that does not answer
never traps Weiter (the failed press says so, the next starts the next row). No request leaves the process
(display_agent._post is replaced).

Run from mixer_mute_service:  python -m tests.test_song_weiter
"""

import os
import threading
import unittest
import urllib.error

from tests.helpers import use_app_config  # noqa: E402

_tmp = use_app_config("mixer_song_weiter_",
    "desktop_display:\n  enabled: true\n  token_env: SONG_WEITER_TOKEN\n  profiles: {}\n")
os.environ["SONG_WEITER_TOKEN"] = "test-token"

from fastapi.testclient import TestClient  # noqa: E402

import app.display_agent as display_agent  # noqa: E402
from app.main import app  # noqa: E402

SONG = """<?xml version="1.0" encoding="UTF-8"?>
<foilpresenterfolie version="00300.000105"><titel><titelstring>Testlied</titelstring></titel>
<strophen><strophe><key>1</key><text>Eins</text></strophe><strophe><key>2</key><text>Zwei</text></strophe>
<strophe><key>3</key><text>Drei</text></strophe></strophen>
</foilpresenterfolie>"""
OTHER = SONG.replace("Testlied", "Anderes")
ANZEIGE = "192.168.188.11"
SONG_ID = "Testlied.foil"


class FakeAgents:
    """Display agents: every call answers ok; the library has two songs."""

    def __init__(self):
        self.calls = []
        self.down = False   # the display PC is off: every call fails
        self.lock = threading.Lock()

    def __call__(self, url, token, payload, timeout):
        with self.lock:
            self.calls.append((url.rsplit("/", 1)[-1], payload))
        if self.down and url.endswith("/song"):
            raise urllib.error.URLError("down")
        if url.endswith("/songs/library"):
            return {"ok": True, "files": [{"name": "Testlied.foil", "xml": SONG},
                                          {"name": "Anderes.foil", "xml": OTHER}], "truncated": False}
        return {"ok": True, "action": payload.get("action")}

    def song_actions(self):
        return [payload["action"] for path, payload in self.calls if path == "song"]


class SongWeiterTest(unittest.TestCase):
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
        self.song_row = self.add("10:00", "Lied", song=SONG_ID)
        self.next_row = self.add("10:05", "Predigt")

    def add(self, time, title, **fields):
        r = self.client.post("/program/items", json={"time": time, "title": title, **fields})
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["item"]["id"]

    def weiter(self):
        return self.client.get("/program/status").json()["weiter"]

    def live(self):
        body = self.client.get("/songs/live").json()
        return body["song_id"], body["slide"], body["blank"]

    def press(self, **body):
        return self.client.post("/program/next", json=body or None)

    def start_song_row(self):
        r = self.press()
        self.assertEqual((r.status_code, r.json()["program_item_id"]), (200, self.song_row), r.text)
        self.assertEqual(self.live(), (SONG_ID, 0, False))

    def test_slides_then_black_then_next_row(self):
        self.assertEqual(self.weiter(), {"step": "row", "key": f"row:{self.song_row}", "next_id": self.song_row})
        self.start_song_row()
        self.assertEqual(self.weiter(), {"step": "slide", "key": f"song:{SONG_ID}:0:0", "slide": 1, "slide_count": 3, "by": "song"})
        r = self.press()
        self.assertEqual((r.status_code, r.json()["weiter_step"], r.json()["slide"]), (200, "slide", 1))
        self.assertEqual(self.press().json()["slide"], 2)
        self.assertEqual(self.weiter()["step"], "blank")
        r = self.press()
        self.assertEqual((r.json()["weiter_step"], r.json()["blank"]), ("blank", True))
        self.assertEqual(self.live(), (SONG_ID, 2, True))     # black, the song window stays
        self.assertNotIn("hide", self.agents.song_actions())
        self.assertEqual(self.client.get("/program/status").json()["current_id"], self.song_row)
        self.assertEqual(self.weiter(), {"step": "row", "key": f"row:{self.next_row}", "next_id": self.next_row})
        r = self.press()
        self.assertEqual((r.status_code, r.json()["program_item_id"]), (200, self.next_row))
        self.assertEqual(self.weiter(), {"step": "end", "key": "end"})
        self.assertEqual(self.press().json()["reason"], "program finished")
        self.assertEqual(self.agents.song_actions(), ["show", "show", "show", "blank"])

    def test_song_dock_and_songs_next_step_the_same(self):
        # /songs/next (Liedanzeige, arrow keys) and Weiter step through one plan.
        self.start_song_row()
        self.assertEqual(self.client.post("/songs/next").json()["slide"], 1)
        self.assertEqual(self.weiter()["slide"], 2)
        self.assertEqual(self.press().json()["slide"], 2)

    def test_blanked_slide_comes_back_first(self):
        self.start_song_row()
        self.client.post("/songs/blank")
        self.assertEqual(self.weiter(), {"step": "slide", "key": f"song:{SONG_ID}:0:1", "slide": 0, "slide_count": 3, "by": "song"})
        r = self.press()
        self.assertEqual((r.json()["slide"], r.json()["blank"]), (0, False))

    def test_play_on_another_row_jumps(self):
        self.start_song_row()
        r = self.client.post(f"/program/items/{self.next_row}/play")
        self.assertEqual((r.status_code, r.json()["program_item_id"]), (200, self.next_row))

    def test_song_not_on_screen_does_not_hold_weiter(self):
        self.start_song_row()
        self.client.post("/songs/hide")                        # "Aus"
        self.assertEqual(self.weiter()["step"], "row")
        self.assertEqual(self.press().json()["program_item_id"], self.next_row)

    def test_other_song_on_screen_does_not_hold_weiter(self):
        self.start_song_row()
        self.client.post("/songs/show", json={"song_id": "Anderes.foil", "slide": 0})   # shown by hand
        self.assertEqual(self.weiter()["step"], "row")
        self.assertEqual(self.press().json()["program_item_id"], self.next_row)

    def test_row_without_song_unchanged(self):
        third = self.add("10:10", "Segen")
        self.client.post(f"/program/items/{self.next_row}/play")
        self.assertEqual(self.weiter(), {"step": "row", "key": f"row:{third}", "next_id": third})
        self.assertEqual(self.press(expected_next_id=third).json()["program_item_id"], third)

    def test_two_devices_press_at_once_step_once(self):
        self.start_song_row()
        key = self.weiter()["key"]
        barrier, results = threading.Barrier(2, timeout=5), []

        def press():
            barrier.wait()
            r = self.press(expected_next_id=self.next_row, expected_step=key)
            results.append((r.status_code, r.json()))

        threads = [threading.Thread(target=press) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(code for code, _ in results), [200, 409])
        refused = next(body for code, body in results if code == 409)
        self.assertEqual(refused["reason"], "program moved on")
        self.assertEqual(self.live(), (SONG_ID, 1, False))      # one slide on, not two
        self.assertEqual(self.agents.song_actions(), ["show", "show"])

    def test_double_press_after_black_never_skips_a_row(self):
        self.start_song_row()
        self.press()
        self.press()
        key = self.weiter()["key"]                              # last slide: Weiter blanks
        self.assertEqual(self.press(expected_step=key).json()["weiter_step"], "blank")
        r = self.press(expected_step=key)                       # the double tap's second press
        self.assertEqual((r.status_code, r.json()["reason"]), (409, "program moved on"))
        self.assertEqual(self.client.get("/program/status").json()["current_id"], self.song_row)
        # A stale page that still thinks the next row is due, while a slide is next: refused too.
        self.client.post("/songs/prev")
        r = self.press(expected_step=f"row:{self.next_row}")
        self.assertEqual((r.status_code, r.json()["reason"]), (409, "program moved on"))
        self.assertEqual(self.live(), (SONG_ID, 2, False))

    def test_presses_without_expectation_step_one_each(self):
        # Companion / Stream Deck send no body: each press is one step, in order.
        self.start_song_row()
        results = []
        threads = [threading.Thread(target=lambda: results.append(self.press().json())) for _ in range(3)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(r.get("weiter_step") for r in results), ["blank", "slide", "slide"])
        self.assertEqual(self.live(), (SONG_ID, 2, True))
        self.assertEqual(self.client.get("/program/status").json()["current_id"], self.song_row)

    def test_dead_song_window_never_traps_weiter(self):
        # The display PC goes off mid-song: the press that finds it down says
        # so, the next one starts the next row (also from Companion, no body).
        self.start_song_row()
        self.agents.down = True
        r = self.press()
        self.assertEqual(r.status_code, 502, r.text)
        self.assertEqual(r.json()["reason"], "Liedfenster nicht erreichbar – Weiter startet den nächsten Programmpunkt")
        self.assertEqual(r.json()["slide"], 0)                  # nothing moved on
        weiter = self.weiter()
        self.assertEqual((weiter["step"], weiter["next_id"]), ("row", self.next_row))
        self.assertIn("Liedfenster nicht erreichbar", weiter["song_down"])
        r = self.press(expected_step=weiter["key"])
        self.assertEqual((r.status_code, r.json()["program_item_id"]), (200, self.next_row), r.text)

    def test_song_window_already_down_goes_on_at_once(self):
        self.start_song_row()
        self.agents.down = True
        self.client.post("/songs/next")                        # failed elsewhere (Liedanzeige)
        self.assertEqual(self.weiter()["step"], "row")
        r = self.press()
        self.assertEqual((r.status_code, r.json()["program_item_id"]), (200, self.next_row), r.text)

    def test_bad_expected_step(self):
        self.assertEqual(self.press(expected_step=5).status_code, 400)


if __name__ == "__main__":
    unittest.main()
