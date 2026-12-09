"""Zurück and the presenter keys on the page (js/program.js, js/songs.js).

Verifies: forward keys (Page Down, →) press the big Weiter and back keys
(Page Up, ←) Zurück, space only steps a shown song, B/. and H as before;
the keys are ignored in fields, dialogs, sliders and faders (the guard comes
before the mapping); the cue bar has a Zurück key left of Weiter, ≥ 44 px,
and the dock's back key is the same call; the page's idea of what Zurück
does (programZurueckState) gives the same step and key as the service's
(song_zurueck_state, _zurueck_view) for every state; what the Zurück key
says ("Folie n/m", "Liedanfang", "Punkt davor"). The JS runs in quickjs
(skipped where it is missing, an error in CI with REQUIRE_TK=1).

Run from mixer_mute_service:  python -m tests.test_ui_program_back
"""

import json
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

from app.songs import SONG_DOWN_REASON, song_screens_down, song_zurueck_state

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
PROGRAM_JS = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
SONGS_JS = (STATIC / "js" / "songs.js").read_text(encoding="utf-8")
DOCK_JS = (STATIC / "js" / "song-dock.js").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def function_body(source: str, name: str) -> str:
    return re.search(rf"function {name}\(.*?\n\}}\n", source, re.S).group(0)


class WiringTest(unittest.TestCase):
    def test_keydown_guard_comes_before_the_mapping(self):
        handler = SONGS_JS[SONGS_JS.index('document.addEventListener("keydown"'):]
        handler = handler[:handler.index("\n});") + 4]
        mapping = handler.index("presenterKeyAction(key)")
        for guard in ('t.closest("input, textarea, select, dialog, [contenteditable]")',
                      't.closest("[role=slider], [role=radio], [role=radiogroup], [role=menu], .fader")',
                      'document.querySelector("dialog[open]")', "event.defaultPrevented"):
            self.assertLess(handler.index(guard), mapping, guard)
        self.assertIn('if (action === "next") { event.preventDefault(); presenterNext(); }', handler)
        self.assertIn('else if (action === "back") { event.preventDefault(); presenterBack(); }', handler)
        self.assertIn("programWeiterGo();", function_body(SONGS_JS, "presenterNext"))
        self.assertIn("programZurueckGo();", function_body(SONGS_JS, "presenterBack"))

    def test_back_key_in_the_cue_bar(self):
        cue = HTML[HTML.index('class="program-cue"'):HTML.index('class="program-table-wrap"')]
        self.assertLess(cue.index('id="program-stop-btn"'), cue.index('id="program-back-btn"'))
        self.assertLess(cue.index('id="program-back-btn"'), cue.index('id="program-go-btn"'))
        self.assertIn('id="program-back-sub"', cue)
        rule = re.search(r"button\.program-back \{(.*?)\}", CSS, re.S).group(1)
        self.assertGreaterEqual(int(re.search(r"min-width: (\d+)px", rule).group(1)), 44)
        self.assertGreaterEqual(int(re.search(r"min-height: (\d+)px", rule).group(1)), 44)
        go = re.search(r"button\.program-go \{(.*?)\}", CSS, re.S).group(1)
        self.assertLess(int(re.search(r"min-width: (\d+)px", rule).group(1)), int(re.search(r"min-width: (\d+)px", go).group(1)))
        self.assertIn('$("program-back-btn").addEventListener("click", programZurueckGo);', PROGRAM_JS)
        self.assertIn('startProgram("back", "/program/back", $("program-back-btn"))', function_body(PROGRAM_JS, "programZurueckGo"))
        self.assertIn('expected_step: programZurueck().key', function_body(PROGRAM_JS, "startProgram"))

    def test_dock_back_is_the_same_call(self):
        self.assertIn('else if (action === "prev") programZurueckGo();', DOCK_JS)
        self.assertNotIn('"/program/back"', DOCK_JS + SONGS_JS)


