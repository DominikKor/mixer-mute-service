"""Song layout (app/slide_layout.py): one slide per verse or refrain, never
split; one text size per song and screen, the largest at which every verse
fits; the file's lines kept, a line wrapped only where it is too wide; the
readable minimum as the floor, a verse still too long cut on its own slide;
several screens in step. And how the service uses it: navigation over the
verses, the layout sent to each screen, the live slide when the title slide
is switched, the setting taken over from before.

Measuring is a fixed width per character (0.6 em, like the fake agent), so no
screen or Tk is needed. No request leaves the process.
"""

import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app import slide_layout as L
from app import songs
from app.songs import SongService


def metrics(em=0.6):
    return L.Metrics({}, default=em * L.REF_PX)


HD = L.Screen(metrics(), 1920, 1080)
BOX_W, BOX_H = L.slide_box(1920, 1080, False, False)
# Line breaking is shown in a fixed box: the one of the older, wider margins.
LINE_W, LINE_H = L.slide_box(1920, 1080, False, False, L.STYLE_CENTRED)

SHORT = "Halleluja,\nHalleluja"
# One line of the file, 2.5 screen lines at 72 px.
STANZA = ("Großer Gott, wir loben dich, Herr, wir preisen deine Stärke. "
          "Vor dir neigt die Erde sich und bewundert deine Werke.")
# 12 short lines: 12 x 1.25 x 72 = 1080 px, more than the 929 px box.
TWELVE = "\n".join(f"Zeile {i} vom Lied" for i in range(1, 13))
# 17 lines (two stanzas of 8 and the empty line between): only at about 41 px.
TWO_STANZAS = "\n".join([f"Erste Strophe {i}." for i in range(1, 9)] + [""] + [f"Zweite Strophe {i}" for i in range(1, 9)])
# 30 lines: not even at the readable minimum (30 x 1.25 x 40 = 1500 px).
HUGE = "\n".join(f"Zeile {i}" for i in range(1, 31))


def plan(*texts, screens=(HD,), set_px=72, title_slide=None):
    """The layouts of a song of these verses (and a title slide) on the screens."""
    slides = [L.SlideInput(t) for t in texts]
    if title_slide is not None:
        slides.insert(0, L.SlideInput(title_slide, title_slide=True))
    return L.plan_song(list(screens), slides, set_px)


def largest_fitting(lines, set_px=72, box_h=BOX_H):
    """The largest size tried at which that many lines fit into the box."""
    return max(px for px in L._sizes(set_px, L.SLIDE_MIN_PX) if lines * px * L.SLIDE_LINE <= box_h + 1e-6)


class LineBreakTests(unittest.TestCase):
    def test_a_long_line_breaks_after_punctuation(self):
        lines = L.slide_lines(metrics(), STANZA, 72, LINE_W, LINE_H)
        self.assertEqual(" ".join(lines), STANZA)
        self.assertTrue(all(metrics().width(line, 72) <= LINE_W for line in lines))
        # A line more than needed, for breaks after the phrases: only one
        # break inside a sentence (it is too long for one line).
        self.assertEqual(lines, ["Großer Gott, wir loben dich,", "Herr, wir preisen deine Stärke.",
                                 "Vor dir neigt die Erde sich", "und bewundert deine Werke."])

    def test_own_line_breaks_are_kept_and_never_joined(self):
        lines = L.slide_lines(metrics(), SHORT, 72, LINE_W, LINE_H)
        self.assertEqual(lines, ["Halleluja,", "Halleluja"])

    def test_a_line_that_fits_is_never_broken(self):
        line = "Großer Gott, wir loben dich, Herr, wir preisen"   # 46 characters: 1987 px... too wide
        fitting = "Großer Gott, wir loben dich, Herr"               # 33 characters: 1426 px
        self.assertLess(metrics().width(fitting, 72), LINE_W)
        self.assertEqual(L.slide_lines(metrics(), fitting, 72, LINE_W, LINE_H), [fitting])
        self.assertGreater(len(L.slide_lines(metrics(), line, 72, LINE_W, LINE_H)), 1)

    def test_fewest_lines_when_there_is_no_room_for_nicer_breaks(self):
        nice = L.slide_lines(metrics(), STANZA, 72, LINE_W)
        tight = L.slide_lines(metrics(), STANZA, 72, LINE_W, box_h=3 * 72 * L.SLIDE_LINE)
        self.assertGreater(len(nice), len(tight))
        self.assertEqual(len(tight), 3)
        self.assertEqual(" ".join(tight), STANZA)

    def test_repeat_marks_stay_with_their_word(self):
        text = "|: Alles ist eitel, du aber bleibst und wen du ins Buch des Lebens schreibst. Du aber bleibst. :|"
        lines = L.slide_lines(metrics(), text, 72, LINE_W, LINE_H)
        self.assertTrue(lines[0].startswith("|: Alles") and lines[-1].endswith("bleibst. :|"), lines)
        self.assertNotIn("|:", lines)
        self.assertNotIn(":|", lines)

    def test_a_word_wider_than_the_line_is_split_between_letters(self):
        word = "Halleluja" * 30
        lines = L.slide_lines(metrics(), word, 40, LINE_W)
        self.assertEqual("".join(lines), word)
        self.assertTrue(all(metrics().width(line, 40) <= LINE_W for line in lines))


