"""The song-slot choice of a program template ("Liedplatz" in the template
dialog's "Speichern" tab) is stored with the template and shown again when
the template is saved anew; the title guess only where nothing is stored.

- service (app/program_templates.py): a saved template keeps the program row
  each of its rows was saved from (row_ids, also after a restart);
  GET /program/templates/{id}/slots matches the current program rows to the
  template rows by that row, else by title, else by place (stored_slots);
- page (js/templates.js templateSlotChecked): a switch set by hand in the
  dialog wins, then the stored choice, then the guess.

No device is reached: the app runs on the safe test config (tests/helpers.py).
"""

import asyncio
import json
import os
import unittest
from pathlib import Path

from app.program_templates import ProgramTemplateStore, stored_slots
from tests.helpers import app_client

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

TEMPLATES_JS = Path(__file__).resolve().parent.parent / "app" / "static" / "js" / "templates.js"


def trow(title, slot=False):
    return {"time": "10:00", "title": title, "song_slot": slot}


def item(row_id, title, **extra):
    return {"id": row_id, "time": "10:00", "title": title, **extra}


class StoredSlotsTests(unittest.TestCase):
    ROWS = [trow("Begrüßung"), trow("Lied 1", True), trow("Gebet"), trow("Kinderansprache", True), trow("Predigt")]
    IDS = ["a", "b", "c", "d", "e"]

    def test_by_the_row_it_was_saved_from_even_renamed(self):
        items = [item("a", "Begrüßung"), item("b", "Lied 1: Großer Gott"), item("c", "Gebet + Stille"),
                 item("d", "Kinder"), item("e", "Predigt")]
        self.assertEqual(stored_slots(self.ROWS, self.IDS, items),
                         {"a": False, "b": True, "c": False, "d": True, "e": False},
                         "a slot titled 'Kinderansprache' stays one; 'Gebet' renamed stays off")

    def test_by_title_when_the_rows_are_new(self):
        items = [item("x1", "Begrüßung"), item("x2", "Lied 1"), item("x3", "Gebet"),
                 item("x4", "Kinderansprache"), item("x5", "Predigt"), item("x6", "Segen")]
        self.assertEqual(stored_slots(self.ROWS, self.IDS, items),
                         {"x1": False, "x2": True, "x3": False, "x4": True, "x5": False},
                         "a new row (Segen) has no stored choice: the page guesses")

    def test_by_place_when_a_new_row_was_renamed(self):
        items = [item("x1", "Begrüßung"), item("x2", "Lied 1"), item("x3", "Gebet"),
                 item("x4", "Für die Kinder"), item("x5", "Predigt")]
        self.assertEqual(stored_slots(self.ROWS, self.IDS, items)["x4"], True,
                         "between Gebet and Predigt, one row in each: the same place")

    def test_a_template_from_before_has_no_row_ids(self):
        items = [item("a", "Begrüßung"), item("b", "Lied 1"), item("c", "Gebet"),
                 item("d", "Kinderansprache"), item("e", "Predigt")]
        self.assertEqual(stored_slots(self.ROWS, None, items),
                         {"a": False, "b": True, "c": False, "d": True, "e": False})

    def test_a_lied_title_switched_off_stays_off(self):
        rows = [trow("Liedtexte prüfen"), trow("Lied 1", True)]
        items = [item("p", "Liedtexte prüfen"), item("q", "Lied 1")]
        self.assertEqual(stored_slots(rows, ["p", "q"], items), {"p": False, "q": True})


