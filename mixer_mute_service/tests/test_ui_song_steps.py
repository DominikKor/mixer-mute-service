"""Quick presses through a song on the page and the phone (js/songs.js,
js/program.js, js/remote-songs.js).

Verifies: a press changes the live song at once, before the service has
answered; the page's idea of a step is the service's (_plan_next,
_plan_prev); quick presses are sent one after the other, each with the
state it was pressed from; a refused press, one no screen took, or one
without an answer drops the steps after it (with a message) and the page is
back at what the service last said, but "Schwarz" and "Aus" still go out,
a jump to a slide only while its song is on screen; a refused "show" never
takes the live song off the page; no more than a few presses wait; a press whose
result the page cannot know locks the keys until the answer; a screen that
is still busy ("pending") is not reported as failed but asked for later;
Weiter in the song goes out while a row is still starting, and quick
presses never run on into the next row. The phone the same, never past
black. The live previews are drawn only when their slide, look or size
changed (js/slide-render.js). The JS parts run in quickjs (skipped where it is missing, an error
in CI with REQUIRE_TK=1).

Run from mixer_mute_service:  python -m tests.test_ui_song_steps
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
SONGS_JS = (JS / "songs.js").read_text(encoding="utf-8")
PROGRAM_JS = (JS / "program.js").read_text(encoding="utf-8")
SCREENS_JS = (JS / "song-screens.js").read_text(encoding="utf-8")
PHONE_JS = (JS / "remote-songs.js").read_text(encoding="utf-8")
SLIDE_JS = (JS / "slide-render.js").read_text(encoding="utf-8")


def between(source: str, start: str, end: str) -> str:
    return source[source.index(start):source.index(end, source.index(start))]


def function_body(source: str, name: str) -> str:
    return re.search(rf"(?:async )?function {name}\(.*?\n\}}\n", source, re.S).group(0)


STUBS = """
var NOW = 10000, TOASTS = [], TIMERS = [], RENDERS = 0, ASKED = 0, SENT = [], ANSWERS = [];
var performance = { now() { return NOW; } };
function setTimeout(fn, ms) { TIMERS.push({ fn, ms, on: true }); return TIMERS.length; }
function clearTimeout(id) { if (TIMERS[id - 1]) TIMERS[id - 1].on = false; }
function toast(text) { TOASTS.push(text); }
function answer(status, data) { ANSWERS.shift()({ ok: status >= 200 && status < 300, status, data }); }
"""

PAGE_STUBS = STUBS + """
function api(method, path, body, options) { SENT.push({ path, body }); return new Promise(done => ANSWERS.push(done)); }
function renderSongLive() { RENDERS++; }
async function refreshSongLive() { ASKED++; }
async function refreshProgramState() {}
function songDisplaySlides(song) { return song.slides; }
function songScreenName(screen) { return screen.ip; }
function songScreenReason(reason) { return reason; }
var SONG = { id: "a.foil", slides: [1, 2, 3], layout_rev: 1 };
var SONG_SETTINGS = {}, SONG_BUSY = false, SONG_LIVE_STEPS = 0;
function songLiveRev() { return { rev: SONG_LIVE.song.layout_rev }; }
var SONG_LIVE = { song_id: "a.foil", slide: 0, blank: false, song: SONG, screens: [] };
function live(slide, blank, more) { return { ok: true, song_id: "a.foil", slide, blank, song: SONG, screens: [], ...more }; }
var PROGRAM_BUSY = new Set(), STARTED = [];
var WEITER = null;
function programWeiter() {
  return WEITER || (SONG_LIVE.blank && SONG_LIVE.slide >= 2 ? { step: "row", key: "row:b" } : { step: "slide", key: songStepKey() });
}
function programZurueck() { return { step: "slide", key: songStepKey() }; }
function startProgram(key) { STARTED.push(key); }
function $(id) { return id; }
"""


def script(source: str) -> str:
    """Top-level const / let as var: seen by later eval calls."""
    return re.sub(r"^(const|let) ", "var ", source, flags=re.M)


class JsCase(unittest.TestCase):
    source = ""

    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(script(self.source))

    def run_js(self, code):
        self.js.eval(code + ";0")
        while self.js.execute_pending_job():
            pass

    def get(self, code):
        return json.loads(self.js.eval(f"JSON.stringify({code})"))


@unittest.skipIf(quickjs is None, "quickjs not installed")
class PageTest(JsCase):
    source = (PAGE_STUBS + between(SONGS_JS, "const SONG_QUEUE = {", '$("song-next-btn").addEventListener')
              + between(SCREENS_JS, "function songScreensFailedText", "// ---- Liedanzeige: where")
              + function_body(PROGRAM_JS, "programSongStep")
              + between(PROGRAM_JS, "const PROGRAM_ROW_GUARD_MS", "// ---- Zurück: the mirror")
              + function_body(PROGRAM_JS, "programZurueckGo"))

    def state(self):
        return self.get("[SONG_LIVE.slide, !!SONG_LIVE.blank]")

    def test_shows_the_slide_before_the_answer(self):
        self.run_js("songNext()")
        self.assertEqual(self.state(), [1, False])
        self.assertGreaterEqual(self.get("RENDERS"), 1)
        self.assertEqual(self.get("SENT"), [{"path": "/songs/next", "body": {"expected_step": "song:a.foil:0:0"}}])
        self.assertFalse(self.get("SONG_BUSY"))   # the keys stay on
        self.run_js("answer(200, live(1, false))")
        self.assertEqual(self.state(), [1, False])
        self.assertFalse(self.get("songStepsPending()"))

    def test_quick_presses_go_out_in_order_and_none_is_lost(self):
        self.run_js("songNext(); songNext(); songPrev()")
        self.assertEqual(self.state(), [1, False])
        self.assertEqual(self.get("SENT.length"), 1)   # one at a time: they cannot overtake each other
        self.run_js("answer(200, live(1, false))")
        self.assertEqual(self.state(), [1, False])
        self.run_js("answer(200, live(2, false))")
        self.assertEqual(self.state(), [1, False])   # never back to a slide in between
        self.run_js("answer(200, live(1, false))")
        self.assertEqual([(p["path"], p["body"]["expected_step"]) for p in self.get("SENT")], [
            ("/songs/next", "song:a.foil:0:0"), ("/songs/next", "song:a.foil:1:0"), ("/songs/prev", "song:a.foil:2:0")])
        self.assertEqual(self.state(), [1, False])
        self.assertEqual(self.get("TOASTS"), [])

    def test_steps_as_the_service_steps(self):
        for path, slide, blank, want in [
                ("next", 0, False, [1, False]), ("next", 1, True, [1, False]), ("next", 2, False, [2, True]),
                ("next", 2, True, [2, True]), ("prev", 2, True, [2, False]), ("prev", 1, False, [0, False]),
                ("back", 0, False, [0, False]), ("back", 1, True, [1, False])]:
            with self.subTest(path=path, slide=slide, blank=blank):
                got = self.get(f"songAhead('/x/{path}', {{}}, {{song: SONG, song_id: 'a.foil', slide: {slide},"
                               f" blank: {json.dumps(blank)}}}, 3)")
                self.assertEqual([got["slide"], got["blank"]], want)

    def test_no_screen_took_it(self):
        self.run_js("songNext(); songNext(); songNext()")
        self.run_js("answer(502, {ok: false, reason: 'down', screens: [{ip: 'x', ok: false, reason: 'down'}]})")
        self.assertEqual(self.state(), [0, False])   # the page claims no slide that is nowhere
        self.assertEqual(self.get("SENT.length"), 1)   # the others are dropped
        self.assertFalse(self.get("songStepsPending()"))
        self.assertEqual(self.get("TOASTS"), ["2 weitere Eingaben wurden nicht ausgeführt", "Lied: x: down"])
        self.assertEqual(self.get("ASKED"), 1)

    def test_goes_back_to_the_last_slide_a_screen_took(self):
        self.run_js("songNext(); songNext()")
        self.run_js("answer(200, live(1, false))")
        self.run_js("answer(502, {ok: false, reason: 'down', screens: []})")
        self.assertEqual(self.state(), [1, False])

    def test_another_device_was_quicker(self):
        self.run_js("songNext(); songNext()")
        self.run_js("answer(409, {...live(2, true), ok: false, code: 'stale'})")
        self.assertEqual(self.state(), [2, True])
        self.assertEqual(self.get("SENT.length"), 1)
        self.assertEqual(self.get("TOASTS"), ["Eine weitere Eingabe wurde nicht ausgeführt"])

    STALE = "answer(409, {...live(2, false), ok: false, code: 'stale'})"

    def test_refused_show_keeps_the_live_song(self):
        for status, reason in ((404, "unknown song"), (409, "song library not loaded"), (400, "no such slide")):
            with self.subTest(reason=reason):
                self.setUp()
                self.run_js("songAction('/songs/show', {song_id: 'weg.foil', slide: 0})")
                self.run_js(f"answer({status}, {{ok: false, reason: {json.dumps(reason)}, song_id: 'weg.foil'}})")
                self.assertEqual(self.get("[SONG_LIVE.song_id, SONG_LIVE.slide, !!SONG_LIVE.song]"), ["a.foil", 0, True])
                self.assertEqual((self.get("ASKED"), self.get("SONG_BUSY")), (1, False))   # asks what is on screen
                self.assertEqual(self.get("TOASTS"), [f"Lied: {reason}"])

    def test_black_is_sent_after_a_refused_step(self):
        self.run_js("songNext(); songBlankToggle()")
        self.run_js(self.STALE)
        self.assertEqual(self.get("SENT[1]")["path"], "/songs/blank")
        self.assertEqual(self.state(), [2, True])   # black over the slide the phone went to
        self.run_js("answer(200, live(2, true))")
        self.assertEqual((self.state(), self.get("TOASTS")), ([2, True], []))
        self.assertFalse(self.get("songStepsPending()"))

    def test_black_and_off_are_sent_whatever_went_wrong(self):
        for failed in ("answer(502, {ok: false, reason: 'down', screens: []})", "answer(0, {reason: 'weg'})", self.STALE):
            with self.subTest(failed=failed):
                self.setUp()
                self.run_js("songNext(); songNext(); songBlankToggle(); songAction('/songs/hide')")
                self.run_js(failed)
                self.assertTrue(self.get("SONG_BUSY"))   # "Aus" still waits
                self.run_js(failed)
                self.assertEqual([p["path"] for p in self.get("SENT")], ["/songs/next", "/songs/blank", "/songs/hide"])
                self.assertIn("Eine weitere Eingabe wurde nicht ausgeführt", self.get("TOASTS"))
                self.run_js("answer(200, {ok: true, song_id: null, slide: 0, blank: false, song: null, screens: []})")
                self.assertEqual(self.get("[SONG_LIVE.song_id, SONG_BUSY]"), [None, False])

    def test_back_from_black_shows_the_slide_that_is_live(self):
        self.run_js("songNext(); songBlankToggle(); songBlankToggle()")
        self.run_js(self.STALE)
        self.assertEqual(self.state(), [2, False])
        self.run_js("answer(200, live(2, true))")
        self.assertEqual(self.get("SENT[2]"), {"path": "/songs/show", "body": {"song_id": "a.foil", "slide": 2, "rev": 1}})

    def test_jump_goes_out_while_its_song_is_on_screen(self):
        jump = "songNext(); songAction('/songs/show', {song_id: 'a.foil', slide: 0, rev: 1})"
        self.run_js(jump)
        self.run_js(self.STALE)
        self.assertEqual((self.get("SENT[1].body.slide"), self.state(), self.get("TOASTS")), (0, [0, False], []))
        for failed in ("answer(409, {...live(1, false), song_id: 'b.foil', ok: false, code: 'stale'})",   # another song now
                       "answer(0, {reason: 'weg'})"):   # nobody knows
            with self.subTest(failed=failed):
                self.setUp()
                self.run_js(jump)
                self.run_js(failed)
                self.assertEqual(self.get("SENT.length"), 1)
                self.assertIn("Eine weitere Eingabe wurde nicht ausgeführt", self.get("TOASTS"))

    def test_another_song_is_sent_after_a_refused_step(self):
        self.run_js("songNext(); songAction('/songs/show', {song_id: 'b.foil', slide: 0})")
        self.run_js(self.STALE)
        self.assertEqual(self.get("SENT[1].body.song_id"), "b.foil")
        self.assertTrue(self.get("SONG_BUSY"))

    def test_no_answer(self):
        self.run_js("songNext()")
        self.run_js("answer(0, {reason: 'service unreachable'})")
        self.assertEqual(self.state(), [0, False])
        self.assertEqual(self.get("ASKED"), 1)

    def test_only_a_few_presses_wait(self):
        self.run_js("SONG.slides = [1,2,3,4,5,6,7,8,9]; for (let i = 0; i < 6; i++) songNext()")
        self.assertEqual(self.state(), [4, False])
        self.assertEqual(len(self.get("TOASTS")), 2)

    def test_unknown_result_waits_for_the_answer(self):
        self.run_js("songAction('/songs/show', {song_id: 'b.foil', slide: 0}); songNext()")
        self.assertTrue(self.get("SONG_BUSY"))
        self.assertEqual(self.state(), [0, False])
        self.assertEqual(self.get("SENT.length"), 1)
        self.run_js("answer(200, {ok: true, song_id: 'b.foil', slide: 0, blank: false, song: SONG, screens: []})")
        self.assertFalse(self.get("SONG_BUSY"))
        self.assertEqual(self.get("SONG_LIVE.song_id"), "b.foil")

    def test_says_when_the_answer_takes_long(self):
        self.run_js("songNext(); TIMERS[0].fn()")
        self.assertTrue(self.get("SONG_QUEUE.late"))
        self.run_js("answer(200, live(1, false))")
        self.assertFalse(self.get("SONG_QUEUE.late"))

    def test_busy_screen_is_asked_for_later(self):
        self.assertEqual(self.get("songScreensFailedText([{ip: 'x', ok: null}, {ip: 'y', ok: false, reason: 'r'}])"), "y: r")
        self.run_js("songNext()")
        self.run_js("answer(200, live(1, false, {pending: ['x'], screens: [{ip: 'x', ok: null}]}))")
        self.assertEqual(self.get("TOASTS"), [])
        self.run_js("SONG_LIVE.screens = [{ip: 'x', ok: false, reason: 'weg'}]; TIMERS.filter(t => t.on).pop().fn()")
        self.assertEqual(self.get("TOASTS"), ["Lied nicht überall: x: weg"])

    def test_weiter_and_zurueck_while_a_row_starts(self):
        self.run_js("PROGRAM_BUSY.add('b'); programWeiterGo(); programZurueckGo()")
        self.assertEqual(self.state(), [0, False])
        self.run_js("answer(200, live(1, false, {weiter_step: 'slide'}))")
        self.assertEqual([p["path"] for p in self.get("SENT")], ["/program/next", "/program/back"])
        self.assertEqual(self.get("STARTED"), [])

    def test_quick_presses_never_start_the_next_row(self):
        self.run_js("SONG_LIVE.slide = 2; programWeiterGo(); programWeiterGo()")
        self.assertEqual(self.state(), [2, True])
        self.run_js("answer(200, live(2, true, {weiter_step: 'blank'})); NOW += 100; programWeiterGo()")
        self.assertEqual(self.get("STARTED"), [])
        self.assertEqual(self.get("SENT.length"), 1)
        self.run_js("NOW += 400; programWeiterGo()")   # a press of its own
        self.assertEqual(self.get("STARTED"), ["next"])

    def test_failed_step_does_not_let_the_next_quick_press_start_a_row(self):
        self.run_js("programWeiterGo(); NOW += 1200")
        self.run_js("answer(502, {...live(0, false), ok: false, reason: 'weg', weiter_step: 'slide'})")
        self.run_js("WEITER = {step: 'row', key: 'row:b'}; programWeiterGo()")   # song down: Weiter goes on
        self.assertEqual(self.get("STARTED"), [])
        self.run_js("NOW += 500; programWeiterGo()")
        self.assertEqual(self.get("STARTED"), ["next"])


@unittest.skipIf(quickjs is None, "quickjs not installed")
class DrawingTest(JsCase):
    """js/slide-render.js: a live preview is drawn only when it changed, without asking for its size again."""
    source = """
