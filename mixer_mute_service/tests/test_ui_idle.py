"""An idle page does nothing, and a press never waits behind the polls.

Verifies: put()/putAttr()/putStyle() write only what is different; the request
queue of js/core.js (polls: at most four on the way, two of them other than
the live state; a key's request starts at once, also when its data is already
queued as a poll; a press ends a poll when every connection is taken, and that
poll is asked again; other polls wait for an action, but not longer than
API_POLL_WAIT_MS; a GET sent before an action is not shared with a caller
after it); a channel strip drawn again with the same state changes nothing,
and still shows a changed mute, fader or lock at once; a start no agent names
is looked for a few times only; camera players exist only in sight; folded
sections are polled again the moment they open.
The JS runs in quickjs (skipped where it is missing, an error in CI with
REQUIRE_TK=1).

Run from mixer_mute_service:  python -m tests.test_ui_idle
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

JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js"


def source(name: str) -> str:
    return (JS / f"{name}.js").read_text(encoding="utf-8")


def function_body(text: str, name: str) -> str:
    return re.search(rf"(?ms)^(?:async )?function {name}\(.*?^\}}\n", text).group(0)


def const_line(text: str, name: str) -> str:
    return re.search(rf"(?ms)^(?:const|let) {name} = .*?;[^\n]*\n", text).group(0)


CORE = source("core")

# A clock and requests the test answers by hand.
NETWORK = r"""
var NOW = 1000, TIMERS = [], SENT = [], OPEN = [];
Date.now = function () { return NOW; };
function setTimeout(fn, ms) { var t = { fn: fn, at: NOW + ms }; TIMERS.push(t); return t; }
function clearTimeout(t) { TIMERS = TIMERS.filter(function (x) { return x !== t; }); }
function advance(ms) {
  var end = NOW + ms;
  for (;;) {
    var due = TIMERS.filter(function (t) { return t.at <= end; }).sort(function (a, b) { return a.at - b.at; })[0];
    if (!due) break;
    NOW = due.at; clearTimeout(due); due.fn();
  }
  NOW = end;
}
function structuredClone(x) { return JSON.parse(JSON.stringify(x)); }
function AbortController() { this.abort = function () {}; }
function apiRequest(method, path, body, timeout, ctrl) {
  SENT.push(method + " " + path);
  return new Promise(function (resolve) {
    var open = { path: path, done: function (data) { resolve({ ok: true, status: 200, data: data || {} }); } };
    OPEN.push(open);
    if (ctrl) ctrl.abort = function () {
      SENT.push("ABORT " + path);
      OPEN.splice(OPEN.indexOf(open), 1);
      resolve({ ok: false, status: 0, data: {} });
    };
  });
}
function answer(path, data) {
  var i = OPEN.findIndex(function (r) { return r.path === path; });
  OPEN.splice(i, 1)[0].done(data);
}
function pollGet(path) { return apiBackground(function () { return api("GET", path); }); }
"""


@unittest.skipIf(quickjs is None, "quickjs not installed")
class RequestQueueTest(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(NETWORK)
        start = CORE.index("const API_TIMEOUT_MS")
        self.js.eval(CORE[start:CORE.index("function structuredCloneSafe")])
        self.js.eval(function_body(CORE, "structuredCloneSafe"))

    def run_js(self, code):
        self.js.eval(code)
        while self.js.execute_pending_job():
            pass

    def sent(self):
        return json.loads(self.js.eval("JSON.stringify(SENT)"))

    def test_other_polls_take_two_places_and_leave_the_live_state_room(self):
        self.run_js('["/lights", "/media", "/obs/status", "/groups"].forEach(pollGet);')
        self.assertEqual(self.sent(), ["GET /lights", "GET /media"])
        self.run_js('["/state", "/health", "/program/status"].forEach(pollGet);')
        self.assertEqual(self.sent()[2:], ["GET /state", "GET /health"])   # four on the way: full
        self.run_js('answer("/health");')
        self.assertEqual(self.sent()[4:], ["GET /program/status"])   # the live state before the others
        self.run_js('answer("/lights");')
        self.assertEqual(self.sent()[5:], ["GET /obs/status"])

    def test_a_press_starts_at_once(self):
        self.run_js('["/lights", "/media", "/state", "/health", "/groups"].forEach(pollGet);')
        self.run_js('api("POST", "/channels/3/toggle"); api("GET", "/bible/books");')
        self.assertEqual(self.sent()[4:], ["POST /channels/3/toggle", "ABORT /lights", "GET /bible/books"])

    def test_a_queued_poll_a_key_wants_starts_at_once_and_is_shared(self):
        self.run_js('["/lights", "/media", "/groups"].forEach(pollGet);')
        self.run_js('var got = null; api("GET", "/groups").then(function (r) { got = r.data; });')
        self.assertEqual(self.sent()[2:], ["GET /groups"])
        self.run_js('answer("/groups", { a: [1] }); answer("/lights"); answer("/media");')
        self.assertEqual(json.loads(self.js.eval("JSON.stringify(got)")), {"a": [1]})
        self.assertEqual(json.loads(self.js.eval("JSON.stringify([API_LOAD.live, API_LOAD.others, API_LOAD.queue.length])")), [0, 0, 0])

    def test_other_polls_wait_for_an_action_but_not_for_long(self):
        self.run_js('api("POST", "/program/next"); pollGet("/lights"); pollGet("/state");')
        self.assertEqual(self.sent(), ["POST /program/next", "GET /state"])   # the live state does not wait
        self.run_js("advance(700);")
        self.assertEqual(len(self.sent()), 2)
        self.run_js("advance(400);")   # an action that takes long holds nothing up
        self.assertEqual(self.sent()[2:], ["GET /lights"])

    def test_the_wait_ends_with_the_action(self):
        self.run_js('api("POST", "/program/next"); pollGet("/lights"); answer("/program/next");')
        self.assertEqual(self.sent()[1:], ["GET /lights"])

    def test_hanging_polls_do_not_stop_the_others(self):
        self.run_js('["/lights", "/media", "/groups"].forEach(pollGet); advance(1100);')
        self.assertEqual(self.sent()[2:], ["GET /groups"])
        self.run_js('pollGet("/state");')
        self.assertEqual(self.sent()[3:], ["GET /state"])

    def test_a_press_takes_a_connection_back_from_a_poll(self):
        self.run_js('["/lights", "/media", "/state", "/health"].forEach(pollGet); var got = null;')
        self.run_js('API_GETS.get("/lights").promise.then(function (r) { got = r; }); api("GET", "/bible/books");')
        self.run_js('api("POST", "/channels/3/toggle");')
        self.assertEqual(self.sent()[5:], ["ABORT /lights", "POST /channels/3/toggle"])
        self.assertEqual(self.js.eval("got"), None)   # its caller notices nothing
        self.run_js('answer("/channels/3/toggle");')
        self.assertEqual(self.sent()[7:], [])   # a place stays free for the next press
        self.run_js('answer("/bible/books");')
        self.assertEqual(self.sent()[7:], ["GET /lights"])   # asked again once there is room
        self.run_js('answer("/lights", { on: 1 }); answer("/media"); answer("/state"); answer("/health");')
        self.assertEqual(json.loads(self.js.eval("JSON.stringify(got)")), {"ok": True, "status": 200, "data": {"on": 1}})
        self.assertEqual(json.loads(self.js.eval(
            "JSON.stringify([API_LOAD.live, API_LOAD.others, API_LOAD.open, API_LOAD.running.size, API_LOAD.queue.length])")), [0] * 5)

    def test_the_reads_after_a_press_give_way_to_the_next(self):
        self.run_js('["/a", "/b", "/c", "/d", "/e", "/f"].forEach(function (p) { api("GET", p); });')
        self.assertEqual(self.sent(), ["GET /a", "GET /b", "GET /c", "GET /d", "GET /e"])   # /f: next in line
        self.run_js('api("POST", "/channels/3/mute");')
        self.assertEqual(self.sent()[5:], ["ABORT /a", "POST /channels/3/mute"])
        self.run_js('answer("/b");')
        self.assertEqual(self.sent()[7:], [])   # a place stays free for the next press
        self.run_js('api("POST", "/channels/4/mute"); answer("/c"); answer("/d");')
        self.assertEqual(self.sent()[7:], ["POST /channels/4/mute", "GET /f"])
        self.run_js('["/channels/3/mute", "/channels/4/mute"].forEach(function (p) { answer(p); });')
        self.assertEqual(self.sent()[9:], ["GET /a"])   # and every read gets its answer in the end

    def test_actions_are_never_ended(self):
        self.run_js('for (var i = 1; i < 8; i++) api("POST", "/channels/" + i + "/mute");')
        self.assertEqual(len(self.sent()), 7)
        self.assertNotIn("ABORT", " ".join(self.sent()))

    def test_with_room_a_press_ends_no_poll(self):
        self.run_js('["/lights", "/media", "/state", "/health"].forEach(pollGet); api("POST", "/channels/3/toggle");')
        self.assertNotIn("ABORT", " ".join(self.sent()))

    def test_after_an_action_the_state_is_asked_anew(self):
        self.run_js('pollGet("/state"); api("POST", "/channels/3/mute"); answer("/channels/3/mute");')
        self.run_js('api("GET", "/state");')
        self.assertEqual(self.sent().count("GET /state"), 2)
        self.run_js('answer("/state");')   # the old one ends: the new one stays shared
        self.run_js('api("GET", "/state");')
        self.assertEqual(self.sent().count("GET /state"), 2)


# Elements that count what is written to them.
COUNTING_DOM = r"""
var WRITES = 0;
function El(name) {
  this.name = name; this.kids = {}; this.attrs = {}; this.listeners = {};
  var props = { textContent: "", title: "", className: "", hidden: false, disabled: false, checked: false, innerHTML: "" };
  for (var p in props) (function (el, p, v) {
    Object.defineProperty(el, p, { get: function () { return v; }, set: function (n) { WRITES++; v = n; } });
  })(this, p, props[p]);
  this.dataset = new Proxy({}, { set: function (o, k, v) { WRITES++; o[k] = String(v); return true; },
                                 deleteProperty: function (o, k) { WRITES++; delete o[k]; return true; } });
  var css = {}, el = this;
  this.style = new Proxy({ getPropertyValue: function (n) { return css[n] || ""; },
    setProperty: function (n, v) { WRITES++; css[n] = v; }, removeProperty: function (n) { if (n in css) WRITES++; delete css[n]; } },
    { set: function (o, k, v) { WRITES++; o[k] = v; return true; } });
  var words = function () { return el.className.split(/\s+/).filter(Boolean); };
  this.classList = {
    contains: function (c) { return words().indexOf(c) >= 0; },
    toggle: function (c, on) { if (this.contains(c) !== on) el.className = on ? words().concat(c).join(" ") : words().filter(function (w) { return w !== c; }).join(" "); },
    remove: function () { WRITES++; for (var i = 0; i < arguments.length; i++) this.toggle(arguments[i], false); },
    add: function () { WRITES++; for (var i = 0; i < arguments.length; i++) this.toggle(arguments[i], true); },
  };
}
El.prototype.setAttribute = function (k, v) { WRITES++; this.attrs[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attrs ? this.attrs[k] : null; };
El.prototype.removeAttribute = function (k) { if (k in this.attrs) { WRITES++; delete this.attrs[k]; } };
El.prototype.querySelector = function (s) { if (s === "input" || s === "iframe") return this.kids[s] || null; return this.kids[s] || (this.kids[s] = new El(s)); };
El.prototype.closest = function (s) { return this.querySelector(s); };
var document = { activeElement: null };
"""


@unittest.skipIf(quickjs is None, "quickjs not installed")
class ChannelStripTest(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(COUNTING_DOM)
        desktop, channels, lock = source("desktop"), source("channels"), source("mixer-lock")
        for text, names in ((channels, ("FADER_CAP_PX", "STRIP_COLORS")), (CORE, ("FADER_MAX",)),
                            (lock, ("MIXER_REASON_TEXTS",))):
            for name in names:
                self.js.eval(const_line(text, name).replace("const ", "var ", 1))
        self.js.eval("""
          var CARDS = { 3: new El("card") }, TOGGLE_BUSY = new Set(), ALWAYS_ON_BUSY = new Set(), STATE_STALE = false;
          var CHANNEL_COLORS = { 3: "red" }, LAST_STATE = null;
          var FADERS = { 3: { el: new El("fader"), db: new El("db"), cap: new El("cap"), value: null, pending: null, holdUntil: 0, top: null } };
          function getChannelDisplayName(ch, name) { return name; }
          function escapeAttr(s) { return s; } function escapeHtml(s) { return s; }
          function fmtAge(a) { return a + " s"; }
          function strip(over) {
            var c = Object.assign({ name: "Pult", muted: false, solo: false, safe: true, fader_value: 500, always_on: false }, over);
            LAST_STATE = { enabled: true, mixer_connected: true, channels: { 3: c }, ...(over || {}).state };
            var before = WRITES; updateChannelCard(3, c); return WRITES - before;
          }""")
        for name in ("put", "putAttr", "putStyle", "faderToDb", "formatDb"):
            self.js.eval(function_body(CORE, name))
        for name in ("mixerReasonText", "mixerLock", "channelLockReason"):
            self.js.eval(function_body(lock, name))
        for name in ("faderBlockReason", "setFaderVisual", "endFaderDrag", "syncFader", "applyStripColor"):
            self.js.eval(function_body(channels, name))
        for name in ("ledTitle", "updateChannelCard"):
            self.js.eval(function_body(desktop, name))

    def test_the_same_state_again_writes_nothing(self):
        self.assertGreater(self.js.eval("strip({ fader_age_seconds: 1 })"), 0)
        self.assertEqual(self.js.eval("strip({ fader_age_seconds: 2 })"), 0)
        self.assertEqual(self.js.eval("strip({ fader_age_seconds: 3 })"), 0)

    def test_a_change_shows_at_once(self):
        self.js.eval("strip()")
        self.assertGreater(self.js.eval("strip({ muted: true })"), 0)
        key = 'CARDS[3].querySelector(".mute-key")'
        self.assertEqual(self.js.eval(f"{key}.className"), "mute-key on")
        self.assertEqual(self.js.eval(f'{key}.getAttribute("aria-pressed")'), "true")
        self.assertEqual(self.js.eval("CARDS[3].className"), "card muted")
        self.js.eval("strip({ muted: true, fader_value: 750 })")
        self.assertEqual(self.js.eval("FADERS[3].db.textContent"), "0.0 dB")

    def test_a_lock_shows_at_once_and_goes_again(self):
        self.js.eval("strip()")
        self.js.eval("strip({ state: { enabled: false } })")
        key = 'CARDS[3].querySelector(".mute-key")'
        self.assertEqual(self.js.eval(f"{key}.className"), "mute-key off locked")
        self.assertEqual(self.js.eval(f'{key}.getAttribute("aria-disabled")'), "true")
        self.assertEqual(self.js.eval(f"{key}.title"), "Gesperrt: Panic aktiv")
        self.assertEqual(self.js.eval("CARDS[3].className"), "card unmuted locked")
        self.assertTrue(self.js.eval('FADERS[3].el.classList.contains("disabled")'))
        self.js.eval("strip({ muted: null })")   # unknown state: locked, no colour
        self.assertEqual(self.js.eval(f"{key}.className"), "mute-key unk locked")
        self.assertEqual(self.js.eval(f"{key}.textContent"), "MUTE ?")
        self.js.eval("strip()")
        self.assertEqual(self.js.eval(f"{key}.className"), "mute-key off")

    def test_the_age_stays_in_the_tooltip_under_the_mouse(self):
        self.js.eval("CARDS[3]._pointed = true; strip({ fader_age_seconds: 7 })")
        self.assertEqual(self.js.eval('CARDS[3].querySelector(".led").title'), "sicher · Fader gelesen 7 s")


@unittest.skipIf(quickjs is None, "quickjs not installed")
class MediaAndCameraTest(unittest.TestCase):
    def test_a_start_nobody_names_is_not_asked_for_for_ever(self):
        media = source("media-dock")
        js = quickjs.Context()
        js.eval("""
          var ASKED = 0, LATER = null, PROGRAM_STATUS = { running: [{ start: "a--1", pc: "p" }, { start: "b--2", pc: "alt" }] };
          var MEDIA = { items: [], pcs: { alt: "old" }, soon: null, timer: 1, sought: new Map() };
          function $() { return {}; } function renderMediaRowDock() {} function renderMediaDesktopDock() {} function mediaTicker() {}
          function setTimeout(fn) { LATER = fn; return 1; }
          function askMedia() { ASKED++; }
          function turns(n) { for (var i = 0; i < n; i++) { renderMediaDock(); if (LATER) { var f = LATER; LATER = null; f(); } } }""")
        js.eval(const_line(media, "MEDIA_SOON_TRIES").replace("const ", "var ", 1))
        js.eval(function_body(media, "mediaUnknownStarts") + function_body(media, "renderMediaDock"))
        self.assertEqual(json.loads(js.eval("JSON.stringify(mediaUnknownStarts(PROGRAM_STATUS.running, [], MEDIA.pcs))")), ["a--1"])
        js.eval("turns(40)")
        self.assertEqual(js.eval("ASKED"), 5)
        js.eval('PROGRAM_STATUS = { running: [{ start: "c--3", pc: "p" }] }; turns(1)')   # a new start: at once again
        self.assertEqual(js.eval("ASKED"), 6)

    def test_a_camera_player_exists_only_in_sight(self):
        cameras = source("cameras")
        js = quickjs.Context()
        js.eval("""
          var LATER = null, FRAMES = 0;
          function setTimeout(fn) { LATER = fn; return 1; } function clearTimeout(t) { if (t) LATER = null; }
          var document = { fullscreenElement: null, createElement: function () { return { remove: function () { FRAMES--; view.frame = null; } }; } };
          var view = { dataset: { playerCamera: "cam 1", playerTitle: "Cam1 live" }, frame: null,
            querySelector: function () { return this.frame; }, append: function (f) { FRAMES++; this.frame = f; } };
          function later() { var f = LATER; LATER = null; if (f) f(); }""")
        js.eval(const_line(cameras, "CAMERA_PLAYER_KEEP_MS").replace("const ", "var ", 1))
        js.eval(function_body(cameras, "cameraPlayerUrl") + function_body(cameras, "setCameraPlayer"))
        js.eval("function cameraEcoOf() { return false; } function applyCameraEco() {}")
        js.eval("setCameraPlayer(view, true); setCameraPlayer(view, true);")
        self.assertEqual(js.eval("FRAMES"), 1)   # one player per camera
        self.assertEqual(js.eval("view.frame.src"), "/camera-player.html?cam=cam%201")
        js.eval("setCameraPlayer(view, false); setCameraPlayer(view, true); later();")
        self.assertEqual(js.eval("FRAMES"), 1)   # only just out of sight: kept
        js.eval("setCameraPlayer(view, false); document.fullscreenElement = view.frame; later();")
        self.assertEqual(js.eval("FRAMES"), 1)   # full screen: kept
        js.eval("document.fullscreenElement = null; later();")
        self.assertEqual(js.eval("FRAMES"), 0)

    def test_sparbild_is_the_default_only_on_the_streaming_pc(self):
        cameras = source("cameras")
        js = quickjs.Context()
        js.eval(function_body(cameras, "cameraEcoWanted") + function_body(cameras, "cameraPlayerUrl"))
        for stored, this_pc, want in ((None, True, True), (None, False, False), ("0", True, False), ("1", False, True)):
            self.assertEqual(js.eval(f"cameraEcoWanted({json.dumps(stored)}, {json.dumps(this_pc)})"), want)
        self.assertEqual(js.eval('cameraPlayerUrl("a", true)'), "/camera-player.html?cam=a&eco=1")

    def test_a_moved_camera_runs_at_full_motion_and_goes_back(self):
        cameras = source("cameras")
        js = quickjs.Context()
        js.eval(const_line(cameras, "CAMERA_SMOOTH_MS").replace("const ", "var ", 1) + """
          var TIMERS = {}, N = 0, SENT = [], STORE = null, CAMERA_THIS_PC = true, CAMERA_SMOOTH = new Map(), CAMERA_ECO_KEY = "k";
          function setTimeout(fn) { TIMERS[++N] = fn; return N; } function clearTimeout(t) { delete TIMERS[t]; }
          function RTCRtpScriptTransform() {} var location = { origin: "o" }, KEY = { attrs: {} };
          function $() { return KEY; } function put(el, k, v) { el[k] = v; } function putAttr(el, k, v) { el.attrs[k] = v; }
          function storeGet() { return STORE; } function storeSet(k, v) { STORE = v; }
          function view(cam) { return { dataset: { playerVisca: cam }, querySelector: function () {
            return { contentWindow: { postMessage: function (m) { SENT.push(cam + ":" + m.cameraEco); } } }; } }; }
          var VIEWS = [view("cam1"), view("cam2")], document = { querySelectorAll: function () { return VIEWS; } };
          function sent() { var s = SENT.join(" "); SENT = []; return s; }""")
        for name in ("cameraEcoWanted", "cameraEcoPossible", "cameraEcoOf", "applyCameraEco", "toggleCameraEco", "cameraSmooth"):
            js.eval(function_body(cameras, name))
        js.eval('cameraSmooth("cam1"); cameraSmooth("cam1");')
        self.assertEqual(js.eval("sent()"), "cam1:false cam2:true")   # only the moved one, told once
        self.assertEqual(js.eval("Object.keys(TIMERS).length"), 1)    # counted from the last command
        js.eval("Object.values(TIMERS)[0]()")
        self.assertEqual(js.eval("sent()"), "cam1:true cam2:true")
        js.eval("toggleCameraEco()")
        self.assertEqual(json.loads(js.eval("JSON.stringify([sent(), STORE, KEY.attrs['aria-pressed']])")),
                         ["cam1:false cam2:false", "0", "false"])
        for name in ("sendCameraMove", "pressCameraPreset", "recallCameraPresetNumber"):
            self.assertIn("cameraSmooth(", function_body(cameras, name))

    def test_sparbild_passes_whole_pictures_only(self):
        player = (JS.parent / "camera-player.html").read_text(encoding="utf-8")
        start = player.index("  function keepKeyFrames() {")
        js = quickjs.Context()
        js.eval(player[start:player.index("\n  }\n", start) + 5] + """
          var NOW = 1000, OUT = [], SAID = [], T, onmessage, onrtctransform; Date.now = function () { return NOW; };
          function postMessage(m) { SAID.push(m); }
          function TransformStream(t) { T = t; }
          keepKeyFrames();
          onrtctransform({ transformer: { options: { eco: true }, readable: { pipeThrough: function () {
            return { pipeTo: function () { return { catch: function () {} }; } }; } } } });
          function feed(s) { OUT = []; for (var i = 0; i < s.length; i++) { NOW += 100;
            T.transform({ type: s[i] === "K" ? "key" : "delta", n: s[i] }, { enqueue: function (f) { OUT.push(f.n); } }); } return OUT.join(""); }""")
        self.assertEqual(js.eval('feed("KabcKde")'), "KK")
        js.eval("onmessage({ data: false })")
        self.assertEqual(js.eval('feed("abKcdKe")'), "KcdKe")   # nothing that builds on a missing picture
        js.eval("onmessage({ data: true })")
        self.assertEqual(js.eval('feed("abKcd")'), "K")
        js.eval("onmessage({ data: false })")
        self.assertEqual(js.eval('feed("ab")'), "")
        js.eval("onmessage({ data: true })")
        self.assertEqual(js.eval('feed("K" + "a".repeat(50) + "KbcK")'), "KKbcK")   # key frames too rare: full motion
        self.assertEqual(js.eval("SAID.join()"), "rare")


class WiringTest(unittest.TestCase):
    def test_weiter_and_zurueck_step_the_song_while_a_row_starts(self):
        cue = function_body(source("program"), "updateProgramCue")
        self.assertIn('put(go, "disabled", weiter.step === "end" || (PROGRAM_BUSY.size > 0 && !programSongStep(weiter)));', cue)
        self.assertIn('put(backKey, "disabled", back.step === "none" || (PROGRAM_BUSY.size > 0 && !programSongStep(back)));', cue)

    def test_folded_sections_are_up_to_date_when_they_open(self):
        app, main = source("app"), source("main")
        self.assertIn("if (opened) pollNow();", function_body(app, "setSectionOpen"))
        self.assertIn("pollNow();", function_body(source("stage"), "setStage"))
        self.assertIn('sectionShown("channels") ? loadChannelColors()', main)
        self.assertIn('sectionShown("channels") ? loadChannelViews()', main)

    def test_the_mixer_state_does_not_wait_for_the_slow_lists(self):
        app = source("app")
        state = function_body(app, "refreshState")
        self.assertIn('api("GET", "/state")', state)
        for path in ("/desktop/profiles", "/camera-streams", "/beamer/state", "/power/off-config"):
            self.assertNotIn(path, state)
            self.assertIn(path, function_body(app, "refreshSlow"))

    def test_polls_go_through_the_queue(self):
        self.assertIn("await apiBackground(job.fn)", source("app"))
        self.assertIn('apiBackground(() => api("GET", "/media"))', source("media-dock"))

    def test_nothing_held_open_for_a_hidden_page(self):
        self.assertIn("while (document.hidden)", function_body(source("bible"), "followBibleLive"))


if __name__ == "__main__":
    unittest.main()
