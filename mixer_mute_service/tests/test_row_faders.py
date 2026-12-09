"""A program row with a mute group sets the group's stored fader values
("Use" in Mute Gruppen) before it unmutes the group, always (the former
per-row switch "Fader übernehmen" / group_faders is gone and ignored when
old rows, shortcuts or program files still carry it).

Mixer safety: the fader part goes through Controller.group_recall_faders,
which checks every channel first (fader, mute and solo observed on this
connection, no panic, a live link) and then sends each through
channel_recall_fader, the "Use" key's own path. One unsafe channel blocks
the whole fader part, nothing partial; the rest of the row still runs.
Only channels observed muted (the ones the row opens) are moved: an open
channel keeps its level, always-on channels and main L/R never move.

No real mixer: the controller gets the FakeLink of tests/helpers.py."""

import asyncio
import json
import logging
import os
import re
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app.config import Config
from app.controller import Controller
from app.groups import GroupStore
from app.protocol import build_mute_command, fader_value_to_hex
from app.state import StateStore
from tests.helpers import FakeLink, app_client, observe

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

PROGRAM_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "program.js"

ZERO = fader_value_to_hex(0.0)       # -inf: the Missionsbericht case
LOW = fader_value_to_hex(300.0)
UNITY = fader_value_to_hex(750.0)    # about 0 dB
HIGH = fader_value_to_hex(812.5)


def run(coro):
    return asyncio.run(coro)


class Preferences:
    """ChannelPreferences stand-in: the always-on channels."""

    def __init__(self, always_on=(), readable=True):
        self.always_on, self.readable = set(always_on), readable

    async def list_always_on(self):
        return set(self.always_on)


def controller(groups=None, max_channels=4, preferences=None, **safety):
    cfg = Config(
        mixer={"max_channels": max_channels},
        safety={"freshness_mode": "latest", "group_send_delay_ms": 0, **safety},
        groups={name: {"channels": chs} for name, chs in (groups or {"g": [1, 2]}).items()},
    )
    store = StateStore()
    gs = GroupStore(Path(tempfile.mkdtemp()) / "groups.json", cfg.valid_channels(),
                    groups or {"g": [1, 2]})
    link = FakeLink()
    return Controller(cfg, store, link, gs, preferences), store, link


