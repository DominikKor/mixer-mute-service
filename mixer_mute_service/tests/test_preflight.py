"""Startklar-Check (app/preflight.py, GET /preflight).

- Every area has its green, amber and red paths, built from fakes.
- Start times: gaps around the clock (a program over midnight is fine),
  typos and an already started program are amber.
- The endpoint only reads: on fake devices, OBS gets only Get* requests,
  display agents only /info without audio sources, the Shellys only
  Switch.GetStatus; nothing reaches the mixer, the beamer or a camera's
  VISCA commands. A non-Get OBS request is refused before it could leave.
- ?area= runs one area; an unknown one is a 404.
- A check that failed (time limit, error, no answer) is amber, never grey:
  "Alles startklar" needs every area answered.
- Presses at the same time share one run; its answer serves for 2 s.
- The ArtPoll never holds the DMX send lock while it waits for the node.
- Against a connected fake mixer (tools/fake_mixer.py on 127.0.0.1) the
  mixer area is green and the mixer receives no command.

No test here opens a network connection (tests/__init__.py guards that).
"""

import asyncio
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import tests  # noqa: F401 - the network guard
from tests.helpers import app_client, no_mediamtx

import app.display_agent as da
import app.native_controls as nc
from app import preflight as pf
from app.bible import BibleError
from app.config import Config
from app.controller import Controller
from app.groups import GroupStore
from app.protocol import FrameEvent
from app.state import StateStore


def run(coro):
    return asyncio.run(coro)


def by_id(items):
    return {i["id"]: i for i in items}


def statuses(items):
    return {i["id"]: i["status"] for i in items}


# -- mixer -------------------------------------------------------------------------

class FakeStore:
    def __init__(self, channels=None, age=None):
        self.channels = channels or {}
        self.age = age

    async def get_channel(self, ch):
        return self.channels.get(ch)

    async def last_update_age(self):
        return self.age


class FakeGroups:
    def __init__(self, groups):
        self.groups = groups

    async def get(self, name):
        return self.groups.get(name)


def mixer_state(connected=True, enabled=True, dumped=True, stale=False, blocked=(), global_reason=None,
                groups=None):
    epoch = time.monotonic() - 20
    client = SimpleNamespace(connected=connected, session_epoch=epoch,
                             last_dump_ok_at=(epoch + 15) if dumped else (epoch - 5),
                             link_stale=lambda: stale)
    if global_reason is None:
        if not enabled:
            global_reason = "service disabled (panic)"
        elif not connected:
            global_reason = "no mixer connection"
        elif stale:
            global_reason = "no data from mixer (link stale)"
    controller = SimpleNamespace(enabled=enabled, global_block_reason=lambda: global_reason,
                                 send_block_reason=lambda ch, cs: "mute state unknown" if ch in blocked else None)
    cfg = SimpleNamespace(mixer=SimpleNamespace(ip="127.0.0.1", port=9, buses=[]),
                          channel_label=lambda ch: f"Mic {ch}", all_channels=lambda: [1, 2, 3, 4, 5])
    return SimpleNamespace(client=client, controller=controller, cfg=cfg, store=FakeStore(),
                           groups=FakeGroups(groups if groups is not None else {"Predigt": [1, 2], "Band": [3, 4, 5]}))


ROWS = [{"id": "r1", "time": "10:00", "title": "Begrüßung", "group": "Predigt"},
        {"id": "r2", "time": "10:10", "title": "Lied", "group": "Band"}]


