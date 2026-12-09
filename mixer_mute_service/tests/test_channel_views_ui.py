"""Views of the Channels section in the page (app/static/js/channel-views.js
and renderChannels in desktop.js), run in quickjs.

The view only picks which channel strips are drawn and in which order;
switching it makes no request at all (so nothing can reach the mixer), and
the view code only ever talks to /channel-views. A missing or deleted view
falls back to "Alle". Skips without quickjs; with REQUIRE_TK=1 (CI) a
missing quickjs is an error.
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

JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js"

# Stand-ins for the page around channel-views.js: every request is recorded.
PRELUDE = """
const CALLS = [];
function api(method, path, body) { CALLS.push([method, path, body === undefined ? null : body]); return Promise.resolve({ ok: true, status: 200, data: { ok: true, views: [] } }); }
const ICON_CHECK = "check", ICON_NONE = "none", ICON_EDIT_LIST = "", ICON_SLIDERS = "", ICON_PENCIL = "",
  ICON_LEFT = "", ICON_RIGHT = "", ICON_TRASH = "";
function toast() {}
const STORED = {};
function storeGet(key) { return key in STORED ? STORED[key] : null; }
function storeSet(key, value) { STORED[key] = value; }
function $(id) { return null; }
const document = { querySelector() { return null; } };
let LAST_STATE = { channels: { 1: {}, 2: {}, 3: {}, 4: {}, 17: { main_output: true } } };
const DRAWN = [];
function renderChannels(state) { DRAWN.push(channelViewKeys(Object.keys(state.channels), currentChannelView())); }
"""


@unittest.skipIf(quickjs is None, "needs quickjs")
class ChannelViewUiTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(PRELUDE + (JS / "channel-views.js").read_text(encoding="utf-8"))
        self.js.eval("""CHANNEL_VIEW_LIST = [
            { id: "all", name: "Alle", builtin: true, channels: [1, 2, 3, 4, 17] },
            { id: "v1", name: "Band", builtin: false, channels: [4, 1, 99, 4] },
            { id: "v2", name: "Leer", builtin: false, channels: [] }];""")

    def call(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def test_filter_keeps_the_view_order_and_only_known_channels(self):
        keys = '["17", "3", "1", "2", "4"]'
        self.assertEqual(self.call(f"channelViewKeys({keys}, null)"), [1, 2, 3, 4, 17])
        self.assertEqual(self.call(f"channelViewKeys({keys}, CHANNEL_VIEW_LIST[0])"), [1, 2, 3, 4, 17])
        self.assertEqual(self.call(f"channelViewKeys({keys}, CHANNEL_VIEW_LIST[1])"), [4, 1])   # 99 unknown, 4 once
        self.assertEqual(self.call(f"channelViewKeys({keys}, CHANNEL_VIEW_LIST[2])"), [])
        self.assertEqual(self.call("channelViewKeys([], CHANNEL_VIEW_LIST[1])"), [])          # no mixer state yet

    def test_missing_view_falls_back_to_all(self):
        self.assertEqual(self.call("channelViewPick(CHANNEL_VIEW_LIST, 'v1').id"), "v1")
        self.assertEqual(self.call("channelViewPick(CHANNEL_VIEW_LIST, 'gone').id"), "all")
        self.assertEqual(self.call("channelViewPick(CHANNEL_VIEW_LIST, null).id"), "all")
        self.js.eval("selectChannelView('gone')")
        self.assertEqual(self.call("[CHANNEL_VIEW_ID, STORED.mixer_channel_view]"), ["all", "all"])

    def test_switching_views_sends_nothing(self):
        for view in ("v1", "v2", "all", "v1"):
            self.js.eval(f"selectChannelView({json.dumps(view)})")
        self.assertEqual(self.call("CALLS"), [])                     # not a single request
        self.assertEqual(self.call("DRAWN"), [[4, 1], [], [1, 2, 3, 4, 17], [4, 1]])
        self.assertEqual(self.call("STORED.mixer_channel_view"), "v1")   # remembered on this device

    def test_editing_lists_the_view_first_then_the_rest(self):
        got = self.call("channelViewChoices(LAST_STATE.channels, CHANNEL_VIEW_LIST[1])")
        self.assertEqual(got, [{"ch": 4, "on": True}, {"ch": 1, "on": True}, {"ch": 2, "on": False},
                               {"ch": 3, "on": False}, {"ch": 17, "on": False}])
        self.assertEqual([c["on"] for c in self.call("channelViewChoices(LAST_STATE.channels, null)")], [False] * 5)

    def test_the_tab_row_scrolls_itself_never_the_page(self):
        # Row 300 px wide, scrolled to 0: a tab at 350..450 brings the row to 150.
        self.assertEqual(self.call("channelTabScroll(0, 300, 350, 100)"), 150)
        self.assertEqual(self.call("channelTabScroll(200, 300, 50, 80)"), 50)     # left of the view
        self.assertEqual(self.call("channelTabScroll(100, 300, 150, 80)"), 100)   # already in sight
        source = (JS / "channel-views.js").read_text(encoding="utf-8")
        self.assertNotIn("scrollIntoView", source)                               # would scroll the page

    def test_a_tab_being_renamed_is_not_redrawn(self):
        self.js.eval("""$ = id => id === "channel-view-tabs"
            ? { querySelector: sel => sel === "input.inline-rename" ? {} : null,
                replaceChildren() { throw new Error("redrawn during a rename"); } } : null;""")
        self.js.eval("renderChannelViewTabs()")                                    # no error: left alone

    def test_the_menu_lists_every_view_with_the_selected_one_checked(self):
        self.js.eval("selectChannelView('v1')")
        items = self.call("channelViewMenuItems().slice(0, 3).map(i => [i.label, i.checked])")
        self.assertEqual(items, [["Alle", False], ["Band", True], ["Leer", False]])

    def test_changes_carry_the_revision_they_started_from(self):
        self.js.eval("CHANNEL_VIEW_REVISION = 7; moveChannelView(CHANNEL_VIEW_LIST[1], 1)")
        self.assertEqual(self.call("CALLS"), [["POST", "/channel-views/order", {"ids": ["v2", "v1"], "revision": 7}]])

    def test_view_code_only_talks_to_its_own_store(self):
        source = (JS / "channel-views.js").read_text(encoding="utf-8")
        paths = re.findall(r'api\(\s*"[A-Z]+",\s*[`"]([^`"]+)[`"]', source)
        paths += re.findall(r'channelViewRequest\(\s*"[A-Z]+",\s*[`"]([^`"]+)[`"]', source)
        self.assertTrue(paths)
        self.assertTrue(all(path.startswith("/channel-views") for path in paths), paths)
        render = re.search(r"function renderChannels\(.*?\n\}\n", (JS / "desktop.js").read_text(encoding="utf-8"), re.S)
        self.assertNotIn("api(", render.group(0))                  # drawing never sends


if __name__ == "__main__":
    unittest.main()
