"""Setup editors: field errors before sending, German service messages, undo of
deletes, web addresses without https://, duplicate names, the song library
folder said up front (js/dialogs.js, program.js, desktop.js, songs.js, cameras.js).

The pure helpers run in quickjs (skipped where quickjs is missing, an error in CI
with REQUIRE_TK=1); the wiring is checked from the sources.

Run from mixer_mute_service:  python -m tests.test_editor_ux
"""

import json
import os
import re
import unittest
from pathlib import Path

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":
        raise
    quickjs = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
JS = STATIC / "js"
HTML = (STATIC / "index.html").read_text(encoding="utf-8")
CSS = (STATIC / "css" / "app.css").read_text(encoding="utf-8")
SRC = {name: (JS / f"{name}.js").read_text(encoding="utf-8")
       for name in ("dialogs", "program", "desktop", "songs", "cameras", "bible", "templates", "controls", "core")}


def function_body(source: str, name: str) -> str:
    return re.search(rf"(?:async )?function {name}\(.*?\n\}}\n", source, re.S).group(0)


def const_block(source: str, name: str) -> str:
    return re.search(rf"const {name} = \[.*?\n\];\n", source, re.S).group(0)


@unittest.skipIf(quickjs is None, "quickjs not installed")
class HelperTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = quickjs.Context()
        cls.js.eval("""
            let DESKTOP_PROFILES = [], PROGRAM_ITEMS = [], SONG_LIST = [];
            const isViaAction = () => false, parseViaAction = () => ({}), STEP_PSEUDO = { "@song": 1, "@bible": 1 };
            const isFileAction = () => false, STEP_SONG = "@song";
            const YOUTUBE_URL_RE = /^https:\\/\\/(?:www\\.)?(?:youtube\\.com|youtu\\.be)\\//;
        """)
        cls.js.eval(const_block(SRC["dialogs"], "REASON_TEXTS"))
        for name in ("reasonText", "failText"):
            cls.js.eval(function_body(SRC["dialogs"], name))
        cls.js.eval(function_body(SRC["desktop"], "normalizeWebAddress"))
        cls.js.eval(function_body(SRC["desktop"], "profileWithName"))
        cls.js.eval(function_body(SRC["program"], "programDataProblem"))
        cls.js.eval(function_body(SRC["program"], "programRestoreBody"))
        cls.js.eval(function_body(SRC["program"], "stepProfileId"))
        cls.js.eval(function_body(SRC["cameras"], "programRowsUsingProfile"))
        cls.js.eval(function_body(SRC["cameras"], "profileRestoreBody"))
        cls.js.eval(function_body(SRC["songs"], "songWithTitle"))
        cls.js.eval(function_body(SRC["program"], "programPersonNames"))
        cls.js.eval(function_body(SRC["controls"], "companionButtonProblem"))
        cls.js.eval(function_body(SRC["dialogs"], "fieldUnderKeyboard"))
        cls.js.eval(function_body(SRC["program"], "programDraftTyped"))

    def call(self, expression: str):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def test_reasons_in_german(self):
        cases = {
            "title must contain 1 to 120 characters": "Bitte einen Titel eingeben (höchstens 120 Zeichen).",
            "time must use HH:MM": "Uhrzeit bitte als HH:MM eingeben, z. B. 10:30.",
            "template name must contain 1 to 60 characters": "Bitte einen Namen für die Vorlage eingeben (höchstens 60 Zeichen).",
            "no song library folder configured": None,
            "a song file with this name already exists in the library": "Ein Lied mit diesem Titel gibt es schon in der Bibliothek. Bitte den Titel ändern.",
            "HTTP 500": "Der Dienst meldet einen Fehler (HTTP 500). Bitte noch einmal versuchen.",
            "display agent unavailable": "Der Anzeige-PC antwortet nicht. Läuft der Display-Dienst?",
        }
        for reason, german in cases.items():
            with self.subTest(reason=reason):
                text = self.call(f"reasonText({json.dumps(reason)})")
                self.assertNotEqual(text, reason)
                if german:
                    self.assertEqual(text, german)
                else:
                    self.assertIn("Liederbibliothek", text)
                    self.assertIn("Einstellungen", text)

    def test_unknown_reasons_stay_as_they_are(self):
        self.assertEqual(self.call('reasonText("Fader 5: unsicher")'), "Fader 5: unsicher")
        self.assertEqual(self.call("reasonText('')"), "Unbekannter Fehler.")

    def test_fail_text_of_an_answer(self):
        self.assertEqual(self.call('failText({status: 400, data: {reason: "time must use HH:MM"}})'),
                         "Uhrzeit bitte als HH:MM eingeben, z. B. 10:30.")
        self.assertEqual(self.call("failText({status: 502, data: {}})"),
                         "Der Dienst meldet einen Fehler (HTTP 502). Bitte noch einmal versuchen.")

    def test_web_address_gets_its_scheme(self):
        fixed = {
            "www.gemeinde.de": "https://www.gemeinde.de",
            "www.gemeinde.de/programm?x=1": "https://www.gemeinde.de/programm?x=1",
            "example.org/gemeinde": "https://example.org/gemeinde",
            "youtu.be/abc123": "https://youtu.be/abc123",
            "  www.a.de  ": "https://www.a.de",
        }
        for text, result in fixed.items():
            with self.subTest(text=text):
                self.assertEqual(self.call(f"normalizeWebAddress({json.dumps(text)})"), result)

    def test_paths_and_files_stay(self):
        for text in ("I:\\Bilder\\QR.png", "C:/Videos/x.mp4", "\\\\server\\share\\a.png", "Intro.mp4", "Bilder/x.png",
                     "https://example.org", "http://a.b/c", "Ansage_*.mp3", "mein Bild.png", "clock:", ""):
            with self.subTest(text=text):
                self.assertEqual(self.call(f"normalizeWebAddress({json.dumps(text)})"), text.strip())

    def test_same_button_name(self):
        self.js.eval('DESKTOP_PROFILES = [{id: "a", title: "Begrüßungsbild"}, {id: "b", title: "QR  Code"}];')
        self.assertEqual(self.call('profileWithName("  begrüßungsbild ", null).id'), "a")
        self.assertEqual(self.call('profileWithName("qr code", null).id'), "b")
        self.assertIsNone(self.call('profileWithName("Begrüßungsbild", "a") || null'))  # editing itself
        self.assertIsNone(self.call('profileWithName("Neu", null) || null'))

    def test_program_problems(self):
        ok = {"time": "10:30", "title": "Predigt"}
        self.assertIsNone(self.call(f"programDataProblem({json.dumps(ok)}) || null"))
        self.assertEqual(self.call('programDataProblem({time: "10:30", title: ""}).field'), "title")
        self.assertEqual(self.call('programDataProblem({time: "25:00", title: "x"}).field'), "time")
        self.assertEqual(self.call('programDataProblem({time: "", title: "x"}).field'), "time")
        self.assertEqual(self.call('programDataProblem({time: "9:5", title: "x"}).field'), "time")
        self.assertEqual(self.call(f'programDataProblem({{time: "10:30", title: "{"x" * 121}"}}).field'), "title")
        self.assertIsNone(self.call(f'programDataProblem({{time: "23:59", title: "{"x" * 120}"}}) || null'))

    def test_restore_bodies(self):
        item = {"id": "i", "time": "10:00", "title": "A", "hidden": True, "last_played_at": 5, "last_delay_seconds": 2,
                "desktop": ["qr"], "group": "Band"}
        body = self.call(f"programRestoreBody({json.dumps(item)})")
        self.assertEqual(body, {"time": "10:00", "title": "A", "desktop": ["qr"], "group": "Band"})
        profile = {"id": "qr", "title": "QR", "type": "path", "kind": "image", "path": "I:\\a.png", "args": [],
                   "target_ip": "192.168.188.11", "fullscreen": True, "monitor": 2, "monitors": [], "position": "center",
                   "fade": False, "fade_seconds": 5, "mixer_channels": [], "resolved_path": "I:\\a.png"}
        body = self.call(f"profileRestoreBody({json.dumps(profile)})")
        self.assertEqual(body["id"], "qr")
        self.assertEqual(body["path"], "I:\\a.png")
        self.assertNotIn("resolved_path", body)
        clock = {**profile, "type": "clock"}
        self.assertNotIn("path", self.call(f"profileRestoreBody({json.dumps(clock)})"))

    def test_rows_using_a_button(self):
        self.js.eval('PROGRAM_ITEMS = [{desktop: ["qr", "@song"]}, {desktop: ["qr"]}, {desktop: ["other"]}, {}];')
        self.assertEqual(self.call('programRowsUsingProfile("qr")'), 2)
        self.assertEqual(self.call('programRowsUsingProfile("none")'), 0)

    def test_song_title_exists(self):
        self.js.eval('SONG_LIST = [{id: "a.foil", title: "Großer  Gott"}, {id: "b.foil", title: "Komm"}];')
        self.assertEqual(self.call('songWithTitle(" großer gott ").id'), "a.foil")
        self.assertIsNone(self.call('songWithTitle("") || null'))
        self.assertIsNone(self.call('songWithTitle("Neu") || null'))


    def test_companion_key_problems(self):
        full = {"label": "Mikro an", "category_id": "c1"}
        self.assertIsNone(self.call(f'companionButtonProblem({json.dumps(full)}, "channel", "3") || null'))
        self.assertEqual(self.call('companionButtonProblem({label: "", category_id: "c"}, "group", "Band").field'), "companion-button-name")
        self.assertEqual(self.call('companionButtonProblem({label: "x", category_id: ""}, "group", "Band").field'), "companion-button-category")
        problem = self.call('companionButtonProblem({label: "x", category_id: "c"}, "channel", "")')
        self.assertEqual((problem["field"], problem["message"]), ("companion-button-target", "Bitte einen Kanal wählen."))
        self.assertIn("Mute Gruppe", self.call('companionButtonProblem({label: "x", category_id: "c"}, "group", "").message'))

    def test_field_under_the_keyboard(self):
        keyboard = {"offsetTop": 0, "height": 500}  # 500 px of 1032 left above the keyboard
        for rect, hidden in (({"top": 100, "bottom": 140}, False), ({"top": 480, "bottom": 520}, True),
                             ({"top": 700, "bottom": 740}, True), ({"top": 440, "bottom": 485}, False),
                             ({"top": -30, "bottom": 10}, True)):
            with self.subTest(rect=rect):
                self.assertEqual(self.call(f"fieldUnderKeyboard({json.dumps(rect)}, {json.dumps(keyboard)})"), hidden)
        self.assertFalse(self.call("fieldUnderKeyboard({top: 900, bottom: 940}, null)"))
        panned = {"offsetTop": 200, "height": 500}  # the page was panned down
        self.assertFalse(self.call(f"fieldUnderKeyboard({{top: 300, bottom: 340}}, {json.dumps(panned)})"))
        self.assertTrue(self.call(f"fieldUnderKeyboard({{top: 120, bottom: 160}}, {json.dumps(panned)})"))

    def test_draft_with_content_is_not_thrown_away_silently(self):
        for data, typed in (({"title": "", "person": "", "desktop": ["@song"]}, False),
                            ({"title": "Predigt", "desktop": ["@song"]}, True),
                            ({"title": "", "person": "Anna", "desktop": []}, True),
                            ({"title": "", "bible": "Joh 3,16", "desktop": []}, True),
                            ({"title": "", "desktop": ["qr"]}, True),
                            ({"title": "", "song": "a.foil", "desktop": ["@song"]}, True)):
            with self.subTest(data=data):
                self.assertEqual(self.call(f"programDraftTyped({json.dumps(data)})"), typed)

    def test_person_names_once_each(self):
        items = [{"person": "Anna"}, {"person": "anna"}, {"person": "Ben, Clara"}, {"person": "Dora und Emil"},
                 {"person": ""}, {}, {"person": "Zoe / Alex"}]
        names = self.call(f"programPersonNames({json.dumps(items)})")
        self.assertEqual(names, ["Alex", "Anna", "Ben", "Clara", "Dora", "Emil", "Zoe"])


