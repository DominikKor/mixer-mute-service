"""tools/convert_bibleshow.py: BibleShow rows -> the service's translation
format, with book numbers checked, markup removed and verse counts compared.

Only invented verses ("Vers 3,16"); no Bible text and no .bib file is used
(the repository is public, tests/test_no_bible_data.py).

Runs as: python -m tests.test_bible_convert
"""

import json
import tempfile
import unicodedata
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

from tools import convert_bibleshow as cb

# Chapter counts of a few books by BibleShow number (Protestant order).
CHAPTERS = {1: 50, 19: 150, 40: 28, 43: 21, 66: 22}


def rows(extra=(), skip=()):
    out = []
    for book, chapters in CHAPTERS.items():
        for chapter in range(1, chapters + 1):
            for verse in range(1, 4):
                if (book, chapter, verse) not in skip:
                    out.append((book, chapter, verse, f"Vers {chapter},{verse}"))
    return out + list(extra)


META = {"id": "erf", "name": "Erfundene Übersetzung", "abbreviation": "ERF", "license": "", "source": "test"}


class ConvertTests(unittest.TestCase):
    def test_ids(self):
        self.assertEqual(cb.translation_id("SCH2000"), "sch2000")
        self.assertEqual(cb.translation_id("NGÜ2011"), "ngue2011")
        self.assertEqual(cb.translation_id(unicodedata.normalize("NFD", "EÜ2005")), "eue2005")   # macOS file names
        self.assertEqual(cb.translation_id("Neue Genfer"), "neue-genfer")

    def test_clean(self):
        self.assertEqual(cb.clean("<p><span class='Isus'><i>Und</i>  Gott* sprach:<br> &quot;Es werde Licht**&quot;! </span>"),
                         'Und Gott sprach: "Es werde Licht"!')
        self.assertEqual(cb.clean("im Schweiße [dein] Brot"), "im Schweiße [dein] Brot")   # added words stay
        self.assertEqual(cb.clean("Saul war {Zahl unsicher} Jahre alt"), "Saul war (Zahl unsicher) Jahre alt")
        self.assertEqual(cb.clean("den heiligen ´Diener` nicht ... kommt‹|ba, der König"),
                         "den heiligen Diener nicht ... kommt‹, der König")
        self.assertEqual(cb.clean("die Erde *."), "die Erde.")
        self.assertEqual(cb.clean("der <i>Herr</i>, und<br>dann"), "der Herr, und dann")
        self.assertEqual(cb.clean("über tausend , Oberste über hundert ."), "über tausend, Oberste über hundert.")
        self.assertEqual(cb.clean("Saul war . . . Jahre; nicht davon essen – , verflucht"),
                         "Saul war . . . Jahre; nicht davon essen – , verflucht")
        self.assertEqual(cb.clean("»Sie soll `Männin´ heißen.«", "`"), "»Sie soll ›Männin‹ heißen.«")
        self.assertEqual(cb.quote_style(["soll `Männin´ heißen", "`Mensch´"]), "`")
        self.assertEqual(cb.clean("befohlen: `Nimm meinem Sohn", "`"), "befohlen: ›Nimm meinem Sohn")
        self.assertEqual(cb.clean("in deine Heimat zurück.´« Er geht´s an", "`"), "in deine Heimat zurück.‹« Er geht’s an")
        self.assertEqual(cb.clean("Und Joas WNN>-H559 sprach# zu allen"), "Und Joas sprach zu allen")
        self.assertEqual(cb.clean("»Ich bin´s.« Im Jahre Kores`, des Königs"), "»Ich bin’s.« Im Jahre Kores’, des Königs")
        self.assertEqual(cb.clean("wer aber ´Bestechungs`geschenke ablehnt, bis heute ´verbreitet. Posaune ´geblasen´ hatte, "
                                  "überlege, `was es bedeutet´.)"),
                         "wer aber Bestechungsgeschenke ablehnt, bis heute verbreitet. Posaune geblasen hatte, "
                         "überlege, was es bedeutet.)")
        self.assertEqual(cb.quote_style(["den ´Diener` nicht", "bin´s"]), "´")
        self.assertEqual(cb.clean("3 < 4 und 5 > 2"), "3 < 4 und 5 > 2")   # no tag: kept
        self.assertEqual(cb.clean(None), "")

    def test_books_mapped_by_number(self):
        translation, notes = cb.convert(rows(extra=[(43, 3, 16, "Vers <b>3,16</b>"), (70, 1, 1, "Tobit")]), META)
        self.assertEqual(sorted(translation["books"]), ["GEN", "JHN", "MAT", "PSA", "REV"])
        self.assertEqual(translation["books"]["JHN"][2][15], "Vers 3,16")
        self.assertEqual(len(translation["books"]["JHN"][2]), 16)
        self.assertIn("JHN 3: ohne Text: Vers 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15", notes)
        self.assertTrue(any(n.startswith("Buch 70 übersprungen") for n in notes))
        self.assertEqual(translation["name"], "Erfundene Übersetzung")

    def test_a_verse_twice_keeps_both_texts(self):
        translation, notes = cb.convert(rows(extra=[(43, 3, 2, "Noch ein Text")]), META)
        self.assertEqual(translation["books"]["JHN"][2][1], "Vers 3,2 Noch ein Text")
        self.assertIn("JHN 3,2: zweimal in der Datei, beide Texte übernommen", notes)

    def test_psalm_heading_as_verse_0_goes_before_verse_1(self):
        translation, notes = cb.convert(rows(extra=[(19, 23, 0, "Ein Lied")]), META)
        self.assertEqual(translation["books"]["PSA"][22][0], "Ein Lied Vers 23,1")
        self.assertIn("PSA 23,0 (Überschrift) vor Vers 1 gesetzt", notes)

    def test_other_numbering_is_refused(self):
        shifted = [(book + 1, c, v, t) for book, c, v, t in rows()]
        with self.assertRaises(cb.ConvertError):
            cb.convert(shifted, META)
        with self.assertRaises(cb.ConvertError):
            cb.convert([(1, 1, 1, "x")], META)

    def test_compare(self):
        a, _ = cb.convert(rows(), META)
        b, _ = cb.convert(rows(extra=[(43, 21, 4, "Vers 21,4")], skip={(66, 22, 3)}), {**META, "id": "b"})
        diff = cb.compare(cb.verse_counts(b), cb.verse_counts(a), "a")
        self.assertEqual(diff, ["JHN 21: 4 Verse, a 3", "REV 22: 2 Verse, a 3"])

    def test_main_writes_json_bundle_and_report_outside_the_repo(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder) / "out"
            source = Path(folder) / "in"
            source.mkdir()
            for name in ("SCH2000.bib", "KJV1769.bib"):
                (source / name).write_bytes(b"")

            def fake_read(path):
                extra = [(43, 21, 4, "x")] if path.stem == "SCH2000" else []
                return rows(extra=extra), {"Title": f"Titel {path.stem}", "Copyright": "Lizenz geprüft"}

            with patch.object(cb, "read_bib", fake_read):
                self.assertEqual(cb.main([str(source), "--out", str(out)]), 0)
            sch = json.loads((out / "sch2000.json").read_text(encoding="utf-8"))
            self.assertEqual((sch["name"], sch["abbreviation"], sch["license"]), ("Titel SCH2000", "SCH2000", "Lizenz geprüft"))
            with zipfile.ZipFile(out / "bibles-bundle.zip") as archive:
                self.assertEqual(sorted(archive.namelist()), ["kjv1769.json", "sch2000.json"])
            report = (out / "report.txt").read_text(encoding="utf-8")
            self.assertIn("sch2000: 1 Unterschiede", report)
            self.assertIn("JHN 21: 4 Verse, kjv1769 3", report)
            # Refused inside the repository
            with self.assertRaises(SystemExit):
                cb.main([str(source), "--out", str(cb.PROJECT / "bibles-out")])
            self.assertFalse((cb.PROJECT / "bibles-out").exists())

    def test_out_inside_a_repository_is_found_whatever_the_spelling(self):
        import os, shutil, subprocess
        root = cb.PROJECT.parent
        self.assertTrue(cb._inside_repo(root / "new" / "folder"))
        self.assertTrue(cb._inside_repo(cb.PROJECT / ".." / "mixer_mute_service" / "x"))
        other = Path(str(root).swapcase())
        if os.path.exists(other):   # case-insensitive file system (macOS, Windows)
            self.assertTrue(cb._inside_repo(other / "bibles-out"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertFalse(cb._inside_repo(Path(tmp) / "out"))
            if shutil.which("git"):   # any git working tree is refused, not only this one
                subprocess.run(["git", "init", "-q", tmp], check=True)
                self.assertTrue(cb._inside_repo(Path(tmp) / "out"))

    def test_read_bib(self):
        from tests import jet_fixture
        verses = [(book, chapter, verse, text) for book, chapter, verse, text in rows()]
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "NGÜ2011.bib"
            path.write_bytes(jet_fixture.bible_file(verses, {"BibleFullName": "Erfundene Genfer (2011)",
                                                             "BibleShortName": "NGÜ", "Copyright": "erfunden"}))
            data, info = cb.read_bib(path)
            self.assertEqual(data, verses)
            meta = cb.meta_for(path, info)
            self.assertEqual((meta["id"], meta["name"], meta["abbreviation"], meta["license"]),
                             ("ngue2011", "Erfundene Genfer (2011)", "NGÜ2011", "erfunden"))
            path.write_bytes(b"not a database" * 1000)
            with self.assertRaises(cb.ConvertError):
                cb.read_bib(path)


if __name__ == "__main__":
    unittest.main()
