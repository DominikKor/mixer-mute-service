"""Bible translations on the service (app/bible/store.py): the importers for
the files eBible.org and Zefania publish (USFM, VPL, Zefania XML, in a zip
or not), the stored format, the library and the look-up of a reference with
its bounds. Small made-up samples; nothing is downloaded."""

import io
import json
import tempfile
import unittest
import zipfile
from pathlib import Path

from app.bible.errors import BibleError
from app.bible.parse import parse
from app.bible.store import (MAX_VERSES_SHOWN, Library, Translation, import_file, import_usfm, import_vpl,
                             import_zefania)
from tests.bible_fixture import translation

USFM_JHN = r"""\id JHN Johannes
\h Johannes
\toc1 Das Evangelium des Johannes
\mt1 Das Evangelium des Johannes
\c 1
\s1 Das Wort
\p
\v 1 Im Anfang war das Wort,\f + \fr 1,1 \ft eine Fußnote\f* und das Wort war bei Gott,
und Gott war das Wort.
\v 2 Dasselbe war im Anfang bei Gott.
\c 3
\p \v 16 Also hat Gott die Welt geliebt, \w daß|strong="G3754"\w* er seinen eingeborenen Sohn gab,
\q1 auf daß alle, die an ihn glauben, nicht verloren werden.\x - \xo 3,16 \xt Röm 5,8\x*
\v 17-18 Zwei Verse in einem.
"""
USFM_FRONT = r"""\id FRT Vorwort
\p Kein Bibeltext.
"""
VPL = "GEN 1:1 Am Anfang schuf Gott Himmel und Erde.\nGEN 1:2 Und die Erde war wüst und leer.\nXXX 1:1 weg\nkaputt\n"
ZEFANIA = """<?xml version="1.0" encoding="utf-8"?>
<XMLBIBLE biblename="Test">
  <BIBLEBOOK bnumber="19" bname="Psalm">
    <CHAPTER cnumber="23">
      <VERS vnumber="1">Der HERR ist mein Hirte,<NOTE>Anm.</NOTE> mir wird nichts mangeln.</VERS>
    </CHAPTER>
  </BIBLEBOOK>
  <BIBLEBOOK bnumber="70" bname="Apokryph"><CHAPTER cnumber="1"><VERS vnumber="1">weg</VERS></CHAPTER></BIBLEBOOK>
</XMLBIBLE>""".encode("utf-8")


def zipped(files: dict) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        for name, text in files.items():
            archive.writestr(name, text)
    return buffer.getvalue()


class ImportTests(unittest.TestCase):
    def test_usfm_keeps_the_text_and_drops_notes_headings_and_word_data(self):
        books = import_usfm({"44JHN.usfm": USFM_JHN, "00FRT.usfm": USFM_FRONT})
        self.assertEqual(list(books), ["JHN"])
        chapters = books["JHN"]
        self.assertEqual(chapters[0], ["Im Anfang war das Wort, und das Wort war bei Gott, und Gott war das Wort.",
                                       "Dasselbe war im Anfang bei Gott."])
        self.assertEqual(chapters[1], [])   # chapter 2 not in the sample
        self.assertEqual(chapters[2][15], "Also hat Gott die Welt geliebt, daß er seinen eingeborenen Sohn gab, "
                                          "auf daß alle, die an ihn glauben, nicht verloren werden.")
        self.assertEqual(chapters[2][16], "Zwei Verse in einem.")

    def test_vpl(self):
        books = import_vpl(VPL)
        self.assertEqual(books, {"GEN": [["Am Anfang schuf Gott Himmel und Erde.", "Und die Erde war wüst und leer."]]})

    def test_zefania(self):
        books = import_zefania(ZEFANIA)
        self.assertEqual(list(books), ["PSA"])
        self.assertEqual(books["PSA"][22][0], "Der HERR ist mein Hirte, mir wird nichts mangeln.")
        with self.assertRaisesRegex(BibleError, "XML"):
            import_zefania(b"<kaputt")

    def test_files_and_zips(self):
        self.assertEqual(list(import_file("deu1912_usfm.zip", zipped({"44JHN.usfm": USFM_JHN, "x/": ""}))), ["JHN"])
        self.assertEqual(list(import_file("deu1912_vpl.zip", zipped({"deu1912_vpl.txt": VPL}))), ["GEN"])
        self.assertEqual(list(import_file("bibel.zip", zipped({"bibel.xml": ZEFANIA}))), ["PSA"])
        self.assertEqual(list(import_file("JHN.SFM", USFM_JHN.encode("utf-8"))), ["JHN"])
        self.assertEqual(list(import_file("bibel.txt", VPL.encode("cp1252"))), ["GEN"])   # not UTF-8: still read
        books = import_file("alles.zip", zipped({"a.usfm": USFM_JHN, "b.usfm": VPL.replace("GEN", "\\id GEN\n\\c 1\n\\v 1")}))
        self.assertEqual(list(books), ["GEN", "JHN"])   # in Bible order
        for name, data, reason in [("bibel.pdf", b"x", "Unbekanntes Format"), ("bibel.zip", b"nope", "ZIP"),
                                   ("leer.zip", zipped({"readme.md": "x"}), "keine USFM"),
                                   ("leer.txt", b"nichts", "Keine Bibeltexte")]:
            with self.subTest(name=name), self.assertRaisesRegex(BibleError, reason):
                import_file(name, data)


