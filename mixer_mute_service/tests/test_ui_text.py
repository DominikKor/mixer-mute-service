"""One wording for the whole page (index.html and the scripts): the same thing
has the same name everywhere, the page is German, and it does not mix "du" and
"Sie" (no direct address at all: the texts say what is, e.g. "Neu laden").

Names (see also test_ui_action_buttons.py): "Mute Gruppe" (two words, as the
section), "Action Button(s)", "Taste" for a key of the console look, never the
English labels of a dialog (Save, Cancel, ...)."""

import re
import unittest
from pathlib import Path

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
SOURCES = {path.relative_to(STATIC).as_posix(): path.read_text(encoding="utf-8")
           for path in [STATIC / "index.html", *sorted((STATIC / "js").glob("*.js"))]}

# A sample hymn text in the song settings is real German poetry, not UI text.
SAMPLE_TEXT_FILES = {"js/song-settings.js"}

ENGLISH_LABELS = ("Save", "Cancel", "Delete", "Edit", "Close", "Loading", "Retry", "Apply", "Remove", "Rename", "Done", "Add")


def without_comments(source: str) -> str:
    source = re.sub(r"<!--.*?-->", "", source, flags=re.S)
    source = re.sub(r"/\*.*?\*/", "", source, flags=re.S)
    return re.sub(r"(?m)(^|\s)//.*$", "", source)


def findings(pattern: str, skip=()) -> list:
    regex = re.compile(pattern)
    found = []
    for name, source in SOURCES.items():
        if name in skip:
            continue
        for number, line in enumerate(without_comments(source).splitlines(), 1):
            if regex.search(line):
                found.append(f"{name}:{number}: {line.strip()[:110]}")
    return found


class UiTextTests(unittest.TestCase):
    def test_mute_gruppe_is_two_words(self):
        self.assertEqual(findings(r"Mutegruppe|Mute-Gruppe"), [])

    def test_no_english_dialog_labels(self):
        labels = "|".join(ENGLISH_LABELS)
        self.assertEqual(findings(rf"""["'`>]({labels})["'`<]"""), [])

    def test_button_only_as_action_button(self):
        self.assertEqual(findings(r"(?<!Action )(?<!Action-)\bButtons?\b"), [])

    def test_ellipsis_sits_right_after_the_word(self):
        # "Wird geladen…", "Vorlagen…": never "Wird geladen …"
        self.assertEqual(findings(r"[A-Za-zäöüßÄÖÜ)] …"), [])

    def test_no_direct_address(self):
        self.assertEqual(findings(r"\b(dein\w*|dich|euch|eure\w*|Ihre\w*|Ihnen)\b", skip=SAMPLE_TEXT_FILES), [])

    def test_the_page_is_german(self):
        html = SOURCES["index.html"]
        self.assertIn('<html lang="de">', html)


if __name__ == "__main__":
    unittest.main()
