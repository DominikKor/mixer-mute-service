"""Bible translations stored on the service (offline), and their import.

A translation is one JSON file in the data folder's ``bibles/``:

    {"id": "deu1912", "name": "Lutherbibel 1912", "abbreviation": "L1912",
     "license": "Public Domain", "source": "...",
     "books": {"GEN": [["Am Anfang schuf Gott ...", ...], ...], ...}}

books: USFM code -> chapters -> verses (index 0 = chapter 1 / verse 1; ""
for a verse the translation leaves out). Imported from USFM (a .zip of
book files, e.g. eBible.org), VPL ("GEN 1:1 text" lines) or Zefania XML,
or as such a JSON file (one, or several in a .zip), e.g. converted from
BibleShow with tools/convert_bibleshow.py. The files can also simply be
copied into ``bibles/``.

Bible texts are licensed: they live only in the data folder of the PC,
never in the repository or the release (tests/test_no_bible_data.py).
"""

from __future__ import annotations

import io
import json
import logging
import re
import threading
import zipfile
from pathlib import Path
from collections import OrderedDict
from typing import Dict, List, NamedTuple, Optional, Tuple
from xml.etree import ElementTree

from ..jsonstore import write_json_atomic
from .books import BOOKS, BY_CODE, ORDER
from .errors import BibleError
from .parse import END, Reference

log = logging.getLogger("mixer.bible")

TRANSLATION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MAX_IMPORT_BYTES = 40 * 1024 * 1024
MAX_VERSES_SHOWN = 200   # one passage (a long chapter range is refused, not cut)
DEFAULT_TRANSLATION = "sch2000"   # Schlachter 2000, when nothing is chosen
MERGED_BACK = 4          # how far a merged verse's text may lie before it
# Verses that most modern translations leave out (not in the oldest
# manuscripts): empty there on purpose, never "merged" into the verse before.
OMITTED = {("MAT", 17, 21), ("MAT", 18, 11), ("MAT", 23, 14), ("MRK", 7, 16), ("MRK", 9, 44), ("MRK", 9, 46),
           ("MRK", 11, 26), ("MRK", 15, 28), ("LUK", 17, 36), ("LUK", 23, 17), ("JHN", 5, 4), ("ACT", 8, 37),
           ("ACT", 15, 34), ("ACT", 24, 7), ("ACT", 28, 29), ("ROM", 16, 24)}
KEEP_LOADED = 2          # translations kept in memory (about 30 MB each)


class Verse(NamedTuple):
    chapter: int
    verse: Optional[int]   # None: an API text without verse numbers
    text: str


class Translation:
    def __init__(self, data: dict) -> None:
        self.id: str = data["id"]
        self.name: str = data.get("name") or data["id"]
        self.abbreviation: str = data.get("abbreviation") or ""
        self.license: str = data.get("license") or ""
        self.source: str = data.get("source") or ""
        self.books: Dict[str, List[List[str]]] = data["books"]

    def info(self) -> dict:
        verses = sum(1 for chapters in self.books.values() for chapter in chapters for verse in chapter if verse)
        return {"id": self.id, "name": self.name, "abbreviation": self.abbreviation,
                "license": self.license, "source": self.source, "books": len(self.books), "verses": verses}

    def chapters(self, code: str) -> List[List[str]]:
        chapters = self.books.get(code)
        if not chapters:
            raise BibleError(f"{BY_CODE[code].name} fehlt in {self.name}")
        return chapters

    def resolve(self, reference: Reference) -> List[Verse]:
        """The verses of a reference, checked against this translation's
        chapters and verses ("Johannes hat 21 Kapitel")."""
        book = reference.book
        chapters = self.chapters(book.code)
        out: List[Verse] = []
        for span in reference.spans:
            if min(span.c1, span.c2) < 1 or any(v is not None and v < 1 for v in (span.v1, span.v2)):   # never index from the end
                raise BibleError(f"Kapitel und Verse beginnen bei 1: „{reference.source}“")
            if span.c1 > len(chapters) or span.c2 > len(chapters):
                raise BibleError(f"{book.name} hat {len(chapters)} Kapitel")
            for chapter in range(span.c1, span.c2 + 1):
                verses = chapters[chapter - 1]
                first = span.v1 if chapter == span.c1 and span.v1 is not None else 1
                last = span.v2 if chapter == span.c2 and span.v2 is not None else len(verses)
                if first > len(verses):
                    raise BibleError(f"{book.name} {chapter} hat {len(verses)} Verse")
                if last > len(verses) and last != END and not span.follow:   # "36f" in a chapter of 36: just 36
                    raise BibleError(f"{book.name} {chapter} hat {len(verses)} Verse")
                # Merged verses (Hoffnung für alle keeps the text of "2-3" at 2,
                # 3 is empty): a range starting on an empty verse starts at the
                # verse holding its text, at most MERGED_BACK verses before.
                if not verses[first - 1] and (book.code, chapter, first) not in OMITTED:
                    back = first - 1
                    while back >= max(1, first - MERGED_BACK) and not verses[back - 1]:
                        back -= 1
                    if back >= max(1, first - MERGED_BACK) and (chapter, back) not in {(v.chapter, v.verse) for v in out}:
                        first = back
                for number in range(first, min(last, len(verses)) + 1):
                    text = verses[number - 1]
                    if text:
                        out.append(Verse(chapter, number, text))
                if len(out) > MAX_VERSES_SHOWN:
                    raise BibleError(f"Zu viele Verse auf einmal (höchstens {MAX_VERSES_SHOWN})")
        if not out:
            span = reference.spans[0]
            if len(reference.spans) == 1 and span.c1 == span.c2 and span.v1 is not None and span.v1 == span.v2:
                note = " (fehlt in den ältesten Handschriften)" if (book.code, span.c1, span.v1) in OMITTED else ""
                raise BibleError(f"{reference.label} steht nicht in {self.name}{note}")
            raise BibleError(f"{reference.label}: keine Verse in {self.name}")
        return out


