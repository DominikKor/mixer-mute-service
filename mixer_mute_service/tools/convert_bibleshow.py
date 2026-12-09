"""Convert BibleShow translations (.bib) into the service's own format.

    cd mixer_mute_service
    python -m tools.convert_bibleshow ~/Bibles --out /some/folder/outside/the/repo

A BibleShow .bib is a Microsoft Access (Jet 4) database with the table
``Bible(Book, Chapter, Verse, Scripture, Sync)``. It is read with
``mdb-export`` (mdbtools, on the Mac that converts; the service and the PC
never read Access). Every .bib becomes ``<id>.json`` in --out, plus
``bibles-bundle.zip`` with all of them and ``report.txt`` (verse counts
compared with the books table and with each other).

Install on the PC: Bibel -> Einstellungen... -> Übersetzung importieren...
(on the service PC itself; the bundle installs all at once), or copy the
.json files into the folder ``bibles`` next to config.yaml.

Bible texts are licensed: --out must lie outside the repository (it is
PUBLIC), and nothing here is ever committed (tests/test_no_bible_data.py).
"""

from __future__ import annotations

import argparse
import csv
import html
import io
import json
import re
import shutil
import subprocess
import sys
import unicodedata
import zipfile
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

PROJECT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT))

from app.bible.books import BOOKS  # noqa: E402
from app.bible.store import TRANSLATION_ID_RE, _checked  # noqa: E402

# A few chapter counts that every Protestant-order numbering has: a .bib
# whose books do not match is refused instead of filed under wrong names.
_ANCHORS = {1: 50, 19: 150, 23: 66, 40: 28, 43: 21, 45: 16, 66: 22}
_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]{0,15}(?:\s[^<>]{0,200})?/?>")
_BRACKET_NOTE_RE = re.compile(r"\{[^{}]{0,400}\}")   # {footnote} markers in some exports


class ConvertError(Exception):
    pass


def translation_id(stem: str) -> str:
    """"SCH2000" -> "sch2000", "NGÜ2011" -> "ngue2011"."""
    text = unicodedata.normalize("NFC", stem).lower()
    for a, b in (("ä", "ae"), ("ö", "oe"), ("ü", "ue"), ("ß", "ss")):
        text = text.replace(a, b)
    text = re.sub(r"[^a-z0-9_-]+", "-", text).strip("-")[:40]
    if not TRANSLATION_ID_RE.match(text):
        raise ConvertError(f"{stem}: no usable ID")
    return text


def clean(text: str) -> str:
    """A verse's text without markup, footnote markers and double spaces."""
    text = _TAG_RE.sub(" ", text or "")
    text = _BRACKET_NOTE_RE.sub(" ", text)
    text = html.unescape(text)
    return " ".join(text.split())


def convert(rows: Iterable[Tuple[int, int, int, str]], meta: dict) -> Tuple[dict, List[str]]:
    """(book number, chapter, verse, text) rows -> a translation and notes."""
    numbered: Dict[int, Dict[int, Dict[int, str]]] = {}
    notes: List[str] = []
    for book, chapter, verse, text in rows:
        numbered.setdefault(book, {}).setdefault(chapter, {})[verse] = text
    for number, chapters in sorted(numbered.items()):
        if not 1 <= number <= len(BOOKS):
            notes.append(f"Buch {number} übersprungen ({len(chapters)} Kapitel; nicht im protestantischen Kanon)")
    for number, expected in _ANCHORS.items():
        have = len([c for c in numbered.get(number, {}) if c >= 1])
        if have and have != expected:
            raise ConvertError(f"Buch {number} hat {have} Kapitel, erwartet {expected} "
                               f"({BOOKS[number - 1].name}): andere Buchnummern?")
    if sum(1 for n in _ANCHORS if numbered.get(n)) < 3:
        raise ConvertError("zu wenige bekannte Bücher gefunden: keine Bibel?")
    books: Dict[str, List[List[str]]] = {}
    for number in range(1, len(BOOKS) + 1):
        chapters = numbered.get(number)
        if not chapters:
            continue
        code = BOOKS[number - 1].code
        out: List[List[str]] = []
        for chapter in range(1, max(chapters) + 1):
            verses = chapters.get(chapter, {})
            if not verses:
                notes.append(f"{code} {chapter}: Kapitel fehlt")
                out.append([])
                continue
            heading = clean(verses.get(0, ""))
            if heading:
                notes.append(f"{code} {chapter},0 (Überschrift) vor Vers 1 gesetzt")
            texts: List[str] = []
            for verse in range(1, max(verses) + 1):
                text = clean(verses.get(verse, ""))
                if verse == 1 and heading:
                    text = f"{heading} {text}".strip()
                texts.append(text)
            gaps = [str(v + 1) for v, text in enumerate(texts) if not text]
            if gaps:
                notes.append(f"{code} {chapter}: ohne Text: Vers {', '.join(gaps)}")
            out.append(texts)
        books[code] = out
    translation = _checked({**meta, "books": books})
    return translation, notes


def verse_counts(translation: dict) -> Dict[str, List[int]]:
    return {code: [len(chapter) for chapter in chapters] for code, chapters in translation["books"].items()}


