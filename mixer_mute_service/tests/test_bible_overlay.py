"""Our own Bible overlay (app/bible/service.py, app/api/bible.py,
app/bible/obs_setup.py, static/overlay/bible.html).

Verifies: without a translation the "Bibel Cam N" keys keep working with
BibleShow and the Bibel section says so; with one, the keys show / hide our
browser source "Bibel (Mixer)" (refused while no passage is chosen or the
source is not set up yet), a program step sets it shown; the preview changes
nothing live; paging, clearing and the long-poll of the overlay page; "OBS
einrichten" first only says what it would do, then creates the source hidden
in Cam 1 and Cam 2 (and repairs its address); translations are imported and
removed over the API; the settings are checked; stored keys move to "@bibel"
(catalog v13); the overlay page is served.

OBS and the projector are faked; nothing leaves the process.
"""

import asyncio
import json
import tempfile
import time
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, patch

from tests.bible_fixture import translation
from tests.helpers import app_client

from app.bible import service as bible_service
from app.bible.service import BibleService, LEGACY_SOURCE, MIXER_SOURCE
from app.companion_buttons import COMPANION_BUTTONS, COMPANION_BUTTONS_BY_ID, DEFAULT_CATEGORIES, CompanionButtonStore
from app.native_controls import NativeControlError

HINT = "Keine Übersetzung installiert – BibleShow wird verwendet"
VPL = "JHN 3:16 Also hat Gott die Welt geliebt.\nJHN 3:17 Denn Gott hat seinen Sohn nicht gesandt.\n"


class FakeObs:
    """OBS as far as the Bible keys, the live colours and the setup use it."""

    def __init__(self):
        self.program, self.preview = "Cam 2", "Cam 1"
        # Scenes in OBS's list order (top first); BibleShow only in the camera scenes.
        self.items = {scene: [{"sceneItemId": 7, "sourceName": LEGACY_SOURCE, "sceneItemEnabled": False}]
                      for scene in ("Cam 1", "Cam 2")}
        self.items["PC2"] = []
        self.inputs = {LEGACY_SOURCE: {"kind": "window_capture", "settings": {}}}
        self.refuse = set()
        self.down = False
        self.log = []

    def item(self, scene, source):
        return next((i for i in self.items.get(scene, []) if i["sourceName"] == source), None)

    def shown(self, scene, source):
        item = self.item(scene, source)
        return None if item is None else item["sceneItemEnabled"]

    def handle(self, request_type, data):
        data = data or {}
        self.log.append((request_type, data))
        if request_type in self.refuse:
            return None
        scene = data.get("sceneName")
        if request_type == "GetSceneList":
            names = list(self.items)
            return {"currentProgramSceneName": self.program,
                    "scenes": [{"sceneName": name, "sceneIndex": len(names) - 1 - i} for i, name in enumerate(names)]}
        if request_type == "GetSceneItemList":
            return {"sceneItems": deepcopy(self.items[scene])} if scene in self.items else None
        if request_type == "SetSceneItemEnabled":
            item = next((i for i in self.items.get(scene, []) if i["sceneItemId"] == data["sceneItemId"]), None)
            if item is None:
                return None
            item["sceneItemEnabled"] = data["sceneItemEnabled"]
            return {}
        if request_type == "GetCurrentProgramScene":
            return {"currentProgramSceneName": self.program}
        if request_type == "SetCurrentProgramScene":
            self.program = scene
            return {}
        if request_type == "GetCurrentPreviewScene":
            return {"currentPreviewSceneName": self.preview}
        if request_type == "SetCurrentPreviewScene":
            self.preview = scene
            return {}
        if request_type == "GetStudioModeEnabled":
            return {"studioModeEnabled": True}
        if request_type == "GetCurrentSceneTransition":
            return {"transitionName": "Fade", "transitionDuration": 300}
        if request_type == "GetInputList":
            return {"inputs": [{"inputName": n, "inputKind": i["kind"]} for n, i in self.inputs.items()
                               if data.get("inputKind") in (None, i["kind"])]}
        if request_type == "GetInputSettings":
            entry = self.inputs.get(data["inputName"])
            return None if entry is None else {"inputKind": entry["kind"], "inputSettings": dict(entry["settings"])}
        if request_type == "SetInputSettings":
            self.inputs[data["inputName"]]["settings"].update(data["inputSettings"])
            return {}
        if request_type in ("CreateInput", "CreateSceneItem"):
            name = data.get("inputName") or data.get("sourceName")
            if scene not in self.items or (request_type == "CreateInput") == (name in self.inputs):
                return None
            if request_type == "CreateInput":
                self.inputs[name] = {"kind": data["inputKind"], "settings": dict(data["inputSettings"])}
            item = {"sceneItemId": 20 + len(self.log), "sourceName": name, "sceneItemEnabled": data["sceneItemEnabled"]}
            self.items[scene].append(item)
            return {"sceneItemId": item["sceneItemId"]}
        raise AssertionError(f"unexpected OBS request {request_type}")

    def request(self, host, port, request_type, data=None):
        if self.down:
            raise NativeControlError("OBS not reachable")
        answer = self.handle(request_type, data)
        if answer is None:
            raise NativeControlError(f"OBS request {request_type} failed")
        return answer

    def batch(self, host, port, requests):
        if self.down:
            raise NativeControlError("OBS not reachable")
        return [self.handle(request_type, data) for request_type, data in requests]

    def sent(self, request_type):
        return [data for kind, data in self.log if kind == request_type]


