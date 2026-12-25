"""The media dock: what plays or is shown on the display PCs, with its
remaining time and keys (pause, restart, -10/+10 s, pages, stop).

- agent (desktop_agent POST /media): every mpv it starts has a control
  channel; the status comes from mpv's properties over a connection of its
  own, within a bounded time (an mpv that hangs gives "unknown" and never
  holds anything up); images, documents and files in other apps only have
  a stop;
- service (app/media.py): GET /media asks every display PC (one answer
  serves every page for a moment), an agent from before /media is "old",
  one that is off "down"; POST /media/{id}/{action} goes to the right PC,
  stop goes the ways the keys already go;
- page (js/media-dock.js): load order, the time it shows, taps on a line
  that just appeared do nothing; only music, videos and documents get a
  line (an image, the clock, a web page, a file in another app or an old
  agent's step would only have a stop, which the step chip has already).
"""

import json
import os
import re
import socket
import tempfile
import threading
import time
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import patch

from app.row_files import start_id

from tests.helpers import app_client, require_tk

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
PC = "192.168.188.20"
BEAMER = "192.168.188.11"
OLD_PC = "192.168.188.12"
CONFIG = (
    "desktop_display:\n  enabled: true\n  profiles:\n"
    f"    spotlight:\n      title: Mission Spotlight\n      kind: file\n      path: 'C:\\Videos\\spot.mp4'\n      target_ip: {PC}\n"
    f"    musik:\n      title: Musik\n      kind: audio\n      path: 'C:\\Musik\\bg.mp3'\n      target_ip: {PC}\n"
    "      fade: true\n      fade_seconds: 4\n"
    f"    qr:\n      title: QR\n      kind: image\n      path: 'C:\\Bilder\\qr.png'\n      target_ip: {BEAMER}\n"
    f"    ansage:\n      title: Ansage\n      kind: file\n      path: 'C:\\Videos\\ansage.mp4'\n      target_ip: {OLD_PC}\n"
    f"    obs:\n      title: OBS\n      kind: program\n      path: 'C:\\obs\\obs64.exe'\n      target_ip: 192.168.188.30\n"
)
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}


# -- agent ----------------------------------------------------------------------

class FakeMpvServer:
    """mpv's JSON IPC on a Unix socket: several clients, a playing file.
    hang: accept and never answer (a frozen player)."""

    def __init__(self, address, duration=95.0, hang=False):
        self.address, self.duration, self.hang = address, duration, hang
        self.position, self.paused, self.started = 10.0, False, time.monotonic()
        self.commands, self.clients = [], 0
        self.server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.server.bind(address)
        self.server.listen(8)
        threading.Thread(target=self._accept, daemon=True).start()

    def now(self):
        if self.paused:
            return self.position
        return min(self.duration, self.position + time.monotonic() - self.started)

    def _accept(self):
        while True:
            try:
                connection, _ = self.server.accept()
            except OSError:
                return
            self.clients += 1
            threading.Thread(target=self._serve, args=(connection,), daemon=True).start()

    def _serve(self, connection):
        with connection, connection.makefile("rwb", buffering=0) as stream:
            for line in iter(stream.readline, b""):
                if self.hang:
                    continue
                request = json.loads(line)
                command = request["command"]
                self.commands.append(command)
                data, error = None, "success"
                if command[0] == "get_property":
                    values = {"time-pos": self.now(), "duration": self.duration, "pause": self.paused or
                              self.now() >= self.duration, "eof-reached": self.now() >= self.duration,
                              "media-title": "spot.mp4"}
                    if command[1] not in values:
                        error = "property unavailable"
                    data = values.get(command[1])
                elif command[:2] == ["set_property", "pause"]:
                    self.position, self.started, self.paused = self.now(), time.monotonic(), command[2]
                elif command == ["cycle", "pause"]:
                    self.position, self.started, self.paused = self.now(), time.monotonic(), not self.paused
                elif command[0] == "seek":
                    target = command[1] if command[2] == "absolute" else self.now() + command[1]
                    self.position, self.started = max(0.0, min(self.duration, target)), time.monotonic()
                stream.write(json.dumps({"request_id": request["request_id"], "error": error,
                                         "data": data}).encode() + b"\n")

    def close(self):
        self.server.close()


class Alive:
    pid = 4242

    def __init__(self):
        self.ended = False

    def poll(self):
        return 0 if self.ended else None

    def terminate(self):
        self.ended = True

    def wait(self, timeout=None):
        return 0

    kill = terminate