class OneSlidePerVerseTests(unittest.TestCase):
    def test_no_verse_is_ever_split(self):
        verses = [SHORT, STANZA, TWELVE, TWO_STANZAS, " ".join([STANZA] * 6), HUGE, "\n\nLeer\n\n\n\nZeilen\n\n"]
        for screens in ((HD,), (HD, L.Screen(metrics(), 1024, 768))):
            layouts = plan(*verses, screens=screens, title_slide="Lied")
            for layout in layouts:
                self.assertEqual(len(layout.slides), len(verses) + 1)
        self.assertFalse(hasattr(L, "split_slide") or hasattr(L, "MAX_PARTS") or hasattr(L, "SHRINK_LIMIT"))

    def test_short_song_keeps_the_set_size_on_every_slide(self):
        (layout,) = plan(SHORT, "Kurz\nund gut", STANZA)
        self.assertEqual(layout.px, 72)
        self.assertEqual({s["px"] for s in layout.slides}, {72})

    def test_the_song_gets_the_largest_size_at_which_every_verse_fits(self):
        (layout,) = plan(SHORT, TWO_STANZAS, TWELVE)
        expected = largest_fitting(17)
        self.assertAlmostEqual(layout.px, expected)
        self.assertLess(layout.px, 72 * 0.82)                       # no 18 % cap any more
        self.assertEqual({s["px"] for s in layout.slides}, {layout.px})
        self.assertFalse(any(s["overflow"] for s in layout.slides))
        self.assertEqual(layout.slides[1]["lines"], TWO_STANZAS.split("\n"))   # the file's lines, the empty one too
        # One size step larger and the long verse would not fit.
        larger = [px for px in L._sizes(72, L.SLIDE_MIN_PX) if px > expected + 1e-9][-1]
        self.assertGreater(17 * larger * L.SLIDE_LINE, BOX_H)

    def test_a_shorter_long_verse_shrinks_the_song_less(self):
        (layout,) = plan(SHORT, TWELVE)
        self.assertAlmostEqual(layout.px, largest_fitting(12))
        self.assertEqual(layout.slides[1]["lines"], TWELVE.split("\n"))

    def test_a_verse_too_long_even_at_the_minimum_is_cut_on_its_own(self):
        (layout,) = plan(SHORT, HUGE, TWELVE)
        self.assertTrue(layout.slides[1]["overflow"])
        self.assertAlmostEqual(layout.slides[1]["px"], L.SLIDE_MIN_PX)
        self.assertEqual(len(layout.slides[1]["lines"]), 30)          # all its lines, cut when drawn
        # It does not pull the others down: they get the size every other verse fits at.
        self.assertAlmostEqual(layout.px, largest_fitting(12))
        self.assertEqual([s["px"] for s in (layout.slides[0], layout.slides[2])], [layout.px, layout.px])
        self.assertFalse(layout.slides[0]["overflow"] or layout.slides[2]["overflow"])

    def test_the_title_slide_never_pulls_the_song_down(self):
        title = "Ein sehr langer Liedtitel, " * 30
        (layout,) = plan(SHORT, title_slide=title)
        self.assertEqual(layout.slides[1]["px"], 72)               # the lyrics keep their size
        self.assertLess(layout.slides[0]["px"], 72)
        giant = "Halleluja" * 400
        (layout,) = plan(SHORT, title_slide=giant)
        self.assertTrue(layout.slides[0]["overflow"])
        self.assertAlmostEqual(layout.slides[0]["px"], L.SLIDE_MIN_PX)
        self.assertEqual(layout.slides[1]["px"], 72)

    def test_next_slide_preview_is_the_next_verse(self):
        (layout,) = plan(SHORT, "Kurz")
        self.assertEqual(layout.slides[0]["preview"]["lines"], ["Kurz"])
        self.assertIsNone(layout.slides[1]["preview"])