class App:
    def __init__(self, test):
        self.test = test
        self.obs = FakeObs()

    def __enter__(self):
        self.ctx = app_client()
        self.client, self.folder = self.ctx.__enter__()
        self.state = self.client.app.state
        self.beamer = AsyncMock()
        self.patches = [patch("app.native_controls._obs_request", self.obs.request),
                        patch("app.native_controls._obs_batch", self.obs.batch),
                        patch.object(self.state.native_controls, "_set_beamer_mode", self.beamer)]
        for p in self.patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in reversed(self.patches):
            p.stop()
        return self.ctx.__exit__(*exc)

    def install(self):
        self.state.bible.library.save(translation())

    def press(self, button_id="native-obs-bible-live"):
        return self.client.post(f"/companion/buttons/{button_id}/press")

    def get(self, path, **params):
        return self.client.get(path, params=params)

    def post(self, path, body=None):
        return self.client.post(path, json=body if body is not None else {})

    def apply_obs(self, plan=None):
        """Confirm the plan just checked, as the operator on the service PC."""
        plan = plan or self.get("/bible/obs-setup").json()["id"]
        with patch("app.api.bible._from_this_pc", return_value=True):
            return self.post("/bible/obs-setup", {"plan": plan})

    def setup_obs(self):
        r = self.apply_obs()
        self.test.assertEqual(r.status_code, 200, r.text)


class FallbackTests(unittest.TestCase):
    def test_without_a_translation_the_keys_show_bibleshow(self):
        with App(self) as a:
            status = a.get("/bible/status").json()
            self.assertEqual((status["hint"], status["overlay_mode"], status["overlay_source"]),
                             (HINT, "bibleshow", LEGACY_SOURCE))
            r = a.press()
            self.assertEqual(r.status_code, 200, r.text)
            # Shown in the scene on air (Cam 2) and every other scene that has it; no cut.
            self.assertEqual((a.obs.shown("Cam 2", LEGACY_SOURCE), a.obs.shown("Cam 1", LEGACY_SOURCE),
                              a.obs.program, a.obs.preview), (True, True, "Cam 2", "Cam 1"))
            self.assertEqual(a.obs.sent("SetCurrentProgramScene") + a.obs.sent("SetCurrentPreviewScene"), [])
            a.beamer.assert_awaited_once_with(True)   # the projector hides while the text shows
            overlays = a.get("/obs/status").json()["overlays"]
            self.assertEqual(overlays, [{"scene": "@live", "source": "@bibel", "obs_source": LEGACY_SOURCE, "shown": True,
                                         "live_scene": "Cam 2"}])
            self.assertEqual(a.press().json()["shown"], False)
            self.assertEqual((a.obs.shown("Cam 2", LEGACY_SOURCE), a.obs.shown("Cam 1", LEGACY_SOURCE)), (False, False))
            # The old Companion IDs run the one key (aliases)
            self.assertEqual(a.press("native-obs-bible-cam1").json()["shown"], True)
            self.assertEqual(a.press("native-obs-bible-cam2").json()["shown"], False)
            r = a.get("/bible/lookup", ref="Joh 3,16")
            self.assertEqual(r.status_code, 400)
            self.assertIn("Keine Übersetzung installiert", r.json()["reason"])


