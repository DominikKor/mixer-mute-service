"""The "Bibeltext live" key (catalog v14; Companion's "Bibel Cam1/Cam2
Beamer" before): it shows or hides the Bible text ("@bibel": our overlay,
or BibleShow while no translation is installed, see
tests/test_bible_overlay.py) in whatever OBS scene is on air, never cuts,
and the text follows every cut (it is switched in every scene that holds
it). The projector hides while it shows. Refused when the scene on air has
no such source. Its live state comes from GET /obs/status. The old IDs are
aliases, the stored keys migrate to the one key. OBS and the projector are
faked."""

import json
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.companion_buttons import (
    BUTTON_ALIASES, COMPANION_BUTTONS, COMPANION_BUTTONS_BY_ID, DEFAULT_CATEGORIES, NOT_IN_STEUERUNG_IDS, OVERLAY_SOURCES,
    CompanionButtonStore, resolve_alias,
)
from app import obs_status
from app.native_controls import NativeControlError, NativeControlService, obs_status_blocking

LIVE = "native-obs-bible-live"
OLD = ("native-obs-bible-cam1", "native-obs-bible-cam2")


class FakeObs:
    """Scenes Cam 1, Cam 2 (BibleShow in both), PC2 (none)."""

    def __init__(self, program="Cam 2"):
        self.program, self.preview = program, "Cam 1"
        self.bible = {"Cam 1": False, "Cam 2": False}
        self.scenes = ["Cam 1", "Cam 2", "PC2"]
        self.refuse = set()
        self.log = []

    def batch(self, host, port, requests):
        answers = []
        for request_type, data in requests:
            data = data or {}
            self.log.append((request_type, data.get("sceneName")))
            if request_type == "GetSceneList":
                answers.append({"scenes": [{"sceneName": n, "sceneIndex": i} for i, n in enumerate(reversed(self.scenes))]})
            elif request_type == "GetSceneItemList":
                scene = data["sceneName"]
                items = [{"sceneItemId": 1, "sourceName": scene.replace(" ", ""), "sceneItemEnabled": True}]
                if scene in self.bible:
                    items.append({"sceneItemId": 7, "sourceName": "BibleShow", "sceneItemEnabled": self.bible[scene]})
                answers.append({"sceneItems": items})
            elif request_type == "SetSceneItemEnabled":
                if data["sceneName"] in self.refuse:
                    answers.append(None)
                    continue
                self.bible[data["sceneName"]] = data["sceneItemEnabled"]
                answers.append({})
            elif request_type == "GetCurrentProgramScene":
                answers.append({"currentProgramSceneName": self.program})
            elif request_type == "GetStudioModeEnabled":
                answers.append({"studioModeEnabled": True})
            elif request_type == "GetCurrentPreviewScene":
                answers.append({"currentPreviewSceneName": self.preview})
            elif request_type == "GetCurrentSceneTransition":
                answers.append({"transitionName": "Fade", "transitionDuration": 400})
            else:
                raise AssertionError(request_type)
        return answers

    def sets(self):
        return [entry for entry in self.log if entry[0].startswith("Set")]


class LiveKeyTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.controls = NativeControlService(Path(folder.name) / "state.json")

    async def _press(self, obs, **extra):
        with patch("app.native_controls._obs_batch", side_effect=obs.batch), \
                patch.object(self.controls, "_toggle_beamer", new_callable=AsyncMock) as beamer:
            result = await self.controls.press({**COMPANION_BUTTONS_BY_ID[LIVE]["native_action"], **extra})
        return result, beamer.await_count

    async def test_shown_in_the_scene_on_air_and_hidden_again_never_a_cut(self):
        obs = FakeObs(program="Cam 2")
        await self.controls.set_beamer_state(False)
        shown, toggles = await self._press(obs)
        self.assertEqual((shown["shown"], shown["scene"]), (True, "Cam 2"))
        # The scene on air first, then the other one that has it: the text stays through a cut
        self.assertEqual(obs.sets(), [("SetSceneItemEnabled", "Cam 2"), ("SetSceneItemEnabled", "Cam 1")])
        self.assertEqual((obs.bible, obs.program, obs.preview), ({"Cam 1": True, "Cam 2": True}, "Cam 2", "Cam 1"))
        self.assertTrue(await self.controls.get_beamer_state(), "projector hidden while the text shows")
        obs.program = "Cam 1"   # cut to the other camera: the text is already there
        hidden, _ = await self._press(obs)
        self.assertFalse(hidden["shown"])
        self.assertEqual(obs.bible, {"Cam 1": False, "Cam 2": False})
        self.assertFalse(await self.controls.get_beamer_state(), "projector back with the text gone")
        self.assertNotIn("SetCurrentProgramScene", [kind for kind, _ in obs.log])

    async def test_refused_when_the_scene_on_air_has_no_source(self):
        obs = FakeObs(program="PC2")
        await self.controls.set_beamer_state(False)
        with self.assertRaises(NativeControlError) as caught:
            await self._press(obs)
        self.assertEqual(str(caught.exception), "„PC2“ hat keine Quelle „BibleShow“")
        self.assertEqual(obs.sets(), [])
        self.assertFalse(await self.controls.get_beamer_state(), "the projector is left alone")
        # Shown elsewhere (cut to PC2 since): the key hides it everywhere
        obs.bible["Cam 1"] = obs.bible["Cam 2"] = True
        result, _ = await self._press(obs)
        self.assertFalse(result["shown"])
        self.assertEqual(obs.bible, {"Cam 1": False, "Cam 2": False})
        # A step's "set": hide is always allowed, show is refused there too
        self.assertFalse((await self._press(obs, set=False))[0]["shown"])
        with self.assertRaises(NativeControlError):
            await self._press(obs, set=True)

    async def test_refused_without_a_passage_for_our_overlay(self):
        obs = FakeObs()
        with patch("app.bible.service.resolve_source", return_value="Bibel (Mixer)"), \
                patch("app.bible.service.overlay_empty", return_value=True):
            for scene in obs.bible:
                obs.bible[scene] = False
            obs.batch = _with_source(obs.batch, "Bibel (Mixer)")
            with self.assertRaises(NativeControlError) as caught:
                await self._press(obs)
        self.assertIn("Erst eine Bibelstelle wählen", str(caught.exception))
        self.assertEqual(obs.sets(), [])

    async def test_a_scene_obs_refuses_is_a_warning_the_scene_on_air_an_error(self):
        obs = FakeObs(program="Cam 2")
        await self.controls.set_beamer_state(False)
        obs.refuse.add("Cam 1")
        result, _ = await self._press(obs)
        self.assertEqual((result["shown"], result["warning"]), (True, "OBS rejected BibleShow in: Cam 1"))
        obs.refuse = {"Cam 2"}
        with self.assertRaises(NativeControlError):
            await self._press(obs)

    def test_status_reports_the_scene_on_air(self):
        obs = FakeObs(program="Cam 2")
        obs.bible["Cam 2"] = True
        with patch("app.native_controls._obs_batch", side_effect=obs.batch):
            status = obs_status._fetch()   # no translation installed: "@bibel" is BibleShow
            obs.program = "PC2"
            none = obs_status_blocking([("@live", "BibleShow")])
            missing = obs_status_blocking([("Titel", "BibleShow")])
        self.assertEqual(OVERLAY_SOURCES, [("@live", "@bibel")])
        self.assertEqual(status["overlays"], [
            {"scene": "@live", "source": "@bibel", "obs_source": "BibleShow", "shown": True, "live_scene": "Cam 2"}])
        self.assertEqual(none["overlays"], [{"scene": "@live", "source": "BibleShow", "shown": None, "live_scene": "PC2"}])
        self.assertEqual(missing["overlays"], [{"scene": "Titel", "source": "BibleShow", "shown": None}])


def _with_source(batch, source):
    """The fake's BibleShow items renamed to our overlay."""
    def renamed(host, port, requests):
        answers = batch(host, port, requests)
        for answer in answers:
            for item in (answer or {}).get("sceneItems", []):
                if item["sourceName"] == "BibleShow":
                    item["sourceName"] = source
        return answers
    return renamed


def _migrate(buttons, version=13, categories=None):
    stored = {"categories": categories or deepcopy(DEFAULT_CATEGORIES), "buttons": buttons,
              "native_catalog_version": version}
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "buttons.json"
        path.write_text(json.dumps(stored), encoding="utf-8")
        store = CompanionButtonStore(path, COMPANION_BUTTONS)
        return json.loads(path.read_text(encoding="utf-8")), store


def _old(number, **changes):
    other = "Cam 2" if number == 1 else "Cam 1"
    return {"id": f"native-obs-bible-cam{number}", "label": f"Bibel Cam{number} Beamer", "kind": "native",
            "category_id": "obs", "native_action": {"type": "obs-overlay-toggle", "scene": f"Cam {number}",
                                                    "source": "@bibel", "hide_beamer_while_shown": True,
                                                    "preview_after": other}, **changes}