class ApiTests(unittest.TestCase):
    def make_program(self, client, titles):
        ids = []
        for title in titles:
            answer = client.post("/program/items", json={"time": "10:00", "title": title, "person": "", "group": ""})
            self.assertEqual(answer.status_code, 200, answer.text)
            ids.append(answer.json()["item"]["id"])
        return ids

    def test_the_choice_is_stored_restored_and_survives_a_restart(self):
        with app_client() as (client, folder):
            ids = self.make_program(client, ["Begrüßung", "Liedtexte prüfen", "Eingang", "Kinderansprache", "Predigt"])
            # By hand: "Eingang" and "Kinderansprache" are the slots, "Liedtexte prüfen" is not.
            saved = client.post("/program/templates",
                                json={"name": "Sonntag", "slots": [ids[2], ids[3]]}).json()
            self.assertTrue(saved["ok"], saved)
            template_id = saved["template"]["id"]
            slots = client.get(f"/program/templates/{template_id}/slots").json()["slots"]
            self.assertEqual(slots, {ids[0]: False, ids[1]: False, ids[2]: True, ids[3]: True, ids[4]: False})

            # A row renamed since (as applying names the slots "Lied 1" ...) keeps its choice.
            client.put(f"/program/items/{ids[3]}", json={"time": "10:00", "title": "Kinder", "person": "", "group": ""})
            slots = client.get(f"/program/templates/{template_id}/slots").json()["slots"]
            self.assertIs(slots[ids[3]], True)

            # Replaced with another choice: that one counts from now on.
            again = client.post("/program/templates",
                                json={"name": "Sonntag", "slots": [ids[2]], "replace": True}).json()
            self.assertTrue(again["ok"], again)
            slots = client.get(f"/program/templates/{template_id}/slots").json()["slots"]
            self.assertEqual([slots[i] for i in ids], [False, False, True, False, False])

            # A restart: read from the file again.
            stored = json.loads((folder / "program_templates.json").read_text(encoding="utf-8"))
            self.assertEqual(stored[0]["row_ids"], ids)
            store = ProgramTemplateStore(folder / "program_templates.json", {})
            template = asyncio.run(store.get(template_id))
            self.assertEqual(template["row_ids"], ids)

    def test_unknown_template(self):
        with app_client() as (client, _folder):
            self.assertEqual(client.get("/program/templates/nope/slots").status_code, 404)

    def test_bad_row_ids_in_the_file_are_dropped(self):
        with app_client() as (_client, folder):
            path = folder / "bad_templates.json"
            path.write_text(json.dumps([{"id": "t", "name": "Alt", "rows": [{**trow("Lied 1", True), "person": "",
                                                                 "playback_description": "", "translation_description": "",
                                                                 "lyrics_description": ""}],
                                         "row_ids": ["a", "b"]}]), encoding="utf-8")
            template = asyncio.run(ProgramTemplateStore(path, {}).get("t"))
            self.assertNotIn("row_ids", template, "not one id per row: matched by title instead")


@unittest.skipIf(quickjs is None, "needs quickjs")
class PageTests(unittest.TestCase):
    def context(self):
        source = TEMPLATES_JS.read_text(encoding="utf-8")
        ctx = quickjs.Context()
        start = source.index("const SLOT_TITLE_RE")
        end = source.index("// The template the \"Speichern\" tab would replace")
        ctx.eval(source[start:end])
        return ctx

    def test_by_hand_then_stored_then_guessed(self):
        ctx = self.context()
        ctx.eval("""
        var edits = new Map([['h', false]]);
        var stored = {s: false, t: true};
        function c(item) { return templateSlotChecked(item, edits, stored); }
        """)
        self.assertFalse(ctx.eval("c({id: 'h', title: 'Lied 3'})"), "switched off by hand")
        self.assertFalse(ctx.eval("c({id: 's', title: 'Lobpreis'})"), "stored off beats the title")
        self.assertTrue(ctx.eval("c({id: 't', title: 'Kinderansprache'})"), "stored on beats the title")
        self.assertTrue(ctx.eval("c({id: 'n', title: 'Schlusslied'})"), "nothing stored: the guess")
        self.assertFalse(ctx.eval("c({id: 'm', title: 'Predigt'})"))
        self.assertTrue(ctx.eval("templateSlotChecked({id: 'n', title: 'x', song: 'a.foil'}, null, null)"))

    def test_the_dialog_keeps_switches_and_asks_the_service(self):
        source = TEMPLATES_JS.read_text(encoding="utf-8")
        rows = source.split("function renderTemplateRows()", 1)[1].split("\n}\n", 1)[0]
        self.assertIn("templateSlotChecked(item, TEMPLATES.slotEdits", rows)
        self.assertIn("TEMPLATES.slotEdits.set(item.id, input.checked)", rows)
        self.assertNotIn("SLOT_TITLE_RE.test", rows, "the guess only through templateSlotChecked")
        self.assertIn("/slots`", source)


if __name__ == "__main__":
    unittest.main()
