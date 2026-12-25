"""A page never waits for a slow device or the disk, and still never sees an
old state after a key.

- answers of slow devices (OBS, display PCs, Shellys, the beamer): the last
  one at once, the new one with the next poll;
- after a key the next poll waits for an answer asked for after it, and an
  answer asked for before is dropped, however late it comes;
- files are written off the event loop (app/jsonstore.py), in order;
- what every request passes (app/web_layer.py): refusals, Cache-Control,
  timings, the request log; GET /diagnostics/performance.
"""

import asyncio
import json
import logging
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from app import jsonstore, native_controls, pools
from app.jsonstore import flush_writes, read_json, write_json_async, write_json_atomic, write_json_behind
from app.media import MediaPcs, _moved_on
from app.obs_status import ObsStatus
from app.performance import WAITING, Performance, code_place

from tests.helpers import app_client

PC = "192.168.188.20"
CONFIG = ("desktop_display:\n  enabled: true\n  profiles:\n    musik:\n      title: Musik\n      kind: audio\n"
          f"      path: 'C:\\Musik\\bg.mp3'\n      target_ip: {PC}\n")
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}
QUICK = 0.15   # seconds: a page that did not wait (the devices below take 0.4 or more)


def took(work):
    begun = time.monotonic()
    result = work()
    return time.monotonic() - begun, result


class SlowObsTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_last_answer_at_once_and_a_new_one_after_a_key(self):
        scene, delay, asked = ["Cam 1"], [0.0], []

        def fetch():
            asked.append(scene[0])
            answer = {"program": scene[0], "preview": None}
            time.sleep(delay[0])
            return answer
        with patch("app.obs_status.STATUS_TTL_SECONDS", 0.0):
            status = ObsStatus(fetch)
            self.assertEqual((await status.get())["program"], "Cam 1")
            delay[0] = 0.4
            begun = time.monotonic()
            answers = await asyncio.gather(*(status.get() for _ in range(6)))
            self.assertLess(time.monotonic() - begun, QUICK)
            self.assertEqual({a["program"] for a in answers}, {"Cam 1"})
            self.assertEqual(len(asked), 2, "six pages, one question")
            # A key switches OBS while that question is still out.
            scene[0] = "Cam 2"
            status.invalidate()
            self.assertEqual((await status.get())["program"], "Cam 2", "waited for a question from after the key")
            await asyncio.sleep(0.2)
            self.assertEqual(status._value["program"], "Cam 2", "the older answer never replaces it")

    async def test_an_obs_that_hangs_after_a_key_is_not_known(self):
        release = threading.Event()
        self.addCleanup(release.set)
        with patch("app.obs_status.WAIT_SECONDS", 0.1), patch("app.obs_status.STATUS_TTL_SECONDS", 0.0):
            status = ObsStatus(lambda: {"program": "Cam 1", "preview": None})
            await status.get()
            status._fetch = lambda: release.wait(5) and {"program": "Cam 2", "preview": None}
            status.invalidate()
            answer = await status.get()
        self.assertEqual((answer["ok"], answer["program"]), (False, None), "never the scene from before the key")
        release.set()


    async def test_an_obs_that_is_off_is_waited_for_only_once(self):
        now, release = [0.0], threading.Event()
        self.addCleanup(release.set)

        def refused():
            raise native_controls.NativeControlError("OBS WebSocket unavailable")
        status = ObsStatus(refused, clock=lambda: now[0])
        self.assertFalse((await status.get())["ok"])
        now[0] = 600.0   # no page was open for ten minutes
        status._fetch = lambda: release.wait(5) and refused()
        begun = time.monotonic()
        self.assertFalse((await status.get())["ok"])
        self.assertLess(time.monotonic() - begun, QUICK)
        release.set()


