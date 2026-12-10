"""The page draws what the service laid out, like the display agent.

The service lays songs out (app/slide_layout.py) and sends each display
agent the lines and size of a slide; the page gets the first screen's layout
with the song ("shown", "layout"). Checked here in quickjs with the page's
own functions from app/static/js/slide-render.js and songs.js: the drawing constants match the
service and the agent, the text box and the cut at its bottom are the same,
and for every slide of a song with a long verse (one slide, the whole song
smaller) the page shows the same
slide (text, title, copyright rows, lines, size, the song's number under the
title) as the service sends to the display agent; and renderSlide() (with a
small stand-in for the DOM) puts every line and the number at the same
place, size and colour as the agent's _draw_slide() on its canvas. Skips without quickjs or tkinter; with REQUIRE_TK=1 (CI) a
missing quickjs is an error, like a missing tkinter.
"""

import asyncio
import json
import os
import re
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from tests.helpers import make_tk_root, require_tk

from app import slide_layout as L
from app import songs
from app.songs import SongService

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

# None without tkinter (tests skip); with REQUIRE_TK=1 (CI) that is an error.
tkinter = require_tk()

if tkinter is not None:
    from desktop_agent import show_image_agent as agent

JS_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "js"
SONGS_JS = JS_DIR / "songs.js"
RENDER_JS = JS_DIR / "slide-render.js"   # the drawing, shared with the phone remote
JS_NAMES = ("mixColor", "slideBox", "visibleSlideLines", "songSlideFont", "subtitleHeight", "renderSlide",
            "songDisplaySlides", "songSlide", "bookAbbr", "bookNumber", "isPreferredBook", "songBookList",
            "songMainBook", "bookText", "songNumberText")
# What renderSlide() needs of the DOM: elements with a style, a box that collects them.
DOM = """
const SONG_INDEX = new Map();
const document = { createElement: () => ({ style: {}, className: "", textContent: "" }) };
function fakeBox(W, H) {
  return { clientWidth: W, clientHeight: H, style: {}, classList: { toggle() {} }, kids: [],
           replaceChildren() { this.kids = []; }, appendChild(el) { this.kids.push(el); } };
}
function drawn(slide, settings) {
  const box = fakeBox(1920, 1080);
  renderSlide(box, slide, settings);
  return box.kids.filter(el => el.className.startsWith("slide-line")).map(el =>
    [el.textContent, parseFloat(el.style.top), parseFloat(el.style.font.replace(/^700 /, "")), el.style.color || null]);
}
"""

LONG_VERSE = "\n".join([f"Erste Strophe, Zeile {i}." for i in range(1, 8)] + [""]
                       + [f"Zweite Strophe, Zeile {i}" for i in range(1, 8)])
LONG_COPYRIGHT = ("Text und Melodie: Erste Autorin, Zweiter Autor und Dritte Person; deutsche Übertragung: "
                  "Vierte Person. © 2003 Ein Musikverlag mit langem Namen, für D, A, CH: Noch ein Verlag, "
                  "Musterstadt. Alle Rechte vorbehalten. CCLI-Liednummer 1234567")
SONG = {"title": "Allein deine Gnade", "copyright": "Text: Test",
        "books": [{"name": "Feiern & Loben", "number": "12"}, {"name": "Glauben Hoffen Singen", "number": "440"}],
        "slides": [{"key": "Ref", "text": "Refrain"}, {"key": "1", "text": LONG_VERSE},
                   {"key": "2", "text": "Zweite Strophe\nkurz"}]}


async def fake_agent(cfg, ip, path, payload, timeout=3.0):
    if path == "/song/metrics":
        return {"ok": True, "width": 1920, "height": 1080, "ref": 100, "widths": [60] * len(payload["chars"]),
                "slide_style": L.STYLE_TOP}
    return {"ok": True}


