"""A passage split into pages that fit the lower third (or a full slide).

Pages break between verses; a verse longer than a page breaks after a
sentence (or, failing that, a comma or a word). Each page carries its own
label ("Johannes 3,16–17") so the viewer always knows where the text is,
and a page of a reference that needs several says which one it is (1/2).
"""

from __future__ import annotations

import re
from typing import List, Optional

from .parse import SINGLE_CHAPTER, Reference
from .store import Verse

# Characters per page. Lower third: about three lines of 48 px text on a
# 1920 px wide picture; full slide: a beamer slide at the song size.
BUDGETS = {"lower": 230, "full": 520}
MIN_PIECE = 40   # never split a verse into a scrap shorter than this


def _pieces(text: str, budget: int) -> List[str]:
    """A verse text in pieces of at most budget characters."""
    if len(text) <= budget:
        return [text]
    pieces, rest = [], text
    while len(rest) > budget:
        window = rest[:budget + 1]
        cut = -1
        for pattern in (r"[.!?;:»«“”\"]\s", r"[,–—-]\s", r"\s"):
            spots = [m.end() for m in re.finditer(pattern, window) if m.end() >= MIN_PIECE]
            if spots:
                cut = spots[-1]
                break
        if cut <= 0:
            cut = budget
        pieces.append(rest[:cut].strip())
        rest = rest[cut:].strip()
    if rest:
        pieces.append(rest)
    return pieces


def _label(reference: Reference, verses: List[dict]) -> str:
    numbered = [v for v in verses if v.get("v") is not None]
    if not numbered:
        return reference.label
    first, last = numbered[0], numbered[-1]
    name = reference.book.name
    if first["c"] == last["c"]:
        span = f"{first['v']}" if first["v"] == last["v"] else f"{first['v']}–{last['v']}"
        return f"{name} {span}" if reference.book.code in SINGLE_CHAPTER else f"{name} {first['c']},{span}"
    return f"{name} {first['c']},{first['v']}–{last['c']},{last['v']}"


def _pack(entries: List[dict], cap: int) -> List[List[dict]]:
    """Entries in order onto pages of at most cap characters (one entry may be more)."""
    pages: List[List[dict]] = []
    current: List[dict] = []
    size = 0
    for entry in entries:
        length = len(entry["text"]) + 4
        if current and size + length > cap:
            pages.append(current)
            current, size = [], 0
        current.append(entry)
        size += length
    if current:
        pages.append(current)
    return pages


def _balanced(entries: List[dict], budget: int) -> List[List[dict]]:
    """As few pages as the budget allows, as even as possible: not a full
    page and a scrap, but two of about the same length."""
    count = len(_pack(entries, budget))
    low = max(len(entry["text"]) + 4 for entry in entries)
    high = max(budget, low)
    while low < high:   # the smallest page size that still needs no more pages
        middle = (low + high) // 2
        if len(_pack(entries, middle)) <= count:
            high = middle
        else:
            low = middle + 1
    return _pack(entries, low)


def paginate(passages: List[tuple], layout: str = "lower") -> List[dict]:
    """[(Reference, [Verse])] -> pages:
    {"label", "reference", "verses": [{"c", "v", "n", "text", "cont"}], "part", "parts"}.
    "n" is None for an API text and for the continuation of a split verse
    ("cont": True), so the verse number shows only once."""
    budget = BUDGETS.get(layout, BUDGETS["lower"])
    pages: List[dict] = []
    for reference, verses in passages:
        entries = [{"c": verse.chapter, "v": verse.verse, "n": verse.verse if index == 0 else None,
                    "text": piece, "cont": index > 0}
                   for verse in verses for index, piece in enumerate(_pieces(verse.text, budget))]
        if not entries:
            continue
        own = _balanced(entries, budget)
        for part, page_verses in enumerate(own, 1):
            label = _label(reference, page_verses) if len(own) > 1 else reference.label
            pages.append({"label": label, "reference": reference.label, "verses": page_verses,
                          "part": part, "parts": len(own)})
    return pages


def page_text(page: dict, numbers: bool = True) -> str:
    """One page as plain text (display agents, tests)."""
    out = []
    for verse in page["verses"]:
        prefix = f"{verse['n']} " if numbers and verse.get("n") is not None else ""
        out.append(prefix + verse["text"])
    return " ".join(out)


def find_page(pages: List[dict], label: Optional[str]) -> int:
    for index, page in enumerate(pages):
        if page["label"] == label:
            return index
    return 0
