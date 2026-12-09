"""Startklar-Check (app/preflight.py, GET /preflight).

- Every area has its green, amber and red paths, built from fakes.
- Start times: gaps around the clock (a program over midnight is fine),
  typos and an already started program are amber.
- The endpoint only reads: on fake devices, OBS gets only Get* requests,
  display agents only /info without audio sources, the Shellys only
  Switch.GetStatus; nothing reaches the mixer, the beamer or a camera's
  VISCA commands. A non-Get OBS request is refused before it could leave.
- ?area= runs one area; an unknown one is a 404.

No test here opens a network connection (tests/__init__.py guards that).
"""

import asyncio
import time
import unittest
from datetime import datetime
from types import SimpleNamespace
from unittest.mock import patch

import tests  # noqa: F401 - the network guard
from tests.helpers import app_client

import app.display_agent as da
import app.native_controls as nc
from app import preflight as pf
from app.bible import BibleError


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
                          channel_label=lambda ch: f"Mic {ch}")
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

    def test_unknown_group_is_red_with_row(self):
        items = run(pf.check_mixer(mixer_state(groups={"Predigt": [1]}), ROWS))
        band = by_id(items)["mixer-group-Band"]
        self.assertEqual(band["status"], pf.BAD)
        self.assertEqual(band["row"], "r2")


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

    def test_library_not_loaded_is_unchecked(self):
        state = program_state(songs=SimpleNamespace(songs={}, loaded_at=None))
        items = by_id(run(pf.check_program(state, self.rows(), NOW)))
        self.assertEqual(items["program-songs"]["status"], pf.UNCHECKED)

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


# -- lights and beamer ---------------------------------------------------------------

class FakeCircuits:
    def __init__(self, values):
        self.values = values

    async def get(self, native):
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

    def test_failing_area_becomes_unchecked(self):
        async def boom(*args):
            raise ValueError("kaputt")

        async def slow():
            await asyncio.sleep(10)

        with patch.object(pf, "AREA_SECONDS", 0.05):
            failed = run(pf._run_area("obs", lambda: boom()))
            late = run(pf._run_area("obs", slow))
        self.assertEqual(statuses(failed), {"obs-error": pf.UNCHECKED})
        self.assertIn("kaputt", failed[0]["detail"])
        self.assertEqual(statuses(late), {"obs-timeout": pf.UNCHECKED})


if __name__ == "__main__":
    unittest.main()
