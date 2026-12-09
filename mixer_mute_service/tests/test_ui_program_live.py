"""The live flow around the Programm (js/program-live.js, css/program-live.css,
the song dock's chip line and the cue bar's countdown).

Verifies: "Noch sichtbar" names a song still on screen that is not the
running row's (not when black or the row's own), and a Bible text on air
from another row or by hand (not while every output is off); the running
row's Bible dock ("ready": Einblenden and a key per passage; "live": its
pages, the passage on air marked, the others a tap away, Ausblenden);
"Johannes 3,16–17" and "Johannes 3,16-17" are the same passage; skipped rows
are those above the running one that did not run today (not hidden ones);
the quick status poll reads the list anew only when the run moved; the
countdown is left out for another day's plan before the run started, kept
during a run; wiring: markup, load order, hooks, the "?" key, ≥ 44 px keys,
no clash with the page's layout classes; the song dock's slide chips get
their own line below 1200 px; the local test runner's song library parses.
The JS runs in quickjs (skipped where it is missing, an error in CI with
REQUIRE_TK=1).

Run from mixer_mute_service:  python -m tests.test_ui_program_live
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

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
LIVE_JS = (STATIC / "js" / "program-live.js").read_text(encoding="utf-8")
PROGRAM_JS = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
SONGS_JS = (STATIC / "js" / "songs.js").read_text(encoding="utf-8")
BIBLE_JS = (STATIC / "js" / "bible.js").read_text(encoding="utf-8")
MAIN_JS = (STATIC / "js" / "main.js").read_text(encoding="utf-8")
LIVE_CSS = (STATIC / "css" / "program-live.css").read_text(encoding="utf-8")
DOCK_CSS = (STATIC / "css" / "song-dock.css").read_text(encoding="utf-8")
APP_CSS = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
HTML = (STATIC / "index.html").read_text(encoding="utf-8")


def function_body(source: str, name: str) -> str:
    return re.search(rf"function {name}\(.*?\n\}}\n", source, re.S).group(0)


PURE = ["bibleRefKey", "programRowReferences", "programLeftover", "programBibleDock",
        "programSkippedIds", "programStatusSig"]


@unittest.skipIf(quickjs is None, "quickjs not installed")
class PureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = quickjs.Context()
        cls.js.eval("".join(function_body(LIVE_JS, name) for name in PURE)
                    + re.search(r"const PROGRAM_COUNTDOWN_MAX_S = .*?;\n", PROGRAM_JS).group(0)
                    + function_body(PROGRAM_JS, "programCountdownShown"))

    def call(self, name, *args):
        return json.loads(self.js.eval(f"JSON.stringify({name}({', '.join(json.dumps(a) for a in args)}))"))

    # ---- Noch sichtbar ----
    def leftover(self, **state):
        base = {"currentId": "r1", "rowSong": None, "song": None, "bible": None}
        return self.call("programLeftover", {**base, **state})

    def test_song_of_another_row_is_named(self):
        song = {"song_id": "Weite Wege.foil", "blank": False, "title": "Weite Wege", "slide": 0, "slide_count": 5}
        self.assertEqual(self.leftover(song=song), [{"kind": "song", "text": "Weite Wege", "sub": "Folie 1/5"}])
        self.assertEqual(self.leftover(song=song, currentId=None)[0]["kind"], "song")   # nothing runs
        self.assertEqual(self.leftover(song={**song, "title": ""})[0]["text"], "Weite Wege")   # the file name

    def test_black_or_the_rows_own_song_is_not(self):
        song = {"song_id": "Weite Wege.foil", "blank": False, "title": "Weite Wege", "slide": 2, "slide_count": 5}
        self.assertEqual(self.leftover(song={**song, "blank": True}), [])
        self.assertEqual(self.leftover(song=song, rowSong="Weite Wege.foil"), [])
        self.assertEqual(self.leftover(song={**song, "song_id": None}), [])

    def test_bible_text_outside_the_running_row(self):
        bible = {"on_air": True, "row": "r0", "label": "Johannes 3,16", "page": 0, "pages": 2, "any_on": True}
        self.assertEqual(self.leftover(bible=bible), [{"kind": "bible", "text": "Johannes 3,16", "sub": "Seite 1/2"}])
        self.assertEqual(self.leftover(bible={**bible, "row": None})[0]["kind"], "bible")   # shown by hand
        self.assertEqual(self.leftover(bible={**bible, "row": "r1"}), [])   # the running row's own
        self.assertEqual(self.leftover(bible={**bible, "on_air": False}), [])
        self.assertEqual(self.leftover(bible={**bible, "any_on": False}), [])   # every output off: nothing visible

    # ---- Bible dock ----
    ITEM = {"id": "r1", "bible": "Johannes 3,16-17\nPsalm 23,1-4"}

    def test_no_dock_without_passages(self):
        self.assertIsNone(self.call("programBibleDock", {"id": "r1", "bible": ""}, None))
        self.assertIsNone(self.call("programBibleDock", {"id": "r1", "bible": " \n ; "}, None))

    def test_ready_until_this_rows_text_is_on_air(self):
        dock = self.call("programBibleDock", self.ITEM, None)
        self.assertEqual(dock["mode"], "ready")
        self.assertEqual([r["reference"] for r in dock["references"]], ["Johannes 3,16-17", "Psalm 23,1-4"])
        for bible in ({"on_air": True, "row": "r0", "pages": 1, "page": 0, "value": "x"},      # another row's
                      {"on_air": False, "row": "r1", "pages": 1, "page": 0, "value": "x"},     # chosen, not shown
                      {"on_air": True, "row": "r1", "pages": 1, "page": 0, "value": "x", "any_on": False}):
            self.assertEqual(self.call("programBibleDock", self.ITEM, bible)["mode"], "ready", bible)

    def test_live_pages_and_the_passage_on_air(self):
        bible = {"on_air": True, "row": "r1", "page": 1, "pages": 2, "labels": ["Johannes 3,16", "Johannes 3,17"],
                 "value": "Johannes 3,16–17", "any_on": True}
        dock = self.call("programBibleDock", self.ITEM, bible)
        self.assertEqual(dock["mode"], "live")
        self.assertEqual((dock["page"], dock["page_count"]), (1, 2))
        self.assertEqual([p["current"] for p in dock["pages"]], [False, True])
        self.assertEqual([r["current"] for r in dock["references"]], [True, False])   # en dash = hyphen
        whole = self.call("programBibleDock", self.ITEM, {**bible, "value": "Johannes 3,16-17; Psalm 23,1-4"})
        self.assertEqual([r["current"] for r in whole["references"]], [False, False])

    def test_reference_key(self):
        self.assertEqual(self.call("bibleRefKey", "Johannes  3,16–17"), self.call("bibleRefKey", "johannes 3,16-17"))
        self.assertEqual(self.call("programRowReferences", {"bible": "Joh 3,16; Ps 23\r\n\nRöm 8,28"}),
                         ["Joh 3,16", "Ps 23", "Röm 8,28"])

    # ---- skipped rows ----
    def test_skipped_rows(self):
        items = [{"id": "a"}, {"id": "b", "played": True}, {"id": "c"}, {"id": "d", "hidden": True},
                 {"id": "e"}, {"id": "f"}]
        played = "item => !!item.played"
        ids = lambda current: json.loads(self.js.eval(
            f"JSON.stringify([...programSkippedIds({json.dumps(items)}, {json.dumps(current)}, {played})].sort())"))
        self.assertEqual(ids("e"), ["a", "c"])
        self.assertEqual(ids("a"), [])
        self.assertEqual(ids(None), [])   # nothing runs (a reset): none skipped

    # ---- quick status poll ----
    def test_status_signature_moves_only_with_the_run(self):
        status = {"current_id": "a", "next_id": "b", "back_id": None, "next_chosen": False, "started": 1,
                  "running": [{"start": "x"}], "live_seconds": 12, "camera": {"seq": 1}}
        same = {**status, "live_seconds": 99, "camera": {"seq": 2}}
        self.assertEqual(self.call("programStatusSig", status), self.call("programStatusSig", same))
        for change in ({"current_id": "b"}, {"next_id": "c"}, {"next_chosen": True}, {"started": 0},
                       {"running": []}, {"back_id": "z"}):
            self.assertNotEqual(self.call("programStatusSig", status), self.call("programStatusSig", {**status, **change}))
        self.assertEqual(self.call("programStatusSig", None), "")

    # ---- countdown ----
    def test_countdown_left_out_for_another_days_plan(self):
        self.assertTrue(self.call("programCountdownShown", -600, False))
        self.assertTrue(self.call("programCountdownShown", 3 * 3600, False))
        self.assertFalse(self.call("programCountdownShown", -(11 * 3600 + 56 * 60), False))   # the evening before
        self.assertFalse(self.call("programCountdownShown", 5 * 3600, False))
        self.assertTrue(self.call("programCountdownShown", -5 * 3600, True))   # during a run: always (overrun)


class WiringTest(unittest.TestCase):
    def test_markup(self):
        cue_end = HTML.index('<div class="program-table-wrap">')
        self.assertLess(HTML.index('class="program-cue"'), HTML.index('id="program-leftover"'))
        self.assertLess(HTML.index('id="program-leftover"'), cue_end)
        self.assertIn('id="program-keys-btn"', HTML[HTML.index('id="program-head-menu"'):])
        self.assertIn('<dialog id="program-keys-dialog"', HTML)
        self.assertRegex(HTML, r'<link rel="stylesheet" href="css/program-live\.css\?v=__BUILD_ID__"')

    def test_load_order(self):
        scripts = re.findall(r'<script src="js/([^"?]+)', HTML)
        self.assertLess(scripts.index("bible.js"), scripts.index("program-live.js"))
        self.assertLess(scripts.index("program-live.js"), scripts.index("main.js"))

    def test_hooks(self):
        render = function_body(PROGRAM_JS, "renderProgramItems")
        self.assertLess(render.index("renderProgramLive();"), render.index("followProgramRun();"))
        self.assertIn('renderProgramLive === "function") renderProgramLive();', function_body(SONGS_JS, "renderSongLive"))
        self.assertIn('renderProgramLive === "function") renderProgramLive();', function_body(BIBLE_JS, "renderBible"))
        self.assertIn("startProgramQuickStatus();", MAIN_JS)
        self.assertIn('if (key === "?") return "keys";', function_body(SONGS_JS, "presenterKeyAction"))
        self.assertIn("openProgramKeys();", SONGS_JS[SONGS_JS.index('document.addEventListener("keydown"'):])
        self.assertIn('$("program-keys-btn").addEventListener("click"', PROGRAM_JS)

    def test_quick_poll_never_races_a_press(self):
        quick = function_body(LIVE_JS, "refreshProgramStatusQuick")
        self.assertLess(quick.index("PROGRAM_BUSY.size"), quick.index('api("GET", "/program/status")'))
        self.assertIn("if (sig !== known) await refreshProgramState();", quick)

    def test_dock_keys_use_the_running_rows_calls(self):
        init = function_body(LIVE_JS, "initProgramLive")
        for call in ("showBible(current.bible, current.id)", "showBible(key.dataset.ref, current.id)",
                     "turnBiblePage({ index: Number(key.dataset.page) })", "hideBible()",
                     'songAction("/songs/blank")'):
            self.assertIn(call, init)
        self.assertEqual(init.count("programLiveArmed(key)"), 2)   # both strips drop taps right after appearing

    def test_targets_and_no_layout_class_clash(self):
        self.assertRegex(LIVE_CSS, r"button\.bible-dock-key \{[^}]*min-height: 52px; min-width: 52px;")
        self.assertRegex(LIVE_CSS, r"button\.program-leftover-key \{[^}]*min-height: 44px;")
        # A key named "page" got the page layout (body:not(.stage-on) .page) once.
        layout = set(re.findall(r"(?<![\w-])\.([a-z][\w-]*)\s*\{", APP_CSS))
        used = set(re.findall(r'key\("([\w-]+)"', LIVE_JS))
        self.assertTrue(used)
        self.assertEqual(used & layout, set())
        self.assertNotIn("page", used)

    def test_bible_passage_keys_wrap_from_the_left_in_even_columns(self):
        rule = re.search(r"\.bible-dock-keys \{([^}]*)\}", LIVE_CSS).group(1)
        self.assertIn("display: grid;", rule)
        self.assertIn("grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));", rule)
        self.assertNotIn("flex-end", rule)
        self.assertNotRegex(LIVE_CSS, r"\.bible-dock-ref \{[^}]*margin-right: auto")
        # Show / hide keys still fit one column.
        for cls in ("bd-show", "bd-hide"):
            width = re.search(rf"button\.bible-dock-key\.{cls} \{{[^}}]*min-width: (\d+)px", LIVE_CSS)
            self.assertLessEqual(int(width.group(1)), 150)

    def test_song_dock_chips_get_their_own_line_below_1200(self):
        block = DOCK_CSS[DOCK_CSS.index("@container (max-width: 1199px)"):]
        block = block[:block.index("\n}\n")]
        self.assertIn(".song-dock .sd-mid { grid-column: 1 / -1; grid-row: 1; }", block)
        self.assertIn("grid-template-columns: 72px minmax(0, 1fr) auto auto 148px", block)   # 5 keys under them
        narrow = DOCK_CSS[DOCK_CSS.index("@container (max-width: 860px)"):]
        self.assertIn("grid-template-columns: 60px minmax(0, 1fr) auto auto 124px", narrow[:narrow.index("\n}\n")])


class LocalTestSongsTest(unittest.TestCase):
    def test_fake_library_parses(self):
        from app.songs import SongService
        from tools.run_local_test import FAKE_SONGS, fake_song_files

        songs, errors = SongService.parse_library(fake_song_files())
        self.assertEqual(errors, [])
        self.assertEqual(len(songs), len(FAKE_SONGS))
        self.assertTrue(all(len(song["slides"]) >= 3 for song in songs.values()))


if __name__ == "__main__":
    unittest.main()