class ScreensTests(unittest.TestCase):
    def test_all_screens_show_the_same_slides_each_with_its_own_size(self):
        narrow = L.Screen(metrics(), 1024, 768)    # 4:3: less room per line
        text = "\n".join(f"Eine längere Zeile Nummer {i:02d} im Lied" for i in range(1, 12))
        hd, four_three = plan(SHORT, text, screens=(HD, narrow))
        self.assertEqual(len(hd.slides), len(four_three.slides))
        self.assertEqual({s["px"] for s in hd.slides}, {hd.px})          # each uniform on its own
        self.assertEqual({s["px"] for s in four_three.slides}, {four_three.px})

    def test_each_screen_keeps_its_own_size(self):
        small_font = L.Screen(metrics(0.5), 1920, 1080)
        a, b = plan(STANZA * 3, screens=(HD, small_font))
        self.assertLessEqual(a.px, b.px)


class AgentStub:
    """The display agent: 0.6 em per character, 1920 x 1080, small margins
    and lyrics from the top (STYLE_TOP); old: no /song/metrics and no layout."""

    def __init__(self, old=False):
        self.old, self.calls = old, []

    async def __call__(self, cfg, ip, path, payload, timeout=3.0):
        self.calls.append((ip, path, payload))
        if path == "/song/metrics":
            if self.old:
                raise songs.AgentError("not found", 502, agent_status=404)
            return {"ok": True, "width": 1920, "height": 1080, "ref": 100, "widths": [60] * len(payload["chars"]),
                    "slide_style": L.STYLE_TOP}
        if self.old and "layout" in payload:
            raise songs.AgentError("bad request", 502, agent_status=400)
        return {"ok": True, "action": payload["action"]}

    def shows(self):
        return [p for _ip, path, p in self.calls if path == "/song"]


def fake_request(service):
    cfg = SimpleNamespace(desktop_display=SimpleNamespace(enabled=True, token_env="DESKTOP_AGENT_TOKEN"))
    return SimpleNamespace(app=SimpleNamespace(state=SimpleNamespace(cfg=cfg, songs=service)))


def service_with(*texts, **settings):
    service = SongService(Path(tempfile.mkdtemp()))
    service.songs = {"a.foil": {"title": "Lied", "copyright": "(c) Test", "books": [],
                                "slides": [{"key": str(i + 1), "text": t} for i, t in enumerate(texts)]}}
    if settings:
        service.settings = service.settings.model_copy(update=settings)
    return service


