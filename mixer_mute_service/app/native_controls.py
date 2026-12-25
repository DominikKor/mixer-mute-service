"""Direct network controls for the imported local AV buttons."""

from __future__ import annotations

import asyncio
import http.client
import json
import logging
import select
import socket
import struct
import threading
import time
from copy import deepcopy
from pathlib import Path
from typing import Callable, Optional
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from . import pools
from .bible import service as bible_service
from .jsonstore import read_json, write_json_behind
from .obs_client import ObsClient, ObsError

log = logging.getLogger("mixer.native_controls")

SHELLY_HOSTS = {
    "light-left": "192.168.188.25",
    "light-center-left": "192.168.188.28",
    "light-center-right": "192.168.188.26",
    "light-right": "192.168.188.27",
    "light-front": "192.168.188.23",
    "light-tech": "192.168.188.31",
    "light-stage": "192.168.188.24",
}
ARTNET_HOST = "192.168.188.48"
ARTNET_UNIVERSE = 0
ARTNET_ZONES = {
    "left": {"white": 1, "warm": 2, "cold": 3},
    "center-left": {"white": 5, "warm": 6, "cold": 7},
    "center-right": {"white": 9, "warm": 10, "cold": 11},
    "right": {"white": 13, "warm": 14, "cold": 15},
}
# Names in the Licht section.
SHELLY_LABELS = {
    "light-left": "Links", "light-center-left": "Mitte links", "light-center-right": "Mitte rechts",
    "light-right": "Rechts", "light-front": "Vorne", "light-tech": "Technik", "light-stage": "Bühne",
}
ARTNET_ZONE_LABELS = {"left": "Links", "center-left": "Mitte links", "center-right": "Mitte rechts", "right": "Rechts"}
VISCA_CAMERAS = {"cam1": ("192.168.5.21", 5678), "cam2": ("192.168.5.22", 5678)}
OBS_HOST = "192.168.188.20"
OBS_PORT = 4455
BEAMER_CONTROL_URL = "http://192.168.6.40/form/control_cgi"
BEAMER_COMMAND_FORMS = {
    "avmute": ("avmute", "AV Mute"),
    "power-off": ("btn_powoff", "Power Off"),
    "power-on": ("btn_powon", "Power On"),
    "freeze": ("freeze", "Freeze"),
}
# Allowed range of each stored light setting.
_LEVEL_BOUNDS = {"start": (0, 255), "steps": (5, 255), "fade_ms": (0, 60000)}
# A stage light's colour as Companion set it (ValWarmGesamt, ValKaltGesamt).
DEFAULT_WARM, DEFAULT_COLD = 255, 50
FIXTURE_KEYS = ("on", "level", "warm", "cold")