class TranslationTests(unittest.TestCase):
    def setUp(self):
        self.bible = Translation(translation())

    def verses(self, value):
        return [(v.chapter, v.verse) for v in self.bible.resolve(parse(value)[0])]

    def test_resolve(self):
        self.assertEqual(self.verses("Joh 3,16-18"), [(3, 16), (3, 17), (3, 18)])
        self.assertEqual(self.verses("Joh 3,35-4,2"), [(3, 35), (3, 36), (4, 1), (4, 2)])
        self.assertEqual(self.verses("Röm 8,28.31-32"), [(8, 28), (8, 31), (8, 32)])
        self.assertEqual(self.verses("Joh 21,24ff"), [(21, 24), (21, 25)])
        self.assertEqual(len(self.verses("Ps 23")), 6)
        self.assertEqual(self.verses("Jud 3"), [(1, 3)])
        verse = self.bible.resolve(parse("Joh 3,16")[0])[0]
        self.assertTrue(verse.text.startswith("Also hat Gott die Welt geliebt"))

    def test_bounds_are_reasons(self):
        for value, reason in [("Joh 22,1", "Johannes hat 21 Kapitel"), ("Joh 3,37", "Johannes 3 hat 36 Verse"),
                              ("Mt 1,1", "Matthäus fehlt in Testbibel"), ("Joh 3,30-40", "36 Verse")]:
            with self.subTest(value=value), self.assertRaisesRegex(BibleError, reason):
                self.bible.resolve(parse(value)[0])

    def test_follow_and_zero(self):
        self.assertEqual(self.verses("Joh 3,35f"), [(3, 35), (3, 36)])
        self.assertEqual(self.verses("Joh 3,36f"), [(3, 36)])   # no 37: just 36
        self.assertEqual(self.verses("Jud 25f"), [(1, 25)])
        from app.bible.parse import Reference, Span
        from app.bible.books import BY_CODE
        for spans in ([Span(0, None, 0, None)], [Span(0, None, 2, None)], [Span(1, 0, 1, 0)], [Span(3, 16, 3, 0)]):
            with self.subTest(spans=spans), self.assertRaisesRegex(BibleError, "beginnen bei 1"):
                self.bible.resolve(Reference(BY_CODE["JHN"], tuple(spans), "x"))

    def test_merged_verses_start_at_the_verse_with_their_text(self):
        data = translation()
        chapter = data["books"]["JHN"][2]
        chapter[16] = "Vers 17 und 18 zusammen."   # like Hoffnung für alle: 18 is empty
        chapter[17] = ""
        bible = Translation(data)
        verses = lambda value: [(v.chapter, v.verse) for v in bible.resolve(parse(value)[0])]
        self.assertEqual(verses("Joh 3,18"), [(3, 17)])
        self.assertEqual(verses("Joh 3,18-19"), [(3, 17), (3, 19)])
        self.assertEqual(verses("Joh 3,17-19"), [(3, 17), (3, 19)])
        self.assertEqual(verses("Joh 3,16.18"), [(3, 16), (3, 17)])
        data["books"]["ACT"] = [[f"Apg 8,{v}" for v in range(1, 41)] for _ in range(8)]
        data["books"]["ACT"][7][36] = ""   # Apg 8,37: left out on purpose, not merged into 8,36
        with self.assertRaisesRegex(BibleError, "Apostelgeschichte 8,37 steht nicht in Testbibel .fehlt in den ältesten"):
            Translation(data).resolve(parse("Apg 8,37")[0])
        self.assertEqual([(v.chapter, v.verse) for v in Translation(data).resolve(parse("Apg 8,36-38")[0])],
                         [(8, 36), (8, 38)])
        for index in range(20, 30):   # a long gap (a verse the translation leaves out) is not filled
            chapter[index] = ""
        with self.assertRaisesRegex(BibleError, "Johannes 3,29 steht nicht in Testbibel$"):
            Translation(data).resolve(parse("Joh 3,29")[0])
        with self.assertRaisesRegex(BibleError, "keine Verse"):
            Translation(data).resolve(parse("Joh 3,27-29")[0])

    def test_too_long_a_passage_is_refused_not_cut(self):
        with self.assertRaisesRegex(BibleError, str(MAX_VERSES_SHOWN)):
            self.bible.resolve(parse("Ps 1-23")[0])   # 238 verses


