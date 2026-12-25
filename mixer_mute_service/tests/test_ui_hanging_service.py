"""A service that hangs: the keys lock and the notice appears in time.

The page's own code (requests of js/core.js, polls and refresh of js/app.js,
notice of js/shell.js) runs in quickjs with a virtual clock against a fake
browser: six connections, one of them held by the Bible's long poll, further
requests wait. Verifies, without presses and with a press every 1, 2.5 and
4 s, that the keys lock 11 s and the red notice 22 s after the service stopped
answering at the latest (as before the request queue); the same for a slow
service that hangs, one that loses its mixer while keys are pressed, and an
iPad that wakes up with dead requests; that a slow but working service never
locks anything; and that a read fails at its deadline wherever it is waiting.

Run from mixer_mute_service:  python -m tests.test_ui_hanging_service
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

JS = Path(os.environ.get("UI_JS_DIR") or Path(__file__).resolve().parents[1] / "app" / "static" / "js")

BROWSER = r"""
var NOW = 1000000, TIMERS = [], TID = 0;
Date.now = function () { return NOW; };
var performance = { now: function () { return NOW; } };
var console = { error: function (e) { ERRORS.push(String(e)); }, warn: function () {}, info: function () {} }, ERRORS = [];
function setTimeout(fn, ms) { TIMERS.push({ id: ++TID, at: NOW + Math.max(0, ms || 0), fn: fn }); return TID; }
function clearTimeout(id) { TIMERS = TIMERS.filter(function (t) { return t.id !== id; }); }
function nextTimer(until) {   // false: nothing left to do until then
  var t = TIMERS.reduce(function (a, b) { return !a || b.at < a.at || (b.at === a.at && b.id < a.id) ? b : a; }, null);
  if (!t || t.at > until) { NOW = Math.max(NOW, until); return false; }
  TIMERS.splice(TIMERS.indexOf(t), 1); NOW = Math.max(NOW, t.at); t.fn(); return true;
}
function AbortController() {
  var signal = this.signal = { aborted: false, on: [] };
  this.abort = function () { if (signal.aborted) return; signal.aborted = true; signal.on.forEach(function (f) { f(); }); };
}
// The service: MODE "ok" answers after DELAY ms, "hang" takes requests and never answers.
var MODE = "ok", DELAY = 20, MIXER = true, CONNECTIONS = 5, OPEN = [], WAITING = [], SENT = [];
var KEEP = [];   // quickjs 1.19 frees a waiting async function only a timer knows, and crashes
function data(path) {
  if (path === "/health") return { enabled: true, mixer_connected: MIXER, last_update_age_seconds: 1 };
  if (path === "/state") return { enabled: true, mixer_connected: MIXER, channels: { 3: { safe: MIXER } }, held_open: [] };
  return { ok: true };
}
function pump() { while (OPEN.length < CONNECTIONS && WAITING.length) WAITING.shift()(); }
function fetch(path, opt) {
  return new Promise(function (resolve, reject) {
    var over = false, me = { path: path };
    KEEP.push([opt, resolve, reject]);
    function end() { over = true; OPEN = OPEN.filter(function (o) { return o !== me; }); pump(); }
    function go() {
      if (over) return;   // given up while it waited
      OPEN.push(me); SENT.push(opt.method + " " + path);
      if (MODE === "hang") return;
      var answer = data(path);
      setTimeout(function () {
        if (over) return;
        end(); resolve({ ok: true, status: 200, json: function () { return Promise.resolve(answer); } });
      }, DELAY);
    }
    opt.signal.on.push(function () { if (!over) { end(); reject(new Error("aborted")); } });
    WAITING.push(go); pump();
  });
}
// The page around it
var ELS = {}, STATE_STALE = false, CONFIRMED_STATE = null, LAST_STATE = null, SERVICE_ENABLED = null, SEEN = {};
function element() { return { dataset: {}, hidden: true, attrs: {}, classList: { toggle: function () {} }, appendChild: function () {},
  addEventListener: function () {}, setAttribute: function (k, v) { this.attrs[k] = v; }, getAttribute: function (k) { return this.attrs[k]; } }; }