def service_back(row_song, live, count, next_id, back_id, screens):
    """The service's Zurück for the same state (app/songs.py, app/api/program.py)."""
    live = live or {"song_id": None, "slide": 0, "blank": False}
    service = SimpleNamespace(live=live, songs={"lied.foil": {}, "anderes.foil": {}},
                              slides=lambda song_id: [{}] * count, screens=lambda: screens)
    state = song_zurueck_state(service, row_song)
    if state is not None:
        return state
    key = f"row:{next_id}" if next_id else "end"
    if back_id is None:
        return {"step": "none", "key": key}
    down = ({"song_down": SONG_DOWN_REASON}
            if row_song and live["song_id"] == row_song and song_screens_down(service) else {})
    return {"step": "row", "key": key, "back_id": back_id, **down}


@unittest.skipIf(quickjs is None, "quickjs not installed")
class PresenterKeysTest(unittest.TestCase):
    def test_mapping(self):
        js = quickjs.Context()
        js.eval(function_body(SONGS_JS, "presenterKeyAction"))
        expect = {"PageDown": "next", "ArrowRight": "next", "PageUp": "back", "ArrowLeft": "back",
                  " ": "song-next", "b": "blank", ".": "blank", "h": "beamer",
                  "ArrowUp": None, "ArrowDown": None, "Enter": None, "Home": None, "a": None}
        for key, action in expect.items():
            self.assertEqual(js.eval(f"presenterKeyAction({json.dumps(key)})"), action, key)

    def test_keys_are_ignored_in_fields(self):
        # The keydown handler with a fake document: a key in a field does nothing.
        js = quickjs.Context()
        handler = SONGS_JS[SONGS_JS.index('document.addEventListener("keydown"'):]
        handler = handler[:handler.index("\n});") + 4]
        js.eval("""
            var calls = [];
            var listeners = {};
            var document = { addEventListener: function (type, fn) { listeners[type] = fn; },
                             querySelector: function () { return null; } };
            function presenterNext() { calls.push("next"); }
            function presenterBack() { calls.push("back"); }
            function songNext() { calls.push("song-next"); }
            function songBlankToggle() { calls.push("blank"); }
            function presenterBeamerToggle() { calls.push("beamer"); }
            var SONG_LIVE = { song: {} };
            function target(field) {
              return { closest: function (sel) { return field && sel.indexOf(field) >= 0 ? {} : null; } };
            }
            function press(key, field) {
              listeners.keydown({ key: key, target: target(field), altKey: false, ctrlKey: false, metaKey: false,
                                  repeat: false, defaultPrevented: false, preventDefault: function () {} });
            }
        """ + function_body(SONGS_JS, "presenterKeyAction") + handler)
        for field in ("input", "textarea", "select", "dialog", "[contenteditable]", "[role=slider]", ".fader"):
            js.eval(f"calls = []; press('ArrowRight', {json.dumps(field)}); press('ArrowLeft', {json.dumps(field)});"
                    f" press('PageDown', {json.dumps(field)});")
            self.assertEqual(json.loads(js.eval("JSON.stringify(calls)")), [], field)
        js.eval("calls = []; press('ArrowRight', null); press('ArrowLeft', null); press('PageDown', null); press('PageUp', null);")
        self.assertEqual(json.loads(js.eval("JSON.stringify(calls)")), ["next", "back", "next", "back"])


