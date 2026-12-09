"""Song slides start at one fixed height (app/slide_layout.py rule 6).

- Every lyrics slide of a song starts at the top of its box, whatever its
  number of lines: the first line never jumps between slides. Only the
  title slide is centred.
- The margins are small; the room under a short verse goes to the
  next-slide preview, as many of its lines as fit (more often than when the
  text was centred and only half the room was free).
- A display agent tells its style with the font widths ("slide_style");
  one from before it (none) keeps the old look: its screen is laid out with
  the old margins, every slide centred, and gets no "top".
- The agent draws the first line at the "top" it is sent; fitting a slide
  itself, at the top of its box; a layout without "top" (an older service)
  centred.
- The copyright always fits on the screen (rule 7): wrapped, smaller down
  to a readable minimum, at that size in as many lines as it needs; its
  height is kept free, so verse and preview never run into it.

No request leaves the process.
"""

import unittest
from unittest.mock import patch

from app import slide_layout as L
from app import songs
from tests.helpers import make_tk_root, require_tk
from tests.test_song_uniform_size import SHORT, TWELVE, AgentStub, fake_request, metrics, service_with

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

HD = L.Screen(metrics(), 1920, 1080)
OLD_HD = L.Screen(metrics(), 1920, 1080, L.STYLE_CENTRED)
SIX = "\n".join(f"Zeile {i}" for i in range(1, 7))
NINE = "\n".join(f"Zeile {i}" for i in range(1, 10))


def plan(*texts, screen=HD, title_slide=None):
    slides = [L.SlideInput(t) for t in texts]
    if title_slide is not None:
        slides.insert(0, L.SlideInput(title_slide, False, True, title_slide=True))
    return L.plan_song([screen], slides, 72)[0]


