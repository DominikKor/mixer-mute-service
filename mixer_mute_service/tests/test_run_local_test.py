"""tools/run_local_test.py --fake-cameras: the cameras it adds pass the
service's own checks, stay out of the mixer LAN and never replace cameras
a data folder already has."""

import ipaddress
import json
import tempfile
import unittest
from pathlib import Path
from urllib.parse import urlsplit

from app.camera_streams import CameraStreamStore
from tools.run_local_test import FAKE_CAMERAS, FakeDevices, fake_router, mount_fake_router, seed_fake_cameras

MIXER_LAN = ipaddress.ip_network("192.168.188.0/24")


class FakeCameraTests(unittest.TestCase):
    def test_addresses_are_private_and_outside_the_mixer_lan(self):
        for camera in FAKE_CAMERAS:
            host = ipaddress.ip_address(urlsplit(camera["rtsp_url"]).hostname)
            self.assertTrue(host.is_private, camera)
            self.assertNotIn(host, MIXER_LAN, camera)

    def test_seeded_cameras_are_valid_for_the_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            data = Path(tmp)
            self.assertTrue(seed_fake_cameras(data))
            store = CameraStreamStore(data / "camera_streams.json")
            self.assertEqual([c["id"] for c in store._cameras], [c["id"] for c in FAKE_CAMERAS])
            self.assertFalse((data / "camera_streams.json.corrupt").exists())

    def test_existing_cameras_are_kept(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "camera_streams.json"
            mine = {"cameras": [{"id": "cam-x", "name": "Mine", "rtsp_url": "rtsp://10.1.2.3/s",
                                 "username": "", "password": ""}]}
            path.write_text(json.dumps(mine), encoding="utf-8")
            self.assertFalse(seed_fake_cameras(Path(tmp)))
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), mine)


class RealServiceHasNoFakeRoutesTests(unittest.TestCase):
    """The /_fake fault switches exist only in tools/run_local_test.py: the
    service itself (app.main.app, as the Windows service runs it) has none."""

    def test_no_fake_route_in_the_service(self):
        from tests.helpers import app_client

        def paths(routes, prefix=""):
            for route in routes:
                path = prefix + getattr(route, "path", "")
                yield path
                inner = (getattr(route, "routes", None)  # a router (or its included copy, newer FastAPI)
                         or getattr(getattr(route, "original_router", None), "routes", None)
                         or getattr(getattr(route, "app", None), "routes", None))
                if inner:
                    yield from paths(inner, path)

        with app_client() as (client, _folder):
            found = list(paths(client.app.routes))
            self.assertIn("/state", found)   # the walk reaches the mounted routes
            self.assertFalse([p for p in found if "_fake" in p], found)
            self.assertEqual(client.get("/_fake").status_code, 404)
            for path in ("/_fake/mixer/off", "/_fake/mixer/console?ch=1&muted=1", "/_fake/device/obs/off"):
                self.assertIn(client.post(path).status_code, (404, 405), path)


class FakeFaultRouteTests(unittest.TestCase):
    """/_fake/...: switched faults reach the fake mixer and fake devices, and the
    routes win over the page's static files mounted at /."""

    def setUp(self):
        import asyncio

        from fastapi import FastAPI
        from fastapi.staticfiles import StaticFiles
        from fastapi.testclient import TestClient

        import app.native_controls as native
        from tools.fake_mixer import MixerState

        self.tmp = tempfile.TemporaryDirectory()
        app = FastAPI()
        app.mount("/", StaticFiles(directory=self.tmp.name, html=True), name="ui")
        self.loop = asyncio.new_event_loop()
        self.mixer = MixerState.default()
        self.fakes = FakeDevices(native)
        mount_fake_router(app, fake_router(self.fakes, self.loop, self.mixer))
        self.client = TestClient(app)
        self.native = native

    def tearDown(self):
        self.loop.close()
        self.tmp.cleanup()

    def test_mixer_faults(self):
        self.assertEqual(self.client.post("/_fake/mixer/strange?ch=3").status_code, 200)
        self.assertEqual(self.mixer.strange, {3})
        self.client.post("/_fake/mixer/normal?ch=3")
        self.client.post("/_fake/mixer/silent")
        self.client.post("/_fake/mixer/console?ch=4&muted=0&fader=1200")
        self.assertEqual(self.client.get("/_fake").json()["mixer"], {"offline": False, "silent": True, "strange": []})
        self.assertFalse(self.mixer.inputs[4].muted)
        self.assertEqual(self.mixer.inputs[4].fader, 1000.0)   # never outside 0..1000
        self.client.post("/_fake/mixer/off")
        self.assertTrue(self.mixer.offline)
        self.assertEqual(self.client.post("/_fake/mixer/strange?ch=99").status_code, 400)

    def test_device_off_makes_its_calls_fail(self):
        self.assertEqual(self.client.post("/_fake/device/obs/off").json()["down"], ["obs"])
        with self.assertRaises(self.native.NativeControlError):
            self.fakes.obs("h", 1, "GetCurrentProgramScene")
        self.client.post("/_fake/device/obs/on")
        self.assertEqual(self.fakes.obs("h", 1, "GetCurrentProgramScene")["sceneName"], "Cam 1")
        self.assertEqual(self.client.post("/_fake/device/mixer/off").status_code, 404)

    def test_cam_live_key_finds_its_source(self):
        # native_controls "obs-live": the scene's source made visible, then the cut.
        items = self.fakes.obs("h", 1, "GetSceneItemList", {"sceneName": "Cam 2"})["sceneItems"]
        item = next(i for i in items if i["sourceName"] == "Cam2")
        self.fakes.obs("h", 1, "SetSceneItemEnabled",
                       {"sceneName": "Cam 2", "sceneItemId": item["sceneItemId"], "sceneItemEnabled": True})
        self.fakes.obs("h", 1, "SetCurrentProgramScene", {"sceneName": "Cam 2"})
        self.assertEqual(self.fakes.obs("h", 1, "GetCurrentProgramScene")["sceneName"], "Cam 2")


if __name__ == "__main__":
    unittest.main()
