"""Convert BibleShow translations (.bib) into the service's own format.

    cd mixer_mute_service
    python -m tools.convert_bibleshow ~/Bibles --out /some/folder/outside/the/repo

A BibleShow .bib is a Microsoft Access 2000 (Jet 4) database with the
tables ``Bible(ID, Book, Chapter, Verse, Scripture, Sync)`` and
``Info(Parameter, Value)`` (BibleFullName, Copyright ...). It is read with
tools/jet_reader.py (pure Python, nothing to install; the service and the
PC never read Access). Every .bib becomes ``<id>.json`` in --out, plus
``bibles-bundle.zip`` with all of them and ``report.txt`` (notes and the
verse counts compared with KJV1769).

Cleaned from the text: HTML (<p>, <br>, <i>, <span class='Isus'> for the
words of Jesus), footnote markers (``*``, NGÜ's ``|ba``), NGÜ's marks
around added words (´Diener`), a space before a comma ("tausend ,").
NLB's inner quotes `Männin´ become ›Männin‹. Kept: square brackets (words
the translators added, printed so), ". . ." and "– ,"; ``{...}`` notes
become ``(...)``. Books
after the 66 (EÜ and Luther 2017 have the Apocrypha) are skipped.

Install on the PC: Bibel -> Einstellungen... -> Übersetzung importieren...
(on the service PC itself; the bundle installs all at once), or copy the
.json files into the folder ``bibles`` next to config.yaml.

Bible texts are licensed: --out must lie outside the repository (it is
PUBLIC), and nothing here is ever committed (tests/test_no_bible_data.py).
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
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
from tools.jet_reader import JetDatabase, JetError  # noqa: E402

# A few chapter counts that every Protestant-order numbering has: a .bib
# whose books do not match is refused instead of filed under wrong names.
_ANCHORS = {1: 50, 19: 150, 23: 66, 40: 28, 43: 21, 45: 16, 66: 22}
_BREAK_RE = re.compile(r"</?(?:p|br|div|h\d)\b[^<>]{0,200}>", re.IGNORECASE)   # a line or paragraph: a space
_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9]{0,15}(?:\s[^<>]{0,200})?/?>")     # inline (<i>, <span>): nothing
_NOTE_MARK_RE = re.compile(r"\s*\*+|\|[a-z]{1,3}\b")       # footnote markers: Gott* / Wasser** / Erde *. / ‹|ba
_ADDED_RE = re.compile(r"(?<!\w)´([^´`]{1,60}?)[`´]")                  # NGÜ: ´Diener` = a word added for sense
_INNER_QUOTE_RE = re.compile(r"`([^´`]{1,300})´")             # NLB: »… `Männin´ …« = inner quotes
_STRONG_RE = re.compile(r"\b\w*>-[HG]\d+\s*|(?<=\w)#")          # Strong's numbers left in ELB1905 (Ri 6,31)
_SPACE_BEFORE_RE = re.compile(r"(?<=\w)\s+([,;:!?]|\.(?!\s?\.))")  # "tausend ," (but ". . ." and "– ," stay)
_BRACE_RE = re.compile(r"\{([^{}]{1,200})\}")                # {Zahl unsicher}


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


def quote_style(texts: Iterable[str]) -> str:
    """Which of ´ and ` opens a pair in this translation: "´" (NGÜ: added
    words) or "`" (NLB: inner quotes), by which one more often starts a word."""
    acute = backtick = 0
    for text in texts:
        acute += len(re.findall(r"´\w", text or ""))
        backtick += len(re.findall(r"`\w", text or ""))
    return "`" if backtick > acute else "´"


def clean(text: str, opening: str = "´") -> str:
    """A verse's text without markup, footnote markers and double spaces."""
    text = _BREAK_RE.sub(" ", text or "")
    text = _TAG_RE.sub("", text)
    text = html.unescape(text)
    text = _NOTE_MARK_RE.sub("", text)
    text = _STRONG_RE.sub("", text)
    text = _BRACE_RE.sub(r"(\1)", text)
    if opening == "`":   # NLB: ` always opens, ´ closes (also across verses)
        text = _INNER_QUOTE_RE.sub(r"›\1‹", text)
        text = re.sub(r"(?<!\w)`|`(?=\w)", "›", text)
        text = re.sub(r"(?<!\w)´|´(?!\w)", "‹", text)
    else:                # NGÜ: ´Diener` marks words added for sense (some typed ´a´, `a´ or inside a word)
        text = _ADDED_RE.sub(r"\1", text)
        text = re.sub(r"(?<!\w)`([^´`]{1,60}?)´(?!\w)", r"\1", text)
        text = re.sub(r"(?<!\w)[´`](?=\w)", "", text)
    text = re.sub(r"(?<=\w)[´`](?=\w)|(?<=[sxzß])[´`]", "’", text)   # apostrophes: "bin´s", "Kores`,"
    text = re.sub(r"[´`]", "", text)                                   # anything left is a marker
    text = " ".join(text.split())
    return _SPACE_BEFORE_RE.sub(r"\1", text)


