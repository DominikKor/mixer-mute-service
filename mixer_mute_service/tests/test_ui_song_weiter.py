"""The big Weiter key in the running row's song (app/static/js/program.js).

Verifies: the cue bar's Weiter, the song dock's Weiter and Bild ab all go
through programWeiterGo (one call, POST /program/next) and send the state
they mean ("expected_step"); the page's idea of what the next press does
(programWeiterState) gives the same step and key as the service's
(song_weiter_state, _weiter_view) for every state; what the key and the
"Als Nächstes" line say: "Nächste Folie" with the slide, "Schwarz" with the
row after it, the next row's name, the end; the key has its small second
line only in a song. The JS parts run in quickjs (skipped where it is
missing, an error in CI with REQUIRE_TK=1).

Run from mixer_mute_service:  python -m tests.test_ui_song_weiter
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

from app.songs import SONG_DOWN_REASON, song_screens_down, song_weiter_state

ROOT = Path(__file__).resolve().parent.parent
STATIC = ROOT / "app" / "static"
PROGRAM_JS = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
DOCK_JS = (STATIC / "js" / "song-dock.js").read_text(encoding="utf-8")
SONGS_JS = (STATIC / "js" / "songs.js").read_text(encoding="utf-8")


def function_body(source: str, name: str) -> str:
    return re.search(rf"function {name}\(.*?\n\}}\n", source, re.S).group(0)


class WiringTest(unittest.TestCase):
    def test_every_weiter_is_one_call(self):
        self.assertIn('$("program-go-btn").addEventListener("click", programWeiterGo);', PROGRAM_JS)
        self.assertIn('startProgram("next", "/program/next", $("program-go-btn"))', function_body(PROGRAM_JS, "programWeiterGo"))
        self.assertIn('else if (action === "next") programWeiterGo();', DOCK_JS)
        self.assertIn("programWeiterGo();", function_body(SONGS_JS, "presenterNext"))
        self.assertNotIn('"/program/next"', DOCK_JS + SONGS_JS)   # only through programWeiterGo

    def test_sends_the_state_it_means(self):
        start = function_body(PROGRAM_JS, "startProgram")
        self.assertIn("expected_step: programWeiter().key", start)
        self.assertIn("expected_next_id: PROGRAM_STATUS.next_id", start)
        self.assertIn("programBibleAnswer(result)", start)
        self.assertIn('songAction("/program/next", { expected_step: weiter.key })', function_body(PROGRAM_JS, "programWeiterGo"))

    def test_key_has_a_second_line(self):
        html = (STATIC / "index.html").read_text(encoding="utf-8")
        go = re.search(r'<button id="program-go-btn"[^>]*>(.*?)</button>', html).group(1)
        self.assertIn('<span class="program-go-text">Weiter</span>', go)
        self.assertIn('id="program-go-sub"', go)
        cue = function_body(PROGRAM_JS, "updateProgramCue")
        self.assertIn('put($("program-go-sub"), "hidden", !said.sub);', cue)
        self.assertIn('put(go, "disabled", weiter.step === "end"', cue)

    def test_a_poll_never_puts_an_old_slide_back(self):
        poll = function_body(SONGS_JS, "refreshSongLive")
        self.assertIn("steps === SONG_LIVE_STEPS", poll)
        self.assertIn("SONG_LIVE_STEPS++;", function_body(PROGRAM_JS, "startProgram"))
        self.assertIn("SONG_LIVE_STEPS++;", function_body(SONGS_JS, "takeSongAnswer"))
        self.assertIn("SONG_LIVE_STEPS++;", function_body(SONGS_JS, "songAction"))


def service_state(row_song, live, count, next_id, screens):
    """The service's answer for the same state (app/songs.py, app/api/program.py)."""
    songs = {"lied.foil": {}, "anderes.foil": {}}
    live = live or {"song_id": None, "slide": 0, "blank": False}
    service = SimpleNamespace(live=live, songs=songs, slides=lambda song_id: [{}] * count, screens=lambda: screens)
    state = song_weiter_state(service, row_song)
    if state is not None:
        return state
    down = ({"song_down": SONG_DOWN_REASON}
            if row_song and live["song_id"] == row_song and song_screens_down(service) else {})
    return ({"step": "row", "key": f"row:{next_id}", "next_id": next_id, **down} if next_id
            else {"step": "end", "key": "end", **down})


