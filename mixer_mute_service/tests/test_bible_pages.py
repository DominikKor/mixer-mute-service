"""A passage in pages for the overlay (app/bible/pages.py): pages break
between verses, as few as the budget allows and about even; a verse too long
for a page breaks after a sentence (else a comma, else a word) and carries
its number only once; every page is labelled with the verses it shows."""

import unittest

from app.bible.pages import BUDGETS, MIN_PIECE, _pieces, find_page, page_text, paginate
from app.bible.parse import parse
from app.bible.store import Translation, Verse
from tests.bible_fixture import translation

BIBLE = Translation(translation())


def pages(value, layout="lower"):
    return paginate([(ref, BIBLE.resolve(ref)) for ref in parse(value)], layout)


def size(page):
    return sum(len(verse["text"]) for verse in page["verses"])


class PageTests(unittest.TestCase):
    def test_short_passage_is_one_page_with_the_reference(self):
        (page,) = pages("Röm 8,28")
        self.assertEqual((page["label"], page["reference"], page["part"], page["parts"]), ("Römer 8,28", "Römer 8,28", 1, 1))
        self.assertEqual([(v["c"], v["v"], v["n"], v["cont"]) for v in page["verses"]], [(8, 28, 28, False)])

    def test_pages_break_between_verses_and_are_labelled(self):
        result = pages("Ps 23")
        self.assertEqual([p["label"] for p in result], ["Psalm 23,1–2", "Psalm 23,3–4", "Psalm 23,5", "Psalm 23,6"])
        self.assertEqual([(p["part"], p["parts"]) for p in result], [(1, 4), (2, 4), (3, 4), (4, 4)])
        self.assertTrue(all(size(p) <= BUDGETS["lower"] for p in result))
        self.assertEqual([v["v"] for p in result for v in p["verses"]], [1, 2, 3, 4, 5, 6])  # nothing lost

    def test_pages_are_even(self):
        full = pages("Ps 23", "full")
        self.assertEqual([p["label"] for p in full], ["Psalm 23,1–4", "Psalm 23,5–6"])
        self.assertLess(max(map(size, full)) - min(map(size, full)), 150)   # not 466 + 110

    def test_several_references_page_one_after_the_other(self):
        result = pages("Joh 3,16; Röm 8,28")
        self.assertEqual([(p["label"], p["parts"]) for p in result], [("Johannes 3,16", 1), ("Römer 8,28", 1)])

    def test_a_long_verse_breaks_at_a_sentence_and_is_numbered_once(self):
        text = ("Erster Satz ist hier etwas länger als gedacht. " * 4 + "Zweiter Teil, mit Komma, geht weiter " * 6).strip()
        result = paginate([(parse("Joh 3,16")[0], [Verse(3, 16, text)])], "lower")
        self.assertGreater(len(result), 1)
        self.assertEqual([v["n"] for p in result for v in p["verses"]], [16] + [None] * (len(result) - 1))
        self.assertEqual([v["cont"] for p in result for v in p["verses"]], [False] + [True] * (len(result) - 1))
        self.assertTrue(result[0]["verses"][0]["text"].endswith("."))   # after a sentence
        self.assertEqual(" ".join(v["text"] for p in result for v in p["verses"]), text)
        self.assertTrue(all(p["label"] == "Johannes 3,16" for p in result))

    def test_pieces(self):
        self.assertEqual(_pieces("kurz", 100), ["kurz"])
        words = "wort " * 100
        pieces = _pieces(words.strip(), 60)
        self.assertTrue(all(MIN_PIECE <= len(p) <= 60 for p in pieces[:-1]))
        self.assertEqual(" ".join(pieces), words.strip())
        self.assertEqual(_pieces("x" * 130, 60), ["x" * 60, "x" * 60, "x" * 10])   # no space at all

    def test_page_text_and_find(self):
        result = pages("Ps 23")
        self.assertTrue(page_text(result[0]).startswith("1 Ein Psalm Davids. Der HERR ist mein Hirte"))
        self.assertTrue(page_text(result[0], numbers=False).startswith("Ein Psalm Davids."))
        self.assertEqual(find_page(result, "Psalm 23,5"), 2)
        self.assertEqual(find_page(result, "weg"), 0)


if __name__ == "__main__":
    unittest.main()
