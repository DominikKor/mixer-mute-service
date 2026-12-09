"""Desktop key types (app/profile_kind.py PROFILE_TYPES, app/api/desktop.py):
the dialog picks Datei / Link, Mission Spotlight, Uhr or Bibeltext; only
Datei / Link carries a path from the user.

Verifies: each special type is saved without a path and listed with its
type, in the fields config.yaml always had ("clock:", "bible:",
mission_spotlight); a path, kind or Spotlight flag sent with a special type
is refused, as are "clock:" / "bible:" / Spotlight as a plain path; a page
from before the types still saves as it did. Mission Spotlight uses one
folder (mission_spotlight.json): set and checked over the API, taken over at
start from the keys that had their own folder (logged, config.yaml
unchanged), and an old Spotlight key keeps its kind and folder when edited.
A Spotlight key without any folder is refused with a reason, nothing sent.
The agent gets exactly the keys it got before. No device is contacted.
"""

import json
import unittest
from unittest import mock

from app import mission_spotlight
from app.config import DesktopProfileConfig
from app.desktop_profiles import ProfileEditError, validate_profile
from tests.helpers import app_client

BEAMER = "192.168.188.11"
DESKTOP = "desktop_display:\n  enabled: true\n  token_env: KT_TEST_TOKEN\n  profiles: {}\n"
OLD_SPOTLIGHT = (
    "desktop_display:\n  enabled: true\n  token_env: KT_TEST_TOKEN\n  profiles:\n"
    "    spot:\n      title: Mission Spotlight\n      kind: audio\n      path: 'I:\\Mission Spotlight\\'\n"
    f"      target_ip: {BEAMER}\n      mission_spotlight: true\n"
    "    spot2:\n      title: Spotlight Bild\n      kind: image\n      path: 'J:\\Anderer Ordner'\n"
    f"      target_ip: {BEAMER}\n      mission_spotlight: true\n"
)
ENV = {"KT_TEST_TOKEN": "t"}
BASE = {"target_ip": BEAMER, "monitor": 1, "monitors": [], "fullscreen": True, "position": "top-left",
        "args": [], "fade": False, "fade_seconds": 5}
# What the agent's /display took before the types (it refuses any other key).
AGENT_KEYS = {"id", "title", "kind", "path", "args", "fullscreen", "monitor", "position"}


def listed(client, profile_id):
    return next(p for p in client.get("/desktop/profiles").json()["profiles"] if p["id"] == profile_id)


