"""Run the whole service locally for browser checks, with NO real device.

    cd mixer_mute_service
    python -m tools.run_local_test            # http://127.0.0.1:8770

The service code in app/ has the real LAN hosts built in (Shellys, Art-Net
node, beamer, VISCA cameras, OBS, display agents, the Bible API). Started plainly, a test
service talks to them: with the Licht section open it asks every Shelly for
its state every 3 s. CLAUDE.md forbids that, so this runner:

1. installs the network guard of the tests (importing ``tests``): any
   connect/sendto to a non-loopback address raises, whatever code tries it;
2. replaces every device function with a fake that answers plausibly
   (lights keep their state, OBS has scenes, display agents accept and
   report the current version), so the whole UI can be clicked through;
3. starts tools/fake_mixer.py on 127.0.0.1 and points the service at it;
4. keeps its data (config.yaml, groups, program, ...) in local-test/,
   which git ignores; delete the folder to start from scratch.

Device actions are logged as "FAKE ..." lines, so a check can see what
would have been sent.

    python -m tools.run_local_test --dead-shelly light-front --shelly-delay 0.3

plays a room light circuit that is off the network (every call hangs for
the connect timeout, then fails) and a delay for the others' answers.

    python -m tools.run_local_test --dead-agent 192.168.188.20

plays a PC whose display agent is off: every call to it hangs until its
timeout (song lyrics on several screens: the others must not wait).

    python -m tools.run_local_test --fake-cameras

adds two cameras (Cam1, Cam2) when the data folder has none, so the Kameras
section shows its cards, PTZ keys and presets. Their addresses are in
10.255.0.0/24, not in the mixer LAN; the network guard blocks them anyway,
the relay is not started and the VISCA calls are fakes. The pictures stay
empty.

Faults can be switched on and off while it runs (local test only, for the
blocked and offline states of the page), e.g. with curl:

    curl -X POST 127.0.0.1:8770/_fake/mixer/off       # console off: connection lost
    curl -X POST 127.0.0.1:8770/_fake/mixer/on        # and back (the service reconnects)
    curl -X POST 127.0.0.1:8770/_fake/mixer/blip      # one dropped connection: a reconnect
    curl -X POST 127.0.0.1:8770/_fake/mixer/silent    # connected, no dumps: the link goes stale
    curl -X POST 127.0.0.1:8770/_fake/mixer/talk      # dumps again
    curl -X POST "127.0.0.1:8770/_fake/mixer/strange?ch=3"    # unknown field: channel 3 unknown
    curl -X POST "127.0.0.1:8770/_fake/mixer/normal?ch=3"     # and clean again
    curl -X POST "127.0.0.1:8770/_fake/mixer/console?ch=3&muted=1&fader=500"  # someone at the console
    curl -X POST 127.0.0.1:8770/_fake/device/obs/off  # also beamer, cameras; .../on brings it back
    curl 127.0.0.1:8770/_fake                         # what is switched off
"""

from __future__ import annotations

import argparse
import asyncio
import logging
import os
import random
import sys
import threading
import time
from pathlib import Path
from typing import Optional

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import tests  # noqa: E402,F401  (installs the network guard)

log = logging.getLogger("fake_devices")

# Private (the camera form wants a private IPv4), outside the mixer LAN.
FAKE_CAMERAS = [
    {"id": "cam-local-test-1", "name": "Cam1", "rtsp_url": "rtsp://10.255.0.1:554/stream", "username": "", "password": ""},
    {"id": "cam-local-test-2", "name": "Cam2", "rtsp_url": "rtsp://10.255.0.2:554/stream", "username": "", "password": ""},
]