def convert(rows: Iterable[Tuple[int, int, int, str]], meta: dict) -> Tuple[dict, List[str]]:
    """(book number, chapter, verse, text) rows -> a translation and notes."""
    numbered: Dict[int, Dict[int, Dict[int, str]]] = {}
    notes: List[str] = []
    rows = list(rows)
    opening = quote_style(text for _, _, _, text in rows)
    for book, chapter, verse, text in rows:
        verses = numbered.setdefault(book, {}).setdefault(chapter, {})
        if verse in verses:   # LUT2017: two rows for Est 13,7 (additions to Esther): keep both
            verses[verse] = f"{verses[verse]} {text}"
            name = BOOKS[book - 1].code if 1 <= book <= len(BOOKS) else f"Buch {book}"
            notes.append(f"{name} {chapter},{verse}: zweimal in der Datei, beide Texte übernommen")
        else:
            verses[verse] = text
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
            heading = clean(verses.get(0, ""), opening)
            if heading:
                notes.append(f"{code} {chapter},0 (Überschrift) vor Vers 1 gesetzt")
            texts: List[str] = []
            for verse in range(1, max(verses) + 1):
                text = clean(verses.get(verse, ""), opening)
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


# -- reading the .bib ------------------------------------------------------------------

def read_bib(path: Path) -> Tuple[List[Tuple[int, int, int, str]], dict]:
    """The verse rows and the Info table (Parameter -> Value) of a .bib."""
    try:
        db = JetDatabase(path)
        rows = [(row["Book"], row["Chapter"], row["Verse"], row.get("Scripture") or "")
                for row in db.rows(db.table("Bible"))
                if isinstance(row.get("Book"), int) and isinstance(row.get("Chapter"), int)
                and isinstance(row.get("Verse"), int)]
        try:
            info = {str(row.get("Parameter") or ""): str(row.get("Value") or "") for row in db.rows(db.table("Info"))}
        except JetError:
            info = {}
    except (JetError, KeyError) as exc:
        raise ConvertError(f"{path.name}: {exc}") from exc
    return rows, info


def meta_for(path: Path, info: dict) -> dict:
    stem = unicodedata.normalize("NFC", path.stem)
    lowered = {str(k).lower(): (v or "").strip() for k, v in info.items()}
    name = next((lowered[k] for k in ("biblefullname", "title", "name") if lowered.get(k)), stem)
    license = next((lowered[k] for k in ("copyright", "license", "licence") if lowered.get(k)), "")
    return {"id": translation_id(stem), "name": name[:80], "abbreviation": stem[:20],
            "license": license[:200], "source": f"BibleShow {path.name}"}


def _inside_repo(folder: Path) -> bool:
    """True inside this repository or any git working tree. Asks the file
    system and git, not the spelling: on macOS "~/desktop/claude mixer" is
    the same folder as "~/Desktop/Claude Mixer"."""
    existing = Path(os.path.abspath(folder))
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent   # --out may not exist yet
    root = PROJECT.parent
    for candidate in (existing, *existing.parents):
        try:
            if os.path.samefile(candidate, root):
                return True
        except OSError:
            pass
    try:
        answer = subprocess.run(["git", "-C", str(existing), "rev-parse", "--show-toplevel"],
                                capture_output=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return False   # no git: the check above still holds
    return answer.returncode == 0


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("inputs", nargs="+", type=Path, help=".bib files or folders with .bib files")
    parser.add_argument("--out", type=Path, required=True, help="output folder, OUTSIDE the repository")
    parser.add_argument("--reference", default="kjv1769", help="ID whose verse counts the others are compared with")
    args = parser.parse_args(argv)
    if _inside_repo(args.out):
        parser.error("--out lies inside a git repository; Bible texts must never be committed")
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