def compare(counts: Dict[str, List[int]], reference: Dict[str, List[int]], name: str) -> List[str]:
    """Differences in chapters and verses per chapter against ``reference``."""
    out = []
    for book in BOOKS:
        mine, theirs = counts.get(book.code), reference.get(book.code)
        if mine is None or theirs is None:
            if mine != theirs:
                out.append(f"{book.code}: {'fehlt' if mine is None else 'nur hier'} (gegenüber {name})")
            continue
        if len(mine) != len(theirs):
            out.append(f"{book.code}: {len(mine)} Kapitel, {name} {len(theirs)}")
        for index, (a, b) in enumerate(zip(mine, theirs), start=1):
            if a != b:
                out.append(f"{book.code} {index}: {a} Verse, {name} {b}")
    return out


# -- reading the .bib (mdbtools) ------------------------------------------------------

def mdb_table(path: Path, table: str) -> List[dict]:
    tool = shutil.which("mdb-export")
    if not tool:
        raise ConvertError("mdb-export fehlt (brew install mdbtools)")
    try:
        result = subprocess.run([tool, str(path), table], capture_output=True, timeout=300, check=True)
    except subprocess.CalledProcessError as exc:
        raise ConvertError(f"{path.name}: Tabelle {table} nicht lesbar: {exc.stderr.decode(errors='replace')[:200]}")
    return list(csv.DictReader(io.StringIO(result.stdout.decode("utf-8"))))


def read_bib(path: Path) -> Tuple[List[Tuple[int, int, int, str]], dict]:
    rows = []
    for row in mdb_table(path, "Bible"):
        try:
            rows.append((int(row["Book"]), int(row["Chapter"]), int(row["Verse"]), row.get("Scripture") or ""))
        except (KeyError, TypeError, ValueError):
            continue
    try:
        info = mdb_table(path, "Info")
    except ConvertError:
        info = []
    return rows, (info[0] if info else {})


def meta_for(path: Path, info: dict) -> dict:
    stem = unicodedata.normalize("NFC", path.stem)
    lowered = {str(k).lower(): (v or "").strip() for k, v in info.items()}
    name = next((lowered[k] for k in ("title", "name", "description", "bible", "version") if lowered.get(k)), stem)
    license = next((lowered[k] for k in ("copyright", "license", "licence") if lowered.get(k)), "")
    return {"id": translation_id(stem), "name": name[:80], "abbreviation": stem[:20],
            "license": license[:200], "source": f"BibleShow {path.name}"}


def _inside_repo(folder: Path) -> bool:
    root = PROJECT.parent.resolve()
    folder = folder.resolve()
    return folder == root or root in folder.parents


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("inputs", nargs="+", type=Path, help=".bib files or folders with .bib files")
    parser.add_argument("--out", type=Path, required=True, help="output folder, OUTSIDE the repository")
    parser.add_argument("--reference", default="kjv1769", help="ID whose verse counts the others are compared with")
    args = parser.parse_args(argv)
    if _inside_repo(args.out):
        parser.error("--out lies inside the repository; Bible texts must never be committed")
    files = sorted({p for i in args.inputs for p in ([i] if i.is_file() else i.glob("*.bib"))})
    if not files:
        parser.error("no .bib files")
    args.out.mkdir(parents=True, exist_ok=True)
    report: List[str] = []
    counts: Dict[str, Dict[str, List[int]]] = {}
    written: List[Path] = []
    for path in files:
        try:
            rows, info = read_bib(path)
            translation, notes = convert(rows, meta_for(path, info))
        except ConvertError as exc:
            report.append(f"## {path.name}: NICHT umgewandelt: {exc}")
            print(f"{path.name}: {exc}", file=sys.stderr)
            continue
        target = args.out / f"{translation['id']}.json"
        target.write_text(json.dumps(translation, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
        written.append(target)
        counts[translation["id"]] = verse_counts(translation)
        verses = sum(1 for c in translation["books"].values() for ch in c for v in ch if v)
        report.append(f"## {translation['id']}: {translation['name']} ({translation['abbreviation']}), "
                      f"{len(translation['books'])} Bücher, {verses} Verse, {target.stat().st_size // 1024} KB")
        report.extend(f"- {note}" for note in notes)
        print(f"{path.name} -> {target.name}: {len(translation['books'])} books, {verses} verses")
    reference = counts.get(args.reference)
    if reference is not None:
        report.append(f"\n# Verszahlen gegenüber {args.reference}")
        for translation_id_, mine in sorted(counts.items()):
            if translation_id_ != args.reference:
                diff = compare(mine, reference, args.reference)
                report.append(f"## {translation_id_}: {len(diff)} Unterschiede")
                report.extend(f"- {line}" for line in diff)
    if written:
        bundle = args.out / "bibles-bundle.zip"
        with zipfile.ZipFile(bundle, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
            for path in written:
                archive.write(path, path.name)
        print(f"{bundle} ({bundle.stat().st_size // 1024} KB, {len(written)} translations)")
    (args.out / "report.txt").write_text("\n".join(report) + "\n", encoding="utf-8")
    print(f"{args.out / 'report.txt'}")
    return 0 if len(written) == len(files) else 1


if __name__ == "__main__":
    sys.exit(main())