class OverlayKeyTests(unittest.TestCase):
    def test_keys_switch_our_overlay_once_a_translation_is_there(self):
        with App(self) as a:
            a.install()
            status = a.get("/bible/status").json()
            self.assertEqual((status["hint"], status["overlay_source"], status["translation"]["id"]),
                             (None, MIXER_SOURCE, "test"))
            # Not set up in OBS yet: says where to do it, nothing changes
            a.post("/bible/show", {"ref": "Joh 3,16"})
            r = a.press()
            self.assertEqual(r.status_code, 503)
            self.assertIn("„Cam 2“ hat keine Quelle „Bibel (Mixer)“ (Bibel → OBS einrichten)", r.json()["reason"])
            self.assertEqual((a.obs.program, a.obs.sent("SetSceneItemEnabled")), ("Cam 2", []))
            a.beamer.assert_not_awaited()
            a.setup_obs()
            # No passage: refused, so the stream never shows an empty band
            a.post("/bible/clear")
            r = a.press()
            self.assertEqual(r.status_code, 409)
            self.assertIn("Erst eine Bibelstelle wählen", r.json()["reason"])
            self.assertEqual(a.obs.sent("SetSceneItemEnabled"), [])
            a.post("/bible/show", {"ref": "Joh 3,16-18"})
            self.assertEqual(a.press().json()["shown"], True)
            # In the scene on air first, then in every other scene: it stays through a cut
            sets = a.obs.sent("SetSceneItemEnabled")
            self.assertEqual([d["sceneName"] for d in sets], ["Cam 2", "Cam 1", "PC2"])
            self.assertEqual((a.obs.shown("PC2", MIXER_SOURCE), a.obs.shown("Cam 2", LEGACY_SOURCE)), (True, False))
            self.assertEqual(a.obs.program, "Cam 2", "never a cut")
            overlays = a.get("/obs/status").json()["overlays"]
            self.assertEqual(overlays[0], {"scene": "@live", "source": "@bibel", "obs_source": MIXER_SOURCE, "shown": True,
                                           "live_scene": "Cam 2"})
            a.obs.program = "PC2"   # cut elsewhere (Cam keys, OBS by hand): still on air
            a.state.obs_status.invalidate()
            self.assertEqual(a.get("/obs/status").json()["overlays"][0]["shown"], True)
            self.assertEqual(a.press().json()["shown"], False)
            self.assertFalse(any(a.obs.shown(scene, MIXER_SOURCE) for scene in ("Cam 1", "Cam 2", "PC2")))
            self.assertEqual([call.args for call in a.beamer.await_args_list], [(True,), (False,)])
            # Clearing takes the text off the stream too (the projector comes back)
            self.assertTrue(a.press().json()["shown"])
            a.post("/bible/clear")
            self.assertFalse(any(a.obs.shown(scene, MIXER_SOURCE) for scene in ("Cam 1", "Cam 2", "PC2")))
            self.assertEqual(a.beamer.await_args_list[-1].args, (False,))
            # Hiding works without a passage too (shown in OBS by hand)
            a.obs.item("PC2", MIXER_SOURCE)["sceneItemEnabled"] = True   # PC2 is on air
            r = a.press()
            self.assertEqual(r.json().get("shown"), False, r.text)
            self.assertFalse(a.obs.shown("PC2", MIXER_SOURCE))

    def test_obs_refusing_the_scene_on_air_leaves_the_projector(self):
        with App(self) as a:
            a.install()
            a.setup_obs()
            a.post("/bible/show", {"ref": "Joh 3,16"})
            a.obs.refuse.add("SetSceneItemEnabled")
            r = a.press()
            self.assertEqual(r.status_code, 503, r.text)
            self.assertIn("OBS rejected", r.json()["reason"])
            a.beamer.assert_not_awaited()   # never dark without the text on the stream
            self.assertFalse(a.get("/bible/live").json()["on_air"])
            a.obs.refuse.clear()
            self.assertTrue(a.press().json()["shown"])
            self.assertEqual([call.args for call in a.beamer.await_args_list], [(True,)])

    def test_bibleshow_can_be_chosen_with_a_translation(self):
        with App(self) as a:
            a.install()
            self.assertEqual(a.client.put("/bible/settings", json={"overlay": "bibleshow"}).json()["overlay_source"],
                             LEGACY_SOURCE)
            a.press()
            self.assertTrue(a.obs.shown("Cam 2", LEGACY_SOURCE))
            a.press()
            a.obs.program = "PC2"   # BibleShow only sits in the camera scenes
            r = a.press()
            self.assertEqual(r.status_code, 503)
            self.assertIn("„PC2“ hat keine Quelle „BibleShow“", r.json()["reason"])

    def test_set_shows_or_hides_without_toggling(self):
        with App(self) as a:
            a.install()
            a.setup_obs()
            a.post("/bible/show", {"ref": "Röm 8,28"})
            controls = a.state.native_controls
            action = {**COMPANION_BUTTONS_BY_ID["native-obs-bible-live"]["native_action"], "set": True}
            for _ in range(2):
                self.assertTrue(asyncio.run(controls.press(action))["shown"])
            self.assertEqual(len(a.obs.sent("SetSceneItemEnabled")), 3, "already shown: not sent again")
            self.assertFalse(asyncio.run(controls.press({**action, "set": False}))["shown"])


