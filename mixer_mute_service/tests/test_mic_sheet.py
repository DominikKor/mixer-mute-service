"""The Programm as a PDF for the microphone helpers (app/mic_sheet.py,
"PDF für Mikrohelfer" in the Programm menu).

Verifies: which rows are listed (no "Ankündigung" without a "+", no hidden rows) and which
channels count as microphones (no buses / FX, no always-on channels, no
playback channels of audio Desktop keys, no PC/USB/AUX/monitor inputs); the
NEU / AUS changes against the row before (announcements still count, a row
without a group keeps the mutes); song numbers; that a normal service fits
on one page with a readable size and a very long one goes on over a second
page instead of shrinking further; the endpoint (a valid PDF, nothing sent
to the mixer) and the menu key.

Run from mixer_mute_service:  python -m tests.test_mic_sheet
"""

import io
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest.mock import patch

from pypdf import PdfReader

from app.config import DEFAULT_CHANNEL_NAMES
from app.mic_sheet import (MIN_SIZE, SIZES, is_announcement, mic_channels, not_mic_name, render, service_date,
                           sheet_rows, text_width, wrap)
from tests.helpers import app_client

LABELS = dict(DEFAULT_CHANNEL_NAMES)  # 1 Pult ... 13 AUX, 14 PC2, 15 PC1, 16 USB
GROUPS = {
    "Predigt": [1, 6, 17],           # 17: a bus (Echo)
    "Lied": [9, 10, 11, 12, 15],     # 15: PC1
    "Gebet": [2],
    "Info": [1, 2],
}
SONGS = {
    "grosser-gott.foil": {"title": "Großer Gott, wir loben dich",
                          "books": [{"name": "Glauben Hoffen Singen", "number": 440}]},
    "lobe.foil": {"title": "Lobe den Herren", "books": [{"name": "GHS", "number": 12}]},
}


def row(time, title, group="", person="", **extra):
    return {"time": time, "title": title, "group": group, "person": person, **extra}


def pdf_text(data: bytes) -> str:
    """The text of all pages, spaces as one (no-break spaces too)."""
    text = "\n".join(page.extract_text() for page in PdfReader(io.BytesIO(data)).pages)
    return "\n".join(" ".join(line.replace("\u00a0", " ").split()) for line in text.splitlines())


class ChannelFilterTest(unittest.TestCase):
    def test_announcement_titles(self):
        for title in ("Ankündigungen", "ankündigung", "Kurze ANKÜNDIGUNG", "Ankuendigungen",
                      "Anku\u0308ndigung"):  # the ü decomposed, as some keyboards send it
            self.assertTrue(is_announcement(title), title)
        for title in ("Begrüßung", "Predigt", "Bekanntmachungen", "", "Ankündigungen + Gebet",
                      "Gebet+Ankündigung", "ANKÜNDIGUNGEN + Kinderlied"):
            self.assertFalse(is_announcement(title), title)

    def test_names_that_are_no_microphones(self):
        for name in ("PC1", "PC 2", "USB", "AUX", "Ear Monitor", "Echo 1", "FX Return", "Laptop", "Zuspieler"):
            self.assertTrue(not_mic_name(name), name)
        for name in ("Pult", "Gebet", "Headset 1", "Gruen", "Klavier", "Geige", "Raum hinten", "Instrument", ""):
            self.assertFalse(not_mic_name(name), name)

    def test_mic_channels(self):
        mics = mic_channels(16, LABELS, always_on={4}, playback={12})
        # Inputs only (no 17+), without the always-on 4, the playback 12 and
        # 5 Ear Monitor, 13 AUX, 14 PC2, 15 PC1, 16 USB.
        self.assertEqual(mics, {1, 2, 3, 6, 7, 8, 9, 10, 11})

    def test_rows_show_only_microphones(self):
        mics = mic_channels(16, LABELS, always_on={2}, playback=set())
        rows = sheet_rows([row("10:00", "Predigt", "Predigt"), row("10:30", "Lied", "Lied"),
                           row("10:40", "Gebet", "Gebet")], GROUPS, mics)
        self.assertEqual(rows[0].channels, [1, 6])           # no Echo bus 17
        self.assertEqual(rows[1].channels, [9, 10, 11, 12])  # no PC1
        self.assertEqual(rows[2].channels, [])               # 2 is always on


