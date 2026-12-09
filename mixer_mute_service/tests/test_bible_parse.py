"""Bible references as they are typed in German (app/bible/books.py,
app/bible/parse.py): every book by its name, its short form and the usual
variants; chapters, verse ranges, ranges over a chapter boundary, several
verses, "f" / "ff", a reference without a book continuing the one before;
clear reasons for everything else. Nothing here needs a translation."""

import unittest

from app.bible.books import BOOKS, BY_CODE, find_book, genre_of, grid_label, normalize, testament_of
from app.bible.errors import BibleError
from app.bible.parse import MAX_REFERENCE_LENGTH, MAX_REFERENCES, parse, parse_one


def spans(value):
    return [(ref.book.code, [tuple(span)[:4] for span in ref.spans]) for ref in parse(value)]


def labels(value):
    return [ref.label for ref in parse(value)]


class BookTests(unittest.TestCase):
    def test_66_books_in_order_with_unique_codes(self):
        self.assertEqual(len(BOOKS), 66)
        self.assertEqual(len(BY_CODE), 66)
        self.assertEqual((BOOKS[0].code, BOOKS[38].code, BOOKS[39].code, BOOKS[-1].code), ("GEN", "MAL", "MAT", "REV"))

    def test_every_name_and_short_form_finds_its_book(self):
        for book in BOOKS:
            for written in {book.name, book.short, book.name.upper(), book.short.replace(". ", ""), *book.aliases}:
                with self.subTest(book=book.code, written=written):
                    self.assertEqual(find_book(written).book, book)

    def test_every_book_parses_as_the_picker_writes_it(self):
        """The book picker writes "<name> <chapter>,<verse>-<verse>"; every
        book, also "4. Mose" / "5. Mose" (the number used to be only 1-3)."""
        for book in BOOKS:
            for written in (book.name, book.short, grid_label(book)):
                for reference in (f"{written} 2", f"{written} 2,3", f"{written} 2,3-5"):
                    with self.subTest(reference=reference):
                        self.assertEqual(parse(reference)[0].book, book)
        self.assertEqual(spans("4. Mose 6,24-26"), [("NUM", [(6, 24, 6, 26)])])
        self.assertEqual(spans("5Mo 6,4"), [("DEU", [(6, 4, 6, 4)])])
        self.assertEqual(spans("Joh 3,16; 4,1"), [("JHN", [(3, 16, 3, 16)]), ("JHN", [(4, 1, 4, 1)])])

    def test_picker_genres_and_labels(self):
        self.assertEqual([genre_of(code) for code in ("GEN", "DEU", "JOS", "EST", "JOB", "SNG", "ISA", "DAN", "HOS",
                                                      "MAL", "MAT", "JHN", "ACT", "ROM", "PHM", "HEB", "JUD", "REV")],
                         ["law", "law", "history", "history", "poetry", "poetry", "major-prophets", "major-prophets",
                          "minor-prophets", "minor-prophets", "gospels", "gospels", "acts", "paul", "paul",
                          "general-letters", "general-letters", "revelation"])
        self.assertEqual(sum(testament_of(book.code) == "at" for book in BOOKS), 39)
        self.assertEqual([grid_label(BY_CODE[c]) for c in ("GEN", "1CO", "1TH", "PSA", "REV")],
                         ["1Mo", "1Kor", "1Thess", "Ps", "Offb"])
        self.assertLessEqual(max(len(grid_label(book)) for book in BOOKS), 6)

    def test_no_alias_belongs_to_two_books(self):
        seen = {}
        for book in BOOKS:
            for alias in {normalize(a) for a in (book.name, book.short, *book.aliases)}:
                self.assertIn(seen.setdefault(alias, book.code), (book.code,), alias)

    def test_variants(self):
        cases = {"Röm": "ROM", "Roem": "ROM", "Römer": "ROM", "roemerbrief": None, "1. Mose": "GEN", "1Mo": "GEN",
                 "Genesis": "GEN", "I Kor": "1CO", "1.Kor": "1CO", "2 Kor": "2CO", "II. Korinther": "2CO",
                 "Offb": "REV", "Offenbarung": "REV", "Apg": "ACT", "Psalm": "PSA", "Ps": "PSA", "Psalmen": "PSA",
                 "Hld": "SNG", "Hoheslied": "SNG", "Pred": "ECC", "Mt": "MAT", "Mk": "MRK", "Lk": "LUK",
                 "Joh": "JHN", "1 Joh": "1JN", "3. Joh": "3JN", "Jak": "JAS", "Hebr": "HEB", "Phil": "PHP",
                 "Phlm": "PHM", "Jes": "ISA", "Jer": "JER", "Klgl": "LAM", "Hes": "EZK", "Dan": "DAN"}
        for written, code in cases.items():
            with self.subTest(written=written):
                found = find_book(written).book
                self.assertEqual(found.code if found else None, code)

    def test_ambiguous_prefix_names_the_candidates(self):
        match = find_book("Jo")
        self.assertIsNone(match.book)
        self.assertIn("Johannes", [b.name for b in match.candidates])
        self.assertIn("Josua", [b.name for b in match.candidates])
        with self.assertRaisesRegex(BibleError, "nicht eindeutig.*Johannes"):
            parse("Jo 3,16")

    def test_unique_prefix_is_enough(self):
        self.assertEqual(find_book("Offenb").book.code, "REV")
        self.assertEqual(find_book("Philem").book.code, "PHM")