class LiveTests(unittest.TestCase):
    def test_preview_show_page_clear(self):
        with App(self) as a:
            a.install()
            before = a.get("/bible/live").json()
            preview = a.get("/bible/lookup", ref="ps 23").json()
            self.assertEqual((preview["references"], len(preview["pages"]), preview["translation"]), (["Psalm 23"], 4, "TEST"))
            self.assertEqual(a.get("/bible/live").json()["version"], before["version"], "a preview is not live")
            r = a.get("/bible/lookup", ref="Joh 22,1")
            self.assertEqual((r.status_code, r.json()["reason"]), (400, "Johannes hat 21 Kapitel"))
            self.assertEqual(a.get("/bible/lookup", ref="Jo 3").status_code, 400)

            live = a.post("/bible/show", {"ref": "ps 23"}).json()
            self.assertEqual((live["value"], live["page"], live["pages"], live["current"]["label"]), ("ps 23", 0, 4, "Psalm 23,1–2"))
            self.assertEqual(live["next"]["label"], "Psalm 23,3–4")
            self.assertGreater(live["version"], before["version"])
            self.assertEqual(a.post("/bible/page", {"delta": 1}).json()["current"]["label"], "Psalm 23,3–4")
            self.assertEqual(a.post("/bible/page", {"index": 3}).json()["page"], 3)
            r = a.post("/bible/page", {"delta": 1})
            self.assertEqual((r.status_code, r.json()["reason"]), (409, "Letzte Seite"))
            self.assertEqual(a.post("/bible/page", {"index": 0}).json()["page"], 0)
            self.assertEqual(a.post("/bible/page", {"delta": -1}).json()["reason"], "Erste Seite")
            for body in ({"delta": "1"}, {"delta": True}, {"index": 1.5}):
                self.assertEqual(a.post("/bible/page", body).status_code, 400)
            self.assertEqual(a.post("/bible/show", {"ref": "  "}).status_code, 400)
            r = a.post("/bible/show", {"ref": "Xyz 1"})
            self.assertEqual(r.status_code, 400)
            self.assertEqual(a.get("/bible/live").json()["value"], "ps 23", "a wrong reference leaves the live one")

            cleared = a.post("/bible/clear").json()
            self.assertEqual((cleared["current"], cleared["pages"]), (None, 0))
            self.assertTrue(bible_service.overlay_empty())
            self.assertEqual(a.post("/bible/page", {"delta": 1}).json()["reason"], "Keine Bibelstelle aktiv")

    def test_live_answers_at_once_for_an_old_version(self):
        with App(self) as a:
            a.install()
            version = a.post("/bible/show", {"ref": "Joh 3,16"}).json()["version"]
            started = time.monotonic()
            answer = a.get("/bible/live", after=version - 1).json()
            self.assertLess(time.monotonic() - started, 2.0)
            self.assertEqual(answer["current"]["label"], "Johannes 3,16")
            started = time.monotonic()
            self.assertEqual(a.get("/bible/live", after=version + 50).json()["version"], version)  # from before a restart
            self.assertLess(time.monotonic() - started, 2.0)

    def test_long_poll_wakes_on_a_change(self):
        with tempfile.TemporaryDirectory() as name:
            service = BibleService(Path(name))
            service.library.save(translation())

            async def run():
                version = service.version
                waiter = asyncio.ensure_future(service.wait(version, timeout=5))
                await asyncio.sleep(0.05)
                self.assertFalse(waiter.done())
                started = time.monotonic()
                await service.show("Joh 3,16")
                answer = await waiter
                self.assertLess(time.monotonic() - started, 1.0)
                self.assertEqual(answer["current"]["label"], "Johannes 3,16")
                quiet = await service.wait(answer["version"], timeout=0.05)   # nothing new: after the timeout
                self.assertEqual(quiet["version"], answer["version"])
            asyncio.run(run())

    def test_settings(self):
        with App(self) as a:
            a.install()
            for body, reason in [({"layout": "huge"}, "layout"), ({"numbers": "ja"}, "numbers"),
                                 ({"overlay": "x"}, "overlay"), ({"translation": "nope"}, "nicht installiert")]:
                with self.subTest(body=body):
                    r = a.client.put("/bible/settings", json=body)
                    self.assertEqual(r.status_code, 400)
                    self.assertIn(reason, r.json()["reason"])
            a.post("/bible/show", {"ref": "Ps 23"})
            self.assertEqual(a.get("/bible/live").json()["pages"], 4)
            settings = a.client.put("/bible/settings", json={"layout": "full", "numbers": False}).json()["settings"]
            self.assertEqual((settings["layout"], settings["numbers"]), ("full", False))
            live = a.get("/bible/live").json()
            self.assertEqual((live["pages"], live["layout"], live["numbers"]), (2, "full", False), "paged anew")
            stored = json.loads((a.folder / "bible_settings.json").read_text(encoding="utf-8"))
            self.assertEqual((stored["layout"], stored["numbers"]), ("full", False))


