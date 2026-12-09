"""What belongs to the whole page (js/shell.js, js/core.js toasts, css/shell.css):
the connection notice, the Hilfe window with its shortcut list, brightness and
the toasts. The scripts run in quickjs on a small fake DOM. Skips the quickjs
part without quickjs; with REQUIRE_TK=1 (CI) a missing quickjs is an error."""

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
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
SHELL_JS = (STATIC / "js" / "shell.js").read_text(encoding="utf-8")
CORE_JS = (STATIC / "js" / "core.js").read_text(encoding="utf-8")
SONGS_JS = (STATIC / "js" / "songs.js").read_text(encoding="utf-8")
SHELL_CSS = (STATIC / "css" / "shell.css").read_text(encoding="utf-8")
APP_CSS = (STATIC / "css" / "app.css").read_text(encoding="utf-8")


def js_function(source: str, name: str) -> str:
    """One top-level function of a classic script, up to its closing brace."""
    match = re.search(rf"(?m)^(?:async )?function {name}\(", source)
    end = source.index("\n}\n", match.start())
    return source[match.start():end + 3]


FAKE_DOM = r"""
var TIMERS = [], STORE = {}, LISTENERS = {};
function setTimeout(fn, ms) { TIMERS.push({ fn: fn, ms: ms, live: true }); return TIMERS.length - 1; }
function clearTimeout(id) { if (TIMERS[id]) TIMERS[id].live = false; }
function El(tag) {
  this.tag = tag; this.dataset = {}; this.children = []; this.hidden = false; this.className = ""; this.attrs = {};
  this.listeners = {}; this.parentElement = null; this._text = ""; this.open = false; this.title = ""; this.style = {};
  var self = this;
  this.classList = { contains: function (c) { return self.className.split(" ").indexOf(c) >= 0; } };
}
Object.defineProperty(El.prototype, "textContent", {
  get: function () { return this._text + this.children.map(function (c) { return c.textContent; }).join(""); },
  set: function (v) { this._text = v; this.children = []; }
});
Object.defineProperty(El.prototype, "firstElementChild", { get: function () { return this.children[0] || null; } });
El.prototype.appendChild = function (c) { c.parentElement = this; this.children.push(c); return c; };
El.prototype.append = function () { for (var i = 0; i < arguments.length; i++) { var c = arguments[i]; if (typeof c === "string") this._text += c; else this.appendChild(c); } };
El.prototype.addEventListener = function (t, f) { this.listeners[t] = f; };
El.prototype.setAttribute = function (k, v) { this.attrs[k] = v; };
El.prototype.remove = function () { var p = this.parentElement; if (p) p.children = p.children.filter(function (c) { return c !== this; }, this); this.parentElement = null; };
El.prototype.querySelector = function (sel) { var cls = sel.slice(1); return this.children.filter(function (c) { return c.className.split(" ").indexOf(cls) >= 0; })[0] || null; };
El.prototype.focus = function () {};
El.prototype.showModal = function () { this.open = true; };
El.prototype.close = function () { this.open = false; };
var ELS = {};
function $(id) { return ELS[id] || (ELS[id] = new El("div")); }
var document = { documentElement: new El("html"), createElement: function (t) { return new El(t); },
  addEventListener: function (t, f) { LISTENERS[t] = f; }, querySelector: function () { return null; } };
var location = { reload: function () { RELOADED = true; } }, RELOADED = false;
function storeGet(k) { return k in STORE ? STORE[k] : null; }
function storeSet(k, v) { STORE[k] = v; }
"""


