"""The song of a program row is chosen on its Liedtext step (app/static:
js/program.js, js/songs.js, css/app.css).

Verifies: the row editor has no Liedtext field of its own any more; the
Liedtext step in the Desktop steps is a key that opens the song search
(number, book or title) and shows the song as "GHS 123 · Titel", or "Lied
wählen…" while it has none; "Kein Lied" empties the step, its ✕ removes it
with its song; a new row starts with an empty Liedtext step; adding the step
goes straight on to the song; an older row with a song shows its step; a
shortcut's Liedtext step is the song of the row it is loaded into; an empty
step is left out of the row's summary chips; the step's label wraps instead
of being cut off, and its keys are tap-sized. The real functions of
program.js run in quickjs on a small fake DOM (skipped where quickjs is
missing). That an empty step runs nothing: tests/test_row_files.py.

Run from mixer_mute_service:  python -m tests.test_song_step
"""

import json
import re
import unittest
from pathlib import Path

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    quickjs = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
PROGRAM = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
SONGS = (STATIC / "js" / "songs.js").read_text(encoding="utf-8")
FILES = (STATIC / "js" / "files.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "app.css").read_text(encoding="utf-8")


def function_body(source: str, name: str) -> str:
    return re.search(rf"(?m)^function {name}\(.*?\n\}}\n", source, re.S).group(0)


def const_line(source: str, name: str) -> str:
    return re.search(rf"(?m)^const {name}\b.*?;\n", source, re.S).group(0)


def css_rule(selector: str) -> str:
    return re.search(rf"(?m)^{re.escape(selector)} \{{(.*?)\}}", CSS, re.S).group(1)


# Elements with children, classes, dataset and attributes; querySelector for
# simple selectors (tag, .class, [attr], [attr="v"], ":scope > ...").
FAKE_DOM = r"""
var EVENTS = [], SEARCH = null;
function camel(name) { return name.replace(/-([a-z])/g, function (_, c) { return c.toUpperCase(); }); }
function El(tag) {
  this.tagName = tag.toUpperCase(); this.children = []; this.parent = null; this.classes = [];
  this.dataset = {}; this.attributes = {}; this.hidden = false; this.value = ""; this.type = "";
  this.title = ""; this.ownText = ""; this.html = "";
}
Object.defineProperty(El.prototype, "className", {
  get: function () { return this.classes.join(" "); },
  set: function (v) { this.classes = String(v).split(/\s+/).filter(Boolean); },
});
Object.defineProperty(El.prototype, "classList", { get: function () {
  var el = this;
  return {
    add: function () { for (var i = 0; i < arguments.length; i++) if (el.classes.indexOf(arguments[i]) < 0) el.classes.push(arguments[i]); },
    remove: function (c) { el.classes = el.classes.filter(function (x) { return x !== c; }); },
    contains: function (c) { return el.classes.indexOf(c) >= 0; },
    toggle: function (c, on) { if (on === undefined) on = !this.contains(c); if (on) this.add(c); else this.remove(c); },
  };
} });
Object.defineProperty(El.prototype, "textContent", {
  get: function () { return this.ownText + this.children.map(function (c) { return c.textContent; }).join(""); },
  set: function (v) { this.ownText = String(v); this.children = []; },
});
Object.defineProperty(El.prototype, "innerHTML", {
  get: function () { return this.html; },
  set: function (v) { this.html = String(v); this.children = []; this.ownText = ""; },
});
Object.defineProperty(El.prototype, "isConnected", { get: function () {
  var e = this; while (e.parent) e = e.parent; return e === ROOT;
} });
El.prototype.setAttribute = function (k, v) { this.attributes[k] = String(v); };
El.prototype.getAttribute = function (k) { return k in this.attributes ? this.attributes[k] : null; };
El.prototype.appendChild = function (c) {
  if (c.parent) c.parent.children = c.parent.children.filter(function (x) { return x !== c; });
  c.parent = this; this.children.push(c); return c;
};
El.prototype.append = function () { for (var i = 0; i < arguments.length; i++) this.appendChild(arguments[i]); };
El.prototype.replaceChildren = function () {
  var kids = Array.prototype.slice.call(arguments);
  this.children.forEach(function (c) { c.parent = null; });
  this.children = []; this.ownText = "";
  for (var i = 0; i < kids.length; i++) this.appendChild(kids[i]);
};
El.prototype.focus = function () { document.activeElement = this; };
El.prototype.dispatchEvent = function (ev) { EVENTS.push({ type: ev.type, field: this.dataset.programField || "" }); return true; };
function parseCompound(sel) {
  var m = /^([a-z]+)?((?:\.[\w-]+|\[[\w-]+(?:="[^"]*")?\])*)$/i.exec(sel.trim());
  if (!m) throw new Error("selector not supported: " + sel);
  var parts = { tag: m[1] ? m[1].toUpperCase() : null, classes: [], attrs: [] };
  (m[2].match(/\.[\w-]+|\[[^\]]+\]/g) || []).forEach(function (p) {
    if (p[0] === ".") parts.classes.push(p.slice(1));
    else { var a = /^\[([\w-]+)(?:="([^"]*)")?\]$/.exec(p); parts.attrs.push({ name: a[1], value: a[2] }); }
  });
  return parts;
}
El.prototype.attr = function (name) {
  if (name.indexOf("data-") === 0) { var k = camel(name.slice(5)); return k in this.dataset ? String(this.dataset[k]) : null; }
  if (name === "type") return this.type || null;
  return this.getAttribute(name);
};
El.prototype.matches = function (sel) {
  var p = parseCompound(sel), el = this;
  if (p.tag && p.tag !== el.tagName) return false;
  if (!p.classes.every(function (c) { return el.classes.indexOf(c) >= 0; })) return false;
  return p.attrs.every(function (a) { var v = el.attr(a.name); return v !== null && (a.value === undefined || v === a.value); });
};
El.prototype.closest = function (sel) { for (var e = this; e; e = e.parent) if (e.matches(sel)) return e; return null; };
El.prototype.querySelectorAll = function (sel) {
  var out = [], scope = /^:scope\s*>\s*/.test(sel), compound = sel.replace(/^:scope\s*>\s*/, "");
  (function walk(el, depth) {
    el.children.forEach(function (c) {
      if (c.matches(compound)) out.push(c);
      if (!scope) walk(c, depth + 1);
    });
  })(this, 0);
  return out;
};
El.prototype.querySelector = function (sel) { return this.querySelectorAll(sel)[0] || null; };
var document = { activeElement: null, createElement: function (tag) { return new El(tag); } };
var ROOT = new El("tbody");
function Event(type, opts) { this.type = type; this.bubbles = !!(opts && opts.bubbles); }
"""

STUBS = r"""
var PROGRAM_BUTTONS = [], PROGRAM_LIGHT_SCENES = [], PROGRAM_CAMERAS = [], PROGRAM_CAMERA_PRESETS = {};
var PROGRAM_DESKTOP_PROFILES = [{ id: "bild1", title: "Bild 1" }];
var FILE_BROWSE_AVAILABLE = false;
var ICON_PLUS = "<svg></svg>";
var SONG_INDEX = new Map([["neu.foil", { id: "neu.foil", title: "Neues Lied", number: "12" }]]);
function songLabel(song) { return "GHS " + song.number + " · " + song.title; }  // the real one: tests/test_song_labels.py
function parseViaAction(v) { var r = v.slice(4).split("|"); return { profile: r[0], path: r.slice(1).join("|") }; }
function parseFileAction(v) { var r = v.slice(5).split("|"); return { ip: r[0], path: r.slice(1).join("|") }; }
function fileBaseName(p) { return p.split(/[\\/]/).pop(); }
function fileProfileOptions() { return []; }
function setSelectOptions() {}
function programLegacyLabel(v) { return v; }
function rowFileChipText(v) { return v; }
function isRowFile(v) { return isFileAction(v) || isViaAction(v); }
function openSongSearch(anchor, onPick, allowNone, options) {
  SEARCH = { anchor: anchor, onPick: onPick, allowNone: allowNone === undefined ? true : allowNone };
}
// A row as js/program.js builds it: the title field, the steps box.
function row(item, shortcut) {
  var tr = new El("tr"), title = new El("input");
  title.dataset.programField = "title"; title.value = item.title || "";
  tr.append(title, buildProgramDesktop(item, !!shortcut));
  ROOT.appendChild(tr);
  return tr;
}
function box(tr) { return tr.querySelector(".program-desktop"); }
function steps(tr) { return readSteps(box(tr).querySelector(':scope > [data-program-field="desktop"]')); }
function song(tr) { var s = box(tr).querySelector(':scope > [data-program-field="song"]'); return s ? s.value : null; }
function chip(tr) { var p = tr.querySelector("[data-song-step]"); return p ? p.parent : null; }
function chipText(tr) { return tr.querySelector("[data-song-step]").querySelector(".program-desktop-chip-label").textContent; }
"""


@unittest.skipIf(quickjs is None, "quickjs not installed")
class SongStepTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(FAKE_DOM)
        for line in FILES.splitlines():
            if line.startswith(("function isFileAction", "function isViaAction")):
                self.js.eval(line)
        for name in ("ICON_CLEAR", "ICON_SONG", "ICON_EARLIER", "STEP_FREEZE",
                     "ICON_PATH_RESET", "STEP_PSEUDO"):
            self.js.eval(const_line(PROGRAM, name))
        self.js.eval(STUBS)
        core = (STATIC / "js" / "core.js").read_text(encoding="utf-8")
        for name in ("put", "putAttr"):
            self.js.eval(function_body(core, name))
        for name in ("readSteps", "writeSteps", "stepProfileId", "stepProfile", "programStepLabel",
                     "buildProgramDesktop", "programRowSong", "syncProgramDesktop", "commitProgramSteps",
                     "changeProgramDesktop", "pickStepSong", "programChips"):
            self.js.eval(function_body(PROGRAM, name))

    def val(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def test_an_empty_step_says_choose_a_song(self):
        self.js.eval('var r = row({ desktop: ["@song"] });')
        self.assertEqual(self.val("chipText(r)"), "1. Liedtext · Lied wählen…")
        self.assertTrue(self.val('chip(r).classList.contains("song-empty")'))
        self.assertEqual(self.val("r.querySelectorAll('[data-choice-remove]').length"), 1)  # ✕ removes it
        self.assertEqual(self.val('r.querySelector("[data-song-step]").tagName'), "BUTTON")

    def test_tapping_the_step_opens_the_search_and_takes_the_song(self):
        self.js.eval('var r = row({ desktop: ["bild1", "@song"] }); pickStepSong(r.querySelector("[data-song-step]"));')
        self.assertTrue(self.val('SEARCH.anchor === r.querySelector("[data-song-step]")'))
        self.assertTrue(self.val("SEARCH.allowNone"))  # "Kein Lied" empties the step
        self.js.eval('SEARCH.onPick(SONG_INDEX.get("neu.foil"));')
        self.assertEqual(self.val("song(r)"), "neu.foil")
        self.assertEqual(self.val("steps(r)"), ["bild1", "@song"])  # the step keeps its place
        self.assertEqual(self.val("chipText(r)"), "2. Liedtext · GHS 12 · Neues Lied")
        self.assertFalse(self.val('chip(r).classList.contains("song-empty")'))
        self.assertEqual(self.val('r.querySelector("[data-program-field=\\"title\\"]").value'), "Neues Lied")
        self.assertEqual(self.val("EVENTS"), [{"type": "change", "field": "song"}])  # saved
        # another song: the title the user has stays
        self.js.eval('SONG_INDEX.set("b.foil", { id: "b.foil", title: "B", number: "7" }); '
                     'pickStepSong(r.querySelector("[data-song-step]")); SEARCH.onPick(SONG_INDEX.get("b.foil"));')
        self.assertEqual(self.val("[song(r), chipText(r)]"), ["b.foil", "2. Liedtext · GHS 7 · B"])
        self.assertEqual(self.val('r.querySelector("[data-program-field=\\"title\\"]").value'), "Neues Lied")

    def test_kein_lied_empties_the_step_and_keeps_it(self):
        self.js.eval('var r = row({ desktop: ["@song"], song: "neu.foil" }); '
                     'pickStepSong(r.querySelector("[data-song-step]")); SEARCH.onPick(null);')
        self.assertEqual(self.val("[song(r), steps(r), chipText(r)]"), ["", ["@song"], "1. Liedtext · Lied wählen…"])

    def test_its_cross_removes_the_step_with_its_song(self):
        self.js.eval('var r = row({ desktop: ["@song", "bild1"], song: "neu.foil" });')
        self.assertEqual(self.val('r.querySelector("[data-choice-remove=\\"0\\"]").title'), "Liedtext und Lied entfernen")
        self.js.eval('changeProgramDesktop(r.querySelector("[data-choice-remove=\\"0\\"]"));')
        self.assertEqual(self.val("[song(r), steps(r)]"), ["", ["bild1"]])
        self.assertEqual(self.val("EVENTS.length"), 1)  # one save for both

    def test_adding_the_step_goes_on_to_the_song(self):
        self.js.eval('var r = row({ desktop: ["bild1"] }); '
                     'var add = r.querySelectorAll("[data-choice-add]").filter(function (k) { return k.dataset.choiceAdd === "@song"; })[0];')
        self.assertEqual(self.val("add.textContent"), "Liedtext")
        self.js.eval("changeProgramDesktop(add);")
        self.assertEqual(self.val("steps(r)"), ["bild1", "@song"])
        self.assertTrue(self.val('SEARCH && SEARCH.anchor === r.querySelector("[data-song-step]")'))

    def test_an_older_row_with_a_song_shows_its_step_last(self):
        self.js.eval('var r = row({ desktop: ["bild1"], song: "neu.foil" });')
        self.assertEqual(self.val("steps(r)"), ["bild1", "@song"])  # as it ran: the song last
        self.assertEqual(self.val("chipText(r)"), "2. Liedtext · GHS 12 · Neues Lied")
        self.assertEqual(self.val("EVENTS"), [])  # saved with the row's next change

    def test_a_song_missing_from_the_library_keeps_its_file_name(self):
        self.js.eval('var r = row({ desktop: ["@song"], song: "alt.foil" });')
        self.assertEqual(self.val("chipText(r)"), "1. Liedtext · alt")

    def test_a_shortcut_has_no_song_of_its_own(self):
        self.js.eval('var r = row({ desktop: ["@song"] }, true);')
        self.assertIsNone(self.val('r.querySelector("[data-song-step]")'))
        self.assertIsNone(self.val("song(r)"))
        self.assertIn("Liedtext · Lied des Programmpunkts",
                      self.val('r.querySelector(".program-desktop-chip-label").textContent'))
        self.js.eval('var add = r.querySelectorAll("[data-choice-remove]")[0]; changeProgramDesktop(add);')
        self.assertEqual(self.val("[steps(r), SEARCH]"), [[], None])

    def test_summary_chips_leave_an_empty_step_out(self):
        self.assertEqual(self.val('programChips({ desktop: ["@song"], song: null })'), [])
        self.assertEqual(self.val('programChips({ desktop: ["bild1", "@song"], song: "neu.foil" }).map(function (c) { return c.label + " " + c.text; })'),
                         ["1. Bild 1", "2. Liedtext · GHS 12 · Neues Lied"])


class SongStepWiringTests(unittest.TestCase):
    def test_no_liedtext_field_in_the_row_any_more(self):
        for gone in ('edit("Liedtext"', "buildProgramAction", "buildSongPicker", "syncProgramAction",
                     "pickProgramAction", "clearProgramAction", "syncSongStep"):
            self.assertNotIn(gone, PROGRAM, gone)
        self.assertNotIn("song-pick-btn", SONGS)
        self.assertNotIn("SongPicker", SONGS)
        self.assertNotIn("pc-lyrics", CSS)
        self.assertNotIn("song-pick-btn", CSS)
        self.assertNotIn("program-action-link", CSS + FILES + PROGRAM)

    def test_a_new_row_starts_with_an_empty_liedtext_step(self):
        self.assertIn("buildProgramRow({ time: nextProgramTime(), group, desktop: [STEP_SONG] }, true)",
                      function_body(PROGRAM, "renderProgramItems"))

    def test_the_step_key_opens_the_search(self):
        self.assertIn('event.target.closest("[data-song-step]")', PROGRAM)
        self.assertIn("return pickStepSong(songStep);", PROGRAM)
        self.assertIn("openSongSearch(button,", function_body(PROGRAM, "pickStepSong"))
        # a library loaded later: the steps get the songs' labels
        self.assertIn('document.querySelectorAll(".program-desktop").forEach(syncProgramDesktop)', SONGS)
        self.assertIn("buildProgramDesktop(item, shortcut)", function_body(PROGRAM, "buildProgramRow"))


class SongStepLayoutTests(unittest.TestCase):
    def test_labels_wrap_instead_of_being_cut_off(self):
        label = css_rule(".program-desktop-chip-label")
        self.assertIn("white-space: normal", label)
        self.assertIn("overflow-wrap: anywhere", label)
        self.assertIn("-webkit-line-clamp: 2", label)  # "…" only after a second line
        self.assertIn("min-width: 0", label)
        self.assertNotIn("nowrap", label)
        chip = css_rule(".program-desktop-chip")
        self.assertIn("max-width: 100%", chip)  # never wider than its column

    def test_a_file_key_gives_way_before_the_name(self):
        # beside "(Pfad der Taste)" / a file name the step's name keeps its width
        self.assertRegex(CSS, r"\.program-desktop-chip:has\(> \.step-path, > \.step-profile\) > \.program-desktop-chip-label \{ flex-shrink: 0; max-width: 60%; \}")
        self.assertIn("min-width: 72px", css_rule(".program-table button.step-path"))
        self.assertIn("-webkit-line-clamp: 3", CSS[CSS.index("button.song-step-pick .program-desktop-chip-label"):][:120])

    def test_the_song_key_is_tap_sized_and_shrinks(self):
        rule = css_rule(".program-table button.song-step-pick")
        self.assertGreaterEqual(int(re.search(r"min-height: (\d+)px", rule).group(1)), 44)
        self.assertIn("min-width: 0", rule)
        for key in (".program-table button.program-desktop-remove", ".program-table button.program-desktop-earlier"):
            rule = css_rule(key)
            self.assertIn("width: 44px", rule)
            self.assertIn("height: 44px", rule)


if __name__ == "__main__":
    unittest.main(verbosity=2)
