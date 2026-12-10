"""Phone remote for the song on screen (app/song_remote.py, songs.remote_song_step).

Verifies: every /remote/api/ request needs the current token (missing,
wrong, revoked or switched off: 401); the token opens nothing else (with
X-Remote-Token any other path is refused, 403, the main page's own routes
too); "Neuer Code" revokes the old token, "Aus" stops every token and is
remembered (no new code made by itself), the token survives a restart; the
answers carry only what the phone draws (no PCs, paths, library); "no song"
state; Weiter steps to black after the last slide and stops there (never the
next program row, even with the song in a running program row); Zurück from
black shows the last slide, on the first slide it stays; the race guard: a
stale expected_step is refused (409) without stepping, two phones at once
step once; the URL for the QR code uses the LAN address the page was opened
under (127.0.0.1 or no LAN address: lan false, the dialog warns); status
(and /songs/live, for the key's dot) says whether a phone is connected.
Review round: the phone steps only while no program row runs or the running
row is this song (a song left blank after the program moved on: "ended",
409, nothing stepped); the Liedanzeige's own keys (/songs/next|prev) send
expected_step too (stale: 409, nothing stepped; without it: as before; the
phone and the iPad at once step once); the code expires after 12 h
("expired", the dialog makes a new one and says until when); a failed step
gives the phone a short German text, never the agent's reason. No request
leaves the process (display_agent._post is replaced).

Run from mixer_mute_service:  python -m tests.test_song_remote
"""

import json
import os
import threading
import time
import unittest
import urllib.error
from unittest.mock import patch

from tests.helpers import use_app_config  # noqa: E402

_tmp = use_app_config("mixer_song_remote_",
    "desktop_display:\n  enabled: true\n  token_env: SONG_REMOTE_AGENT_TOKEN\n  profiles: {}\n")
os.environ["SONG_REMOTE_AGENT_TOKEN"] = "test-token"

from fastapi.testclient import TestClient  # noqa: E402

import app.display_agent as display_agent  # noqa: E402
from app import song_remote  # noqa: E402
from app.main import app  # noqa: E402

SONG = """<?xml version="1.0" encoding="UTF-8"?>
<foilpresenterfolie version="00300.000105"><titel><titelstring>Testlied</titelstring></titel>
<strophen><strophe><key>1</key><text>Eins</text></strophe><strophe><key>2</key><text>Zwei</text></strophe>
<strophe><key>3</key><text>Drei</text></strophe></strophen>
</foilpresenterfolie>"""
ANZEIGE = "192.168.188.11"
SONG_ID = "Testlied.foil"
HOST = {"host": "192.168.188.20:8765"}   # the iPad opens the page by the streaming PC's IP


class FakeAgents:
    def __init__(self):
        self.calls = []
        self.lock = threading.Lock()
        self.fail = False

    def __call__(self, url, token, payload, timeout):
        with self.lock:
            self.calls.append((url.rsplit("/", 1)[-1], payload))
        if self.fail and url.endswith("/song"):
            raise urllib.error.URLError("C:\\Users\\Anzeige\\secret agent text")
        if url.endswith("/songs/library"):
            return {"ok": True, "files": [{"name": SONG_ID, "xml": SONG}], "truncated": False}
        return {"ok": True, "action": payload.get("action")}

    def song_actions(self):
        return [payload["action"] for path, payload in self.calls if path == "song"]