class MixerTests(unittest.TestCase):
    def test_green(self):
        items = run(pf.check_mixer(mixer_state(), ROWS))
        self.assertEqual(set(statuses(items).values()), {pf.OK})
        self.assertIn("mixer-group-Predigt", statuses(items))
        self.assertIn("2 Kanäle bekannt", by_id(items)["mixer-group-Predigt"]["detail"])

    def test_no_connection_is_red_and_said_once(self):
        items = run(pf.check_mixer(mixer_state(connected=False), ROWS))
        s = statuses(items)
        self.assertEqual(s["mixer-connection"], pf.BAD)
        self.assertEqual(s["mixer-dump"], pf.UNCHECKED)
        self.assertNotIn("mixer-block", s)  # the connection item says it already
        self.assertEqual(s["mixer-group-Predigt"], pf.UNCHECKED)

    def test_no_dump_since_reconnect_is_red(self):
        items = run(pf.check_mixer(mixer_state(dumped=False), ROWS))
        self.assertEqual(statuses(items)["mixer-dump"], pf.BAD)

    def test_stale_link_is_red(self):
        items = run(pf.check_mixer(mixer_state(stale=True), ROWS))
        self.assertEqual(statuses(items)["mixer-dump"], pf.BAD)

    def test_panic_is_red(self):
        items = run(pf.check_mixer(mixer_state(enabled=False), ROWS))
        s = statuses(items)
        self.assertEqual(s["mixer-panic"], pf.BAD)
        self.assertNotIn("mixer-block", s)

    def test_other_global_block_is_listed_in_german(self):
        items = run(pf.check_mixer(mixer_state(global_reason="fader value stale"), ROWS))
        block = by_id(items)["mixer-block"]
        self.assertEqual(block["status"], pf.BAD)
        self.assertEqual(block["detail"], "Faderwert zu alt")

    def test_one_unknown_channel_blocks_the_whole_group(self):
        items = run(pf.check_mixer(mixer_state(blocked={4}), ROWS))
        s = statuses(items)
        self.assertEqual(s["mixer-group-Band"], pf.BAD)
        self.assertEqual(s["mixer-group-Predigt"], pf.OK)
        self.assertIn("Mic 4 (Kanal 4): Mute-Status unbekannt", by_id(items)["mixer-group-Band"]["detail"])

    def test_lock_item_follows_the_channels(self):
        # No global reason, but channels locked (e.g. after a reconnect without a dump):
        # never "Keine Sperre".
        some = by_id(run(pf.check_mixer(mixer_state(blocked={4}), ROWS)))["mixer-block"]
        self.assertEqual(some["status"], pf.WARN)
        self.assertEqual(some["title"], "1 Kanal gesperrt")
        every = by_id(run(pf.check_mixer(mixer_state(blocked={1, 2, 3, 4, 5}), ROWS)))["mixer-block"]
        self.assertEqual(every["status"], pf.BAD)
        self.assertEqual(every["title"], "Alle Kanäle gesperrt")

    def test_unknown_group_is_red_with_row(self):
        items = run(pf.check_mixer(mixer_state(groups={"Predigt": [1]}), ROWS))
        band = by_id(items)["mixer-group-Band"]
        self.assertEqual(band["status"], pf.BAD)
        self.assertEqual(band["row"], "r2")


