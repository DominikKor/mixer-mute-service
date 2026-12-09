"""tools/convert_bibleshow.py: BibleShow rows -> the service's translation
format, with book numbers checked, markup removed and verse counts compared.

Only invented verses ("Vers 3,16"); no Bible text and no .bib file is used
(the repository is public, tests/test_no_bible_data.py).

Runs as: python -m tests.test_bible_convert
"""

import io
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
        self.assertEqual(cb.clean("<i>Und</i>  Gott sprach:{Fußnote 1} &quot;Es werde Licht&quot;! "),
                         'Und Gott sprach: "Es werde Licht"!')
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

    def test_read_bib_from_mdb_export(self):
        csv_bible = 'Book,Chapter,Verse,Scripture,Sync\n43,3,16,"Vers, mit Komma",\nkaputt,1,1,x,\n'
        csv_info = 'Title,Copyright\n"Erfunden","frei"\n'

        def fake_run(command, **kwargs):
            class Done:
                stdout = (csv_bible if command[-1] == "Bible" else csv_info).encode()
            return Done()

        with patch.object(cb.shutil, "which", return_value="/x/mdb-export"), patch.object(cb.subprocess, "run", fake_run):
            data, info = cb.read_bib(Path("X.bib"))
        self.assertEqual(data, [(43, 3, 16, "Vers, mit Komma")])
        self.assertEqual(info["Title"], "Erfunden")
        with patch.object(cb.shutil, "which", return_value=None):
            with self.assertRaises(cb.ConvertError):
                cb.read_bib(Path("X.bib"))


if __name__ == "__main__":
    unittest.main()