@unittest.skipIf(quickjs is None, "needs quickjs")
class ShellScriptTests(unittest.TestCase):
    def setUp(self):
        self.js = quickjs.Context()
        self.js.eval(FAKE_DOM)
        self.js.eval(SHELL_JS)
        for name in ("toastKind", "toastLifetime", "dismissToast", "raiseToasts", "toast"):
            self.js.eval(js_function(CORE_JS, name))
        self.js.eval("var TOAST_MAX = 4; var TOAST_BASE_MS = { ok: 3500, info: 5000, err: 7000 };")

    def value(self, expression):
        out = self.js.eval(f"JSON.stringify({expression})")
        return None if out is None else json.loads(out)  # undefined has no JSON

    # ---- connection notice -------------------------------------------------
    def notice(self, **info):
        base = {"reachable": True, "mixerConnected": True, "enabled": True, "ageSeconds": 2}
        return self.value(f"connectionNotice({json.dumps({**base, **info})})")

    def test_all_well_shows_nothing(self):
        self.assertIsNone(self.notice())
        self.assertIsNone(self.notice(ageSeconds=None))

    def test_unreachable_service_comes_first_and_offers_a_reload(self):
        notice = self.notice(reachable=False, mixerConnected=False, enabled=False)
        self.assertEqual(notice["level"], "bad")
        self.assertIn("Dienst nicht erreichbar", notice["text"])
        self.assertTrue(notice["reload"])

    def test_panic_and_disconnected_mixer_are_red(self):
        self.assertIn("Panic", self.notice(enabled=False)["text"])
        self.assertEqual(self.notice(enabled=False)["level"], "bad")
        self.assertIn("Mixer getrennt", self.notice(mixerConnected=False)["text"])
        self.assertEqual(self.notice(mixerConnected=False)["level"], "bad")

    def test_unknown_sending_state_is_not_called_panic(self):
        self.assertIsNone(self.notice(enabled=None))

    def test_old_console_data_is_amber_after_30_seconds(self):
        self.assertIsNone(self.notice(ageSeconds=30))
        notice = self.notice(ageSeconds=45.2)
        self.assertEqual(notice["level"], "warn")
        self.assertIn("45 s", notice["text"])

    def render(self, **info):
        base = {"reachable": True, "mixerConnected": True, "enabled": True, "ageSeconds": 2}
        self.js.eval(f"renderConnectionNotice({json.dumps({**base, **info})})")
        return self.value('{hidden: $("conn-banner").hidden, cls: $("conn-banner").className, '
                          'text: $("conn-banner").textContent, kids: $("conn-banner").children.length}')

    def test_one_lost_poll_shows_nothing_two_show_the_notice(self):
        self.assertTrue(self.render()["hidden"])
        self.assertTrue(self.render(reachable=False)["hidden"])
        shown = self.render(reachable=False)
        self.assertFalse(shown["hidden"])
        self.assertIn("conn-banner bad", shown["cls"])
        self.assertEqual(shown["kids"], 2)  # the text and "Seite neu laden"
        # the poll answers again: the notice goes
        self.assertTrue(self.render()["hidden"])

    def test_the_reload_key_reloads(self):
        self.render(reachable=False)
        self.render(reachable=False)
        self.js.eval('$("conn-banner").children[1].listeners.click()')
        self.assertTrue(self.value("RELOADED"))

    def test_an_unchanged_notice_is_not_redrawn(self):
        self.render(mixerConnected=False)
        self.js.eval('$("conn-banner").children[0].marker = 1')
        self.render(mixerConnected=False)
        self.assertEqual(self.value('$("conn-banner").children[0].marker'), 1)

    # ---- brightness ---------------------------------------------------------
    def test_brightness_is_per_device_and_unknown_values_mean_normal(self):
        self.assertEqual(self.value('dimLevelFrom("2")'), "2")
        self.assertEqual(self.value('dimLevelFrom("9")'), "0")
        self.assertEqual(self.value("dimLevelFrom(null)"), "0")
        self.js.eval('setDim("1")')
        self.assertEqual(self.value("document.documentElement.dataset.dim"), "1")
        self.assertEqual(self.value("STORE.mixer_ui_dim"), "1")
        self.js.eval('setDim("0")')
        self.assertIsNone(self.value("document.documentElement.dataset.dim"))

    # ---- ? key --------------------------------------------------------------
    def test_question_mark_opens_and_closes_the_help_outside_fields_only(self):
        keydown = lambda target, extra="": self.js.eval(  # noqa: E731
            f'LISTENERS.keydown({{ key: "?", target: {target}, preventDefault: function () {{}}{extra} }})')
        plain = '{ closest: function () { return null; } }'
        field = '{ closest: function (sel) { return /input/.test(sel) ? {} : null; } }'
        keydown(field)
        self.assertFalse(self.value('$("help-dialog").open'))
        keydown(plain)
        self.assertTrue(self.value('$("help-dialog").open'))
        keydown(plain)
        self.assertFalse(self.value('$("help-dialog").open'))
        keydown(plain, ", ctrlKey: true")
        self.assertFalse(self.value('$("help-dialog").open'))

    # ---- the shortcut list is the real one -----------------------------------
    def test_help_lists_exactly_the_presenter_keys(self):
        self.js.eval(js_function(SONGS_JS, "presenterKeyAction"))
        listed = {key for entry in self.value("HELP_KEYS") for key in entry["match"]}
        # every key the presenter handler knows is in the list ...
        handled = set(re.findall(r'key === "(.+?)"', js_function(SONGS_JS, "presenterKeyAction")))
        self.assertTrue(handled)
        self.assertLessEqual(handled, listed)
        # ... and every listed key but the two of the page itself does something there
        for key in listed - {"?", "Escape"}:
            self.assertIsNotNone(self.value(f"presenterKeyAction({json.dumps(key)})"), key)

    def test_help_draws_keys_colours_and_brightness(self):
        self.js.eval("renderHelp()")
        self.assertEqual(self.value('$("help-keys").children.length'), 2 * len(self.value("HELP_KEYS")))
        self.assertEqual(self.value('$("help-colors").children.length'), len(self.value("HELP_COLORS")))
        self.assertEqual(self.value('$("help-dim").children.length'), 3)
        self.assertEqual(self.value('$("help-dim").children[0].attrs["aria-checked"]'), "true")

    # ---- toasts -------------------------------------------------------------
    def toasts(self):
        return self.value('$("toasts").children.map(function (t) { return t.textContent; })')

    def test_a_toast_goes_after_its_lifetime_and_errors_last_longer(self):
        self.assertGreater(self.value("toastLifetime('x', false)"), self.value("toastLifetime('x', true)"))
        self.assertGreater(self.value("toastLifetime('x'.repeat(100), true)"), self.value("toastLifetime('x', true)"))
        self.js.eval('toast("Fertig")')
        self.assertEqual(self.toasts(), ["Fertig"])
        self.js.eval("TIMERS[TIMERS.length - 1].fn()")
        self.assertEqual(self.toasts(), [])

    def test_info_is_a_third_kind_between_ok_and_error(self):
        self.assertEqual([self.value(f"toastKind({a})") for a in ("true", "false", '"info"')], ["ok", "err", "info"])
        ok, info, err = (self.value(f"toastLifetime('x', {a})") for a in ("true", '"info"', "false"))
        self.assertLess(ok, info)
        self.assertLess(info, err)
        self.js.eval('toast("Kein Punkt davor", "info")')
        self.assertEqual(self.value('$("toasts").children[0].className'), "toast info")
        self.assertEqual(self.value('$("toasts").children[0].attrs.role'), "status")  # not an alert
        # the same text as an error is its own toast
        self.js.eval('toast("Kein Punkt davor", false)')
        self.assertEqual(self.value('$("toasts").children.length'), 2)

    def test_errors_are_alerts_and_confirmations_are_status(self):
        self.js.eval('toast("Gut", true); toast("Schlecht", false)')
        self.assertEqual(self.value('$("toasts").children.map(function (t) { return t.attrs.role; })'), ["status", "alert"])

    def test_a_tap_closes_a_toast(self):
        self.js.eval('toast("Weg damit")')
        self.js.eval('$("toasts").children[0].listeners.click()')
        self.assertEqual(self.toasts(), [])

    def test_the_same_message_counts_up_instead_of_piling_up(self):
        self.js.eval('toast("Beamer: nicht erreichbar", false); toast("Beamer: nicht erreichbar", false); toast("Beamer: nicht erreichbar", false)')
        self.assertEqual(self.value('$("toasts").children.length'), 1)
        self.assertEqual(self.value('$("toasts").children[0].children[1].textContent'), "×3")
        self.assertFalse(self.value('$("toasts").children[0].children[1].hidden'))
        # the timer was restarted: only the last one still runs
        self.assertEqual(sum(1 for t in self.value("TIMERS") if t["live"]), 1)

    def test_a_message_in_another_kind_is_its_own_toast(self):
        self.js.eval('toast("Beamer", true); toast("Beamer", false)')
        self.assertEqual(self.value('$("toasts").children.length'), 2)

    def test_at_most_four_toasts_the_oldest_leaves(self):
        self.js.eval("for (var i = 0; i < 7; i++) toast('Nr ' + i)")
        self.assertEqual(self.toasts(), ["Nr 3", "Nr 4", "Nr 5", "Nr 6"])
        # a removed toast's timer is stopped
        self.assertEqual(sum(1 for t in self.value("TIMERS") if t["live"]), 4)


