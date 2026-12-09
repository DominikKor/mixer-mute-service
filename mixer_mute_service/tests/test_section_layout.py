"""The page's two columns (app/static/js/layout.js, index.html, app.css).

Left: only the Programm, always open; right: every other section, one under
the other, in an order the user sets with "Anordnen" (▲ ▼ only). The pure
functions run in quickjs: the order from saved prefs (also every earlier
format: gallery, rows, order), moving up and down, which sections stay put
in the page, and the scroll-spy of the jump bar. Skips the quickjs part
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