class Agent:
    """One display PC that plays music and answers slowly."""

    def __init__(self):
        self.delay, self.state, self.lists = 0.0, "playing", 0

    def post(self, url, _token, payload, timeout):
        if PC not in url:
            return {"ok": True, "media": []}   # the other display PCs play nothing
        if not url.endswith("/media"):
            if "close" in url or payload.get("action") == "stop":
                self.state = None
            return {"ok": True}
        if payload["action"] != "list":
            self.state = "paused" if payload["action"] == "pause" else "playing"
            return {"ok": True, "media": self.entry()}
        self.lists += 1
        answer = {"ok": True, "media": [self.entry()] if self.state else []}   # as it is when asked
        time.sleep(self.delay)
        return answer

    def entry(self):
        return {"id": "musik", "kind": "audio", "state": self.state, "controls": True, "position": 10.0,
                "duration": 100.0, "remaining": 90.0}


class SlowDisplayPcTests(unittest.TestCase):
    def setUp(self):
        self.agent = Agent()
        for p in (patch("app.display_agent._post", self.agent.post), patch("app.media.FRESH_SECONDS", 0.0)):
            p.start()
            self.addCleanup(p.stop)
        context = app_client(CONFIG, env=ENV)
        self.client, _folder = context.__enter__()
        self.addCleanup(context.__exit__, None, None, None)

    def music(self):
        return next((e for e in self.client.get("/media").json()["media"] if e["id"] == "musik"), None)

    def test_the_last_answer_at_once_with_the_time_moved_on(self):
        self.assertEqual(self.music()["position"], 10.0)
        self.agent.delay = 0.5
        time.sleep(0.3)
        seconds, entry = took(self.music)
        self.assertLess(seconds, QUICK)
        self.assertAlmostEqual(entry["position"], 10.3, delta=0.2)
        self.assertAlmostEqual(entry["position"] + entry["remaining"], 100.0, places=2)
        asked = self.agent.lists
        for _ in range(5):
            self.music()
        self.assertEqual(self.agent.lists, asked, "one question at a time")

    def test_a_pause_is_not_undone_by_an_older_answer(self):
        self.music()
        self.agent.delay = 0.4
        self.music()   # its question is out: it will say "playing"
        self.assertTrue(self.client.post("/media/musik/pause").json()["ok"])
        end = time.monotonic() + 0.7
        while time.monotonic() < end:
            self.assertEqual(self.music()["state"], "paused")
            time.sleep(0.02)

    def test_after_a_stop_the_next_poll_shows_it_gone(self):
        self.music()
        self.agent.delay = 0.4
        self.music()
        self.assertTrue(self.client.post("/media/musik/stop").json()["ok"])
        self.assertIsNone(self.music())

    def test_only_what_plays_moves_on(self):
        entry = {"state": "playing", "position": 98.0, "duration": 100.0, "remaining": 2.0}
        self.assertEqual(_moved_on(entry, 5.0), {**entry, "position": 100.0, "remaining": 0.0})
        self.assertIs(_moved_on(entry, 0.1), entry)
        paused = {**entry, "state": "paused"}
        self.assertIs(_moved_on(paused, 5.0), paused)

    def test_a_question_that_breaks_counts_as_down(self):
        async def main():
            pcs = MediaPcs()

            async def broken():
                raise RuntimeError("bug")
            with self.assertLogs("mixer.media", "ERROR"):
                await pcs.question(PC, broken)
            return pcs.answer(PC)["state"]
        self.assertEqual(asyncio.run(main()), "down")