class PickerDataTests(unittest.TestCase):
    def test_books_of_the_translation_with_genre_and_verse_counts(self):
        with App(self) as a:
            r = a.get("/bible/books")
            self.assertEqual(r.status_code, 404)
            self.assertIn("Keine Übersetzung", r.json()["reason"])
            a.install()
            data = a.get("/bible/books").json()
            self.assertEqual(data["translation"], "test")
            # Only the books the translation has, in canon order
            self.assertEqual([b["code"] for b in data["books"]], ["GEN", "PSA", "JHN", "ROM", "1CO", "1JN", "JUD"])
            joh = data["books"][2]
            self.assertEqual((joh["name"], joh["short"], joh["genre"], joh["testament"], len(joh["verses"]), joh["verses"][2]),
                             ("Johannes", "Joh", "gospels", "nt", 21, 36))
            self.assertEqual((data["books"][0]["short"], data["books"][0]["testament"]), ("1Mo", "at"))
            self.assertEqual(len(data["genres"]), 10)
            # What the picker writes is a reference the panel takes
            self.assertEqual(a.get("/bible/lookup", ref="Johannes 3,16-18").json()["references"], ["Johannes 3,16–18"])


class ObsSetupTests(unittest.TestCase):
    def test_plan_first_then_apply(self):
        with App(self) as a:
            port = a.state.cfg.server.port
            url = f"http://127.0.0.1:{port}/overlay/bible.html"
            plan = a.get("/bible/obs-setup").json()
            # Every scene, not just the cameras: the text goes into whatever scene is on air
            self.assertEqual((plan["ready"], plan["url"], [(s["do"], s["scene"]) for s in plan["steps"]]),
                             (False, url, [("create", "Cam 1"), ("add", "Cam 2"), ("add", "PC2")]))
            self.assertIn("Cam 1", plan["steps"][0]["text"])
            self.assertFalse([k for k, _ in a.obs.log if k.startswith(("Create", "Set"))], "a plan changes nothing")
            done = a.apply_obs(plan["id"]).json()
            self.assertEqual([s["do"] for s in done["steps"]], ["create", "add", "add"])
            self.assertEqual(done["scenes"], ["Cam 1", "Cam 2", "PC2"])
            created = a.obs.inputs[MIXER_SOURCE]
            self.assertEqual((created["kind"], created["settings"]["url"], created["settings"]["width"],
                              created["settings"]["height"], created["settings"]["shutdown"]),
                             ("browser_source", url, 1920, 1080, False))
            self.assertEqual([a.obs.shown(scene, MIXER_SOURCE) for scene in ("Cam 1", "Cam 2", "PC2")], [False] * 3)
            # A scene added later in OBS is offered next time
            a.obs.items["Ende"] = []
            self.assertEqual([(s["do"], s["scene"]) for s in a.get("/bible/obs-setup").json()["steps"]], [("add", "Ende")])
            a.apply_obs()
            again = a.get("/bible/obs-setup").json()
            self.assertEqual((again["ready"], again["steps"]), (True, []))
            # Moved to another port: the address is repaired
            created["settings"]["url"] = "http://127.0.0.1:1/overlay/bible.html"
            self.assertEqual([s["do"] for s in a.get("/bible/obs-setup").json()["steps"]], ["settings"])
            a.apply_obs()
            self.assertEqual(created["settings"]["url"], url)

    def test_only_on_this_pc_and_only_the_confirmed_plan(self):
        with App(self) as a:
            plan = a.get("/bible/obs-setup").json()
            r = a.post("/bible/obs-setup", {"plan": plan["id"]})   # another PC
            self.assertEqual(r.status_code, 403)
            self.assertIn("Dienst-PC", r.json()["reason"])
            with patch("app.api.bible._from_this_pc", return_value=True):
                self.assertEqual(a.post("/bible/obs-setup").status_code, 400, "nothing confirmed")
            # OBS changed after the check (Cam 2 gone): nothing is done, the new plan comes back
            del a.obs.items["Cam 2"]
            r = a.apply_obs(plan["id"])
            self.assertEqual(r.status_code, 409)
            self.assertIn("geändert", r.json()["reason"])
            self.assertEqual([s["do"] for s in r.json()["plan"]["steps"]], ["create", "add"])
            self.assertFalse([k for k, _ in a.obs.log if k.startswith(("Create", "Set"))], "nothing done")
            self.assertEqual(a.apply_obs(r.json()["plan"]["id"]).status_code, 200)
            self.assertIn(MIXER_SOURCE, a.obs.inputs)

    def test_nested_scenes_never_show_the_text_twice(self):
        """A helper scene that only sits inside others is left out, and so is a
        scene that shows the text through a scene nested in it; a scene a key
        puts on air gets it even when nested."""
        with App(self) as a:
            nested = lambda name: {"sceneItemId": 90, "sourceName": name, "sceneItemEnabled": True,
                                   "sourceType": "OBS_SOURCE_TYPE_SCENE", "isGroup": False}
            a.obs.items = {"Cam 1 & Droidcam": [nested("Cam 1")], "Cam 1": [], "Klein": [nested("Preview Scene")],
                           "Preview Scene": [], "PC2": [{**nested("Gruppe"), "isGroup": True}]}
            steps = a.get("/bible/obs-setup").json()["steps"]
            self.assertEqual([(s["do"], s["scene"]) for s in steps], [
                ("create", "Cam 1"), ("add", "Klein"), ("add", "PC2"),
                ("skip", "Cam 1 & Droidcam"), ("skip", "Preview Scene")])
            self.assertIn("über „Cam 1“", steps[3]["text"])
            self.assertIn("nur in anderen Szenen", steps[4]["text"])
            a.setup_obs()
            plan = a.get("/bible/obs-setup").json()
            self.assertEqual((plan["ready"], [s["do"] for s in plan["steps"]]), (True, ["skip", "skip"]))
            self.assertIsNone(a.obs.shown("Preview Scene", MIXER_SOURCE))

    def test_refusals_and_missing_scenes(self):
        with App(self) as a:
            a.obs.items.clear()
            plan = a.get("/bible/obs-setup").json()
            self.assertEqual(([s["do"] for s in plan["steps"]], plan["ready"]), (["missing-scene"], True))
            a.obs.items["Cam 2"] = []
            plan = a.get("/bible/obs-setup").json()
            self.assertEqual([s["do"] for s in plan["steps"]], ["create"])
            a.obs.refuse.add("CreateInput")
            r = a.apply_obs(plan["id"])
            self.assertEqual(r.status_code, 502)
            self.assertIn("OBS hat abgelehnt", r.json()["reason"])
            a.obs.down = True
            self.assertEqual(a.get("/bible/obs-setup").status_code, 503)
            self.assertEqual(a.apply_obs("x").status_code, 503)


