"""The song's number under the title on the title slide ("GHS 440").

- The service sends it as "subtitle" with the title slide only, where the song
  has a number (the same one the program shows in front of the title); a song
  without one gets the title alone, no empty line.
- The title slide has its own size: 1.5 times the set size, in at most two
  lines; a longer title gets smaller (two lines down to the set size, then
  more lines); the song's lyrics size never pulls it down.
- The layout counts the number's height: the title still fits, the lyrics
  slides keep the song's one size.
- A display agent from before it refuses the field (400): it gets the title
  slide without the number, still with the layout, and the other slides as
  before.
- The agent draws it under the title: 3/4 of the title's size (larger than the
  lyrics), only a little muted, title and number centred together.
The page's drawing of it is compared with the agent's in tests/test_slide_parity.py.
"""

import unittest
from unittest.mock import patch

from app import slide_layout as L
from app import songs
from tests.helpers import require_tk
from tests.test_song_uniform_size import SHORT, TWO_STANZAS, AgentStub, fake_request, service_with

tkinter = require_tk()
if tkinter is not None:
    from desktop_agent import show_image_agent as agent

IP = "192.168.188.11"
GHS = [{"name": "Feiern & Loben", "number": "12"}, {"name": "Glauben Hoffen Singen", "number": "440"}]


def numbered(*texts, books=GHS, **settings):
    service = service_with(*texts, **settings)
    service.songs["a.foil"]["books"] = books
    return service


class NumberTextTests(unittest.TestCase):
    def test_the_number_the_program_shows(self):
        self.assertEqual(songs.song_number_text({"books": GHS}), "GHS 440")           # GHS first
        self.assertEqual(songs.song_number_text({"books": [{"name": "GHS", "number": 7}]}), "GHS 7")
        self.assertEqual(songs.song_number_text({"books": [{"name": "Jubilate", "number": "3"}]}), "Jubilate 3")
        self.assertEqual(songs.song_number_text({"books": [{"name": "GHS", "number": ""}]}), "")
        self.assertEqual(songs.song_number_text({"books": []}), "")
        self.assertEqual(songs.song_number_text({}), "")


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_title_slide_carries_the_number(self):
        service = numbered(SHORT, TWO_STANZAS)
        agent_stub = AgentStub()
        request = fake_request(service)
        with patch("app.display_agent.call", agent_stub):
            answer = await songs.show_slide(request, "a.foil", 0)
            title = agent_stub.shows()[-1]
            await songs.song_next(request)
        self.assertEqual(title["text"], "Lied")
        self.assertEqual(title["subtitle"], "GHS 440")
        self.assertIn("layout", title)
        self.assertNotIn("subtitle", agent_stub.shows()[-1])                     # lyrics: no number
        self.assertEqual(answer["song"]["shown"][0]["subtitle"], "GHS 440")       # the page gets it too

    async def test_a_song_without_a_number_shows_the_title_alone(self):
        service = numbered(SHORT, books=[])
        agent_stub = AgentStub()
        with patch("app.display_agent.call", agent_stub):
            answer = await songs.show_slide(fake_request(service), "a.foil", 0)
        self.assertNotIn("subtitle", agent_stub.shows()[-1])
        self.assertNotIn("subtitle", answer["song"]["shown"][0])
        with_number = numbered(SHORT)
        with patch("app.display_agent.call", AgentStub()):
            await songs.show_slide(fake_request(with_number), "a.foil", 0)
        # Without a number the title is laid out the same, at 1.5 times the set size.
        plain = service.layouts["a.foil"]["screens"][0]["slides"][0]
        self.assertAlmostEqual(plain["px"], 72 * L.TITLE_SCALE)
        self.assertAlmostEqual(with_number.layouts["a.foil"]["screens"][0]["slides"][0]["px"], plain["px"])
        self.assertEqual(with_number.layouts["a.foil"]["screens"][0]["slides"][0]["lines"], plain["lines"])

    async def test_no_title_slide_no_number(self):
        service = numbered(SHORT, title_slide=False)
        agent_stub = AgentStub()
        with patch("app.display_agent.call", agent_stub):
            await songs.show_slide(fake_request(service), "a.foil", 0)
        self.assertNotIn("subtitle", agent_stub.shows()[-1])

    async def test_a_changed_number_lays_the_song_out_again(self):
        service = numbered(SHORT)
        request = fake_request(service)
        with patch("app.display_agent.call", AgentStub()):
            await songs.show_slide(request, "a.foil", 0)
            service.songs["a.foil"] = {**service.songs["a.foil"], "books": [{"name": "GHS", "number": "441"}]}
            await songs.show_slide(request, "a.foil", 0)
        self.assertEqual(service.slides("a.foil")[0]["subtitle"], "GHS 441")

    async def test_an_agent_from_before_shows_the_title_without_the_number(self):
        service = numbered(SHORT, TWO_STANZAS)

        class Before(AgentStub):
            """Knows "layout" but not "subtitle" (the agent released before this)."""
            async def __call__(self, cfg, ip, path, payload, timeout=3.0):
                if path == "/song" and "subtitle" in payload:
                    self.calls.append((ip, path, payload))
                    raise songs.AgentError("bad request", 502, agent_status=400)
                return await super().__call__(cfg, ip, path, payload, timeout)

        before = Before()
        request = fake_request(service)
        with patch("app.display_agent.call", before):
            answer = await songs.show_slide(request, "a.foil", 0)
            self.assertTrue(answer["ok"])
            shown = before.shows()[-1]
            self.assertEqual((shown["text"], "subtitle" in shown, "layout" in shown), ("Lied", False, True))
            self.assertEqual(service.agent_memory[(IP, "song_level")][0], 2)   # no number (and no further monitors)
            await songs.song_next(request)
            await songs.show_slide(request, "a.foil", 0)
        self.assertIn("layout", before.shows()[-2])                              # lyrics keep their layout
        self.assertNotIn("subtitle", before.shows()[-1])                          # remembered: one request
        self.assertEqual(sum(1 for _ip, path, p in before.calls if path == "/song" and "subtitle" in p), 1)

    async def test_an_agent_without_layout_gets_title_and_slides_as_before(self):
        service = numbered(SHORT)
        old = AgentStub(old=True)

        async def oldest(cfg, ip, path, payload, timeout=3.0):
            if path == "/song" and "subtitle" in payload:
                old.calls.append((ip, path, payload))
                raise songs.AgentError("bad request", 502, agent_status=400)
            return await old(cfg, ip, path, payload, timeout)

        with patch("app.display_agent.call", oldest):
            answer = await songs.show_slide(fake_request(service), "a.foil", 0)
        self.assertTrue(answer["ok"])
        self.assertEqual(old.shows()[-1]["text"], "Lied")
        self.assertNotIn("subtitle", old.shows()[-1])


