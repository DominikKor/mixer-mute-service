"""The Action Buttons section (index.html, js/program.js): its name, and its
Programmpunkt-Vorlagen block (the program shortcuts), which folds.

The block starts folded on every device and stays open per device once
opened (ui prefs: shortcutsOpen). Visible texts say "Action Buttons",
"Action Button" and "Programmpunkt-Vorlage" (no "Profil", no "Desktop"
but the Desktop-Agent program); ids, classes and API names keep
"desktop" and "shortcut". The fold runs in quickjs on a small fake DOM.
Skips the quickjs part without quickjs; with REQUIRE_TK=1 (CI) a missing
quickjs is an error.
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

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"


def visible_text(source):
    """Strings and markup text, without comments, ids, classes and data attributes."""
    source = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    source = re.sub(r"(?m)^\s*//.*$", "", source)
    return re.sub(r'\b(id|class|data-[\w-]+|aria-controls|for)="[^"]*"', "", source)


class ActionButtonsTextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.html = (STATIC / "index.html").read_text(encoding="utf-8")
        cls.program = (STATIC / "js" / "program.js").read_text(encoding="utf-8")

    def test_section_is_called_action_buttons(self):
        self.assertIn('aria-controls="desktop-body">Action Buttons</button>', self.html)
        self.assertIn('<h3 id="profile-title">Neuer Action Button</h3>', self.html)
        self.assertIn("<th>Action Buttons</th>", self.html)
        self.assertIn('"Action Buttons · Schritte in dieser Reihenfolge"', self.program)
        self.assertIn('data-section="desktop"', self.html)   # the id stays

    def test_no_visible_desktop_key_or_shortcut_left(self):
        others = ("files.js", "desktop.js", "cameras.js", "controls.js", "group-faders.js")
        for name, source in (("index.html", self.html), ("program.js", self.program),
                             *((other, (STATIC / "js" / other).read_text(encoding="utf-8")) for other in others)):
            text = visible_text(source)
            self.assertNotIn("Desktop-Taste", text, name)
            self.assertNotIn("unter Desktop", text, name)
            strings = re.findall(r'"[^"\n]*"|`[^`]*`|>[^<>{}\n]+<', text)
            # "Desktop-Agent" is the agent program on the PCs, not an Action Button.
            shown = [re.sub(r"\$\{[^}]*\}", "", s) for s in strings if not s.startswith("`/desktop/")]  # not the code in ${…}
            left = [s for s in shown if re.search(r"Profil|Desktop(?!-Agent)", s)]
            self.assertEqual(left, [], name)
            strings = re.findall(r'"[^"\n]*"|`[^`]*`|>[^<>{}\n]+<', text)
            self.assertEqual([s for s in strings if "Shortcut" in s and "ICON_" not in s], [], name)

    def test_block_starts_folded_in_the_page(self):
        block = re.search(r'<div id="desktop-shortcuts".*?\n    </div>', self.html, re.S).group(0)
        self.assertIn('class="desktop-shortcuts folded"', block)
        self.assertRegex(block, r'id="shortcuts-toggle"[^>]*aria-expanded="false"')
        self.assertRegex(block, r'<div id="desktop-shortcut-keys"[^>]*hidden>')
        self.assertIn(">Programmpunkt-Vorlagen<", block)
        css = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
        rule = re.search(r"\n\.desktop-shortcuts \{([^}]*)\}", css).group(1)
        self.assertRegex(rule, r"margin-top: (1[6-9]|[2-9]\d)px")   # room between the keys and the block


@unittest.skipIf(quickjs is None, "needs quickjs")
class ShortcutsFoldTest(unittest.TestCase):
    def setUp(self):
        program = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
        functions = [re.search(rf"\nfunction {name}\(.*?\n\}}\n", program, re.S).group(0)
                     for name in ("applyShortcutsOpen", "setShortcutsOpen")]
        self.js = quickjs.Context()
        self.js.eval("""
class El {
  constructor() { this.hidden = false; this.attrs = {}; this.title = ""; this.classes = new Set();
    const self = this;
    this.classList = { toggle: (c, on) => on ? self.classes.add(c) : self.classes.delete(c), contains: c => self.classes.has(c) }; }
  setAttribute(k, v) { this.attrs[k] = v; }
  getAttribute(k) { return this.attrs[k]; }
}
const NODES = {};
function $(id) { return NODES[id] || (NODES[id] = new El()); }
let PREFS = {};
function loadUiPrefs() { return JSON.parse(JSON.stringify(PREFS)); }
function saveUiPrefs(p) { PREFS = JSON.parse(JSON.stringify(p)); }
function state() { return { folded: $("desktop-shortcuts").classList.contains("folded"), hidden: $("desktop-shortcut-keys").hidden,
                            expanded: $("shortcuts-toggle").getAttribute("aria-expanded") }; }
""" + "\n".join(functions))

    def state(self):
        return json.loads(self.js.eval("JSON.stringify(state())"))

    def test_new_device_starts_folded(self):
        self.js.eval("applyShortcutsOpen()")
        self.assertEqual(self.state(), {"folded": True, "hidden": True, "expanded": "false"})

    def test_opening_is_remembered(self):
        self.js.eval("setShortcutsOpen(true)")
        self.assertEqual(self.state(), {"folded": False, "hidden": False, "expanded": "true"})
        self.assertEqual(json.loads(self.js.eval("JSON.stringify(PREFS)")), {"shortcutsOpen": True})
        self.js.eval('$("desktop-shortcut-keys").hidden = true; applyShortcutsOpen()')   # a reload
        self.assertFalse(self.state()["hidden"])
        self.js.eval("setShortcutsOpen(false); applyShortcutsOpen()")
        self.assertEqual(self.state(), {"folded": True, "hidden": True, "expanded": "false"})


if __name__ == "__main__":
    unittest.main()
