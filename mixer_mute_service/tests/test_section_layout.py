"""The page's two columns (app/static/js/layout.js, index.html, app.css).

Left: only the Programm, always open; right: every other section, one under
the other, in an order the user sets with "Anordnen" (▲ ▼ only). The pure
functions run in quickjs: the order from saved prefs (also every earlier
format: gallery, rows, order), moving up and down, which sections stay put
in the page, and the scroll-spy of the jump bar; on a small fake DOM the
jump (opening a folded section), "Standard", the stage's return and the
jump key letting go. Skips the quickjs part
without quickjs; with REQUIRE_TK=1 (CI) a missing quickjs is an error.
"""

import json
import os
import random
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
LAYOUT_JS = STATIC / "js" / "layout.js"
CONSTANTS = ("SECTION_FIXED", "SECTION_SPY_LINE_PX")
FUNCTIONS = ("sectionOrderFromPrefs", "sectionOrderAfterMove", "keptInOrder", "sectionInView")
RIGHT = ["desktop", "cameras", "channels", "songs", "bible", "lights", "groups", "companion"]
KNOWN = RIGHT  # the right column's sections as index.html lists them (no Programm)


@unittest.skipIf(quickjs is None, "needs quickjs")
class SectionOrderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = LAYOUT_JS.read_text(encoding="utf-8")
        parts = [re.search(rf"const {name} = .*?;", source).group(0) for name in CONSTANTS]
        parts += [re.search(rf"function {name}\(.*?\n\}}\n", source, re.S).group(0) for name in FUNCTIONS]
        cls.js = quickjs.Context()
        cls.js.eval("\n".join(parts))

    def call(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def order(self, prefs, known=KNOWN):
        return self.call(f"sectionOrderFromPrefs({json.dumps(prefs)}, {json.dumps(known)})")

    def move(self, order, section, direction):
        return self.call(f"sectionOrderAfterMove({json.dumps(order)}, {json.dumps(section)}, {json.dumps(direction)})")

    # -- the order from the prefs ------------------------------------------------
    def test_no_prefs_is_the_built_in_order(self):
        self.assertEqual(self.order({}), RIGHT)
        self.assertEqual(self.order(None), RIGHT)

    def test_current_format(self):
        saved = ["lights", "desktop", "companion"]
        self.assertEqual(self.order({"sectionOrder": saved}), saved + [s for s in RIGHT if s not in saved])

    def test_gallery_of_earlier_versions_keeps_its_order_without_the_program(self):
        prefs = {"sectionArrangement": {"order": ["program", "channels", "groups", "cameras", "program"],
                                        "widths": {"program": 6, "channels": 3, "groups": 3},
                                        "viewWidths": {"two": {"channels": 6}}},
                 "sectionPlaces": {"three": {"channels": 0}},
                 "sectionOrder": ["companion"]}   # older than the gallery: ignored
        self.assertEqual(self.order(prefs), ["channels", "groups", "cameras", "desktop", "songs", "bible", "lights", "companion"])

    def test_rows_of_earlier_versions_are_read_row_by_row(self):
        prefs = {"sectionRows": [["groups", "program"], "junk", ["lights", "groups", "cameras"], []]}
        self.assertEqual(self.order(prefs)[:3], ["groups", "lights", "cameras"])

    def test_unknown_repeated_and_broken_entries_are_dropped(self):
        prefs = {"sectionOrder": ["gone", "bible", "bible", 7, None, "program", "desktop"]}
        result = self.order(prefs)
        self.assertEqual(result[:2], ["bible", "desktop"])
        self.assertEqual(sorted(result), sorted(RIGHT))
        self.assertEqual(self.order({"sectionArrangement": {"order": "nope"}}), RIGHT)
        self.assertEqual(self.order({"sectionRows": "nope"}), RIGHT)

    def test_new_sections_come_last_in_the_built_in_order(self):
        known = RIGHT + ["media"]
        self.assertEqual(self.order({"sectionOrder": ["companion", "desktop"]}, known)[-1], "media")

    # -- moving ------------------------------------------------------------------
    def test_up_and_down(self):
        self.assertEqual(self.move(RIGHT, "cameras", "up")[:2], ["cameras", "desktop"])
        self.assertEqual(self.move(RIGHT, "cameras", "down")[1:3], ["channels", "cameras"])
        self.assertIsNone(self.move(RIGHT, "desktop", "up"))
        self.assertIsNone(self.move(RIGHT, "companion", "down"))
        self.assertIsNone(self.move(RIGHT, "program", "up"))   # not in the right column

    def test_every_move_can_be_undone_and_every_order_reached(self):
        rng = random.Random(7)
        for _ in range(200):
            order = RIGHT[:]
            rng.shuffle(order)
            section = rng.choice(order)
            direction = rng.choice(["up", "down"])
            moved = self.move(order, section, direction)
            if moved is None:
                continue
            self.assertEqual(sorted(moved), sorted(order))
            self.assertEqual(self.move(moved, section, "down" if direction == "up" else "up"), order)
        # Any target order by moves alone (bubble sort with the keys).
        target = RIGHT[::-1]
        order = RIGHT[:]
        for _ in range(len(RIGHT) ** 2):
            for i in range(len(order) - 1):
                if target.index(order[i]) > target.index(order[i + 1]):
                    order = self.move(order, order[i + 1], "up")
        self.assertEqual(order, target)

    def test_only_out_of_order_sections_move_in_the_page(self):
        kept = set(self.call(f"[...keptInOrder({json.dumps(RIGHT)}, {json.dumps(self.move(RIGHT, 'cameras', 'down'))})]"))
        self.assertEqual(len(set(RIGHT) - kept), 1)   # one swap: one section moves
        self.assertTrue(set(RIGHT) - kept <= {"cameras", "channels"})
        self.assertEqual(set(self.call(f"[...keptInOrder({json.dumps(RIGHT)}, {json.dumps(RIGHT)})]")), set(RIGHT))

    # -- scroll-spy ----------------------------------------------------------------
    def spy(self, spans, top, view=600, height=None, pinned=None):
        height = height if height is not None else spans[-1]["bottom"]
        return self.call(f"sectionInView({json.dumps(spans)}, {top}, {view}, {height}, {json.dumps(pinned)})")

    SPANS = [{"section": "desktop", "top": 0, "bottom": 300}, {"section": "cameras", "top": 300, "bottom": 1100},
             {"section": "channels", "top": 1100, "bottom": 1900}, {"section": "songs", "top": 1900, "bottom": 2050},
             {"section": "bible", "top": 2050, "bottom": 2200}]

    def test_spy_lights_the_section_at_the_top(self):
        self.assertEqual(self.spy(self.SPANS, 0), "desktop")
        self.assertEqual(self.spy(self.SPANS, 250), "cameras")      # its head is above the line
        self.assertEqual(self.spy(self.SPANS, 900), "cameras")
        self.assertEqual(self.spy(self.SPANS, 1050), "channels")

    def test_spy_at_the_end_lights_the_last_short_section(self):
        # Scrolled to the end: songs and bible are both in sight below channels.
        self.assertEqual(self.spy(self.SPANS, 1600), "bible")
        self.assertEqual(self.spy(self.SPANS, 1500, height=2200), "channels")   # not at the end yet

    def test_spy_keeps_the_section_jumped_to_while_it_is_in_sight(self):
        self.assertEqual(self.spy(self.SPANS, 1600, pinned="songs"), "songs")
        self.assertEqual(self.spy(self.SPANS, 0, pinned="songs"), "desktop")   # out of sight: the pin no longer counts
        self.assertIsNone(self.spy([], 0, height=0))


# A few DOM nodes, just enough for the functions below: children, moves,
# classes, a box for getBoundingClientRect.
FAKE_DOM = """
class El {
  constructor(id, section = null) {
    this.id = id; this.dataset = section ? { section } : {}; this.children = []; this.parentNode = null;
    this.style = {}; this.classes = new Set(); this.isConnected = true; this.rect = { top: 0, height: 0 };
    const self = this;
    this.classList = { add: c => self.classes.add(c), remove: c => self.classes.delete(c),
                       contains: c => self.classes.has(c) };
  }
  get nextSibling() {
    if (!this.parentNode) return null;
    const kids = this.parentNode.children;
    return kids[kids.indexOf(this) + 1] || null;
  }
  insertBefore(node, before) {
    if (node.parentNode) node.parentNode.children.splice(node.parentNode.children.indexOf(node), 1);
    const at = before ? this.children.indexOf(before) : this.children.length;
    this.children.splice(at, 0, node);
    node.parentNode = this;
  }
  contains(node) { for (let n = node; n; n = n.parentNode) if (n === this) return true; return false; }
  getBoundingClientRect() { return { top: this.rect.top, height: this.rect.height, bottom: this.rect.top + this.rect.height }; }
}
const NODES = {};
function $(id) { return NODES[id] || (NODES[id] = new El(id)); }
let PREFS = {};
function loadUiPrefs() { return JSON.parse(JSON.stringify(PREFS)); }
function saveUiPrefs(p) { PREFS = JSON.parse(JSON.stringify(p)); }
let NOW = 0;
const performance = { now: () => NOW };
const CALLS = [];
function names(parent) { return parent.children.map(el => el.dataset.section); }
"""


@unittest.skipIf(quickjs is None, "needs quickjs")
class SectionBehaviourTests(unittest.TestCase):
    """layout.js and stage.js functions as they are, on a fake DOM."""

    REAL = (("layout.js", ("jumpToSection", "resetSectionOrder", "saveSectionOrder", "sectionHome",
                           "sectionPanelsInOrder", "syncSectionJump", "sectionInView",
                           "glideSections", "stopSectionGlide", "sectionJumpEnd")),
            ("stage.js", ("stagePlace", "placeStagePanels")))

    def setUp(self):
        parts = [FAKE_DOM]
        layout = LAYOUT_JS.read_text(encoding="utf-8")
        parts += [re.search(rf"const {name} = .*?;", layout).group(0)
                  for name in ("SECTION_FIXED", "SECTION_SPY_LINE_PX", "SECTION_JUMP_MAX_MS", "SECTION_JUMP_LEAVE_PX",
                               "SECTION_JUMP_GLIDE_MS")]
        for file, functions in self.REAL:
            source = (STATIC / "js" / file).read_text(encoding="utf-8")
            parts += [re.search(rf"\nfunction {name}\(.*?\n\}}\n", source, re.S).group(0) for name in functions]
        parts.append("""
const STAGE = { on: false, order: [] };
const SECTION_JUMP = { pinned: null, until: 0, raf: 0, quiet: 0, at: null, glide: 0 };
const SECTION_PANELS = {};
function clearTimeout() {}
const FRAMES = new Map(); let FRAME_ID = 0;
function requestAnimationFrame(f) { FRAMES.set(++FRAME_ID, f); return FRAME_ID; }
function cancelAnimationFrame(id) { FRAMES.delete(id); }
function frame(t) { const due = [...FRAMES.values()]; FRAMES.clear(); due.forEach(f => f(t)); }
let SECTION_DEFAULT_ORDER = ["desktop", "cameras", "channels"];
let SECTION_ORDER = [...SECTION_DEFAULT_ORDER];
for (const s of ["program", ...SECTION_DEFAULT_ORDER]) SECTION_PANELS[s] = new El(s + "-panel", s);
function setSectionOpen(panel, open) { open ? panel.classList.add("open") : panel.classList.remove("open"); }
function markSectionJump(section) { CALLS.push(["mark", section]); }
function revealSection(section, smooth) { CALLS.push(["reveal", section, smooth]); }
function sectionJumpQuiet() { CALLS.push(["quiet"]); }
function applySectionOrder(before) { CALLS.push(["apply", before]); }
function sectionScroller() { return $("sections-scroll"); }
function resetStageChannels() {} function resetStageCompanion() {} function resetStageCameras() {}
""")
        self.js = quickjs.Context()
        self.js.eval("\n".join(parts))

    def call(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def test_jump_opens_a_folded_section_and_remembers_it(self):
        self.js.eval('PREFS = { closed: { cameras: true, channels: true } }; jumpToSection("cameras")')
        self.assertTrue(self.call('SECTION_PANELS.cameras.classList.contains("open")'))
        self.assertEqual(self.call("PREFS.closed"), {"cameras": False, "channels": True})
        self.assertEqual(self.call("SECTION_JUMP.pinned"), "cameras")
        self.assertEqual(self.call("CALLS"), [["mark", "cameras"], ["reveal", "cameras", True], ["quiet"]])

    def test_jump_does_nothing_on_stage(self):
        self.js.eval('STAGE.on = true; PREFS = { closed: { cameras: true } }; jumpToSection("cameras")')
        self.assertFalse(self.call('SECTION_PANELS.cameras.classList.contains("open")'))
        self.assertEqual(self.call("CALLS"), [])

    def test_standard_puts_back_the_built_in_order(self):
        self.js.eval('SECTION_ORDER = ["channels", "desktop", "cameras"];'
                     'PREFS = { sectionOrder: SECTION_ORDER, sectionRows: [["x"]], sectionPlaces: {}, sectionArrangement: {}, closed: { desktop: true } };'
                     "resetSectionOrder()")
        self.assertEqual(self.call("SECTION_ORDER"), ["desktop", "cameras", "channels"])
        self.assertEqual(self.call("PREFS"), {"sectionOrder": ["desktop", "cameras", "channels"], "closed": {"desktop": True}})
        self.assertEqual(self.call("CALLS"), [["apply", ["channels", "desktop", "cameras"]]])
        self.assertFalse(self.call("SECTION_ORDER === SECTION_DEFAULT_ORDER"))   # a copy: moving cannot change the default

    def test_stage_off_puts_every_section_back_in_its_column(self):
        # On stage the panels are elsewhere (stage main, rail thumbs).
        self.js.eval('SECTION_ORDER = ["channels", "desktop", "cameras"]; STAGE.order = sectionPanelsInOrder();'
                     'for (const p of STAGE.order) { $("stage-main").insertBefore(p, null); p.inert = true; p.style.width = "9px"; }'
                     "placeStagePanels()")
        self.assertEqual(self.call('names($("col-program"))'), ["program"])
        self.assertEqual(self.call('names($("sections-scroll"))'), ["channels", "desktop", "cameras"])
        self.assertEqual(self.call('names($("stage-main"))'), [])
        self.assertEqual(self.call("STAGE.order.map(p => [p.inert, p.style.width])"), [[False, ""]] * 4)

    def spy_setup(self):
        # A column of 300 px; desktop 0-200, cameras 200-1000, channels 1000-1100.
        self.js.eval("""
const box = $("sections-scroll"); box.scrollTop = 0; box.clientHeight = 300; box.scrollHeight = 1100;
let top = 0;
for (const [s, h] of [["desktop", 200], ["cameras", 800], ["channels", 100]]) {
  const p = SECTION_PANELS[s]; box.insertBefore(p, null); p.rect = { top: 0, height: h }; p.at = top; top += h;
}
function place() { for (const s of SECTION_ORDER) SECTION_PANELS[s].rect.top = SECTION_PANELS[s].at - box.scrollTop; }
function spyAt(y) { box.scrollTop = y; place(); CALLS.length = 0; syncSectionJump(); return CALLS[0][1]; }
""")

    def test_the_jumped_to_key_lets_go_once_the_column_scrolls_away(self):
        self.spy_setup()
        # Jumped to the last, short section: at the end, its key stays lit.
        self.js.eval('SECTION_JUMP.pinned = "channels"; SECTION_JUMP.until = 0')
        self.assertEqual(self.call("spyAt(800)"), "channels")
        self.assertEqual(self.call("spyAt(790)"), "channels")   # a few pixels (a bounce) keep it
        # Dragged up by the scroll bar (no wheel, no touch): the spy takes over,
        # although the section is still in sight.
        self.assertEqual(self.call("spyAt(760)"), "cameras")
        self.assertIsNone(self.call("SECTION_JUMP.pinned"))

    def test_during_the_jump_the_key_stays_lit(self):
        self.spy_setup()
        self.js.eval('SECTION_JUMP.pinned = "channels"; SECTION_JUMP.until = 5000; NOW = 100')
        self.assertEqual(self.call("spyAt(300)"), "channels")   # still gliding past cameras
        self.assertIsNone(self.call("SECTION_JUMP.at"))         # its end is not yet known


    def test_a_jump_glides_there_quickly_and_ends_lit(self):
        # Our own short glide, not the browser's smooth scroll (2 s and more).
        glide = self.call("SECTION_JUMP_GLIDE_MS")
        self.assertGreaterEqual(glide, 200)
        self.assertLessEqual(glide, 350)
        self.spy_setup()
        # The panels' rects follow the column's scroll, as in a browser.
        self.js.eval('let ST = 0; Object.defineProperty(box, "scrollTop", { get: () => ST, set: v => { ST = v; place(); } });'
                     'SECTION_JUMP.pinned = "channels"; SECTION_JUMP.until = 5000; glideSections(box, 800); frame(1000)')
        self.assertEqual(self.call("box.scrollTop"), 0)
        self.js.eval(f"frame(1000 + {glide} / 2)")
        self.assertGreater(self.call("box.scrollTop"), 400)       # ease-out: most of the way at half time
        self.assertLess(self.call("box.scrollTop"), 800)
        self.assertEqual(self.call("SECTION_JUMP.until"), 5000)    # still gliding: the key stays pinned
        self.js.eval(f"CALLS.length = 0; frame(1000 + {glide})")
        self.assertEqual(self.call("box.scrollTop"), 800)
        self.assertEqual(self.call("[SECTION_JUMP.until, SECTION_JUMP.glide]"), [0, 0])
        self.assertEqual(self.call("CALLS"), [["mark", "channels"]])  # ended: its key stays lit
        self.assertEqual(self.call("FRAMES.size"), 0)

    def test_a_hand_scroll_stops_the_glide(self):
        self.spy_setup()
        self.js.eval('SECTION_JUMP.until = 5000; glideSections(box, 800); frame(0); frame(50); stopSectionGlide()')
        top = self.call("box.scrollTop")
        self.js.eval("frame(400)")
        self.assertEqual(self.call("box.scrollTop"), top)
        self.assertEqual(self.call("FRAMES.size"), 0)


class TwoColumnPageTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        cls.app = (STATIC / "js" / "app.js").read_text(encoding="utf-8")
        cls.layout = LAYOUT_JS.read_text(encoding="utf-8")

    def column(self, column_id):
        start = self.html.index(f'id="{column_id}"')
        return self.html[start:]

    def test_program_alone_on_the_left_the_rest_on_the_right(self):
        left = self.html[self.html.index('id="col-program"'):self.html.index('id="col-sections"')]
        self.assertEqual(re.findall(r'data-section="(\w+)"', left), ["program"])
        right = self.html[self.html.index('id="sections-scroll"'):self.html.index("<dialog")]
        self.assertEqual(re.findall(r'<section [^>]*data-section="(\w+)"', right), RIGHT)
        self.assertLess(self.html.index('id="section-jump"'), self.html.index('id="sections-scroll"'))

    def test_program_cannot_be_folded(self):
        program = re.search(r'<section [^>]*data-section="program".*?</section>', self.html, re.S).group(0)
        self.assertNotIn("section-toggle", program)
        self.assertRegex(program, r'class="panel open program-panel"')
        self.assertIn('if (!toggle) return;  // Programm: always open', self.app)

    def test_only_the_columns_scroll(self):
        self.assertRegex(self.css, r"body:not\(\.stage-on\) \{[^}]*overflow: hidden")
        rule = re.search(r"\n\.sections-scroll \{([^}]*)\}", self.css).group(1)
        self.assertIn("overflow-y: auto", rule)
        self.assertIn("overflow-x: hidden", rule)
        self.assertIn("position: relative", rule)   # absolutely placed bits stay inside
        self.assertRegex(self.css, r"\.col-program \.program-table-wrap \{[^}]*flex: 1 1 auto[^}]*max-height: none")
        # Upright iPad: the two areas one above the other.
        self.assertRegex(self.css, r"@media \(max-width: 1099px\) \{\s*body:not\(\.stage-on\) \.page \{ grid-template-columns: minmax\(0, 1fr\); grid-template-rows:")

    def test_nothing_sticks_out_sideways(self):
        # 2 px wider content let the iPad wobble sideways (scrollWidth > clientWidth).
        self.assertRegex(self.css, r"\.col-program \.program-table-wrap \{[^}]*margin: 0;")
        menu = re.search(r"\n\.person-head button\.menu-btn \{([^}]*)\}", self.css).group(1)
        self.assertRegex(menu, r"margin: 0 0 0 -?\d+px;")   # no negative right margin
        self.assertRegex(self.css, r"\.person-head button\.menu-btn::after \{[^}]*inset: 0 -4px;")   # 36 + 8 = 44 px to tap

    def test_jump_keys_are_big_enough(self):
        rule = re.search(r"\nbutton\.jump-key \{([^}]*)\}", self.css).group(1)
        width = int(re.search(r"min-width: (\d+)px", rule).group(1))
        height = int(re.search(r"min-height: (\d+)px", rule).group(1))
        self.assertGreaterEqual(width, 44)
        self.assertGreaterEqual(height, 52)
        for section in RIGHT:   # every section has its own icon
            self.assertRegex(self.layout, rf"\n  {section}: '<")

    def test_the_gallery_is_gone(self):
        for name in ("layoutSections", "SECTION_WIDTH", "SECTION_PLACES", "startSectionDrag", "sectionMinSpans",
                     "cycleSectionWidth", "SECTION_GRID_COLUMNS"):
            self.assertNotIn(name, self.app + self.layout, name)
        self.assertNotIn("data-section-width", self.css)
        self.assertNotIn("section-dragging", self.css)
        self.assertNotIn("grid-auto-rows: 2px; column-gap: 18px", self.css)


if __name__ == "__main__":
    unittest.main()