class HintToastTests(unittest.TestCase):
    """Hints (nothing went wrong) must not look like errors."""

    def test_the_boundary_hints_are_info_toasts(self):
        program = (STATIC / "js" / "program.js").read_text(encoding="utf-8")
        songs = SONGS_JS
        self.assertIn('toast("Kein Punkt davor", "info")', program)
        self.assertIn('toast(data.hint, "info")', program)
        self.assertNotIn("toast(data.hint, false)", program)
        self.assertIn('"Kein weiterer Programmpunkt", "info")', songs)
        self.assertIn('"Kein Punkt davor", "info")', songs)
        self.assertIn('toast("Schon weiter: gerade geändert', program)
        self.assertNotRegex(program, r'toast\("Schon weiter[^\n]*, false\)')

    def test_info_has_its_own_neutral_look(self):
        self.assertIn(".toast.info::before", SHELL_CSS)
        self.assertNotIn("ff4b3a", SHELL_CSS.split(".toast.info::before")[1].split("}")[0])


class ProgramListRoomTests(unittest.TestCase):
    def test_strips_over_the_list_are_slim(self):
        self.assertRegex(SHELL_CSS, r"\.conn-banner:not\(:has\(button\)\) \{[^}]*min-height: 36px")
        self.assertRegex(SHELL_CSS, r"\.program-leftover-line \{[^}]*min-height: 44px")

    def test_upright_and_tall_the_list_keeps_about_four_rows(self):
        block = SHELL_CSS.split("@media (max-width: 1099px) and (min-height: 900px)")[1]
        self.assertRegex(block, r"\.program-table-wrap \{ min-height: 340px")
        self.assertIn("minmax(min-content, 46fr)", block)
        # never in the side-by-side layout (the page cannot scroll there) or on the stage
        self.assertIn("body:not(.stage-on)", block)


