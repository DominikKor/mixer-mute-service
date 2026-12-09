"""Startklar-Check on the page (app/static/js/preflight.js, css/preflight.css).

- The summary line says "Alles startklar" or "3 Warnungen, 1 Problem" with
  the right plurals, and the progress while areas are still out.
- Problems come first, then warnings, the rest in the service's order.
- The areas are the service's (app/preflight.py AREAS), in its order.
- A failed request (service gone, too slow, an error answer) is amber with
  "Konnte nicht geprüft werden", never grey or green: seven failed areas
  read "7 Warnungen", and "Alles startklar" needs every area answered.
- index.html has the key, the window and the script in a valid place.
- Everything tappable is at least 44 px (the key also when icon-only).

The JS parts run in quickjs; they skip without it, with REQUIRE_TK=1 (CI)
a missing quickjs is an error.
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

from app.preflight import AREAS

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
JS = STATIC / "js" / "preflight.js"
CSS = STATIC / "css" / "preflight.css"
HTML = STATIC / "index.html"


@unittest.skipIf(quickjs is None, "needs quickjs")
class PreflightJsTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        # The page's $ (js/app.js): the listeners at the end of the file need an element.
        self.js.eval("const $ = id => ({ id, addEventListener() {} });")
        self.js.eval((STATIC / "js" / "mixer-lock.js").read_text(encoding="utf-8"))  # mixerReasonText
        self.js.eval(JS.read_text(encoding="utf-8"))

    def call(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def fn(self, name, *args):
        return self.call(f"{name}({', '.join(json.dumps(a) for a in args)})")

    def counts(self, ok=0, warn=0, bad=0, unchecked=0):
        return {"ok": ok, "warn": warn, "bad": bad, "unchecked": unchecked}

    def test_summary_texts(self):
        self.assertEqual(self.fn("preflightSummaryText", self.counts(ok=9, unchecked=3)), "Alles startklar")
        self.assertEqual(self.fn("preflightSummaryText", self.counts(warn=1)), "1 Warnung")
        self.assertEqual(self.fn("preflightSummaryText", self.counts(warn=3, bad=1)), "3 Warnungen, 1 Problem")
        self.assertEqual(self.fn("preflightSummaryText", self.counts(bad=2)), "2 Probleme")
        self.assertEqual(self.fn("preflightSummaryText", self.counts(), 3), "Prüfe… 4 von 7 Bereichen fertig")

    def test_overall_ignores_unchecked(self):
        self.assertEqual(self.fn("preflightOverall", self.counts(ok=2, unchecked=5)), "ok")
        self.assertEqual(self.fn("preflightOverall", self.counts(warn=1)), "warn")
        self.assertEqual(self.fn("preflightOverall", self.counts(warn=1, bad=1)), "bad")

    def test_counts(self):
        areas = [{"items": [{"status": "ok"}, {"status": "bad"}]}, {"items": [{"status": "unchecked"}]}, {}]
        self.assertEqual(self.fn("preflightCounts", areas), self.counts(ok=1, bad=1, unchecked=1))

    def test_sorted_problems_first_rest_in_order(self):
        items = [{"id": "a", "status": "ok"}, {"id": "b", "status": "unchecked"}, {"id": "c", "status": "warn"},
                 {"id": "d", "status": "bad"}, {"id": "e", "status": "ok"}, {"id": "f", "status": "warn"}]
        self.assertEqual([i["id"] for i in self.fn("preflightSorted", items)], ["d", "c", "f", "a", "b", "e"])

    def test_time_text(self):
        text = self.fn("preflightTimeText", "2026-12-09T09:41:07")
        self.assertEqual(text, "geprüft 09:41:07")
        self.assertEqual(self.fn("preflightTimeText", "kaputt"), "")

    def test_failed_area_is_amber(self):
        area = self.fn("preflightFailedArea", "")
        self.assertEqual(area["status"], "warn")
        self.assertFalse(area["answered"])
        self.assertEqual(area["items"][0]["status"], "warn")
        self.assertEqual(area["items"][0]["title"], "Konnte nicht geprüft werden")
        self.assertEqual(area["items"][0]["detail"], "Dienst nicht erreichbar")

    def test_failed_fetch_paths(self):
        gone = self.fn("preflightAreaResult", "obs", {"ok": False, "status": 0, "data": None})
        self.assertEqual((gone["status"], gone["items"][0]["detail"]), ("warn", "Dienst nicht erreichbar"))
        slow = self.fn("preflightAreaResult", "obs",
                       {"ok": False, "status": 504, "data": {"reason": "Startklar-Check hat zu lange gedauert"}})
        self.assertEqual(slow["items"][0]["detail"], "Startklar-Check hat zu lange gedauert")
        empty = self.fn("preflightAreaResult", "obs", {"ok": True, "status": 200, "data": {"areas": []}})
        self.assertEqual((empty["status"], empty["answered"]), ("warn", False))
        area = {"id": "obs", "status": "ok", "answered": True, "items": [{"status": "ok"}]}
        self.assertEqual(self.fn("preflightAreaResult", "obs", {"ok": True, "status": 200, "data": {"areas": [area]}}),
                         area)

    def test_all_requests_failed_is_never_all_clear(self):
        results = self.call("PREFLIGHT_AREAS.map(a => preflightAreaResult(a.id, {ok: false, status: 0, data: null}))")
        counts = self.fn("preflightCounts", results)
        complete = self.fn("preflightComplete", results)
        self.assertFalse(complete)
        self.assertEqual(self.fn("preflightOverall", counts, complete), "warn")
        self.assertEqual(self.fn("preflightSummaryText", counts, 0, 7, complete), "7 Warnungen")

    def test_not_answered_without_warnings_is_amber(self):
        clean = self.counts(ok=5, unchecked=2)
        self.assertEqual(self.fn("preflightOverall", clean, False), "warn")
        self.assertEqual(self.fn("preflightSummaryText", clean, 0, 7, False), "Nicht alles geprüft")
        self.assertTrue(self.fn("preflightComplete", [{"answered": True}, {}]))
        self.assertFalse(self.fn("preflightComplete", [{"answered": True}, {"answered": False}]))

    def test_areas_are_the_services(self):
        self.assertEqual([(a["id"], a["title"]) for a in self.call("PREFLIGHT_AREAS")],
                         [(a[0], a[1]) for a in AREAS])


class PreflightPageTests(unittest.TestCase):
    html = HTML.read_text(encoding="utf-8")
    css = CSS.read_text(encoding="utf-8")

    def test_key_window_and_ids(self):
        for element_id in ("preflight-btn", "preflight-dialog", "preflight-summary", "preflight-progress",
                           "preflight-areas", "preflight-time", "preflight-again", "preflight-close"):
            self.assertIn(f'id="{element_id}"', self.html, element_id)
        self.assertIn("Nochmal prüfen", self.html)
        self.assertIn("css/preflight.css", self.html)
        key = re.search(r'<button id="preflight-btn"[^>]*>', self.html).group(0)
        self.assertIn('aria-label="Startklar-Check"', key)
        self.assertIn("add-key", key)  # 44 px high like the other keys of the head

    def test_script_after_its_helpers_before_main(self):
        order = [s.split("?")[0] for s in re.findall(r'<script\s+src="([^"]+)"', self.html)]
        self.assertIn("js/preflight.js", order)
        at = order.index("js/preflight.js")
        self.assertLess(order.index("js/program-live.js"), at)
        self.assertLess(at, order.index("js/main.js"))

    def test_tap_sizes(self):
        app_css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        self.assertRegex(app_css, r"button\.add-key \{[^}]*min-height: 44px")
        self.assertRegex(app_css, r"\.update-actions button \{[^}]*min-height: 44px")
        self.assertRegex(self.css, r"\.preflight-item \{[^}]*min-height: 44px")
        # The icon-only key of a narrow Programm stays 44 px wide.
        narrow = re.search(r"@container section \(max-width: 680px\) \{(.*?)\n\}", self.css, re.S).group(1)
        self.assertRegex(narrow, r"button\.preflight-key \{[^}]*width: 44px")

    def test_window_never_wider_than_the_screen(self):
        rule = re.search(r"dialog\.preflight-dialog \{([^}]*)\}", self.css).group(1)
        self.assertIn("calc(100vw - 32px)", rule)
        self.assertIn("100dvh", rule)


if __name__ == "__main__":
    unittest.main()
