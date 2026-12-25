"""From Weiter to the slide without waiting for anything else.

Service (app/display_agent.py, app/songs.py, app/api/program.py): slides go
to the display PCs in threads of their own, also while every shared one is
held by a device that does not answer; the connection is kept between two
slides, opened anew once when the agent closed it, and closed for an agent
that does not keep it (older ones) and for other requests; a refusal keeps
its status and text; a step does not wait for a font question an agent is
slow to answer, and the slide follows in the new layout; Weiter and Zurück
in the running row's song do not wait for a row that is still starting, and
never start one.

Agent (desktop_agent/show_image_agent.py): a request wakes the Tk thread
(no timer), the timer finds what a missing wake did not; a kept connection
takes several slides, each answer in one piece; fonts are made once.

Only loopback connections, no display agent is asked
(display_agent._post is replaced where the app runs).

Run from mixer_mute_service:  python -m tests.test_song_step_speed
"""

import asyncio
import http.client
import json
import os
import queue
import socket
import threading
import time
import unittest
import urllib.error
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from unittest.mock import patch

from tests.helpers import make_tk_root, require_tk, use_app_config

_tmp = use_app_config("mixer_song_speed_",
    "desktop_display:\n  enabled: true\n  token_env: SONG_SPEED_TOKEN\n  profiles: {}\n")
os.environ["SONG_SPEED_TOKEN"] = "test-token"

from fastapi.testclient import TestClient  # noqa: E402

import app.api.program as program_api  # noqa: E402
import app.display_agent as display_agent  # noqa: E402
import app.songs as songs  # noqa: E402
from app.main import app  # noqa: E402

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

ANZEIGE = "192.168.188.11"
SONG_ID = "Testlied.foil"
SONG = """<?xml version="1.0" encoding="UTF-8"?>
<foilpresenterfolie version="00300.000105"><titel><titelstring>Testlied</titelstring></titel>
<strophen><strophe><key>1</key><text>Eins</text></strophe><strophe><key>2</key><text>Zwei</text></strophe>
<strophe><key>3</key><text>Drei</text></strophe></strophen>
</foilpresenterfolie>"""


