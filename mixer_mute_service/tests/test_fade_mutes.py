"""Music that fades out is muted on the mixer only after the fade
(app/fade_mutes.py, Controller.group_set ``hold``).

Mixer safety: the held mute goes through the controller's normal path and
checks when it is due; a newer command for the channel, panic, a renewed
connection or an unknown channel state means nothing is sent. The row's own
group is set at once, all or nothing, as before.

No real mixer: the controller gets the FakeLink of tests/helpers.py; display
agents are faked."""

import asyncio
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

from app import controller as controller_module
from app import fade_mutes
from app.config import Config, load_config
from app.controller import MAX_HOLD_SECONDS, Controller
from app.groups import GroupStore
from app.protocol import build_mute_command, fader_value_to_hex
from tests.helpers import FakeLink, app_client, observe

LEVEL = fader_value_to_hex(700.0)


def make(groups=None, max_channels=4):
    groups = groups or {"speech": [1, 2], "gaben": [3]}
    cfg = Config(
        mixer={"max_channels": max_channels},
        safety={"freshness_mode": "latest", "exclusive_group_unmute": True, "group_send_delay_ms": 0},
        groups={name: {"channels": chs} for name, chs in groups.items()},
    )
    from app.state import StateStore
    store = StateStore()
    gs = GroupStore(Path(tempfile.mkdtemp()) / "groups.json", cfg.valid_channels(), groups)
    link = FakeLink()
    return Controller(cfg, store, link, gs), store, link


def mute(ch, n=4):
    return build_mute_command(ch, True, LEVEL, n, solo=False)


def unmute(ch, n=4):
    return build_mute_command(ch, False, LEVEL, n, solo=False)


async def gaben_running(store):
    """Missionsgaben: the music channel 3 is open, the speakers 1, 2 muted, 4 open."""
    for ch, muted in ((1, True), (2, True), (3, False), (4, False)):
        await observe(store, ch, muted, LEVEL)