class Pages:
    count = 12

    def close(self):
        pass


@unittest.skipIf(tkinter is None or os.name == "nt", "needs tkinter; the fake mpv uses a Unix socket")
class AgentMediaTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.mkdtemp(dir="/tmp")
        self.servers = []
        self.reset()

    def tearDown(self):
        for server in self.servers:
            server.close()
        self.reset()

    def reset(self):
        agent._playback = None
        agent._video_processes.clear()
        agent._video_ipc.clear()
        agent._opened_windows.clear()
        agent._unknown_windows.clear()
        agent._media_busy.clear()
        agent._shown_image = agent._shown_image_title = None
        agent._document_view = None
        while not agent.requests.empty():
            agent.requests.get_nowait()

    def mpv(self, name, **kwargs):
        server = FakeMpvServer(f"{self.folder}/{name}.sock", **kwargs)
        self.servers.append(server)
        return server

    def video(self, profile_id="spotlight", **kwargs):
        server = self.mpv(profile_id, **kwargs)
        process = Alive()
        agent._video_processes[profile_id] = process
        agent._video_ipc[profile_id] = (process, server.address, "Mission Spotlight")
        return server, process

    def media(self, body):
        self.assertTrue(agent._valid_media_request(body), body)
        return agent.media_command(body, window_pid=lambda hwnd: {500: 77}.get(hwnd, 0))

    def test_every_mpv_gets_a_control_channel(self):
        command = agent._video_command("mpv.exe", Path("I:/v.mp4"), {"title": "V", "fullscreen": True,
                                                                     "position": "center"}, 0, ipc="/tmp/x.sock")
        self.assertIn("--input-ipc-server=/tmp/x.sock", command)
        self.assertEqual(command[-2:], ["--", str(Path("I:/v.mp4"))], "options before the file")

    def test_a_video_start_notes_its_control_channel(self):
        class Process:
            pid = 8

            def poll(self):
                return None

        video = {"id": "ms", "title": "Spotlight", "monitor": 2, "fullscreen": True, "position": "top-left"}
        with patch.object(agent, "mpv_screen", return_value=(0, "\\\\.\\DISPLAY2")), \
                patch.object(agent, "agent_log_directory", return_value=Path("/tmp")), \
                patch.object(agent, "_ipc_address", return_value="/tmp/ms.sock"), \
                patch.object(agent.subprocess, "Popen", return_value=Process()) as popen, \
                patch.object(agent, "_remember_video_window"), patch.object(agent, "_allow_foreground"), \
                patch.object(agent, "_close_remembered"):
            agent._launch_video("mpv.exe", Path("I:/MS/01_Video.mp4"), video, set())
        self.assertIn("--input-ipc-server=/tmp/ms.sock", popen.call_args.args[0])
        process, address, title = agent._video_ipc["ms"]
        self.assertIs(process, agent._video_processes["ms"])
        self.assertEqual((address, title), ("/tmp/ms.sock", "Spotlight"))

    def test_list_names_everything_that_plays_or_is_shown(self):
        self.video()
        music = self.mpv("music", duration=214.0)
        agent._playback = agent._Playback("musik", Alive(), None, None, address=music.address)
        agent._shown_image, agent._shown_image_title = "qr", "QR"
        agent._document_view = type("View", (), {"profile_id": "doc-1", "title": "Predigt.pptx", "page": 2,
                                                 "pages": Pages()})()
        agent._opened_windows["spotlight-net"] = {(500, 77)}   # a video in MPV.NET
        agent._opened_windows["gone"] = {(501, 78)}            # its window was closed since
        status, answer = self.media({"action": "list"})
        self.assertEqual(status, 200)
        entries = {entry["id"]: entry for entry in answer["media"]}
        self.assertEqual(set(entries), {"spotlight", "musik", "qr", "doc-1", "spotlight-net"})
        video = entries["spotlight"]
        self.assertEqual((video["kind"], video["state"], video["controls"], video["duration"]),
                         ("video", "playing", True, 95.0))
        self.assertAlmostEqual(video["remaining"], 95.0 - video["position"], places=3)
        self.assertEqual(video["media_title"], "spot.mp4")
        self.assertEqual((entries["musik"]["kind"], entries["musik"]["state"]), ("audio", "playing"))
        self.assertEqual(entries["qr"], {"id": "qr", "kind": "image", "title": "QR", "state": "shown",
                                         "controls": False})
        self.assertEqual((entries["doc-1"]["page"], entries["doc-1"]["pages"]), (3, 12))
        self.assertEqual((entries["spotlight-net"]["kind"], entries["spotlight-net"]["state"],
                          entries["spotlight-net"]["controls"]), ("window", "unknown", False))

    def test_pause_resume_toggle_restart_and_seek_reach_mpv(self):
        server, _process = self.video()
        status, answer = self.media({"id": "spotlight", "action": "pause"})
        self.assertEqual((status, answer["media"]["state"]), (200, "paused"))
        self.assertIn(["set_property", "pause", True], server.commands)
        status, answer = self.media({"id": "spotlight", "action": "toggle"})
        self.assertEqual(answer["media"]["state"], "playing")
        before = answer["media"]["position"]
        status, answer = self.media({"id": "spotlight", "action": "seek", "seconds": 30})
        self.assertAlmostEqual(answer["media"]["position"], before + 30, delta=0.5)
        self.assertIn(["seek", 30, "relative"], server.commands)
        status, answer = self.media({"id": "spotlight", "action": "seek", "seconds": -500})
        self.assertLess(answer["media"]["position"], 0.5, "never before the start")
        self.media({"id": "spotlight", "action": "pause"})
        status, answer = self.media({"id": "spotlight", "action": "restart"})
        self.assertEqual(answer["media"]["state"], "playing", "from the start and playing")
        self.assertLess(answer["media"]["position"], 0.5)
        self.assertGreaterEqual(server.clients, 5, "a connection of its own each time (the fade keeps its own)")

    def test_the_end_of_a_video(self):
        server, _process = self.video(duration=5.0)
        server.position = 5.0
        _status, answer = self.media({"id": "spotlight", "action": "status"})
        self.assertEqual((answer["media"]["state"], answer["media"]["remaining"]), ("ended", 0.0))

    def test_a_player_that_hangs_holds_nothing_up(self):
        self.video(hang=True)
        started = time.monotonic()
        _status, answer = self.media({"action": "list"})
        self.assertLess(time.monotonic() - started, agent.MEDIA_IPC_SECONDS + 0.5)
        self.assertEqual((answer["media"][0]["state"], answer["media"][0]["controls"]), ("unknown", False))
        # The first question still waits for it: the next one does not ask again.
        threads = threading.active_count()
        started = time.monotonic()
        _status, answer = self.media({"action": "list"})
        self.assertLess(time.monotonic() - started, 0.3)
        self.assertEqual(threading.active_count(), threads, "no pile of waiting threads")
        status, answer = self.media({"id": "spotlight", "action": "pause"})
        self.assertEqual(status, 503, "a key that cannot reach the player says so")

    def test_no_control_channel(self):
        process = Alive()
        agent._video_processes["spotlight"] = process
        agent._video_ipc["spotlight"] = (process, f"{self.folder}/missing.sock", "Spotlight")
        _status, answer = self.media({"action": "list"})
        self.assertEqual((answer["media"][0]["state"], answer["media"][0]["controls"]), ("unknown", False))

    def test_a_replaced_or_ended_video_is_gone(self):
        _server, process = self.video()
        process.ended = True
        _status, answer = self.media({"action": "list"})
        self.assertEqual(answer["media"], [])
        self.assertNotIn("spotlight", agent._video_ipc)
        self.assertEqual(self.media({"id": "spotlight", "action": "status"})[0], 409, "nothing of it here")

    def test_stop_fades_music_and_closes_the_rest(self):
        music = self.mpv("music")
        fade = {"db": 0.0, "seconds": 4.0}
        agent._playback = agent._Playback("musik", Alive(), None, fade, address=music.address)
        with patch.object(agent, "_stop_audio", return_value=True) as stop:
            status, answer = self.media({"id": "musik", "action": "stop"})
        stop.assert_called_once_with(fade, only_profile="musik")
        self.assertEqual((status, answer["stopped"]), (200, True))
        self.video()
        with patch.object(agent, "_close_now", return_value={"was_open": True}) as close:
            status, answer = self.media({"id": "spotlight", "action": "stop"})
        close.assert_called_once_with("spotlight")
        self.assertEqual((status, answer["kind"]), (200, "video"))

    def test_images_and_documents_have_no_pause(self):
        agent._shown_image = "qr"
        status, answer = self.media({"id": "qr", "action": "pause"})
        self.assertEqual(status, 422)
        self.assertEqual(self.media({"id": "qr", "action": "status"})[1]["media"]["state"], "shown")

    def test_requests_are_checked(self):
        valid = agent._valid_media_request
        self.assertTrue(valid({"action": "list"}))
        self.assertTrue(valid({"action": "seek", "id": "a--0123456789", "seconds": -10}))
        for body in ({"action": "list", "id": "x"}, {"action": "play", "id": "x"}, {"action": "seek", "id": "x"},
                     {"action": "seek", "id": "x", "seconds": 0}, {"action": "seek", "id": "x", "seconds": 9999},
                     {"action": "seek", "id": "x", "seconds": True}, {"action": "pause", "id": "../x"},
                     {"action": "pause", "id": "x", "seconds": 5}, {"action": "pause"}, "list", None):
            self.assertFalse(valid(body), body)

    def test_mpv_entry_parsing(self):
        entry = agent._mpv_entry("v", "video", "V", {"time-pos": None, "duration": None, "pause": False,
                                                     "eof-reached": None, "media-title": None})
        self.assertEqual((entry["state"], entry["position"], entry["remaining"]), ("playing", None, None),
                         "still loading: no time yet")
        entry = agent._mpv_entry("v", "audio", None, {"time-pos": 12.5, "duration": 60, "pause": True})
        self.assertEqual((entry["state"], entry["remaining"]), ("paused", 47.5))
        self.assertEqual(agent._mpv_entry("v", "video", None, None)["state"], "unknown")


