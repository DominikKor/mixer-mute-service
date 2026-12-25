"""Locked states of Channels and Mute Gruppen as the technician sees them
(app/static/js/mixer-lock.js), run in quickjs.

- The service's English reasons come out in German; unknown ones unchanged.
- A lock of everything (panic, no connection, stale link, service gone)
  comes first and is said once; single channels are listed on their own.
- A group key is lit only for what was observed (all muted / only the group
  open) and is locked exactly by the channels its command would send to.
- A locked mute key sends nothing (js/app.js toggleChannel).

Skips without quickjs; with REQUIRE_TK=1 (CI) a missing quickjs is an error.
"""

import json
import os
import re
import unittest
from pathlib import Path

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
JS = STATIC / "js"


def channel(muted=False, fader=700.0, reason=None, **extra):
    return {"name": "x", "muted": muted, "fader_value": fader, "safe": reason is None,
            "block_reason": reason, "always_on": False, "main_output": False, **extra}


def state(channels, enabled=True, connected=True, block_reason=None):
    return {"enabled": enabled, "mixer_connected": connected, "block_reason": block_reason,
            "channels": {str(k): v for k, v in channels.items()}}


@unittest.skipIf(quickjs is None, "needs quickjs")
class MixerLockTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval((JS / "mixer-lock.js").read_text(encoding="utf-8"))

    def call(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def fn(self, name, *args):
        return self.call(f"{name}({', '.join(json.dumps(a) for a in args)})")

    def test_reasons_in_german(self):
        cases = {
            "service disabled (panic)": "Panic: Senden gesperrt",
            "no mixer connection": "keine Verbindung zum Pult",
            "no data from mixer (link stale)": "keine aktuellen Pult-Daten",
            "fader value predates current session": "Faderwert von vor dem Neuverbinden",
            "mute state unknown": "Mute-Status unbekannt",
            "solo state unknown": "Solo-Status unbekannt",
            "no fader value known": "Faderwert unbekannt",
            "unsafe group operation": "nicht jeder Kanal sicher, nichts gesendet",
            "send failed: [Errno 32] Broken pipe": "Senden fehlgeschlagen",
            "service did not answer in time": "Dienst antwortet nicht",
            "VISCA camera 192.168.5.21 unreachable": "Kamera nicht erreichbar",
            "OBS did not name its program scene": "OBS nicht erreichbar",
            "Beamer did not answer in time": "Beamer nicht erreichbar",
            "something new": "something new",
        }
        for english, german in cases.items():
            self.assertEqual(self.fn("mixerReasonText", english), german, english)
        self.assertEqual(self.fn("mixerReasonDetails", [{"channel": 3, "reason": "mute state unknown"}]),
                         "Kanal 3: Mute-Status unbekannt")

    def test_every_reason_the_service_gives_is_translated(self):
        # Reasons the send path returns (app/safety.py, app/controller.py).
        safety = (STATIC.parent / "safety.py").read_text(encoding="utf-8")
        controller = (STATIC.parent / "controller.py").read_text(encoding="utf-8")
        reasons = set(re.findall(r'SafetyResult\(False, f?"([^"]+)"', safety))
        gate = controller[controller.index("def _global_block_reason"):]
        gate = gate[:gate.index("\n    def ")]
        reasons |= set(re.findall(r'return "([^"]+)"', gate))
        reasons |= {"unsafe group operation", "unknown group", "superseded", "invalid fader_hex"}
        self.assertIn("service disabled (panic)", reasons)
        reasons = {r.replace("{what}", w) for r in reasons for w in ("fader value", "mute state")}
        self.assertIn("no fader value known", reasons)
        for reason in reasons:
            self.assertNotEqual(self.fn("mixerReasonText", reason), reason, reason)

    def test_lock_of_everything_comes_first(self):
        ok = {1: channel(), 2: channel(reason="mute state unknown", muted=None)}
        self.assertIsNone(self.fn("mixerLock", state(ok), False))
        self.assertEqual(self.fn("mixerLock", state(ok), True)["kind"], "service")
        self.assertEqual(self.fn("mixerLock", state(ok, enabled=False), False)["kind"], "panic")
        self.assertEqual(self.fn("mixerLock", state(ok, connected=False), False)["kind"], "offline")
        stale = self.fn("mixerLock", state(ok, block_reason="no data from mixer (link stale)"), False)
        self.assertEqual((stale["kind"], stale["text"]), ("offline", "Keine aktuellen Pult-Daten"))
        # Under a lock of everything no single channel is listed again.
        self.assertEqual(self.fn("lockedChannels", state(ok, enabled=False), False), [])
        self.assertEqual(self.fn("lockedChannels", state(ok), False), [{"ch": 2, "reason": "Mute-Status unbekannt"}])
        self.assertEqual(self.fn("channelLockReason", state(ok, enabled=False), 1, False), "Panic aktiv")
        self.assertIsNone(self.fn("channelLockReason", state(ok), 1, False))

    def test_every_channel_locked_alike_is_one_lock(self):
        # Right after a reconnect, before the console's first state arrives.
        old = {ch: channel(reason="fader value predates current session") for ch in (1, 2, 3)}
        lock = self.fn("mixerLock", state(old), False)
        self.assertEqual((lock["kind"], lock["text"]), ("offline", "Alle Kanäle gesperrt"))
        self.assertEqual(self.fn("lockedChannels", state(old), False), [])
        self.assertEqual(self.fn("channelLockReason", state(old), 2, False), "Faderwert von vor dem Neuverbinden")
        # Mixed reasons: one line saying so; each strip keeps its own reason
        # (a toast never names another channel's reason).
        old[3] = channel(reason="no fader value known")
        lock = self.fn("mixerLock", state(old), False)
        self.assertEqual(lock["text"], "Alle Kanäle gesperrt (verschiedene Gründe)")
        self.assertIn("Faderwert unbekannt", lock["detail"])
        self.assertEqual(self.fn("channelLockReason", state(old), 3, False), "Faderwert unbekannt")
        self.assertEqual(self.fn("channelLockReason", state(old), 1, False), "Faderwert von vor dem Neuverbinden")
        self.assertEqual(self.fn("lockedChannels", state(old), False), [])
        # One channel free: listed one by one.
        old[3] = channel()
        self.assertIsNone(self.fn("mixerLock", state(old), False))
        self.assertEqual(len(self.fn("lockedChannels", state(old), False)), 2)

    def test_older_service_without_block_reason(self):
        old = {1: {"muted": False, "fader_value": 700, "safe": True},
               2: {"muted": None, "fader_value": 700, "safe": False},
               3: {"muted": False, "fader_value": None, "safe": False},
               4: {"muted": False, "fader_value": 700, "safe": False}}
        reasons = [self.fn("channelLockReason", state(old), ch, False) for ch in (1, 2, 3, 4)]
        self.assertEqual(reasons, [None, "Mute-Status unbekannt", "Faderwert unbekannt", "Kanal unsicher"])

    def test_group_keys_light_only_for_what_was_observed(self):
        chans = {1: channel(muted=True), 2: channel(muted=True), 3: channel(muted=False),
                 4: channel(muted=False, always_on=True), 5: channel(muted=False, main_output=True)}
        g = self.fn("groupKeyState", state(chans), [1, 2, 4], False)
        self.assertEqual((g["total"], g["muted"], g["all"], g["soloed"]), (2, 2, True, False))
        solo = self.fn("groupKeyState", state(chans), [3], False)
        self.assertTrue(solo["soloed"])           # 1, 2 muted; 4, 5 protected
        self.assertFalse(solo["all"])
        unknown = {1: channel(muted=None, reason="mute state unknown"), 2: channel(muted=True)}
        g = self.fn("groupKeyState", state(unknown), [1, 2], False)
        self.assertEqual((g["muted"], g["all"]), (1, False))   # an unknown channel never counts as muted

    def test_group_solo_counts_always_on_channels_of_the_group(self):
        # groups.js soloPersonChannels unmutes an "Immer an" channel of the
        # group (only the main output is left out): the Solo key shows and
        # locks by the same channels.
        chans = {1: channel(muted=False), 2: channel(muted=True, always_on=True), 3: channel(muted=True),
                 4: channel(muted=False, main_output=True)}
        g = self.fn("groupKeyState", state(chans), [1, 2, 4], False)
        self.assertFalse(g["soloed"])                      # 2 is muted: Solo would open it
        self.assertEqual(g["total"], 1)                    # Mute leaves 2 and 4 alone
        chans[2] = channel(muted=False, always_on=True)
        self.assertTrue(self.fn("groupKeyState", state(chans), [1, 2, 4], False)["soloed"])
        chans[2] = channel(muted=None, always_on=True, reason="mute state unknown")
        g = self.fn("groupKeyState", state(chans), [1, 2, 4], False)
        self.assertEqual(g["soloLocked"], [{"ch": 2, "reason": "Mute-Status unbekannt"}])
        self.assertEqual(g["muteLocked"], [])
        # The main output stays out: muted, it neither blocks nor unlights Solo.
        chans[2] = channel(muted=False, always_on=True)
        chans[4] = channel(muted=True, main_output=True, reason="mute state unknown")
        g = self.fn("groupKeyState", state(chans), [1, 2, 4], False)
        self.assertTrue(g["soloed"])
        self.assertEqual(g["soloLocked"], [])

    def test_group_keys_unknown_while_service_or_mixer_gone(self):
        chans = {1: channel(muted=True), 2: channel(muted=False)}
        self.assertFalse(self.fn("groupKeyState", state(chans), [1], False)["unknown"])
        self.assertTrue(self.fn("groupKeyState", state(chans), [1], True)["unknown"])
        self.assertTrue(self.fn("groupKeyState", state(chans, connected=False), [1], False)["unknown"])
        # Panic: the values are current, only sending is off.
        self.assertFalse(self.fn("groupKeyState", state(chans, enabled=False), [1], False)["unknown"])
        groups = (JS / "groups.js").read_text(encoding="utf-8")
        self.assertEqual(groups.count('${keys.unknown ? " unknown" : ""}'), 2)
        css = (STATIC / "css" / "devices.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"button\.person-key\.unknown \{[^}]*background: #4a4f57")   # grey, drawn without a filter

    def test_group_keys_are_locked_by_the_channels_they_would_send_to(self):
        chans = {1: channel(muted=False), 2: channel(muted=True),
                 3: channel(muted=None, reason="mute state unknown"),
                 4: channel(muted=True, reason="fader value predates current session")}
        # Group 1+4: Mute sends only to 1 (4 is seen muted): free. Solo mutes 3
        # and unmutes 4: locked by both.
        g = self.fn("groupKeyState", state(chans), [1, 4], False)
        self.assertEqual(g["muteLocked"], [])
        self.assertEqual(g["soloLocked"], [{"ch": 3, "reason": "Mute-Status unbekannt"},
                                           {"ch": 4, "reason": "Faderwert von vor dem Neuverbinden"}])
        # Group 2: Solo mutes 1 (free) and 3 (locked); 4 is seen muted already.
        g = self.fn("groupKeyState", state(chans), [2], False)
        self.assertEqual([e["ch"] for e in g["soloLocked"]], [3])
        # Group 3: both keys locked by its own channel.
        g = self.fn("groupKeyState", state(chans), [3], False)
        self.assertEqual([e["ch"] for e in g["muteLocked"]], [3])
        self.assertEqual([e["ch"] for e in g["soloLocked"]], [3])
        # Under panic the banner says it; the lists stay empty, lock is set.
        g = self.fn("groupKeyState", state(chans, enabled=False), [3], False)
        self.assertEqual((g["muteLocked"], g["soloLocked"], g["lock"]["kind"]), ([], [], "panic"))

    def test_obs_health_and_scene_state(self):
        down = {"ok": False, "reason": "OBS did not name its program scene", "program": None}
        self.assertEqual(self.fn("obsHealthText", down), "OBS nicht erreichbar – was live ist, ist unbekannt")
        self.assertEqual(self.fn("obsHealthText", {"ok": False, "reason": "OBS WebSocket password is required"}),
                         "OBS: Passwort fehlt oder ist falsch – was live ist, ist unbekannt")
        self.assertEqual(self.fn("obsHealthText", {"ok": False, "reason": "weird"}), "OBS: weird – was live ist, ist unbekannt")
        up = {"ok": True, "program": "Cam 1", "preview": "Cam 2"}
        self.assertEqual(self.fn("obsHealthText", up), "")
        self.assertEqual(self.fn("obsHealthText", None), "")       # the service itself is gone: its own banner
        self.assertEqual([self.fn("obsSceneState", up, s) for s in ("Cam 1", "Cam 2", "PC2")], ["live", "preview", None])
        self.assertEqual(self.fn("obsSceneState", down, "Cam 1"), "unknown")
        self.assertIsNone(self.fn("obsSceneState", None, "Cam 1"))
        self.assertIsNone(self.fn("obsSceneState", up, None))

    def test_obs_status_without_answer_is_unknown(self):
        # controls.js refreshObsStatus: the service did not answer, so the
        # camera cards show "OBS ?" rather than no badge (= not live).
        controls = (JS / "controls.js").read_text(encoding="utf-8")
        start = controls.index("async function refreshObsStatus()")
        self.js.eval("var OBS_STATUS = null; var ANSWER;"
                     "var document = { querySelector: function () { return {}; } };"
                     "function applyObsStatus() {}"
                     "function api() { return Promise.resolve(ANSWER); }")
        self.js.eval(controls[start:controls.index("\n}\n", start) + 3])
        def refresh(answer):
            self.js.eval(f"ANSWER = {json.dumps(answer)}; refreshObsStatus();")
            while self.js.execute_pending_job():
                pass
            return self.call('obsSceneState(OBS_STATUS, "Cam 1")')
        self.assertEqual(refresh({"ok": False, "status": 0, "data": {"reason": "service unreachable"}}), "unknown")
        self.assertEqual(self.call("obsHealthText(OBS_STATUS)"), "OBS: Dienst nicht erreichbar – was live ist, ist unbekannt")
        self.assertEqual(refresh({"ok": False, "status": 502, "data": None}), "unknown")
        self.assertEqual(refresh({"ok": True, "status": 200, "data": {"ok": True, "program": "Cam 1"}}), "live")

    def test_locked_mute_key_sends_nothing(self):
        app = (JS / "app.js").read_text(encoding="utf-8")
        body = app[app.index("async function toggleChannel(ch)"):]
        body = body[:body.index("\n}\n")]
        lock = body.index("channelLockReason(LAST_STATE, ch, STATE_STALE)")
        self.assertLess(lock, body.index("optimistic("))
        self.assertLess(lock, body.index('act("POST"'))
        self.assertIn("return;", body[lock:body.index("optimistic(")])



@unittest.skipIf(quickjs is None, "needs quickjs")
class FaderFineTests(unittest.TestCase):
    """js/channels.js: fine adjustment with the finger beside the strip (or Shift)."""

    def setUp(self):
        self.js = quickjs.Context()
        core = (JS / "core.js").read_text(encoding="utf-8")
        self.js.eval(re.search(r"(?m)^const FADER_MAX = .*;$", core).group(0))
        self.js.eval((JS / "channels.js").read_text(encoding="utf-8"))

    def fine(self, x, shift=False, was=False):
        # Cap centre at x = 141 (fader left 100 + cap at 41 px).
        return self.js.eval(f"faderFine(141, {x}, {json.dumps(shift)}, {json.dumps(was)})")

    def test_measured_from_the_cap_the_same_on_both_sides(self):
        self.assertFalse(self.fine(141))
        on = self.js.eval("FADER_FINE_ON_PX")
        for side in (1, -1):
            self.assertFalse(self.fine(141 + side * on))        # not yet
            self.assertTrue(self.fine(141 + side * (on + 1)))   # a finger's width beside the cap
        self.assertTrue(self.fine(141, True))                   # Shift
        self.assertLess(self.js.eval("FADER_FINE"), 0.5)

    def test_hysteresis(self):
        on, off = self.js.eval("FADER_FINE_ON_PX"), self.js.eval("FADER_FINE_OFF_PX")
        self.assertLess(off, on)
        middle = 141 + (on + off) // 2
        self.assertFalse(self.fine(middle, was=False))   # normal stays normal
        self.assertTrue(self.fine(middle, was=True))     # fine stays fine
        self.assertFalse(self.fine(141 - off, was=True))  # back near the cap: normal

    def test_switching_mode_mid_drag_never_jumps(self):
        # A drag as pointer moves (x, y): the fader only moves by the vertical
        # distance since the last move, scaled by the mode of that move.
        def drag(moves, start=500.0, travel=272.0):
            js = (f"(function () {{ var v = {start}, fine = false, y = {moves[0][1]}, out = [];"
                  f"  {json.dumps(moves)}.slice(1).forEach(function (m) {{"
                  f"    fine = faderFine(141, m[0], false, fine);"
                  f"    v = faderDragStep(v, m[1] - y, {travel}, fine); y = m[1]; out.push([v, fine]); }});"
                  f"  return JSON.stringify(out); }})()")
            return json.loads(self.js.eval(js))
        # Sideways only, in and out of fine mode: the value does not move.
        steps = drag([(141, 100), (300, 100), (141, 100), (0, 100), (141, 100)])
        self.assertEqual([round(v, 6) for v, _ in steps], [500.0] * 4)
        self.assertEqual([f for _, f in steps], [True, False, True, False])
        # Fast diagonal pull from the cap: stays normal up to the threshold, no
        # step larger than the vertical distance itself gives.
        steps = drag([(141, 100), (160, 120), (180, 140), (195, 160)])
        self.assertEqual([f for _, f in steps], [False, False, False])
        normal = 20 / 272.0 * 1000
        for before, (after, _) in zip([500.0] + [v for v, _ in steps], steps):
            self.assertAlmostEqual(before - after, normal, places=6)
        # Into fine mode: the next step is a fifth, not a jump.
        steps = drag([(141, 100), (141, 120), (300, 140)])
        self.assertAlmostEqual(steps[0][0] - steps[1][0], normal * 0.2, places=6)

if __name__ == "__main__":
    unittest.main()
