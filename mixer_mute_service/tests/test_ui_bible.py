"""The Bibel section (index.html, js/bible.js, css/bible.css) and the
overlay page (overlay/bible.html): wired like the other sections, its one
key is the Steuerung key "Bibeltext live" (same ID, "@live" and "@bibel",
so applyObsStatus colours it), every key a finger can reach is at least 44
px high, no Lower Third is left in the UI, and the screen shows the preview
while one is there and the live page otherwise. The book picker
(BibleShow-like): books by genre with AT and NT apart, chapters, verses (one
tap a verse, a second tap a range, "Ganzes Kapitel"), breadcrumb and back;
the choice fills the reference field. The outputs in the settings: OBS
and the monitors of one PC, each Aus / Bauchbinde / Vollbild (tall enough,
one tap sets one output, another PC takes the monitors with it); the key
takes its live colour from the service when OBS is no output.

bibleFrameState and the picker run in quickjs; skips without quickjs
(REQUIRE_TK=1: error).
"""

import json
import os
import re
import unittest
from pathlib import Path

from app.companion_buttons import COMPANION_BUTTONS_BY_ID
from tests.test_ui_camera_live import js_function

try:
    import quickjs
except ImportError:  # pragma: no cover
    if os.environ.get("REQUIRE_TK") == "1":
        raise
    quickjs = None