class RealControllerMixerTests(unittest.TestCase):
    """check_mixer against the real Controller.send_block_reason (app/controller.py)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(mixer={"max_channels": 4}, safety={"group_send_delay_ms": 0})
        self.store = StateStore()
        self.link = SimpleNamespace(connected=True, session_epoch=time.monotonic() - 5, last_dump_ok_at=None,
                                    link_stale=lambda: False, sent=[])
        groups = GroupStore(Path(self.tmp.name) / "g.json", self.cfg.valid_channels(),
                            {"Predigt": [1, 2], "Band": [3, 4]})
        self.ctl = Controller(self.cfg, self.store, self.link, groups)
        self.state = SimpleNamespace(client=self.link, controller=self.ctl, cfg=self.cfg, store=self.store,
                                     groups=groups)

    def tearDown(self):
        self.tmp.cleanup()

    def observe(self, *channels):
        for ch in channels:
            asyncio.run(self.store.apply_event(FrameEvent(ch, False, "1f14b643", solo=False)))

    def test_known_channels_green_unknown_red(self):
        self.observe(1, 2, 3)              # channel 4 never seen on this connection
        self.link.last_dump_ok_at = time.monotonic()
        items = by_id(run(pf.check_mixer(self.state, ROWS)))
        self.assertEqual(items["mixer-dump"]["status"], pf.OK)
        self.assertEqual(items["mixer-group-Predigt"]["status"], pf.OK)
        self.assertEqual(items["mixer-group-Band"]["status"], pf.BAD)
        self.assertIn("Kanal 4", items["mixer-group-Band"]["detail"])
        self.assertEqual(items["mixer-block"]["status"], pf.WARN)

    def test_values_from_before_the_reconnect_lock_everything(self):
        self.observe(1, 2, 3, 4)
        self.link.session_epoch = time.monotonic() + 1   # reconnected after the values came
        self.link.last_dump_ok_at = self.link.session_epoch - 2
        items = by_id(run(pf.check_mixer(self.state, ROWS)))
        self.assertEqual(items["mixer-dump"]["status"], pf.BAD)
        self.assertEqual(items["mixer-block"]["status"], pf.BAD)
        self.assertEqual(items["mixer-block"]["title"], "Alle Kanäle gesperrt")
        self.assertEqual(items["mixer-group-Predigt"]["status"], pf.BAD)
        self.assertEqual(self.link.sent, [])


# -- program -----------------------------------------------------------------------

class FakeTranslation:
    abbreviation, name = "TEST", "Test"

    def resolve(self, reference):
        if "99" in reference.source:
            raise BibleError("Kapitel gibt es nicht")
        return []


class FakeBible:
    def __init__(self, translation=FakeTranslation()):
        self._translation = translation

    def translation(self):
        return self._translation


class FakeButtons:
    def __init__(self, ids=(), presets=None):
        self.ids = set(ids)
        self.presets = presets or {}

    async def get_button(self, button_id):
        return {"id": button_id, "native_action": {}} if button_id in self.ids else None

    async def camera_buttons(self):
        return []

    async def camera_preset(self, cam, preset):
        return self.presets.get((cam, preset))


class FakeScenes:
    def __init__(self, ids):
        self.ids = set(ids)

    async def get(self, scene_id):
        return {"id": scene_id} if scene_id in self.ids else None


def program_state(**extra):
    profiles = {"qr": SimpleNamespace(title="QR", target_ip="192.168.188.11", path="C:\\qr.png", kind="image",
                                      monitors=[1], mission_spotlight=False)}
    state = SimpleNamespace(
        songs=SimpleNamespace(songs={"a.foil": {}}, loaded_at=1.0),
        bible=FakeBible(),
        cfg=SimpleNamespace(desktop_display=SimpleNamespace(profiles=profiles)),
        light_scenes=FakeScenes({"warm"}),
        companion_button_store=FakeButtons({"obs-cam1"}),
    )
    for key, value in extra.items():
        setattr(state, key, value)
    return state


NOW = datetime(2026, 12, 9, 9, 0).astimezone()


class ProgramTests(unittest.TestCase):
    def rows(self):
        return [
            {"id": "a", "time": "10:00", "title": "Begrüßung", "group": "Predigt", "desktop": ["qr", "key:obs-cam1"],
             "light": "warm"},
            {"id": "b", "time": "10:05", "title": "Lied", "group": "Band", "song": "a.foil"},
            {"id": "c", "time": "10:20", "title": "Lesung", "group": "Predigt", "bible": "Johannes 3,16"},
        ]

    def test_green(self):
        items = run(pf.check_program(program_state(), self.rows(), NOW))
        self.assertEqual(set(statuses(items).values()), {pf.OK}, items)
        self.assertIn("Alle Bibelstellen gefunden (TEST)", [i["title"] for i in items])

    def test_empty_program_is_amber(self):
        items = run(pf.check_program(program_state(), [], NOW))
        self.assertEqual(statuses(items), {"program-empty": pf.WARN})

    def test_missing_song_bible_button_key_light_are_red_per_row(self):
        rows = self.rows()
        rows[0]["desktop"] = ["gone", "key:nope"]
        rows[0]["light"] = "dark"
        rows[1]["song"] = "missing.foil"
        rows[2]["bible"] = "Johannes 99,1"
        items = by_id(run(pf.check_program(program_state(), rows, NOW)))
        refs = items["program-refs-a"]
        self.assertEqual(refs["status"], pf.BAD)
        self.assertEqual(refs["row"], "a")
        self.assertIn("Action Button „gone“", refs["detail"])
        self.assertIn("Taste „nope“", refs["detail"])
        self.assertIn("Licht-Preset", refs["detail"])
        self.assertEqual(items["program-song-b"]["status"], pf.BAD)
        self.assertEqual(items["program-bible-c"]["status"], pf.BAD)
        self.assertNotIn("program-songs", items)
        self.assertNotIn("program-bible", items)

    def test_library_not_loaded_is_amber_failed(self):
        state = program_state(songs=SimpleNamespace(songs={}, loaded_at=None))
        items = by_id(run(pf.check_program(state, self.rows(), NOW)))
        self.assertEqual(items["program-songs"]["status"], pf.WARN)
        self.assertTrue(items["program-songs"]["failed"])
        self.assertIn("konnte nicht geprüft werden", items["program-songs"]["title"])

    def test_no_translation_is_red(self):
        state = program_state(bible=FakeBible(None))
        with patch("app.bible.online.configured", lambda: False):
            items = by_id(run(pf.check_program(state, self.rows(), NOW)))
        self.assertEqual(items["program-bible"]["status"], pf.BAD)

    def test_rows_without_group_are_amber_info(self):
        rows = self.rows()
        rows[1]["group"] = ""
        items = by_id(run(pf.check_program(program_state(), rows, NOW)))
        info = items["program-no-group"]
        self.assertEqual(info["status"], pf.WARN)
        self.assertEqual(info["row"], "b")
        self.assertIn("1 Programmpunkt ohne Mute Gruppe", info["title"])


def timed(*times):
    return [{"id": str(n), "time": t, "title": f"P{n}"} for n, t in enumerate(times)]


class TimeTests(unittest.TestCase):
    def check(self, rows, now=NOW):
        return statuses(pf._time_items(None, rows, now))

    def test_plausible(self):
        self.assertEqual(self.check(timed("10:00", "10:30", "11:15")), {"program-times": pf.OK})

    def test_over_midnight_is_fine(self):
        self.assertEqual(self.check(timed("23:30", "23:50", "00:10")), {"program-times": pf.OK})

    def test_one_row(self):
        self.assertEqual(self.check(timed("10:00")), {"program-times": pf.OK})

    def test_typo_gap_is_amber(self):
        result = self.check(timed("10:00", "10:20", "14:30", "14:40"))
        self.assertEqual(result, {"program-time-2": pf.WARN})

    def test_long_program_is_amber(self):
        result = self.check(timed("08:00", "10:30", "13:00", "15:30", "17:30"))
        self.assertEqual(result, {"program-time-4": pf.WARN})

    def test_invalid_time_is_red(self):
        rows = timed("10:00", "10:30")
        rows[1]["time"] = "zehn"
        self.assertEqual(self.check(rows)["program-time-1"], pf.BAD)

    def test_already_started_today_is_amber(self):
        rows = timed("10:00", "10:30")
        rows[0]["last_played_at"] = NOW.date().isoformat() + "T10:00:00"
        rows[1]["last_played_at"] = "2026-12-01T10:30:00"
        result = pf._time_items(None, rows, NOW)
        self.assertEqual(statuses(result), {"program-started": pf.WARN})
        self.assertIn("1 Punkt ist", result[0]["detail"])


# -- OBS ---------------------------------------------------------------------------

def fake_obs(scenes=("Cam 1", "Cam 2"), up=True, with_source=True):
    asked = []

    def obs(request_type, data):
        asked.append(request_type)
        if not up:
            return None
        if request_type == "GetSceneList":
            return {"scenes": [{"sceneName": s} for s in scenes]}
        if request_type == "GetInputList":
            return {"inputs": [{"inputName": "Bibel (Mixer)"}] if with_source else []}
        return {}

    obs.asked = asked
    return obs


class ObsTests(unittest.TestCase):
    ROW = {"id": "r", "time": "10:00", "title": "Predigt"}

    def test_green(self):
        items = pf.obs_items_blocking({"Cam 1": [self.ROW]}, False, 8765, fake_obs())
        self.assertEqual(statuses(items), {"obs-reachable": pf.OK, "obs-scenes": pf.OK})

    def test_unreachable_is_red(self):
        items = pf.obs_items_blocking({"Cam 1": [self.ROW]}, False, 8765, fake_obs(up=False))
        self.assertEqual(statuses(items), {"obs-reachable": pf.BAD})

    def test_missing_scene_is_red_with_row(self):
        items = by_id(pf.obs_items_blocking({"Kanzel": [self.ROW]}, False, 8765, fake_obs()))
        self.assertEqual(items["obs-scene-Kanzel"]["status"], pf.BAD)
        self.assertEqual(items["obs-scene-Kanzel"]["row"], "r")

    def test_missing_bible_source_is_red(self):
        with patch("app.api.bible._on_air_scenes", lambda: []):
            items = by_id(pf.obs_items_blocking({"Cam 1": [self.ROW]}, True, 8765, fake_obs(with_source=False)))
        self.assertEqual(items["obs-bible"]["status"], pf.BAD)

    def test_bible_plan_error_is_amber_not_grey(self):
        def obs(request_type, data):
            if request_type == "GetSceneList":
                return {"scenes": [{"sceneName": "Cam 1"}]}
            raise nc.NativeControlError("OBS antwortet nicht")
        with patch("app.api.bible._on_air_scenes", lambda: []):
            items = by_id(pf.obs_items_blocking({"Cam 1": [self.ROW]}, True, 8765, obs))
        self.assertEqual(items["obs-bible"]["status"], pf.WARN)
        self.assertTrue(items["obs-bible"]["failed"])

    def test_guard_refuses_everything_but_get(self):
        sent = []
        with patch.object(nc, "_obs_batch", lambda h, p, reqs: sent.extend(reqs) or [{} for _ in reqs]):
            for request_type in ("SetCurrentProgramScene", "CreateInput", "TriggerHotkeyByName", "", None):
                with self.assertRaises(RuntimeError):
                    pf._guarded_obs(request_type, {})
            self.assertEqual(sent, [])
            pf._guarded_obs("GetSceneList", None)
        self.assertEqual([r[0] for r in sent], ["GetSceneList"])


# -- cameras -----------------------------------------------------------------------

def camera_state(presets=None):
    return SimpleNamespace(companion_button_store=FakeButtons(presets=presets or {}),
                           camera_streams=None, camera_relay=None)


class CameraTests(unittest.TestCase):
    ROWS = [{"id": "r", "time": "10:00", "title": "Predigt", "cam1_preset": 3}]

    def check(self, up, presets=None):
        with patch.object(nc, "visca_reachable", lambda host, port, timeout=1.5: up):
            return by_id(run(pf.check_cameras(camera_state(presets), self.ROWS)))

    def test_green(self):
        items = self.check(True, {("cam1", 3): {"name": "Kanzel"}})
        self.assertEqual({k: v["status"] for k, v in items.items()},
                         {"camera-cam1": pf.OK, "camera-cam1-presets": pf.OK, "camera-cam2": pf.OK})

    def test_unnamed_preset_is_amber(self):
        self.assertEqual(self.check(True)["camera-cam1-presets"]["status"], pf.WARN)

    def test_unreachable_used_camera_is_red_unused_amber(self):
        items = self.check(False, {("cam1", 3): {"name": "Kanzel"}})
        self.assertEqual(items["camera-cam1"]["status"], pf.BAD)
        self.assertEqual(items["camera-cam2"]["status"], pf.WARN)


# -- display PCs ---------------------------------------------------------------------

class PcNeedsTests(unittest.TestCase):
    def test_screen_output_without_pc_is_skipped(self):
        bible = SimpleNamespace(outputs=lambda: [{"kind": "screen", "monitor": 1}, {"kind": "obs"}])
        state = SimpleNamespace(cfg=SimpleNamespace(desktop_display=SimpleNamespace(profiles={})),
                                songs=None, bible=bible)
        rows = [{"id": "r", "time": "10:00", "title": "Lesung", "bible": "Johannes 3,16"}]
        self.assertEqual(pf._pc_needs(state, rows), {})


# -- lights and beamer ---------------------------------------------------------------

class FakeCircuits:
    def __init__(self, values):
        self.values = values

    async def get(self, native, wait=None):
        return self.values

    def snapshot(self):
        return self.values


class FakeNative:
    async def get_beamer_state(self):
        return False

    async def get_beamer_frozen(self):
        return None


def light_state(dead=()):
    values = {k: (None if k in dead else False) for k in nc.SHELLY_HOSTS}
    return SimpleNamespace(native_controls=FakeNative(), light_circuits=FakeCircuits(values), names=None)


class LightTests(unittest.TestCase):
    def check(self, node, dead=()):
        with patch.object(nc, "artnet_status", lambda host=None: node):
            return by_id(run(pf.check_lights(light_state(dead), [])))

    def test_green_and_beamer_unchecked(self):
        items = self.check({"short_name": "Node", "outputs": []})
        self.assertEqual(items["lights-room"]["status"], pf.OK)
        self.assertEqual(items["lights-stage"]["status"], pf.OK)
        self.assertEqual(items["beamer"]["status"], pf.UNCHECKED)
        self.assertIn("sichtbar, unbekannt", items["beamer"]["title"])

    def test_dead_circuit_silent_node_and_merging_are_amber(self):
        items = self.check(None, dead=("light-left",))
        self.assertEqual(items["lights-room"]["status"], pf.WARN)
        self.assertEqual(items["lights-stage"]["status"], pf.WARN)
        merging = self.check({"short_name": "Node", "outputs": [{"merging": True}]})
        self.assertEqual(merging["lights-stage"]["status"], pf.WARN)


# -- summary and the whole endpoint ----------------------------------------------------

class SummaryTests(unittest.TestCase):
    def test_texts(self):
        def text(*s):
            return pf.summary([{"status": x} for x in s])["text"]
        self.assertEqual(text(pf.OK, pf.UNCHECKED), "Alles startklar")
        self.assertEqual(text(pf.WARN), "1 Warnung")
        self.assertEqual(text(pf.WARN, pf.WARN, pf.WARN, pf.BAD), "3 Warnungen, 1 Problem")
        self.assertEqual(text(pf.BAD, pf.BAD), "2 Probleme")

    def test_failed_check_never_reads_all_clear(self):
        failed = pf.failed("x", "Bereich", "kaputt")
        self.assertEqual(failed["status"], pf.WARN)
        self.assertEqual(pf.summary([failed, {"status": pf.OK}])["text"], "1 Warnung")
        self.assertEqual(pf.summary([{**failed, "status": pf.OK}])["text"], "Nicht alles geprüft")

    def test_worst(self):
        self.assertEqual(pf.worst([pf.OK, pf.UNCHECKED]), pf.UNCHECKED)
        self.assertEqual(pf.worst([pf.WARN, pf.BAD, pf.OK]), pf.BAD)
        self.assertEqual(pf.worst([]), pf.OK)


EXTRA = """desktop_display:
  enabled: true
  profiles:
    musik:
      title: Musik
      kind: audio
      path: 'C:\\\\Musik\\\\a.mp3'
      target_ip: 192.168.188.11
    bild:
      title: Bild
      kind: image
      path: 'C:\\\\b.png'
      target_ip: 192.168.188.12