class Library:
    """The translations in ``folder``. A translation is loaded on first use
    and the last KEEP_LOADED stay in memory; the list reads each file once
    (again only when it changes) and keeps just its info."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()
        self._loaded: "OrderedDict[str, Translation]" = OrderedDict()
        self._infos: Dict[str, Tuple[Tuple[int, int], Optional[dict]]] = {}   # None: unusable

    def _path(self, translation_id: str) -> Path:
        if not TRANSLATION_ID_RE.match(translation_id):
            raise BibleError("Ungültige Übersetzungs-ID")
        return self.folder / f"{translation_id}.json"

    def ids(self) -> List[str]:
        """The installed translations by file name only (nothing is read)."""
        if not self.folder.is_dir():
            return []
        return sorted(p.stem for p in self.folder.glob("*.json") if TRANSLATION_ID_RE.match(p.stem))

    def list(self) -> List[dict]:
        """Info of every usable translation, by name. A broken file is left
        out and said once in the log (again only when it changes)."""
        out = []
        for translation_id in self.ids():
            path = self._path(translation_id)
            try:
                stat = path.stat()
            except OSError:
                continue
            stamp = (stat.st_mtime_ns, stat.st_size)
            known = self._infos.get(translation_id)
            if known is None or known[0] != stamp:
                with self._lock:
                    loaded = self._loaded.get(translation_id) if known is None else None
                    if known is not None:
                        self._loaded.pop(translation_id, None)   # the file changed
                try:
                    info = (loaded or self._read(path)).info()
                except BibleError as exc:
                    info = None
                    log.error("Bible translation %s unusable, ignored: %s", path.name, exc)
                self._infos[translation_id] = (stamp, info)
            info = self._infos[translation_id][1]
            if info is not None:
                out.append(info)
        return sorted(out, key=lambda info: (info["name"].casefold(), info["id"]))

    def default_id(self) -> Optional[str]:
        """The translation used when none is chosen: Schlachter 2000, else the first."""
        listed = self.list()
        if any(info["id"] == DEFAULT_TRANSLATION for info in listed):
            return DEFAULT_TRANSLATION
        return listed[0]["id"] if listed else None

    def _read(self, path: Path) -> Translation:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            translation = Translation(_checked(data))
        except FileNotFoundError as exc:
            raise BibleError(f"Übersetzung {path.stem} ist nicht installiert") from exc
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise BibleError(f"Übersetzung {path.stem} ist beschädigt: {exc}") from exc
        if translation.id != path.stem:
            raise BibleError(f"{path.name}: die Datei hat die ID {translation.id}")
        return translation

    def get(self, translation_id: str) -> Translation:
        with self._lock:
            cached = self._loaded.get(translation_id)
            if cached is not None:
                self._loaded.move_to_end(translation_id)
                return cached
            translation = self._read(self._path(translation_id))
            self._loaded[translation_id] = translation
            while len(self._loaded) > KEEP_LOADED:
                self._loaded.popitem(last=False)
            return translation

    def save(self, data: dict) -> dict:
        data = _checked(data)
        path = self._path(data["id"])
        self.folder.mkdir(parents=True, exist_ok=True)
        # Compact: a whole Bible is 4-5 MB this way.
        write_json_atomic(path, data, indent=None, separators=(",", ":"), ensure_ascii=False)
        with self._lock:
            self._loaded.pop(data["id"], None)
        self._infos.pop(data["id"], None)
        log.info("Bible translation %s (%s) installed", data["id"], data.get("name"))
        return self.get(data["id"]).info()

    def delete(self, translation_id: str) -> None:
        path = self._path(translation_id)
        with self._lock:
            self._loaded.pop(translation_id, None)
        self._infos.pop(translation_id, None)
        try:
            path.unlink()
        except FileNotFoundError as exc:
            raise BibleError(f"Übersetzung {translation_id} ist nicht installiert") from exc


def _checked(data) -> dict:
    if not isinstance(data, dict) or not isinstance(data.get("id"), str) or not TRANSLATION_ID_RE.match(data["id"]):
        raise BibleError("Übersetzung ohne gültige ID (a-z, 0-9, - und _)")
    books = data.get("books")
    if not isinstance(books, dict) or not books:
        raise BibleError("Übersetzung ohne Bücher")
    for code, chapters in books.items():
        if code not in BY_CODE:
            raise BibleError(f"Unbekanntes Buch {code}")
        if not isinstance(chapters, list) or not all(
                isinstance(chapter, list) and all(isinstance(verse, str) for verse in chapter) for chapter in chapters):
            raise BibleError(f"{code}: Kapitel müssen Listen von Versen sein")
    for key in ("name", "abbreviation", "license", "source"):
        if key in data and not isinstance(data[key], str):
            raise BibleError(f"{key} muss Text sein")
    return data


# -- import ---------------------------------------------------------------------

def _put(books: dict, code: str, chapter: int, verse: int, text: str) -> None:
    text = " ".join(text.split())
    if not text or chapter < 1 or verse < 1 or chapter > 200 or verse > 200:
        return
    chapters = books.setdefault(code, [])
    while len(chapters) < chapter:
        chapters.append([])
    verses = chapters[chapter - 1]
    while len(verses) < verse:
        verses.append("")
    verses[verse - 1] = f"{verses[verse - 1]} {text}".strip() if verses[verse - 1] else text


# USFM markers whose content is not Bible text (notes, headings, book titles).
_USFM_NOTE_RE = re.compile(r"\\(f|fe|x|ef|ex)\s.*?\\\1\*", re.DOTALL)
_USFM_SKIP_LINE = re.compile(r"^\\(id|ide|h|toc\d?|mt\d?|mte\d?|ms\d?|mr|s\d?|sr|r|d|sp|cl|cp|rem|sts|restore|imt\d?|is\d?|ip|iot|io\d?|ie)\b")
_USFM_WORD_RE = re.compile(r"\\\+?w\s+([^\\|]*?)(?:\|[^\\]*?)?\\\+?w\*")
_USFM_MARKER_RE = re.compile(r"\\\+?[a-z]+\d?\*?")


def import_usfm(texts: Dict[str, str]) -> dict:
    """{file name: USFM text} -> books."""
    books: dict = {}
    for name, text in texts.items():
        m = re.search(r"\\id\s+([1-3A-Z]{3})", text)
        if not m or m.group(1) not in BY_CODE:
            continue  # front matter, glossary, apocrypha
        code = m.group(1)
        text = _USFM_NOTE_RE.sub("", text)
        text = _USFM_WORD_RE.sub(r"\1", text)
        chapter, verse, buffer = 0, 0, []

        def flush():
            if chapter and verse and buffer:
                _put(books, code, chapter, verse, " ".join(buffer))
            buffer.clear()

        for line in text.splitlines():
            line = line.strip()
            if not line or _USFM_SKIP_LINE.match(line):
                continue
            for piece in re.split(r"(?=\\[cv]\s)", line):
                cm = re.match(r"\\c\s+(\d+)", piece)
                vm = re.match(r"\\v\s+(\d+)(?:[-‐–]\d+)?\s*(.*)", piece, re.DOTALL)
                if cm:
                    flush()
                    chapter, verse = int(cm.group(1)), 0
                    continue
                if vm:
                    flush()
                    verse = int(vm.group(1))
                    piece = vm.group(2)
                cleaned = _USFM_MARKER_RE.sub(" ", piece).strip()
                if cleaned and verse:
                    buffer.append(cleaned)
        flush()
    return books


_VPL_RE = re.compile(r"^([1-3A-Z]{3})\s+(\d+):(\d+)\s+(.*)$")


def import_vpl(text: str) -> dict:
    """"GEN 1:1 Am Anfang ..." per line -> books."""
    books: dict = {}
    for line in text.splitlines():
        m = _VPL_RE.match(line.strip())
        if m and m.group(1) in BY_CODE:
            _put(books, m.group(1), int(m.group(2)), int(m.group(3)), m.group(4))
    return books


def import_zefania(data: bytes) -> dict:
    """Zefania XML (<BIBLEBOOK bnumber="43"><CHAPTER cnumber="3"><VERS vnumber="16">)."""
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError as exc:
        raise BibleError(f"XML nicht lesbar: {exc}") from exc
    books: dict = {}
    for book in root.iter("BIBLEBOOK"):
        try:
            number = int(book.get("bnumber", "0"))
        except ValueError:
            continue
        if not 1 <= number <= len(BOOKS):
            continue  # apocrypha (67+)
        code = BOOKS[number - 1].code
        for chapter in book.iter("CHAPTER"):
            for verse in chapter.iter("VERS"):
                text = _zefania_text(verse)
                try:
                    _put(books, code, int(chapter.get("cnumber", "0")), int(verse.get("vnumber", "0")), text)
                except ValueError:
                    continue
    return books


def _zefania_text(element) -> str:
    """A verse's text without its notes (<NOTE>), with what follows them."""
    parts = [element.text or ""]
    for child in element:
        if child.tag != "NOTE":
            parts.append(_zefania_text(child))
        parts.append(child.tail or "")
    return "".join(parts)