class LayoutTests(unittest.TestCase):
    HD = L.Screen(L.Metrics({}, 60.0), 1920, 1080)

    def plan(self, title, subtitle, *verses):
        inputs = [L.SlideInput(title, False, True, title_slide=True, key="Titel", subtitle=subtitle),
                  *[L.SlideInput(v, key=str(i + 1)) for i, v in enumerate(verses)]]
        return L.plan_song([self.HD], inputs, 72)

    def test_the_title_and_number_fit_together(self):
        long_title = "Ein sehr langer Liedtitel, der über mehrere Zeilen geht und noch weiter und weiter geht " * 3
        for subtitle in ("", "GHS 440"):
            (layout,) = self.plan(long_title, subtitle, "Kurz")
            title = layout.slides[0]
            _w, box_h = L.slide_box(1920, 1080, False, True)
            height = len(title["lines"]) * title["px"] * L.SLIDE_LINE + L.subtitle_height(title["px"], bool(subtitle))
            self.assertLessEqual(height, box_h + 1e-6, subtitle)
            self.assertFalse(title["overflow"])

    def test_a_short_title_is_larger_than_the_lyrics(self):
        (layout,) = self.plan("Lied", "GHS 440", SHORT)
        title = layout.slides[0]
        self.assertAlmostEqual(title["px"], 72 * L.TITLE_SCALE)          # 108 px
        self.assertEqual(title["lines"], ["Lied"])
        self.assertGreater(L.SUBTITLE_SCALE * title["px"], layout.px)     # the number larger than the lyrics
        self.assertEqual(layout.slides[1]["px"], 72)

    def test_a_title_wraps_to_two_lines_before_it_gets_smaller(self):
        # 33 characters: too wide for one line at 108 px (28 fit), so two lines at 108.
        (layout,) = self.plan("Großer Gott, wir loben dich, Herr", "GHS 440", SHORT)
        self.assertAlmostEqual(layout.slides[0]["px"], 72 * L.TITLE_SCALE)
        self.assertEqual(len(layout.slides[0]["lines"]), 2)
        self.assertEqual(" ".join(layout.slides[0]["lines"]), "Großer Gott, wir loben dich, Herr")

    def test_a_long_title_gets_smaller_in_two_lines_down_to_the_set_size(self):
        title = "Herr, deine Güte reicht so weit der Himmel ist und deine Treue"   # 63 characters
        (layout,) = self.plan(title, "GHS 440", SHORT)
        slide = layout.slides[0]
        self.assertEqual(len(slide["lines"]), 2)
        self.assertLess(slide["px"], 72 * L.TITLE_SCALE)
        self.assertGreaterEqual(slide["px"], 72)
        # The largest such size: one step larger needs a third line.
        larger = slide["px"] / L.SIZE_STEP
        self.assertGreater(len(L.slide_lines(self.HD.metrics, title, larger, *L.slide_box(1920, 1080, False, True)[:1])), 2)

    def test_a_very_long_title_takes_more_lines_below_the_set_size(self):
        title = "Ein sehr langer Liedtitel, der über mehrere Zeilen geht und noch weiter geht " * 2
        (layout,) = self.plan(title, "GHS 440", SHORT)
        slide = layout.slides[0]
        self.assertGreater(len(slide["lines"]), 2)
        self.assertLess(slide["px"], 72)
        self.assertFalse(slide["overflow"])

    def test_the_song_shrinking_does_not_shrink_the_title(self):
        (layout,) = self.plan("Lied", "GHS 440", SHORT, TWO_STANZAS)
        self.assertLess(layout.px, 50)                                     # the long verse: small lyrics
        self.assertAlmostEqual(layout.slides[0]["px"], 72 * L.TITLE_SCALE)

    def test_the_number_does_not_change_the_lyrics(self):
        (plain,) = self.plan("Lied", "", SHORT, TWO_STANZAS)
        (numbered_layout,) = self.plan("Lied", "GHS 440", SHORT, TWO_STANZAS)
        self.assertEqual(numbered_layout.px, plain.px)                               # the same one size
        self.assertEqual(numbered_layout.slides[1:], plain.slides[1:])