class NavigationTests(unittest.IsolatedAsyncioTestCase):
    async def test_steps_and_counts_go_over_the_verses(self):
        service = service_with(SHORT, TWO_STANZAS, "Kurz")
        agent = AgentStub()
        request = fake_request(service)
        with patch("app.display_agent.call", agent):
            answer = await songs.show_slide(request, "a.foil", 0)
            self.assertEqual(answer["slide_count"], 4)     # title, 1, 2, 3: one per verse
            self.assertEqual([s["key"] for s in answer["song"]["shown"]], ["Titel", "1", "2", "3"])
            texts = []
            for _ in range(3):
                await songs.song_next(request)
                texts.append(agent.shows()[-1]["text"])
            self.assertEqual(texts, [SHORT, TWO_STANZAS, "Kurz"])     # each verse whole
            await songs.song_next(request)                   # after the last: dark
            self.assertEqual(agent.shows()[-1]["action"], "blank")
            await songs.song_prev(request)
            self.assertEqual(service.live["slide"], 3)
            await songs.show_slide(request, "a.foil", 2)
            sent = agent.shows()[-1]
            self.assertEqual(sent["layout"]["lines"], TWO_STANZAS.split("\n"))
            self.assertEqual(sent["layout"]["screen"], [1920, 1080])
            self.assertAlmostEqual(sent["layout"]["px"], largest_fitting(17))
            self.assertEqual((sent["title"], sent["copyright"], sent["next"]), ("", "", "Kurz"))
            live = songs._live_view(service)
            self.assertEqual(live["slide_count"], 4)
            self.assertNotIn("parts", live["song"]["shown"][2])

    async def test_every_screen_gets_its_own_layout_of_the_same_slides(self):
        service = service_with(SHORT, TWO_STANZAS, targets=[songs.SongTarget(ip="192.168.188.11", monitor=2),
                                                         songs.SongTarget(ip="192.168.188.12", monitor=1)])
        sizes = {"192.168.188.11": (1920, 1080), "192.168.188.12": (1024, 768)}
        calls = []

        async def two_agents(cfg, ip, path, payload, timeout=3.0):
            calls.append((ip, path, payload))
            if path == "/song/metrics":
                w, h = sizes[ip]
                return {"ok": True, "width": w, "height": h, "ref": 100, "widths": [60] * len(payload["chars"])}
            return {"ok": True}

        with patch("app.display_agent.call", two_agents):
            await songs.show_slide(fake_request(service), "a.foil", 2)
        sent = {ip: p for ip, path, p in calls if path == "/song"}
        self.assertEqual(sent["192.168.188.11"]["text"], TWO_STANZAS)
        self.assertEqual(sent["192.168.188.12"]["text"], TWO_STANZAS)
        self.assertEqual(sent["192.168.188.11"]["layout"]["screen"], [1920, 1080])
        self.assertEqual(sent["192.168.188.12"]["layout"]["screen"], [1024, 768])
        self.assertEqual((sent["192.168.188.11"]["monitor"], sent["192.168.188.12"]["monitor"]), (2, 1))

    async def test_old_agent_gets_the_verse_without_layout_and_is_remembered(self):
        service = service_with(SHORT, TWO_STANZAS)
        agent = AgentStub(old=True)
        request = fake_request(service)
        with patch("app.display_agent.call", agent):
            answer = await songs.show_slide(request, "a.foil", 1)
            self.assertEqual(answer["slide_count"], 3)    # title, 1, 2
            first = agent.shows()
            self.assertEqual(len(first), 1)                # estimate: no layout sent at all
            self.assertNotIn("layout", first[0])
            n = len(agent.calls)
            await songs.song_next(request)
            self.assertEqual(len(agent.calls), n + 1)      # no metrics asked again, one request
            self.assertEqual(agent.shows()[-1]["text"], TWO_STANZAS)

    async def test_the_layout_is_worked_out_once_per_song_and_settings(self):
        service = service_with(SHORT, TWELVE)
        request = fake_request(service)
        with patch("app.display_agent.call", AgentStub()), \
                patch.object(L, "plan_song", wraps=L.plan_song) as planned:
            await songs.show_slide(request, "a.foil", 0)
            for _ in range(2):
                await songs.song_next(request)
            self.assertEqual(planned.call_count, 1)        # stepping on: the kept layout
            service.save_settings(service.settings.model_copy(update={"font_size": 60}))
            await songs.song_prev(request)
            self.assertEqual(planned.call_count, 2)        # new settings: laid out again
        self.assertEqual(service.layout_rev, 2)

    async def test_a_size_change_keeps_the_live_verse(self):
        service = service_with(SHORT, TWO_STANZAS, "Kurz")
        request = fake_request(service)
        with patch("app.display_agent.call", AgentStub()):
            await songs.show_slide(request, "a.foil", 2)
            service.save_settings(service.settings.model_copy(update={"font_size": 40}))
            await songs.relayout_live(request)
        self.assertEqual(service.live["slide"], 2)
        self.assertEqual(service.slides("a.foil")[2]["text"], TWO_STANZAS)