class SlowLightAndBeamerTests(unittest.TestCase):
    def test_lights_and_beamer_state_wait_for_no_device(self):
        delay, release = [0.0], threading.Event()
        self.addCleanup(release.set)

        def shelly(_host, _method, _params):
            time.sleep(delay[0])
            return {"output": True}

        def beamer(*_form):
            release.wait(5)
        with patch.object(native_controls, "_shelly_rpc", shelly), patch("app.lights.CIRCUIT_CACHE_SECONDS", 0), \
                patch.object(native_controls, "_post_beamer_form", beamer), app_client() as (client, _folder):
            self.assertTrue(all(c["on"] for c in client.get("/lights").json()["circuits"]))
            delay[0] = 0.4
            seconds, answer = took(lambda: client.get("/lights").json())
            self.assertLess(seconds, QUICK)
            self.assertTrue(all(c["on"] for c in answer["circuits"]), "their last state")
            key = threading.Thread(target=client.post, args=("/companion/buttons/beamer-hide/press",))
            key.start()
            time.sleep(0.1)   # the command is on its way to a beamer that does not answer
            seconds, answer = took(lambda: client.get("/beamer/state").json())
            self.assertLess(seconds, QUICK)
            self.assertFalse(answer["hidden"], "not hidden until the beamer took it")
            release.set()
            key.join(5)
            self.assertTrue(client.get("/beamer/state").json()["hidden"], "and the next poll shows it")


class WriteTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.addCleanup(flush_writes)
        self.path = Path(folder.name) / "state.json"
        self.syncs = 0
        fsync = os.fsync

        def slow(fd):
            self.syncs += 1
            time.sleep(0.1)
            fsync(fd)
        patcher = patch.object(jsonstore.os, "fsync", slow)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_behind_returns_at_once_and_writes_the_newest(self):
        seconds, _ = took(lambda: [write_json_behind(self.path, {"level": n}) for n in range(50)])
        self.assertLess(seconds, 0.09)
        self.assertEqual(read_json(self.path, dict), {"level": 49}, "reading waits for what was saved last")
        self.assertLessEqual(self.syncs, 2, "a slider's steps are not all written")

    def test_what_is_saved_is_as_it_was_when_asked(self):
        data = {"level": 1}
        write_json_behind(self.path, data)
        data["level"] = 2
        self.assertEqual(read_json(self.path, dict), {"level": 1})

    def test_a_later_write_wins_whichever_way_it_goes(self):
        write_json_behind(self.path, {"n": 1})
        write_json_atomic(self.path, {"n": 2})
        flush_writes(self.path)
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"n": 2})

    async def test_async_waits_for_the_disk_but_the_loop_does_not(self):
        beats = []

        async def beat():
            while True:
                beats.append(time.monotonic())
                await asyncio.sleep(0.005)
        task = asyncio.create_task(beat())
        await write_json_async(self.path, {"n": 1})
        task.cancel()
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8")), {"n": 1}, "in the file when it returns")
        self.assertGreater(len(beats), 5)

    async def test_errors(self):
        with patch.object(jsonstore.os, "replace", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                await write_json_async(self.path, {"n": 1})
            with self.assertLogs("mixer.jsonstore", "WARNING") as logs:
                write_json_behind(self.path, {"n": 2}, "light state")
                flush_writes(self.path)
        self.assertIn("light state", logs.output[0])
        write_json_atomic(self.path, {"n": 3})
        self.assertEqual(read_json(self.path, dict), {"n": 3}, "a failed write blocks no later one")

    def test_the_service_saves_what_is_left_when_it_stops(self):
        with app_client() as (client, folder):
            client.post("/beamer/state", json={"hidden": True})
        # The folder is gone now; nothing may still be waiting to be written.
        self.assertFalse([f for f in jsonstore._behind.values() if not f.done()])


class SaveTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_store_holds_up_the_event_loop_while_it_saves(self):
        from app.camera_streams import CameraStreamStore
        from app.channel_views import ChannelViewStore
        from app.companion_buttons import COMPANION_BUTTONS, CompanionButtonStore
        from app.group_presets import GroupPresetStore
        from app.lights import LightSceneStore
        from app.names import NameStore
        from app.power_control import PowerControlStore
        from app.program_items import ProgramItemStore
        from app.program_pdf import ProgramPdfStore
        from app.shortcuts import ShortcutStore
        from app.target_pcs import DEFAULT_PCS, TargetPcStore
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            stage = {"zones": {"left": 90}, "warm": 1, "cold": 2}
            saves = {
                "cameras": CameraStreamStore(folder / "cameras.json").add("Cam", "rtsp://10.255.0.1/x"),
                "views": ChannelViewStore(folder / "views.json").create("A", [1], {1, 2}),
                "buttons": CompanionButtonStore(folder / "buttons.json", COMPANION_BUTTONS).create_category("Neu"),
                "presets": GroupPresetStore(folder / "presets.json").set("Band", 1, description="x"),
                "scenes": LightSceneStore(folder / "scenes.json").save({"name": "A", "stage": stage}),
                "names": NameStore(folder / "names.json").set("power-target", "beamer", "Leinwand"),
                "power": PowerControlStore(folder / "power.json").set([], True, set()),
                "program": ProgramItemStore(folder / "program.json").create({"title": "A", "time": "10:00"}),
                "pdf": ProgramPdfStore(folder / "pdf.json").save({"points": [1]}),
                "shortcuts": ShortcutStore(folder / "shortcuts.json").create({"title": "A"}),
                "pcs": TargetPcStore(folder / "pcs.json").set([dict(pc) for pc in DEFAULT_PCS]),
            }
            for store, save in saves.items():
                gaps, running = [], True

                async def beat():
                    last = time.monotonic()
                    while running:
                        await asyncio.sleep(0.005)
                        now = time.monotonic()
                        gaps.append(now - last)
                        last = now
                with self.subTest(store=store), patch.object(jsonstore.os, "fsync", lambda _fd: time.sleep(0.3)):
                    task = asyncio.create_task(beat())
                    await asyncio.sleep(0)
                    await save
                    running = False
                    await task
                    self.assertLess(max(gaps), 0.2)
                    self.assertTrue((folder / f"{store}.json").exists(), "saved when the call returns")


class PoolTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_kind_of_device_that_hangs_delays_no_other(self):
        release = threading.Event()
        hanging = [asyncio.create_task(pools.run("obs", release.wait, 5)) for _ in range(10)]
        await asyncio.sleep(0.05)
        begun = time.monotonic()
        self.assertEqual(await pools.run("stage", lambda: "frame"), "frame")
        self.assertEqual(await asyncio.to_thread(lambda: 1), 1)
        self.assertLess(time.monotonic() - begun, QUICK)
        obs = pools.report()["obs"]
        self.assertEqual((obs["busy"], obs["waiting"]), (obs["threads"], 10 - obs["threads"]))
        release.set()
        await asyncio.gather(*hanging)
        await asyncio.sleep(0.05)
        obs = pools.report()["obs"]
        self.assertEqual((obs["busy"], obs["waiting"]), (0, 0))
        self.assertGreater(obs["longest_wait_ms"], 0)

    async def test_errors_come_back(self):
        with self.assertRaises(ZeroDivisionError):
            await pools.run("disk", lambda: 1 / 0)


class WebLayerTests(unittest.TestCase):
    def test_cache_control(self):
        with patch.dict(os.environ, {"MIXER_BUILD_ID": "r42"}), app_client() as (client, _folder):
            def cache(path):
                return client.get(path).headers.get("cache-control")
            self.assertEqual(cache("/"), "no-cache", "the page itself is always checked")
            self.assertEqual(cache("/js/core.js"), "no-cache")
            self.assertEqual(cache("/js/core.js?v=r41"), "no-cache", "a page from before the update")
            self.assertEqual(cache("/js/core.js?v=r42"), "public, max-age=31536000, immutable")
            self.assertEqual(cache("/js/none.js?v=r42"), "no-cache", "a missing file is not kept")
            self.assertEqual(cache("/state"), "no-store")
            client.app.state.static_is_release = False
            self.assertEqual(cache("/js/core.js?v=r42"), "no-cache", "files changed by hand next to the .exe")
        with app_client() as (client, _folder):
            self.assertEqual(client.get("/js/core.js?v=dev").headers["cache-control"], "no-cache")

    def test_refusals(self):
        with app_client() as (client, _folder), self.assertLogs("mixer.requests", "WARNING"):
            answer = client.post("/panic/disable", headers={"Origin": "http://evil.example"})
            self.assertEqual(answer.status_code, 403)
            self.assertEqual(answer.json(), {"ok": False, "reason": "request from another web site refused"})
            self.assertEqual(client.get("/state", headers={"Host": "evil.example"}).status_code, 403)
            self.assertTrue(client.get("/state").json()["enabled"], "nothing ran")

    def test_only_what_does_something_is_logged(self):
        with app_client() as (client, _folder), self.assertLogs("mixer.requests", "INFO") as logs:
            client.get("/state")
            client.post("/channels/99/toggle?secret=1")
        self.assertEqual(len(logs.output), 1)
        self.assertRegex(logs.output[0], r"POST /channels/99/toggle -> 400 \(\d+ ms\)")


class DiagnosticsTests(unittest.TestCase):
    def test_the_report(self):
        with app_client() as (client, _folder):
            for _ in range(3):
                client.get("/state")
            client.post("/channels/3/toggle")
            client.get("/js/core.js")
            client.get("/nothing-here/token-abc")
            answer = client.get("/diagnostics/performance").json()
            routes = answer["routes"]
            self.assertEqual(routes["GET /state"]["count"], 3)
            self.assertIn("POST /channels/{channel}/toggle", routes, "the pattern, not the values")
            self.assertIn("GET (page files)", routes)
            self.assertNotIn("token-abc", json.dumps(answer))
            self.assertEqual(answer["pools"]["shared"]["threads"], pools.SHARED_THREADS)
            self.assertGreater(answer["cpu"]["cores"], 0)
            self.assertIn("p95_ms", answer["event_loop"])

    def test_a_slow_poll_is_logged_once_a_minute(self):
        performance = Performance()
        with self.assertLogs("mixer.performance", "WARNING") as logs:
            for _ in range(5):
                performance.note("/lights", "GET", 200, 0.4)
        self.assertEqual(len(logs.output), 1)
        with self.assertNoLogs() if hasattr(self, "assertNoLogs") else patch("builtins.id"):
            performance.note("/preflight", "GET", 200, 2.0)            # may take that long
            performance.note("/bible/live", "GET", 200, 25.0, True)    # a long poll
        report = performance.report()
        self.assertEqual(report["routes"]["GET /lights"]["slow"], 5)
        self.assertEqual(report["routes"]["GET /bible/live"]["longest_ms"], 0.0)
        self.assertEqual([entry["request"] for entry in report["slow_requests"]], ["GET /lights"] * 5)

    def test_it_says_where_the_loop_stood_still(self):
        async def main():
            performance = Performance()
            performance.start()
            await asyncio.sleep(0.05)
            time.sleep(0.6)   # code that holds the event loop
            await asyncio.sleep(0.4)
            performance.stop()
            return performance.report()["event_loop"]
        with self.assertLogs("mixer.performance", logging.WARNING) as logs:
            loop = asyncio.run(main())
        self.assertEqual(loop["stood_still"], 1)
        self.assertGreater(loop["last"][0]["ms"], 400)
        self.assertIn("test_performance.py", loop["last"][0]["where"])
        self.assertIn("test_performance.py", logs.output[0])

    def test_an_idle_loop_is_told_from_a_busy_one(self):
        class Code:
            co_name, co_filename = "select", "/usr/lib/python3/selectors.py"

        class Frame:
            f_code, f_lineno, f_back = Code, 1, None
        self.assertEqual(code_place(Frame), WAITING)


if __name__ == "__main__":
    unittest.main()
