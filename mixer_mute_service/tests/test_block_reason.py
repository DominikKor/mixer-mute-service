"""Why a channel strip is locked (app/controller.py send_block_reason, GET
/state "block_reason"): the page shows the reason on the strip, so it must be
the same reason the send path would give, and None exactly when a toggle or
fader move would be sent."""

import asyncio
import tempfile
import time
import unittest
from pathlib import Path

from app.config import Config
from app.controller import Controller
from app.groups import GroupStore
from app.protocol import FrameEvent
from app.state import StateStore


class FakeLink:
    def __init__(self):
        self.connected = True
        self.session_epoch = time.monotonic() - 1
        self.stale = False
        self.sent = []

    def link_stale(self):
        return self.stale

    async def send(self, payload):
        self.sent.append(payload.hex())


class BlockReasonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.cfg = Config(mixer={"max_channels": 4}, safety={"group_send_delay_ms": 0})
        self.store = StateStore()
        self.link = FakeLink()
        self.ctl = Controller(self.cfg, self.store, self.link,
                              GroupStore(Path(self.tmp.name) / "g.json", self.cfg.valid_channels(), {}))

    def tearDown(self):
        self.tmp.cleanup()

    def reason(self, ch):
        async def run():
            return self.ctl.send_block_reason(ch, await self.store.get_channel(ch))
        return asyncio.run(run())

    def observe(self, ch, muted=False, fader_hex="1f14b643", solo=False):
        asyncio.run(self.store.apply_event(FrameEvent(ch, muted, fader_hex, solo=solo)))

    def toggle(self, ch):
        return asyncio.run(self.ctl.channel_toggle(ch))

    def test_fresh_channel_has_no_reason_and_is_sent(self):
        self.observe(2)
        self.assertIsNone(self.reason(2))
        self.assertTrue(self.toggle(2)["ok"])

    def test_reason_matches_what_the_send_path_refuses(self):
        cases = []
        self.assertEqual(self.reason(3), "no fader value known")      # never seen
        cases.append(3)
        self.observe(2)
        self.link.stale = True
        self.assertEqual(self.reason(2), "no data from mixer (link stale)")
        cases.append(2)
        for ch in cases:
            result = self.toggle(ch)
            self.assertFalse(result["ok"])
            self.assertEqual(result["reason"], self.reason(ch))
        self.assertEqual(self.link.sent, [])

    def test_global_reasons_come_first(self):
        self.observe(2)
        self.ctl.enabled = False
        self.assertEqual(self.reason(2), "service disabled (panic)")
        self.assertEqual(self.ctl.global_block_reason(), "service disabled (panic)")
        self.ctl.enabled = True
        self.link.connected = False
        self.assertEqual(self.reason(2), "no mixer connection")
        self.link.connected = True
        self.assertIsNone(self.ctl.global_block_reason())

    def test_values_from_before_a_reconnect_lock_the_strip(self):
        self.observe(2)
        self.link.session_epoch = time.monotonic() + 1   # a new link began after the value was seen
        self.assertEqual(self.reason(2), "fader value predates current session")

    def test_unknown_mute_state_locks_toggle_and_fader(self):
        # Fader and solo known, mute not: a toggle or fader move would rewrite the mute flag.
        asyncio.run(self.store.apply_event(FrameEvent(2, None, "1f14b643", solo=False)))
        self.assertEqual(self.reason(2), "mute state unknown")
        self.assertFalse(asyncio.run(self.ctl.channel_set_fader(2, 500.0))["ok"])

    def test_state_route_reports_the_reasons(self):
        from tests.helpers import app_client

        with app_client() as (client, _):
            data = client.get("/state").json()
        # No mixer on the safe test config: nothing is sent, and the page is told why.
        self.assertEqual(data["block_reason"], "no mixer connection")
        self.assertTrue(data["channels"])
        for entry in data["channels"].values():
            self.assertEqual(entry["block_reason"], "no mixer connection")
            self.assertFalse(entry["safe"])

if __name__ == "__main__":
    unittest.main()