def _dmx_value(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 255


def _new_fixture(level: int = 0, warm: int = DEFAULT_WARM, cold: int = DEFAULT_COLD) -> dict:
    """One stage light: on/off, its brightness (kept while it is off, so
    switching it on again brings it back), warm and cold white."""
    return {"on": level > 0, "level": level, "warm": warm, "cold": cold}


def check_fixture_change(change) -> dict:
    """A change of one stage light: any of on (bool), level, warm, cold
    (0..255). Returns it cleaned; NativeControlError when invalid."""
    if not isinstance(change, dict) or not change or any(key not in FIXTURE_KEYS for key in change):
        raise InvalidLightValue("a stage light change is {on, level, warm, cold}")
    if "on" in change and not isinstance(change["on"], bool):
        raise InvalidLightValue("on must be true or false")
    for key in ("level", "warm", "cold"):
        if key in change and not _dmx_value(change[key]):
            raise InvalidLightValue("light values must be 0 to 255")
    return dict(change)


class NativeControlError(RuntimeError):
    """A device command that failed. ``maybe_sent``: it may still have
    reached the device (no answer in time), so its state is unknown."""

    def __init__(self, message: str, maybe_sent: bool = False) -> None:
        super().__init__(message)
        self.maybe_sent = maybe_sent


class InvalidLightValue(NativeControlError):
    """Invalid input for the stage lights (an unknown zone, a value out of
    range, a malformed change): refused before anything was sent (HTTP 400)."""


# OBS answers in milliseconds; a request that takes longer is stuck.
OBS_TIMEOUT_SECONDS = 3.0


def _post_beamer_form(field: str, value: str) -> None:
    request = Request(
        BEAMER_CONTROL_URL,
        data=urlencode({field: value}).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urlopen(request, timeout=3) as response:
            if not 200 <= response.status < 300:
                raise NativeControlError(f"Beamer rejected {field}")
    except NativeControlError:
        raise
    except (URLError, TimeoutError, OSError, ValueError) as exc:
        reason = getattr(exc, "reason", exc)
        timed_out = isinstance(exc, TimeoutError) or isinstance(reason, TimeoutError)
        if timed_out:
            raise NativeControlError("Beamer did not answer in time", maybe_sent=True) from exc
        raise NativeControlError("Beamer HTTP control unavailable") from exc


# A Shelly that is on the network connects within milliseconds (the room
# light answers in 0.02-0.4 s); one that is off or gone never does. So the
# connect gets a short timeout and the answer a longer one: a dead circuit
# is given up after a second, a slow answer still counts.
SHELLY_CONNECT_TIMEOUT = 1.0
SHELLY_TIMEOUT = 2.5
# Switching gets a second connect attempt: a Shelly on Wi-Fi may lose one
# or wake up slowly, and a tap should not fail for that. Nothing was sent
# while the connect failed, so the retry can never switch twice. Status
# questions keep one attempt: the page asks again anyway, and a dead
# Shelly must hold up nothing.
SHELLY_SWITCH_CONNECT_ATTEMPTS = 2


def _shelly_connect(host: str, attempts: int) -> http.client.HTTPConnection:
    for attempt in range(1, attempts + 1):
        conn = http.client.HTTPConnection(host, timeout=SHELLY_CONNECT_TIMEOUT)
        try:
            conn.connect()
            return conn
        except OSError as exc:
            conn.close()
            if attempt == attempts:
                raise NativeControlError(f"Shelly {host} unreachable") from exc
            log.info("Shelly %s: connect failed (%s), trying again", host, exc)
    raise NativeControlError(f"Shelly {host} unreachable")  # attempts < 1


# The Shelly calls run in their own threads: a dead Shelly (a thread held
# for its connect timeout) or other blocking work of the service never
# delays a room light question or switch. Room for one question and one
# switch per circuit at the same time; the CircuitCache keeps questions to
# one per Shelly.
_SHELLY_POOL = pools.pool("shelly", 2 * len(SHELLY_HOSTS))


async def _shelly_call(host: str, method: str, params: dict) -> dict:
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_SHELLY_POOL, _shelly_rpc, host, method, params)


def _shelly_rpc(host: str, method: str, params: dict) -> dict:
    attempts = 1 if method.endswith(".GetStatus") else SHELLY_SWITCH_CONNECT_ATTEMPTS
    conn = _shelly_connect(host, attempts)
    try:
        conn.sock.settimeout(SHELLY_TIMEOUT)
        conn.request("POST", f"/rpc/{method}", body=json.dumps(params).encode("utf-8"),
                     headers={"Content-Type": "application/json"})
        response = conn.getresponse()
        body = response.read()
        if response.status != 200:
            # Gen2+ answers a rejected call with an error object and a 4xx/5xx.
            try:
                rejected = isinstance(json.loads(body.decode("utf-8")), dict)
            except ValueError:
                rejected = False
            if rejected:
                raise NativeControlError(f"Shelly {host} rejected command")
            raise NativeControlError(f"Shelly {host} answered HTTP {response.status}")
        data = json.loads(body.decode("utf-8"))
    except NativeControlError:
        raise
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise NativeControlError(f"Shelly {host} unreachable") from exc
    finally:
        conn.close()
    if isinstance(data, dict) and data.get("error"):
        raise NativeControlError(f"Shelly {host} rejected command")
    return data if isinstance(data, dict) else {}


ARTNET_PORT = 0x1936  # 6454: Art-Net's port, as destination and (by the spec) as source
# The stage frame is sent again this often while nothing changes, like
# Companion's generic-artnet module (timer_slow 1000 ms). A node (or the
# DMX fixtures behind it) that gets no data for a few seconds drops to
# black, and a merging node forgets a source that went quiet: a frame sent
# only while fading lights the stage for a moment at best.
ARTNET_KEEPALIVE_SECONDS = 1.0
ARTNET_FRAME_SECONDS = 0.04  # one fade step, like Companion's timer_fast 40 ms
_ARTNET_ID = b"Art-Net\x00"
_ARTNET_PROTOCOL = struct.pack(">H", 14)


class _ArtNetSender:
    """One UDP socket for every Art-Net packet.

    A new socket per packet gave every frame a new source port. An Art-Net
    node tells its sources apart by address and port and merges them: a
    stream of "new sources" while a slider moves makes it jump between old
    and new values (the light flickers). So: one socket, bound to port 6454
    as the spec asks (another port if that is taken, e.g. by a lighting
    program on the same PC).

    The ArtDmx packet is the one Companion's generic-artnet module sends to
    this node (and the node follows): 512 channels, sequence 0 ("no
    sequence": a node that checks sequence numbers would drop frames after
    a counter wrap or a restart of the service), physical 0. Frames go out
    in order over one socket on the LAN, so nothing needs reordering.
    """

    def __init__(self) -> None:
        self._lock = threading.Lock()        # sending (and opening / closing the socket)
        self._poll_lock = threading.Lock()   # one ArtPoll at a time reads the replies
        self._socket: Optional[socket.socket] = None

    def _sock(self) -> socket.socket:
        if self._socket is None:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            try:
                sock.bind(("", ARTNET_PORT))
            except OSError as exc:
                log.warning("Art-Net: port %s is in use (%s); sending from another port", ARTNET_PORT, exc)
                sock.bind(("", 0))
            self._socket = sock
        return self._socket

    def send_dmx(self, host: str, universe: int, values: list[int]) -> None:
        if len(values) != 512 or any(not 0 <= value <= 255 for value in values):
            raise NativeControlError("invalid Art-Net DMX frame")
        with self._lock:
            packet = (
                _ARTNET_ID
                + struct.pack("<H", 0x5000)        # OpDmx, low byte first
                + _ARTNET_PROTOCOL                 # protocol version 14, high byte first
                + bytes((0, 0))                    # sequence 0 (none), physical port 0
                + struct.pack("<H", universe)      # SubUni, Net (15-bit Port-Address)
                + struct.pack(">H", 512)           # data length, high byte first
                + bytes(values)
            )
            try:
                self._sock().sendto(packet, (host, ARTNET_PORT))
            except OSError:
                self._close()  # a fresh socket next time
                raise

    def poll(self, host: str, timeout: float = 1.5) -> Optional[dict]:
        """ArtPoll the node; its ArtPollReply says its name and whether an
        output merges two sources (another Art-Net controller sends too).

        The reply comes to port 6454, so it is read on the sending socket,
        but the send lock is held only while the poll goes out: DMX frames
        (keepalive, fades) keep going out while the poll waits for the node."""
        with self._poll_lock:
            with self._lock:
                sock = self._sock()
                bound = sock.getsockname()[1]
                while select.select([sock], [], [], 0)[0]:  # drop anything old
                    sock.recvfrom(2048)
                sock.sendto(_ARTNET_ID + struct.pack("<H", 0x2000) + _ARTNET_PROTOCOL + bytes((0, 0)),
                            (host, ARTNET_PORT))
            deadline = time.monotonic() + timeout
            try:
                while (left := deadline - time.monotonic()) > 0:
                    if not select.select([sock], [], [], left)[0]:
                        break
                    data, (address, _) = sock.recvfrom(2048)
                    if address == host and data[:8] == _ARTNET_ID and data[8:10] == struct.pack("<H", 0x2100):
                        return _parse_poll_reply(data)
            except (OSError, ValueError):
                return None  # a failed DMX send closed the socket meanwhile: no answer this time
        if bound != ARTNET_PORT:
            raise NativeControlError(f"no ArtPollReply (port {ARTNET_PORT} is used by another program here)")
        return None

    def _close(self) -> None:
        if self._socket is not None:
            self._socket.close()
            self._socket = None


def _parse_poll_reply(data: bytes) -> dict:
    def text(start: int, length: int) -> str:
        return data[start:start + length].split(b"\x00", 1)[0].decode("latin-1").strip()

    ports = min(data[173], 4) if len(data) > 173 else 0
    good_output = data[182:182 + ports] if len(data) >= 182 + ports else b""
    return {
        "short_name": text(26, 18),
        "long_name": text(44, 64),
        "report": text(108, 64),
        "outputs": [
            {
                "sending_dmx": bool(flags & 0x80),
                "merging": bool(flags & 0x08),       # two sources at once
                "merge_mode": "LTP" if flags & 0x02 else "HTP",
            }
            for flags in good_output
        ],
    }


_ARTNET = _ArtNetSender()


def _send_artnet_frame(host: str, universe: int, values: list[int]) -> None:
    _ARTNET.send_dmx(host, universe, values)


def artnet_status(host: Optional[str] = None) -> Optional[dict]:
    """The stage node's ArtPollReply (None: no answer)."""
    return _ARTNET.poll(host or ARTNET_HOST)


# Memory commands, 81 01 04 3F 0p pp FF: 01 stores the current position as
# preset pp, 02 drives to it. The service uses presets 1 to 16 (program rows
# name them, app/camera_program.py).
VISCA_PRESET_SET = 0x01
VISCA_PRESET_RECALL = 0x02
VISCA_PRESET_MIN, VISCA_PRESET_MAX = 1, 16


def _visca_preset(camera: object, preset: object, operation: int) -> bytes:
    """The payload of a preset command. Raises NativeControlError."""
    if not isinstance(camera, str) or camera not in VISCA_CAMERAS or type(preset) is not int or not VISCA_PRESET_MIN <= preset <= VISCA_PRESET_MAX:
        raise NativeControlError("invalid VISCA preset")
    return bytes((0x81, 0x01, 0x04, 0x3F, operation, preset, 0xFF))


def _visca_tcp(host: str, port: int, payload: bytes) -> None:
    try:
        with socket.create_connection((host, port), timeout=2.5) as connection:
            connection.settimeout(0.5)
            connection.sendall(payload)
            try:
                connection.recv(64)
            except TimeoutError:
                pass
    except OSError as exc:
        raise NativeControlError(f"VISCA camera {host} unreachable") from exc


# Kind of command -> threads, for each camera on its own. A camera that does not
# answer holds a thread for 2.5 s per command: its presets must hold up neither
# the other camera nor its own pan/tilt and zoom, whose "stop" ends a movement.
# One thread each for those two: a stop never overtakes its start.
_VISCA_THREADS = {"ptz": 1, "zoom": 1, "preset": 2, "check": 1}


async def visca_run(camera: str, kind: str, fn: Callable, *args):
    """``fn`` in that camera's threads for that kind of command."""
    name = f"{camera}-{kind}"
    pools.pool(name, _VISCA_THREADS[kind])
    return await pools.run(name, fn, *args)


async def visca_send(camera: str, kind: str, payload: bytes) -> None:
    """One command to a camera. Raises NativeControlError."""
    await visca_run(camera, kind, _visca_tcp, *VISCA_CAMERAS[camera], payload)


def visca_reachable(host: str, port: int, timeout: float = 1.5) -> bool:
    """Whether the camera's VISCA port takes a connection. Nothing is sent:
    the connection is closed right away (Startklar-Check, app/preflight.py)."""
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return True
    except OSError:
        return False


def _obs_request(host: str, port: int, request_type: str, request_data: Optional[dict] = None) -> dict:
    """One request on a fresh OBS WebSocket connection. Raises
    NativeControlError when OBS is unreachable or rejects the request."""
    (answer,) = _obs_batch(host, port, [(request_type, request_data)])
    if answer is None:
        raise NativeControlError(f"OBS rejected {request_type}")
    return answer


def _obs_batch(host: str, port: int, requests: list) -> list:
    """Several requests, one after the other, over the service's lasting OBS
    connection (app/obs_client.py): [(request_type, request_data), ...] ->
    their response data, None for a request OBS rejected (e.g. the preview
    scene outside studio mode). Raises NativeControlError when OBS cannot be
    asked."""
    try:
        return obs_client(host, port).batch(requests)
    except ObsError as exc:
        raise NativeControlError(str(exc)) from exc


_OBS_CLIENTS: dict = {}
_OBS_CLIENTS_LOCK = threading.Lock()


def obs_client(host: str, port: int) -> ObsClient:
    """The one lasting connection to the OBS at host:port."""
    with _OBS_CLIENTS_LOCK:
        client = _OBS_CLIENTS.get((host, port))
        if client is None:
            client = _OBS_CLIENTS[(host, port)] = ObsClient(host, port, timeout=OBS_TIMEOUT_SECONDS)
        return client


def close_obs_clients() -> None:
    """Close the OBS connections (service shutdown)."""
    with _OBS_CLIENTS_LOCK:
        clients = list(_OBS_CLIENTS.values())
        _OBS_CLIENTS.clear()
    for client in clients:
        client.close()


# OBS accepts transition durations from 50 ms to 20 s.
OBS_TRANSITION_MS = (50, 20000)


# The overlay keys' scene: the scene on air, whatever it is ("Bibeltext live").
LIVE_SCENE = "@live"


def _scene_item(listed: Optional[dict], source: str) -> Optional[dict]:
    return next((i for i in (listed or {}).get("sceneItems") or [] if i.get("sourceName") == source), None)


def overlay_items(source: str):
    """(scene on air, {scene: its item of the source}) for every OBS scene
    that holds the source directly. Raises NativeControlError."""
    program, scene_list = _obs_batch(OBS_HOST, OBS_PORT, [("GetCurrentProgramScene", None), ("GetSceneList", None)])
    if program is None or not isinstance(program.get("currentProgramSceneName"), str):
        raise NativeControlError("OBS did not name its program scene")
    scenes = [entry.get("sceneName") for entry in (scene_list or {}).get("scenes") or []
              if isinstance(entry.get("sceneName"), str)]
    program = program["currentProgramSceneName"]
    if program not in scenes:
        scenes.append(program)
    listed = _obs_batch(OBS_HOST, OBS_PORT, [("GetSceneItemList", {"sceneName": scene}) for scene in scenes])
    items = {}
    for scene, answer in zip(scenes, listed):
        item = _scene_item(answer, source)
        if item is not None and isinstance(item.get("sceneItemId"), int):
            items[scene] = item
    return program, items


def obs_status_blocking(overlays=()) -> dict:
    """What OBS has on air, in the preview (studio mode only), its
    transition and whether each overlay source ((scene, source) pairs; the
    scene "@live" is the one on air, e.g. the Bible text) is visible, over
    the one connection. Raises NativeControlError."""
    scenes = sorted({scene for scene, _source in overlays if scene != LIVE_SCENE})
    program, studio, preview, transition, *items = _obs_batch(OBS_HOST, OBS_PORT, [
        ("GetCurrentProgramScene", None), ("GetStudioModeEnabled", None),
        ("GetCurrentPreviewScene", None), ("GetCurrentSceneTransition", None),
        *(("GetSceneItemList", {"sceneName": scene}) for scene in scenes),
    ])
    if program is None or not isinstance(program.get("currentProgramSceneName"), str):
        raise NativeControlError("OBS did not name its program scene")
    program = program["currentProgramSceneName"]
    by_scene = dict(zip(scenes, items))
    if any(scene == LIVE_SCENE for scene, _source in overlays) and program not in by_scene:
        (by_scene[program],) = _obs_batch(OBS_HOST, OBS_PORT, [("GetSceneItemList", {"sceneName": program})])

    def shown(scene, source):
        item = _scene_item(by_scene.get(program if scene == LIVE_SCENE else scene), source)
        return None if item is None else bool(item.get("sceneItemEnabled"))

    def entry(scene, source):
        found = {"scene": scene, "source": source, "shown": shown(scene, source)}
        if scene == LIVE_SCENE:
            found["live_scene"] = program
        return found
    studio_mode = bool(studio and studio.get("studioModeEnabled"))
    duration = (transition or {}).get("transitionDuration")
    return {
        "program": program,
        "preview": (preview or {}).get("currentPreviewSceneName") if studio_mode else None,
        "studio_mode": studio_mode,
        "transition": {
            "name": (transition or {}).get("transitionName"),
            "duration_ms": None if (transition or {}).get("transitionFixed") or not isinstance(duration, (int, float))
            else int(duration),
        },
        # shown None: scene or source not found.
        "overlays": [entry(scene, source) for scene, source in overlays],
    }


class NativeControlService:
    def __init__(self, state_path: Path) -> None:
        self._state_path = state_path
        # Lights and beamer have their own locks: a long light fade must not
        # hold up a beamer hide (and the other way round).
        self._lock = asyncio.Lock()
        self._beamer_lock = asyncio.Lock()
        self._dmx = [0] * 512
        self._levels = {"start": 255, "steps": 50, "fade_ms": 1000}
        # Every stage light on its own (on, level, warm, cold); the DMX frame
        # is made from them (_render).
        self._fixtures = {name: _new_fixture() for name in ARTNET_ZONES}
        self._beamer_hidden: Optional[bool] = None
        # Freeze is a toggle on the beamer too. The service keeps what it knows:
        # live after the service's start (app/main.py sets it, like Unhide),
        # flipped by every Freeze it sends (the Beamer-freeze key too), live
        # after power on/off, set by hand in the Beamer section
        # ("Freeze-Zustand"), unknown once a Freeze may or may not have
        # arrived (a timeout). While unknown, program steps send nothing (a
        # toggle could do the opposite). None until the service sets it.
        self._beamer_frozen: Optional[bool] = None
        # Stage sending: one frame at a time (fade steps and the keepalive),
        # when the last one went out, and whether this service drives the
        # stage at all. Until the first stage command it stays silent, so an
        # install next to a still-used Companion does not fight it; from then
        # on (also after a restart) it keeps sending its frame.
        self._send_lock = asyncio.Lock()
        self._sent_at = 0.0
        self._stage_active = False
        self._keepalive_task: Optional[asyncio.Task] = None
        self._keepalive_error: Optional[str] = None
        # Told every switched room light circuit: {target: on, or None when
        # its Shelly did not confirm it} (app/lights.py CircuitCache.switched).
        self.on_circuits: Callable[[dict], None] = lambda states: None
        self._load_state()

    def _load_state(self) -> None:
        data = read_json(self._state_path, dict, default={})
        hidden = data.get("beamer_hidden")
        if isinstance(hidden, bool):
            self._beamer_hidden = hidden
        values = data.get("dmx")
        valid_dmx = isinstance(values, list) and len(values) == 512 and all(
            isinstance(v, int) and not isinstance(v, bool) and 0 <= v <= 255 for v in values
        )
        if valid_dmx:
            self._dmx = values
        # Without a valid saved frame the keepalive would send all zeros (a
        # blackout) after a restart: it stays silent until the next command.
        self._stage_active = valid_dmx and data.get("stage_active") is True
        if data.get("stage_active") is True and not valid_dmx:
            log.warning("Art-Net: saved stage frame is invalid; stage keepalive waits for the next light command")
        levels = data.get("levels")
        if not isinstance(levels, dict):
            levels = {}
        for key, (low, high) in _LEVEL_BOUNDS.items():
            if isinstance(levels.get(key), int):
                self._levels[key] = max(low, min(high, levels[key]))
        self._fixtures = self._load_fixtures(data.get("fixtures"), levels, valid_dmx)

    def _load_fixtures(self, saved, levels: dict, valid_dmx: bool) -> dict:
        """The stage lights from the state file. A light without a valid
        entry (or a state from before they were stored one by one: one
        warm/cold for all, the on/off level in the DMX frame) comes from the
        saved frame: on with its frame level or off, its colour channels
        (else the shared colour, else Companion's).

        Without a valid saved frame nothing was being sent: every light is
        loaded off (keeping its level), so the page never shows a light on
        that is dark on stage."""
        fixtures = {}
        warm = levels.get("warm") if _dmx_value(levels.get("warm")) else DEFAULT_WARM
        cold = levels.get("cold") if _dmx_value(levels.get("cold")) else DEFAULT_COLD
        for name, zone in ARTNET_ZONES.items():
            entry = saved.get(name) if isinstance(saved, dict) else None
            if (isinstance(entry, dict) and isinstance(entry.get("on"), bool)
                    and all(_dmx_value(entry.get(key)) for key in ("level", "warm", "cold"))):
                fixtures[name] = {key: entry[key] for key in FIXTURE_KEYS}
            else:
                frame_warm, frame_cold = self._dmx[zone["warm"] - 1], self._dmx[zone["cold"] - 1]
                # A frame never written has 0/0 there: no colour at all.
                colour = (frame_warm, frame_cold) if valid_dmx and (frame_warm or frame_cold) else (warm, cold)
                fixtures[name] = _new_fixture(self._dmx[zone["white"] - 1], *colour)
            if not valid_dmx:
                fixtures[name]["on"] = False
        return fixtures

    def _persist_state(self) -> None:
        # In the background: a slider saves many times a second, and the disk
        # must not hold up a light. A full disk is only logged; it must not
        # turn a successful press into an error.
        write_json_behind(self._state_path, {
            "dmx": self._dmx,
            "stage_active": self._stage_active,
            "fixtures": self._fixtures,
            "levels": self._levels,
            "beamer_hidden": self._beamer_hidden,
        }, "light state")

    def beamer_view(self) -> tuple:
        """(hidden, frozen) as known now, for the pages: not waiting for a
        command under way (the beamer may take seconds to answer). Whoever
        decides something by it asks the two getters below, which do."""
        return self._beamer_hidden, self._beamer_frozen

    async def get_beamer_state(self) -> Optional[bool]:
        async with self._beamer_lock:
            return self._beamer_hidden

    async def set_beamer_state(self, hidden: bool) -> dict:
        if not isinstance(hidden, bool):
            raise NativeControlError("invalid Beamer state")
        async with self._beamer_lock:
            self._beamer_hidden = hidden
            self._persist_state()
            return {"ok": True, "hidden": hidden}

    async def _toggle_beamer(self) -> None:
        await pools.run("beamer", _post_beamer_form, *BEAMER_COMMAND_FORMS["avmute"])

    async def _beamer_command(self, command: str) -> dict:
        form = BEAMER_COMMAND_FORMS.get(command)
        if form is None:
            raise NativeControlError("unknown Beamer command")
        if command == "avmute":
            # A raw toggle: keep the known hide state in step with it.
            async with self._beamer_lock:
                if self._beamer_hidden is None:
                    await pools.run("beamer", _post_beamer_form, *form)
                else:
                    await self._set_beamer_mode_locked(not self._beamer_hidden)
            return {"ok": True, "command": command}
        if command == "freeze":
            # The Beamer-freeze key: a raw toggle; the known state flips with it.
            async with self._beamer_lock:
                await self._send_freeze_locked()
            return {"ok": True, "command": command, "frozen": self._beamer_frozen}
        if command in ("power-on", "power-off"):
            # The beamer starts un-hidden, so after either command the next
            # start shows the picture: the remembered state becomes visible
            # (no toggle is sent). Under the lock, so a hide/unhide pressed
            # meanwhile runs before or after, never in between. A failed
            # command leaves the state as it was.
            async with self._beamer_lock:
                await pools.run("beamer", _post_beamer_form, *form)
                self._beamer_frozen = False
                if self._beamer_hidden is not False:
                    self._beamer_hidden = False
                    self._persist_state()
            return {"ok": True, "command": command, "hidden": False}
        await pools.run("beamer", _post_beamer_form, *form)
        return {"ok": True, "command": command}

    async def _send_freeze_locked(self) -> None:
        """Send Freeze (a toggle) and flip the known state. The caller holds
        ``self._beamer_lock``."""
        try:
            await pools.run("beamer", _post_beamer_form, *BEAMER_COMMAND_FORMS["freeze"])
        except NativeControlError as exc:
            if exc.maybe_sent:
                self._beamer_frozen = None
                log.warning("Beamer Freeze may or may not have arrived; freeze state is now unknown")
            raise
        if self._beamer_frozen is not None:
            self._beamer_frozen = not self._beamer_frozen

    async def _set_beamer_frozen(self, frozen: bool) -> dict:
        """Freeze (or unfreeze) the picture: only sent when the state is known
        and differs (a Freeze sent to a frozen beamer would unfreeze it)."""
        async with self._beamer_lock:
            if self._beamer_frozen is None:
                log.warning("Beamer %s not sent: the freeze state is unknown (set it in the Beamer section)",
                            "freeze" if frozen else "unfreeze")
                raise NativeControlError("Beamer freeze state is unknown (set it in the Beamer section)")
            if self._beamer_frozen == frozen:
                return {"ok": True, "frozen": frozen, "changed": False}
            await self._send_freeze_locked()
            return {"ok": True, "frozen": frozen, "changed": True}

    async def get_beamer_frozen(self) -> Optional[bool]:
        async with self._beamer_lock:
            return self._beamer_frozen

    async def set_beamer_frozen_state(self, frozen: bool) -> dict:
        """What the beamer shows now, as the operator sees it: nothing is sent."""
        if not isinstance(frozen, bool):
            raise NativeControlError("invalid Beamer freeze state")
        async with self._beamer_lock:
            self._beamer_frozen = frozen
            return {"ok": True, "frozen": frozen}

    async def _set_beamer_mode(self, hidden: bool) -> dict:
        async with self._beamer_lock:
            return await self._set_beamer_mode_locked(hidden)

    async def _set_beamer_mode_locked(self, hidden: bool) -> dict:
        """The caller holds ``self._beamer_lock``."""
        if self._beamer_hidden is None:
            raise NativeControlError("Beamer state is unknown; set its current state first")
        if self._beamer_hidden == hidden:
            return {"ok": True, "hidden": hidden, "changed": False}
        try:
            # AV mute is a toggle: the state is only known while every
            # toggle is known to have arrived (or known not to have).
            await self._toggle_beamer()
        except NativeControlError as exc:
            if exc.maybe_sent:
                self._beamer_hidden = None
                self._persist_state()
                log.warning("Beamer AV mute may or may not have switched; state is now unknown")
            raise
        self._beamer_hidden = hidden
        self._persist_state()
        return {"ok": True, "hidden": hidden, "changed": True}

    async def _update_dmx(self, compute: Callable[[list[int]], list[int]], fade: bool = True) -> list[int]:
        """Fade from the current DMX frame to ``compute(current)``.

        The target is computed under the lock, so two quick presses build on
        each other instead of both starting from the same old frame.
        """
        async with self._lock:
            # compute() may change the lights' memory; if the fade fails,
            # the stage still shows the old frame: so does the memory.
            saved = deepcopy(self._fixtures), dict(self._levels)
            try:
                # Every light into the frame first: a command for one light
                # must never leave another as an old frame shows it.
                frame = self._dmx.copy()
                for name in ARTNET_ZONES:
                    self._render(frame, name)
                target = compute(frame)
                await self._fade_to(target, fade)
            except BaseException:
                self._fixtures, self._levels = saved
                raise
            self._dmx = target
            self._persist_state()
            return target

    def _render(self, frame: list[int], zone_name: str) -> None:
        """Write one stage light into the frame: brightness (0 while off),
        warm and cold."""
        zone, fixture = ARTNET_ZONES[zone_name], self._fixtures[zone_name]
        frame[zone["white"] - 1] = fixture["level"] if fixture["on"] else 0
        frame[zone["warm"] - 1] = fixture["warm"]
        frame[zone["cold"] - 1] = fixture["cold"]

    def _change_fixture(self, frame: list[int], zone_name: str, change: dict) -> None:
        """Apply a checked change to one light. Switching on a light without
        a brightness of its own brings it up to the start brightness."""
        fixture = self._fixtures[zone_name]
        fixture.update(change)
        if fixture["on"] and change.get("on") is True and "level" not in change and fixture["level"] == 0:
            fixture["level"] = self._levels["start"]
        self._render(frame, zone_name)

    async def _fade_to(self, target: list[int], fade: bool = True) -> None:
        """Send the fade frames (one frame without fade). The caller holds
        ``self._lock``."""
        self._stage_active = True  # from now on the keepalive holds the stage
        start = self._dmx.copy()
        frames = max(1, min(1500, self._levels["fade_ms"] // 40)) if fade else 1
        for index in range(1, frames + 1):
            frame = [round(a + (b - a) * index / frames) for a, b in zip(start, target)]
            await self._send_frame(frame)
            if index < frames:
                await asyncio.sleep(ARTNET_FRAME_SECONDS)

    async def _send_frame(self, frame: list[int]) -> None:
        """One ArtDmx frame to the stage; fade steps and the keepalive take
        turns, so frames leave in the order they were made."""
        async with self._send_lock:
            try:
                await pools.run("stage", _send_artnet_frame, ARTNET_HOST, ARTNET_UNIVERSE, frame)
            finally:
                # Also after a failure: the keepalive retries a second later,
                # not in a tight loop.
                self._sent_at = time.monotonic()

    # -- stage keepalive -----------------------------------------------------

    def start_keepalive(self) -> None:
        """Start resending the stage frame (called once the event loop runs)."""
        if self._keepalive_task is None or self._keepalive_task.done():
            self._keepalive_task = asyncio.get_running_loop().create_task(self._keepalive())

    async def stop_keepalive(self) -> None:
        task, self._keepalive_task = self._keepalive_task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:  # noqa: BLE001 - shutdown must go on (mixer link, cameras)
                log.exception("Art-Net: stage keepalive ended with an error")

    def keepalive_status(self) -> dict:
        return {
            "active": self._stage_active,
            "running": self._keepalive_task is not None and not self._keepalive_task.done(),
            "error": self._keepalive_error,
        }

    async def _keepalive(self) -> None:
        failing = False
        while True:
            if self._stage_active:
                wait = ARTNET_KEEPALIVE_SECONDS - (time.monotonic() - self._sent_at)
                await asyncio.sleep(max(ARTNET_FRAME_SECONDS, wait))
            else:
                # Nothing to hold yet: a stage command sends its own frames.
                await asyncio.sleep(ARTNET_KEEPALIVE_SECONDS)
            try:
                await self.keepalive_tick()
                failing = False
            except Exception as exc:  # noqa: BLE001 - the stage must not go dark for good
                if not failing:
                    log.exception("Art-Net: stage keepalive failed; it keeps trying every second")
                failing = True
                self._keepalive_error = f"{type(exc).__name__}: {exc}"
                await asyncio.sleep(ARTNET_KEEPALIVE_SECONDS)

    async def keepalive_tick(self) -> bool:
        """Send the stage frame again when nothing went out for a second.
        Not while a fade or another change runs (it sends its own frames,
        and the frame it ends on becomes the one resent here)."""
        if not self._stage_active or self._lock.locked():
            return False
        if time.monotonic() - self._sent_at < ARTNET_KEEPALIVE_SECONDS:
            return False
        try:
            await self._send_frame(self._dmx.copy())
        except (OSError, NativeControlError) as exc:
            if self._keepalive_error is None:
                log.warning("Art-Net: stage frame not sent (%s); retrying every second", exc)
            self._keepalive_error = str(exc)
            return False
        if self._keepalive_error is not None:
            log.info("Art-Net: stage frames go out again")
            self._keepalive_error = None
        return True

    def _set_zone(self, frame: list[int], zone_name: str, white: int) -> None:
        """A light to a brightness (the keys' and older callers' way): above
        0 it is on at that level; 0 switches it off and it keeps the level it
        had, so switching it on again brings that back."""
        if zone_name not in ARTNET_ZONES:
            raise NativeControlError("unknown Art-Net zone")
        white = max(0, min(255, white))
        self._change_fixture(frame, zone_name, {"on": True, "level": white} if white > 0 else {"on": False})

    async def _adjust_setting(self, key: str, delta: int) -> int:
        low, high = _LEVEL_BOUNDS[key]
        async with self._lock:
            self._levels[key] = max(low, min(high, self._levels[key] + delta))
            self._persist_state()
            return self._levels[key]

    # -- Licht section: absolute values and the room light's state ----------

    def stage_state(self) -> dict:
        """The stage lights and the light settings as last sent. Read without
        the lock: a fade in progress must not hold up a read.

        "zones": what each light shows (0 while off), as before the lights
        were stored one by one; "fixtures": on, level (kept while off), warm
        and cold of each; "warm"/"cold": the colour all lights share, None
        when they differ."""
        fixtures = deepcopy(self._fixtures)
        shared = {color: ({f[color] for f in fixtures.values()} or {None}) for color in ("warm", "cold")}
        return {
            "zones": {name: f["level"] if f["on"] else 0 for name, f in fixtures.items()},
            "fixtures": fixtures,
            **{color: values.pop() if len(values) == 1 else None for color, values in shared.items()},
            **{key: self._levels[key] for key in _LEVEL_BOUNDS},
        }

    async def set_stage(self, zones: Optional[dict] = None, warm: Optional[int] = None,
                        cold: Optional[int] = None, fade: bool = True) -> dict:
        """Fade the stage lights to new values; lights not named keep theirs.

        ``zones``: {zone: change}, a change is {on, level, warm, cold} (any
        of them) or, as before, a number: above 0 on at that level, 0 off
        (the light keeps its level for switching on again). ``warm`` and
        ``cold``: for every light. fade=False jumps (a slider being dragged
        sends many small steps)."""
        zones = zones or {}
        if not isinstance(zones, dict) or any(name not in ARTNET_ZONES for name in zones):
            raise InvalidLightValue("unknown Art-Net zone")
        changes = {}
        for name, change in zones.items():
            if isinstance(change, dict):
                changes[name] = check_fixture_change(change)
            elif _dmx_value(change):
                changes[name] = {"on": True, "level": change} if change > 0 else {"on": False}
            else:
                raise InvalidLightValue("light values must be 0 to 255")
        for value in (warm, cold):
            if value is not None and not _dmx_value(value):
                raise InvalidLightValue("light values must be 0 to 255")
        colour = {key: value for key, value in (("warm", warm), ("cold", cold)) if value is not None}

        def compute(frame: list[int]) -> list[int]:
            for name in ARTNET_ZONES:
                self._change_fixture(frame, name, {**colour, **changes.get(name, {})})
            return frame

        await self._update_dmx(compute, fade)
        return self.stage_state()

    async def set_light_settings(self, values: dict) -> dict:
        """Start brightness, dimming step and fade time (Steuerung keys and the
        Licht section share them)."""
        for key, value in values.items():
            if key not in ("start", "steps", "fade_ms"):
                raise NativeControlError(f"unknown light setting {key}")
            low, high = _LEVEL_BOUNDS[key]
            if not isinstance(value, int) or isinstance(value, bool) or not low <= value <= high:
                raise NativeControlError(f"{key} must be {low} to {high}")
        async with self._lock:
            self._levels.update(values)
            self._persist_state()
        return self.stage_state()

    async def circuit_state(self, target: str) -> Optional[bool]:
        """On/off of one room light circuit as its Shelly reports it; None
        when it does not answer."""
        try:
            data = await _shelly_call(SHELLY_HOSTS[target], "Switch.GetStatus", {"id": 0})
        except NativeControlError:
            return None
        return data.get("output") if isinstance(data.get("output"), bool) else None

    async def circuit_states(self) -> dict:
        """On/off of every room light circuit (asked in parallel); None where
        it does not answer."""
        states = await asyncio.gather(*(self.circuit_state(target) for target in SHELLY_HOSTS))
        return dict(zip(SHELLY_HOSTS, states))

    async def set_circuits(self, states: dict) -> dict:
        """Switch room light circuits; every circuit is tried, failures are
        listed (target -> reason)."""
        if not states or any(target not in SHELLY_HOSTS for target in states):
            raise NativeControlError("unknown Shelly target")
        if any(not isinstance(on, bool) for on in states.values()):
            raise NativeControlError("circuit state must be true or false")

        async def one(target: str, on: bool):
            try:
                await self._switch_circuit(target, on)
                return None
            except NativeControlError as exc:
                return str(exc)

        errors = await asyncio.gather(*(one(target, on) for target, on in states.items()))
        return {target: error for target, error in zip(states, errors) if error}

    async def _switch_circuit(self, target: str, on: Optional[bool]) -> None:
        """One circuit on or off, or toggled (None); on_circuits learns what
        it is now, also when it is not known any more."""
        now_on = None
        try:
            if on is None:
                was_on = (await _shelly_call(SHELLY_HOSTS[target], "Switch.Toggle", {"id": 0})).get("was_on")
                now_on = not was_on if isinstance(was_on, bool) else None
            else:
                await _shelly_call(SHELLY_HOSTS[target], "Switch.Set", {"id": 0, "on": on})
                now_on = on
        finally:
            self.on_circuits({target: now_on})

    async def store_visca_preset(self, camera: str, preset: int) -> dict:
        """The camera stores its current position as this preset number
        (overwriting what was there). Raises NativeControlError."""
        payload = _visca_preset(camera, preset, VISCA_PRESET_SET)
        await visca_send(camera, "preset", payload)  # raises NativeControlError
        return {"ok": True}

    async def press(self, action: dict) -> dict:
        try:
            return await self._press(action)
        except NativeControlError:
            raise
        except (OSError, ValueError, TypeError) as exc:
            # Network/socket/process errors and malformed actions all become a
            # clear 503 instead of a 500 with a stack trace.
            raise NativeControlError(f"{action.get('type', 'native action')} failed: {exc}") from exc

    async def _press(self, action: dict) -> dict:
        action_type = action.get("type")
        if action_type in {"shelly-toggle", "shelly-set"}:
            target = action.get("target")
            if target not in SHELLY_HOSTS:
                raise NativeControlError("unknown Shelly target")
            await self._switch_circuit(target, None if action_type == "shelly-toggle" else bool(action.get("on")))
            return {"ok": True}

        if action_type in {"shelly-set-all", "shelly-set-group"}:
            targets = list(SHELLY_HOSTS) if action_type == "shelly-set-all" else action.get("targets", [])
            if not targets or any(target not in SHELLY_HOSTS for target in targets):
                raise NativeControlError("invalid Shelly group")
            # All at once, and every circuit is tried: one dead Shelly must
            # neither delay nor stop the others.
            on = bool(action.get("on"))
            errors = await self.set_circuits({target: on for target in targets})
            if errors:
                raise NativeControlError(f"room light not switched: {', '.join(sorted(errors))}")
            return {"ok": True, "count": len(targets)}

        if action_type == "artnet-zone-toggle":
            zone_name = action.get("zone")
            zone = ARTNET_ZONES.get(zone_name)
            if zone is None:
                raise NativeControlError("unknown Art-Net zone")

            def toggle(frame: list[int]) -> list[int]:
                # On again at the level it had (the start level if it had none).
                fixture = self._fixtures[zone_name]
                is_off = not fixture["on"] or fixture["level"] == 0
                self._change_fixture(frame, zone_name, {"on": True, "level": fixture["level"] or self._levels["start"]}
                                     if is_off else {"on": False})
                return frame

            target = await self._update_dmx(toggle)
            return {"ok": True, "level": target[zone["white"] - 1]}

        if action_type in {"artnet-zone-adjust", "artnet-all-adjust"}:
            zones = list(ARTNET_ZONES) if action_type == "artnet-all-adjust" else [action.get("zone")]
            if any(zone_name not in ARTNET_ZONES for zone_name in zones):
                raise NativeControlError("unknown Art-Net zone")
            # The button only gives the direction; "Dimm-Schrittweite" sets
            # how far one press dims.
            direction = 1 if int(action.get("delta", 0)) > 0 else -1

            def adjust(frame: list[int]) -> list[int]:
                step = direction * self._levels["steps"]
                for zone_name in zones:
                    white = frame[ARTNET_ZONES[zone_name]["white"] - 1]
                    self._set_zone(frame, zone_name, white + step)
                return frame

            await self._update_dmx(adjust)
            return {"ok": True}

        if action_type == "artnet-global-adjust":
            color = action.get("color")
            if color not in {"warm", "cold"}:
                raise NativeControlError("unknown Art-Net color control")
            delta = int(action.get("delta", 0))

            def recolor(frame: list[int]) -> list[int]:
                # Every light by the same step (each light has its own colour).
                for name, fixture in self._fixtures.items():
                    self._change_fixture(frame, name, {color: max(0, min(255, fixture[color] + delta))})
                return frame

            await self._update_dmx(recolor)
            # "level": the colour all lights share, or their average once they
            # differ (always a number); "levels": each light's.
            levels = {name: f[color] for name, f in self._fixtures.items()}
            return {"ok": True, "level": round(sum(levels.values()) / len(levels)), "levels": levels}

        if action_type == "artnet-start-adjust":
            level = await self._adjust_setting("start", int(action.get("delta", 0)))
            return {"ok": True, "level": level}

        if action_type == "artnet-setting-adjust":
            setting = action.get("setting")
            if setting not in {"steps", "fade_ms"}:
                raise NativeControlError("unknown Art-Net setting")
            value = await self._adjust_setting(setting, int(action.get("delta", 0)))
            return {"ok": True, "value": value}

        if action_type == "visca-preset":
            payload = _visca_preset(action.get("camera"), action.get("preset"), VISCA_PRESET_RECALL)
            await visca_send(action["camera"], "preset", payload)
            return {"ok": True}

        if action_type == "visca-zoom":
            camera = action.get("camera")
            zoom = {"in": 0x20, "out": 0x30, "stop": 0x00}.get(action.get("direction"))
            if camera not in VISCA_CAMERAS or zoom is None:
                raise NativeControlError("invalid VISCA zoom action")
            await visca_send(camera, "zoom", bytes((0x81, 0x01, 0x04, 0x07, zoom, 0xFF)))
            return {"ok": True}

        if action_type in {"obs-scene", "obs-live", "obs-source-toggle"}:
            scene = action.get("scene")
            if not isinstance(scene, str) or not scene:
                raise NativeControlError("invalid OBS scene")
            if scene == "Current Scene":
                scene = (await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "GetCurrentProgramScene"))
                scene = scene.get("currentProgramSceneName")
            source_scene = action.get("source_scene", scene) if action_type == "obs-live" else scene
            if source_scene == "Current Scene":
                current = await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "GetCurrentProgramScene")
                source_scene = current.get("currentProgramSceneName")
            if not isinstance(source_scene, str) or not source_scene:
                raise NativeControlError("invalid OBS source scene")
            source = action.get("source")
            if action_type == "obs-scene":
                await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "SetCurrentProgramScene", {"sceneName": scene})
                return {"ok": True}
            if not isinstance(source, str):
                raise NativeControlError("invalid OBS source action")
            data = await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "GetSceneItemList", {"sceneName": source_scene})
            items = data.get("sceneItems", [])
            item = next((entry for entry in items if entry.get("sourceName") == source), None)
            if item is None and action_type == "obs-live":
                # Making the source visible is a courtesy; going live is the
                # point. Companion carried on as well when a scene lacked the
                # source (the "Cam N Live" keys used to fail in every scene
                # without a "CamN" source, e.g. PC2 or a title).
                # Visible, though: a renamed source would go unnoticed otherwise.
                log.warning("OBS: source %s not in scene %s; switched to %s anyway", source, source_scene, scene)
                await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "SetCurrentProgramScene", {"sceneName": scene})
                return {"ok": True, "source_missing": True,
                        "warning": f"OBS-Quelle „{source}“ fehlt in Szene „{source_scene}“ (umbenannt?)"}
            if item is None:
                raise NativeControlError(f"OBS source not found: {source}")
            visible = True if action_type == "obs-live" else not bool(item.get("sceneItemEnabled"))
            for hidden_source in action.get("hide_sources", []):
                other = next((entry for entry in items if entry.get("sourceName") == hidden_source), None)
                if other:
                    await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "SetSceneItemEnabled", {
                        "sceneName": source_scene, "sceneItemId": other["sceneItemId"], "sceneItemEnabled": False,
                    })
            await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "SetSceneItemEnabled", {
                "sceneName": source_scene, "sceneItemId": item["sceneItemId"], "sceneItemEnabled": visible,
            })
            if action_type == "obs-live":
                await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "SetCurrentProgramScene", {"sceneName": scene})
            return {"ok": True}

        if action_type == "obs-overlay-toggle":
            return await self._overlay_toggle(action)

        if action_type == "obs-transition-adjust":
            # Companion's "Übergang Langsam/Schneller": the transition OBS uses
            # for every switch, a step longer or shorter.
            delta = int(action.get("delta", 0))
            current = await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "GetCurrentSceneTransition")
            duration = current.get("transitionDuration")
            if current.get("transitionFixed") or not isinstance(duration, (int, float)):
                raise NativeControlError(f"OBS transition has no duration ({current.get('transitionName')})")
            low, high = OBS_TRANSITION_MS
            duration = max(low, min(high, int(duration) + delta))
            await pools.run("obs", _obs_request, OBS_HOST, OBS_PORT, "SetCurrentSceneTransitionDuration",
                                    {"transitionDuration": duration})
            return {"ok": True, "duration_ms": duration}

        if action_type == "beamer-set":
            hidden = action.get("hidden")
            if not isinstance(hidden, bool):
                raise NativeControlError("invalid Beamer target mode")
            return await self._set_beamer_mode(hidden)

        if action_type == "beamer-command":
            return await self._beamer_command(action.get("command"))

        if action_type == "beamer-freeze-set":
            frozen = action.get("frozen")
            if not isinstance(frozen, bool):
                raise NativeControlError("invalid Beamer freeze target")
            return await self._set_beamer_frozen(frozen)

        raise NativeControlError("unsupported native action")

    async def _overlay_toggle(self, action: dict) -> dict:
        """"Bibeltext live": show or hide an overlay source (the Bible text)
        in the scene that is on air, whatever it is; never a cut. The text
        follows the scene: it is switched in every scene that holds the
        source (OBS einrichten puts it, hidden, in all of them), so a cut
        while it shows keeps it on air, and hiding clears it everywhere.
        Showing is refused when the scene on air has no such source, and
        for our overlay while no passage is chosen (never an empty lower
        third on air). While the text shows, the projector is hidden;
        hiding the text shows the projector again (Companion's "Beamer
        hide"). The text is switched even if the projector fails; the
        failure is reported."""
        source = action.get("source")
        if not isinstance(source, str) or not source:
            raise NativeControlError("invalid OBS overlay action")
        # "@bibel": our Bible overlay, or BibleShow before a translation is
        # installed / when chosen in the Bibel panel (app/bible/service.py).
        source = bible_service.resolve_source(source)
        program, items = await pools.run("obs", overlay_items, source)
        live = items.get(program)
        # "set": show / hide (a program step); without it the key toggles:
        # hidden when it shows on air, or anywhere while the scene on air has none.
        wanted = action.get("set")
        if isinstance(wanted, bool):
            shown = wanted
        elif live is not None:
            shown = not bool(live.get("sceneItemEnabled"))
        else:
            shown = not any(item.get("sceneItemEnabled") for item in items.values())
        if shown and live is None:
            hint = " (Bibel → OBS einrichten)" if source == bible_service.MIXER_SOURCE else ""
            raise NativeControlError(f"„{program}“ hat keine Quelle „{source}“{hint}")
        if shown and source == bible_service.MIXER_SOURCE and bible_service.overlay_empty():
            raise NativeControlError("Erst eine Bibelstelle wählen (Bibel)")
        # The scene on air first, so the text is there at once.
        changes = sorted((scene for scene, item in items.items() if bool(item.get("sceneItemEnabled")) != shown),
                         key=lambda scene: scene != program)
        answers = await pools.run("obs", _obs_batch, OBS_HOST, OBS_PORT, [
            ("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": items[scene]["sceneItemId"],
                                     "sceneItemEnabled": shown}) for scene in changes])
        refused = [scene for scene, answer in zip(changes, answers) if answer is None]
        if program in refused:
            # Not switched on air: the projector stays as it is (never dark
            # without the text on the stream).
            raise NativeControlError(f"OBS rejected {source} in „{program}“")
        beamer_error = None
        if action.get("hide_beamer_while_shown"):
            try:
                await self._set_beamer_mode(shown)
            except NativeControlError as exc:
                beamer_error = str(exc)
        if beamer_error:
            raise NativeControlError(f"{source} {'shown' if shown else 'hidden'}, but beamer: {beamer_error}")
        result = {"ok": True, "shown": shown, "scene": program}
        if refused:
            result["warning"] = f"OBS rejected {source} in: {', '.join(refused)}"
        return result