class SongRemoteTest(unittest.TestCase):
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
        for item in self.client.get("/program/items").json():
            self.client.delete(f"/program/items/{item['id']}")
        self.client.post("/program/reset")
        self.client.post("/songs/hide")
        self.agents.calls.clear()
        self.agents.fail = False
        self.token = self.new_token()

    # -- helpers --
    def new_token(self):
        r = self.client.post("/song-remote/token", headers=HOST)
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()["url"].split("#t=", 1)[1]

    def remote(self, method, path, token=None, **kwargs):
        headers = {"X-Remote-Token": self.token if token is None else token}
        return self.client.request(method, f"/remote/api/songs/{path}", headers=headers, **kwargs)

    def state(self):
        r = self.remote("GET", "state")
        self.assertEqual(r.status_code, 200, r.text)
        return r.json()

    def step(self, direction, expected=None):
        key = self.state()["step_key"] if expected is None else expected
        return self.remote("POST", direction, json={"expected_step": key})

    def show(self, slide=0):
        r = self.client.post("/songs/show", json={"song_id": SONG_ID, "slide": slide})
        self.assertEqual(r.status_code, 200, r.text)

    def live(self):
        body = self.client.get("/songs/live").json()
        return body["song_id"], body["slide"], body["blank"]

    # -- the token --
    def test_missing_or_wrong_token_refused(self):
        for token in ("", "x" * 22, self.token[:-1] + ("A" if self.token[-1] != "A" else "B")):
            for method, path in (("GET", "state"), ("POST", "next"), ("POST", "prev")):
                r = self.remote(method, path, token=token, **({"json": {"expected_step": "x"}} if method == "POST" else {}))
                self.assertEqual(r.status_code, 401, (token, path))
                self.assertEqual(r.json()["code"], "token")
        r = self.client.get("/remote/api/songs/state")   # no header at all
        self.assertEqual(r.status_code, 401)
        self.assertEqual(self.agents.song_actions(), [])

    def test_token_opens_no_other_path(self):
        headers = {"X-Remote-Token": self.token}
        for method, path in (("GET", "/songs/live"), ("POST", "/songs/next"), ("POST", "/songs/show"),
                             ("POST", "/program/next"), ("GET", "/song-remote"), ("POST", "/song-remote/token"),
                             ("GET", "/"), ("GET", "/api/status"), ("POST", "/songs/hide")):
            r = self.client.request(method, path, headers=headers, json={} if method == "POST" else None)
            self.assertEqual(r.status_code, 403, (method, path, r.text))
            self.assertIn("phone remote", r.json()["reason"])
        self.assertEqual(self.agents.song_actions(), [])
        self.assertEqual(self.remote("GET", "state").status_code, 200)   # its own paths still work

    def test_new_code_revokes_the_old_one(self):
        old = self.token
        self.assertEqual(self.remote("GET", "state").status_code, 200)
        self.token = self.new_token()
        self.assertNotEqual(old, self.token)
        self.assertGreaterEqual(len(self.token), 22)   # 128 bit, url-safe
        self.assertEqual(self.remote("GET", "state", token=old).status_code, 401)
        self.assertEqual(self.remote("GET", "state").status_code, 200)

    def test_off_refuses_everything_and_stays_off(self):
        r = self.client.post("/song-remote/off", headers=HOST)
        self.assertEqual((r.json()["enabled"], r.json()["url"]), (False, None))
        self.assertEqual(self.remote("GET", "state").status_code, 401)
        r = self.client.get("/song-remote", headers=HOST)   # opening the dialog makes no new code
        self.assertEqual((r.json()["enabled"], r.json()["url"]), (False, None))
        self.assertEqual(self.remote("GET", "state").status_code, 401)
        data = json.loads((_tmp / "song_remote.json").read_text(encoding="utf-8"))
        self.assertEqual((data["token"], data["off"]), (None, True))
        self.token = self.new_token()                       # "Neuer Code" switches it on again
        self.assertEqual(self.remote("GET", "state").status_code, 200)

    def test_token_kept_across_restart(self):
        store = song_remote.RemoteToken(_tmp / "song_remote.json")
        self.assertTrue(store.check(self.token))
        self.assertFalse(store.check(self.token + "x"))
        self.assertFalse(store.check(None))

    def test_code_expires_after_12_hours(self):
        store = app.state.song_remote
        body = self.client.get("/song-remote", headers=HOST).json()
        self.assertGreater(body["expires_in_seconds"], 12 * 3600 - 60)
        self.assertLessEqual(body["expires_in_seconds"], 12 * 3600)
        store.created_at = time.time() - 12 * 3600 - 1             # made 12 h ago
        r = self.remote("GET", "state")
        self.assertEqual((r.status_code, r.json()["code"]), (401, "expired"))
        r = self.step("next", expected="song:x:0:0")
        self.assertEqual((r.status_code, r.json()["code"]), (401, "expired"))
        self.assertEqual(self.remote("GET", "state", token="wrong" * 5).json()["code"], "token")
        old = self.token
        body = self.client.get("/song-remote", headers=HOST).json()   # opening the dialog: a new code
        self.token = body["url"].split("#t=", 1)[1]
        self.assertNotEqual(old, self.token)
        self.assertGreater(body["expires_in_seconds"], 12 * 3600 - 60)
        self.assertEqual(self.remote("GET", "state").status_code, 200)
        self.assertEqual(self.remote("GET", "state", token=old).status_code, 401)

    def test_code_without_a_time_counts_as_expired(self):
        path = _tmp / "song_remote_old.json"
        path.write_text(json.dumps({"token": "a" * 22, "off": False}), encoding="utf-8")
        store = song_remote.RemoteToken(path)
        self.assertEqual(store.refusal("a" * 22), "expired")
        self.assertNotEqual(store.ensure(), "a" * 22)

    def test_scope_check_function(self):
        self.assertIsNone(song_remote.token_scope_refusal("/remote/api/songs/next", {"x-remote-token": "a"}))
        self.assertIsNone(song_remote.token_scope_refusal("/songs/next", {}))
        self.assertIsNotNone(song_remote.token_scope_refusal("/songs/next", {"x-remote-token": "a"}))
        self.assertIsNotNone(song_remote.token_scope_refusal("/remote-x", {"x-remote-token": "a"}))

    # -- what the phone sees --
    def test_no_song_state(self):
        body = self.state()
        self.assertEqual((body["ok"], body["song_id"], body["song"], body["step_key"]), (True, None, None, None))
        r = self.remote("POST", "next", json={"expected_step": "song:x:0:0"})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "no_song"))
        self.assertEqual(self.agents.song_actions(), [])

    def test_state_has_only_what_the_phone_draws(self):
        self.show(0)
        body = self.state()
        self.assertEqual((body["song_id"], body["slide"], body["blank"], body["slide_count"]), (SONG_ID, 0, False, 3))
        self.assertEqual(set(body["song"]) - {"id", "title", "copyright", "shown", "layout", "layout_rev"}, set())
        self.assertEqual([s["text"] for s in body["song"]["shown"]], ["Eins", "Zwei", "Drei"])
        self.assertEqual(set(body["settings"]), set(__import__("app.songs", fromlist=["x"]).REMOTE_LOOK))
        text = json.dumps(body)
        for secret in (ANZEIGE, "Lieder", "screens", "target", "library"):
            self.assertNotIn(secret, text)
        # The song only again when it changed (the phone polls every second).
        r = self.remote("GET", f"state?have={SONG_ID}&rev={body['layout_rev']}")
        self.assertEqual((r.json()["song"], r.json()["song_unchanged"]), (None, True))

    # -- stepping --
    def test_weiter_stops_at_black_and_never_starts_the_next_row(self):
        song_row = self.client.post("/program/items", json={"time": "10:00", "title": "Lied", "song": SONG_ID}).json()["item"]["id"]
        next_row = self.client.post("/program/items", json={"time": "10:05", "title": "Predigt"}).json()["item"]["id"]
        self.assertEqual(self.client.post("/program/next").json()["program_item_id"], song_row)
        self.assertEqual(self.live(), (SONG_ID, 0, False))
        self.assertEqual(self.step("next").json()["slide"], 1)
        self.assertEqual(self.step("next").json()["slide"], 2)
        r = self.step("next")
        self.assertEqual((r.json()["blank"], r.json()["at_end"]), (True, True))
        for _ in range(3):   # further taps: nothing at all
            r = self.step("next")
            self.assertEqual((r.status_code, r.json()["stopped"], r.json()["at_end"]), (200, "end", True))
        self.assertEqual(self.live(), (SONG_ID, 2, True))
        status = self.client.get("/program/status").json()
        self.assertEqual(status["current_id"], song_row)            # the row did not move on
        self.assertEqual(status["weiter"]["next_id"], next_row)      # the main page's Weiter still starts it
        self.assertEqual(self.agents.song_actions(), ["show", "show", "show", "blank"])

    def test_zurueck_from_black_and_at_the_start(self):
        self.show(2)
        self.step("next")                                    # black after the last slide
        r = self.step("prev")
        self.assertEqual((r.json()["slide"], r.json()["blank"]), (2, False))
        self.assertEqual(self.step("prev").json()["slide"], 1)
        self.assertEqual(self.step("prev").json()["slide"], 0)
        r = self.step("prev")                                # first slide: stays
        self.assertEqual((r.json()["stopped"], r.json()["slide"], r.json()["at_start"]), ("start", 0, True))
        self.client.post("/songs/blank")                     # blanked in the middle: Zurück brings it back
        r = self.step("prev")
        self.assertEqual((r.json()["slide"], r.json()["blank"]), (0, False))

    def test_stale_tap_refused_without_stepping(self):
        self.show(0)
        key = self.state()["step_key"]
        self.client.post("/songs/next")                      # the iPad stepped first
        r = self.step("next", expected=key)
        self.assertEqual((r.status_code, r.json()["code"]), (409, "stale"))
        self.assertEqual((r.json()["slide"], r.json()["step_key"]), (1, f"song:{SONG_ID}:1:0"))   # the new state to show
        self.assertEqual(self.live(), (SONG_ID, 1, False))
        r = self.step("next")                                # with the new key: on
        self.assertEqual(r.json()["slide"], 2)

    def test_two_phones_at_once_step_once(self):
        self.show(0)
        key = self.state()["step_key"]
        barrier, results = threading.Barrier(2, timeout=5), []

        def tap():
            barrier.wait()
            r = self.step("next", expected=key)
            results.append(r.status_code)

        threads = [threading.Thread(target=tap) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(self.live(), (SONG_ID, 1, False))   # one slide on, not two

    def test_song_left_after_the_program_moved_on_is_not_stepped(self):
        """During the sermon the phone must neither bring the last slide back
        nor lift the operator's black."""
        song_row = self.client.post("/program/items", json={"time": "10:00", "title": "Lied", "song": SONG_ID}).json()["item"]["id"]
        sermon = self.client.post("/program/items", json={"time": "10:05", "title": "Predigt"}).json()["item"]["id"]
        self.assertEqual(self.client.post("/program/next").json()["program_item_id"], song_row)
        self.assertFalse(self.state()["ended"])                    # the running row is this song: allowed
        for _ in range(3):                                         # the main page's Weiter: slides, then black
            self.client.post("/program/next")
        self.assertEqual(self.live(), (SONG_ID, 2, True))
        self.assertEqual(self.client.post("/program/next").json()["program_item_id"], sermon)
        self.assertEqual(self.live(), (SONG_ID, 2, True))          # the song stays (black)
        body = self.state()
        self.assertEqual((body["ended"], body["song_id"], body["song"], body["step_key"]), (True, None, None, None))
        self.agents.calls.clear()
        for direction in ("prev", "next"):
            r = self.step(direction, expected=f"song:{SONG_ID}:2:1")
            self.assertEqual((r.status_code, r.json()["code"], r.json()["ended"]), (409, "ended", True))
        self.assertEqual(self.live(), (SONG_ID, 2, True))
        self.assertEqual(self.agents.song_actions(), [])
        # The operator blanks a song mid-way and the program moves on: the same.
        self.client.post("/program/reset")
        self.show(1)
        self.client.post("/songs/blank")
        self.client.post(f"/program/items/{sermon}/play")
        self.assertEqual(self.client.get("/program/status").json()["current_id"], sermon)
        r = self.step("next", expected=f"song:{SONG_ID}:1:1")
        self.assertEqual((r.status_code, r.json()["code"]), (409, "ended"))
        self.assertEqual(self.live(), (SONG_ID, 1, True))

    def test_no_program_row_running_steps(self):
        self.client.post("/program/items", json={"time": "10:05", "title": "Predigt"})   # a row, never started
        self.show(0)
        self.assertFalse(self.state()["ended"])
        self.assertEqual(self.step("next").json()["slide"], 1)

    def test_liedanzeige_keys_send_expected_step(self):
        self.show(0)
        key = self.state()["step_key"]
        self.assertEqual(self.step("next").status_code, 200)       # the phone stepped first
        r = self.client.post("/songs/next", json={"expected_step": key})
        self.assertEqual((r.status_code, r.json()["code"]), (409, "stale"))
        self.assertEqual((r.json()["song_id"], r.json()["slide"]), (SONG_ID, 1))   # the page shows the new state
        r = self.client.post("/songs/prev", json={"expected_step": key})
        self.assertEqual(r.status_code, 409)
        self.assertEqual(self.live(), (SONG_ID, 1, False))
        r = self.client.post("/songs/next", json={"expected_step": f"song:{SONG_ID}:1:0"})
        self.assertEqual((r.status_code, r.json()["slide"]), (200, 2))
        r = self.client.post("/songs/prev", json={"expected_step": f"song:{SONG_ID}:2:0"})
        self.assertEqual((r.status_code, r.json()["slide"]), (200, 1))
        # Older clients (no body, an empty or another body) step as before.
        self.assertEqual(self.client.post("/songs/next").json()["slide"], 2)
        self.assertEqual(self.client.post("/songs/prev", json={}).json()["slide"], 1)
        r = self.client.post("/songs/next", content=b"not json", headers={"content-type": "text/plain"})
        self.assertEqual((r.status_code, r.json()["slide"]), (200, 2))

    def test_phone_and_liedanzeige_at_once_step_once(self):
        self.show(0)
        key = self.state()["step_key"]
        barrier, results = threading.Barrier(2, timeout=5), []

        def phone():
            barrier.wait()
            results.append(self.step("next", expected=key).status_code)

        def ipad():
            barrier.wait()
            results.append(self.client.post("/songs/next", json={"expected_step": key}).status_code)

        threads = [threading.Thread(target=phone), threading.Thread(target=ipad)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(10)
        self.assertEqual(sorted(results), [200, 409])
        self.assertEqual(self.live(), (SONG_ID, 1, False))         # one slide on, not two

    def test_failed_step_gives_the_phone_a_short_german_text(self):
        from app import songs
        self.show(0)
        self.agents.fail = True
        r = self.step("next")
        self.assertGreaterEqual(r.status_code, 500)
        self.assertEqual((r.json()["code"], r.json()["reason"]), ("screens", songs.REMOTE_SCREENS_DOWN))
        self.assertNotIn("secret", r.text)
        self.assertNotIn("agent", r.text)
        self.assertEqual(self.live(), (SONG_ID, 0, False))
        self.agents.fail = False
        self.show(0)                                               # the screen answers again

    def test_missing_expected_step_refused(self):
        self.show(0)
        r = self.remote("POST", "next", json={})
        self.assertEqual(r.status_code, 400)
        self.assertEqual(self.live(), (SONG_ID, 0, False))

    # -- the main page --
    def test_url_uses_the_lan_address_of_the_page(self):
        url = self.client.get("/song-remote", headers=HOST).json()["url"]
        self.assertEqual(url, f"http://192.168.188.20:8765/remote/songs#t={self.token}")
        with patch("app.song_remote.lan_addresses", return_value=["192.168.188.20", "10.0.0.5"]):
            body = self.client.get("/song-remote", headers={"host": "localhost:8765"}).json()
        self.assertEqual((body["url"].split("#")[0], body["lan"]), ("http://192.168.188.20:8765/remote/songs", True))
        with patch("app.song_remote.lan_addresses", return_value=[]):
            body = self.client.get("/song-remote", headers={"host": "localhost:8765"}).json()
            self.assertFalse(body["lan"])                    # the dialog warns
            body = self.client.get("/song-remote", headers={"host": "127.0.0.1:8765"}).json()
            self.assertEqual((body["url"].split("#")[0], body["lan"]), ("http://127.0.0.1:8765/remote/songs", False))
        for name, lan in (("127.0.0.1", False), ("0.0.0.0", False), ("::1", False), ("localhost", False),
                          ("pc.localhost", False), ("streaming-pc", False), ("streaming-pc.fritz.box", True)):
            self.assertEqual(song_remote._lan_name(name), lan, name)

    def test_lan_addresses_prefers_the_mixer_network(self):
        infos = [(2, 1, 6, "", (ip, 0)) for ip in ("127.0.0.1", "10.0.0.5", "192.168.188.20", "8.8.8.8")]
        with patch("app.song_remote.socket.getaddrinfo", return_value=infos):
            self.assertEqual(song_remote.lan_addresses("192.168.188.30"), ["192.168.188.20", "10.0.0.5"])

    def test_connected_status(self):
        self.assertFalse(self.client.get("/song-remote", headers=HOST).json()["connected"])
        self.assertFalse(self.client.get("/songs/live").json()["remote_connected"])
        self.state()
        body = self.client.get("/song-remote", headers=HOST).json()
        self.assertTrue(body["connected"])
        self.assertLess(body["last_seen_seconds"], 5)
        self.assertTrue(self.client.get("/songs/live").json()["remote_connected"])   # the Handy key's dot

    def test_phone_page_served_without_data(self):
        r = self.client.get("/remote/songs")
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/html", r.headers["content-type"])
        self.assertEqual(r.headers["cache-control"], "no-cache")
        self.assertNotIn("__BUILD_ID__", r.text)
        self.assertNotIn(self.token, r.text)


if __name__ == "__main__":
    unittest.main()
