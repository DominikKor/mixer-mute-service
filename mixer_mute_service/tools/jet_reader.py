"""A minimal reader for Microsoft Access 2000 (Jet 4) databases, enough for
the tables of a BibleShow .bib (tools/convert_bibleshow.py).

Read-only and pure Python, no Access driver or mdbtools needed. Supports
what those files use: table definitions over several pages, rows with
fixed and variable columns, integer, text (UTF-16 and Jet's compressed
form) and memo columns (inline, on one LVAL page or a chain of them),
overflow rows. Not supported (raises JetError): Jet 3 and ACE (.accdb)
files and encrypted databases.

Format reference: the mdbtools project's HACKING notes.
"""

from __future__ import annotations

import struct
from pathlib import Path
from typing import Dict, Iterator, List, NamedTuple, Optional

PAGE = 4096
MSYS_OBJECTS_PAGE = 2

# Column types
BOOL, BYTE, INT, LONG, MONEY, FLOAT, DOUBLE, DATETIME, TEXT, OLE, MEMO = 1, 2, 3, 4, 5, 6, 7, 8, 10, 11, 12
_FIXED = {BYTE: "<B", INT: "<h", LONG: "<i", FLOAT: "<f", DOUBLE: "<d", MONEY: "<q", DATETIME: "<d"}


class JetError(Exception):
    pass


class Column(NamedTuple):
    name: str
    type: int
    number: int        # position in the row's null mask
    var_index: int     # index among the variable columns
    fixed: bool
    fixed_offset: int
    length: int


class Table(NamedTuple):
    page: int
    columns: List[Column]