# -- service --------------------------------------------------------------------

class Agents:
    """Fake display agents: what each PC plays, an old one, one that is off."""

    def __init__(self):
        self.calls, self.dead, self.old, self.slow = [], set(), {OLD_PC}, 0.0
        self.document = None  # what /document status answers (an old agent showing a document)
        self.media = {PC: [{"id": "spotlight", "kind": "video", "title": "Mission Spotlight", "state": "playing",
                            "controls": True, "position": 10.0, "duration": 95.0, "remaining": 85.0,
                            "media_title": "spot.mp4", "evil": "<script>"},
                           {"id": "musik", "kind": "audio", "state": "paused", "controls": True,
                            "position": 3.0, "duration": 214.0, "remaining": 211.0},
                           {"id": "bad id!", "kind": "video"}, {"id": "x", "kind": "laser"}],
                      BEAMER: [{"id": "qr", "kind": "image", "title": "QR", "state": "shown", "controls": True}]}

    def post(self, url, _token, payload, timeout):
        host = url.split("/")[2].split(":")[0]
        path = "/" + url.split("/", 3)[3]
        self.calls.append((host, path, payload, timeout))
        if host in self.dead:
            time.sleep(self.slow)
            raise urllib.error.URLError("timed out")
        if path == "/document":
            if self.document is None:
                raise urllib.error.HTTPError(url, 409, "nothing shown", {}, None)
            return {"ok": True, **self.document}
        if path == "/media":
            if host in self.old:
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if payload["action"] == "list":
                return {"ok": True, "media": self.media.get(host, [])}
            entry = next((e for e in self.media.get(host, []) if e["id"] == payload["id"]), None)
            if entry is None:
                raise urllib.error.HTTPError(url, 409, "gone", {}, None)
            return {"ok": True, "media": {**entry, "state": "paused" if payload["action"] == "pause" else "playing"}}
        if path == "/close":
            return {"ok": True, "profile": payload["id"], "was_open": True}
        return {"ok": True}

    def asked(self, path="/media", action="list"):
        return [host for host, p, payload, _t in self.calls if p == path and payload.get("action") == action]


