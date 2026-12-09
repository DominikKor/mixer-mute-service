"""German Bible references -> structured references.

    Joh 3,16            one verse
    Joh 3,16-18         verses (also "–", "bis")
    Joh 3,16–4,2        across chapters
    Röm 8,28.31-39      several parts of one chapter
    Joh 3,16f / 16ff    with the next verse / to the end of the chapter
    Ps 23, Ps 23-24     whole chapters
    Joh 3:16            English colon
    1. Kor 13,4-7; 15,1 several references; one without a book keeps the book before
    Jud 3               a one-chapter book: verse 3

References are separated by ";" or a line break. parse() only checks the
form; whether the chapter and verses exist is up to the translation
(app/bible/store.py), since German and English numbering differ (Joel,
Maleachi, the Psalm titles).
"""

from __future__ import annotations

import re
from typing import List, NamedTuple, Optional

from .books import Book, BookMatch, find_book
from .errors import BibleError

MAX_REFERENCES = 20
MAX_REFERENCE_LENGTH = 120
END = 10_000   # "ff": to the end of the chapter (cut by the translation)

# Books with a single chapter: "Jud 3" is verse 3.
SINGLE_CHAPTER = {"OBA", "PHM", "2JN", "3JN", "JUD"}


class Span(NamedTuple):
    """Chapter c1 verse v1 to chapter c2 verse v2; v1 None = from the
    chapter's start, v2 None = to the chapter's end."""
    c1: int
    v1: Optional[int]
    c2: int
    v2: Optional[int]
    follow: bool = False   # "16f": v2 is v1 + 1 only if the chapter has that verse


class Reference(NamedTuple):
    book: Book
    spans: tuple
    source: str      # as typed

    @property
    def label(self) -> str:
        """"Johannes 3,16–18", "Römer 8,28.31–39", "Psalm 23"."""
        text = format_spans(self.spans)
        if self.book.code in SINGLE_CHAPTER:
            text = text.replace("1,", "")   # "Judas 3", not "Judas 1,3"
        return f"{self.book.name} {text}"


def format_spans(spans) -> str:
    out = []
    chapter = None
    for span in spans:
        if span.v1 is None and span.v2 is None:
            text = f"{span.c1}" if span.c1 == span.c2 else f"{span.c1}–{span.c2}"
            chapter = None
        elif span.c1 == span.c2:
            verses = f"{span.v1}" if span.v1 == span.v2 else (
                f"{span.v1}ff" if span.v2 is None else f"{span.v1}f" if span.follow else f"{span.v1}–{span.v2}")
            if chapter == span.c1:
                out[-1] += "." + verses
                continue
            text = f"{span.c1},{verses}"
            chapter = span.c1
        else:
            text = f"{span.c1},{span.v1 or 1}–{span.c2},{span.v2}" if span.v2 is not None else f"{span.c1},{span.v1}–{span.c2}"
            chapter = None
        out.append(text)
    return "; ".join(out)


_DASH = r"\s*(?:-|–|—|bis)\s*"
_BOOK_RE = re.compile(r"^\s*((?:[1-3]|iii|ii|i)\s*\.?\s*)?([a-zäöüß][a-zäöüß.]*(?:\s+[a-zäöüß][a-zäöüß.]*)?)\s*(.*)$",
                      re.IGNORECASE)
_NUM = r"(\d{1,3})"


def split(value: str) -> List[str]:
    parts = []
    for line in value.replace("\r", "").split("\n"):
        parts.extend(part.strip() for part in line.split(";") if part.strip())
    return parts


def _book_error(name: str, match: BookMatch) -> BibleError:
    if match.candidates:
        names = ", ".join(book.name for book in match.candidates[:6])
        return BibleError(f"„{name.strip()}“ ist nicht eindeutig: {names}")
    return BibleError(f"Unbekanntes Buch: „{name.strip()}“")


def _spans(text: str, book: Book, source: str) -> tuple:
    """The chapter/verse part: "3,16-18", "3,16–4,2", "8,28.31-39", "23", "23-24".
    Every chapter and verse of every span starts at 1 ("Joh 0" is refused)."""
    spans = _parse_spans(text, book, source)
    for span in spans:
        if span.c1 < 1 or span.c2 < 1 or (span.v1 is not None and span.v1 < 1) or (span.v2 is not None and span.v2 < 1):
            raise BibleError(f"Kapitel und Verse beginnen bei 1: „{source}“")
    return spans