# A small song library for the fake display agent (/songs/library): made-up
# lyrics, so a whole service can be run with songs. "/songs/save" adds to it.
FAKE_SONGS = [
    ("Morgenlicht", ["Das Licht des Morgens weckt uns auf,\nwir stehen auf und singen.",
                     "Der Tag beginnt in deiner Hand,\nwir wollen ihn dir bringen.",
                     "Am Abend noch, wenn alles ruht,\nbleibt deine Treue stehen."],
     "Du bist da, du bist da,\nheute und an jedem Tag."),
    ("Weite Wege", ["Wir gehen weite Wege\nund wissen nicht wohin.",
                    "Doch einer geht voran,\nder kennt den Weg und Sinn."],
     "Geh mit uns, geh mit uns,\nbis ans Ziel."),
    ("Stille Zeit", ["In der Stille hören wir\nwas laut nicht zu hören ist.",
                     "Ein leises Wort, ein guter Grund,\nder uns nicht vergisst.",
                     "So werden wir still,\nund atmen neu."], None),
    ("Freude teilen", ["Kommt und teilt die Freude,\nkommt und teilt das Brot.",
                       "Keiner bleibt alleine,\nkeiner bleibt in Not.",
                       "Singt es in die Straßen,\nsingt es in die Welt.",
                       "Weil uns eine Hoffnung\nfest zusammenhält."],
     "Freude, Freude,\nfür alle hier."),
    ("Segen für den Weg", ["Geht mit Segen in die Woche,\ngeht mit Mut hinaus.",
                           "Was ihr tut, sei gut bewahrt,\nbis ihr kommt nach Haus."], "Amen, Amen."),
]


def fake_song_files() -> list:
    """FAKE_SONGS as the agent sends them: [{"name": ".foil", "xml"}]."""
    from app.foil import build_foil

    files = []
    for title, verses, refrain in FAKE_SONGS:
        slides = [{"key": str(n + 1), "text": text} for n, text in enumerate(verses)]
        order = []
        for n in range(len(verses)):
            order.append(n)
            if refrain:
                order.append(len(verses))
        if refrain:
            slides.append({"key": "Ref", "text": refrain})
        files.append({"name": f"{title}.foil", "xml": build_foil(title, slides, order).decode("utf-8")})
    return files


def seed_fake_cameras(data: Path) -> bool:
    """Write FAKE_CAMERAS into the data folder unless it has cameras."""
    import json

    path = data / "camera_streams.json"
    try:
        if json.loads(path.read_text(encoding="utf-8")).get("cameras"):
            return False
    except (OSError, ValueError, AttributeError):
        pass
    path.write_text(json.dumps({"cameras": FAKE_CAMERAS}, indent=2), encoding="utf-8")
    return True

CONFIG_TEMPLATE = """\
# Local test setup (tools/run_local_test.py): fake mixer and fake devices.
mixer:
  ip: "127.0.0.1"
  port: {mixer_port}
  max_channels: 16
  mode: "direct"
safety:
  freshness_mode: "latest"
server:
  host: "127.0.0.1"
  port: {port}
desktop_display:
  enabled: true
  profiles:
    qr-code:
      title: QR Gemeindegaben
      kind: image
      path: I:\\Googledrive\\Streamingbilder\\Gemeindegaben QR.png
      target_ip: 192.168.188.11
    hintergrundmusik:
      title: Hintergrundmusik
      kind: audio
      path: I:\\GoogleDrive\\Musikbeitraege\\Hintergrundmusik.mp3
      target_ip: 192.168.188.20
      fade: true
groups:
  Predigt:
    channels: [1]
  Band:
    channels: [3, 4, 5, 6, 7, 8]
"""