function $(id) { return ELS[id] || (ELS[id] = element()); }
var document = { hidden: false, createElement: element, addEventListener: function () {} };
var toast = function () {}, mixerReasonText = String, mixerReasonDetails = function () { return ""; }, fmtAge = String;
var renderDesktopProfiles = toast, renderCameraStreams = toast, renderBeamerState = toast, renderPowerOffConfig = toast;
var bootstrapPersonsFromBackend = toast, renderPersons = toast, renderHeldOpen = toast, noticeNewBuild = toast, renderPanic = toast;
function mark(name, on) { if (!on) delete SEEN[name]; else if (!(name in SEEN)) SEEN[name] = NOW; }
function renderChannels(state) { mark("lock", !state.channels["3"].safe); }
"""

PAGE = r"""
var shown = renderConnectionNotice;
renderConnectionNotice = function (info) { shown(info); mark("banner", !$("conn-banner").hidden); };
poll(function () { return refresh({ light: true }); }, 1000);
["/program/status", "/songs/live?have=a&rev=1", "/obs/status", "/media", "/lights", "/groups"].forEach(function (path, i) {
  poll(function () { return api("GET", path); }, [1500, 1500, 1500, 2000, 3000, 5000][i]); });
function press() { act("POST", "/channels/3/toggle", undefined, "Kanal 3"); }
function presses(ms) { press(); setTimeout(function () { presses(ms); }, ms); }
"""


def top_level(name: str, start: str, end: str | None = None) -> str:
    text = (JS / f"{name}.js").read_text(encoding="utf-8")
    first = text.index(start)
    return text[first:text.index(end, first) if end else len(text)]


def function_body(name: str, function: str) -> str:
    text = (JS / f"{name}.js").read_text(encoding="utf-8")
    start = re.search(rf"(?m)^(?:async )?function {function}\(", text).start()
    end = text.index("\n", start)
    return text[start:end + 1] if text[end - 1] == "}" else text[start:text.index("\n}\n", start) + 3]


class Page:
    """The page, running for a while against the fake browser."""

    def __init__(self, setup=""):
        self.js = js = quickjs.Context()
        js.eval(BROWSER + setup)
        core = (JS / "core.js").read_text(encoding="utf-8")
        parts = [function_body("core", name) for name in ("put", "putAttr") if f"function {name}(" in core]
        parts += [top_level("core", "const API_TIMEOUT_MS", "// Toasts: a message"),
                  function_body("app", "staleCopy"), top_level("app", "let refreshSeq", "// ---- A held mute"),
                  top_level("app", "const POLLS", "// ---- A new version"),
                  top_level("shell", "const CONN_STALE_SECONDS", "// ---- Hilfe: shortcuts")]
        # const and let of separate scripts are shared on the page, not in eval
        js.eval(re.sub(r"(?m)^(?:const|let) ", "var ", "\n".join(parts)) + PAGE)
        self.settle()

    def settle(self):
        while self.js.execute_pending_job():
            pass

    def run(self, seconds, js=""):
        if js:
            self.js.eval(js)
            self.settle()
        until = self.js.eval("NOW") + seconds * 1000
        while self.js.eval(f"nextTimer({until})"):
            self.settle()

    def get(self, js):
        return json.loads(self.js.eval(f"JSON.stringify({js})"))

    def seen_after(self, start):
        return {name: (at - start) / 1000 for name, at in self.get("SEEN").items()}


@unittest.skipIf(quickjs is None, "quickjs is not installed")
class HangingServiceTest(unittest.TestCase):
    LOCK_S, BANNER_S = 11.1, 22.2

    def check(self, page, start, note):
        start += page.get("DELAY")   # the last answers still come
        seen = page.seen_after(start)
        self.assertLessEqual(seen.get("lock", 999), self.LOCK_S, f"{note}: {seen}")
        self.assertLessEqual(seen.get("banner", 999), self.BANNER_S, f"{note}: {seen}")
        self.assertEqual(page.get("ERRORS"), [])

    def test_lock_and_notice_in_time_whatever_is_pressed(self):
        for delay in (20, 800):   # a quick and a slow service before it hangs
            for every in (None, 0.3, 1, 2.5, 4):
                page = Page(f"DELAY = {delay};")
                page.run(7.3)
                self.assertEqual(page.get("SEEN"), {})
                start = page.get("NOW")
                page.run(80, 'MODE = "hang";' + (f"presses({every * 1000});" if every else ""))
                self.check(page, start, f"press every {every} s, service {delay} ms")

    def test_presses_already_going_on_when_it_hangs(self):
        for every in (0.3, 1, 2.5, 4):
            page = Page("DELAY = 300;")
            page.run(6, f"presses({every * 1000});")
            start = page.get("NOW")
            page.run(80, 'MODE = "hang";')
            self.check(page, start, f"press every {every} s")

    def test_a_slow_service_that_works_locks_nothing(self):
        for delay in (800, 2000):
            for every in (None, 0.5, 1, 2.5):
                page = Page(f"DELAY = {delay};")
                page.run(60, f"presses({every * 1000});" if every else "")
                self.assertEqual(page.get("SEEN"), {}, f"press every {every} s, service {delay} ms")

    def test_a_lost_mixer_shows_while_keys_are_pressed(self):
        for delay, most in ((20, 1.5), (800, 6), (2000, 11)):
            for every in (0.5, 1, 2.5):
                page = Page(f"DELAY = {delay};")
                page.run(10, f"presses({every * 1000});")
                start = page.get("NOW")
                page.run(40, "MIXER = false;")
                seen = page.seen_after(start)
                self.assertLessEqual(seen.get("lock", 999), most, f"press every {every} s, service {delay} ms: {seen}")

    def test_waking_up_with_dead_requests(self):
        # The iPad slept: what was on the way never answers, its timers stood still. New requests work.
        for every in (None, 1, 2.5):
            page = Page()
            page.run(7.3)
            page.run(0.5, 'MODE = "hang"; pollNow();')
            page.run(0, "document.hidden = true; NOW += 3600e3; TIMERS.forEach(function (t) { t.at += 3600e3; });")
            start = page.get("NOW")
            page.run(30, 'MODE = "ok"; document.hidden = false; pollNow();' + (f"presses({every * 1000});" if every else ""))
            self.assertEqual(page.get("SEEN"), {}, f"press every {every} s")   # fresh and unlocked again
            self.assertLessEqual((page.get("refreshShownAt") - start) / 1000, 30)
            self.assertGreaterEqual(page.get("refreshShownAt"), page.get("NOW") - 2500)

    def test_a_read_fails_at_its_deadline_wherever_it_waits(self):
        page = Page()
        page.run(5)
        page.run(9.9, 'MODE = "hang"; var got = []; for (var i = 0; i < 9; i++) (function (i) { api("GET", "/x" + i)'
                      '.then(function (r) { got.push([NOW, r.ok, r.status, r.data.reason]); }); })(i);')
        self.assertEqual(page.get("got"), [])
        page.run(0.2)
        self.assertEqual(len(page.get("got")), 9)   # sent, ended for another, still in the queue: all at 10 s
        self.assertEqual(page.get("got")[8][1:], [False, 0, "service did not answer in time"])
        page.run(40, 'MODE = "ok";')
        self.assertEqual(page.get("[API_LOAD.leaving, API_LOAD.actions, API_LOAD.key]"), [0, 0, 0])   # nothing left over
        self.assertEqual(page.get("SEEN"), {})

    def test_a_running_song_is_live_state(self):
        page = Page()
        page.run(5, 'MODE = "hang";')
        self.assertTrue(page.get('[...API_LOAD.running].concat(API_LOAD.queue).filter(function (j) { return j.live; }).length >= 3'))
        self.assertEqual(page.get('["/songs/live?have=a&rev=1", "/songs/live"].map(function (p) { API_GETS.clear(); apiGet(p, 1); '
                                  'return [...API_LOAD.running].concat(API_LOAD.queue).pop().live; })'), [True, True])


if __name__ == "__main__":
    unittest.main()