class LibraryTests(unittest.TestCase):
    def test_save_list_get_delete(self):
        with tempfile.TemporaryDirectory() as name:
            library = Library(Path(name) / "bibles")
            self.assertEqual((library.list(), library.ids()), ([], []))
            info = library.save(translation("luther"))
            self.assertEqual((info["id"], info["name"], info["books"]), ("luther", "Testbibel", 7))
            self.assertEqual(library.ids(), ["luther"])
            self.assertIs(library.get("luther"), library.get("luther"))   # read once, kept
            stored = json.loads((Path(name) / "bibles" / "luther.json").read_text(encoding="utf-8"))
            self.assertEqual(stored["books"]["JHN"][2][15][:12], "Also hat Got")
            library.delete("luther")
            self.assertEqual(library.ids(), [])
            with self.assertRaisesRegex(BibleError, "nicht installiert"):
                library.get("luther")
            with self.assertRaisesRegex(BibleError, "nicht installiert"):
                library.delete("luther")

    def test_bad_ids_and_files(self):
        with tempfile.TemporaryDirectory() as name:
            library = Library(Path(name))
            for bad in ("../x", "Groß", "", "a" * 41):
                with self.subTest(bad=bad), self.assertRaises(BibleError):
                    library.save({**translation(), "id": bad})
            with self.assertRaisesRegex(BibleError, "Unbekanntes Buch"):
                library.save({**translation(), "books": {"XXX": [["a"]]}})
            (Path(name) / "kaputt.json").write_text("{", encoding="utf-8")
            with self.assertRaisesRegex(BibleError, "beschädigt"):
                library.get("kaputt")
            with self.assertLogs("mixer.bible", "ERROR"):
                self.assertEqual(library.list(), [])   # listed without it, said in the log

    def test_copied_files_memory_and_default(self):
        """Files copied into bibles/ count at once; the list reads each file
        once (again when it changes); only KEEP_LOADED stay in memory;
        Schlachter 2000 is the default."""
        from unittest.mock import patch
        from app.bible import store
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name) / "bibles"
            library = Library(folder)
            self.assertIsNone(library.default_id())
            folder.mkdir()
            for tid, title in (("elb1905", "Elberfelder"), ("kjv1769", "King James"), ("sch2000", "Schlachter 2000")):
                (folder / f"{tid}.json").write_text(json.dumps({**translation(tid), "name": title}), encoding="utf-8")
            reads = []
            real = Library._read
            with patch.object(Library, "_read", lambda self, path: reads.append(path.stem) or real(self, path)):
                self.assertEqual([t["name"] for t in library.list()], ["Elberfelder", "King James", "Schlachter 2000"])
                self.assertEqual(len(reads), 3)
                library.list()
                self.assertEqual(len(reads), 3)   # cached
                self.assertEqual(library.default_id(), "sch2000")
                for tid in ("elb1905", "kjv1769", "sch2000"):
                    library.get(tid)
                self.assertEqual(list(library._loaded), ["kjv1769", "sch2000"][-store.KEEP_LOADED:])
                path = folder / "elb1905.json"
                path.write_text(json.dumps({**translation("elb1905"), "name": "Elberfelder 1905"}), encoding="utf-8")
                import os
                os.utime(path, ns=(1, 1))   # a changed file (other stamp)
                self.assertIn("Elberfelder 1905", [t["name"] for t in library.list()])
            # A file whose ID is not its name is refused (it would be saved elsewhere)
            (folder / "other.json").write_text(json.dumps(translation("sch2000")), encoding="utf-8")
            with self.assertRaisesRegex(BibleError, "die Datei hat die ID sch2000"):
                library.get("other")
            (folder / "other.json").unlink()
            (folder / "sch2000.json").unlink()
            self.assertEqual(library.default_id(), "elb1905")   # no Schlachter: the first by name
            library.save(translation("compact"))
            self.assertNotIn("\n", (folder / "compact.json").read_text(encoding="utf-8"))   # compact


if __name__ == "__main__":
    unittest.main()