class ControllerTests(unittest.TestCase):
    def test_sends_exactly_what_use_sends(self):
        async def go():
            ctrl, store, link = controller()
            use, use_store, use_link = controller()
            for s in (store, use_store):
                await observe(s, 1, True, ZERO, solo=False)
                await observe(s, 2, True, LOW, solo=True)
            result = await ctrl.group_recall_faders("g", {1: UNITY, 2: HIGH})
            await use.channel_recall_fader(1, UNITY)
            await use.channel_recall_fader(2, HIGH)
            return result, link.sent, use_link.sent, store

        result, sent, use_sent, store = run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["sent"], 2)
        self.assertEqual(sent, use_sent, "the same bytes as the Use key, in channel order")
        # Mute and solo go back as observed: the fader moves, nothing else.
        self.assertEqual(sent, [build_mute_command(1, True, UNITY, 4, solo=False),
                                build_mute_command(2, True, HIGH, 4, solo=True)])
        self.assertEqual(run(store.get_channel(1)).fader_hex, UNITY)

    def test_an_open_channel_keeps_its_level(self):
        """The technician raised channel 2 during the sermon: the next row
        with the same group must not pull it back to the stored value."""
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            await observe(store, 2, False, HIGH)
            return await ctrl.group_recall_faders("g", {1: UNITY, 2: LOW}), link.sent, store
        result, sent, store = run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["channels"], result["left_open"]), ([1], [2]))
        self.assertEqual(sent, [build_mute_command(1, True, UNITY, 4, solo=False)], "nothing for channel 2")
        self.assertEqual(run(store.get_channel(2)).fader_hex, HIGH)

    def test_opened_by_hand_meanwhile_is_left_alone(self):
        """Muted at the check, unmuted by hand before its turn: checked again
        under the command lock at sending, not moved."""
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            await observe(store, 2, True, ZERO)
            real = ctrl.channel_recall_fader

            async def recall(channel, fader_hex, **kw):
                if channel == 1:
                    await ctrl.channel_set(2, False)  # by hand, between the two
                return await real(channel, fader_hex, **kw)
            ctrl.channel_recall_fader = recall
            return await ctrl.group_recall_faders("g", {1: UNITY, 2: HIGH}), link.sent
        result, sent = run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["channels"], result["left_open"]), ([1], [2]))
        self.assertEqual(sent, [build_mute_command(2, False, ZERO, 4, solo=False),
                                build_mute_command(1, True, UNITY, 4, solo=False)])

    def test_always_on_channel_is_not_moved(self):
        async def go():
            ctrl, store, link = controller(preferences=Preferences(always_on={2}))
            await observe(store, 1, True, ZERO)
            await observe(store, 2, True, ZERO)  # even muted
            return await ctrl.group_recall_faders("g", {1: UNITY, 2: HIGH}), link.sent
        result, sent = run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["channels"], result["protected"]), ([1], [2]))
        self.assertEqual(sent, [build_mute_command(1, True, UNITY, 4, solo=False)])

    def test_main_lr_is_not_moved(self):
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            await observe(store, 2, True, ZERO)
            with patch("app.controller.main_output_channels", return_value={2}):
                return await ctrl.group_recall_faders("g", {1: UNITY, 2: HIGH}), link.sent
        result, sent = run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual((result["channels"], result["protected"]), ([1], [2]))
        self.assertEqual(sent, [build_mute_command(1, True, UNITY, 4, solo=False)])

    def test_unknown_always_on_channels_block(self):
        async def go():
            ctrl, store, link = controller(preferences=Preferences(readable=False))
            await observe(store, 1, True, ZERO)
            return await ctrl.group_recall_faders("g", {1: UNITY}), link.sent
        result, sent = run(go())
        self.assertFalse(result["ok"])
        self.assertIn("always-on channels unknown", result["reason"])
        self.assertEqual(sent, [])

    def test_one_unknown_channel_blocks_all(self):
        for name, state in (("mute unknown", (None, ZERO, False)),
                            ("solo unknown", (True, ZERO, None)),
                            ("fader unknown", (True, None, False))):
            with self.subTest(name):
                async def go():
                    ctrl, store, link = controller(allow_partial_groups=True)
                    await observe(store, 1, True, ZERO)
                    await observe(store, 2, *state[:2], solo=state[2])
                    return await ctrl.group_recall_faders("g", {1: UNITY, 2: UNITY}), link.sent
                result, sent = run(go())
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], "unsafe group operation")
                self.assertEqual([d["channel"] for d in result["details"]], [2])
                self.assertEqual(sent, [], "never partial, even with allow_partial_groups")

    def test_channel_never_observed_blocks_all(self):
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            return await ctrl.group_recall_faders("g", {1: UNITY, 2: UNITY}), link.sent
        result, sent = run(go())
        self.assertFalse(result["ok"])
        self.assertEqual(sent, [])

    def test_invalid_stored_value_blocks_all(self):
        for bad in ("0000c8c4",          # -1600: below 0
                    "00007a45",          # 4000: above 1000
                    "0000c07f",          # NaN
                    "zz", None):
            with self.subTest(bad):
                async def go():
                    ctrl, store, link = controller()
                    await observe(store, 1, True, ZERO)
                    await observe(store, 2, True, ZERO)
                    return await ctrl.group_recall_faders("g", {1: UNITY, 2: bad}), link.sent
                result, sent = run(go())
                self.assertFalse(result["ok"])
                self.assertEqual(result["reason"], "invalid stored fader value")
                self.assertEqual(sent, [])

    def test_panic_and_dead_link_block(self):
        async def panic():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            await observe(store, 2, True, ZERO)
            ctrl._enabled = False
            return await ctrl.group_recall_faders("g", {1: UNITY}), link.sent

        async def dead():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            link.connected = False
            return await ctrl.group_recall_faders("g", {1: UNITY}), link.sent

        async def stale():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            link.link_stale = lambda: True
            return await ctrl.group_recall_faders("g", {1: UNITY}), link.sent

        for case, reason in ((panic, "panic"), (dead, "no mixer connection"), (stale, "stale")):
            result, sent = run(case())
            self.assertFalse(result["ok"])
            self.assertIn(reason, result["reason"])
            self.assertEqual(sent, [])

    def test_values_before_a_reconnect_do_not_count(self):
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            await observe(store, 2, True, ZERO)
            link.session_epoch += 10  # a new connection after the values were seen
            return await ctrl.group_recall_faders("g", {1: UNITY}), link.sent
        result, sent = run(go())
        self.assertFalse(result["ok"])
        self.assertEqual(sent, [])

    def test_only_stored_channels_still_in_the_group(self):
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            # Channel 2 has no stored value: it is neither checked nor moved.
            # Channel 3 left the group since its value was saved.
            return await ctrl.group_recall_faders("g", {1: UNITY, 3: HIGH}), link.sent
        result, sent = run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual(result["channels"], [1])
        self.assertEqual(sent, [build_mute_command(1, True, UNITY, 4, solo=False)])

    def test_nothing_stored_sends_nothing(self):
        async def go():
            ctrl, _store, link = controller()
            return await ctrl.group_recall_faders("g", {}), link.sent
        result, sent = run(go())
        self.assertEqual((result["ok"], result["results"], sent), (True, [], []))

    def test_unknown_group(self):
        ctrl, _store, link = controller()
        result = run(ctrl.group_recall_faders("nope", {1: UNITY}))
        self.assertEqual((result["ok"], result["reason"], link.sent), (False, "unknown group", []))

    def test_a_send_failure_stops_the_rest(self):
        async def go():
            ctrl, store, link = controller()
            await observe(store, 1, True, ZERO)
            await observe(store, 2, True, ZERO)
            calls = []

            async def send(payload):
                calls.append(payload)
                if len(calls) == 1:
                    raise ConnectionError("gone")
            link.send = send
            return await ctrl.group_recall_faders("g", {1: UNITY, 2: UNITY}), calls
        result, calls = run(go())
        self.assertFalse(result["ok"])
        self.assertEqual((result["sent"], len(calls)), (0, 1), "channel 2 is not tried after channel 1 failed")