@unittest.skipIf(tkinter is None, "this Python has no tkinter; the desktop agent needs it")
class AgentTests(unittest.TestCase):
    BODY = {"action": "show", "monitor": 1, "fullscreen": True, "text": "Lied", "title": "",
            "copyright": "(c) Test", "next": "",
            "style": {"font": "Verdana", "font_size": 72, "text_color": "#ffffff", "background_color": "#000000",
                      "align": "center"},
            "layout": {"screen": [1920, 1080], "px": 72, "lines": ["Lied"], "preview": None}}

    def test_the_request_is_accepted(self):
        self.assertTrue(agent._valid_song_request({**self.BODY, "subtitle": "GHS 440"}))
        self.assertTrue(agent._known_song_fields({**self.BODY, "subtitle": "GHS 440"}))
        self.assertFalse(agent._valid_song_request({**self.BODY, "subtitle": 440}))   # known, refused: 422
        self.assertTrue(agent._known_song_fields({**self.BODY, "subtitle": 440}))
        self.assertFalse(agent._valid_song_request({**self.BODY, "subtitle": "x" * 201}))

    def draw(self, body):
        try:
            root = tkinter.Tk()
        except tkinter.TclError as exc:
            self.skipTest(f"no display: {exc}")
        self.addCleanup(root.destroy)
        canvas = tkinter.Canvas(root, width=1920, height=1080)
        fonts = {}   # the fonts the agent made, kept (their configured pixel size)
        original = agent.tkfont.Font

        def keep(*args, **kwargs):
            font = original(*args, **kwargs)
            fonts[font.name] = font
            return font

        with patch.object(agent.tkfont, "Font", keep):
            agent._draw_slide(canvas, 1920, 1080, body)
        items = {}
        for item in canvas.find_all():
            size = fonts[canvas.itemcget(item, "font")].cget("size")
            items[canvas.itemcget(item, "text")] = (canvas.coords(item)[1], -size,
                                                   canvas.itemcget(item, "fill"))
        return items

    def test_the_number_is_drawn_under_the_title(self):
        items = self.draw({**self.BODY, "subtitle": "GHS 440"})
        title_top, title_px, _ = items["Lied"]
        top, px, colour = items["GHS 440"]
        self.assertEqual(px, 54)                                            # 3/4 of the title's size
        self.assertAlmostEqual(top, title_top + 72 * L.SLIDE_LINE + L.SUBTITLE_GAP * 72)
        self.assertEqual(colour, agent._mix_color("#ffffff", "#000000", L.SUBTITLE_MIX))   # a little muted
        # Title and number are centred together in the box.
        pad_y = L.SLIDE_PAD_Y * 1080
        _w, box_h = L.slide_box(1920, 1080, False, True)
        block = 72 * L.SLIDE_LINE + L.subtitle_height(72)
        self.assertAlmostEqual(title_top, pad_y + (box_h - block) / 2)

    def test_without_a_number_the_title_is_where_it_was(self):
        items = self.draw(self.BODY)
        self.assertEqual(set(items), {"Lied", "(c) Test"})
        _w, box_h = L.slide_box(1920, 1080, False, True)
        self.assertAlmostEqual(items["Lied"][0], L.SLIDE_PAD_Y * 1080 + (box_h - 72 * L.SLIDE_LINE) / 2)

    def test_an_agent_fitting_the_title_itself_leaves_room_for_the_number(self):
        body = {k: v for k, v in self.BODY.items() if k != "layout"}
        items = self.draw({**body, "text": "Ein Titel " * 40, "subtitle": "GHS 440"})
        top, px, _ = items["GHS 440"]
        _w, box_h = L.slide_box(1920, 1080, False, True)
        self.assertLessEqual(top + px * L.SLIDE_LINE, L.SLIDE_PAD_Y * 1080 + box_h + 1)   # above the copyright


if __name__ == "__main__":
    unittest.main()