class WiringTest(unittest.TestCase):
    def test_program_rows_are_checked_before_sending(self):
        create = function_body(SRC["program"], "createProgramItem")
        self.assertLess(create.index("checkProgramRow(row, data)"), create.index('api("POST", "/program/items"'))
        save = function_body(SRC["program"], "saveProgramItem")
        self.assertLess(save.index("checkProgramRow(row, data)"), save.index('api("PUT"'))
        # a refused entry does not reload the row: the typed text stays
        self.assertIn("return false;", save[save.index("checkProgramRow"):save.index('api("PUT"')])

    def test_delete_can_be_undone(self):
        self.assertIn('toastAction(`Programmpunkt „${item.title}“ gelöscht`, "Rückgängig"', SRC["program"])
        self.assertIn('toastAction(`Action Button „${profile.title}“ gelöscht`, "Rückgängig"', SRC["cameras"])
        self.assertIn("programRowsUsingProfile(profileId)", function_body(SRC["cameras"], "deleteDesktopProfile"))

    def test_action_toast_is_a_big_key(self):
        self.assertRegex(CSS, r"\.toast\.toast-action button \{[^}]*min-height: 44px; min-width: 44px")
        self.assertIn("function toastAction(", SRC["dialogs"])

    def test_dialogs_use_german_texts(self):
        for name in ("program", "desktop", "templates", "songs"):
            with self.subTest(name=name):
                self.assertNotRegex(SRC[name], r"(\w+)\.data\.reason \|\| `HTTP \$\{\1\.status\}`")
        self.assertIn("reasonText(", SRC["bible"])

    def test_new_song_says_the_missing_folder_up_front(self):
        for element in ('id="ns-setup"', 'id="ns-open-settings"', 'id="ns-title-hint"'):
            self.assertIn(element, HTML)
        self.assertIn("syncNewSongSetup();", function_body(SRC["songs"], "openNewSongDialog"))
        sync = function_body(SRC["songs"], "syncNewSongSetup")
        self.assertIn("SONG_SETTINGS.library_path", sync)
        self.assertIn('$("ns-save").disabled = missing;', sync)

    def test_song_search_offers_a_new_song(self):
        songs = SRC["songs"]
        body = function_body(songs, "openSongSearch")
        self.assertIn("openNewSongDialog(query, onPick)", body)
        self.assertIn("Nichts gefunden für", body)
        self.assertIn("options.allowCreate !== false", body)
        # the live picker never creates: a new song must not go on the screen unasked
        self.assertIn("{ allowCreate: false }", songs[songs.index('$("song-choose-btn")'):][:400])
        create = function_body(songs, "openNewSongDialog")
        self.assertIn("prefillTitle", create)
        self.assertIn("NEW_SONG.onCreated", songs)

    def test_empty_program_has_nothing_to_export(self):
        program = SRC["program"]
        self.assertIn("PROGRAM_ITEMS.length", function_body(program, "programEmptyForExport"))
        for button in ("program-export-btn", "program-mic-sheet-btn"):
            at = program.index(f'$("{button}").addEventListener("click", () => {{')
            self.assertIn("if (programEmptyForExport()) return;", program[at:at + 120], button)

    def test_shortcut_dialog_marks_the_name_field(self):
        self.assertIn("setFieldError(row.querySelector('[data-program-field=\"title\"]')", function_body(SRC["program"], "saveShortcut"))

    def test_new_row_keys(self):
        program = SRC["program"]
        self.assertIn("return cancelProgramDraft(button);", program)
        self.assertIn("confirmDelete(button, \"Neuen Programmpunkt verwerfen?", function_body(program, "cancelProgramDraft"))
        # Return in a field saves; the Bibelverse box (a textarea) is not an input and keeps its line break
        self.assertIn("tr.program-draft-row input[data-program-field]", program)
        self.assertIn("createProgramItem(event.target.closest(\"tr\"));", program)

    def test_toasts_appear_above_modal_dialogs(self):
        self.assertIn("placeToasts();", function_body(SRC["core"], "toast"))
        body = function_body(SRC["dialogs"], "placeToasts")
        self.assertIn(":modal", body)
        self.assertIn('window.addEventListener("close", placeToasts, true);', SRC["dialogs"])

    def test_steuerung_dialogs_check_before_sending(self):
        save = function_body(SRC["controls"], "saveCompanionButton")
        self.assertLess(save.index("companionButtonProblem("), save.index('api("POST", "/companion/buttons"'))
        category = function_body(SRC["controls"], "saveCompanionCategory")
        self.assertLess(category.index("setFieldError("), category.index('api("POST"'))

    def test_bible_translation_removal_uses_the_shared_popup(self):
        body = function_body(SRC["bible"], "deleteBibleTranslation")
        self.assertIn("confirmDelete(anchor", body)
        self.assertNotIn("window.confirm", SRC["bible"])

    def test_person_field_suggests_names(self):
        self.assertIn('<datalist id="program-persons">', HTML)
        self.assertIn('input.setAttribute("list", "program-persons")', function_body(SRC["program"], "programInput"))
        self.assertIn("renderProgramPersonNames();", function_body(SRC["program"], "renderProgramItems"))

    def test_id_field_only_when_editing(self):
        self.assertIn('id="pf-id-field"', HTML)
        self.assertIn('$("pf-id-field").hidden = !existing;', function_body(SRC["desktop"], "openProfileDialog"))
        self.assertIn("profileWithName(title,", function_body(SRC["desktop"], "readProfileForm"))


class RestoreRoundTripTest(unittest.TestCase):
    """The service takes a whole row back as a new one (what "Rückgängig" sends)."""

    def test_full_item_posts_back(self):
        from tests.helpers import app_client

        with app_client() as (client, _folder):
            made = client.post("/program/items", json={"time": "10:05", "title": "Lobpreis", "person": "Band"}).json()
            item = made["item"]
            self.assertTrue(client.delete(f"/program/items/{item['id']}").json()["ok"])
            body = {k: v for k, v in item.items() if k not in ("id", "last_delay_seconds", "last_played_at", "hidden")}
            back = client.post("/program/items", json=body).json()
            self.assertTrue(back["ok"], back)
            self.assertEqual(back["item"]["title"], "Lobpreis")
            self.assertEqual(back["item"]["person"], "Band")
            self.assertNotEqual(back["item"]["id"], item["id"])


if __name__ == "__main__":
    unittest.main()
