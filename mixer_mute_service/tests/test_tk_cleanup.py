"""Real Tk roots in the tests: made with tests.helpers.make_tk_root only.

A Tcl interpreter freed in another thread aborts the process ("Tcl_AsyncDelete:
async handler deleted by the wrong thread"). Roots left in reference cycles
(mock call records, spies) were freed by whichever thread ran the garbage
collector next, e.g. a TestClient's event loop: Python crashed after the tests.
make_tk_root frees each root on the main thread when its test ends, and skips
real Tk windows on macOS unless MIXER_TK_TESTS=1 (or REQUIRE_TK=1, as in CI).
"""
from __future__ import annotations

import gc
import os
import re
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from tests.helpers import make_tk_root, real_tk_skip_reason, require_tk

tkinter = require_tk()
MAKES_ROOT = re.compile(r"\bTk\(\)|\bcreate_root\(\)")


class RuleTests(unittest.TestCase):
    def test_no_test_makes_a_root_past_the_helper(self):
        for path in sorted(Path(__file__).parent.glob("test_*.py")):
            if path.name != Path(__file__).name:
                with self.subTest(file=path.name):
                    self.assertIsNone(MAKES_ROOT.search(path.read_text(encoding="utf-8")),
                                      "make real Tk roots with tests.helpers.make_tk_root")

    def test_quiet_on_macos_unless_asked(self):
        cases = [("darwin", {}, True), ("darwin", {"MIXER_TK_TESTS": "1"}, False),
                 ("darwin", {"REQUIRE_TK": "1"}, False), ("darwin", {"MIXER_TK_TESTS": "0"}, True),
                 ("linux", {}, False), ("win32", {}, False)]
        for platform, env, skipped in cases:
            with self.subTest(platform=platform, env=env), patch("sys.platform", platform), \
                    patch.dict(os.environ, env, clear=False):
                for name in ("MIXER_TK_TESTS", "REQUIRE_TK"):
                    if name not in env:
                        os.environ.pop(name, None)
                self.assertEqual(real_tk_skip_reason() is not None, skipped)


@unittest.skipIf(tkinter is None, "this Python has no tkinter")
class HelperTests(unittest.TestCase):
    def run_inner(self, body):
        class Inner(unittest.TestCase):
            def runTest(inner):
                body(inner)

        result = unittest.TestResult()
        Inner().run(result)
        if result.skipped:
            self.skipTest(result.skipped[0][1])
        return result

    def test_a_root_in_a_cycle_is_freed_when_the_test_ends(self):
        gc.disable()   # no collection may free it by chance
        self.addCleanup(gc.enable)

        def body(inner):
            root = make_tk_root(inner, "spy")
            inner.spy = Mock()
            inner.spy(root)            # the mock's call record holds the root ...
            inner.spy.me = inner.spy   # ... and the mock is in a cycle

        result = self.run_inner(body)
        self.assertEqual((result.failures, result.errors), ([], []))
        self.assertFalse([o for o in gc.get_objects() if type(o) is tkinter.Tk], "freed right there")

    def test_a_root_still_held_fails_the_test(self):
        kept = []
        result = self.run_inner(lambda inner: kept.append(make_tk_root(inner)))
        self.assertEqual(len(result.failures), 1)
        self.assertIn("outlives the test", result.failures[0][1])
        result.failures.clear()   # free it here, on the main thread
        kept.clear()
        gc.collect()
        self.assertFalse([o for o in gc.get_objects() if type(o) is tkinter.Tk])


if __name__ == "__main__":
    unittest.main()