class JetDatabase:
    def __init__(self, path: Path) -> None:
        self.data = Path(path).read_bytes()
        if len(self.data) < PAGE * 3 or self.data[4:19] != b"Standard Jet DB":
            raise JetError(f"{Path(path).name}: keine Access-Datenbank (Jet)")
        if self.data[0x14] != 1:
            raise JetError(f"{Path(path).name}: nur Access 2000 (Jet 4) wird gelesen")
        self.pages = len(self.data) // PAGE

    def page(self, number: int) -> bytes:
        if not 0 <= number < self.pages:
            raise JetError(f"Seite {number} fehlt")
        return self.data[number * PAGE:(number + 1) * PAGE]

    # -- table definitions --------------------------------------------------------

    def table_at(self, page_number: int) -> Table:
        page = self.page(page_number)
        if page[0] != 0x02:
            raise JetError(f"Seite {page_number} ist keine Tabellendefinition")
        buf = bytearray(page)
        nxt = struct.unpack_from("<I", page, 4)[0]
        seen = {page_number}
        while nxt and nxt not in seen:   # a long definition continues on further pages
            seen.add(nxt)
            more = self.page(nxt)
            buf += more[8:]
            nxt = struct.unpack_from("<I", more, 4)[0]
        num_cols = struct.unpack_from("<H", buf, 45)[0]
        num_real_idx = struct.unpack_from("<I", buf, 51)[0]
        offset = 63 + num_real_idx * 12
        raw = []
        for _ in range(num_cols):
            col_type = buf[offset]
            number = struct.unpack_from("<H", buf, offset + 5)[0]
            var_index = struct.unpack_from("<H", buf, offset + 7)[0]
            flags = buf[offset + 15]
            fixed_offset = struct.unpack_from("<H", buf, offset + 21)[0]
            length = struct.unpack_from("<H", buf, offset + 23)[0]
            raw.append((col_type, number, var_index, bool(flags & 0x01), fixed_offset, length))
            offset += 25
        columns = []
        for col_type, number, var_index, fixed, fixed_offset, length in raw:
            name_len = struct.unpack_from("<H", buf, offset)[0]
            name = bytes(buf[offset + 2:offset + 2 + name_len]).decode("utf-16-le")
            offset += 2 + name_len
            columns.append(Column(name, col_type, number, var_index, fixed, fixed_offset, length))
        return Table(page_number, columns)

    def tables(self) -> Dict[str, int]:
        """Table name -> definition page, from the catalog (MSysObjects)."""
        out = {}
        for row in self.rows(self.table_at(MSYS_OBJECTS_PAGE)):
            if row.get("Type") == 1 and row.get("Name") and row.get("Id") is not None:
                out[row["Name"]] = row["Id"] & 0x00FFFFFF
        return out

    def table(self, name: str) -> Table:
        pages = self.tables()
        if name not in pages:
            raise JetError(f"Tabelle {name} fehlt")
        return self.table_at(pages[name])

    # -- rows ---------------------------------------------------------------------------

    def _row_bytes(self, page_number: int, index: int) -> Optional[bytes]:
        page = self.page(page_number)
        count = struct.unpack_from("<H", page, 12)[0]
        if index >= count:
            return None
        raw = struct.unpack_from("<H", page, 14 + 2 * index)[0]
        if raw & 0x8000:
            return None   # deleted
        start = raw & 0x1FFF
        end = PAGE if index == 0 else struct.unpack_from("<H", page, 14 + 2 * (index - 1))[0] & 0x1FFF
        if not start < end <= PAGE:
            return None
        if raw & 0x4000:   # overflow: the row lives elsewhere
            pointer = struct.unpack_from("<I", page, start)[0]
            return self._row_bytes(pointer >> 8, pointer & 0xFF)
        return page[start:end]

    def rows(self, table: Table) -> Iterator[dict]:
        """Every row of ``table``: its data pages are the pages that name it as owner."""
        for number in range(1, self.pages):
            offset = number * PAGE
            if self.data[offset] != 0x01 or struct.unpack_from("<I", self.data, offset + 4)[0] != table.page:
                continue
            count = struct.unpack_from("<H", self.data, offset + 12)[0]
            for index in range(count):
                raw = struct.unpack_from("<H", self.data, offset + 14 + 2 * index)[0]
                if raw & 0x4000:
                    continue   # an overflow pointer; read where it points: that page is owned by the table too
                row = self._row_bytes(number, index)
                if row:
                    yield self._decode(table, row)

    def _decode(self, table: Table, row: bytes) -> dict:
        num_cols = struct.unpack_from("<H", row, 0)[0]
        mask_size = (num_cols + 7) // 8
        mask = row[len(row) - mask_size:]
        var_end = len(row) - mask_size
        num_var = struct.unpack_from("<H", row, var_end - 2)[0] if var_end >= 2 else 0
        var_offsets = [struct.unpack_from("<H", row, var_end - 4 - 2 * i)[0] for i in range(num_var + 1)]
        out = {}
        for col in table.columns:
            present = col.number < num_cols and bool(mask[col.number // 8] & (1 << (col.number % 8)))
            if col.type == BOOL:
                out[col.name] = present
                continue
            if not present:
                out[col.name] = None
                continue
            if col.fixed:
                start = 2 + col.fixed_offset
                value = row[start:start + col.length]
            else:
                if col.var_index >= num_var:
                    out[col.name] = None
                    continue
                value = row[var_offsets[col.var_index]:var_offsets[col.var_index + 1]]
            out[col.name] = self._value(col, value)
        return out

    def _value(self, col: Column, value: bytes):
        if col.type in _FIXED:
            return struct.unpack(_FIXED[col.type], value[:struct.calcsize(_FIXED[col.type])])[0]
        if col.type == TEXT:
            return _text(value)
        if col.type == MEMO:
            return _text(self._memo(value))
        return bytes(value)

    def _memo(self, value: bytes) -> bytes:
        if len(value) < 12:
            return b""
        header = struct.unpack_from("<I", value, 0)[0]
        length = header & 0x3FFFFFFF
        if header & 0x80000000:   # inline
            return value[12:12 + length]
        pointer = struct.unpack_from("<I", value, 4)[0]
        if header & 0x40000000:   # one LVAL page
            data = self._row_bytes(pointer >> 8, pointer & 0xFF) or b""
            return data[:length]
        out = bytearray()   # a chain of LVAL pages: each part starts with the pointer to the next
        seen = set()
        while pointer and pointer not in seen and len(out) < length:
            seen.add(pointer)
            data = self._row_bytes(pointer >> 8, pointer & 0xFF) or b""
            if len(data) < 4:
                break
            pointer = struct.unpack_from("<I", data, 0)[0]
            out += data[4:]
        return bytes(out[:length])


def _text(value: bytes) -> str:
    """Jet 4 text: UTF-16LE, or "compressed" (FF FE, then one byte per
    character, a 00 byte switching to two-byte characters and back)."""
    if value[:2] == b"\xff\xfe":
        out, compressed, i = [], True, 2
        while i < len(value):
            if value[i] == 0:
                compressed = not compressed
                i += 1
            elif compressed:
                out.append(chr(value[i]))
                i += 1
            else:
                if i + 1 >= len(value):
                    break
                out.append(value[i:i + 2].decode("utf-16-le", errors="replace"))
                i += 2
        return "".join(out)
    if len(value) % 2:
        value = value[:-1]
    return value.decode("utf-16-le", errors="replace")
