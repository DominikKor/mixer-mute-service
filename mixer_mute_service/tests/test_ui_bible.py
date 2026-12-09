"""The Bibel section (index.html, js/bible.js, css/bible.css) and the
overlay page (overlay/bible.html): wired like the other sections, its Cam
keys are the Steuerung keys "Bibel Cam N" (same IDs, scene and "@bibel", so
applyObsStatus colours them), every key a finger can reach is at least 44 px
high, no Lower Third is left in the UI, and the screen shows the preview
while one is there and the live page otherwise.

bibleFrameState runs in quickjs; skips without quickjs (REQUIRE_TK=1: error).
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

    def test_cam_keys_are_the_steuerung_keys(self):
        keys = re.findall(r'data-bible-cam="([^"]+)" data-obs-overlay-scene="([^"]+)" data-obs-overlay-source="([^"]+)"', HTML)
        self.assertEqual(len(keys), 2)
        for button_id, scene, source in keys:
            action = COMPANION_BUTTONS_BY_ID[button_id]["native_action"]
            self.assertEqual((scene, source), (action["scene"], action["source"]))
            self.assertEqual(source, "@bibel")

    def test_no_lower_third_left(self):
        for path in [*(STATIC / "js").glob("*.js"), STATIC / "index.html"]:
            text = path.read_text(encoding="utf-8")
            self.assertNotIn("lower-third", text, path.name)
            self.assertNotIn("obs_lower_third_source", text, path.name)
        self.assertIn('[STEP_BIBLE]: "Bibel einblenden"', (STATIC / "js" / "program.js").read_text(encoding="utf-8"))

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


if __name__ == "__main__":
    unittest.main()