class SpecialTypeTests(unittest.TestCase):
    def test_clock_and_bible_are_saved_without_a_path(self):
        with app_client(DESKTOP, env=ENV) as (client, folder):
            for type_, path in (("clock", "clock:"), ("bible", "bible:")):
                with self.subTest(type_=type_):
                    r = client.post("/desktop/profiles", json={**BASE, "id": type_, "title": type_.title(), "type": type_})
                    self.assertEqual(r.status_code, 200, r.text)
                    item = listed(client, type_)
                    self.assertEqual((item["type"], item["kind"], item["path"], item["mission_spotlight"]),
                                     (type_, "image", path, False))
            text = (folder / "config.yaml").read_text(encoding="utf-8")
            self.assertIn('path: "clock:"', text)
            self.assertIn('path: "bible:"', text)
            self.assertNotIn("type", text, "nothing new in config.yaml")

    def test_a_special_type_takes_no_path(self):
        with app_client(DESKTOP, env=ENV) as (client, _):
            for extra in ({"path": "I:\\x.png"}, {"kind": "file"}, {"mission_spotlight": True}):
                for type_ in ("clock", "bible", "spotlight"):
                    with self.subTest(type_=type_, extra=extra):
                        r = client.post("/desktop/profiles", json={**BASE, "id": "x", "title": "X", "type": type_, **extra})
                        self.assertEqual(r.status_code, 400, r.text)
            for body in ({"path": "clock:"}, {"path": "bible:"}, {"path": "I:\\Spot", "mission_spotlight": True}):
                with self.subTest(body=body):
                    r = client.post("/desktop/profiles", json={**BASE, "id": "x", "title": "X", "type": "path", **body})
                    self.assertEqual(r.status_code, 400, r.text)
            r = client.post("/desktop/profiles", json={**BASE, "id": "x", "title": "X", "type": "folder"})
            self.assertEqual(r.status_code, 400)
            r = client.post("/desktop/profiles", json={**BASE, "id": "c", "title": "C", "type": "clock",
                                                       "monitors": [1, 2]})
            self.assertEqual(r.status_code, 400, "the clock shows on one monitor")
            self.assertEqual(client.get("/desktop/profiles").json()["profiles"], [])
            # The Bible page: on as many monitors as wanted
            r = client.post("/desktop/profiles", json={**BASE, "id": "b", "title": "B", "type": "bible",
                                                       "monitors": [1, 2, 3]})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(listed(client, "b")["monitors"], [1, 2, 3])

    def test_a_file_or_link_and_a_page_from_before(self):
        with app_client(DESKTOP, env=ENV) as (client, _):
            r = client.post("/desktop/profiles", json={**BASE, "id": "qr", "title": "QR", "type": "path",
                                                       "path": "I:\\Bilder\\QR.png"})
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((listed(client, "qr")["type"], listed(client, "qr")["kind"]), ("path", "image"))
            # An older page: no type, the clock as its path, Spotlight as a flag with a folder.
            r = client.post("/desktop/profiles", json={**BASE, "id": "uhr", "title": "Uhr", "path": "clock:"})
            self.assertEqual((r.status_code, listed(client, "uhr")["type"]), (200, "clock"))
            r = client.post("/desktop/profiles", json={**BASE, "id": "ms", "title": "MS", "path": "I:\\Spot",
                                                       "mission_spotlight": True})
            self.assertEqual((r.status_code, listed(client, "ms")["type"]), (200, "spotlight"))

    def test_validation(self):
        validate_profile(DesktopProfileConfig(title="B", kind="image", path="bible:"))
        validate_profile(DesktopProfileConfig(title="B", kind="image", path="bible:", monitors=[1, 2]))
        validate_profile(DesktopProfileConfig(title="MS", kind="file", path="", mission_spotlight=True))
        for fields in ({"kind": "file", "path": "bible:"}, {"kind": "image", "path": "BIBLE:"},
                       {"kind": "image", "path": "clock:", "monitors": [1, 2]},
                       {"kind": "image", "path": "bible:", "mission_spotlight": True},
                       {"kind": "program", "path": "", "mission_spotlight": True},
                       {"kind": "file", "path": "", "mission_spotlight": False}):
            with self.subTest(fields=fields), self.assertRaises(ProfileEditError):
                validate_profile(DesktopProfileConfig(title="X", **fields))