"""


class Recorder:
    """Every device call the service makes while the check runs."""

    def __init__(self):
        self.calls = []

    def reset(self):
        self.calls.clear()

    def of(self, kind):
        return [c[1:] for c in self.calls if c[0] == kind]

    def patches(self, client_app):
        rec = self.calls

        def agent(url, token, payload, timeout):
            rec.append(("agent", url, payload))
            if "192.168.188.12" in url:
                raise TimeoutError("off")
            return {"ok": True, "version": "dev", "features": [], "mpv": "C:\\mpv.exe", "ytdlp": None}

        def obs(host, port, requests):
            rec.extend(("obs", r[0]) for r in requests)
            return [{"scenes": [{"sceneName": "Cam 1"}]} if r[0] == "GetSceneList" else {} for r in requests]

        def shelly(host, method, params):
            rec.append(("shelly", method))
            return {"output": False}

        def forbidden(name):
            def call(*args, **kwargs):
                rec.append(("forbidden", name))
            return call

        async def mixer_send(payload):
            rec.append(("forbidden", "mixer send"))

        return [
            patch.object(da, "_post", agent),
            patch.object(nc, "_obs_batch", obs),
            patch.object(nc, "_shelly_rpc", shelly),
            patch.object(nc, "visca_reachable", lambda host, port, timeout=1.5: rec.append(("visca-connect", host)) or True),
            patch.object(nc, "artnet_status", lambda host=None: rec.append(("artpoll",)) or {"short_name": "N", "outputs": []}),
            patch.object(nc, "_visca_tcp", forbidden("visca command")),
            patch.object(nc, "_post_beamer_form", forbidden("beamer")),
            patch.object(nc, "_send_artnet_frame", forbidden("artnet frame")),
            patch.object(client_app.state.client, "send", mixer_send),
        ]


class EndpointTests(unittest.TestCase):
    ROWS = [
        {"time": "10:00", "title": "Begrüßung", "group": "", "desktop": ["musik", "bild"], "cam1_preset": 3},
        {"time": "10:05", "title": "Lied", "group": "", "song": "x.foil", "cam2_scene": "Kanzel"},
    ]

    def test_only_reads_and_reports_every_area(self):
        recorder = Recorder()
        # Art-Net keepalive frames are the light's own heartbeat, not the check: no keepalive here.
        with patch.object(nc.NativeControlService, "start_keepalive", lambda self: None), \
                app_client(EXTRA, env={"DESKTOP_AGENT_TOKEN": "t"}) as (client, _folder):
            patches = recorder.patches(client.app)
            for p in patches:
                p.start()
            try:
                client.portal.call(client.app.state.program_items.replace_all, self.ROWS)
                recorder.reset()
                response = client.get("/preflight")
            finally:
                for p in reversed(patches):
                    p.stop()
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual([a["id"] for a in body["areas"]], [a[0] for a in pf.AREAS])
        for area in body["areas"]:
            self.assertTrue(area["items"], area["id"])
            for entry in area["items"]:
                self.assertTrue(entry["id"].startswith(area["id"]), entry["id"])
                self.assertIn(entry["status"], (pf.OK, pf.WARN, pf.BAD, pf.UNCHECKED))
        self.assertLess(body["duration_ms"], 6000)
        self.assertIn(body["status"], (pf.OK, pf.WARN, pf.BAD))
        items = {i["id"]: i for a in body["areas"] for i in a["items"]}
        # Faults show up: the mixer is not connected, the Kanzel scene is missing, a PC is off.
        self.assertEqual(items["mixer-connection"]["status"], pf.BAD)
        self.assertEqual(items["obs-scene-Kanzel"]["status"], pf.BAD)
        self.assertEqual(items["pcs:pc-192.168.188.12"]["status"], pf.BAD)
        self.assertEqual(items["pcs:pc-192.168.188.11-files"]["status"], pf.UNCHECKED)

        # Read-only.
        self.assertEqual(recorder.of("forbidden"), [])
        self.assertTrue(recorder.of("obs"))
        self.assertTrue(all(r[0].startswith("Get") for r in recorder.of("obs")), recorder.of("obs"))
        agents = recorder.of("agent")
        self.assertEqual({url.rsplit("/", 1)[-1] for url, _p in agents}, {"info"})
        self.assertTrue(all(payload == {} for _url, payload in agents), agents)
        self.assertEqual({m for (m,) in recorder.of("shelly")}, {"Switch.GetStatus"})
        self.assertTrue(recorder.of("visca-connect"))
        self.assertTrue(recorder.of("artpoll"))

    def test_one_area_and_unknown_area(self):
        with patch.object(nc.NativeControlService, "start_keepalive", lambda self: None), \
                app_client() as (client, _folder):
            one = client.get("/preflight?area=service")
            unknown = client.get("/preflight?area=kaffee")
        self.assertEqual(one.status_code, 200)
        self.assertEqual([a["id"] for a in one.json()["areas"]], ["service"])
        self.assertEqual(unknown.status_code, 404)

    def test_failing_area_is_amber(self):
        async def boom(*args):
            raise ValueError("kaputt")

        async def slow():
            await asyncio.sleep(10)

        with patch.object(pf, "AREA_SECONDS", 0.05):
            failed = run(pf._run_area("obs", lambda: boom()))
            late = run(pf._run_area("obs", slow))
        self.assertEqual(statuses(failed), {"obs-error": pf.WARN})
        self.assertTrue(failed[0]["failed"])
        self.assertIn("kaputt", failed[0]["detail"])
        self.assertEqual(statuses(late), {"obs-timeout": pf.WARN})

    def test_a_dead_area_makes_the_whole_result_amber(self):
        async def ok(*args):
            return [pf.item("fine", pf.OK, "gut")]

        async def boom(*args):
            raise RuntimeError("weg")

        state = SimpleNamespace(program_items=None)
        request = SimpleNamespace(app=SimpleNamespace(state=state))
        with patch.object(pf, "check_mixer", ok), patch.object(pf, "check_program", ok), \
                patch.object(pf, "check_obs", boom), patch.object(pf, "check_cameras", ok), \
                patch.object(pf, "check_display_pcs", ok), patch.object(pf, "check_lights", ok), \
                patch.object(pf, "check_service", ok):
            body = run(pf.run_checks(request))
        self.assertFalse(body["complete"])
        self.assertEqual(body["status"], pf.WARN)
        self.assertNotEqual(body["summary"]["text"], "Alles startklar")
        areas = {a["id"]: a for a in body["areas"]}
        self.assertFalse(areas["obs"]["answered"])
        self.assertTrue(areas["mixer"]["answered"])

    def test_presses_share_one_run_and_its_answer_for_a_moment(self):
        started = []

        async def fake_run(request, now=None, only=None):
            started.append(only)
            await asyncio.sleep(0.05)
            return {"run": len(started)}

        state = SimpleNamespace()
        request = SimpleNamespace(app=SimpleNamespace(state=state))

        async def scenario():
            first = await asyncio.gather(pf._shared_run(request, "obs"), pf._shared_run(request, "obs"),
                                         pf._shared_run(request, "mixer"))
            cached = await pf._shared_run(request, "obs")
            with patch.object(pf, "CACHE_SECONDS", 0.0):
                fresh = await pf._shared_run(request, "obs")
            return first, cached, fresh

        with patch.object(pf, "run_checks", fake_run):
            first, cached, fresh = run(scenario())
        self.assertEqual(first[0], first[1])          # two presses, one run
        self.assertEqual(sorted(started[:2]), ["mixer", "obs"])
        self.assertEqual(cached, first[0])            # within 2 s: the same answer
        self.assertEqual(fresh, {"run": 3})           # later: asked again
        self.assertEqual(len(started), 3)


class ConnectedMixerEndpointTests(unittest.TestCase):
    """The whole check against tools/fake_mixer.py on 127.0.0.1 (a port from
    the OS): the service is connected and has a dump, so it COULD send. The
    fake mixer records every command it receives: there must be none."""

    def setUp(self):
        from tools import fake_mixer

        self.loop = asyncio.new_event_loop()
        ready = threading.Event()
        self.commands = []

        async def start():
            self.server, self.mixer = await fake_mixer.serve(port=0)
            self.mixer.apply = lambda ftype, msg: self.commands.append((ftype, msg.hex()))
            self.port = self.server.sockets[0].getsockname()[1]
            ready.set()

        self.thread = threading.Thread(target=lambda: (self.loop.run_until_complete(start()), self.loop.run_forever()),
                                       daemon=True)
        self.thread.start()
        self.assertTrue(ready.wait(5))

    def tearDown(self):
        async def stop():
            self.server.close()
            await self.server.wait_closed()
        asyncio.run_coroutine_threadsafe(stop(), self.loop).result(5)
        self.loop.call_soon_threadsafe(self.loop.stop)
        self.thread.join(5)
        self.loop.close()

    def test_green_mixer_no_command_and_bible_obs_plan(self):
        from fastapi.testclient import TestClient

        from app.main import app

        config = (f"mixer:\n  ip: 127.0.0.1\n  port: {self.port}\n  mode: direct\n  max_channels: 8\n"
                  "groups:\n  Predigt:\n    channels: [1, 2]\n" + EXTRA)
        rows = [{"time": "10:00", "title": "Predigt", "group": "Predigt", "bible": "Johannes 3,16",
                 "cam1_scene": "Cam 1"}]
        recorder = Recorder()
        sent = []
        with tempfile.TemporaryDirectory(prefix="mixer_app_") as name:
            (Path(name) / "config.yaml").write_text(config, encoding="utf-8")
            env = {"MIXER_CONFIG": str(Path(name) / "config.yaml"), "DESKTOP_AGENT_TOKEN": "t"}
            with patch.dict(os.environ, env), no_mediamtx(), \
                    patch.object(nc.NativeControlService, "start_keepalive", lambda self: None), \
                    TestClient(app) as client:
                state = client.app.state
                deadline = time.monotonic() + 5
                while time.monotonic() < deadline and not (
                        state.client.connected and (state.client.last_dump_ok_at or 0) > state.client.session_epoch):
                    time.sleep(0.05)
                self.assertTrue(state.client.connected, "fake mixer not connected")
                real_send = state.client.send

                async def watched_send(payload):
                    if payload[6:10] in (bytes.fromhex("0000006e"), bytes.fromhex("00000072")):
                        sent.append(payload.hex())   # a command; the dump request (01) is the subscription
                    await real_send(payload)

                patches = recorder.patches(client.app)[:-1] + [
                    patch.object(state.client, "send", watched_send),
                    # Bible in OBS: the plan of "OBS einrichten" is asked, Get* only.
                    patch.object(state.bible, "overlay_mode", lambda: "mixer"),
                    patch.object(state.bible, "outputs", lambda: [{"kind": "obs", "mode": "lower"}]),
                    patch.object(state.bible, "translation", lambda: FakeTranslation()),
                ]
                for p in patches:
                    p.start()
                try:
                    client.portal.call(state.program_items.replace_all, rows)
                    recorder.reset()
                    body = client.get("/preflight").json()
                finally:
                    for p in reversed(patches):
                        p.stop()
        items = {i["id"]: i for a in body["areas"] for i in a["items"]}
        for item_id in ("mixer-connection", "mixer-dump", "mixer-panic", "mixer-block", "mixer-group-Predigt"):
            self.assertEqual(items[item_id]["status"], pf.OK, items[item_id])
        self.assertEqual(items["obs-bible"]["status"], pf.BAD)   # the fake OBS has no "Bibel (Mixer)"
        asked = [r for (r,) in recorder.of("obs")]
        self.assertIn("GetInputList", asked)
        self.assertTrue(all(r.startswith("Get") for r in asked), asked)
        self.assertEqual(recorder.of("forbidden"), [])
        self.assertEqual(sent, [])
        self.assertEqual(self.commands, [])


class ArtPollTests(unittest.TestCase):
    def test_dmx_frames_go_out_while_the_poll_waits(self):
        sender = nc._ArtNetSender()
        frames = []
        sock = SimpleNamespace(getsockname=lambda: ("", nc.ARTNET_PORT),
                               sendto=lambda packet, address: frames.append((time.monotonic(), packet[8:10])),
                               recvfrom=lambda n: (b"", ("0.0.0.0", 0)), close=lambda: None)
        sender._socket = sock

        def fake_select(r, w, x, timeout=None):
            if timeout:
                time.sleep(timeout)   # the node never answers
            return [], [], []

        with patch.object(nc.select, "select", fake_select):
            answer = []
            poll = threading.Thread(target=lambda: answer.append(sender.poll("10.0.0.1", timeout=0.6)))
            poll.start()
            time.sleep(0.1)
            began = time.monotonic()
            sender.send_dmx("10.0.0.1", 0, [0] * 512)
            took = time.monotonic() - began
            poll.join(2)
        self.assertEqual(answer, [None])  # no reply, and the poll ended
        self.assertLess(took, 0.2)    # not held up by the 0.6 s poll wait
        self.assertEqual([op for _t, op in frames], [b"\x00\x20", b"\x00\x50"])  # ArtPoll, then ArtDmx


if __name__ == "__main__":
    unittest.main()