class ServiceMediaTests(unittest.TestCase):
    def setUp(self):
        # Every poll here waits for its answer (a busy test machine); how
        # little a page really waits: tests/test_performance.py.
        grace = patch("app.media.GRACE_SECONDS", 1.0)
        grace.start()
        self.addCleanup(grace.stop)

    def test_every_display_pc_is_asked_once(self):
        agents = Agents()
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            answer = client.get("/media").json()
            self.assertEqual(sorted(agents.asked()), sorted([PC, BEAMER, OLD_PC]), "never the OBS PC (programs)")
            self.assertEqual(answer["pcs"], {PC: "ok", BEAMER: "ok", OLD_PC: "old"})
            self.assertEqual(answer["old_reason"], "Display Service zu alt")
            ids = [(entry["id"], entry["pc"]) for entry in answer["media"]]
            self.assertEqual(sorted(ids), sorted([("spotlight", PC), ("musik", PC), ("qr", BEAMER)]),
                             "entries with an odd id or kind are left out")
            video = next(entry for entry in answer["media"] if entry["id"] == "spotlight")
            self.assertNotIn("evil", video, "only known fields")
            self.assertEqual((video["remaining"], video["media_title"]), (85.0, "spot.mp4"))
            qr = next(entry for entry in answer["media"] if entry["id"] == "qr")
            self.assertFalse(qr["controls"], "an image has no pause, whatever the agent says")
            # Every page asks: one answer per PC serves them for a moment.
            client.get("/media")
            client.get("/media")
            self.assertEqual(len(agents.asked()), 3)

    def test_pcs_with_nothing_or_old_ones_are_asked_less_often(self):
        agents = Agents()
        agents.media[PC] = agents.media[BEAMER] = []
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post), \
                patch("app.media.FRESH_SECONDS", 0.0):
            client.get("/media")
            client.get("/media")
            self.assertEqual(len(agents.asked()), 3, "idle and old PCs are not asked every second")
            agents.media[PC] = Agents().media[PC]
            client.post("/desktop/spotlight/open")  # a start: its PC is asked at once
            answer = client.get("/media").json()
            self.assertIn("spotlight", [entry["id"] for entry in answer["media"]])

    def test_a_pc_that_is_off(self):
        agents = Agents()
        agents.dead = {BEAMER}
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            answer = client.get("/media").json()
            self.assertEqual(answer["pcs"][BEAMER], "down")
            self.assertTrue(all(host == BEAMER or timeout <= 1.5 for host, _p, _b, timeout in agents.calls))

    def test_a_dead_pc_never_holds_a_page_up(self):
        agents = Agents()
        agents.dead, agents.slow = {BEAMER}, 0.4
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post), \
                patch("app.media.DOWN_SECONDS", 0.0):
            self.assertEqual(client.get("/media").json()["pcs"][BEAMER], "down")
            asked = agents.asked().count(BEAMER)
            started = time.monotonic()
            answer = client.get("/media").json()
            self.assertLess(time.monotonic() - started, 0.3, "the last answer at once, no 0.4 s wait")
            self.assertEqual(answer["pcs"][BEAMER], "down")
            deadline = time.monotonic() + 2
            while agents.asked().count(BEAMER) == asked and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(agents.asked().count(BEAMER), asked + 1, "asked again in the background")
            agents.dead = set()
            time.sleep(0.5)  # the background question ends
            client.get("/media")
            deadline = time.monotonic() + 2
            while client.get("/media").json()["pcs"][BEAMER] != "ok" and time.monotonic() < deadline:
                time.sleep(0.05)
            self.assertEqual(client.get("/media").json()["pcs"][BEAMER], "ok", "back once it answers")

    def test_an_old_agent_still_pages_its_document(self):
        agents = Agents()
        agents.document = {"id": "uebersetzung", "title": "Predigt.pptx", "page": 3, "pages": 12}
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post), \
                patch("app.media.OLD_DOCUMENT_SECONDS", 0.0):
            client.app.state.document_shown = (OLD_PC, "uebersetzung")
            answer = client.get("/media").json()
            self.assertEqual(answer["pcs"][OLD_PC], "old")
            doc = next(entry for entry in answer["media"] if entry["pc"] == OLD_PC)
            self.assertEqual((doc["id"], doc["kind"], doc["page"], doc["pages"], doc["legacy"]),
                             ("uebersetzung", "document", 3, 12, True))
            agents.document["page"] = 4
            answer = client.get("/media").json()
            self.assertEqual(next(e for e in answer["media"] if e["pc"] == OLD_PC)["page"], 4, "the page follows")
            self.assertEqual(agents.asked().count(OLD_PC), 1, "/media not asked again: still old")
            # The page keys go the old way (app/documents.py), which this agent knows.
            client.post("/documents/next", json={"pc": OLD_PC})
            self.assertEqual(agents.calls[-1][:3], (OLD_PC, "/document", {"action": "next"}))
            agents.document = None
            self.assertFalse([e for e in client.get("/media").json()["media"] if e["pc"] == OLD_PC])

    def test_keys_go_to_the_right_pc(self):
        agents = Agents()
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            answer = client.post("/media/spotlight/pause", json={}).json()
            self.assertEqual((answer["ok"], answer["media"]["state"], answer["media"]["pc"]), (True, "paused", PC))
            self.assertEqual(agents.calls[-1][:3], (PC, "/media", {"id": "spotlight", "action": "pause"}))
            client.post("/media/spotlight/seek", json={"seconds": -10})
            self.assertEqual(agents.calls[-1][2], {"id": "spotlight", "action": "seek", "seconds": -10})
            for body in ({"seconds": 0}, {"seconds": 4000}, {}, {"seconds": "10"}):
                self.assertEqual(client.post("/media/spotlight/seek", json=body).status_code, 400, body)
            self.assertEqual(client.post("/media/spotlight/laser", json={}).status_code, 404)
            self.assertEqual(client.post("/media/spotlight/pause", json={"pc": "8.8.8.8"}).status_code, 400,
                             "only the service's own display PCs")
            self.assertEqual(client.post("/media/unknown/pause", json={}).status_code, 404)

    def test_an_old_agent_and_a_gone_player(self):
        agents = Agents()
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            answer = client.post("/media/ansage/pause", json={})
            self.assertEqual((answer.status_code, answer.json()["reason"], answer.json()["old"]),
                             (409, "Display Service zu alt", True))
            agents.media[PC] = []
            answer = client.post("/media/spotlight/pause", json={})
            self.assertEqual((answer.status_code, answer.json()["gone"]), (409, True))

    def test_stop_by_hand_music_fades_with_its_key(self):
        agents = Agents()
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            client.post("/desktop/musik/audio/play")
            stamp = [p for _h, path, p, _t in agents.calls if path == "/audio"][-1]["stamp"]
            answer = client.post("/media/musik/stop", json={}).json()
            self.assertTrue(answer["ok"], answer)
            stop = [p for _h, path, p, _t in agents.calls if path == "/audio"][-1]
            self.assertEqual(stop, {"id": "musik", "action": "stop", "path": None, "only_if": True, "stamp": stamp,
                                    "fade": {"db": 0.0, "seconds": 4.0}})
            answer = client.post("/media/spotlight/stop", json={}).json()
            self.assertTrue(answer["ok"])
            self.assertEqual([p for _h, path, p, _t in agents.calls if path == "/close"][-1], {"id": "spotlight"})

    def test_stop_of_a_program_start_is_its_chips_stop(self):
        agents = Agents()
        via = "via:spotlight|C:\\Videos\\anderes.mp4"
        start = start_id("spotlight", "C:\\Videos\\anderes.mp4")
        with app_client(CONFIG, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            item = client.post("/program/items", json={"time": "10:00", "title": "Spotlight", "group": "",
                                                       "desktop": [via, "ansage"]}).json()["item"]
            self.assertTrue(client.post(f"/program/items/{item['id']}/play").json()["ok"])
            running = client.get("/program/status").json()["running"]
            self.assertEqual({(entry["start"], entry["pc"]) for entry in running}, {(start, PC), ("ansage", OLD_PC)},
                             "each running step names its PC (the dock matches lines by it)")
            stamp = [p for _h, path, p, _t in agents.calls if path == "/display" and p["id"] == start][-1]["stamp"]
            answer = client.post(f"/media/{start}/stop", json={"pc": PC}).json()
            self.assertTrue(answer["ok"], answer)
            self.assertEqual([p for _h, path, p, _t in agents.calls if path == "/close"][-1],
                             {"id": start, "stamp": stamp})
            self.assertFalse(client.app.state.shown_profiles.program_has(start), "its note is gone")
            # The old agent's step: its stop still works (POST /close is old).
            self.assertTrue(client.post("/media/ansage/stop", json={}).json()["ok"])
            self.assertEqual(client.get("/program/status").json()["running"], [])


# -- page -----------------------------------------------------------------------

class PageTests(unittest.TestCase):
    def test_the_dock_is_loaded_after_the_song_dock_and_replaces_the_page_strip(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        scripts = re.findall(r'<script\s+src="js/([^"?]+)', html)
        self.assertLess(scripts.index("song-dock.js"), scripts.index("media-dock.js"))
        self.assertLess(scripts.index("media-dock.js"), scripts.index("program-follow.js"))
        self.assertNotIn("doc-dock.js", scripts)
        self.assertIn('href="css/media-dock.css', html)
        self.assertIn('id="desktop-media"', html)
        self.assertIn("startMediaDock();", (STATIC / "js" / "main.js").read_text(encoding="utf-8"))
        self.assertIn("renderMediaDock();", (STATIC / "js" / "program.js").read_text(encoding="utf-8"))

    def test_seek_keys_stay_at_medium_widths(self):
        css = (STATIC / "css" / "media-dock.css").read_text(encoding="utf-8")
        hides = [m.start() for m in re.finditer(r"\.md-seek \{ display: none; \}", css)]
        self.assertEqual(len(hides), 1)
        rule = css[:hides[0]].rsplit("@container", 1)[1]
        self.assertIn("max-width: 300px", rule, "only where five keys do not fit")
        medium = css.split("@container (max-width: 760px) {", 1)[1].split("}\n@container", 1)[0]
        self.assertIn('"keys keys"', medium, "two lines at medium widths")

    def test_scroll_keeping_follows_the_dock_s_scroller(self):
        js = (STATIC / "js" / "media-dock.js").read_text(encoding="utf-8")
        keep = js.split("function mediaDockKeep(", 1)[1].split("\n}\n", 1)[0]
        self.assertNotIn("STAGE.on", keep)
        self.assertIn("mediaScroller(anchor)", keep)
        self.assertIn("songDockScroller(anchor)", js.split("function mediaScroller(", 1)[1].split("\n}\n", 1)[0])
        reveal = js.split("function mediaDockReveal(", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("programListReveal(dock, true)", reveal, "stays in sight inside the list's box")
        self.assertIn("programFollowAllowed(", reveal, "not while editing or scrolled by hand")

    def test_keys_are_large_enough(self):
        css = (STATIC / "css" / "media-dock.css").read_text(encoding="utf-8")
        keys = re.search(r"\.media-dock button\.md-key, \.desktop-media button\.md-key \{([^}]*)\}", css).group(1)
        self.assertIn("min-width: 52px", keys)
        self.assertIn("min-height: 52px", keys)
        self.assertNotIn("program-play", (STATIC / "js" / "media-dock.js").read_text(encoding="utf-8"),
                         "never looks like the green PLAY or Weiter")


@unittest.skipIf(quickjs is None, "needs quickjs")
class PageScriptTests(unittest.TestCase):
    STUBS = r"""
    var NOW = 1000, CALLS = [], RENDERED = 0;
    var performance = { now: function () { return NOW; } };
    var document = { addEventListener: function () {}, hidden: false, querySelectorAll: function () { return []; } };
    function $(id) { return null; }
    function api(method, url, body) { CALLS.push([method, url, body]); return new Promise(function () {}); }
    function toast() {}
    var PROGRAM_STATUS = { current_id: null, running: [] }, DESKTOP_PROFILES = [], STAGE = { on: false };
    function setTimeout(fn, ms) { return 1; }
    function clearTimeout() {}
    function setInterval() { return 1; }
    function clearInterval() {}
    """

    def context(self):
        ctx = quickjs.Context()
        ctx.eval(self.STUBS)
        ctx.eval((STATIC / "js" / "media-dock.js").read_text(encoding="utf-8"))
        return ctx

    def test_the_time_counts_on_between_answers(self):
        ctx = self.context()
        ctx.eval("var item = {state: 'playing', position: 10, duration: 95, at: 1000, kind: 'video'};")
        self.assertEqual(ctx.eval("mediaTimeText(item)"), "-1:25")
        ctx.eval("NOW = 1000 + 25500;")
        self.assertEqual(ctx.eval("mediaTimeText(item)"), "-1:00", "counted on locally")
        ctx.eval("item.state = 'paused';")
        self.assertEqual(ctx.eval("mediaTimeText(item)"), "-1:25", "a paused one stands still")
        ctx.eval("NOW = 1000 + 999000; item.state = 'playing';")
        self.assertEqual(ctx.eval("mediaTimeText(item)"), "-0:00", "never past the end")
        self.assertEqual(ctx.eval("mediaClock(3725)"), "1:02:05")
        self.assertEqual(ctx.eval("mediaTimeText({kind: 'document', page: 3, pages: 12})"), "Seite 3/12")
        self.assertEqual(ctx.eval("mediaTimeText({kind: 'video', state: 'ended'})"), "Ende")
        self.assertEqual(ctx.eval("mediaKeyOf('spotlight--0123456789')"), "spotlight")
        self.assertEqual(ctx.eval("mediaKeyOf('doc-192-168-1-2')"), "doc-192-168-1-2")

    def test_running_steps_get_lines_only_with_more_than_a_stop(self):
        ctx = self.context()
        ctx.eval("""
        PROGRAM_STATUS = {current_id: 'r1', running: [
          {step: 'spotlight', start: 'spotlight', kind: 'file', pc: '1.1.1.1'},
          {step: 'musik', start: 'musik', kind: 'audio', pc: '1.1.1.1'},
          {step: 'predigt', start: 'predigt', kind: 'file', pc: '1.1.1.1'},
          {step: 'uhr', start: 'uhr', kind: 'image', pc: '1.1.1.1'},
          {step: 'web', start: 'web', kind: 'file', pc: '1.1.1.1'},
          {step: 'ansage', start: 'ansage', kind: 'file', pc: '2.2.2.2'},
          {step: 'qr', start: 'qr', kind: 'image', pc: '3.3.3.3'}]};
        MEDIA.items = [{id: 'spotlight', pc: '1.1.1.1', kind: 'video', state: 'playing', at: 0},
                       {id: 'spotlight', pc: '9.9.9.9', kind: 'video', state: 'playing', at: 0},
                       {id: 'musik', pc: '1.1.1.1', kind: 'audio', state: 'playing', at: 0},
                       {id: 'predigt', pc: '1.1.1.1', kind: 'document', page: 2, pages: 9, at: 0},
                       {id: 'uhr', pc: '1.1.1.1', kind: 'image', state: 'shown', at: 0},
                       {id: 'web', pc: '1.1.1.1', kind: 'window', state: 'unknown', at: 0}];
        MEDIA.pcs = {'1.1.1.1': 'ok', '2.2.2.2': 'old', '3.3.3.3': 'down'};
        """)
        lines = json.loads(ctx.eval("JSON.stringify(mediaRowLines().map(l => [l.item.id, l.item.kind]))"))
        self.assertEqual(lines, [["spotlight", "video"], ["musik", "audio"], ["predigt", "document"]],
                         "its own PC's lines only; the clock, a web page and an old agent's step: no dock "
                         "(their stop is on the step chip)")
        ctx.eval("PROGRAM_STATUS.running = PROGRAM_STATUS.running.filter(r => ['uhr', 'web', 'ansage'].includes(r.step));")
        self.assertEqual(ctx.eval("mediaRowLines().length"), 0, "a row showing only the clock gets no dock")

    def test_desktop_keys_get_lines_only_with_more_than_a_stop(self):
        ctx = self.context()
        ctx.eval("""
        DESKTOP_PROFILES = [{id: 'qr', target_ip: '1.1.1.1', kind: 'image'},
                            {id: 'film', target_ip: '1.1.1.1', kind: 'file'}];
        MEDIA.items = [{id: 'qr', pc: '1.1.1.1', kind: 'image', state: 'shown', at: 0},
                       {id: 'film--0123456789', pc: '1.1.1.1', kind: 'video', state: 'playing', at: 0}];
        """)
        self.assertEqual(json.loads(ctx.eval("JSON.stringify(mediaDesktopLines().map(l => l.item.id))")),
                         ["film--0123456789"])
        self.assertEqual(json.loads(ctx.eval("JSON.stringify(mediaDesktopItems().map(i => i.id))")),
                         ["qr", "film--0123456789"], "every key that shows something keeps its tile bar")

    def test_no_line_for_an_old_agent_any_more(self):
        js = (STATIC / "js" / "media-dock.js").read_text(encoding="utf-8")
        self.assertNotIn("old: true", js)
        self.assertNotIn("md-old", js)
        self.assertNotIn("md-old", (STATIC / "css" / "media-dock.css").read_text(encoding="utf-8"))

    def test_taps_on_a_line_that_just_appeared_do_nothing(self):
        ctx = self.context()
        ctx.eval("""
        var line = {item: {id: 'spotlight', pc: '1.1.1.1', kind: 'video', state: 'playing', at: 0}, label: 'S'};
        var el = {_mediaLine: line, dataset: {armedAt: String(NOW)}};
        var key = {disabled: false, dataset: {mediaAction: 'stop'}, closest: function () { return el; }};
        mediaKey(key);
        """)
        self.assertEqual(ctx.eval("CALLS.length"), 0)
        ctx.eval("NOW += MEDIA_GUARD_MS + 1; mediaKey(key);")
        self.assertEqual(json.loads(ctx.eval("JSON.stringify(CALLS)")),
                         [["POST", "/media/spotlight/stop", {"pc": "1.1.1.1"}]])
        ctx.eval("mediaKey(key);")
        self.assertEqual(ctx.eval("CALLS.length"), 1, "one press at a time per line")


if __name__ == "__main__":
    unittest.main()