class SettingTakenOverTests(unittest.TestCase):
    def test_the_old_largest_size_becomes_the_fixed_size(self):
        with tempfile.TemporaryDirectory() as directory:
            old = {"library_path": "", "monitor": 2, "fullscreen": True, "font": "Verdana", "font_size": 84,
                   "text_color": "#ffffff", "background_color": "#000000", "title_slide": True,
                   "show_title": True, "show_copyright": True, "text_align": "center", "show_next_preview": True}
            Path(directory, "song_display.json").write_text(json.dumps(old), encoding="utf-8")
            self.assertEqual(SongService(Path(directory)).settings.font_size, 84)


class LayoutSpeedTests(unittest.TestCase):
    def test_a_long_song_is_laid_out_quickly(self):
        import time
        texts = [STANZA + "\n" + TWELVE for _ in range(150)]
        start = time.perf_counter()
        (layout,) = plan(*texts)
        self.assertLess(time.perf_counter() - start, 10)
        self.assertEqual(len(layout.slides), 150)


class TitleSlideSwitchTests(unittest.TestCase):
    def test_the_same_verse_with_and_without_the_title_slide(self):
        titled = [{"key": "Titel", "title_slide": True}, {"key": "1"}, {"key": "2"}, {"key": "3"}]
        plain = [{"key": "1"}, {"key": "2"}, {"key": "3"}]
        self.assertEqual([songs.remap_slide(titled, plain, i) for i in range(4)], [0, 0, 1, 2])
        self.assertEqual([songs.remap_slide(plain, titled, i) for i in range(3)], [1, 2, 3])
        self.assertEqual([songs.remap_slide(plain, plain, i) for i in range(3)], [0, 1, 2])
        self.assertEqual(songs.remap_slide(plain, plain[:2], 2), 1)       # a verse less: the last one
        self.assertEqual(songs.remap_slide(plain, [], 2), 0)