class ShellMarkupTests(unittest.TestCase):
    def test_the_page_has_what_shell_js_needs(self):
        for ident in ("help-btn", "help-dialog", "help-keys", "help-colors", "help-dim", "help-close", "conn-banner", "toasts"):
            self.assertIn(f'id="{ident}"', HTML, ident)
        self.assertIn('href="css/shell.css?v=__BUILD_ID__"', HTML)

    def test_shell_script_loads_after_core_and_before_the_polls(self):
        order = re.findall(r'<script src="js/([\w-]+)\.js', HTML)
        self.assertLess(order.index("core"), order.index("shell"))
        self.assertLess(order.index("shell"), order.index("app"))   # app.js calls its notice
        self.assertEqual(order[-1], "main")

    def test_the_m_of_the_header_is_a_tappable_key_with_a_name(self):
        match = re.search(r'<button id="help-btn"[^>]*>', HTML)
        self.assertIsNotNone(match)
        self.assertIn('class="brand-m"', match.group(0))
        self.assertIn("aria-label=", match.group(0))
        self.assertRegex(APP_CSS, r"\.brand-m \{[^}]*width: 44px; height: 44px")

    def test_toasts_sit_in_the_top_layer_and_can_be_tapped_away(self):
        self.assertIn('popover="manual"', HTML.split('id="toasts"')[1].split(">")[0])
        self.assertRegex(SHELL_CSS, r"\.toast \{[^}]*min-height: 44px")
        self.assertRegex(SHELL_CSS, r"\.toast-wrap\[popover\] \{[^}]*margin: 0")

    def test_the_colour_language_has_one_token_per_meaning(self):
        for token in ("--c-live", "--c-next", "--c-warn", "--c-bad", "--c-off"):
            self.assertRegex(SHELL_CSS, rf"{token}: #[0-9a-f]{{6}};")

    def test_brightness_covers_dialogs_too(self):
        self.assertIn('html[data-dim="1"] dialog[open]', SHELL_CSS)
        self.assertIn('html[data-dim="2"] dialog[open]', SHELL_CSS)
        self.assertIn("pointer-events: none", SHELL_CSS.split("html[data-dim] body::after")[1].split("}")[0])


def luminance(hex_color: str) -> float:
    channels = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels]
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    hi, lo = sorted((luminance(a), luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


class ReadableInTheDarkTests(unittest.TestCase):
    """The small grey texts (labels, hints, LCD notes) must stay readable on the
    surfaces they sit on: WCAG AA (4.5 : 1) for text this small."""

    def token(self, name):
        return re.search(rf"--{name}: (#[0-9a-f]{{6}});", APP_CSS).group(1)

    def test_grey_texts_on_their_surfaces(self):
        surfaces = {"panel": "#1f2228", "panel-bottom": "#1a1d22", "page": "#121418"}
        for name in ("label", "muted", "title"):
            for surface, color in surfaces.items():
                self.assertGreaterEqual(contrast(self.token(name), color), 4.5, f"--{name} on {surface}")

    def test_lcd_texts_on_the_lcd(self):
        for name in ("lcd-dim", "lcd-text"):
            self.assertGreaterEqual(contrast(self.token(name), "#0e1a1f"), 4.5, f"--{name}")

    def test_no_loose_dark_greys_left_for_labels(self):
        # the old label grey (4.3 : 1) is gone from the rules; the token carries it
        self.assertNotIn("#7d8594", APP_CSS)
        self.assertNotIn("#7d8594", (STATIC / "css" / "song-dock.css").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