# -- the program row -------------------------------------------------------------

CONFIG = "groups:\n  Video:\n    channels: [1, 2]\n"


def row(**extra):
    return {"time": "10:00", "title": "Missionsbericht", "person": "", "group": "Video", **extra}


class RowTests(unittest.TestCase):
    def setUp(self):
        self.light = AsyncMock(return_value=({"ok": True}, 200))

    def play(self, client, link, store_states, presets=None, **fields):
        state = client.app.state
        for ch, (muted, fader) in store_states.items():
            asyncio.run(observe(state.store, ch, muted, fader))
        for ch, fader_hex in (presets or {}).items():
            answer = client.put(f"/group-presets/Video/{ch}", json={"fader_hex": fader_hex})
            self.assertEqual(answer.status_code, 200, answer.text)
        with patch.object(state.light_scenes, "get", AsyncMock(return_value={"id": "warm"})):
            item = client.post("/program/items", json=row(**fields)).json()
        self.assertIn("item", item, item)
        link.sent.clear()
        answer = client.post(f"/program/items/{item['item']['id']}/play")
        self.assertEqual(answer.status_code, 200, answer.text)
        return item["item"], answer.json()

    def patches(self, client, link):
        return (patch.object(client.app.state.controller, "_client", link),
                patch("app.api.program.apply_scene", self.light),
                patch("app.api.program.program_area_problems", AsyncMock(return_value={})))

    def all_muted(self, fader=ZERO, override=None):
        states = {ch: (True, fader) for ch in range(1, 9)}
        states.update(override or {})
        return states

    def test_row_sets_the_stored_faders_then_unmutes(self):
        link = FakeLink()
        with app_client(CONFIG) as (client, _f):
            p1, p2, p3 = self.patches(client, link)
            with p1, p2, p3:
                item, answer = self.play(client, link, self.all_muted(), {1: UNITY, 2: HIGH}, light="warm")
                self.assertNotIn("group_faders", item, "no switch per row any more")
                self.assertEqual(answer["areas"]["faders"], {"ok": True})
                self.assertEqual(answer["areas"]["mixer"], {"ok": True})
                self.light.assert_awaited_once()
                # First the faders, while the channels are still muted (the
                # Use key's bytes: mute and solo as observed) ...
                self.assertEqual(link.sent[:2], [build_mute_command(1, True, UNITY, 8, solo=False),
                                                 build_mute_command(2, True, HIGH, 8, solo=False)])
                # ... then the unmute, at the new fader values.
                self.assertEqual(link.sent[2:4], [build_mute_command(1, False, UNITY, 8, solo=False),
                                                  build_mute_command(2, False, HIGH, 8, solo=False)])
                self.assertEqual(answer["fader_result"]["sent"], 2)

    def test_row_leaves_an_open_channel_s_level(self):
        link = FakeLink()
        with app_client(CONFIG) as (client, _f):
            p1, p2, p3 = self.patches(client, link)
            with p1, p2, p3:
                _item, answer = self.play(client, link, self.all_muted(override={2: (False, LOW)}),
                                          {1: UNITY, 2: HIGH})
                self.assertEqual(answer["areas"]["faders"], {"ok": True})
                self.assertEqual(answer["fader_result"]["left_open"], [2])
                self.assertFalse(any(HIGH in p.hex() for p in link.sent), "channel 2 stays at its level")
                self.assertEqual(link.sent[:2], [build_mute_command(1, True, UNITY, 8, solo=False),
                                                 build_mute_command(1, False, UNITY, 8, solo=False)])

    def test_unsafe_channel_blocks_the_faders_and_the_rest_runs(self):
        link = FakeLink()
        with app_client(CONFIG) as (client, _f):
            p1, p2, p3 = self.patches(client, link)
            with p1, p2, p3:
                # Channel 2's mute state is unknown: a fader write would have
                # to guess it, so the fader part is blocked as a whole.
                _item, answer = self.play(client, link, self.all_muted(override={2: (None, ZERO)}),
                                          {1: UNITY, 2: HIGH}, light="warm")
                faders = answer["areas"]["faders"]
                self.assertFalse(faders["ok"])
                self.assertEqual(faders["reason"], "unsafe group operation")
                self.assertEqual([d["channel"] for d in faders["details"]], [2])
                self.assertEqual(faders["sent"], 0)
                self.assertFalse(any(UNITY in p.hex() or HIGH in p.hex() for p in link.sent),
                                 "no stored value reached the mixer, not even channel 1's")
                # The rest of the row ran: the group unmuted as before, the light.
                self.assertTrue(answer["areas"]["mixer"]["ok"], answer["areas"])
                self.light.assert_awaited_once()
                self.assertTrue(answer["partial"])

    def test_without_stored_faders_as_before(self):
        link = FakeLink()
        with app_client(CONFIG) as (client, _f):
            p1, p2, p3 = self.patches(client, link)
            with p1, p2, p3:
                _item, answer = self.play(client, link, self.all_muted(LOW))
                self.assertNotIn("faders", answer["areas"], "nothing to report")
                self.assertTrue(answer["ok"], answer)
                self.assertIsNone(answer["fader_result"])
                self.assertEqual(link.sent[:2], [build_mute_command(1, False, LOW, 8, solo=False),
                                                 build_mute_command(2, False, LOW, 8, solo=False)])

    def test_an_old_switched_off_field_is_ignored(self):
        """A client or file from before still sends group_faders: false. The
        row sets the stored faders all the same (same safety path)."""
        link = FakeLink()
        with app_client(CONFIG) as (client, _f):
            p1, p2, p3 = self.patches(client, link)
            with p1, p2, p3:
                item, answer = self.play(client, link, self.all_muted(), {1: UNITY}, group_faders=False)
                self.assertNotIn("group_faders", item)
                self.assertEqual(answer["areas"]["faders"], {"ok": True})
                self.assertEqual(link.sent[:2], [build_mute_command(1, True, UNITY, 8, solo=False),
                                                 build_mute_command(1, False, UNITY, 8, solo=False)])

    def test_mixer_offline_blocks_faders_and_unmute_alike(self):
        with app_client(CONFIG) as (client, _f), \
                patch("app.api.program.apply_scene", self.light), \
                patch("app.api.program.program_area_problems", AsyncMock(return_value={})), \
                patch.object(client.app.state.client, "send", AsyncMock()) as send:
            client.put("/group-presets/Video/1", json={"fader_hex": UNITY})
            with patch.object(client.app.state.light_scenes, "get", AsyncMock(return_value={"id": "warm"})):
                item = client.post("/program/items", json=row(light="warm")).json()["item"]
            answer = client.post(f"/program/items/{item['id']}/play").json()
            self.assertEqual(answer["areas"]["faders"]["reason"], "no mixer connection")
            self.assertFalse(answer["areas"]["mixer"]["ok"])
            self.assertTrue(answer["areas"]["light"]["ok"])
            send.assert_not_called()