def _bundle(*translations) -> bytes:
    import io, zipfile
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for data in translations:
            archive.writestr(f"{data['id']}.json", json.dumps(data, ensure_ascii=False))
    return buffer.getvalue()


class BrokenTranslationTests(unittest.TestCase):
    def test_a_broken_file_does_not_count_and_the_keys_use_bibleshow(self):
        with App(self) as a:
            folder = a.state.bible.library.folder
            folder.mkdir(parents=True, exist_ok=True)
            (folder / "kaputt.json").write_text("{", encoding="utf-8")
            with self.assertLogs("mixer.bible", "WARNING") as logs:
                status = a.get("/bible/status").json()
                a.get("/bible/status")
            self.assertEqual((status["overlay_mode"], status["overlay_source"], status["hint"]),
                             ("bibleshow", LEGACY_SOURCE, HINT))
            self.assertEqual(sum("kaputt.json unusable" in line for line in logs.output), 1)   # once
            self.assertEqual(sum("use BibleShow" in line for line in logs.output), 1)
            self.assertEqual(a.press().status_code, 200)
            self.assertTrue(a.obs.shown("Cam 1", LEGACY_SOURCE))
            a.install()   # a good one next to it
            self.assertEqual(a.get("/bible/status").json()["overlay_mode"], "mixer")


