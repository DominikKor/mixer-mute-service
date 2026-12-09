"""Builds a tiny Access 2000 (Jet 4) file in memory for tests of
tools/jet_reader.py: the catalog (MSysObjects), a BibleShow-like "Bible"
and "Info" table, with invented verses. Never written into the
repository (Bible texts and .bib files must not be committed,
tests/test_no_bible_data.py); tests write it to a temporary folder.

Layout as described in mdbtools' HACKING notes (the reader's reference):
tests that pass here and on the real files agree on that layout.
"""

from __future__ import annotations

import struct
from typing import Dict, List, Optional, Sequence, Tuple

PAGE = 4096
LONG, INT, TEXT, MEMO = 4, 3, 10, 12


def header_page() -> bytes:
    page = bytearray(PAGE)
    page[0:4] = b"\x00\x01\x00\x00"
    page[4:19] = b"Standard Jet DB"
    page[0x14] = 1   # Jet 4
    return bytes(page)


def tdef_page(columns: Sequence[Tuple[str, int]], next_page: int = 0) -> bytes:
    """columns: (name, type) in order; fixed ones get offsets, the rest are variable."""
    page = bytearray(PAGE)
    page[0], page[1] = 0x02, 0x01
    struct.pack_into("<I", page, 4, next_page)
    struct.pack_into("<H", page, 45, len(columns))
    struct.pack_into("<I", page, 51, 0)   # no indexes
    offset, fixed_offset, var_index = 63, 0, 0
    sizes = {LONG: 4, INT: 2}
    for number, (name, col_type) in enumerate(columns):
        fixed = col_type in sizes
        page[offset] = col_type
        struct.pack_into("<H", page, offset + 5, number)
        struct.pack_into("<H", page, offset + 7, 0 if fixed else var_index)
        struct.pack_into("<H", page, offset + 9, number)
        page[offset + 15] = 0x01 if fixed else 0x00
        struct.pack_into("<H", page, offset + 21, fixed_offset if fixed else 0)
        struct.pack_into("<H", page, offset + 23, sizes.get(col_type, 0 if col_type == MEMO else 510))
        if fixed:
            fixed_offset += sizes[col_type]
        else:
            var_index += 1
        offset += 25
    for name, _ in columns:
        encoded = name.encode("utf-16-le")
        struct.pack_into("<H", page, offset, len(encoded))
        page[offset + 2:offset + 2 + len(encoded)] = encoded
        offset += 2 + len(encoded)
    return bytes(page)


def text(value: str, compressed: bool = False) -> bytes:
    if compressed and all(ord(ch) < 256 for ch in value):
        return b"\xff\xfe" + value.encode("latin-1")
    return value.encode("utf-16-le")


def memo_inline(data: bytes) -> bytes:
    return struct.pack("<I", 0x80000000 | len(data)) + b"\x00" * 8 + data


def memo_lval(data: bytes, page: int, row: int) -> bytes:
    return struct.pack("<I", 0x40000000 | len(data)) + struct.pack("<I", (page << 8) | row) + b"\x00" * 4