STATIC = Path(__file__).resolve().parents[1] / "app" / "static"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
BIBLE_JS = (STATIC / "js" / "bible.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "bible.css").read_text(encoding="utf-8")


class MarkupTests(unittest.TestCase):
    def test_section_scripts_and_styles(self):
        self.assertIn('<section id="bible-panel" class="panel bible-panel" data-section="bible">', HTML)
        scripts = re.findall(r'<script src="js/([a-z-]+)\.js', HTML)
        self.assertLess(scripts.index("controls"), scripts.index("bible"))
        self.assertLess(scripts.index("program"), scripts.index("bible"))
        self.assertEqual(scripts[-1], "main")
        self.assertIn('href="css/bible.css?v=__BUILD_ID__"', HTML)
        self.assertIn("initBible();", (STATIC / "js" / "main.js").read_text(encoding="utf-8"))
        self.assertIn('src="overlay/bible.html?preview"', HTML)

    def test_the_key_is_the_steuerung_key(self):
        keys = re.findall(r'data-bible-cam="([^"]+)" data-obs-overlay-scene="([^"]+)" data-obs-overlay-source="([^"]+)"', HTML)
        self.assertEqual(keys, [("native-obs-bible-live", "@live", "@bibel")])
        for button_id, scene, source in keys:
            action = COMPANION_BUTTONS_BY_ID[button_id]["native_action"]
            self.assertEqual((scene, source), (action["scene"], action["source"]))
            self.assertEqual(source, "@bibel")

    def test_no_lower_third_left(self):
        for path in [*(STATIC / "js").glob("*.js"), STATIC / "index.html"]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("lower-third", text, path.name)
            self.assertNotIn("obs_lower_third_source", text, path.name)
        self.assertIn('[STEP_BIBLE]: "Bibeltext"', (STATIC / "js" / "program.js").read_text(encoding="utf-8"))

    def test_one_bible_step_and_the_verse_stop(self):
        program = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
        # A Bibeltext key is no row step (the one step "Bibeltext" shows on every output)
        self.assertIn('PROGRAM_DESKTOP_PROFILES.filter(p => p.type !== "bible" && p.path !== "bible:")', program)
        # The stop next to the verse keys: the step stop key, as a real button, to /bible/hide
        sync = program[program.index("function syncProgramBibleChips"):program.index("function readProgramRow")]
        self.assertIn('stop.className = "program-step-stop program-bible-stop"', sync)
        self.assertIn('stop.type = "button"', sync)
        self.assertIn('api("POST", "/bible/hide")', sync)
        self.assertIn('event.target.closest("[data-bible-stop]")', program)
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        self.assertRegex(css, r"\.program-step-stop \{[^}]*width: 44px; height: 44px")

    def test_keys_are_tall_enough(self):
        for selector, body in re.findall(r"([^{}]+)\{([^{}]*)\}", CSS):
            if not re.search(r"\bbutton\b|input|summary", selector):
                continue
            for value in re.findall(r"min-height:\s*(\d+)px", body):
                self.assertGreaterEqual(int(value), 44, selector.strip())

    def test_overlay_page_is_standalone(self):
        page = (STATIC / "overlay" / "bible.html").read_text(encoding="utf-8")
        self.assertNotIn("<script src", page)          # nothing else to load in OBS
        self.assertNotIn("http", re.sub(r"<!--.*?-->", "", page, flags=re.S).replace("http://127.0.0.1", ""))
        self.assertIn("event.origin === location.origin", page)

    def test_picker_markup(self):
        for needle in ('id="bible-picker"', 'id="bp-back"', 'id="bp-crumbs"', 'id="bp-whole"', 'id="bp-live"', 'id="bp-grid"'):
            self.assertIn(needle, HTML)
        # Below the entry, inside the Bibel section
        self.assertLess(HTML.index('id="bible-form"'), HTML.index('id="bible-picker"'))
        self.assertLess(HTML.index('id="bible-picker"'), HTML.index("</section>", HTML.index('id="bible-panel"')))
        for genre in ("law", "history", "poetry", "major-prophets", "minor-prophets", "gospels", "acts", "paul",
                      "general-letters", "revelation"):
            self.assertIn(f'[data-genre="{genre}"]', CSS)
        grid = re.search(r"\.bp-grid button \{([^}]*)\}", CSS).group(1)
        self.assertRegex(grid, r"min-height: (4[4-9]|[5-9]\d)px")
        self.assertIn("min-width: 0", grid)   # a long name never widens the grid

class OutputsMarkupTests(unittest.TestCase):
    def test_outputs_replace_the_form(self):
        self.assertIn('<div id="bd-outputs" class="bd-outputs"></div>', HTML)
        self.assertNotIn("data-bd-layout", HTML)
        self.assertRegex(CSS, r"\.bd-outputs select \{ min-height: 44px;")
        self.assertRegex(CSS, r"\.bd-seg button \{ flex: 1; min-height: 44px;")

    def test_a_short_crumb_is_wide_enough(self):   # the chapter "3" was 30 px wide
        self.assertIn("button.bp-crumb { min-height: 44px; min-width: 44px;", CSS)


@unittest.skipIf(quickjs is None, "needs quickjs")
class OutputsTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        for name in ("bibleOutputPc", "bibleOutputsWith", "bibleOutputsMoved", "bibleOutputMode"):
            self.js.eval(js_function(BIBLE_JS, name))

    def run_js(self, code):
        return json.loads(self.js.eval(f"JSON.stringify({code})"))

    def test_set_and_take_away(self):
        start = [{"kind": "obs", "mode": "lower"}]
        out = self.run_js(f"bibleOutputsWith({json.dumps(start)}, '10.0.0.2', 2, 'full')")
        self.assertEqual(out, [*start, {"kind": "screen", "ip": "10.0.0.2", "monitor": 2, "mode": "full"}])
        out = self.run_js(f"bibleOutputsWith({json.dumps(out)}, '10.0.0.2', 'obs', 'full')")
        self.assertEqual(out[0], {"kind": "obs", "mode": "full"}, "changed in its place")
        out = self.run_js(f"bibleOutputsWith({json.dumps(out)}, '10.0.0.2', 'obs', 'off')")
        self.assertEqual(out, [{"kind": "screen", "ip": "10.0.0.2", "monitor": 2, "mode": "full"}])
        self.assertEqual(self.run_js(f"bibleOutputMode({json.dumps(out)}, '10.0.0.2', 2)"), "full")
        self.assertEqual(self.run_js(f"bibleOutputMode({json.dumps(out)}, '10.0.0.3', 2)"), "off")

    def test_the_pc(self):
        pcs = [{"id": "streaming", "ip": "10.0.0.20"}, {"id": "display", "ip": "10.0.0.11"}]
        self.assertEqual(self.run_js(f"bibleOutputPc([], {json.dumps(pcs)}, null)"), "10.0.0.11")
        screens = [{"kind": "screen", "ip": "10.0.0.20", "monitor": 1, "mode": "lower"}]
        self.assertEqual(self.run_js(f"bibleOutputPc({json.dumps(screens)}, {json.dumps(pcs)}, null)"), "10.0.0.20")
        self.assertEqual(self.run_js(f"bibleOutputPc({json.dumps(screens)}, {json.dumps(pcs)}, '10.0.0.11')"), "10.0.0.11")
        both = [*screens, {"kind": "screen", "ip": "10.0.0.11", "monitor": 1, "mode": "full"}, {"kind": "obs", "mode": "full"}]
        moved = self.run_js(f"bibleOutputsMoved({json.dumps(both)}, '10.0.0.20', '10.0.0.11')")
        self.assertEqual(moved, [{"kind": "screen", "ip": "10.0.0.11", "monitor": 1, "mode": "lower"}, {"kind": "obs", "mode": "full"}])


@unittest.skipIf(quickjs is None, "needs quickjs")
class FrameStateTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval("var BIBLE = {status: {settings: {layout: 'lower', numbers: true}}, live: null, preview: null};")
        self.js.eval(js_function(BIBLE_JS, "bibleFrameState"))

    def state(self):
        return json.loads(self.js.eval("JSON.stringify(bibleFrameState())"))

    def test_live_then_preview(self):
        self.assertIsNone(self.state()["current"])
        self.js.eval("BIBLE.live = {current: {label: 'Psalm 23,1–2'}, next: {label: 'Psalm 23,3–4'}, layout: 'full', "
                     "numbers: false, translation: 'TEST'};")
        state = self.state()
        self.assertEqual((state["current"]["label"], state["layout"], state["numbers"]), ("Psalm 23,1–2", "full", False))
        self.js.eval("BIBLE.preview = {pages: [{label: 'Römer 8,28'}], translation: 'TEST'};")
        state = self.state()
        self.assertEqual((state["current"]["label"], state["next"], state["layout"]), ("Römer 8,28", None, "lower"))
        self.js.eval("BIBLE.preview = {pages: [], translation: 'TEST'};")   # a wrong reference: the live page again
        self.assertEqual(self.state()["current"]["label"], "Psalm 23,1–2")


@unittest.skipIf(quickjs is None, "needs quickjs")
class PickerTests(unittest.TestCase):
    """The picker's functions with a tiny fake DOM."""

    BOOKS = {"translation": "test", "genres": [{"key": "gospels", "name": "Evangelien"}, {"key": "law", "name": "Gesetz"},
                                               {"key": "general-letters", "name": "Allgemeine Briefe"}],
             "books": [{"code": "GEN", "name": "1. Mose", "short": "1Mo", "genre": "law", "testament": "at", "verses": [31, 25]},
                       {"code": "JHN", "name": "Johannes", "short": "Joh", "genre": "gospels", "testament": "nt",
                        "verses": [51, 25, 36]},
                       {"code": "JUD", "name": "Judas", "short": "Jud", "genre": "general-letters", "testament": "nt",
                        "verses": [25]}]}

    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(FAKE_DOM)
        self.js.eval(f"var BIBLE = {{books: {json.dumps(self.BOOKS)}, pick: {{book: null, chapter: null, from: null, to: null, ref: ''}}, lookupTimer: null}};")
        self.js.eval(re.search(r"(?ms)^const BIBLE_TESTAMENTS = .*?;\n", BIBLE_JS).group(0).replace("const ", "var ", 1))
        for name in ("biblePickBook", "bibleReferenceOf", "bibleVerseTap", "bibleCrumbs", "biblePickKey",
                     "renderBiblePicker", "bibleGenreLegend", "applyBiblePick", "biblePickGo", "biblePickBack",
                     "onBiblePickerClick"):
            self.js.eval(js_function(BIBLE_JS, name))
        self.js.eval("renderBiblePicker();")

    def value(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def tap(self, **data):
        attrs = json.dumps({f"data-{k.replace('_', '-')}": str(v) for k, v in data.items()})
        self.js.eval(f"onBiblePickerClick({{target: new El('button', {attrs})}});")

    def test_reference_building(self):
        joh = "BIBLE.books.books[1]"
        self.assertEqual(self.value(f"bibleReferenceOf({joh}, 3, null, null)"), "Johannes 3")
        self.assertEqual(self.value(f"bibleReferenceOf({joh}, 3, 16, null)"), "Johannes 3,16")
        self.assertEqual(self.value(f"bibleReferenceOf({joh}, 3, 16, 18)"), "Johannes 3,16-18")
        self.assertEqual(self.value(f"bibleReferenceOf({joh}, 3, 18, 16)"), "Johannes 3,16-18")
        self.assertEqual(self.value(f"bibleReferenceOf({joh}, 3, 16, 16)"), "Johannes 3,16")
        self.assertEqual(self.value("bibleReferenceOf(null, 3, 1, 2)"), "")
        # One tap a verse, the next a range (either order), the third starts anew
        self.assertEqual(self.value("bibleVerseTap({from: null, to: null}, 16)"), {"from": 16, "to": None})
        self.assertEqual(self.value("bibleVerseTap({from: 16, to: null}, 12)"), {"from": 12, "to": 16})
        self.assertEqual(self.value("bibleVerseTap({from: 12, to: 16}, 4)"), {"from": 4, "to": None})

    def test_books_then_chapter_then_verses_fill_the_field(self):
        grid = "document.getElementById('bp-grid')"
        self.assertEqual(self.value("document.getElementById('bible-picker').hidden"), False)
        groups = self.value(f"{grid}.children.map(function (g) {{ return g.attrs['aria-label'] || g.className; }})")
        self.assertEqual(groups, ["Altes Testament", "Neues Testament", "bp-legend"])
        nt = self.value(f"{grid}.children[1].children[1].children.map(function (b) {{ return [b.textContent, b.attrs['aria-label'], b.attrs['data-genre']]; }})")
        self.assertEqual(nt, [["Joh", "Johannes", "gospels"], ["Jud", "Judas", "general-letters"]])
        self.assertEqual(self.value("document.getElementById('bp-back').disabled"), True)
        self.tap(bp_book="JHN")
        self.assertEqual(self.value(f"{grid}.children.map(function (b) {{ return b.textContent; }})"), ["1", "2", "3"])
        self.assertEqual(self.value("document.getElementById('bp-hint').textContent"), "Johannes: Kapitel wählen")
        self.tap(bp_chapter=3)
        self.assertEqual(self.value(f"{grid}.children.length"), 36, "verse count from the translation")
        self.assertEqual(self.value("document.getElementById('bp-whole').hidden"), False)
        self.tap(bp_verse=16)
        self.assertEqual(self.value("[document.getElementById('bible-ref').value, LOOKUPS]"), ["Johannes 3,16", ["Johannes 3,16"]])
        self.tap(bp_verse=18)
        self.assertEqual(self.value("document.getElementById('bible-ref').value"), "Johannes 3,16-18")
        chosen = self.value(f"{grid}.children.filter(function (b) {{ return b.attrs['aria-pressed'] === 'true'; }}).map(function (b) {{ return b.textContent; }})")
        self.assertEqual(chosen, ["16", "17", "18"])
        crumbs = self.value("document.getElementById('bp-crumbs').children.map(function (c) { return c.textContent; })")
        self.assertEqual(crumbs, ["Bücher", "›", "Johannes", "›", "3", "›", "16–18"])
        self.assertEqual(self.value("document.getElementById('bp-live').hidden"), False)
        # Ganzes Kapitel
        self.js.eval("Object.assign(BIBLE.pick, {from: null, to: null}); applyBiblePick();")
        self.assertEqual(self.value("document.getElementById('bible-ref').value"), "Johannes 3")
        # Breadcrumb and back
        self.tap(bp_go="chapters")
        self.assertEqual(self.value("[BIBLE.pick.book, BIBLE.pick.chapter]"), ["JHN", None])
        self.js.eval("biblePickBack();")
        self.assertEqual(self.value("BIBLE.pick.book"), None)
        # A one-chapter book goes straight to its verses
        self.tap(bp_book="JUD")
        self.assertEqual(self.value("[BIBLE.pick.chapter, document.getElementById('bp-grid').children.length]"), [1, 25])

    def test_hidden_without_books(self):
        self.js.eval("BIBLE.books = null; renderBiblePicker();")
        self.assertEqual(self.value("document.getElementById('bible-picker').hidden"), True)


FAKE_DOM = r"""
var LOOKUPS = [];
function lookupBible(value) { LOOKUPS.push(value); }
function clearTimeout() {}
function El(tag, attrs) {
  this.tagName = tag; this.attrs = {}; this.children = []; this.dataset = {}; this.textContent = ""; this.hidden = false;
  this.disabled = false; this.className = ""; this.value = "";
  for (var k in (attrs || {})) this.setAttribute(k, attrs[k]);
}
El.prototype.setAttribute = function (k, v) {
  this.attrs[k] = String(v);
  if (k === "class") this.className = String(v);
  if (k.indexOf("data-") === 0) this.dataset[k.slice(5).replace(/-([a-z])/g, function (_, c) { return c.toUpperCase(); })] = String(v);
};
El.prototype.replaceChildren = function () { this.children = Array.prototype.slice.call(arguments); };
El.prototype.append = function () { for (var i = 0; i < arguments.length; i++) this.children.push(arguments[i]); };
El.prototype.closest = function () { return this; };
var ELEMENTS = {};
function $(id) { return ELEMENTS[id] || (ELEMENTS[id] = new El("div")); }
var document = {
  getElementById: $,
  createElement: function (tag) {
    var el = new El(tag);
    Object.defineProperty(el, "className", { get: function () { return this.attrs["class"] || ""; },
                                             set: function (v) { this.attrs["class"] = v; } });
    return el;
  },
};
"""


if __name__ == "__main__":
    unittest.main()