class AgentServer:
    """A small HTTP server on loopback; counts its connections."""

    def __init__(self, protocol="HTTP/1.1", status=200, close_after=False):
        outer = self
        self.connections, self.paths = 0, []

        class Handler(BaseHTTPRequestHandler):
            protocol_version = protocol

            def setup(self):
                super().setup()
                outer.connections += 1

            def do_POST(self):
                self.rfile.read(int(self.headers["Content-Length"]))
                outer.paths.append(self.path)
                body = json.dumps({"ok": status == 200, "reason": "why"}).encode()
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                self.close_connection = self.close_connection or close_after   # without having said so

            def log_message(self, *_args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.server.daemon_threads = True
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        self.server.shutdown()
        self.server.server_close()

    def post(self, path="/song"):
        return display_agent._post(self.url + path, "t", {"action": "blank"}, 2.0)


class ConnectionTest(unittest.TestCase):
    def test_kept_between_slides(self):
        with AgentServer() as server:
            for _ in range(4):
                self.assertTrue(server.post()["ok"])
            self.assertEqual((server.connections, len(server.paths)), (1, 4))

    def test_closed_by_the_agent_meanwhile(self):
        with AgentServer(close_after=True) as server:
            for _ in range(3):
                self.assertTrue(server.post()["ok"])
                time.sleep(0.05)
            self.assertEqual(len(server.paths), 3)   # each arrived, and once

    def test_older_agent_and_other_requests(self):
        with AgentServer(protocol="HTTP/1.0") as server:
            self.assertTrue(server.post()["ok"] and server.post()["ok"])
            self.assertEqual(server.connections, 2)
        with AgentServer() as server:
            self.assertTrue(server.post("/info")["ok"] and server.post("/info")["ok"])
            self.assertEqual(server.connections, 2)
            self.assertNotIn(("127.0.0.1", server.server.server_address[1]), display_agent._kept)

    def test_refusal_keeps_status_and_text(self):
        with AgentServer(status=422) as server, self.assertRaises(urllib.error.HTTPError) as caught:
            server.post()
        self.assertEqual(caught.exception.code, 422)
        self.assertEqual(json.loads(caught.exception.read())["reason"], "why")

    def test_nobody_there(self):
        with socket.socket() as free:
            free.bind(("127.0.0.1", 0))
            port = free.getsockname()[1]
        with self.assertRaises(OSError):
            display_agent._post(f"http://127.0.0.1:{port}/song", "t", {}, 1.0)

    def test_own_threads_when_the_shared_ones_are_held(self):
        class Cfg:
            enabled, token_env = True, "SONG_SPEED_TOKEN"

        async def run():
            loop = asyncio.get_running_loop()
            from concurrent.futures import ThreadPoolExecutor
            loop.set_default_executor(ThreadPoolExecutor(max_workers=1))
            release = threading.Event()
            held = [loop.run_in_executor(None, release.wait, 5) for _ in range(3)]
            try:
                with patch.object(display_agent, "_post", lambda *_args: {"ok": True}):
                    return await asyncio.wait_for(display_agent.call(Cfg(), ANZEIGE, "/song", {}, timeout=1), 1)
            finally:
                release.set()
                await asyncio.gather(*held)
        self.assertEqual(asyncio.run(run()), {"ok": True})


class ServiceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.shown = []

        def post(url, _token, payload, _timeout):
            path = url.rsplit("8766", 1)[-1]
            if path == "/songs/library":
                return {"ok": True, "files": [{"name": SONG_ID, "xml": SONG}], "truncated": False}
            if path == "/song":
                cls.shown.append(payload.get("text", payload["action"]))
            return {"ok": True, "action": payload.get("action")}

        cls._post, display_agent._post = display_agent._post, post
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
        self.rows = [self.client.post("/program/items", json={"time": time_, "title": title, **more}).json()["item"]["id"]
                     for time_, title, more in (("10:00", "Lied", {"song": SONG_ID}), ("10:05", "Predigt", {}))]
        self.assertEqual(self.client.post("/program/next").status_code, 200)

    def test_steps_while_a_row_is_starting(self):
        release, running = threading.Event(), threading.Event()
        real = program_api._run_steps

        async def slow(*args, **kwargs):
            running.set()
            while not release.is_set():
                await asyncio.sleep(0.01)
            return await real(*args, **kwargs)

        with patch.object(program_api, "_run_steps", slow):
            start = threading.Thread(target=lambda: self.client.post(f"/program/items/{self.rows[1]}/play"))
            start.start()
            try:
                self.assertTrue(running.wait(3))
                started = time.monotonic()
                r = self.client.post("/program/next", json={"expected_step": f"song:{SONG_ID}:0:0"})
                self.assertEqual((r.status_code, r.json()["slide"], r.json()["weiter_step"]), (200, 1, "slide"))
                r = self.client.post("/program/back", json={"expected_step": f"song:{SONG_ID}:1:0"})
                self.assertEqual((r.status_code, r.json()["slide"], r.json()["zurueck_step"]), (200, 0, "slide"))
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertFalse(release.is_set())
            finally:
                release.set()
                start.join()

    def test_a_press_in_the_song_never_starts_a_row(self):
        self.client.post("/songs/show", json={"song_id": SONG_ID, "slide": 2})
        self.client.post("/songs/blank")   # after the end: Weiter alone would start the next row
        for key in (f"song:{SONG_ID}:2:0", f"song:{SONG_ID}:2:1", "song:x:0:0"):
            r = self.client.post("/program/next", json={"expected_step": key})
            self.assertEqual((r.status_code, r.json()["reason"], r.json()["next_id"]), (409, "program moved on", self.rows[1]))
        self.assertEqual(self.client.get("/program/status").json()["current_id"], self.rows[0])

    def test_step_does_not_wait_for_a_slow_font_question(self):
        self.client.post("/songs/show", json={"song_id": SONG_ID, "slide": 0})
        self.shown.clear()
        resent = threading.Event()

        async def slow_relayout(_request):
            await asyncio.sleep(0.6)

        async def resend(_request):
            resent.set()

        with patch.object(songs, "current_layout", lambda *_args: None), \
                patch.object(songs, "relayout_live", slow_relayout), patch.object(songs, "resend_live", resend):
            started = time.monotonic()
            r = self.client.post("/songs/next")
            took = time.monotonic() - started
            self.assertEqual((r.status_code, r.json()["slide"]), (200, 1), r.text)
            self.assertGreaterEqual(took, 0.04)   # an agent that is quick is waited for
            self.assertLess(took, 0.4)
            self.assertEqual(self.shown, ["Zwei"])
            self.assertFalse(resent.is_set())
            self.assertTrue(resent.wait(3))   # then the slide in the new layout


@unittest.skipIf(tkinter is None, "this Python has no tkinter; the desktop agent needs it")
class AgentTest(unittest.TestCase):
    def setUp(self):
        wake = threading.Event()   # the waking thread of an earlier test keeps its own
        for name, value in (("requests", agent._Requests()), ("_wake", wake), ("_wake_works", False)):
            patcher = patch.object(agent, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def drained(self, root):
        handled = []
        patcher = patch.object(agent, "handle_request", lambda _root, _label, _canvas, body: handled.append(body["id"]))
        patcher.start()
        self.addCleanup(patcher.stop)
        agent.start_draining(root, None, None)
        return handled

    def test_a_request_wakes_the_tk_thread(self):
        class Root:
            timers, events, woken = [], [], threading.Event()

            def after(self, ms, function, *args):
                self.timers.append((ms, function, args))

            def bind(self, sequence, function):
                self.bound = (sequence, function)

            def event_generate(self, sequence, when):
                self.events.append((sequence, when))
                self.woken.set()

        root = Root()
        handled = self.drained(root)
        self.assertEqual(root.timers[-1][0], agent.DRAIN_MS_WITHOUT_WAKE)   # no wake has arrived yet
        agent.requests.put({"id": "a"})
        self.assertTrue(root.woken.wait(2))
        self.assertEqual(root.events, [(root.bound[0], "tail")])
        self.assertEqual(handled, [])   # not on the HTTP thread
        root.bound[1](None)
        self.assertEqual(handled, ["a"])
        agent.drain_requests(root, None, None)
        self.assertEqual(root.timers[-1][0], agent.DRAIN_MS)
        agent.requests.on_put = None   # the wake gets lost: the timer finds it and stays short
        agent.requests.put({"id": "b"})
        agent.drain_requests(root, None, None)
        self.assertEqual((handled, root.timers[-1][0]), (["a", "b"], agent.DRAIN_MS_WITHOUT_WAKE))

    def test_wake_with_real_tk(self):
        root = make_tk_root(self)
        root.withdraw()
        handled = self.drained(root)
        waits = []

        def http_thread():
            time.sleep(0.2)
            for n in range(20):
                put = time.perf_counter()
                agent.requests.put({"id": n})
                while len(handled) <= n and time.perf_counter() - put < 2:
                    time.sleep(0.0005)
                waits.append(time.perf_counter() - put)
                time.sleep(0.013)

        thread = threading.Thread(target=http_thread)
        thread.start()
        deadline = time.monotonic() + 20

        def until_done():
            if thread.is_alive() and time.monotonic() < deadline:
                root.after(20, until_done)
            else:
                root.quit()
        until_done()
        root.mainloop()
        thread.join(5)
        root.unbind(agent.WAKE_EVENT)
        self.assertEqual(handled, list(range(20)))
        self.assertTrue(agent._wake_works)
        self.assertLess(sorted(waits)[10], 0.05, waits)   # the old timer: up to 0.1

    def test_says_how_long_a_slide_took(self):
        class Root:
            def after_idle(self, function):
                self.idle = function

        root = Root()
        with patch.object(agent, "_show_song") as show, self.assertLogs(agent.logger, "INFO") as logs:
            agent.handle_request(root, None, None, {"kind": "song", "id": "song", "action": "blank",
                                                    "received": time.perf_counter() - 0.2})
            self.assertEqual(show.call_count, 1)
            root.idle()   # painted
        self.assertRegex(logs.output[-1], r"on screen 2\d\d ms after it arrived \(waited 2\d\d ms, drawn in \d+ ms\)")

    def test_slide_fonts_are_made_once(self):
        class Canvas:
            pass

        canvas = Canvas()
        with patch.object(agent.tkfont, "Font", side_effect=lambda **kw: dict(kw)) as made:
            first = agent._slide_font(canvas, "Verdana", 71.6)
            self.assertIs(agent._slide_font(canvas, "Verdana", 72), first)
            self.assertEqual(first, {"family": "Verdana", "size": -72, "weight": "normal"})
            self.assertIsNot(agent._slide_font(canvas, "Verdana", 72, "bold"), first)
            self.assertEqual(made.call_count, 2)
            for px in range(200):
                agent._slide_font(canvas, "Verdana", px)
            self.assertLessEqual(len(canvas.slide_fonts), agent.MAX_SLIDE_FONTS)

    def test_kept_connection_takes_several_slides(self):
        class Handler(agent.DisplayHandler):
            def log_message(self, *_args):
                pass

        with patch.dict(os.environ, {"DESKTOP_AGENT_TOKEN": "t"}), patch.object(agent, "requests", queue.Queue()):
            server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
            server.daemon_threads = True
            threading.Thread(target=server.serve_forever, daemon=True).start()
            conn = http.client.HTTPConnection(*server.server_address, timeout=5)
            try:
                headers = {"X-Display-Token": "t"}
                for _ in range(3):
                    conn.request("POST", "/song", json.dumps({"action": "hide"}), headers)
                    response = conn.getresponse()
                    self.assertEqual((response.status, response.will_close), (202, False))
                    self.assertTrue(json.loads(response.read())["ok"])
                self.assertEqual(agent.requests.qsize(), 3)
                conn.request("POST", "/song", "{}", {"X-Display-Token": "wrong"})   # its body stays unread
                response = conn.getresponse()
                self.assertEqual((response.status, response.will_close), (401, True))
            finally:
                conn.close()
                server.shutdown()
                server.server_close()


if __name__ == "__main__":
    unittest.main()