@unittest.skipIf(quickjs is None, "quickjs not installed")
class WeiterStateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = quickjs.Context()
        cls.js.eval(
            "function programRowTitle(item) { return item.title; }\n"
            "function songDockFirstLine(slide) { return slide ? slide.text.split('\\n')[0] : ''; }\n"
            + re.search(r"const PROGRAM_SONG_DOWN = .*?;\n", PROGRAM_JS).group(0)
            + function_body(PROGRAM_JS, "programWeiterState") + function_body(PROGRAM_JS, "programWeiterText"))

    def state(self, row_song, live, count, next_id):
        return json.loads(self.js.eval(
            f"JSON.stringify(programWeiterState({json.dumps(row_song)}, {json.dumps(live)}, {count}, {json.dumps(next_id)}))"))

    def text(self, weiter, slides, next_item):
        return json.loads(self.js.eval(
            f"JSON.stringify(programWeiterText({json.dumps(weiter)}, {json.dumps(slides)}, {json.dumps(next_item)}))"))

    def test_same_step_and_key_as_the_service(self):
        up = [{"ip": "a", "ok": True}, {"ip": "b", "ok": None}]
        half = [{"ip": "a", "ok": False}, {"ip": "b", "ok": True}]
        down = [{"ip": "a", "ok": False}, {"ip": "b", "ok": False}]
        cases = [
            ("lied.foil", {"song_id": "lied.foil", "slide": 0, "blank": False}, 3, "b"),
            ("lied.foil", {"song_id": "lied.foil", "slide": 1, "blank": True}, 3, "b"),
            ("lied.foil", {"song_id": "lied.foil", "slide": 2, "blank": False}, 3, "b"),
            ("lied.foil", {"song_id": "lied.foil", "slide": 2, "blank": True}, 3, "b"),
            ("lied.foil", {"song_id": "lied.foil", "slide": 2, "blank": True}, 3, None),
            ("lied.foil", {"song_id": "anderes.foil", "slide": 0, "blank": False}, 3, "b"),
            ("lied.foil", None, 0, "b"),
            (None, {"song_id": "lied.foil", "slide": 0, "blank": False}, 3, "b"),
            (None, None, 0, None),
        ]
        for (row_song, live, count, next_id), screens in [(case, screens) for case in cases for screens in (up, half, down, [])]:
            page_live = {**live, "screens": screens} if live and live["song_id"] == row_song else None
            with self.subTest(row_song=row_song, live=live, next_id=next_id, screens=screens):
                self.assertEqual(self.state(row_song, page_live, count if page_live else 0, next_id),
                                 service_state(row_song, live, count, next_id, screens))
        self.assertEqual(self.js.eval("PROGRAM_SONG_DOWN"), SONG_DOWN_REASON)

    def test_the_rows_bible_text_after_its_song(self):
        """Same steps and key as app/api/bible.py bible_weiter_state."""
        from types import SimpleNamespace
        from app.api.bible import bible_weiter_state
        page = {"label": "Psalm 23,1–2"}
        for on_air, row, page_no, pages in [(True, "a", 0, 3), (True, "a", 2, 3), (False, "a", 0, 3), (True, "x", 0, 3),
                                            (True, None, 0, 3), (True, "a", 0, 1)]:
            live = {"on_air": on_air, "row": row, "version": 7, "page": page_no, "pages": pages, "current": page,
                    "labels": [f"S{i}" for i in range(pages)]}
            service = SimpleNamespace(on_air=on_air, source_row=row, version=7, page=page_no, pages=[page] * pages,
                                      current=lambda: page)
            with self.subTest(live=live):
                js = json.loads(self.js.eval(
                    f"JSON.stringify(programWeiterState(null, null, 0, 'b', 'a', {json.dumps(live)}))"))
                expected = bible_weiter_state(service, "a") or {"step": "row", "key": "row:b", "next_id": "b"}
                js.pop("label", None)
                self.assertEqual(js, expected)
        # The song first: its slides, then the Bible text
        live = {"on_air": True, "row": "a", "version": 7, "page": 0, "pages": 2, "current": page, "labels": ["S0", "S1"]}
        song = {"song_id": "lied.foil", "slide": 0, "blank": False}
        state = json.loads(self.js.eval(
            f"JSON.stringify(programWeiterState('lied.foil', {json.dumps(song)}, 3, 'b', 'a', {json.dumps(live)}))"))
        self.assertEqual(state["step"], "slide")
        state = json.loads(self.js.eval(
            f"JSON.stringify(programWeiterState(null, null, 0, 'b', 'a', {json.dumps(live)}))"))
        said = self.text(state, [], {"time": "10:15", "title": "Predigt"})
        self.assertEqual((said["label"], said["text"], said["sub"]), ("Nächste Seite", "2/2 · S1", "Seite 2/2"))
        state = json.loads(self.js.eval(
            f"JSON.stringify(programWeiterState(null, null, 0, 'b', 'a', {json.dumps({**live, 'page': 1})}))"))
        said = self.text(state, [], {"time": "10:15", "title": "Predigt"})
        self.assertEqual((said["label"], said["text"], said["sub"]),
                         ("Ausblenden", "Bibeltext ausblenden – danach: 10:15 · Predigt", "Ausblenden"))

    def test_what_the_key_says(self):
        slides = [{"text": "Titel"}, {"text": "Großer Gott\nwir loben dich"}, {"text": "Alles was dich preisen kann"}]
        nxt = {"time": "10:15", "title": "Predigt"}
        live = {"song_id": "lied.foil", "slide": 0, "blank": False}
        said = self.text(self.state("lied.foil", live, 3, "b"), slides, nxt)
        self.assertEqual((said["label"], said["text"], said["sub"]), ("Nächste Folie", "2/3 · Großer Gott", "Folie 2/3"))
        said = self.text(self.state("lied.foil", {**live, "slide": 2}, 3, "b"), slides, nxt)
        self.assertEqual((said["label"], said["sub"]), ("Schwarz", "Schwarz"))
        self.assertEqual(said["text"], "Ende des Lieds – danach: 10:15 · Predigt")
        said = self.text(self.state("lied.foil", {**live, "slide": 2, "blank": True}, 3, "b"), slides, nxt)
        self.assertEqual((said["label"], said["text"], said["sub"]), ("Als Nächstes", "10:15 · Predigt", ""))
        said = self.text(self.state("lied.foil", {**live, "screens": [{"ok": False}]}, 3, "b"), slides, nxt)
        self.assertEqual((said["label"], said["text"], said["sub"]),
                         ("Liedfenster nicht erreichbar – weiter zum nächsten Punkt", "10:15 · Predigt", "Nächster Punkt"))
        said = self.text(self.state(None, None, 0, None), slides, None)
        self.assertEqual((said["text"], said["sub"]), ("Ende – alle Punkte gestartet", ""))


if __name__ == "__main__":
    unittest.main(verbosity=2)