class CatalogV14Tests(unittest.TestCase):
    def test_the_old_ids_are_aliases_of_the_one_key(self):
        self.assertEqual([resolve_alias(old) for old in OLD], [LIVE, LIVE])
        self.assertFalse(set(OLD) & set(COMPANION_BUTTONS_BY_ID))
        self.assertNotIn(LIVE, NOT_IN_STEUERUNG_IDS)
        self.assertFalse(set(BUTTON_ALIASES) & set(COMPANION_BUTTONS_BY_ID))
        action = COMPANION_BUTTONS_BY_ID[LIVE]["native_action"]
        self.assertEqual((action["type"], action["scene"], action["source"], "preview_after" in action),
                         ("obs-overlay-toggle", "@live", "@bibel", False))

    def test_both_old_keys_become_one_in_the_place_of_the_first(self):
        before = {"id": "native-obs-start", "label": "Start", "kind": "native", "category_id": "obs",
                  "native_action": COMPANION_BUTTONS_BY_ID["native-obs-start"]["native_action"]}
        migrated, _ = _migrate([before, _old(1), _old(2)])
        self.assertEqual(migrated["native_catalog_version"], 14)
        self.assertEqual([b["id"] for b in migrated["buttons"]], ["native-obs-start", LIVE])
        key = migrated["buttons"][1]
        self.assertEqual((key["label"], key["kind"], key["category_id"], key["native_action"]),
                         ("Bibeltext live", "native", "obs", COMPANION_BUTTONS_BY_ID[LIVE]["native_action"]))

    def test_a_v13_store_with_both_old_keys_twice(self):
        """Both old keys and a Companion key on the second: one key, and a
        second start (the stored v14 file read again) changes nothing."""
        own = {"id": "user-7", "label": "Bibel Cam2 Beamer", "category_id": "obs", "kind": "companion",
               "target_button_id": "native-obs-bible-cam2"}
        stored = {"categories": deepcopy(DEFAULT_CATEGORIES), "native_catalog_version": 13,
                  "buttons": [_old(1), _old(2), own]}
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "buttons.json"
            path.write_text(json.dumps(stored), encoding="utf-8")
            CompanionButtonStore(path, COMPANION_BUTTONS)
            first = json.loads(path.read_text(encoding="utf-8"))
            CompanionButtonStore(path, COMPANION_BUTTONS)
            second = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(first, second, "the migration runs once")
        self.assertEqual(first["native_catalog_version"], 14)
        ids = [b["id"] for b in first["buttons"]]
        self.assertEqual(ids.count(LIVE), 1)
        self.assertFalse(set(OLD) & set(ids))
        self.assertEqual(next(b for b in first["buttons"] if b["id"] == "user-7")["target_button_id"], LIVE)

    def test_renamed_and_moved_keys_stay_the_users_own(self):
        categories = deepcopy(DEFAULT_CATEGORIES) + [{"id": "category-gd", "name": "Gottesdienst", "visible": True}]
        own = {"id": "user-1", "label": "Bibel 2", "category_id": "obs", "kind": "companion",
               "target_button_id": "native-obs-bible-cam2"}
        migrated, store = _migrate([_old(1, label="Bibeltext anzeigen", category_id="category-gd"),
                                    _old(2, label="Bibel rechts"), own], categories=categories)
        buttons = migrated["buttons"]
        self.assertEqual([b["id"] for b in buttons][0], LIVE)
        self.assertEqual((buttons[0]["label"], buttons[0]["category_id"]), ("Bibeltext anzeigen", "category-gd"))
        # The renamed second key: an own key running the one key
        self.assertEqual((buttons[1]["kind"], buttons[1]["label"], buttons[1]["target_button_id"]),
                         ("companion", "Bibel rechts", LIVE))
        self.assertEqual(buttons[2], {**own, "target_button_id": LIVE})

    def test_deleted_keys_do_not_come_back_and_old_catalogs_get_the_key(self):
        migrated, _ = _migrate([])
        self.assertNotIn(LIVE, [b["id"] for b in migrated["buttons"]])
        migrated, _ = _migrate([], version=8)   # before the Bibel keys came (v9)
        self.assertIn(LIVE, [b["id"] for b in migrated["buttons"]])
        with tempfile.TemporaryDirectory() as folder:   # a fresh service
            path = Path(folder) / "buttons.json"
            CompanionButtonStore(path, COMPANION_BUTTONS)
            ids = [b["id"] for b in json.loads(path.read_text(encoding="utf-8"))["buttons"]]
        self.assertIn(LIVE, ids)
        self.assertFalse(set(OLD) & set(ids))


if __name__ == "__main__":
    unittest.main()
