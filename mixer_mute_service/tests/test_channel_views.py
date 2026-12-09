"""Views of the Channels section (app/channel_views.py): stored on the
service, "Alle" built in, create / rename / set channels / order / delete,
unknown channels refused, a damaged file read leniently. Nothing of it may
reach the mixer: MixerClient.send is watched and must stay unused."""

import asyncio
import json
import unittest
from pathlib import Path
from unittest import mock

from app.channel_views import ChannelViewStore
from app.mixer_client import MixerClient
from tests.helpers import app_client, temp_dir

VALID = set(range(1, 9))


def run(coro):
    return asyncio.run(coro)


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.path = temp_dir("channel_views_") / "channel_views.json"

    def test_all_is_built_in_and_views_keep_their_order(self):
        store = ChannelViewStore(self.path)
        band = run(store.create("  Band ", [3, 4, 3, 7], VALID))
        talk = run(store.create("Predigt", [1], VALID))
        self.assertEqual(band["name"], "Band")
        self.assertEqual(band["channels"], [3, 4, 7])                     # double 3 dropped, order kept
        views = run(store.listing(VALID))
        self.assertEqual([v["id"] for v in views], ["all", band["id"], talk["id"]])
        self.assertEqual((views[0]["name"], views[0]["builtin"], views[0]["channels"]), ("Alle", True, sorted(VALID)))
        run(store.reorder([talk["id"], band["id"]]))
        self.assertEqual([v["name"] for v in run(store.listing(VALID))], ["Alle", "Predigt", "Band"])
        # Saved on disk, read back the same.
        again = ChannelViewStore(self.path)
        self.assertEqual(run(again.listing(VALID)), run(store.listing(VALID)))

    def test_rename_set_channels_delete(self):
        store = ChannelViewStore(self.path)
        view = run(store.create("Band", [], VALID))
        self.assertEqual(run(store.update(view["id"], VALID, name="Lobpreis"))["name"], "Lobpreis")
        self.assertEqual(run(store.update(view["id"], VALID, channels=[8, 2, 5]))["channels"], [8, 2, 5])
        run(store.delete(view["id"]))
        self.assertEqual([v["id"] for v in run(store.listing(VALID))], ["all"])

    def test_refusals(self):
        store = ChannelViewStore(self.path)
        view = run(store.create("Band", [1], VALID))
        cases = [
            (lambda: store.create("alle", [1], VALID), 409),                 # the built-in name
            (lambda: store.create("band", [1], VALID), 409),                 # names are unique, any case
            (lambda: store.create("", [1], VALID), 400),
            (lambda: store.create("x" * 41, [1], VALID), 400),
            (lambda: store.create("Neu", [1, 99], VALID), 400),              # unknown channel
            (lambda: store.create("Neu", [True], VALID), 400),
            (lambda: store.create("Neu", "1,2", VALID), 400),
            (lambda: store.update("all", VALID, name="X"), 409),
            (lambda: store.update("nope", VALID, name="X"), 404),
            (lambda: store.update(view["id"], VALID), 400),                  # nothing to change
            (lambda: store.update(view["id"], VALID, channels=[0]), 400),
            (lambda: store.delete("all"), 409),
            (lambda: store.delete("nope"), 404),
            (lambda: store.reorder(["nope"]), 400),
            (lambda: store.reorder([view["id"], view["id"]]), 400),
        ]
        for make, status in cases:
            with self.assertRaises(Exception) as caught:
                run(make())
            self.assertEqual(getattr(caught.exception, "status", None), status, caught.exception)
        self.assertEqual(run(store.listing(VALID))[1]["channels"], [1])       # nothing changed

    def test_damaged_file_and_channels_the_configuration_no_longer_has(self):
        self.path.write_text(json.dumps({"version": 1, "views": [
            {"id": "v1", "name": "Band", "channels": [2, 2, 12, "x", -1, True]},
            {"id": "v1", "name": "Doppelt", "channels": []},               # same id
            {"id": "v2", "name": "band", "channels": []},                  # same name
            {"id": "all", "name": "Alle2", "channels": []},                # the built-in id
            {"id": "v3", "name": "", "channels": []},
            "kaputt",
            {"id": "v4", "name": "Predigt"},
        ]}), encoding="utf-8")
        store = ChannelViewStore(self.path)
        views = run(store.listing(VALID))
        self.assertEqual([(v["id"], v["name"]) for v in views], [("all", "Alle"), ("v1", "Band"), ("v4", "Predigt")])
        self.assertEqual(views[1]["channels"], [2])                       # 12 is not configured now ...
        run(store.update("v4", VALID, name="Predigt 2"))
        on_disk = json.loads(self.path.read_text(encoding="utf-8"))
        self.assertEqual(on_disk["views"][0]["channels"], [2, 12])         # ... but kept for later
        self.assertEqual(on_disk["version"], 1)
        # Not JSON at all: only "Alle", the service still starts, the broken file is kept aside.
        self.path.write_text("{", encoding="utf-8")
        self.assertEqual([v["id"] for v in run(ChannelViewStore(self.path).listing(VALID))], ["all"])
        self.assertTrue(self.path.with_name(self.path.name + ".corrupt").exists())