class FakeDevices:
    """Answers for every device the service talks to."""

    def __init__(self, native):
        self.native = native
        self.shelly = {host: target == "light-tech" for target, host in native.SHELLY_HOSTS.items()}
        self.dead_hosts = set()   # Shellys that never answer
        self.shelly_delay = 0.0   # seconds every other Shelly takes to answer
        self.flaky_hosts = set()  # Shellys that miss a question now and then
        self.flaky_rate = 0.3
        self.scene = "Cam 1"
        self.preview = "Cam 2"   # studio mode, as on the streaming PC
        self.transition_ms = 300
        self.bible = {}          # scene -> BibleShow visible
        # Sources made by "Bibel → OBS einrichten" (app/bible/obs_setup.py):
        # name -> {"kind", "settings"}; scene -> [{"sceneItemId", "sourceName", "sceneItemEnabled"}].
        self.inputs = {"BibleShow": {"kind": "window_capture", "settings": {}}}
        self.added = {}
        self.agent_started = {}  # "ip:port" of a fake display agent -> its start time
        self.dead_agents = set()  # IPs whose display agent never answers
        self.old_agents = set()   # IPs whose display agent is from before POST /media
        self.media = {}           # host -> {id: what its fake agent plays or shows (POST /media)}
        self.artnet_frames = 0
        self.artnet_last = [0] * 16
        self.scenes = ["Willkommen (neu)", "Cam 1", "Cam 2", "PC2", "BeamerVonVorne", "Ende (neu)", "Preview Scene"]
        self.down = set()        # devices switched off with /_fake/device/<name>/off

    def _check_up(self, device, what):
        if device in self.down:
            raise self.native.NativeControlError(f"{what} unreachable (fake: switched off)")

    def shelly_rpc(self, host, method, params):
        if host in self.dead_hosts:
            # No connection, as a switched-off Shelly (switching tries twice).
            attempts = 1 if method.endswith(".GetStatus") else self.native.SHELLY_SWITCH_CONNECT_ATTEMPTS
            time.sleep(self.native.SHELLY_CONNECT_TIMEOUT * attempts)
            raise self.native.NativeControlError(f"Shelly {host} unreachable")
        time.sleep(self.shelly_delay)
        if host in self.flaky_hosts and random.random() < self.flaky_rate:
            time.sleep(self.native.SHELLY_CONNECT_TIMEOUT)  # a lost connect on Wi-Fi
            log.info("FAKE Shelly %s missed %s", host, method)
            raise self.native.NativeControlError(f"Shelly {host} unreachable")
        if method == "Switch.GetStatus":
            return {"id": 0, "output": self.shelly.get(host, False)}
        if method == "Switch.Set":
            was = self.shelly.get(host, False)
            self.shelly[host] = bool(params.get("on"))
            log.info("FAKE Shelly %s on=%s", host, self.shelly[host])
            return {"was_on": was}
        if method == "Switch.Toggle":
            self.shelly[host] = not self.shelly.get(host, False)
            log.info("FAKE Shelly %s toggled -> %s", host, self.shelly[host])
            return {"was_on": not self.shelly[host]}
        return {}

    def artnet(self, host, universe, values):
        # Sent every 40 ms during a fade and every second as keepalive: not
        # logged, only counted (the fake node's report shows the count).
        self.artnet_frames += 1
        self.artnet_last = list(values[:16])

    def artnet_status(self, host=None):
        # Same shape as the real ArtPollReply parser (_parse_poll_reply).
        return {"short_name": "Fake node", "long_name": "Local test",
                "report": f"{self.artnet_frames} frames, ch1-16 {self.artnet_last}",
                "outputs": [{"sending_dmx": self.artnet_frames > 0, "merging": False, "merge_mode": "HTP"}]}

    def beamer_form(self, field, value):
        self._check_up("beamer", "Beamer")
        log.info("FAKE beamer %s=%s", field, value)

    def visca(self, host, port, payload):
        self._check_up("cameras", f"VISCA camera {host}")
        log.info("FAKE VISCA %s %s", host, payload.hex())

    def visca_reachable(self, host, port, timeout=1.5):
        # The Startklar-Check only connects (nothing is sent).
        return "cameras" not in self.down

    def obs(self, host, port, request_type, request_data=None):
        self._check_up("obs", "OBS")
        data = request_data or {}
        if request_type == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.scene, "sceneName": self.scene}
        if request_type == "SetCurrentProgramScene":
            self.scene = data.get("sceneName", self.scene)
            log.info("FAKE OBS scene -> %s", self.scene)
            return {}
        if request_type == "GetSceneList":
            return {"currentProgramSceneName": self.scene,
                    "scenes": [{"sceneName": n, "sceneIndex": i} for i, n in enumerate(reversed(self.scenes))]}
        if request_type in ("GetSceneItemList", "GetGroupSceneItemList"):
            scene = data.get("sceneName", "")
            source = {"Cam 1": "Cam1", "Cam 2": "Cam2"}.get(scene, "Capture_PC2")
            items = [{"sceneItemId": 1, "sourceName": source, "sceneItemEnabled": True, "isGroup": False}]
            if scene in ("Cam 1", "Cam 2"):  # the Bible text (Companion's "Bibel Cam N Beamer")
                items.append({"sceneItemId": 2, "sourceName": "BibleShow", "isGroup": False,
                              "sceneItemEnabled": self.bible.get(scene, False)})
            items += [{**item, "isGroup": False} for item in self.added.get(scene, [])]
            return {"sceneItems": items}
        if request_type == "SetSceneItemEnabled" and data.get("sceneItemId") == 2:
            self.bible[data["sceneName"]] = data["sceneItemEnabled"]
            log.info("FAKE OBS BibleShow in %s -> %s", data["sceneName"], data["sceneItemEnabled"])
            return {}
        if request_type == "SetSceneItemEnabled" and data.get("sceneItemId") == 1:
            # The scene's main source (a "Cam N Live" key makes it visible first).
            log.info("FAKE OBS main source of %s -> %s", data.get("sceneName"), data["sceneItemEnabled"])
            return {}
        if request_type == "SetSceneItemEnabled":
            for item in self.added.get(data.get("sceneName"), []):
                if item["sceneItemId"] == data.get("sceneItemId"):
                    item["sceneItemEnabled"] = data["sceneItemEnabled"]
                    log.info("FAKE OBS %s in %s -> %s", item["sourceName"], data["sceneName"], data["sceneItemEnabled"])
                    return {}
            raise self.native.NativeControlError("OBS request SetSceneItemEnabled failed: no such item")
        if request_type == "GetInputList":
            kind = data.get("inputKind")
            return {"inputs": [{"inputName": name, "inputKind": entry["kind"]} for name, entry in self.inputs.items()
                               if kind is None or entry["kind"] == kind]}
        if request_type == "GetInputSettings":
            entry = self.inputs.get(data.get("inputName"))
            if entry is None:
                raise self.native.NativeControlError("OBS request GetInputSettings failed: no such input")
            return {"inputKind": entry["kind"], "inputSettings": dict(entry["settings"])}
        if request_type == "SetInputSettings":
            self.inputs[data["inputName"]]["settings"].update(data.get("inputSettings") or {})
            return {}
        if request_type in ("CreateInput", "CreateSceneItem"):
            name = data.get("inputName") or data.get("sourceName")
            scene = data.get("sceneName")
            if (request_type == "CreateInput") == (name in self.inputs) or scene not in self.scenes:
                raise self.native.NativeControlError(f"OBS request {request_type} failed")
            if request_type == "CreateInput":
                self.inputs[name] = {"kind": data["inputKind"], "settings": dict(data.get("inputSettings") or {})}
            items = self.added.setdefault(scene, [])
            item = {"sceneItemId": 10 + len(items), "sourceName": name,
                    "sceneItemEnabled": bool(data.get("sceneItemEnabled", True))}
            items.append(item)
            log.info("FAKE OBS %s %s in %s", request_type, name, scene)
            return {"sceneItemId": item["sceneItemId"]}
        if request_type == "GetCurrentSceneTransition":
            return {"transitionName": "Fade", "transitionFixed": False, "transitionDuration": self.transition_ms}
        if request_type == "SetCurrentSceneTransitionDuration":
            self.transition_ms = data["transitionDuration"]
            log.info("FAKE OBS transition -> %s ms", self.transition_ms)
            return {}
        if request_type == "GetStudioModeEnabled":
            return {"studioModeEnabled": True}
        if request_type == "GetCurrentPreviewScene":
            return {"currentPreviewSceneName": self.preview}
        if request_type == "SetCurrentPreviewScene":
            self.preview = data.get("sceneName", self.preview)
            return {}
        log.info("FAKE OBS %s %s", request_type, data)
        return {}

    def verse(self, reference):
        """The Bible web API (app/bible/online.py, only with BIBLE_API_URL): a made-up verse."""
        log.info("FAKE Bibel-API %s", reference)
        return {"reference": reference, "text": f"Testvers für {reference}: Am Anfang war das Wort."}

    # -- the media dock (desktop_agent POST /media): made-up players ----------
    VIDEO_SECONDS = 95.0
    AUDIO_SECONDS = 214.0

    def _track_media(self, host, path, payload):
        media = self.media.setdefault(host, {})
        name = str(payload.get("path") or "").replace("/", "\\").rsplit("\\", 1)[-1]
        if path == "/audio" and payload.get("action") == "play":
            for other in [key for key, entry in media.items() if entry["kind"] == "audio"]:
                if not (payload.get("keep_if_playing") and other == payload["id"]):
                    del media[other]
            if payload["id"] not in media:
                media[payload["id"]] = {"kind": "audio", "title": None, "media_title": name, "start": time.monotonic(),
                                        "duration": self.AUDIO_SECONDS, "paused": None}
        elif path == "/audio" and payload.get("action") == "stop":
            for key in [key for key, entry in media.items() if entry["kind"] == "audio"
                        and (not payload.get("only_if") or key == payload["id"])]:
                del media[key]
        elif path == "/display" and payload.get("kind") in ("file", "image"):
            from app.documents import is_document
            if is_document(payload.get("path", "")):
                return
            video = payload["kind"] == "file" and name.lower().endswith((".mp4", ".mov", ".mkv", ".m4v", ".webm"))
            if payload["kind"] == "image":
                for key in [key for key, entry in media.items() if entry["kind"] == "image"]:
                    del media[key]
            if payload.get("keep_if_open") and payload["id"] in media:
                return
            media[payload["id"]] = {"kind": "video" if video else ("image" if payload["kind"] == "image" else "window"),
                                    "title": payload.get("title"), "media_title": name, "start": time.monotonic(),
                                    "duration": self.VIDEO_SECONDS if video else None, "paused": None}
        elif path == "/close":
            media.pop(payload.get("id"), None)

    def _media_entry(self, media_id, entry):
        out = {"id": media_id, "kind": entry["kind"], "title": entry["title"], "media_title": entry["media_title"]}
        if entry["kind"] not in ("audio", "video"):
            return {**out, "state": "shown" if entry["kind"] == "image" else "unknown", "controls": False}
        now = entry["paused"] if entry["paused"] is not None else time.monotonic()
        position = min(now - entry["start"], entry["duration"])
        state = "ended" if position >= entry["duration"] else ("paused" if entry["paused"] is not None else "playing")
        return {**out, "state": state, "controls": True, "position": round(position, 3),
                "duration": entry["duration"], "remaining": round(entry["duration"] - position, 3)}

    def _media(self, url, host, payload, document):
        import urllib.error
        media = self.media.setdefault(host, {})
        for key in [key for key, entry in media.items()
                    if entry["kind"] == "audio" and time.monotonic() - entry["start"] > entry["duration"]
                    and entry["paused"] is None]:
            del media[key]  # music ends by itself (no keep-open)
        entries = {key: self._media_entry(key, entry) for key, entry in media.items()}
        if document:
            entries[document["id"]] = {"id": document["id"], "kind": "document", "title": document["title"],
                                       "state": "shown", "controls": False, "page": document["page"],
                                       "pages": document["pages"]}
        if payload["action"] == "list":
            return {"ok": True, "media": list(entries.values())}
        media_id, action = payload["id"], payload["action"]
        if media_id not in entries:
            raise urllib.error.HTTPError(url, 409, "nothing of it here", {}, None)
        entry = media.get(media_id)
        if action == "stop":
            media.pop(media_id, None)
            return {"ok": True, "id": media_id, "stopped": True}
        if entry is None or entry["kind"] not in ("audio", "video"):
            raise urllib.error.HTTPError(url, 422, "not for this kind", {}, None)
        now = time.monotonic()
        position = (entry["paused"] if entry["paused"] is not None else now) - entry["start"]
        paused = entry["paused"] is not None or position >= entry["duration"]
        if action in ("pause", "resume", "toggle"):
            pause = action == "pause" or (action == "toggle" and not paused)
            position = min(position, entry["duration"])
            entry["start"] = now - position
            entry["paused"] = now if pause else None
        elif action == "restart":
            entry["start"], entry["paused"] = now, None
        elif action == "seek":
            position = max(0.0, min(entry["duration"], min(position, entry["duration"]) + payload["seconds"]))
            entry["start"] = now - position
            if entry["paused"] is not None:
                entry["paused"] = now
        log.info("FAKE display agent %s media %s %s", host, action, media_id)
        return {"ok": True, "media": self._media_entry(media_id, entry)}

    def agent(self, url, token, payload, timeout):
        path = "/" + url.split("/", 3)[3]
        if url.split("/")[2].split(":")[0] in self.dead_agents:
            # A PC that is off: no answer at all until the timeout (not a quick refusal).
            time.sleep(timeout)
            raise TimeoutError("fake display agent is off")
        if path == "/info":
            from app.agent_download import agent_dir
            version_file = agent_dir() / "version.txt"
            version = version_file.read_text(encoding="utf-8").strip() if version_file.exists() else "dev"
            # The Anzeige PC's agent finds no mpv (to see the warning in the update dialog).
            no_mpv = "192.168.188.11" in url
            return {"ok": True, "version": os.environ.get("MIXER_BUILD_ID", version),
                    "mpv": None if no_mpv else r"C:\Program Files\mpv\mpv.exe",
                    "ytdlp": None if no_mpv else r"C:\Program Files\mpv\yt-dlp.exe", "restored_env": [],
                    "restart": True, "started_at": self.agent_started.setdefault(url.split("/")[2], 1000.0),
                    # The agent's own clock, web pages, several monitors (app/agent_features.py), Bible windows.
                    "features": ["clock", "web", "monitors", "song_monitors", "bible"]}
        if path in ("/restart", "/update"):
            # A new agent process: its start time changes (the service waits for that).
            host = url.split("/")[2]
            self.agent_started[host] = self.agent_started.get(host, 1000.0) + 1.0
        if path == "/songs/library":
            saved = self.__dict__.setdefault("saved_songs", [])
            return {"ok": True, "files": fake_song_files() + saved}
        if path == "/songs/save":
            self.__dict__.setdefault("saved_songs", []).append({"name": payload["name"], "xml": payload["xml"]})
            return {"ok": True}
        host = url.split("/")[2]
        documents = self.__dict__.setdefault("documents", {})  # host -> the document it shows
        if path == "/display" and payload.get("kind") == "file":
            from app.documents import is_document
            if is_document(payload.get("path", "")):
                # A 12 page document, shown at once (desktop_agent/documents.py).
                if not (payload.get("keep_if_open") and documents.get(host, {}).get("path") == payload["path"]):
                    documents[host] = {"id": payload["id"], "path": payload["path"], "page": 1, "pages": 12,
                                       "title": payload["path"].replace("/", "\\").rsplit("\\", 1)[-1]}
                log.info("FAKE display agent %s shows document %s", host, payload["path"])
                return {"ok": True, "profile": payload["id"], "shown": True}
        if path == "/close" and documents.get(host, {}).get("id") == payload.get("id"):
            documents.pop(host)
        if path == "/media" and url.split("/")[2].split(":")[0] in self.old_agents:
            import urllib.error
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
        self._track_media(host, path, payload)
        if path == "/media":
            return self._media(url, host, payload, documents.get(host))
        if path == "/document":
            shown = documents.get(host)
            if not shown:
                import urllib.error
                raise urllib.error.HTTPError(url, 409, "no document shown", {}, None)
            from desktop_agent.documents import step
            shown["page"] = step(shown["page"] - 1, shown["pages"], payload["action"], payload.get("page")) + 1
            log.info("FAKE display agent %s document page %s/%s", host, shown["page"], shown["pages"])
            return {"ok": True, **{k: v for k, v in shown.items() if k != "path"}}
        if path == "/song/metrics":
            # A 1920 x 1080 monitor and Verdana-like widths (the service's estimate),
            # drawn like a current agent (small margins, lyrics from the top).
            from app.slide_layout import STYLE_TOP, estimate_metrics
            widths = estimate_metrics()
            return {"ok": True, "width": 1920, "height": 1080, "ref": 100,
                    "widths": [widths.ref_width(c) for c in payload["chars"]], "slide_style": STYLE_TOP}
        log.info("FAKE display agent %s %s", url, {k: v for k, v in payload.items() if k != "files"})
        return {"ok": True, "action": payload.get("action"), "restarting": path == "/update"}