class TranslationApiTests(unittest.TestCase):
    """Import and removal only from the service PC itself (Bible texts are
    licensed for it); choosing works from every device."""

    def upload(self, a, data, **query):
        return a.client.post("/bible/translations/import", params=query, content=data,
                             headers={"Content-Type": "application/octet-stream"})

    def test_import_choose_delete(self):
        with App(self) as a, patch("app.api.bible._from_this_pc", return_value=True):
            self.assertEqual(a.get("/bible/status").json()["manage"], True)
            r = self.upload(a, VPL.encode(), filename="joh.txt", id="mini", name="Mini", abbreviation="MINI", license="Test")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual((r.json()["translation"]["id"], r.json()["translation"]["books"]), ("mini", 1))
            status = a.get("/bible/status").json()
            # Nothing chosen: the only one is used
            self.assertEqual((status["settings"]["translation"], status["translation"]["id"], status["hint"]),
                             (None, "mini", None))
            self.assertEqual(a.get("/bible/lookup", ref="Joh 3,16").json()["pages"][0]["verses"][0]["text"],
                             "Also hat Gott die Welt geliebt.")
            self.assertEqual(self.upload(a, VPL.encode(), filename="joh.txt", id="../x").status_code, 400)
            self.assertEqual(self.upload(a, VPL.encode(), filename="joh.txt").status_code, 400)   # text needs an ID
            self.assertEqual(self.upload(a, b"%PDF", filename="joh.pdf", id="pdf").status_code, 400)
            self.assertEqual([t["id"] for t in a.get("/bible/translations").json()["translations"]], ["mini"])
            self.assertEqual(a.client.delete("/bible/translations/mini").status_code, 200)
            self.assertEqual(a.client.delete("/bible/translations/mini").status_code, 404)
            status = a.get("/bible/status").json()
            self.assertEqual((status["settings"]["translation"], status["hint"]), (None, HINT))

    def test_json_and_bundle_with_schlachter_2000_as_default(self):
        with App(self) as a, patch("app.api.bible._from_this_pc", return_value=True):
            before = a.get("/bible/live").json()["setup"]
            one = {**translation("elb1905"), "name": "Elberfelder 1905", "abbreviation": "ELB1905"}
            r = self.upload(a, json.dumps(one).encode(), filename="elb1905.json")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(a.get("/bible/status").json()["translation"]["id"], "elb1905")
            self.assertGreater(a.get("/bible/live").json()["setup"], before)   # other panels reload
            sch = {**translation("sch2000"), "name": "Schlachter 2000", "abbreviation": "SCH2000"}
            kjv = {**translation("kjv1769"), "name": "King James Version", "abbreviation": "KJV1769"}
            r = self.upload(a, _bundle(kjv, sch), filename="bibles-bundle.zip")
            self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(sorted(t["id"] for t in r.json()["translations"]), ["kjv1769", "sch2000"])
            status = a.get("/bible/status").json()
            self.assertEqual(status["translation"]["id"], "sch2000")   # the default while nothing is chosen
            self.assertEqual([t["abbreviation"] for t in status["translations"]], ["ELB1905", "KJV1769", "SCH2000"])
            # Chosen in the panel: that one, from any device
            with patch("app.api.bible._from_this_pc", return_value=False):
                r = a.client.put("/bible/settings", json={"translation": "kjv1769"})
                self.assertEqual(r.status_code, 200, r.text)
            self.assertEqual(a.get("/bible/status").json()["translation"]["id"], "kjv1769")
            lookup = a.get("/bible/lookup", ref="Ps 23,1").json()
            self.assertEqual(lookup["translation"], "KJV1769")
            # A broken file in the bundle installs nothing of it
            bad = {**translation("bad"), "books": {"XXX": [["a"]]}}
            r = self.upload(a, _bundle(bad), filename="b.zip")
            self.assertEqual(r.status_code, 400)
            self.assertIn("Unbekanntes Buch", r.json()["reason"])
            self.assertEqual(self.upload(a, b"{not json", filename="x.json").status_code, 400)
            mismatch = self.upload(a, json.dumps({**translation("a"), "id": "../a"}).encode(), filename="a.json")
            self.assertEqual(mismatch.status_code, 400)

    def test_only_on_the_service_pc(self):
        with App(self) as a:   # the test client is not 127.0.0.1
            status = a.get("/bible/status").json()
            self.assertEqual((status["manage"], status["folder"]), (False, None))
            r = self.upload(a, VPL.encode(), filename="joh.txt", id="mini")
            self.assertEqual(r.status_code, 403)
            self.assertIn("Dienst-PC", r.json()["reason"])
            a.install()
            self.assertEqual(a.client.delete("/bible/translations/test").status_code, 403)
            self.assertEqual([t["id"] for t in a.get("/bible/translations").json()["translations"]], ["test"])