class RowsAndChangesTest(unittest.TestCase):
    def setUp(self):
        self.mics = mic_channels(16, LABELS, always_on=set(), playback=set())

    def test_announcements_and_hidden_rows_are_left_out(self):
        rows = sheet_rows([row("09:30", "Begrüßung", "Predigt"), row("09:35", "Ankündigungen", "Info"),
                           row("09:40", "Versteckt", "Gebet", hidden=True), row("09:45", "Lesung", "Predigt"),
                           row("09:50", "Ankündigungen + Gebet", "Gebet")],
                          GROUPS, self.mics)
        self.assertEqual([r.title for r in rows], ["Begrüßung", "Lesung", "Ankündigungen + Gebet"])
        self.assertEqual((rows[2].new, rows[2].off), ([2], [1, 6]), "a row with + gets its changes")

    def test_first_row_is_all_new_then_changes(self):
        rows = sheet_rows([row("09:30", "Begrüßung", "Predigt", "Anna"), row("09:35", "Gebet", "Gebet"),
                           row("09:40", "Predigt", "Predigt")], GROUPS, self.mics)
        self.assertEqual((rows[0].new, rows[0].off), ([1, 6], []))
        self.assertEqual((rows[1].new, rows[1].off), ([2], [1, 6]))
        self.assertEqual((rows[2].new, rows[2].off), ([1, 6], [2]))
        self.assertEqual(rows[0].person, "Anna")

    def test_announcement_in_between_still_counts(self):
        # The announcement opens 1 and 2; the next row has no group, so 1 and 2 stay open.
        rows = sheet_rows([row("09:30", "Gebet", "Gebet"), row("09:35", "Ankündigungen", "Info"),
                           row("09:40", "Missionsbericht", "")], GROUPS, self.mics)
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1].group_state, "keep")
        self.assertEqual(rows[1].group, "Info")
        self.assertEqual(rows[1].channels, [1, 2])
        self.assertEqual((rows[1].new, rows[1].off), ([1], []))

    def test_no_group_keeps_and_nothing_changes(self):
        rows = sheet_rows([row("09:30", "Predigt", "Predigt"), row("09:35", "Video", "")], GROUPS, self.mics)
        self.assertEqual(rows[1].group_state, "keep")
        self.assertEqual((rows[1].new, rows[1].off), ([], []))

    def test_rows_before_any_group(self):
        rows = sheet_rows([row("09:00", "Vorspiel", ""), row("09:30", "Predigt", "Predigt")], GROUPS, self.mics)
        self.assertEqual((rows[0].group_state, rows[0].channels, rows[0].new), ("none", None, None))
        self.assertEqual(rows[1].new, [1, 6])

    def test_missing_group_is_unknown(self):
        rows = sheet_rows([row("09:30", "Predigt", "Predigt"), row("09:35", "Weg", "Gelöscht"),
                           row("09:40", "Gebet", "Gebet")], GROUPS, self.mics)
        self.assertEqual((rows[1].group_state, rows[1].channels, rows[1].new), ("missing", None, None))
        self.assertEqual((rows[2].new, rows[2].off), ([2], []), "after an unknown state all is new")

    def test_without_exclusive_unmute_others_stay_open(self):
        rows = sheet_rows([row("09:30", "Predigt", "Predigt"), row("09:35", "Gebet", "Gebet")], GROUPS,
                          self.mics, exclusive=False)
        self.assertEqual(rows[1].channels, [1, 2, 6])
        self.assertEqual((rows[1].new, rows[1].off), ([2], []))

    def test_song_numbers(self):
        rows = sheet_rows([row("09:30", "Großer Gott, wir loben dich", "Lied", song="grosser-gott.foil"),
                           row("09:40", "Eingangslied", "Lied", song="lobe.foil"),
                           row("09:50", "Unbekannt", "Lied", song="fehlt.foil")], GROUPS, self.mics, songs=SONGS)
        self.assertEqual((rows[0].song, rows[0].song_in_title), ("GHS 440", True))
        self.assertEqual((rows[1].song, rows[1].song_in_title), ("GHS 12", False))
        self.assertEqual(rows[2].song, "")
        text = pdf_text(render(rows, LABELS, date(2026, 12, 12), datetime(2026, 12, 9, 17, 0))[0]).replace("\n", " ")
        self.assertIn("GHS 440 · Großer Gott, wir loben dich", text)
        self.assertIn("Eingangslied · GHS 12", text)

    def test_pdf_shows_the_rows(self):
        rows = sheet_rows([row("09:30", "Begrüßung", "Predigt", "Anna Beispiel"), row("09:35", "Gebet", "Gebet")],
                          GROUPS, self.mics)
        text = pdf_text(render(rows, LABELS, date(2026, 12, 12), datetime(2026, 12, 9, 17, 5))[0])
        for part in ("Programm · Mikrofone", "Sabbat, 12.12.2026", "09:30", "Begrüßung", "Anna Beispiel",
                     "Predigt", "6 Headset 1", "NEU", "AUS", "2 Gebet", "Gedruckt am 09.12.2026 um 17:05"):
            self.assertIn(part, text)