class FieldTests(unittest.TestCase):
    def test_the_field_is_gone(self):
        from app.program_items import ACTION_KEYS, validated_actions
        self.assertNotIn("group_faders", ACTION_KEYS)
        for old in (True, False, None, "false", 0):  # whatever an old file says: no error
            self.assertNotIn("group_faders", validated_actions({"group": "g", "group_faders": old}))
        from app.models import ProgramActionFields
        self.assertNotIn("group_faders", ProgramActionFields.model_fields)

    def test_the_page_has_no_key(self):
        root = Path(__file__).resolve().parents[1] / "app" / "static"
        js = (root / "js" / "program.js").read_text(encoding="utf-8")
        css = (root / "css" / "app.css").read_text(encoding="utf-8")
        for gone in ("Fader übernehmen", "group_faders", "ohne Fader", "program-group-faders"):
            self.assertNotIn(gone, js)
            self.assertNotIn(gone, css)


def _old_row(row_id, **extra):
    return {"id": row_id, "time": "10:00", "title": f"Zeile {row_id}", "person": "", "group": "Video", **extra}


class OldFilesTests(unittest.TestCase):
    """Rows and shortcuts saved with the former switch keep loading; one
    switched off is logged once (the file is then saved without it)."""

    def load_twice(self, store_cls, name, entries, *args):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / name
            path.write_text(json.dumps(entries), encoding="utf-8")
            with self.assertLogs(level="WARNING") as first:
                store = store_cls(path, *args)
                logging.getLogger("mixer").warning("end")
            saved = json.loads(path.read_text(encoding="utf-8"))
            with self.assertLogs(level="WARNING") as second:
                store_cls(path, *args)
                logging.getLogger("mixer").warning("end")
            return store, saved, first.output, second.output

    def test_program_rows(self):
        from app.program_items import ProgramItemStore
        entries = [_old_row("a", group_faders=False), _old_row("b", group_faders=True), _old_row("c")]
        store, saved, first, second = self.load_twice(ProgramItemStore, "program_items.json", entries, {})
        items = asyncio.run(store.list())
        self.assertEqual([i["id"] for i in items], ["a", "b", "c"], "all rows still load")
        self.assertTrue(all("group_faders" not in i for i in items))
        self.assertTrue(all("group_faders" not in i for i in saved), "saved without the field")
        off = [line for line in first if "Fader übernehmen" in line]
        self.assertEqual(len(off), 1, first)
        self.assertIn("Program row a", off[0])
        self.assertFalse(any("Fader übernehmen" in line for line in second), "logged once")

    def test_an_unreadable_row_is_not_dropped_by_the_cleanup(self):
        from app.program_items import ProgramItemStore
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "program_items.json"
            entries = [_old_row("a", group_faders=False), {"id": "bad", "time": "zehn"}]
            path.write_text(json.dumps(entries), encoding="utf-8")
            ProgramItemStore(path, {})
            self.assertEqual(json.loads(path.read_text(encoding="utf-8")), entries, "file left as it was")

    def test_shortcuts(self):
        from app.shortcuts import ShortcutStore
        entries = [{"id": "s1", "title": "Video", "group": "Video", "group_faders": False}]
        store, saved, first, second = self.load_twice(ShortcutStore, "shortcuts.json", entries)
        self.assertEqual([s["id"] for s in asyncio.run(store.list())], ["s1"])
        self.assertNotIn("group_faders", saved[0])
        self.assertEqual(len([line for line in first if "Fader übernehmen" in line]), 1)
        self.assertFalse(any("Fader übernehmen" in line for line in second))

    def test_an_old_program_file_still_imports(self):
        with app_client(CONFIG) as (client, _f):
            exported = json.loads(client.get("/program/export").text)
            self.assertTrue(all("group_faders" not in i for i in exported["items"]))
            rows = [{"time": "10:00", "title": "Alt", "person": "", "group": "Video", "group_faders": False}]
            answer = client.post("/program/import", json={**exported, "items": rows}).json()
            self.assertTrue(answer["ok"], answer)
            self.assertEqual([i["title"] for i in answer["items"]], ["Alt"])
            self.assertNotIn("group_faders", answer["items"][0])