class ServedTests(unittest.TestCase):
    def test_overlay_page(self):
        with App(self) as a:
            r = a.client.get("/overlay/bible.html")
            self.assertEqual(r.status_code, 200)
            self.assertIn("text/html", r.headers["content-type"])
            for needle in ("/bible/live", "?after=", "preview", "background: transparent"):
                self.assertIn(needle, r.text)


class CatalogV13Tests(unittest.TestCase):
    def test_a_v12_bible_key_becomes_the_live_key_with_label_and_category(self):
        old = {"id": "native-obs-bible-cam1", "label": "Lesung einblenden", "kind": "native", "category_id": "category-gd",
               "native_action": {"type": "obs-overlay-toggle", "scene": "Cam 1", "source": LEGACY_SOURCE,
                                 "hide_beamer_while_shown": True, "preview_after": "Cam 2"}}
        stored = {"categories": deepcopy(DEFAULT_CATEGORIES) + [{"id": "category-gd", "name": "GD", "visible": True}],
                  "buttons": [old], "native_catalog_version": 12}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "buttons.json"
            path.write_text(json.dumps(stored), encoding="utf-8")
            CompanionButtonStore(path, COMPANION_BUTTONS)
            migrated = json.loads(path.read_text(encoding="utf-8"))
        (key,) = [b for b in migrated["buttons"] if b["id"] == "native-obs-bible-live"]
        self.assertEqual((migrated["native_catalog_version"], key["native_action"]),
                         (14, COMPANION_BUTTONS_BY_ID["native-obs-bible-live"]["native_action"]))
        self.assertEqual((key["label"], key["category_id"]), ("Lesung einblenden", "category-gd"))


if __name__ == "__main__":
    unittest.main()