def _parse_spans(text: str, book: Book, source: str) -> tuple:
    text = re.sub(r"\s+", " ", text.strip()).replace(":", ",")
    text = re.sub(r"\s*\.$", "", text)              # "Joh 3,16f." (a sentence's dot)
    text = re.sub(r"^(\d+) (?=\d)", r"\1,", text)   # typed quickly: "Joh 3 16" is "Joh 3,16"
    if not text:
        raise BibleError(f"Kapitel fehlt: „{source}“")
    m = re.fullmatch(_NUM + _DASH + _NUM, text)   # chapters "23-24"
    if m and book.code not in SINGLE_CHAPTER:
        c1, c2 = int(m.group(1)), int(m.group(2))
        if c2 < c1:
            raise BibleError(f"Bereich rückwärts: „{source}“")
        return (Span(c1, None, c2, None),)
    m = re.fullmatch(_NUM, text)
    if m:
        number = int(m.group(1))
        if book.code in SINGLE_CHAPTER:
            return (Span(1, number, 1, number),)
        return (Span(number, None, number, None),)
    if book.code in SINGLE_CHAPTER and "," not in text:
        text = "1," + text   # "Jud 3-5"
    m = re.fullmatch(_NUM + r"\s*,\s*" + _NUM + _DASH + _NUM + r"\s*,\s*" + _NUM, text)   # "3,16-4,2"
    if m:
        c1, v1, c2, v2 = (int(g) for g in m.groups())
        if (c2, v2) < (c1, v1):
            raise BibleError(f"Bereich rückwärts: „{source}“")
        return (Span(c1, v1, c2, v2),)
    m = re.fullmatch(_NUM + r"\s*,\s*(.+)", text)
    if not m:
        raise BibleError(f"Kapitel und Vers nicht erkannt: „{source}“ (z. B. Joh 3,16-18)")
    chapter = int(m.group(1))
    spans = []
    for part in re.split(r"\s*[.]\s*|\s+(?:und|u\.)\s+", m.group(2)):
        part = part.strip()
        pm = re.fullmatch(_NUM + r"\s*(ff|f)?", part)
        if pm:
            verse = int(pm.group(1))
            last = {"f": verse + 1, "ff": None}.get(pm.group(2) or "", verse)
            spans.append(Span(chapter, verse, chapter, last, pm.group(2) == "f"))
            continue
        pm = re.fullmatch(_NUM + _DASH + _NUM, part)
        if pm:
            v1, v2 = int(pm.group(1)), int(pm.group(2))
            if v2 < v1:
                raise BibleError(f"Bereich rückwärts: „{source}“")
            spans.append(Span(chapter, v1, chapter, v2))
            continue
        pm = re.fullmatch(_NUM + _DASH + _NUM + r"\s*,\s*" + _NUM, part)   # "8,28.31-9,2" (rare)
        if pm:
            v1, c2, v2 = (int(g) for g in pm.groups())
            if c2 <= chapter:
                raise BibleError(f"Bereich rückwärts: „{source}“")
            spans.append(Span(chapter, v1, c2, v2))
            continue
        raise BibleError(f"Vers nicht erkannt: „{part}“ in „{source}“")
    return tuple(spans)


def parse_one(text: str, previous: Optional[Book] = None) -> Reference:
    source = text.strip()
    if len(source) > MAX_REFERENCE_LENGTH:
        raise BibleError("Bibelstelle ist zu lang")
    if re.match(r"^\s*\d+\s*[,:]", source) or re.fullmatch(r"\s*\d+\s*(?:-\s*\d+)?\s*", source):
        if previous is None:
            raise BibleError(f"Buch fehlt: „{source}“")
        return Reference(previous, _spans(source, previous, source), source)
    m = _BOOK_RE.match(source)
    if not m:
        raise BibleError(f"Bibelstelle nicht erkannt: „{source}“ (z. B. Joh 3,16-18)")
    number, name, rest = m.group(1) or "", m.group(2), m.group(3)
    # "Hohes Lied 2" / "1. Kor 13": a second word is part of the name only if it is not the chapter.
    match = find_book(number + name)
    if match.book is None and " " in name:
        first, second = name.split(None, 1)
        match_first = find_book(number + first)
        if match_first.book is not None:
            match, rest = match_first, f"{second} {rest}".strip()
    if match.book is None:
        raise _book_error(number + name, match)
    return Reference(match.book, _spans(rest, match.book, source), source)


def parse(value: str) -> List[Reference]:
    """All references of a field (";" or line separated). BibleError with a
    reason the operator understands for the first one that is wrong."""
    parts = split(value or "")
    if not parts:
        raise BibleError("Keine Bibelstelle angegeben")
    if len(parts) > MAX_REFERENCES:
        raise BibleError(f"Höchstens {MAX_REFERENCES} Bibelstellen auf einmal")
    references: List[Reference] = []
    for part in parts:
        references.append(parse_one(part, references[-1].book if references else None))
    return references