class LayoutTests(unittest.TestCase):
    def test_every_lyrics_slide_starts_at_the_same_height(self):
        layout = plan(SHORT, SIX, "Kurz", NINE, title_slide="Lied")
        tops = [slide["top"] for slide in layout.slides[1:]]
        self.assertEqual(set(tops), {L.SLIDE_PAD_Y * 1080})          # the top of the box, every slide
        self.assertEqual({len(s["lines"]) for s in layout.slides[1:]}, {1, 2, 6, 9})
        # The title slide is centred: lower than the lyrics.
        title = layout.slides[0]
        _w, box_h = L.slide_box(1920, 1080, False, True)
        block = len(title["lines"]) * title["px"] * L.SLIDE_LINE
        self.assertAlmostEqual(title["top"], L.SLIDE_PAD_Y * 1080 + (box_h - block) / 2)

    def test_a_title_row_keeps_every_lyrics_slide_at_the_same_height(self):
        # No title slide, "Titel" on: the row is on the first slide only, but
        # every lyrics slide starts under it (the first line never jumps).
        slides = [L.SlideInput(SHORT, title=True, copyright=True), L.SlideInput(SIX), L.SlideInput(TWELVE)]
        layout = L.plan_song([HD], slides, 72, True, "(c) Test")[0]
        tops = {slide["top"] for slide in layout.slides}
        self.assertEqual(len(tops), 1)
        self.assertAlmostEqual(tops.pop(), (L.SLIDE_PAD_Y + L.SLIDE_TITLE_H) * 1080)
        # Every verse still ends above the bottom margin.
        for slide in layout.slides:
            self.assertFalse(slide["overflow"])
            self.assertLessEqual(slide["top"] + len(slide["lines"]) * slide["px"] * L.SLIDE_LINE,
                                 1080 - L.SLIDE_PAD_Y * 1080 + 1e-6)
        # An older agent's screen: as before (only the slide with the row starts under it).
        old = L.plan_song([OLD_HD], slides, 72)[0]
        self.assertGreater(old.slides[0]["top"], 0.07 * 1080 + L.SLIDE_TITLE_H * 1080 - 1e-6)
        self.assertNotEqual(old.slides[0]["top"], old.slides[1]["top"])

    def test_small_margins_give_more_room(self):
        new_w, new_h = L.slide_box(1920, 1080, False, False)
        old_w, old_h = L.slide_box(1920, 1080, False, False, L.STYLE_CENTRED)
        self.assertGreaterEqual(new_w, 0.96 * 1920)
        self.assertGreaterEqual(new_h, 0.95 * 1080)
        self.assertGreater(plan(TWELVE).px, plan(TWELVE, screen=OLD_HD).px)   # a long verse: larger text

    def test_the_room_under_the_verse_goes_to_the_preview(self):
        layout = plan(SIX, TWELVE)
        _w, box_h = L.slide_box(1920, 1080, False, False)
        px, pp = layout.slides[0]["px"], layout.slides[0]["preview"]["px"]
        room = box_h - 6 * px * L.SLIDE_LINE - L.PREVIEW_GAP * px
        self.assertEqual(len(layout.slides[0]["preview"]["lines"]), min(12, int(room // (pp * L.SLIDE_LINE))))
        old = plan(SIX, TWELVE, screen=OLD_HD)
        self.assertGreater(len(layout.slides[0]["preview"]["lines"]), len(old.slides[0]["preview"]["lines"]))

    def test_a_preview_where_the_centred_text_left_none(self):
        self.assertIsNone(plan(NINE, "Weiter", screen=OLD_HD).slides[0]["preview"])
        preview = plan(NINE, "Weiter").slides[0]["preview"]
        self.assertEqual(preview["lines"], ["Weiter"])

    def test_an_older_agents_screen_keeps_the_old_look(self):
        layout = plan(SHORT, SIX, screen=OLD_HD)
        _w, box_h = L.slide_box(1920, 1080, False, False, L.STYLE_CENTRED)
        for slide in layout.slides:
            block = len(slide["lines"]) * slide["px"] * L.SLIDE_LINE
            self.assertAlmostEqual(slide["top"], 0.07 * 1080 + (box_h - block) / 2)
        self.assertEqual(layout.style, L.STYLE_CENTRED)


class OldStyleAgent(AgentStub):
    """A display agent that measures but does not report a slide style."""

    async def __call__(self, cfg, ip, path, payload, timeout=3.0):
        answer = await super().__call__(cfg, ip, path, payload, timeout)
        if path == "/song/metrics":
            answer.pop("slide_style")
        return answer


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_a_current_agent_gets_where_the_text_starts(self):
        service = service_with(SHORT, SIX)
        stub = AgentStub()
        with patch("app.display_agent.call", stub):
            answer = await songs.show_slide(fake_request(service), "a.foil", 1)
            await songs.song_next(fake_request(service))
        first, second = stub.shows()[-2:]
        self.assertEqual(first["layout"]["top"], second["layout"]["top"])
        self.assertAlmostEqual(first["layout"]["top"], L.SLIDE_PAD_Y * 1080)
        self.assertEqual(answer["song"]["layout"]["pad"], [L.SLIDE_PAD_X, L.SLIDE_PAD_Y])

    async def test_an_older_agent_gets_the_old_layout_without_top(self):
        service = service_with(SHORT, SIX)
        stub = OldStyleAgent()
        with patch("app.display_agent.call", stub):
            answer = await songs.show_slide(fake_request(service), "a.foil", 1)
        sent = stub.shows()[-1]
        self.assertIn("layout", sent)
        self.assertNotIn("top", sent["layout"])
        self.assertEqual(answer["song"]["layout"]["pad"], [0.06, 0.07])
        self.assertEqual(service.layouts["a.foil"]["screens"][0]["style"], L.STYLE_CENTRED)

    def test_the_style_from_the_metrics_answer(self):
        self.assertEqual(songs.slide_style({}), L.STYLE_CENTRED)
        self.assertEqual(songs.slide_style({"slide_style": 2}), L.STYLE_TOP)
        for bad in (True, "2", 2.0, 99, None):
            self.assertEqual(songs.slide_style({"slide_style": bad}), L.STYLE_CENTRED, bad)


@unittest.skipIf(tkinter is None, "this Python has no tkinter; the desktop agent needs it")
class AgentTests(unittest.TestCase):
    BODY = {"action": "show", "monitor": 1, "fullscreen": True, "text": "Eins\nZwei", "title": "",
            "copyright": "", "next": "",
            "style": {"font": "Verdana", "font_size": 72, "text_color": "#ffffff", "background_color": "#000000",
                      "align": "center"}}
    LAYOUT = {"screen": [1920, 1080], "px": 72, "lines": ["Eins", "Zwei"], "preview": None}

    def test_the_style_and_top_match_the_service(self):
        self.assertEqual(agent.SLIDE_STYLE, L.STYLE_TOP)
        self.assertEqual((agent.SLIDE_PAD_X, agent.SLIDE_PAD_Y), L.STYLES[agent.SLIDE_STYLE][:2])

    def test_a_layout_with_or_without_top_is_accepted(self):
        self.assertTrue(agent._valid_layout(self.LAYOUT))                  # from a service before "top"
        self.assertTrue(agent._valid_layout({**self.LAYOUT, "top": 27.0}))
        for bad in (-1, 20001, "27", True, None, float("nan")):
            self.assertFalse(agent._valid_layout({**self.LAYOUT, "top": bad}), bad)
        self.assertFalse(agent._valid_layout({**self.LAYOUT, "other": 1}))
        self.assertTrue(agent._valid_layout({**self.LAYOUT, "copy": {"px": 22.0, "lines": ["(c) Test"]}}))
        for bad in ({"px": 0, "lines": []}, {"px": 22.0}, {"px": 22.0, "lines": "x"}, [22.0, ["x"]]):
            self.assertFalse(agent._valid_layout({**self.LAYOUT, "copy": bad}), bad)
        self.assertTrue(agent._valid_song_request({**self.BODY, "layout": {**self.LAYOUT, "top": 27.0}}))

    def draw(self, body):
        root = make_tk_root(self)
        canvas = tkinter.Canvas(root, width=1920, height=1080)
        agent._draw_slide(canvas, 1920, 1080, body)
        return {canvas.itemcget(i, "text"): canvas.coords(i)[1] for i in canvas.find_all()}

    def test_the_first_line_is_drawn_where_the_service_says(self):
        items = self.draw({**self.BODY, "layout": {**self.LAYOUT, "top": 27.0}})
        self.assertAlmostEqual(items["Eins"], 27.0)
        self.assertAlmostEqual(items["Zwei"], 27.0 + 72 * L.SLIDE_LINE)

    def test_fitted_here_the_text_starts_at_the_top_of_the_box(self):
        items = self.draw(self.BODY)
        self.assertAlmostEqual(items["Eins"], agent.SLIDE_PAD_Y * 1080)

    def test_a_long_copyright_is_drawn_above_the_bottom_margin(self):
        copy = {"px": 22.0, "lines": ["Erste Zeile des Copyrights", "zweite Zeile"]}
        body = {**self.BODY, "copyright": "Erste Zeile des Copyrights zweite Zeile",
                "layout": {**self.LAYOUT, "top": 27.0, "copy": copy}}
        self.assertTrue(agent._valid_song_request(body))
        items = self.draw(body)
        bottom = 1080 - agent.SLIDE_PAD_Y * 1080
        self.assertAlmostEqual(items["zweite Zeile"], bottom - 22.0 * L.SLIDE_LINE)
        self.assertAlmostEqual(items["Erste Zeile des Copyrights"], bottom - 2 * 22.0 * L.SLIDE_LINE)
        fitted = self.draw({**self.BODY, "copyright": HUGE_COPYRIGHT})   # fitted here: on the screen too
        self.assertTrue(all(0 <= top <= bottom for top in fitted.values()))

    def test_a_layout_without_top_is_centred(self):
        items = self.draw({**self.BODY, "layout": self.LAYOUT})
        _w, box_h = agent._slide_box(1920, 1080, False, False)
        self.assertAlmostEqual(items["Eins"], agent.SLIDE_PAD_Y * 1080 + (box_h - 2 * 72 * L.SLIDE_LINE) / 2)


LONG_COPYRIGHT = ("Text und Melodie: Erste Autorin, Zweiter Autor und Dritte Person; deutsche Übertragung: "
                  "Vierte Person. © 2003 Ein Musikverlag mit langem Namen, für D, A, CH: Noch ein Verlag, "
                  "Musterstadt. Alle Rechte vorbehalten. CCLI-Liednummer 1234567")
HUGE_COPYRIGHT = " ".join(["Text: Jemand, Melodie: Jemand anderes, Verlag: Ein Verlag in einer Stadt."] * 13)


def with_copyright(copyright, *texts, screen=HD, title_slide=False):
    slides = [L.SlideInput(t) for t in texts]
    if title_slide:
        slides.insert(0, L.SlideInput("Großer Gott", False, True, title_slide=True))
    else:
        slides[0].copyright = True
    return L.plan_song([screen], slides, 72, True, copyright)[0]


class CopyrightTests(unittest.TestCase):
    def assert_fits(self, layout, slide):
        copy = slide["copy"]
        bottom = 1080 - L.SLIDE_PAD_Y * 1080
        copy_top = bottom - len(copy["lines"]) * copy["px"] * L.SLIDE_LINE
        self.assertGreaterEqual(copy_top, 0)
        box_w = 1920 - 2 * L.SLIDE_PAD_X * 1920
        self.assertTrue(all(metrics().width(line, copy["px"]) <= box_w + 1e-6 for line in copy["lines"]))
        # Lyrics (and the preview at the bottom of their box) end above the copyright and its gap.
        box_bottom = copy_top - L.COPY_GAP * copy["px"]
        if not slide["overflow"]:
            self.assertLessEqual(slide["top"] + len(slide["lines"]) * slide["px"] * L.SLIDE_LINE, box_bottom + 1e-6)
        _w, box_h = L.slide_box(1920, 1080, False, True, L.STYLE_TOP, L.copyright_height(copy))
        self.assertAlmostEqual(L.SLIDE_PAD_Y * 1080 + box_h, box_bottom)

    def test_a_short_copyright_keeps_its_size_in_one_line(self):
        layout = with_copyright("Text: Test", SHORT, SIX)
        self.assertEqual(layout.slides[0]["copy"], {"px": L.COPY_PX, "lines": ["Text: Test"]})
        self.assertIsNone(layout.slides[1]["copy"])               # only on the slide with the row
        self.assert_fits(layout, layout.slides[0])

    def test_a_long_copyright_gets_smaller_to_stay_in_two_lines(self):
        layout = with_copyright(LONG_COPYRIGHT, SIX, SHORT)
        copy = layout.slides[0]["copy"]
        self.assertLess(copy["px"], L.COPY_PX)
        self.assertGreaterEqual(copy["px"], L.COPY_MIN_PX)
        self.assertEqual(len(copy["lines"]), 2)
        self.assertEqual(" ".join(copy["lines"]).replace("  ", " "), LONG_COPYRIGHT)
        self.assert_fits(layout, layout.slides[0])

    def test_a_very_long_copyright_takes_more_lines_at_the_smallest_size(self):
        layout = with_copyright(HUGE_COPYRIGHT, SIX, SHORT)
        copy = layout.slides[0]["copy"]
        self.assertEqual(copy["px"], L.COPY_MIN_PX)
        self.assertGreater(len(copy["lines"]), L.COPY_LINES)
        self.assert_fits(layout, layout.slides[0])
        self.assertFalse(layout.slides[0]["overflow"])

    def test_a_huge_copyright_is_cut_at_a_quarter_of_the_screen(self):
        portrait = L.Screen(metrics(), 1080, 1920)
        text = ("Text und Melodie: Jemand, Satz: Jemand anderes, Verlag: Ein Verlag in einer Stadt. " * 25)[:2000]
        layout = with_copyright(text, SIX, SHORT, screen=portrait)
        copy = layout.slides[0]["copy"]
        self.assertEqual(copy["px"], L.COPY_MIN_PX * 1920 / 1080)
        self.assertLessEqual(L.copyright_height(copy), L.COPY_MAX_H * 1920 + 1e-6)
        self.assertTrue(copy["lines"][-1].endswith(L.COPY_CUT))
        box_w = 1080 - 2 * L.SLIDE_PAD_X * 1080
        self.assertTrue(all(metrics().width(line, copy["px"]) <= box_w + 1e-6 for line in copy["lines"]))
        _w, box_h = L.slide_box(1080, 1920, False, True, L.STYLE_TOP, L.copyright_height(copy))
        self.assertGreater(box_h, 0.5 * 1920)
        self.assertFalse(layout.slides[0]["overflow"])
        # Short enough: not cut.
        self.assertFalse(with_copyright(LONG_COPYRIGHT, SIX, screen=portrait).slides[0]["copy"]["lines"][-1]
                         .endswith(L.COPY_CUT))
        if tkinter is not None:      # the agent cuts it the same way
            px, lines = agent._copy_layout(lambda t, size: metrics().width(t, size), text, 1080, 1920)
            self.assertEqual((px, lines), (copy["px"], copy["lines"]))

    def test_the_title_slide_keeps_room_for_it(self):
        layout = with_copyright(HUGE_COPYRIGHT, SHORT, title_slide=True)
        self.assert_fits(layout, layout.slides[0])
        self.assertIsNone(layout.slides[1]["copy"])

    def test_the_agent_fits_it_as_the_service_does(self):
        if tkinter is None:
            self.skipTest("this Python has no tkinter; the desktop agent needs it")
        measure = lambda text, px: metrics().width(text, px)   # noqa: E731
        for text in ("Text: Test", LONG_COPYRIGHT, HUGE_COPYRIGHT, "Zeile eins\n\n  Zeile zwei  "):
            with self.subTest(text=text[:20]):
                copy = L.copyright_layout(metrics(), text, 1920, 1080)
                px, lines = agent._copy_layout(measure, text, 1920, 1080)
                self.assertAlmostEqual(px, copy["px"])
                self.assertEqual(lines, copy["lines"])
                self.assertAlmostEqual(agent._copy_height((px, lines)), L.copyright_height(copy))
        self.assertIsNone(agent._copy_layout(measure, "  \n ", 1920, 1080))

    def test_an_older_agent_keeps_the_fixed_row(self):
        layout = with_copyright(LONG_COPYRIGHT, SIX, screen=OLD_HD)
        self.assertIsNone(layout.slides[0]["copy"])

    async def _sent(self, stub):
        service = service_with(SIX, SHORT)
        service.songs["a.foil"]["copyright"] = LONG_COPYRIGHT
        service.settings = service.settings.model_copy(update={"title_slide": False})
        with patch("app.display_agent.call", stub):
            await songs.show_slide(fake_request(service), "a.foil", 0)
            await songs.song_next(fake_request(service))
        return stub.shows()[-2:]

    def test_current_agents_get_its_lines_older_ones_not(self):
        import asyncio
        first, second = asyncio.run(self._sent(AgentStub()))
        self.assertEqual(first["copyright"], LONG_COPYRIGHT)
        self.assertEqual(len(first["layout"]["copy"]["lines"]), 2)
        self.assertNotIn("copy", second["layout"])                  # no copyright on that slide
        old_first, _ = asyncio.run(self._sent(OldStyleAgent()))
        self.assertNotIn("copy", old_first["layout"])


if __name__ == "__main__":
    unittest.main()