var ASKED = 0, DRAWN = 0, WATCHED = [], TELL = null;
class ResizeObserver { constructor(fn) { TELL = fn; } observe(el) { WATCHED.push(el); } }
var W = 160;
var box = { get clientWidth() { ASKED++; return W; }, clientHeight: 90, style: {}, classList: { toggle() {} },
  replaceChildren() { DRAWN++; }, appendChild() {} };
var document = { createElement() { return { style: {} }; } };
var LOOK = { font: "Verdana", font_size: 72, text_color: "#ffffff", background_color: "#000000" };
""" + SLIDE_JS

    def test_drawn_only_when_it_changed(self):
        self.assertTrue(self.get("renderLiveSlide(box, {text: 'Eins'}, LOOK)"))
        self.assertFalse(self.get("renderLiveSlide(box, {text: 'Eins'}, LOOK)"))   # the answer to the press
        self.assertTrue(self.get("renderLiveSlide(box, {text: 'Zwei'}, LOOK)"))
        self.assertTrue(self.get("renderLiveSlide(box, {blank: true}, LOOK)"))
        self.assertTrue(self.get("renderLiveSlide(box, {blank: true}, {...LOOK, font_size: 60})"))
        self.assertEqual(self.get("[DRAWN, ASKED, WATCHED.length]"), [4, 1, 1])   # the size: asked once, then told

    def test_another_size_is_drawn_again(self):
        self.run_js("renderLiveSlide(box, {text: 'Eins'}, LOOK); W = 300; TELL([{target: box}])")
        self.assertEqual(self.get("slideBoxSize(box).w"), 300)
        self.assertTrue(self.get("renderLiveSlide(box, {text: 'Eins'}, LOOK)"))

    def test_equal_text_is_not_written(self):
        self.run_js("var WRITES = 0; var el = { t: 'a', get textContent() { return this.t; }, set textContent(v) { WRITES++; this.t = v; } };"
                    "putNew(el, 'textContent', 'a'); putNew(el, 'textContent', 'b'); putNew(el, 'textContent', 'b')")
        self.assertEqual(self.get("[WRITES, el.t]"), [1, "b"])

    def test_the_slide_comes_first(self):
        body = function_body(SONGS_JS, "renderSongLive")
        self.assertLess(body.index("renderSongPreview();"), body.index("renderSongDock();"))
        self.assertIn("renderLiveSlide(preview,", function_body(SONGS_JS, "renderSongPreview"))
        self.assertIn("new ResizeObserver(renderSongPreview)", SONGS_JS)   # a resize draws the preview, not everything


PHONE_STUBS = STUBS + """
function rmFetch(method, path, body) { SENT.push({ path, body }); return new Promise(done => ANSWERS.push(done)); }
var RM = { queue: [], sent: null, base: null, steps: 0, revoked: false, offline: false, song: {}, state: null };
var MESSAGES = [];
function rm$(id) { return id; }
function rmPulse() {} function rmRender() { RENDERS++; } function rmPoll() { ASKED++; }
function rmMessage(text) { MESSAGES.push(text); }
function rmRefused() { RM.revoked = true; RM.state = null; }
function state(slide, blank) {
  return { ok: true, song_id: "a.foil", slide, blank, slide_count: 3, song: {}, step_key: `song:a.foil:${slide}:${blank ? 1 : 0}`,
    at_start: !blank && slide === 0, at_end: blank && slide === 2 };
}
RM.state = state(0, false);
"""


@unittest.skipIf(quickjs is None, "quickjs not installed")
class PhoneTest(JsCase):
    source = (PHONE_STUBS + "const RM_QUEUE_MAX = 4;\n" + function_body(PHONE_JS, "rmTake")
              + between(PHONE_JS, "function rmPending()", "// \"Titelfolie"))

    def at(self):
        return self.get("RM.state.step_key")

    def test_quick_taps(self):
        self.run_js("rmStep('next'); rmStep('next')")
        self.assertEqual(self.at(), "song:a.foil:2:0")
        self.run_js("answer(200, state(1, false))")
        self.assertEqual(self.at(), "song:a.foil:2:0")
        self.run_js("answer(200, state(2, false))")
        self.assertEqual([p["body"]["expected_step"] for p in self.get("SENT")], ["song:a.foil:0:0", "song:a.foil:1:0"])

    def test_never_past_black(self):
        self.run_js("RM.state = state(2, false); rmStep('next'); rmStep('next')")
        self.assertEqual(self.at(), "song:a.foil:2:1")
        self.run_js("answer(200, state(2, true)); rmStep('next')")
        self.assertEqual(self.get("SENT.length"), 1)
        self.run_js("RM.state = state(0, false); rmStep('back')")
        self.assertEqual(self.get("SENT.length"), 1)

    def test_refused_tap_drops_the_rest(self):
        self.run_js("rmStep('next'); rmStep('next')")
        self.run_js("answer(409, {...state(2, true), ok: false, code: 'stale'})")
        self.assertEqual(self.at(), "song:a.foil:2:1")
        self.assertEqual(self.get("SENT.length"), 1)
        self.assertEqual(self.get("MESSAGES.pop()"), "Jemand war schneller – bitte nochmal tippen.")

    def test_one_refused_tap_just_shows_the_new_state(self):
        self.run_js("rmStep('next'); answer(409, {...state(2, true), ok: false, code: 'stale'})")
        self.assertEqual(self.get("MESSAGES"), [""])

    def test_no_answer_goes_back(self):
        self.run_js("rmStep('next'); rmStep('next'); answer(0, {})")
        self.assertEqual(self.at(), "song:a.foil:0:0")
        self.assertFalse(self.get("rmPending()"))
        self.assertTrue(self.get("RM.offline"))

    def test_code_no_longer_valid(self):
        self.run_js("rmStep('next'); rmStep('next'); answer(401, {code: 'expired'})")
        self.assertTrue(self.get("RM.revoked"))
        self.assertEqual(self.get("SENT.length"), 1)


if __name__ == "__main__":
    unittest.main()
