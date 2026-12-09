"""The repository is PUBLIC and Bible translations are licensed: no Bible
text may ever be committed (no BibleShow .bib, no converted translation, no
large fixture). Translations live only in the service's data folder on the
PC (app/bible/store.py); tests use the tiny hand-made tests/bible_fixture.py.

Runs as: python -m tests.test_no_bible_data
"""

from __future__ import annotations

import os
import subprocess
import unittest
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]

TEXT_LIMIT = 300 * 1024          # a tracked .json/.txt/.xml/... larger than this is suspicious
FIXTURE_LIMIT = 20 * 1024        # tests/bible_fixture.py: a few verses only
JET_MAGIC = (b"Standard Jet DB", b"Standard ACE DB")
TEXT_SUFFIXES = {".json", ".txt", ".xml", ".usfm", ".sfm", ".csv", ".zip", ".gz", ".sqlite", ".db", ".mdb", ".accdb"}


def tracked_files():
    """Every file git tracks (paths from the repository root), or None outside a checkout."""
    try:
        root = subprocess.run(["git", "rev-parse", "--show-toplevel"], cwd=PROJECT, capture_output=True,
                              text=True, check=True, timeout=20).stdout.strip()
        out = subprocess.run(["git", "ls-files", "-z"], cwd=root, capture_output=True, check=True, timeout=20).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    return Path(root), [name for name in out.decode("utf-8", "surrogateescape").split("\0") if name]


def problems(root: Path, names) -> list:
    found = []
    for name in names:
        path = root / name
        parts = [part.lower() for part in Path(name).parts]
        suffix = path.suffix.lower()
        if suffix == ".bib":
            found.append(f"{name}: BibleShow translation")
            continue
        if "bibles" in parts[:-1] or any(part.startswith("bibles-") for part in parts[:-1]):
            found.append(f"{name}: in a bibles folder (translations belong to the PC's data folder)")
            continue
        try:
            size = path.stat().st_size
            with open(path, "rb") as fh:
                head = fh.read(64)
        except OSError:
            continue   # deleted in the working tree
        if any(magic in head for magic in JET_MAGIC):
            found.append(f"{name}: an Access/Jet database (BibleShow format)")
        elif suffix in TEXT_SUFFIXES and size > TEXT_LIMIT:
            found.append(f"{name}: {size // 1024} KB {suffix} file (a translation?)")
        elif suffix == ".json" and size > 50 * 1024:
            text = path.read_text(encoding="utf-8", errors="replace")
            if '"books"' in text and '"GEN"' in text:
                found.append(f"{name}: a translation in our format")
    return found


class NoBibleDataTests(unittest.TestCase):
    def test_nothing_tracked_is_bible_text(self):
        listing = tracked_files()
        if listing is None:
            self.skipTest("not a git checkout")
        root, names = listing
        self.assertTrue(names)
        self.assertEqual(problems(root, names), [],
                         "Bible texts must never be committed (the repository is public)")

    def test_fixture_stays_tiny(self):
        self.assertLess((PROJECT / "tests" / "bible_fixture.py").stat().st_size, FIXTURE_LIMIT)

    def test_the_check_finds_what_it_must(self):
        import tempfile
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "SCH2000.bib").write_bytes(b"\x00\x01\x00\x00Standard Jet DB\x00")
            (root / "data.mdb").write_bytes(b"\x00\x01\x00\x00Standard Jet DB\x00")
            (root / "bibles").mkdir()
            (root / "bibles" / "sch2000.json").write_text("{}")
            (root / "big.json").write_text('{"id": "x", "books": {"GEN": [["' + "a" * 60000 + '"]]}}')
            (root / "huge.txt").write_text("x" * (TEXT_LIMIT + 1))
            (root / "small.json").write_text('{"a": 1}')
            (root / "app.py").write_text("print(1)\n")
            names = sorted(os.listdir(root)) + ["bibles/sch2000.json"]
            names.remove("bibles")
            found = problems(root, names)
            self.assertEqual(len(found), 5, found)
            self.assertFalse([f for f in found if f.startswith(("small.json", "app.py"))])

    def test_gitignore_keeps_bible_files_out(self):
        listing = tracked_files()
        if listing is None:
            self.skipTest("not a git checkout")
        root, _ = listing
        for name in ("mixer_mute_service/bibles/sch2000.json", "x/SCH2000.bib", "mixer_mute_service/bible_settings.json"):
            result = subprocess.run(["git", "check-ignore", "-q", "--no-index", name], cwd=root, timeout=20)
            self.assertEqual(result.returncode, 0, f"{name} is not ignored by .gitignore")


if __name__ == "__main__":
    unittest.main()
