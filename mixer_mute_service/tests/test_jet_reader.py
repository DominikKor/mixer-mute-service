"""tools/jet_reader.py on a tiny Access 2000 file built in memory
(tests/jet_fixture.py, invented verses): catalog, fixed and variable
columns, nulls, UTF-16 and compressed text, inline and LVAL memos,
deleted and overflow rows, and the refusals.

Runs as: python -m tests.test_jet_reader
"""

import tempfile
import unittest
from pathlib import Path

from tests import jet_fixture
from tools.jet_reader import JetDatabase, JetError, _text

VERSES = [(1, 1, 1, "Erfundener Vers eins."), (1, 1, 2, "Zwei – mit Gedankenstrich."), (43, 3, 16, "Grüße aus Testhausen."),
          (66, 22, 21, "Ein langer erfundener Vers. " * 60)]


class JetReaderTests(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.path = Path(self.folder.name) / "TEST.bib"
        self.path.write_bytes(jet_fixture.bible_file(VERSES, {"BibleFullName": "Testbibel (2026)", "Copyright": "erfunden"}))
        self.db = JetDatabase(self.path)

    def tearDown(self):
        self.folder.cleanup()

    def test_catalog_and_columns(self):
        self.assertEqual(self.db.tables(), {"Bible": 3, "Info": 4, "MSysObjects": 2})
        columns = self.db.table("Bible").columns
        self.assertEqual([c.name for c in columns], ["ID", "Book", "Chapter", "Verse", "Scripture", "Sync"])
        self.assertEqual([c.fixed for c in columns], [True, True, True, True, False, False])
        with self.assertRaisesRegex(JetError, "Tabelle Footnotes fehlt"):
            self.db.table("Footnotes")

    def test_rows(self):
        rows = list(self.db.rows(self.db.table("Bible")))
        self.assertEqual([(r["Book"], r["Chapter"], r["Verse"], r["Scripture"]) for r in rows], VERSES)   # not the deleted one
        self.assertEqual(rows[0]["Sync"], "1:1")
        self.assertIsNone(rows[-1]["Sync"])   # null
        info = {r["Parameter"]: r["Value"] for r in self.db.rows(self.db.table("Info"))}
        self.assertEqual(info, {"BibleFullName": "Testbibel (2026)", "Copyright": "erfunden"})

    def test_text_forms(self):
        self.assertEqual(_text("Grüße".encode("utf-16-le")), "Grüße")
        self.assertEqual(_text(b"\xff\xfeAb" + b"\x00" + "Ω".encode("utf-16-le") + b"\x00c"), "AbΩc")

    def test_refusals(self):
        other = Path(self.folder.name) / "x.bib"
        other.write_bytes(b"PK\x03\x04" + bytes(9000))
        with self.assertRaisesRegex(JetError, "keine Access-Datenbank"):
            JetDatabase(other)
        jet3 = bytearray(jet_fixture.bible_file(VERSES, {}))
        jet3[0x14] = 0
        other.write_bytes(bytes(jet3))
        with self.assertRaisesRegex(JetError, "Jet 4"):
            JetDatabase(other)
        with self.assertRaisesRegex(JetError, "keine Tabellendefinition"):
            self.db.table_at(5)


if __name__ == "__main__":
    unittest.main()