class RevisionAndHiddenChannelTests(unittest.TestCase):
    def setUp(self):
        self.path = temp_dir("channel_views_") / "channel_views.json"

    def test_an_edit_from_an_older_revision_is_refused(self):
        store = ChannelViewStore(self.path)
        view = run(store.create("Band", [1], VALID))
        seen = store.revision                                   # device A and B both loaded this
        run(store.update(view["id"], VALID, channels=[2], revision=seen))           # A saves
        for late in (lambda: store.update(view["id"], VALID, channels=[3], revision=seen),
                     lambda: store.delete(view["id"], revision=seen),
                     lambda: store.reorder([view["id"]], revision=seen)):
            with self.assertRaises(Exception) as caught:                            # B is told to reload
                run(late())
            self.assertEqual(caught.exception.status, 409)
        self.assertEqual(run(store.listing(VALID))[1]["channels"], [2])
        run(store.update(view["id"], VALID, channels=[3], revision=store.revision))  # after reloading
        self.assertEqual(ChannelViewStore(self.path).revision, store.revision)      # kept on disk

    def test_setting_channels_keeps_those_the_configuration_lacks_now(self):
        self.path.write_text(json.dumps({"version": 1, "views": [{"id": "v1", "name": "Band", "channels": [2, 12, 3]}]}),
                             encoding="utf-8")
        store = ChannelViewStore(self.path)
        self.assertEqual(run(store.listing(VALID))[1]["channels"], [2, 3])
        run(store.update("v1", VALID, channels=[4, 2]))
        self.assertEqual(run(store.listing(VALID))[1]["channels"], [4, 2])
        self.assertEqual(json.loads(self.path.read_text(encoding="utf-8"))["views"][0]["channels"], [4, 2, 12])
        self.assertEqual(run(store.listing(VALID | {12}))[1]["channels"], [4, 2, 12])   # back with the bus


class ApiTests(unittest.TestCase):
    def test_api_round_trip_sends_nothing_to_the_mixer(self):
        with mock.patch.object(MixerClient, "send") as send, app_client() as (client, folder):
            r = client.get("/channel-views")
            self.assertEqual(r.status_code, 200)
            self.assertEqual([v["id"] for v in r.json()["views"]], ["all"])
            r = client.post("/channel-views", json={"name": "Band", "channels": [3, 1]})
            self.assertEqual(r.status_code, 200, r.text)
            band = r.json()["view"]["id"]
            talk = client.post("/channel-views", json={"name": "Predigt", "channels": []}).json()["view"]["id"]
            self.assertEqual(client.put(f"/channel-views/{band}", json={"channels": [5, 6, 7]}).json()["view"]["channels"],
                             [5, 6, 7])
            self.assertEqual(client.put(f"/channel-views/{band}", json={"name": "Lobpreis"}).json()["view"]["name"],
                             "Lobpreis")
            stale = client.get("/channel-views").json()["revision"] - 1
            r = client.put(f"/channel-views/{band}", json={"name": "Alt", "revision": stale})
            self.assertEqual(r.status_code, 409)
            self.assertIn("reload", r.json()["reason"])
            self.assertEqual(client.delete(f"/channel-views/{band}?revision={stale}").status_code, 409)
            r = client.post("/channel-views/order", json={"ids": ["all", talk, band]})
            self.assertEqual([v["name"] for v in r.json()["views"]], ["Alle", "Predigt", "Lobpreis"])
            self.assertEqual(client.post("/channel-views", json={"name": "X", "channels": [99]}).status_code, 400)
            self.assertIn("99", client.post("/channel-views", json={"name": "X", "channels": [99]}).json()["reason"])
            self.assertEqual(client.post("/channel-views", json={"name": "Alle"}).status_code, 409)
            self.assertEqual(client.delete("/channel-views/all").status_code, 409)
            self.assertEqual(client.put("/channel-views/nope", json={"name": "Y"}).status_code, 404)
            self.assertEqual(client.delete(f"/channel-views/{talk}").status_code, 200)
            self.assertEqual([v["name"] for v in client.get("/channel-views").json()["views"]], ["Alle", "Lobpreis"])
            stored = json.loads((Path(folder) / "channel_views.json").read_text(encoding="utf-8"))
            self.assertEqual([v["name"] for v in stored["views"]], ["Lobpreis"])
            send.assert_not_called()


if __name__ == "__main__":
    unittest.main()
