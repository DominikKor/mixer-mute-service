"""Multiple Bible references in program items and API responses."""

import unittest
from unittest.mock import patch

from app.bible import BibleError, fetch_verses, split_references


class BibleReferenceTests(unittest.TestCase):
    def test_references_split_by_lines_and_semicolons(self):
        self.assertEqual(
            split_references("Johannes 1,1; Johannes 3,16\nRömer 8,28"),
            ["Johannes 1,1", "Johannes 3,16", "Römer 8,28"],
        )

    def test_more_than_twenty_references_are_refused(self):
        value = "\n".join(f"Johannes 1,{number}" for number in range(1, 22))
        with self.assertRaises(BibleError):
            fetch_verses(value)

    def test_verses_are_combined_in_order(self):
        answers = iter((
            {"reference": "Johannes 1,1", "text": "Am Anfang war das Wort."},
            {"reference": "Johannes 3,16", "text": "Denn Gott hat die Welt geliebt."},
        ))
        with patch("app.bible.fetch_verse", side_effect=lambda _reference: next(answers)):
            verses = fetch_verses("Johannes 1,1\nJohannes 3,16")
        self.assertEqual([verse["reference"] for verse in verses], ["Johannes 1,1", "Johannes 3,16"])
