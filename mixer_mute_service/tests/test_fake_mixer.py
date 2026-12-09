"""tools/fake_mixer.py (used by tools/run_local_test.py for browser checks)
must speak the same frames as the real console: its dump is read by the
service's own parser, and the service's commands change its state."""

import asyncio
import unittest

from app.protocol import SUBSCRIBE_HANDSHAKE_HEX, StreamBuffer, build_bus_command, build_mute_command
from tools.fake_mixer import MixerState, drop_clients, serve

BUSES = [(17, "8001"), (18, "8301"), (19, "8401"), (20, "ff01")]


async def exchange(payload: bytes, state=None) -> dict:
    server, _ = await serve(port=0, state=state)
    port = server.sockets[0].getsockname()[1]
    reader, writer = await asyncio.open_connection("127.0.0.1", port)
    try:
        writer.write(payload)
        await writer.drain()
        data = await asyncio.wait_for(reader.read(65536), 2)
        while True:
            try:
                data += await asyncio.wait_for(reader.read(65536), 0.2)
            except asyncio.TimeoutError:
                break
    finally:
        writer.close()
        server.close()
    events = StreamBuffer(buses=BUSES, max_input=16).feed(data)
    return {e.channel: (e.muted, e.fader_hex, e.solo) for e in events}


class FakeMixerTests(unittest.TestCase):
    def test_dump_is_readable_and_complete(self):
        state = asyncio.run(exchange(bytes.fromhex(SUBSCRIBE_HANDSHAKE_HEX)))
        self.assertEqual(sorted(state), list(range(1, 21)))
        self.assertTrue(all(v[0] is not None and v[1] is not None for v in state.values()))

    def test_commands_change_the_next_dump(self):
        state = asyncio.run(exchange(
            build_mute_command(4, True, "00003944")
            + build_mute_command(1, False, "00004844", solo=True)
            + build_bus_command("8401", True, "00002244")
            + bytes.fromhex(SUBSCRIBE_HANDSHAKE_HEX)))
        self.assertEqual(state[4], (True, "00003944", False))
        self.assertEqual(state[1], (False, "00004844", True))
        self.assertEqual(state[19], (True, "00002244", False))


class FakeMixerFaultTests(unittest.TestCase):
    """The faults tools/run_local_test.py switches with /_fake/mixer/...: the
    page's locked states can only be checked if they really lock."""

    def test_strange_field_makes_the_channel_unknown(self):
        state = MixerState.default()
        state.strange.add(3)
        seen = asyncio.run(exchange(bytes.fromhex(SUBSCRIBE_HANDSHAKE_HEX), state))
        self.assertEqual(seen[3], (None, None, None))
        self.assertIsNotNone(seen[2][1])

    def test_silent_console_sends_no_dump(self):
        state = MixerState.default()
        state.silent = True

        async def run():
            server, _ = await serve(port=0, state=state)
            port = server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            writer.write(bytes.fromhex(SUBSCRIBE_HANDSHAKE_HEX))
            await writer.drain()
            with self.assertRaises(asyncio.TimeoutError):
                await asyncio.wait_for(reader.read(65536), 0.3)
            writer.close()
            server.close()
        asyncio.run(run())

    def test_offline_console_drops_and_refuses(self):
        state = MixerState.default()

        async def run():
            server, _ = await serve(port=0, state=state)
            port = server.sockets[0].getsockname()[1]
            reader, writer = await asyncio.open_connection("127.0.0.1", port)
            await asyncio.sleep(0.05)
            state.offline = True
            self.assertEqual(drop_clients(state), 1)
            self.assertEqual(await asyncio.wait_for(reader.read(10), 1), b"")   # closed
            reader2, writer2 = await asyncio.open_connection("127.0.0.1", port)
            self.assertEqual(await asyncio.wait_for(reader2.read(10), 1), b"")  # refused at once
            writer.close()
            writer2.close()
            server.close()
        asyncio.run(run())


if __name__ == "__main__":
    unittest.main()
