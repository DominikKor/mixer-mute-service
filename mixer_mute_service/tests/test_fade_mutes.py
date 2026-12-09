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

from app import fade_mutes
from app.config import Config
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

    def test_the_audio_keys_stop_waits_for_its_fade(self):
        def stop(client):
            before = client.get("/state").json()["held_mutes"]["3"]
            time.sleep(0.2)
            client.post("/desktop/gaben/audio/stop")
            return before, client.get("/state").json()["held_mutes"]["3"]
        _answer, at_once, _held, later, _agents, (before, after) = self.run_rows(then=stop)
        self.assertGreaterEqual(after, before - 0.05, "a new fade started: still held to its end")
        self.assertEqual(later[len(at_once):], [mute(3)])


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