class ServiceTests(unittest.IsolatedAsyncioTestCase):
    async def test_the_live_verse_stays_when_the_title_slide_is_switched(self):
        service = service_with(SHORT, TWO_STANZAS, "Kurz")
        request = fake_request(service)
        with patch("app.display_agent.call", AgentStub()):
            await songs.show_slide(request, "a.foil", 2)       # title, 1, [2], 3
            service.save_settings(service.settings.model_copy(update={"title_slide": False}))
            await songs.relayout_live(request)
        self.assertEqual([s["key"] for s in service.slides("a.foil")], ["1", "2", "3"])
        self.assertEqual(service.live["slide"], 1)              # still verse 2

    async def test_a_jump_from_an_older_numbering_lands_on_the_meant_verse(self):
        service = service_with(SHORT, TWO_STANZAS, "Kurz")
        agent = AgentStub()
        request = fake_request(service)
        with patch("app.display_agent.call", agent):
            answer = await songs.show_slide(request, "a.foil", 0)
            old_rev = answer["layout_rev"]
            service.save_settings(service.settings.model_copy(update={"title_slide": False}))
            await songs.relayout_live(request)
            # The page still counts with the title slide: its slide 3 was "3".
            answer = await songs.show_slide(request, "a.foil", 3, rev=old_rev)
            self.assertEqual(agent.shows()[-1]["text"], "Kurz")
            self.assertEqual(answer["slide"], 2)
            stale = await songs.show_slide(request, "a.foil", 1, rev=12345)
            self.assertEqual(stale.status_code, 409)

    async def test_a_verse_too_long_is_logged(self):
        service = service_with(SHORT, HUGE)
        with patch("app.display_agent.call", AgentStub()), self.assertLogs("mixer.songs", "WARNING") as logged:
            await songs.show_slide(fake_request(service), "a.foil", 2)
        self.assertTrue(any("too long" in line and "2" in line for line in logged.output), logged.output)
        self.assertTrue(service.layouts["a.foil"]["screens"][0]["slides"][2]["overflow"])

    async def test_an_updated_agent_is_asked_for_everything_again(self):
        service = service_with(SHORT, TWO_STANZAS)
        old = AgentStub(old=True)
        request = fake_request(service)
        with patch("app.display_agent.call", old):
            await songs.show_slide(request, "a.foil", 0)
        self.assertIn(("192.168.188.11", "no_metrics"), service.agent_memory)

        class Updated(AgentStub):
            async def __call__(self, cfg, ip, path, payload, timeout=3.0):
                answer = await super().__call__(cfg, ip, path, payload, timeout)
                return {**answer, "started_at": 2000.0}

        updated = Updated()
        with patch("app.display_agent.call", updated):
            await songs.song_next(request)                  # the new agent answers with its start time
            self.assertNotIn(("192.168.188.11", "no_metrics"), service.agent_memory)
            await songs.song_next(request)                  # now: measured, laid out, sent with layout
        self.assertIn("layout", updated.shows()[-1])
        self.assertTrue(any(path == "/song/metrics" for _ip, path, _p in updated.calls))

    async def test_a_refused_value_does_not_demote_the_agent(self):
        service = service_with(SHORT)

        async def picky(cfg, ip, path, payload, timeout=3.0):
            if path == "/song/metrics":
                return {"ok": True, "width": 1920, "height": 1080, "ref": 100, "widths": [60] * len(payload["chars"])}
            raise songs.AgentError("unprocessable", 502, agent_status=422)

        with patch("app.display_agent.call", picky):
            await songs.show_slide(fake_request(service), "a.foil", 1)
        self.assertNotIn(("192.168.188.11", "song_level"), service.agent_memory)

    async def test_a_new_window_size_lays_the_song_out_again(self):
        service = service_with(SHORT, TWELVE)
        calls = []

        async def agent(cfg, ip, path, payload, timeout=3.0):
            calls.append((path, payload))
            if path == "/song/metrics":
                return {"ok": True, "width": 1920, "height": 1080, "ref": 100, "widths": [60] * len(payload["chars"])}
            return {"ok": True, "action": payload["action"], "window": [payload["monitor"], 1280, 1024]}

        request = fake_request(service)
        with patch("app.display_agent.call", agent):
            await songs.show_slide(request, "a.foil", 1)
            self.assertEqual(calls[-1][1]["layout"]["screen"], [1920, 1080])
            await songs.song_next(request)
        self.assertEqual(calls[-1][1]["layout"]["screen"], [1280, 1024])   # the agent's real window now
        self.assertEqual(sum(1 for path, _ in calls if path == "/song/metrics"), 1)   # widths kept

    async def test_all_screens_down_each_screen_is_reset_to_its_own_request(self):
        service = service_with(SHORT, TWO_STANZAS, targets=[songs.SongTarget(ip="192.168.188.11", monitor=2),
                                                         songs.SongTarget(ip="192.168.188.12", monitor=1)])
        sizes = {"192.168.188.11": (1920, 1080), "192.168.188.12": (1024, 768)}
        down = {"value": False}

        async def agents(cfg, ip, path, payload, timeout=3.0):
            if path == "/song/metrics":
                w, h = sizes[ip]
                return {"ok": True, "width": w, "height": h, "ref": 100, "widths": [60] * len(payload["chars"])}
            if down["value"]:
                raise songs.AgentError("display agent unavailable", 502)
            return {"ok": True}

        request = fake_request(service)
        with patch("app.display_agent.call", agents):
            await songs.show_slide(request, "a.foil", 1)
            down["value"] = True
            await songs.song_next(request)
            for ip, (w, h) in sizes.items():
                cfg_payload = service.senders[ip].latest
                self.assertIsNotNone(cfg_payload)
                self.assertEqual(cfg_payload[1]["layout"]["screen"], [w, h])   # its own layout, not the other's
            service.close()
        self.assertEqual(service.live["slide"], 1)


if __name__ == "__main__":
    unittest.main()