@unittest.skipIf(quickjs is None, "needs quickjs")
class PageMessageTests(unittest.TestCase):
    """The page's one line for what did not work names the fader part apart
    from the mutes."""

    @classmethod
    def setUpClass(cls):
        source = PROGRAM_JS.read_text(encoding="utf-8")
        parts = [re.search(rf"(?ms)^const {name} = .*?\n\}};$|^const {name} = .*?\n\];$", source).group(0)
                 for name in ("PROGRAM_AREA_LABELS", "PROGRAM_AREA_REASONS")]
        parts += [re.search(rf"(?ms)^function {name}\(.*?\n\}}\n", source).group(0)
                  for name in ("programReasonText", "programAreaText")]
        cls.js = quickjs.Context()
        cls.js.eval("\n".join(parts))

    def text(self, area, entry):
        return json.loads(self.js.eval(f"JSON.stringify(programAreaText({json.dumps(area)}, {json.dumps(entry)}))"))

    def test_fader_part_blocked(self):
        self.assertEqual(
            self.text("faders", {"ok": False, "reason": "unsafe group operation",
                                 "details": [{"channel": 2, "reason": "mute state unknown"}]}),
            "Fader nicht gesetzt: Wert unbekannt (Kanal 2 unsicher)")
        self.assertEqual(self.text("faders", {"ok": False, "reason": "no mixer connection"}),
                         "Fader nicht gesetzt: nicht verbunden")

    def test_mixer_area_unchanged(self):
        self.assertEqual(self.text("mixer", {"ok": False, "reason": "service disabled (panic)"}),
                         "Mischpult: Panic aktiv")


if __name__ == "__main__":
    unittest.main()
