"""Bible translations stored on the service (offline), and their import.

A translation is one JSON file in the data folder's ``bibles/``:

    {"id": "deu1912", "name": "Lutherbibel 1912", "abbreviation": "L1912",
     "license": "Public Domain", "source": "...",
     "books": {"GEN": [["Am Anfang schuf Gott ...", ...], ...], ...}}

books: USFM code -> chapters -> verses (index 0 = chapter 1 / verse 1; ""
for a verse the translation leaves out). Imported from USFM (a .zip of
book files, e.g. eBible.org), VPL ("GEN 1:1 text" lines) or Zefania XML.
"""

from __future__ import annotations

import io
import json
import logging
import re
import threading
import zipfile
from pathlib import Path
from typing import Dict, List, NamedTuple, Optional
from xml.etree import ElementTree

from ..jsonstore import write_json_atomic
from .books import BOOKS, BY_CODE, ORDER
from .errors import BibleError
from .parse import END, Reference

log = logging.getLogger("mixer.bible")

TRANSLATION_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
MAX_IMPORT_BYTES = 40 * 1024 * 1024
MAX_VERSES_SHOWN = 200   # one passage (a long chapter range is refused, not cut)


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
        verses = sum(len(chapter) for chapters in self.books.values() for chapter in chapters)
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
            if span.c1 > len(chapters) or span.c2 > len(chapters):
                raise BibleError(f"{book.name} hat {len(chapters)} Kapitel")
            for chapter in range(span.c1, span.c2 + 1):
                verses = chapters[chapter - 1]
                first = span.v1 if chapter == span.c1 and span.v1 is not None else 1
                last = span.v2 if chapter == span.c2 and span.v2 is not None else len(verses)
                if first > len(verses):
                    raise BibleError(f"{book.name} {chapter} hat {len(verses)} Verse")
                if last > len(verses) and last != END:
                    raise BibleError(f"{book.name} {chapter} hat {len(verses)} Verse")
                for number in range(first, min(last, len(verses)) + 1):
                    text = verses[number - 1]
                    if text:
                        out.append(Verse(chapter, number, text))
                if len(out) > MAX_VERSES_SHOWN:
                    raise BibleError(f"Zu viele Verse auf einmal (höchstens {MAX_VERSES_SHOWN})")
        if not out:
            raise BibleError(f"{reference.label}: keine Verse in {self.name}")
        return out


class Library:
    """The translations in ``folder`` (loaded on first use, kept in memory)."""

    def __init__(self, folder: Path) -> None:
        self.folder = folder
        self._lock = threading.Lock()
        self._loaded: Dict[str, Translation] = {}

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
        out = []
        if not self.folder.is_dir():
            return out
        for path in sorted(self.folder.glob("*.json")):
            try:
                out.append(self.get(path.stem).info())
            except BibleError as exc:
                log.error("Bible translation %s unusable: %s", path.name, exc)
        return out

    def get(self, translation_id: str) -> Translation:
        with self._lock:
            cached = self._loaded.get(translation_id)
            if cached is not None:
                return cached
            path = self._path(translation_id)
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                translation = Translation(_checked(data))
            except FileNotFoundError as exc:
                raise BibleError(f"Übersetzung {translation_id} ist nicht installiert") from exc
            except (OSError, ValueError, KeyError, TypeError) as exc:
                raise BibleError(f"Übersetzung {translation_id} ist beschädigt: {exc}") from exc
            self._loaded[translation_id] = translation
            return translation

    def save(self, data: dict) -> dict:
        data = _checked(data)
        path = self._path(data["id"])
        self.folder.mkdir(parents=True, exist_ok=True)
        write_json_atomic(path, data)
        with self._lock:
            self._loaded.pop(data["id"], None)
        log.info("Bible translation %s (%s) installed", data["id"], data.get("name"))
        return self.get(data["id"]).info()

    def delete(self, translation_id: str) -> None:
        path = self._path(translation_id)
        with self._lock:
            self._loaded.pop(translation_id, None)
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
