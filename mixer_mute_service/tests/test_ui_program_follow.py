"""The Programm list scrolls in its own box and follows the run.

js/program-follow.js: head and cue bar ("Weiter") stay put, the rows scroll
below them in .program-table-wrap, never taller than the screen. When another
row starts, the list scrolls so the row before it is at the top and the
running row below it -- not while a row is edited, a menu or delete question
is open, or for a few seconds after a scroll by hand.

The decisions run in quickjs with a small fake box; the layout parts are
checked in index.html, app.css and the scripts.

Skips the quickjs part without quickjs; with REQUIRE_TK=1 (CI) a missing
quickjs is an error.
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

# A fake page: the box shows 400 px from y=100; rows are 80 px high with
# their tops at 2 + 85 * i in the box's content (2 px padding, 5 px gap).
FAKE_PAGE = r"""
var NOW = 1000, TIMERS = [], SCROLLS = [];
var performance = { now: function () { return NOW; } };
var window = { matchMedia: null, innerHeight: 900 };
var document = { addEventListener: function () {}, activeElement: null, querySelector: function () { return null; } };
function getComputedStyle() { return { paddingTop: "2px" }; }
function setTimeout(fn) { TIMERS.push(fn); return TIMERS.length; }
function clearTimeout() {}
function runTimers() { var t = TIMERS; TIMERS = []; t.forEach(function (fn) { fn(); }); }
function Row(id, i, height) {
  var self = this;
  this.dataset = { programId: id }; this.classes = {}; this.top = 2 + 85 * i; this.offsetHeight = height || 80;
  this.classList = {
    contains: function (c) { return !!self.classes[c]; },
    toggle: function (c, on) { if (on) self.classes[c] = true; else delete self.classes[c]; },
  };
}
Row.prototype.getBoundingClientRect = function () {
  var top = BOX.rect.top + this.top - BOX.scrollTop;
  return { top: top, bottom: top + this.offsetHeight, height: this.offsetHeight };
};
var ROWS = [];
for (var i = 0; i < 12; i++) ROWS.push(new Row("r" + i, i));
var BOX = {
  scrollTop: 0, clientHeight: 400, offsetHeight: 400, clientTop: 0, editing: false,
  rect: { top: 100, height: 400 },
  get scrollHeight() { return 2 + 85 * ROWS.length + 8 + PROGRAM_FOLLOW.room; },
  vars: {},
  style: {
    setProperty: function (k, v) { BOX.vars[k] = v; },
    getPropertyValue: function (k) { return BOX.vars[k] || ""; },
  },
  getBoundingClientRect: function () { return BOX.rect; },
  querySelector: function () { return BOX.editing ? {} : null; },
  querySelectorAll: function () { return ROWS; },
  contains: function () { return false; },
  scrollTo: function (o) {
    SCROLLS.push(o);
    BOX.scrollTop = Math.max(0, Math.min(o.top, BOX.scrollHeight - BOX.clientHeight));
  },
};
function $() { return { closest: function () { return BOX; } }; }
var PROGRAM_STATUS = { current_id: null };
// The program renders: row classes as program.js sets them, then the hook.
function render(currentId) {
  PROGRAM_STATUS.current_id = currentId;
  ROWS.forEach(function (row) { row.classList.toggle("program-current", row.dataset.programId === currentId); });
  followProgramRun();
}
"""


def program_follow_source() -> str:
    return (JS / "program-follow.js").read_text(encoding="utf-8")


@unittest.skipIf(quickjs is None, "quickjs not installed")
class ProgramFollowDecisionTest(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(FAKE_PAGE)
        self.js.eval(program_follow_source())

    def value(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def scrolls(self):
        return self.value("SCROLLS.splice(0)")

    # -- the pure decisions ---------------------------------------------------

    def test_allowed_skips_editing_menus_and_a_recent_hand_scroll(self):
        allowed = lambda state, now: self.value(f"programFollowAllowed({json.dumps(state)}, {now})")
        base = {"editing": False, "menu": False, "manualAt": -1e9}
        self.assertEqual(allowed(base, 10000), {"ok": True, "reason": ""})
        self.assertEqual(allowed({**base, "editing": True}, 10000)["reason"], "editing")
        self.assertEqual(allowed({**base, "menu": True}, 10000)["reason"], "menu")
        idle = self.value("PROGRAM_FOLLOW_IDLE_MS")
        self.assertGreaterEqual(idle, 3000)   # "a few seconds"
        self.assertEqual(allowed({**base, "manualAt": 10000}, 10000 + idle - 1)["reason"], "manual")
        self.assertTrue(allowed({**base, "manualAt": 10000}, 10000 + idle)["ok"])

    def test_top_puts_the_previous_row_first(self):
        top = lambda prev, cur, view, max_top: self.value(
            f"programFollowTop({json.dumps(prev)}, {json.dumps(cur)}, {view}, {max_top})")
        prev, cur = {"top": 85, "bottom": 165}, {"top": 170, "bottom": 250}
        self.assertEqual(top(prev, cur, 400, 1000), 85)
        # No previous row: the running one at the top.
        self.assertEqual(top(None, cur, 400, 1000), 170)
        # A tall running row (an open song dock): its end stays in sight ...
        self.assertEqual(top(prev, {"top": 170, "bottom": 520}, 400, 1000), 120)
        # ... but its top never goes above the box.
        self.assertEqual(top(prev, {"top": 170, "bottom": 900}, 400, 1000), 170)
        # Clamped to what the box can scroll.
        self.assertEqual(top(prev, cur, 400, 40), 40)
        self.assertEqual(top({"top": 0, "bottom": 80}, cur, 400, 1000), 0)

    def test_previous_row_skips_hidden_rows(self):
        self.js.eval('ROWS[3].classList.toggle("program-hidden", true)')
        self.assertEqual(self.value('programPrevRow(ROWS, ROWS[4]).dataset.programId'), "r2")
        self.assertIsNone(self.value("programPrevRow(ROWS, ROWS[0])"))

    # -- following the run ----------------------------------------------------

    def test_follows_each_new_running_row(self):
        self.js.eval('render("r3")')   # page load: jump there at once
        self.assertEqual(self.scrolls(), [{"top": 170, "behavior": "auto"}])
        self.assertEqual(self.value('ROWS.filter(function (r) { return r.classList.contains("program-prev"); })'
                                    '.map(function (r) { return r.dataset.programId; })'), ["r2"])
        self.js.eval('render("r3")')   # the same row again (a poll): no scroll
        self.assertEqual(self.scrolls(), [])
        self.js.eval('NOW += 5000; render("r4")')   # Weiter: smoothly on
        self.assertEqual(self.scrolls(), [{"top": 255, "behavior": "smooth"}])

    def test_no_following_while_a_row_is_edited(self):
        self.js.eval('render("r3"); SCROLLS = []; BOX.editing = true; NOW += 5000; render("r4"); runTimers()')
        self.assertEqual(self.scrolls(), [])
        # Closing the editor does not jump; the next start follows again.
        self.js.eval('BOX.editing = false; render("r4")')
        self.assertEqual(self.scrolls(), [])
        self.js.eval('render("r5")')
        self.assertEqual(self.scrolls()[0]["top"], 340)

    def test_no_following_while_a_menu_or_delete_question_is_open(self):
        self.js.eval('render("r3"); SCROLLS = []; var OPEN_MENU = { menu: {} }; render("r4")')
        self.assertEqual(self.scrolls(), [])
        self.js.eval('OPEN_MENU = null; var DELETE_CONFIRM = { pop: {} }; render("r5")')
        self.assertEqual(self.scrolls(), [])
        self.js.eval('DELETE_CONFIRM = null; render("r6")')
        self.assertEqual(len(self.scrolls()), 1)

    def test_no_following_for_a_while_after_a_hand_scroll(self):
        self.js.eval('render("r3"); SCROLLS = []; PROGRAM_FOLLOW.manualAt = NOW; NOW += 2000; render("r4"); runTimers()')
        self.assertEqual(self.scrolls(), [])
        self.js.eval('NOW += PROGRAM_FOLLOW_IDLE_MS; render("r5")')
        self.assertEqual(self.scrolls(), [{"top": 340, "behavior": "smooth"}])

    def test_settles_again_once_the_docks_are_open(self):
        self.js.eval('render("r3"); SCROLLS = []; render("r4"); BOX.scrollTop = 0; runTimers()')
        self.assertEqual(self.scrolls()[-1], {"top": 255, "behavior": "smooth"})
        # A hand scroll meanwhile wins over the second pass.
        self.js.eval('render("r5"); SCROLLS = []; BOX.scrollTop = 0; PROGRAM_FOLLOW.manualAt = NOW; runTimers()')
        self.assertEqual(self.scrolls(), [])

    def test_room_below_the_last_rows_keeps_the_place(self):
        # The last row runs: room below it so the row before stays at the top.
        self.js.eval('render("r10"); SCROLLS = []; NOW += 5000; render("r11")')
        self.assertEqual(self.scrolls(), [{"top": 2 + 85 * 10 - 2, "behavior": "smooth"}])
        self.assertGreater(self.value("PROGRAM_FOLLOW.room"), 0)
        # A reset (nothing runs): the room goes, back to the top.
        self.js.eval('render(null)')
        self.assertEqual(self.value("PROGRAM_FOLLOW.room"), 0)
        self.assertEqual(self.scrolls(), [{"top": 0, "behavior": "smooth"}])

    def test_reveal_scrolls_the_box_just_enough(self):
        # r6 (top 512, bottom 592) below a box showing 0..400: its end comes in sight.
        self.js.eval("BOX.contains = function (el) { return ROWS.indexOf(el) >= 0; }; programListReveal(ROWS[6], true)")
        self.assertEqual(self.scrolls(), [{"top": 194, "behavior": "smooth"}])
        # Already in sight: no scroll; above the view: its top at the top.
        self.js.eval("programListReveal(ROWS[4])")
        self.assertEqual(self.scrolls(), [])
        self.js.eval("programListReveal(ROWS[1], false)")
        self.assertEqual(self.scrolls(), [{"top": 85, "behavior": "auto"}])

    def test_popovers_follow_or_close_when_the_box_scrolls(self):
        self.js.eval("""
            var scrollY = 0, CLOSED = [];
            function closeDeleteConfirm(v) { CLOSED.push("delete"); DELETE_CONFIRM = null; }
            function closeSongSearch() { CLOSED.push("search"); SONG_SEARCH = null; }
            BOX.contains = function (el) { return ROWS.indexOf(el) >= 0; };
            var DELETE_CONFIRM = { anchor: ROWS[2] };
            var SONG_SEARCH = { anchor: ROWS[2], pop: { style: {} } };
            programListPopovers(BOX);
        """)
        self.assertEqual(self.value("CLOSED"), ["delete"])
        self.assertEqual(self.value("SONG_SEARCH.pop.style.top"), "356px")   # 4 px under its key (bottom 100 + 172 + 80)
        self.js.eval("BOX.scrollTop = 300; programListPopovers(BOX)")   # the key left the box
        self.assertEqual(self.value("CLOSED"), ["delete", "search"])

    def test_taps_on_the_list_are_dropped_while_it_moves(self):
        self.js.eval('render("r3"); NOW += 5000; render("r4")')
        self.assertGreater(self.value("PROGRAM_FOLLOW.guardUntil"), self.value("NOW"))


class ProgramListLayoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")

    def test_cue_bar_stays_outside_the_scrolling_box(self):
        body = re.search(r'<div id="program-body".*?\n  </div>\n</section>', self.html, re.S).group(0)
        cue, box = body.index('class="program-cue"'), body.index('class="program-table-wrap"')
        self.assertLess(cue, box)
        self.assertIn('id="program-go-btn"', body[cue:box])
        self.assertIn('id="program-items"', body[box:])

    def test_box_scrolls_and_fits_the_screen(self):
        rule = re.search(r"\n\.program-table-wrap \{([^}]*)\}", self.css).group(1)
        self.assertIn("overflow-y: auto", rule)
        self.assertIn("overflow-x: hidden", rule)   # never sideways
        self.assertRegex(rule, r"max-height: var\(--program-list-max, calc\(100dvh")
        self.assertIn("-webkit-overflow-scrolling: touch", rule)
        # The box reaches out of its section by less than the gallery's
        # tolerance (js/app.js SECTION_OVERFLOW_PX), with any scroll bar: else
        # the section would be widened (a classic bar used to push ½ to ⅔).
        app = (JS / "app.js").read_text(encoding="utf-8")
        tolerance = int(re.search(r"const SECTION_OVERFLOW_PX = (\d+);", app).group(1))
        margin = re.search(r"margin: 0 (-?\d+)px;", rule)
        self.assertIsNotNone(margin, "the box's side margins are plain pixels")
        self.assertLess(-int(margin.group(1)), tolerance)
        self.assertNotIn("--program-list-bar", self.css)
        stage = re.search(r"body\.stage-on \.program-table-wrap \{([^}]*)\}", self.css).group(1)
        self.assertIn("var(--program-list-max-stage", stage)
        self.assertRegex(self.css, r"tr\.program-prev:not\(\.program-open\) \{ opacity: \.\d+; \}")

    def test_script_is_loaded_and_hooked(self):
        order = [src.split("?")[0] for src in re.findall(r'<script\s+src="([^"]+)"', self.html)]
        self.assertLess(order.index("js/media-dock.js"), order.index("js/program-follow.js"))
        self.assertLess(order.index("js/program-follow.js"), order.index("js/main.js"))
        program = (JS / "program.js").read_text(encoding="utf-8")
        render = re.search(r"function renderProgramItems\(\) \{(.*?)\n\}", program, re.S).group(1)
        self.assertIn("followProgramRun();", render)
        # The song dock keeps PLAY under the finger by scrolling the same box.
        dock = (JS / "song-dock.js").read_text(encoding="utf-8")
        scroller = re.search(r"function songDockScroller\(el\) \{(.*?)\n\}", dock, re.S).group(1)
        self.assertIn('el.closest(".program-table-wrap")', scroller)


if __name__ == "__main__":
    unittest.main()