@unittest.skipIf(quickjs is None, "quickjs not installed")
class ZurueckStateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = quickjs.Context()
        cls.js.eval(re.search(r"const PROGRAM_SONG_DOWN = .*?;\n", PROGRAM_JS).group(0)
                    + function_body(PROGRAM_JS, "programZurueckState") + function_body(PROGRAM_JS, "programZurueckText"))

    def state(self, row_song, live, count, next_id, back_id):
        return json.loads(self.js.eval(
            f"JSON.stringify(programZurueckState({json.dumps(row_song)}, {json.dumps(live)}, {count},"
            f" {json.dumps(next_id)}, {json.dumps(back_id)}))"))

    def text(self, back, item):
        return json.loads(self.js.eval(f"JSON.stringify(programZurueckText({json.dumps(back)}, {json.dumps(item)}))"))

    def test_same_step_and_key_as_the_service(self):
        up, down = [{"ip": "a", "ok": True}], [{"ip": "a", "ok": False}]
        song = "lied.foil"
        cases = [
            (song, {"song_id": song, "slide": 2, "blank": False}, 3, "c", "a"),
            (song, {"song_id": song, "slide": 1, "blank": True}, 3, "c", "a"),
            (song, {"song_id": song, "slide": 2, "blank": True}, 3, None, "a"),
            (song, {"song_id": song, "slide": 0, "blank": False}, 3, "c", "a"),
            (song, {"song_id": "anderes.foil", "slide": 1, "blank": False}, 3, "c", "a"),
            (song, None, 0, "c", None),
            (None, None, 0, "c", "a"),
            (None, None, 0, None, None),
        ]
        for (row_song, live, count, next_id, back_id), screens in [(c, s) for c in cases for s in (up, down, [])]:
            page_live = {**live, "screens": screens} if live and live["song_id"] == row_song else None
            with self.subTest(row_song=row_song, live=live, screens=screens):
                self.assertEqual(self.state(row_song, page_live, count if page_live else 0, next_id, back_id),
                                 service_back(row_song, live, count, next_id, back_id, screens))

    def test_the_rows_bible_text_first(self):
        """Same steps and key as app/api/bible.py bible_step_state("back"),
        and before the song (Zurück undoes Weiter's last step first)."""
        from app.api.bible import bible_step_state
        page = {"label": "Psalm 23,1–2"}
        for on_air, row, page_no, pages in [(True, "a", 0, 3), (True, "a", 2, 3), (False, "a", 1, 3),
                                            (True, "x", 1, 3), (True, "a", 0, 1)]:
            live = {"on_air": on_air, "row": row, "version": 7, "page": page_no, "pages": pages, "current": page,
                    "labels": [f"S{i}" for i in range(pages)]}
            service = SimpleNamespace(on_air=on_air, source_row=row, version=7, page=page_no, pages=[page] * pages,
                                      current=lambda: page)
            with self.subTest(live=live):
                js = json.loads(self.js.eval(
                    f"JSON.stringify(programZurueckState(null, null, 0, 'b', 'c', 'a', {json.dumps(live)}))"))
                js.pop("label", None)
                expected = bible_step_state(service, "a", "back") or {"step": "row", "key": "row:b", "back_id": "c"}
                self.assertEqual(js, expected)
        song = {"song_id": "lied.foil", "slide": 2, "blank": False, "screens": [{"ok": True}]}
        live = {"on_air": True, "row": "a", "version": 7, "page": 1, "pages": 2, "current": page, "labels": ["S0", "S1"]}
        js = json.loads(self.js.eval(
            f"JSON.stringify(programZurueckState('lied.foil', {json.dumps(song)}, 3, 'b', 'c', 'a', {json.dumps(live)}))"))
        self.assertEqual((js["step"], js["page"]), ("page", 0))
        said = self.text(js, None)
        self.assertEqual(said["sub"], "Seite 1/2")
        said = self.text({**js, "step": "start", "page": 0}, None)
        self.assertEqual(said["sub"], "Erste Seite")

    def test_what_the_key_says(self):
        live = {"song_id": "lied.foil", "slide": 2, "blank": False, "screens": [{"ok": True}]}
        self.assertEqual(self.text(self.state("lied.foil", live, 3, "c", "a"), None)["sub"], "Folie 2/3")
        said = self.text(self.state("lied.foil", {**live, "slide": 0}, 3, "c", "a"), None)
        self.assertEqual(said["sub"], "Liedanfang")
        self.assertIn("bleibt im Lied", said["title"])
        said = self.text(self.state(None, None, 0, "c", "a"), {"title": "Begrüßung"})
        self.assertEqual(said["sub"], "Punkt davor")
        self.assertIn("„Begrüßung“ als Nächstes wählen – startet nichts", said["title"])
        self.assertEqual(self.text(self.state(None, None, 0, "c", None), None)["sub"], "")


if __name__ == "__main__":
    unittest.main(verbosity=2)