class ReferenceTests(unittest.TestCase):
    def test_forms(self):
        cases = {
            "Joh 3,16": [("JHN", [(3, 16, 3, 16)])],
            "Joh 3,16-18": [("JHN", [(3, 16, 3, 18)])],
            "Joh 3,16–18": [("JHN", [(3, 16, 3, 18)])],
            "Joh 3,16 bis 18": [("JHN", [(3, 16, 3, 18)])],
            "Joh 3:16": [("JHN", [(3, 16, 3, 16)])],
            "joh 3 16": [("JHN", [(3, 16, 3, 16)])],
            "Johannes 3,16–4,2": [("JHN", [(3, 16, 4, 2)])],
            "Röm 8,28.31-39": [("ROM", [(8, 28, 8, 28), (8, 31, 8, 39)])],
            "Mk 16,8f": [("MRK", [(16, 8, 16, 9)])],
            "Mt 5,3ff": [("MAT", [(5, 3, 5, None)])],
            "Ps 23": [("PSA", [(23, None, 23, None)])],
            "Ps 23-24": [("PSA", [(23, None, 24, None)])],
            "Jud 3": [("JUD", [(1, 3, 1, 3)])],
            "Phlm 4-6": [("PHM", [(1, 4, 1, 6)])],
            "Hohes Lied 2,1": [("SNG", [(2, 1, 2, 1)])],
            "1. Kor 13,4-7": [("1CO", [(13, 4, 13, 7)])],
            "  3. Mose 19,18 ": [("LEV", [(19, 18, 19, 18)])],
            "Joh 3,16f.": [("JHN", [(3, 16, 3, 17)])],   # a sentence's dot
            "Joh 3,16.": [("JHN", [(3, 16, 3, 16)])],
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(spans(value), expected)

    def test_several_references_and_continuation(self):
        self.assertEqual(spans("Joh 3,16; 4,1\nRöm 8,28"),
                         [("JHN", [(3, 16, 3, 16)]), ("JHN", [(4, 1, 4, 1)]), ("ROM", [(8, 28, 8, 28)])])
        self.assertEqual(labels("Apg 2,1-4\n\nRöm 1,16"), ["Apostelgeschichte 2,1–4", "Römer 1,16"])

    def test_labels(self):
        self.assertEqual(labels("joh 3,16-18"), ["Johannes 3,16–18"])
        self.assertEqual(labels("Roemer 8,28.31-39"), ["Römer 8,28.31–39"])
        self.assertEqual(labels("1kor 13"), ["1. Korinther 13"])
        self.assertEqual(labels("Jud 3"), ["Judas 3"])   # one chapter: no "1,"
        self.assertEqual(labels("Ps 23-24"), ["Psalm 23–24"])
        self.assertEqual(labels("Mk 16,8f"), ["Markus 16,8f"])

    def test_errors_say_what_is_wrong(self):
        cases = {
            "Xyz 1": "Unbekanntes Buch",
            "Joh": "Kapitel fehlt",
            "3,16": "Buch fehlt",
            "Joh 3,18-16": "rückwärts",
            "Joh 4,2-3,16": "rückwärts",
            "Joh 3,a": "nicht erkannt",
            "": "Keine Bibelstelle",
            " ; \n ": "Keine Bibelstelle",
            # 0 never reaches the translation (it would index from the end)
            "Joh 0": "beginnen bei 1",
            "Ps 0-2": "beginnen bei 1",
            "Ps 0": "beginnen bei 1",
            "Jud 0": "beginnen bei 1",
            "Jud 0-2": "beginnen bei 1",
            "Joh 0,16": "beginnen bei 1",
            "Joh 3,0": "beginnen bei 1",
            "Joh 3,0-2": "beginnen bei 1",
            "Joh 3,16-0,2": "beginnen bei 1|rückwärts",
            "Joh 3,16.0": "beginnen bei 1",
            "Joh 3,0f": "beginnen bei 1",
        }
        for value, reason in cases.items():
            with self.subTest(value=value), self.assertRaisesRegex(BibleError, reason):
                parse(value)

    def test_limits(self):
        with self.assertRaisesRegex(BibleError, "zu lang"):
            parse_one("Joh " + "1" * MAX_REFERENCE_LENGTH)
        self.assertEqual(len(parse("\n".join(["Ps 23", ""] * MAX_REFERENCES))), MAX_REFERENCES)
        with self.assertRaisesRegex(BibleError, f"Höchstens {MAX_REFERENCES}"):
            parse("; ".join(f"Joh 1,{n}" for n in range(1, MAX_REFERENCES + 2)))


if __name__ == "__main__":
    unittest.main()