class ControllerTests(unittest.TestCase):
    def test_speech_unmutes_at_once_music_channel_after_the_fade(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            result = await ctrl.group_set("speech", False, hold={3: 0.3})
            at_once = list(link.sent)
            held = ctrl.held_mutes()
            await asyncio.sleep(0.45)
            return result, at_once, held, list(link.sent), ctrl.held_mutes(), (await store.get_channel(3)).muted

        result, at_once, held, later, held_after, muted3 = asyncio.run(go())
        self.assertTrue(result["ok"], result)
        self.assertEqual(at_once, [unmute(1), unmute(2), mute(4)], "speakers live at once, 3 not muted yet")
        self.assertEqual(list(held), [3])
        self.assertEqual(result["held_mutes"], {3: 0.3})
        self.assertEqual(later, at_once + [mute(3)], "3 muted once the fade is over")
        self.assertEqual(held_after, {})
        self.assertIs(muted3, True)

    def test_without_hold_as_before(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False)
            return list(link.sent), ctrl.held_mutes()
        sent, held = asyncio.run(go())
        self.assertEqual(sent, [unmute(1), unmute(2), mute(3), mute(4)])
        self.assertEqual(held, {})

    def test_a_newer_row_muting_it_too_keeps_the_time(self):
        async def go():
            ctrl, store, link = make({"speech": [1, 2], "solo": [1], "gaben": [3]})
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.4})
            due = ctrl._held[3].due
            await asyncio.sleep(0.1)
            link.sent.clear()
            await ctrl.group_set("solo", False, hold={})  # the next row: its start fades nothing more
            mid = list(link.sent)
            same_due = abs(ctrl._held[3].due - due) < 0.02
            await asyncio.sleep(0.45)
            return mid, same_due, list(link.sent)
        mid, same_due, later = asyncio.run(go())
        self.assertNotIn(mute(3), mid, "still held, not cut off by the newer row")
        self.assertIn(mute(2), mid)
        self.assertTrue(same_due)
        self.assertEqual(later.count(mute(3)), 1)

    def test_a_newer_row_opening_the_channel_drops_it(self):
        async def go():
            ctrl, store, link = make({"speech": [1, 2], "all": [1, 2, 3]})
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.3})
            await ctrl.group_set("all", False, hold={})
            await asyncio.sleep(0.45)
            return list(link.sent), ctrl.held_mutes(), (await store.get_channel(3)).muted
        sent, held, muted3 = asyncio.run(go())
        self.assertNotIn(mute(3), sent)
        self.assertEqual(held, {})
        self.assertIs(muted3, False)

    def test_a_group_key_or_a_channel_key_replaces_it(self):
        for name in ("group key", "channel unmute"):
            with self.subTest(name):
                async def go():
                    ctrl, store, link = make()
                    await gaben_running(store)
                    await ctrl.group_set("speech", False, hold={3: 0.3})
                    link.sent.clear()
                    if name == "group key":
                        await ctrl.group_set("speech", False)  # no hold: everything at once
                    else:
                        await ctrl.channel_set(3, False)
                    now = list(link.sent)
                    await asyncio.sleep(0.45)
                    return now, list(link.sent), ctrl.held_mutes()
                now, later, held = asyncio.run(go())
                self.assertEqual(held, {})
                self.assertEqual(later, now, "nothing sent later: the newer command counts")
                if name == "group key":
                    self.assertIn(mute(3), now)

    def test_panic_cancels_nothing_sent(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.2})
            n = len(link.sent)
            ctrl.enabled = False
            held = ctrl.held_mutes()
            await asyncio.sleep(0.35)
            ctrl.enabled = True
            await asyncio.sleep(0.1)
            return len(link.sent) - n, held
        extra, held = asyncio.run(go())
        self.assertEqual((extra, held), (0, {}))

    def test_unknown_state_blocks_the_held_mute(self):
        for name in ("mute unknown", "fader unknown", "solo unknown"):
            with self.subTest(name):
                async def go():
                    ctrl, store, link = make()
                    await gaben_running(store)
                    await ctrl.group_set("speech", False, hold={3: 0.2})
                    n = len(link.sent)
                    await observe(store, 3, None if name == "mute unknown" else False,
                                  None if name == "fader unknown" else LEVEL,
                                  solo=None if name == "solo unknown" else False)
                    await asyncio.sleep(0.35)
                    return len(link.sent) - n, ctrl.held_mutes()
                extra, held = asyncio.run(go())
                self.assertEqual((extra, held), (0, {}))

    def test_lost_or_renewed_connection_sends_nothing(self):
        for name in ("lost", "renewed"):
            with self.subTest(name):
                async def go():
                    ctrl, store, link = make()
                    await gaben_running(store)
                    await ctrl.group_set("speech", False, hold={3: 0.2})
                    n = len(link.sent)
                    if name == "lost":
                        link.connected = False
                    else:
                        link.session_epoch = time.monotonic()
                        await observe(store, 3, False, LEVEL)  # fresh values on the new connection
                    await asyncio.sleep(0.35)
                    return len(link.sent) - n
                self.assertEqual(asyncio.run(go()), 0)

    def test_already_muted_meanwhile_sends_nothing(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.2})
            n = len(link.sent)
            await observe(store, 3, True, LEVEL)  # muted on the console
            await asyncio.sleep(0.35)
            return len(link.sent) - n
        self.assertEqual(asyncio.run(go()), 0)

    def test_stop_key_extends_never_beyond_the_cap(self):
        async def go():
            ctrl, store, _link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.2})
            ctrl.extend_held([3], 5.0)
            extended = ctrl.held_mutes()[3]
            ctrl.extend_held([3, 4], 1000.0)  # 4 is not held: nothing for it
            capped = ctrl.held_mutes()
            ctrl.cancel_held("test over")
            return extended, capped
        extended, capped = asyncio.run(go())
        self.assertGreater(extended, 4.5)
        self.assertEqual(list(capped), [3])
        self.assertLessEqual(capped[3], MAX_HOLD_SECONDS)

    def test_hold_for_a_protected_or_member_channel_does_nothing(self):
        async def go():
            ctrl, store, link = make({"speech": [1, 2, 3]})
            await gaben_running(store)
            result = await ctrl.group_set("speech", False, hold={3: 0.2, 99: 1.0})
            return result, ctrl.held_mutes(), list(link.sent)
        result, held, sent = asyncio.run(go())
        self.assertNotIn("held_mutes", result)
        self.assertEqual(held, {})
        self.assertEqual(sent, [unmute(1), unmute(2), unmute(3), mute(4)])

    def test_group_not_complete_holds_nothing_and_mutes_nothing(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await observe(store, 2, True, None)  # speaker 2's fader unknown: the group is blocked
            result = await ctrl.group_set("speech", False, hold={3: 0.2})
            return result, ctrl.held_mutes(), list(link.sent)
        result, held, sent = asyncio.run(go())
        self.assertFalse(result["ok"])
        self.assertEqual((held, sent), ({}, []))


# -- review B1-B5: the race, held mutes that did not go out, the epoch -------------

def fast_retry():
    return patch.multiple(controller_module, RETRY_POLL_SECONDS=0.05)


class HeldSafetyTests(unittest.TestCase):
    def test_a_queued_channel_command_wins_over_the_held_mute(self):
        """B1, as reported: something holds the command lock (a fader drag)
        while the held mute comes due and a manual unmute of 3 is queued
        before it. The manual unmute is the newer command: the held mute
        must not follow it (was: mute4, unmute3, mute3)."""
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.15})
            async with ctrl._command_lock:
                manual = asyncio.create_task(ctrl.channel_set(3, False))
                await asyncio.sleep(0.3)  # the held mute comes due meanwhile and waits too
            await manual
            await asyncio.sleep(0.3)
            return list(link.sent), ctrl.held_mutes(), await ctrl.held_open(), (await store.get_channel(3)).muted
        sent, held, open_, muted3 = asyncio.run(go())
        self.assertEqual(sent, [unmute(1), unmute(2), mute(4), unmute(3)], "no stale mute 3 after the unmute")
        self.assertEqual((held, open_, muted3), ({}, [], False), "a newer command: no warning, no retry")

    def test_a_blocked_newer_command_also_stops_it(self):
        """A manual command that was itself blocked still counts as newer:
        the held mute does not go out after it (generation counter)."""
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.15})
            ctrl._held[3].generation -= 1  # as if a command for 3 came after it was held
            await asyncio.sleep(0.3)
            return list(link.sent), await ctrl.held_open()
        sent, open_ = asyncio.run(go())
        self.assertNotIn(mute(3), sent)
        self.assertEqual(open_, [])

    def test_extending_keeps_the_original_connection(self):
        """B3: a mute held before a reconnect stays refused when a stop key
        extends it after the reconnect."""
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.15})
            epoch = ctrl._held[3].epoch
            link.session_epoch = time.monotonic()  # reconnect
            await observe(store, 3, False, LEVEL)  # fresh values on the new connection
            ctrl.extend_held([3], 0.3)
            kept = ctrl._held[3].epoch == epoch
            n = len(link.sent)
            await asyncio.sleep(0.45)
            return kept, link.sent[n:], await ctrl.held_open()
        kept, later, open_ = asyncio.run(go())
        self.assertTrue(kept)
        self.assertEqual(later, [], "not sent on the old decision")
        self.assertEqual([(o["channel"], o["reason"], o["retry"]) for o in open_],
                         [(3, "connection renewed since it was held", "reconnect")])

    def test_one_log_and_one_timer_per_advance(self):
        """B5: the row's hold and the stop of its music in the same advance
        (extend_held a moment later) keep one timer and log HELD once."""
        async def go():
            ctrl, store, _link = make()
            await gaben_running(store)
            with self.assertLogs("mixer.controller", "INFO") as logs:
                await ctrl.group_set("speech", False, hold={3: 1.0})
                task = ctrl._held[3].task
                await asyncio.sleep(0.01)
                ctrl.extend_held([3], 1.0)
                await ctrl.group_set("speech", False, hold={3: 1.0})  # the next advance, same music
                same = ctrl._held[3].task is task
            ctrl.cancel_held("test over")
            return same, [r for r in logs.output if "HELD channel=3" in r]
        same, held_logs = asyncio.run(go())
        self.assertTrue(same, "the timer is not replaced")
        self.assertEqual(len(held_logs), 1, held_logs)

    def stale_at_fire(self, during=None, hold=0.1, stale_for=0.3, after=0.25, window=None):
        """Hold 3, the link is stale when it comes due (same connection), then
        live again. ``during(ctrl, store, link)`` runs while it is stale.
        Returns (sent after the hold, held_open)."""
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            patches = [fast_retry()]
            if window is not None:
                patches.append(patch.object(controller_module, "RETRY_WINDOW_SECONDS", window))
            for item in patches:
                item.start()
            try:
                await ctrl.group_set("speech", False, hold={3: hold})
                n = len(link.sent)
                link.link_stale = lambda: True
                await asyncio.sleep(hold + 0.1)
                if during:
                    await during(ctrl, store, link)
                await asyncio.sleep(stale_for)
                link.link_stale = lambda: False
                await asyncio.sleep(after)
                return link.sent[n:], await ctrl.held_open()
            finally:
                for item in patches:
                    item.stop()
        return asyncio.run(go())

    def test_unchanged_channel_is_muted_once_on_retry(self):
        """The one case left for the retry: the link was stale when it came
        due, and the channel is still exactly as it was when held."""
        sent, open_ = self.stale_at_fire()
        self.assertEqual(sent, [mute(3)])
        self.assertEqual(open_, [])

    def test_a_fader_moved_at_the_console_cancels_the_retry(self):
        async def moved(_ctrl, store, _link):
            await observe(store, 3, False, fader_value_to_hex(820.0))  # raised at the console
        sent, open_ = self.stale_at_fire(moved)
        self.assertEqual(sent, [], "never muted after a change at the console")
        self.assertEqual([(o["channel"], o["retry"]) for o in open_], [(3, "changed")], "still warned")

    def test_a_change_put_back_still_cancels_it(self):
        async def back_and_forth(_ctrl, store, _link):
            await observe(store, 3, True, LEVEL)   # muted at the console ...
            await observe(store, 3, False, LEVEL)  # ... and opened again by hand
        sent, open_ = self.stale_at_fire(back_and_forth)
        self.assertEqual(sent, [])
        self.assertEqual([(o["channel"], o["retry"]) for o in open_], [(3, "changed")])

    def test_unknown_values_from_the_console_cancel_it(self):
        async def unknown(_ctrl, store, _link):
            await observe(store, 3, False, LEVEL, solo=None)
            await observe(store, 3, False, LEVEL)
        sent, open_ = self.stale_at_fire(unknown)
        self.assertEqual(sent, [])
        self.assertEqual([o["retry"] for o in open_], ["changed"])

    def test_panic_on_and_off_cancels_it(self):
        async def panic(ctrl, _store, _link):
            ctrl.enabled = False
            await asyncio.sleep(0.1)
            ctrl.enabled = True
        sent, open_ = self.stale_at_fire(panic)
        self.assertEqual(sent, [], "no retry after a panic, even once sending is on again")
        self.assertEqual([o["retry"] for o in open_], ["panic"])

    def test_panic_during_the_hold_never_retries(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            with fast_retry():
                await ctrl.group_set("speech", False, hold={3: 0.1})
                n = len(link.sent)
                ctrl.enabled = False
                open_panic = await ctrl.held_open()
                await asyncio.sleep(0.2)
                ctrl.enabled = True
                await asyncio.sleep(0.3)
                return open_panic, link.sent[n:], await ctrl.held_open()
        open_panic, sent, open_after = asyncio.run(go())
        self.assertEqual([(o["channel"], o["kind"], o["retry"]) for o in open_panic], [(3, "cancelled", "panic")])
        self.assertEqual(sent, [])
        self.assertEqual([o["retry"] for o in open_after], ["panic"], "the warning stays, with Jetzt stummschalten")

    def test_a_reconnect_cancels_it(self):
        async def reconnect(_ctrl, store, link):
            link.session_epoch = time.monotonic()
            for ch, muted in ((1, False), (2, False), (3, False), (4, True)):
                await observe(store, ch, muted, LEVEL)  # the same values on the new connection
        sent, open_ = self.stale_at_fire(reconnect)
        self.assertEqual(sent, [])
        self.assertEqual([o["retry"] for o in open_], ["reconnect"])

    def test_a_lost_connection_at_fire_time_never_retries(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            with fast_retry():
                await ctrl.group_set("speech", False, hold={3: 0.1})
                n = len(link.sent)
                link.connected = False
                await asyncio.sleep(0.25)
                link.connected = True
                await asyncio.sleep(0.25)
                return link.sent[n:], await ctrl.held_open()
        sent, open_ = asyncio.run(go())
        self.assertEqual(sent, [])
        self.assertEqual([o["retry"] for o in open_], ["reconnect"])

    def test_unknown_state_at_fire_time_is_a_change(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            with fast_retry():
                await ctrl.group_set("speech", False, hold={3: 0.1})
                n = len(link.sent)
                await observe(store, 3, None, LEVEL)  # mute state unknown when it is due
                await asyncio.sleep(0.25)
                await observe(store, 3, False, LEVEL)  # known again, same as before
                await asyncio.sleep(0.25)
                return link.sent[n:], await ctrl.held_open()
        sent, open_ = asyncio.run(go())
        self.assertEqual(sent, [])
        self.assertEqual([o["retry"] for o in open_], ["changed"])

    def test_a_fader_moved_through_the_service_cancels_it(self):
        async def moved(ctrl, store, _link):
            await store.set_fader(3, fader_value_to_hex(500.0))  # as a fader drag on the page records it
        sent, open_ = self.stale_at_fire(moved)
        self.assertEqual(sent, [])
        self.assertEqual([o["retry"] for o in open_], ["changed"])

    def test_no_retry_after_a_newer_command(self):
        async def newer(ctrl, store, link):
            self.blocked = await ctrl.channel_set(3, False)  # blocked (stale link), still the newer command
        sent, open_ = self.stale_at_fire(newer)
        self.assertFalse(self.blocked["ok"])
        self.assertEqual(sent, [], "no automatic mute after a newer command")
        self.assertEqual([o["retry"] for o in open_], ["newer command"])

    def test_mute_now_is_the_normal_channel_command(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.1})
            ctrl.enabled = False
            await asyncio.sleep(0.15)
            ctrl.enabled = True
            n = len(link.sent)
            result = await ctrl.channel_set(3, True)  # „Jetzt stummschalten“
            return result, link.sent[n:], await ctrl.held_open()
        result, sent, open_ = asyncio.run(go())
        self.assertTrue(result["ok"])
        self.assertEqual(sent, [mute(3)])
        self.assertEqual(open_, [])

    def test_retry_only_within_its_window(self):
        sent, open_ = self.stale_at_fire(stale_for=0.5, window=0.2)
        self.assertEqual(sent, [])
        self.assertEqual([(o["channel"], o["retry"]) for o in open_], [(3, "expired")], "the warning stays")

    def test_the_store_counts_changes_not_repeats(self):
        async def go():
            from app.state import StateStore
            store = StateStore()
            await observe(store, 3, False, LEVEL)
            first = store.change_count(3)
            await observe(store, 3, False, LEVEL, from_dump=True)  # the 10 s dump, same values
            same = store.change_count(3)
            await observe(store, 3, False, fader_value_to_hex(800.0))
            await store.set_muted(3, True)
            return first, same, store.change_count(3)
        first, same, later = asyncio.run(go())
        self.assertEqual(same, first, "a dump with the same values is no change")
        self.assertEqual(later, first + 2)

    def test_seen_muted_clears_the_warning(self):
        async def go():
            ctrl, store, link = make()
            await gaben_running(store)
            await ctrl.group_set("speech", False, hold={3: 0.1})
            ctrl.enabled = False
            had = len(await ctrl.held_open())
            await observe(store, 3, True, LEVEL)  # muted on the console by hand
            return had, await ctrl.held_open()
        had, open_ = asyncio.run(go())
        self.assertEqual((had, open_), (1, []))


# -- a program row moving on from the Missionsgaben music ----------------------------

MUSIC_PC = "192.168.188.20"


def config(mixer_channels="[3]"):
    return (
        "desktop_display:\n  enabled: true\n  profiles:\n"
        f"    gaben:\n      title: Missionsgaben\n      kind: audio\n      path: 'C:\\Musik\\gaben.mp3'\n"
        f"      target_ip: {MUSIC_PC}\n      fade: true\n      fade_seconds: 0.5\n"
        + (f"      mixer_channels: {mixer_channels}\n" if mixer_channels else "")
        + "groups:\n  Gaben:\n    channels: [3]\n  Predigt:\n    channels: [1, 2]\n"
    )


class Agents:
    def __init__(self):
        self.calls = []

    def post(self, url, _token, payload, timeout):
        self.calls.append((url, payload, time.monotonic()))
        return {"ok": True}


class RowTests(unittest.TestCase):
    def run_rows(self, mixer_channels="[3]", then=None):
        agents, link = Agents(), FakeLink()
        with app_client(config(mixer_channels), env={"DESKTOP_AGENT_TOKEN": "t"}, max_channels=4) as (client, _f), \
                patch("app.display_agent._post", agents.post), \
                patch("app.api.program.program_area_problems", AsyncMock(return_value={})), \
                patch.object(fade_mutes, "FADE_MARGIN_SECONDS", 0.1), \
                patch.object(client.app.state.controller, "_client", link):
            state = client.app.state
            for ch in (1, 2, 3, 4):
                asyncio.run(observe(state.store, ch, True, LEVEL))
            rows = [client.post("/program/items", json={"time": t, "title": title, "person": "", "group": group,
                                                       "desktop": desktop}).json()["item"]
                    for t, title, group, desktop in (("10:00", "Missionsgaben", "Gaben", ["gaben"]),
                                                     ("10:05", "Predigt", "Predigt", []))]
            self.assertTrue(client.post(f"/program/items/{rows[0]['id']}/play").json()["areas"]["mixer"]["ok"])
            link.sent.clear()
            answer = client.post("/program/next", json={"expected_next_id": rows[1]["id"]}).json()
            at_once = list(link.sent)
            held = client.get("/state").json()["held_mutes"]
            extra = then(client) if then else None
            time.sleep(0.9)
            return answer, at_once, held, list(link.sent), agents, extra

    def test_weiter_after_missionsgaben(self):
        answer, at_once, held, later, agents, _ = self.run_rows()
        self.assertTrue(answer["areas"]["mixer"]["ok"], answer)
        self.assertEqual(at_once[:2], [unmute(1), unmute(2)], "the speakers at once")
        self.assertNotIn(mute(3), at_once, "the music channel stays open while it fades")
        self.assertEqual(list(held), ["3"])
        stops = [p for url, p, _t in agents.calls if url.endswith("/audio") and p.get("action") == "stop"]
        self.assertEqual(len(stops), 1)
        self.assertEqual(stops[0]["fade"]["seconds"], 0.5, "the music fades out")
        self.assertEqual(later[len(at_once):], [mute(3)], "muted after the fade")

    def test_no_channels_configured_as_before(self):
        answer, at_once, held, later, _agents, _ = self.run_rows(mixer_channels=None)
        self.assertTrue(answer["ok"], answer)
        self.assertIn(mute(3), at_once, "muted at once with the group, as before")
        self.assertEqual(held, {})
        self.assertEqual(later, at_once)

    def test_panic_during_the_fade(self):
        def panic(client):
            return client.post("/panic/disable").status_code
        answer, at_once, _held, later, _agents, status = self.run_rows(then=panic)
        self.assertEqual(status, 200)
        self.assertEqual(later, at_once, "panic: the held mute is not sent")

    def test_state_shows_pending_and_open_held_mutes(self):
        def panic(client):
            pending = client.get("/state").json()["held_mutes"]
            client.post("/panic/disable")
            return pending, client.get("/state").json()
        _answer, _at_once, _held, _later, _agents, (pending, state) = self.run_rows(then=panic)
        self.assertEqual(list(pending), ["3"])
        self.assertEqual(state["held_mutes"], {})
        self.assertEqual([(o["channel"], o["kind"], o["reason"]) for o in state["held_open"]],
                         [(3, "cancelled", "panic")])

    def test_hold_errors_fall_back_to_muting_at_once(self):
        """B4: working out the fade-out channels fails: the group still
        unmutes and mutes the others at once, as before the feature."""
        with patch("app.api.program.hold_for_row", side_effect=RuntimeError("broken profile")):
            answer, at_once, held, later, _agents, _ = self.run_rows()
        self.assertTrue(answer["areas"]["mixer"]["ok"], answer)
        self.assertIn(mute(3), at_once)
        self.assertEqual(held, {})

    def test_one_held_log_per_advance(self):
        with self.assertLogs("mixer.controller", "INFO") as logs:
            self.run_rows()
        self.assertEqual(len([r for r in logs.output if "HELD channel=3" in r]), 1, logs.output)

    def test_the_audio_keys_stop_waits_for_its_fade(self):
        def stop(client):
            before = client.get("/state").json()["held_mutes"]["3"]
            time.sleep(0.2)
            client.post("/desktop/gaben/audio/stop")
            return before, client.get("/state").json()["held_mutes"]["3"]
        _answer, at_once, _held, later, _agents, (before, after) = self.run_rows(then=stop)
        self.assertGreaterEqual(after, before - 0.05, "a new fade started: still held to its end")
        self.assertEqual(later[len(at_once):], [mute(3)])


class WarningPageTests(unittest.TestCase):
    def test_the_page_warns_with_a_mute_now_key(self):
        root = Path(__file__).resolve().parents[1] / "app" / "static"
        html = (root / "index.html").read_text(encoding="utf-8")
        js = (root / "js" / "app.js").read_text(encoding="utf-8")
        css = (root / "css" / "app.css").read_text(encoding="utf-8")
        self.assertIn('id="held-open-banner"', html)
        self.assertIn("renderHeldOpen(state.data.held_open", js)
        self.assertIn("noch offen", js)
        self.assertIn("Jetzt stummschalten", js)
        self.assertIn('api("POST", `/channels/${ch}/mute`)', js, "the normal guarded path")
        self.assertIn("min-height: 44px", css.split(".held-open-line button {", 1)[1].split("}", 1)[0])


class ConfigLoadTests(unittest.TestCase):
    def test_bad_mixer_channels_in_config_yaml_are_logged_and_left_out(self):
        text = (
            "mixer:\n  max_channels: 4\n"
            "desktop_display:\n  enabled: true\n  profiles:\n"
            f"    gaben:\n      title: Missionsgaben\n      kind: audio\n      path: 'C:\\Musik\\gaben.mp3'\n"
            f"      target_ip: {MUSIC_PC}\n      fade: true\n      mixer_channels: [3, 'x', 0, true, 4000, 9]\n"
            f"    bild:\n      title: Bild\n      kind: image\n      path: 'C:\\b.png'\n"
            f"      target_ip: {MUSIC_PC}\n      mixer_channels: [2]\n"
        )
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.yaml"
            path.write_text(text, encoding="utf-8")
            with self.assertLogs("mixer.config", "WARNING") as logs:
                cfg = load_config(path)
        profiles = cfg.desktop_display.profiles
        self.assertEqual(profiles["gaben"].mixer_channels, [3, 9], "the service still starts")
        self.assertEqual(profiles["bild"].mixer_channels, [], "only audio keys")
        joined = "\n".join(logs.output)
        self.assertIn("invalid mixer_channels ['x', 0, True, 4000] ignored", joined)
        self.assertIn("not audio", joined)
        self.assertIn("[9] are not on the mixer", joined)


class ProfileFieldTests(unittest.TestCase):
    def test_editor_saves_and_checks_the_channels(self):
        body = {"id": "musik", "title": "Musik", "path": "C:\\Musik\\a.mp3", "target_ip": MUSIC_PC,
                "fade": True, "fade_seconds": 3}
        with app_client(config(None), env={"DESKTOP_AGENT_TOKEN": "t"}, max_channels=4) as (client, _f):
            ok = client.post("/desktop/profiles", json={**body, "mixer_channels": [4, 3, 3]})
            self.assertEqual(ok.status_code, 200, ok.text)
            listed = {p["id"]: p for p in client.get("/desktop/profiles").json()["profiles"]}
            self.assertEqual(listed["musik"]["mixer_channels"], [3, 4])
            bad = client.put("/desktop/profiles/musik", json={**body, "mixer_channels": [9]})
            self.assertEqual(bad.status_code, 400)
            self.assertIn("not on the mixer", bad.json()["reason"])
            image = client.post("/desktop/profiles", json={"id": "bild", "title": "Bild", "path": "C:\\b.png",
                                                           "target_ip": MUSIC_PC, "mixer_channels": [3]})
            self.assertEqual(image.status_code, 400)

    def test_page_has_the_field(self):
        root = Path(__file__).resolve().parents[1] / "app" / "static"
        html = (root / "index.html").read_text(encoding="utf-8")
        js = (root / "js" / "desktop.js").read_text(encoding="utf-8")
        self.assertIn('id="pf-mixer-channels"', html)
        self.assertIn("Mischpult-Kanal(e) dieser Audioquelle", html)
        self.assertIn("mixer_channels: mixerChannels", js)


if __name__ == "__main__":
    unittest.main()