class FitTest(unittest.TestCase):
    def service(self, count):
        names = ("Begrüßung", "Gebet", "Lied", "Predigt")
        items = [row(f"{9 + i // 6:02d}:{i % 6 * 10:02d}", f"Punkt {i} mit einem etwas längeren Titel",
                     names[i % 4] if names[i % 4] in GROUPS else "Predigt", f"Person Nummer {i}")
                 for i in range(count)]
        return sheet_rows(items, GROUPS, mic_channels(16, LABELS, set(), set()))

    def test_a_normal_service_fits_on_one_page(self):
        for count in (5, 20, 28):
            data, layout, pages = render(self.service(count), LABELS, date(2026, 12, 12), datetime.now())
            self.assertEqual(pages, 1, count)
            self.assertEqual(len(PdfReader(io.BytesIO(data)).pages), 1)
            self.assertGreaterEqual(layout.size, MIN_SIZE)
        _, short, _ = render(self.service(5), LABELS, date(2026, 12, 12), datetime.now())
        self.assertEqual(short.size, SIZES[0], "a short program keeps the largest size")

    def test_a_very_long_one_goes_on_over_more_pages(self):
        data, layout, pages = render(self.service(90), LABELS, date(2026, 12, 12), datetime.now())
        self.assertEqual(layout.size, MIN_SIZE, "never smaller than the minimum")
        self.assertGreater(pages, 1)
        self.assertEqual(len(PdfReader(io.BytesIO(data)).pages), pages)
        self.assertIn(f"Seite 2 / {pages}", pdf_text(data))

    def test_an_empty_program(self):
        data, _, pages = render([], LABELS, date(2026, 12, 12), datetime.now())
        self.assertEqual(pages, 1)
        self.assertIn("Keine Programmpunkte", pdf_text(data))

    def test_text_stays_in_its_column(self):
        long_word = "Gottesdienstablaufbesprechungsrunde" * 3
        lines = wrap([(long_word, "b"), (" und mehr", "r")], 120, 9)
        for line in lines:
            width = sum(text_width(t, 9, s == "b") for t, s in line)
            self.assertLessEqual(width, 120.01)

    def test_odd_characters_do_not_break_the_pdf(self):
        rows = sheet_rows([row("09:30", "Lied (Teil 1) \\ „Gnade“ – 🎵 ✓", "Predigt", "Zoë Ğül")], GROUPS,
                          mic_channels(16, LABELS, set(), set()))
        text = pdf_text(render(rows, LABELS, date(2026, 12, 12), datetime.now())[0])
        self.assertIn("Lied (Teil 1) \\ „Gnade“ –", text)
        self.assertIn("Zoë Gül", text)

    def test_service_date(self):
        today = date(2026, 12, 9)
        self.assertEqual(service_date("2026-12-12", today), date(2026, 12, 12))
        self.assertEqual(service_date("2026-11-28", today), today, "an old Ablauf is not this service's")
        self.assertEqual(service_date(None, today), today)
        self.assertEqual(service_date("kaputt", today), today)


AUDIO_KEY = (
    "desktop_display:\n  enabled: true\n  profiles:\n"
    "    musik:\n      title: Musik\n      kind: audio\n      path: 'C:\\Musik\\a.mp3'\n"
    "      target_ip: 192.168.188.20\n      mixer_channels: [7]\n"
    "groups:\n  Predigt:\n    channels: [1, 6, 7, 8]\n  Gebet:\n    channels: [2, 3]\n"
)


class EndpointTest(unittest.TestCase):
    def test_pdf_from_the_program(self):
        sent = []

        async def no_send(_self, payload):
            sent.append(payload)

        with app_client(AUDIO_KEY) as (client, _folder), patch("app.mixer_client.MixerClient.send", no_send):
            for body in ({"time": "09:30", "title": "Predigt", "person": "Erik", "group": "Predigt"},
                         {"time": "09:40", "title": "Ankündigungen", "group": "Gebet"},
                         {"time": "09:50", "title": "Gebet", "person": "Bernd", "group": "Gebet"}):
                self.assertEqual(client.post("/program/items", json=body).status_code, 200, body)
            self.assertEqual(client.post("/channels/3/always-on", json={"enabled": True}).status_code, 200)
            response = client.get("/program/mic-sheet.pdf")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["content-type"], "application/pdf")
        self.assertIn("inline", response.headers["content-disposition"])
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(response.content.startswith(b"%PDF-1.4"))
        reader = PdfReader(io.BytesIO(response.content))
        self.assertEqual(len(reader.pages), 1)
        text = pdf_text(response.content)
        self.assertIn("Predigt", text)
        self.assertIn("Erik", text)
        self.assertIn("1 Pult", text)
        self.assertIn("6 Headset 1", text)
        self.assertIn("8 Geige", text)
        self.assertNotIn("09:40", text, "the announcement row")
        self.assertNotIn("7 Headset 2", text, "a playback channel of an audio key")
        self.assertNotIn("3 Instrument", text, "an always-on channel")
        self.assertIn("2 Gebet", text)
        self.assertEqual(sent, [], "nothing goes to the mixer")


class MenuKeyTest(unittest.TestCase):
    def test_key_in_the_programm_menu(self):
        static = Path(__file__).resolve().parent.parent / "app" / "static"
        html = (static / "index.html").read_text(encoding="utf-8")
        js = (static / "js" / "program.js").read_text(encoding="utf-8")
        menu = html[html.index('<div id="program-head-menu"'):]
        menu = menu[:menu.index("</div>")]
        self.assertIn('id="program-mic-sheet-btn"', menu)
        self.assertIn("<span>PDF für Mikrohelfer</span>", menu)
        self.assertIn('$("program-mic-sheet-btn").addEventListener("click"', js)
        self.assertIn("/program/mic-sheet.pdf", js)
        self.assertIn('link.target = "_blank";', js)


if __name__ == "__main__":
    unittest.main(verbosity=2)