def install_fakes() -> FakeDevices:
    import app.bible.online as bible_online
    import app.camera_program as camera_program
    import app.camera_streams as camera_streams
    import app.display_agent as display_agent
    import app.native_controls as native

    fakes = FakeDevices(native)
    native._shelly_rpc = fakes.shelly_rpc
    native._send_artnet_frame = fakes.artnet
    native.artnet_status = fakes.artnet_status
    native._post_beamer_form = fakes.beamer_form
    native._visca_tcp = fakes.visca
    native.visca_reachable = fakes.visca_reachable
    native._obs_request = fakes.obs

    def obs_batch(host, port, requests):
        answers = []
        for request_type, data in requests:
            try:
                answers.append(fakes.obs(host, port, request_type, data))
            except native.NativeControlError:
                answers.append(None)
        return answers

    native._obs_batch = obs_batch
    camera_program._obs_request = fakes.obs
    display_agent._post = fakes.agent
    bible_online.fetch_verse = fakes.verse
    camera_streams.MediaMTXRelay._binary = staticmethod(lambda: None)
    return fakes


def start_fake_mixer(port: int):
    """-> (its event loop, its MixerState), for the /_fake controls."""
    from tools.fake_mixer import MixerState, serve

    loop = asyncio.new_event_loop()
    state = MixerState.default()

    def run():
        asyncio.set_event_loop(loop)
        loop.run_until_complete(serve(port=port, state=state))
        loop.run_forever()

    threading.Thread(target=run, name="fake-mixer", daemon=True).start()
    return loop, state


