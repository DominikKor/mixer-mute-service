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
from tools.run_local_test import FAKE_CAMERAS, seed_fake_cameras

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


if __name__ == "__main__":
    unittest.main()