@unittest.skipIf(quickjs is None or tkinter is None, "needs quickjs and tkinter")
class SlideParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        source = RENDER_JS.read_text(encoding="utf-8") + "\n" + SONGS_JS.read_text(encoding="utf-8")
        parts = [re.search(rf"const {name} = \{{.*?\}};", source, re.S).group(0) for name in ("SLIDE", "PREVIEW", "SUBTITLE", "COPY")]
        for name in JS_NAMES:
            # A one-line function, or one that ends with "}" alone on a line.
            found = (re.search(rf"function {name}\([^\n]*\}}\n", source)
                     or re.search(rf"function {name}\(.*?\n\}}\n", source, re.S))
            parts.append(found.group(0))
        cls.js = quickjs.Context()
        cls.js.eval("\n".join(parts) + DOM)

    def call(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def test_constants_match_the_service_and_the_agent(self):
        slide, preview = self.call("[SLIDE, PREVIEW]")
        expected = {"padX": L.SLIDE_PAD_X, "padY": L.SLIDE_PAD_Y, "titleH": L.SLIDE_TITLE_H,
                    "copyH": L.SLIDE_COPY_H, "line": L.SLIDE_LINE}
        self.assertEqual(slide, expected)
        self.assertEqual(expected, {"padX": agent.SLIDE_PAD_X, "padY": agent.SLIDE_PAD_Y, "titleH": agent.SLIDE_TITLE_H,
                                    "copyH": agent.SLIDE_COPY_H, "line": agent.SLIDE_LINE})
        self.assertEqual(preview, {"mix": agent.PREVIEW_MIX})
        subtitle = self.call("SUBTITLE")
        self.assertEqual(subtitle, {"scale": L.SUBTITLE_SCALE, "gap": L.SUBTITLE_GAP, "mix": L.SUBTITLE_MIX})
        self.assertEqual((L.SUBTITLE_SCALE, L.SUBTITLE_GAP, L.SUBTITLE_MIX),
                         (agent.SUBTITLE_SCALE, agent.SUBTITLE_GAP, agent.SUBTITLE_MIX))
        self.assertEqual(self.call("COPY"), {"gap": L.COPY_GAP})
        self.assertEqual((L.COPY_PX, L.COPY_MIN_PX, L.COPY_LINES, L.COPY_GAP, L.COPY_MAX_H, L.COPY_CUT),
                         (agent.COPY_PX, agent.COPY_MIN_PX, agent.COPY_LINES, agent.COPY_GAP, agent.COPY_MAX_H,
                          agent.COPY_CUT))
        self.assertEqual((L.PREVIEW_SCALE, L.PREVIEW_MIN, L.PREVIEW_GAP, L.SLIDE_MIN_PX),
                         (agent.PREVIEW_SCALE, agent.PREVIEW_MIN, agent.PREVIEW_GAP, agent.SLIDE_MIN_PX))

    def test_box_and_cut_match(self):
        for width, height in ((1920, 1080), (1024, 768), (597, 336)):
            for title in (False, True):
                for copyright in (False, True):
                    box = list(L.slide_box(width, height, title, copyright))
                    self.assertEqual(self.call(f"slideBox({width}, {height}, {json.dumps(title)}, {json.dumps(copyright)})"), box)
                    self.assertEqual(box, list(agent._slide_box(width, height, title, copyright)))
        for count, top, px, bottom in ((20, 100, 40, 500), (3, 100, 40, 500), (3, 100, 40, 130), (9, 75.6, 72, 1004.4)):
            self.assertEqual(self.call(f"visibleSlideLines({count}, {top}, {px}, {bottom})"),
                             agent._visible_lines(count, top, px, bottom))

    def test_the_page_shows_what_the_service_sends(self):
        cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))
        for title_slide in (True, False):
            for show_title in (True, False):
                with self.subTest(title_slide=title_slide, show_title=show_title), tempfile.TemporaryDirectory() as d:
                    service = SongService(Path(d))
                    service.songs = {"a.foil": SONG}
                    service.settings = service.settings.model_copy(update={"title_slide": title_slide,
                                                                           "show_title": show_title})
                    request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))
                    with patch("app.display_agent.call", fake_agent):
                        asyncio.run(songs.ensure_layout(request, "a.foil"))
                    view = songs._song_view("a.foil", SONG, service.layouts["a.foil"], service.slides("a.foil"))
                    view = json.loads(json.dumps(view))
                    settings = json.dumps(service.settings.model_dump())
                    shown = service.slides("a.foil")
                    # One slide per verse; the long verse makes the whole song smaller.
                    self.assertEqual(len(shown), len(SONG["slides"]) + (1 if title_slide else 0))
                    layout = service.layouts["a.foil"]["screens"][0]
                    self.assertLess(layout["px"], service.settings.font_size)
                    self.assertFalse(any(slide["overflow"] for slide in layout["slides"]))
                    self.assertEqual(self.call(f"songDisplaySlides({json.dumps(view)}, {settings}).length"), len(shown))
                    for index in range(len(shown)):
                        sent = service.slide_payload("a.foil", index, 0)
                        page = self.call(f"songSlide({json.dumps(view)}, {index}, {settings})")
                        self.assertEqual((page["text"], page["title"], page["copyright"]),
                                         (sent["text"], sent["title"], sent["copyright"]), index)
                        self.assertEqual(page["screen"], sent["layout"]["screen"])
                        self.assertEqual((page["draw"]["px"], page["draw"]["lines"], page["draw"]["preview"],
                                          page["draw"]["top"]),
                                         (sent["layout"]["px"], sent["layout"]["lines"], sent["layout"]["preview"],
                                          sent["layout"]["top"]))
                        self.assertEqual(page["pad"], [L.SLIDE_PAD_X, L.SLIDE_PAD_Y])
                        self.assertEqual(page["draw"].get("copy"), sent["layout"].get("copy"))
                        self.assertEqual(bool(sent["copyright"]), "copy" in sent["layout"])
                        self.assertEqual(page.get("subtitle", ""), sent.get("subtitle", ""), index)
                    self.assertEqual(shown[0].get("subtitle") if title_slide else None,
                                     "GHS 440" if title_slide else None)

    def test_the_number_is_the_programs(self):
        for books in ([], [{"name": "GHS", "number": 7}], [{"name": "Jubilate", "number": "3"}],
                      [{"name": "Feiern  und  Loben", "number": "12"}, {"name": "ghs", "number": " 440 "}],
                      [{"name": "GHS", "number": ""}, {"name": "Glauben hoffen singen Anhang", "number": "5"}]):
            with self.subTest(books=books):
                self.assertEqual(self.call(f"songNumberText({json.dumps({'books': books})})"),
                                 songs.song_number_text({"books": books}))

    def test_the_page_draws_lyrics_at_one_height_and_an_older_agents_screen_centred(self):
        cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))

        async def older_agent(cfg, ip, path, payload, timeout=3.0):
            answer = await fake_agent(cfg, ip, path, payload, timeout)
            return {k: v for k, v in answer.items() if k != "slide_style"}

        for agent_call, pad in ((fake_agent, [L.SLIDE_PAD_X, L.SLIDE_PAD_Y]), (older_agent, [0.06, 0.07])):
            with self.subTest(pad=pad), tempfile.TemporaryDirectory() as d:
                service = SongService(Path(d))
                service.songs = {"a.foil": SONG}
                request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))
                with patch("app.display_agent.call", agent_call):
                    asyncio.run(songs.ensure_layout(request, "a.foil"))
                view = json.loads(json.dumps(songs._song_view("a.foil", SONG, service.layouts["a.foil"],
                                                              service.slides("a.foil"))))
                settings = json.dumps(service.settings.model_dump())
                self.assertEqual(view["layout"]["pad"], pad)
                firsts = []
                for index in range(1, len(SONG["slides"]) + 1):
                    page = self.call(f"drawn(songSlide({json.dumps(view)}, {index}, {settings}), {settings})")
                    expected = view["layout"]["slides"][index]["top"]
                    self.assertAlmostEqual(page[0][1], expected, places=6)
                    firsts.append(page[0][1])
                if pad[1] == L.SLIDE_PAD_Y:
                    self.assertEqual(set(firsts), {L.SLIDE_PAD_Y * 1080})     # one height for every verse
                else:
                    self.assertGreater(len(set(firsts)), 1)                    # the old look: centred

    def test_the_page_draws_a_long_copyright_on_the_screen(self):
        cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))
        with tempfile.TemporaryDirectory() as d:
            service = SongService(Path(d))
            song = {**SONG, "copyright": LONG_COPYRIGHT * 3}
            service.songs = {"a.foil": song}
            request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))
            with patch("app.display_agent.call", fake_agent):
                asyncio.run(songs.ensure_layout(request, "a.foil"))
            view = json.loads(json.dumps(songs._song_view("a.foil", song, service.layouts["a.foil"],
                                                          service.slides("a.foil"))))
            settings = json.dumps(service.settings.model_dump())
            copy = view["layout"]["slides"][0]["copy"]
            self.assertGreater(len(copy["lines"]), 2)
            page = self.call(f"drawn(songSlide({json.dumps(view)}, 0, {settings}), {settings})")
            drawn = {text: (top, px) for text, top, px, _colour in page}
            bottom = 1080 - L.SLIDE_PAD_Y * 1080
            for i, text in enumerate(copy["lines"]):
                top, px = drawn[text]
                self.assertAlmostEqual(px, copy["px"])
                self.assertAlmostEqual(top, bottom - (len(copy["lines"]) - i) * copy["px"] * L.SLIDE_LINE)
            # The title (and its number) end above the copyright and its gap.
            title_bottom = max(top + px * L.SLIDE_LINE for text, (top, px) in drawn.items() if text not in copy["lines"])
            self.assertLessEqual(title_bottom, bottom - L.copyright_height(copy) + 1e-6)

    def test_page_and_agent_draw_the_same_place_size_and_colour(self):
        cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))
        root = make_tk_root(self)
        with tempfile.TemporaryDirectory() as d:
            service = SongService(Path(d))
            song = {**SONG, "copyright": LONG_COPYRIGHT}
            service.songs = {"a.foil": song}
            request = SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))
            with patch("app.display_agent.call", fake_agent):
                asyncio.run(songs.ensure_layout(request, "a.foil"))
            view = json.loads(json.dumps(songs._song_view("a.foil", song, service.layouts["a.foil"],
                                                          service.slides("a.foil"))))
            settings = json.dumps(service.settings.model_dump())
            for index in (0, 1, 2):   # the title slide (with its number), the refrain, a verse
                with self.subTest(index=index):
                    sent = service.slide_payload("a.foil", index, 0)
                    page = self.call(f"drawn(songSlide({json.dumps(view)}, {index}, {settings}), {settings})")
                    canvas = tkinter.Canvas(root, width=1920, height=1080)
                    fonts = {}
                    original = agent.tkfont.Font

                    def keep(*args, **kwargs):
                        font = original(*args, **kwargs)
                        fonts[font.name] = font
                        return font

                    with patch.object(agent.tkfont, "Font", keep):
                        agent._draw_slide(canvas, 1920, 1080, sent)
                    drawn = {canvas.itemcget(i, "text"): (canvas.coords(i)[1], -fonts[canvas.itemcget(i, "font")].cget("size"),
                                                         canvas.itemcget(i, "fill"))
                             for i in canvas.find_all()}
                    self.assertTrue(page)
                    if index == 0:
                        self.assertIn("GHS 440", [item[0] for item in page])
                    for text, top, px, colour in page:
                        agent_top, agent_px, agent_colour = drawn[text]
                        self.assertAlmostEqual(top, agent_top, places=3, msg=text)
                        self.assertEqual(round(px), agent_px, text)
                        if colour is not None:
                            self.assertEqual(colour, agent_colour, text)


if __name__ == "__main__":
    unittest.main()