FAKE_DEVICES = ("obs", "beamer", "cameras")


def mount_fake_router(app, router) -> None:
    """Add the /_fake routes in front of the page's static files (mounted at /)."""
    app.include_router(router)
    static = [r for r in app.router.routes if getattr(r, "name", None) == "ui"]
    for route in static:
        app.router.routes.remove(route)
        app.router.routes.append(route)


def fake_router(fakes: FakeDevices, loop, mixer):
    """/_fake/...: switch faults of the fake mixer and fake devices on and off
    while the local test runs (see the module doc). Only this runner mounts it."""
    from fastapi import APIRouter, HTTPException

    from tools.fake_mixer import drop_clients

    router = APIRouter(prefix="/_fake", include_in_schema=False)

    def drop():
        loop.call_soon_threadsafe(drop_clients, mixer)

    def strip(ch):
        if ch not in mixer.inputs:
            raise HTTPException(400, f"no input {ch}")
        return mixer.inputs[ch]

    @router.get("")
    def status():
        return {"mixer": {"offline": mixer.offline, "silent": mixer.silent, "strange": sorted(mixer.strange)},
                "down": sorted(fakes.down)}

    @router.post("/mixer/{action}")
    def mixer_fault(action: str, ch: int = 0, muted: Optional[int] = None, fader: Optional[float] = None):
        if action == "off":
            mixer.offline = True
            drop()
        elif action == "on":
            mixer.offline = False
        elif action == "blip":
            drop()
        elif action == "silent":
            mixer.silent = True
        elif action == "talk":
            mixer.silent = False
        elif action == "strange":
            strip(ch)
            mixer.strange.add(ch)
        elif action == "normal":
            mixer.strange.discard(ch)
        elif action == "console":
            s = strip(ch)
            if muted is not None:
                s.muted = bool(muted)
            if fader is not None:
                s.fader = max(0.0, min(1000.0, fader))
        else:
            raise HTTPException(404, f"unknown action {action}")
        log.info("FAKE mixer fault %s ch=%s", action, ch or "-")
        return status()

    @router.post("/device/{name}/{action}")
    def device_fault(name: str, action: str):
        if name not in FAKE_DEVICES or action not in ("on", "off"):
            raise HTTPException(404, f"devices: {', '.join(FAKE_DEVICES)}; actions: on, off")
        (fakes.down.add if action == "off" else fakes.down.discard)(name)
        log.info("FAKE device %s %s", name, action)
        return status()

    return router