def row(columns: Sequence[Tuple[str, int]], values: Dict[str, object]) -> bytes:
    """values: int for LONG/INT, bytes (already encoded) for TEXT/MEMO, None for null."""
    sizes = {LONG: "<i", INT: "<h"}
    fixed = bytearray()
    var_parts: List[bytes] = []
    mask = bytearray((len(columns) + 7) // 8)
    for number, (name, col_type) in enumerate(columns):
        value = values.get(name)
        if col_type in sizes:
            fixed += struct.pack(sizes[col_type], value or 0)
        else:
            var_parts.append(value or b"")
        if value is not None:
            mask[number // 8] |= 1 << (number % 8)
    body = bytearray(struct.pack("<H", len(columns))) + fixed
    offsets = []
    for part in var_parts:
        offsets.append(len(body))
        body += part
    offsets.append(len(body))
    for value in reversed(offsets):
        body += struct.pack("<H", value)
    body += struct.pack("<H", len(var_parts))
    return bytes(body + mask)


def data_page(owner: int, rows: Sequence[bytes], flags: Optional[Dict[int, int]] = None) -> bytes:
    """rows stored from the page end backwards, as Jet does; flags: index -> 0x8000 (deleted) / 0x4000."""
    page = bytearray(PAGE)
    page[0], page[1] = 0x01, 0x01
    struct.pack_into("<I", page, 4, owner)
    struct.pack_into("<H", page, 12, len(rows))
    end = PAGE
    for index, data in enumerate(rows):
        start = end - len(data)
        page[start:end] = data
        struct.pack_into("<H", page, 14 + 2 * index, start | (flags or {}).get(index, 0))
        end = start
    return bytes(page)


def lval_page(parts: Sequence[bytes]) -> bytes:
    page = bytearray(data_page(0, parts))
    page[4:8] = b"LVAL"
    return bytes(page)


BIBLE = [("ID", LONG), ("Book", INT), ("Chapter", INT), ("Verse", INT), ("Scripture", MEMO), ("Sync", TEXT)]
INFO = [("ID", LONG), ("Parameter", TEXT), ("Value", MEMO)]
CATALOG = [("Id", LONG), ("Name", TEXT), ("Type", INT)]


def bible_file(verses: Sequence[Tuple[int, int, int, str]], info: Dict[str, str]) -> bytes:
    """A .bib-like database: page 2 the catalog, 3 Bible, 4 Info, then the
    Bible rows over as many pages as they need (the last verse as an
    overflow row whose long memo lies on an LVAL page), the Info rows and
    the catalog rows."""
    long_text = verses[-1][3].encode("utf-16-le")
    bible_rows = []
    for number, (book, chapter, verse, scripture) in enumerate(verses[:-1], start=1):
        bible_rows.append(row(BIBLE, {"ID": number, "Book": book, "Chapter": chapter, "Verse": verse,
                                      "Scripture": memo_inline(text(scripture, compressed=number % 2 == 0)),
                                      "Sync": text(f"{chapter}:{verse}")}))
    chunks, current, used = [], [], 0
    for data in bible_rows:
        if current and used + len(data) + 2 > PAGE - 200:
            chunks.append(current)
            current, used = [], 0
        current.append(data)
        used += len(data) + 2
    chunks.append(current)
    first_data = 5
    overflow_page = first_data + len(chunks)
    lval = overflow_page + 1
    book, chapter, verse, _ = verses[-1]
    last = row(BIBLE, {"ID": len(verses), "Book": book, "Chapter": chapter, "Verse": verse,
                       "Scripture": memo_lval(long_text, lval, 0), "Sync": None})
    deleted = row(BIBLE, {"ID": 999, "Book": 1, "Chapter": 1, "Verse": 1, "Scripture": memo_inline(text("gelöscht"))})
    pointer = struct.pack("<I", (overflow_page << 8) | 0)
    tail = chunks[-1] + [deleted, pointer]
    data_pages = [data_page(3, chunk) for chunk in chunks[:-1]]
    data_pages.append(data_page(3, tail, flags={len(tail) - 2: 0x8000, len(tail) - 1: 0x4000}))
    pages = [header_page(), bytes(PAGE), tdef_page(CATALOG), tdef_page(BIBLE), tdef_page(INFO)] + data_pages + [
        data_page(3, [last]),
        lval_page([long_text]),
        data_page(4, [row(INFO, {"ID": i, "Parameter": text(k), "Value": memo_inline(text(v))})
                      for i, (k, v) in enumerate(info.items(), start=1)]),
        data_page(2, [row(CATALOG, {"Id": 3, "Name": text("Bible"), "Type": 1}),
                      row(CATALOG, {"Id": 4, "Name": text("Info"), "Type": 1}),
                      row(CATALOG, {"Id": 2, "Name": text("MSysObjects"), "Type": 1})]),
    ]
    return b"".join(pages)