class SpotlightFolderTests(unittest.TestCase):
    def test_one_folder_for_every_spotlight_key(self):
        with app_client(DESKTOP, env=ENV) as (client, folder):
            r = client.post("/desktop/profiles", json={**BASE, "id": "spot", "title": "MS", "type": "spotlight"})
            self.assertEqual(r.status_code, 200, r.text)
            item = listed(client, "spot")
            # A new Spotlight key: the week's file (a video), no folder of its own.
            self.assertEqual((item["type"], item["kind"], item["path"], item["resolved_path"]), ("spotlight", "file", "", ""))
            with mock.patch("app.display_agent.call", mock.AsyncMock(return_value={"ok": True})) as call:
                r = client.post("/desktop/spot/open")
            self.assertEqual(r.status_code, 409)
            self.assertIn("noch kein Ordner", r.json()["reason"])
            call.assert_not_called()

            for bad in ("Spotlight", "I:\\Spot*", "I:\\a\nb", 5):
                with self.subTest(bad=bad):
                    self.assertEqual(client.put("/desktop/spotlight", json={"folder": bad}).status_code, 400)
            r = client.put("/desktop/spotlight", json={"folder": " I:\\Mission Spotlight\\ "})
            self.assertEqual((r.status_code, r.json()["folder"]), (200, "I:\\Mission Spotlight"))
            self.assertEqual(json.loads((folder / "mission_spotlight.json").read_text(encoding="utf-8")),
                             {"folder": "I:\\Mission Spotlight"})
            data = client.get("/desktop/profiles").json()
            self.assertEqual(data["mission_spotlight_folder"], "I:\\Mission Spotlight")
            today = mission_spotlight.current()
            expected = f"I:\\Mission Spotlight\\{today['subfolder']}\\{today['file_prefix']}*"
            self.assertEqual(data["profiles"][0]["resolved_path"], expected)
            with mock.patch("app.display_agent.call", mock.AsyncMock(return_value={"ok": True})) as call:
                r = client.post("/desktop/spot/open")
            self.assertEqual(r.status_code, 200, r.text)
            payload = call.call_args.args[3]
            self.assertEqual(payload["path"], expected)
            self.assertEqual(set(payload) - {"stamp"}, AGENT_KEYS, "the agent gets what it got before")

    def test_old_keys_give_their_folder_at_start_and_keep_working(self):
        with self.assertLogs("mixer.mission_spotlight", "INFO") as logs, \
                app_client(OLD_SPOTLIGHT, env=ENV) as (client, folder):
            before = (folder / "config.yaml").read_text(encoding="utf-8")
            data = client.get("/desktop/profiles").json()
            self.assertEqual(data["mission_spotlight_folder"], "I:\\Mission Spotlight", "the first key's folder")
            output = "\n".join(logs.output)
            self.assertIn("'I:\\\\Mission Spotlight' of key(s) spot is now the setting", output)
            self.assertIn("spot2", output, "a key with another folder is named")
            today = mission_spotlight.current()
            for item in data["profiles"]:
                self.assertEqual(item["resolved_path"],
                                 f"I:\\Mission Spotlight\\{today['subfolder']}\\{today['file_prefix']}*")
            # Edited with the new dialog: kind and old folder stay (lossless)
            r = client.put("/desktop/profiles/spot", json={**BASE, "title": "Spotlight", "type": "spotlight"})
            self.assertEqual(r.status_code, 200, r.text)
            item = listed(client, "spot")
            self.assertEqual((item["kind"], item["path"], item["title"]), ("audio", "I:\\Mission Spotlight\\", "Spotlight"))
            after = (folder / "config.yaml").read_text(encoding="utf-8")
            self.assertEqual(after, before.replace("title: Mission Spotlight", 'title: "Spotlight"'))
            with mock.patch("app.display_agent.call", mock.AsyncMock(return_value={"ok": True})) as call:
                r = client.post("/desktop/spot/audio/play")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertTrue(call.call_args.args[3]["path"].startswith("I:\\Mission Spotlight\\" + today["subfolder"]))

    def test_migration_keeps_a_set_folder(self):
        settings_profiles = {"spot": DesktopProfileConfig(title="S", kind="file", path="K:\\Alt", mission_spotlight=True)}
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as name:
            path = Path(name) / "mission_spotlight.json"
            path.write_text('{"folder": "I:\\\\Neu"}', encoding="utf-8")
            settings = mission_spotlight.SpotlightSettings(path)
            with self.assertLogs("mixer.mission_spotlight", "WARNING"):
                self.assertIsNone(settings.migrate(settings_profiles))
            self.assertEqual(settings.folder, "I:\\Neu")
            self.assertEqual(mission_spotlight.SpotlightSettings(Path(name) / "none.json").migrate({}), None)


if __name__ == "__main__":
    unittest.main()