def main() -> None:
    parser = argparse.ArgumentParser(description="Local test service with a fake mixer and fake devices.")
    parser.add_argument("--port", type=int, default=8770, help="service port (default 8770)")
    parser.add_argument("--mixer-port", type=int, default=16500, help="fake mixer port (default 16500)")
    parser.add_argument("--data", type=Path, default=ROOT / "local-test", help="data folder (default local-test/)")
    parser.add_argument("--dead-shelly", action="append", default=[], metavar="CIRCUIT",
                        help="room light circuit that never answers, e.g. light-front (repeatable)")
    parser.add_argument("--dead-agent", action="append", default=[], metavar="IP",
                        help="PC whose display agent never answers, e.g. 192.168.188.20 (repeatable)")
    parser.add_argument("--old-agent", action="append", default=[], metavar="IP",
                        help="PC whose display agent is from before the media dock (POST /media: 404)")
    parser.add_argument("--flaky-shelly", action="append", default=[], metavar="CIRCUIT",
                        help="room light circuit that misses a share of the calls (repeatable)")
    parser.add_argument("--flaky-rate", type=float, default=0.3, metavar="SHARE",
                        help="share of calls a flaky Shelly misses (default 0.3)")
    parser.add_argument("--bible-fixture", action="store_true",
                        help="install the test Bible translation (tests/bible_fixture.py: a few real Luther 1912 "
                             "verses, placeholders elsewhere) so the Bibel section uses its own overlay")
    parser.add_argument("--fake-cameras", action="store_true",
                        help="add two cameras (no picture, fake PTZ) when the data folder has none")
    parser.add_argument("--shelly-delay", type=float, default=0.0, metavar="SECONDS",
                        help="time every other fake Shelly takes to answer")
    args = parser.parse_args()

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    args.data.mkdir(parents=True, exist_ok=True)
    config = args.data / "config.yaml"
    if not config.exists():
        config.write_text(CONFIG_TEMPLATE.format(mixer_port=args.mixer_port, port=args.port), encoding="utf-8")
    os.environ["MIXER_CONFIG"] = str(config)
    if args.bible_fixture:
        from app.bible.store import Library
        from tests.bible_fixture import translation
        library = Library(args.data / "bibles")
        library.save(translation("test"))
        # A second one, so the translation select in the Bibel section shows
        library.save({**translation("test2"), "name": "Testbibel 2", "abbreviation": "TEST2"})
    os.environ.setdefault("DESKTOP_AGENT_TOKEN", "local-test")
    if args.fake_cameras and seed_fake_cameras(args.data):
        log.info("fake cameras added to %s", args.data / "camera_streams.json")

    fakes = install_fakes()
    import app.native_controls as native
    unknown = [c for c in args.dead_shelly + args.flaky_shelly if c not in native.SHELLY_HOSTS]
    if unknown:
        parser.error(f"unknown circuit {unknown}; known: {', '.join(native.SHELLY_HOSTS)}")
    fakes.dead_hosts = {native.SHELLY_HOSTS[c] for c in args.dead_shelly}
    fakes.shelly_delay = max(0.0, args.shelly_delay)
    fakes.flaky_hosts = {native.SHELLY_HOSTS[c] for c in args.flaky_shelly}
    fakes.flaky_rate = min(1.0, max(0.0, args.flaky_rate))
    fakes.dead_agents = set(args.dead_agent)
    fakes.old_agents = set(args.old_agent)
    loop, mixer = start_fake_mixer(args.mixer_port)

    import uvicorn
    from app.main import app

    mount_fake_router(app, fake_router(fakes, loop, mixer))

    log.info("local test service: http://127.0.0.1:%s (data in %s)", args.port, args.data)
    uvicorn.run(app, host="127.0.0.1", port=args.port, log_level="info")


if __name__ == "__main__":
    main()