def import_translations(name: str, data: bytes) -> List[dict]:
    """Whole translations (our JSON format, with id and name): one .json, or
    every .json in a .zip. [] when the upload is a text format instead."""
    if len(data) > MAX_IMPORT_BYTES:
        raise BibleError("Datei ist zu groß")
    lower = name.lower()
    if lower.endswith(".json"):
        return [_translation_json(name, data)]
    if not lower.endswith(".zip"):
        return []
    try:
        archive = zipfile.ZipFile(io.BytesIO(data))
    except zipfile.BadZipFile as exc:
        raise BibleError("ZIP-Datei nicht lesbar") from exc
    infos = [info for info in archive.infolist() if not info.is_dir() and info.filename.lower().endswith(".json")
             and not info.filename.startswith("__MACOSX")]
    if sum(info.file_size for info in infos) > 4 * MAX_IMPORT_BYTES:
        raise BibleError("ZIP-Inhalt ist zu groß")
    return [_translation_json(info.filename, archive.read(info)) for info in infos]


def _translation_json(name: str, data: bytes) -> dict:
    try:
        parsed = json.loads(data.decode("utf-8-sig"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise BibleError(f"{name}: kein gültiges JSON") from exc
    try:
        return _checked(parsed)
    except BibleError as exc:
        raise BibleError(f"{name}: {exc}") from exc


def import_file(name: str, data: bytes) -> dict:
    """books of an uploaded file: .zip (USFM or VPL inside), .usfm/.sfm, .txt (VPL), .xml (Zefania)."""
    if len(data) > MAX_IMPORT_BYTES:
        raise BibleError("Datei ist zu groß")
    lower = name.lower()
    if lower.endswith(".zip"):
        try:
            archive = zipfile.ZipFile(io.BytesIO(data))
        except zipfile.BadZipFile as exc:
            raise BibleError("ZIP-Datei nicht lesbar") from exc
        total = sum(info.file_size for info in archive.infolist())
        if total > 4 * MAX_IMPORT_BYTES:
            raise BibleError("ZIP-Inhalt ist zu groß")
        files = {info.filename: archive.read(info) for info in archive.infolist()
                 if not info.is_dir() and not info.filename.startswith("__MACOSX")}
        usfm = {n: _text(b) for n, b in files.items() if n.lower().endswith((".usfm", ".sfm"))}
        if usfm:
            books = import_usfm(usfm)
        else:
            vpl = [b for n, b in files.items() if n.lower().endswith(".txt") and "vpl" in n.lower()] or \
                  [b for n, b in files.items() if n.lower().endswith(".txt")]
            xml = [b for n, b in files.items() if n.lower().endswith(".xml")]
            if vpl:
                books = import_vpl("\n".join(_text(b) for b in vpl))
            elif xml:
                books = import_zefania(xml[0])
            else:
                raise BibleError("Im ZIP ist keine USFM-, VPL- oder Zefania-Datei")
    elif lower.endswith((".usfm", ".sfm")):
        books = import_usfm({name: _text(data)})
    elif lower.endswith(".xml"):
        books = import_zefania(data)
    elif lower.endswith(".txt"):
        books = import_vpl(_text(data))
    else:
        raise BibleError("Unbekanntes Format (.zip, .usfm, .xml oder .txt)")
    if not books:
        raise BibleError("Keine Bibeltexte in der Datei gefunden")
    return {code: books[code] for code in sorted(books, key=ORDER.get)}


def _text(data: bytes) -> str:
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")
