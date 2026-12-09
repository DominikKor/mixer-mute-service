"""The Programm as a one-page PDF for the microphone helpers on stage
("PDF für Mikrohelfer" in the Programm menu).

GET /program/mic-sheet.pdf   -> application/pdf (A4 portrait, opened inline)

Per row, in program order: the time, the title (a song with its number,
"GHS 440 · Titel"), the person, the mute group and the microphones it needs,
and what changes against the row before it (NEU: switch on / hand out,
AUS: no longer needed). Left out:
- rows whose title contains "Ankündigung" but no "+" ("Ankündigungen +
  Gebet" stays: something else happens there too; they still count for which
  microphones are open), and hidden rows ("Weiter" skips them);
- OBS, cameras, light, Desktop steps and Bible lower thirds.

Which channels count as microphones (mic_channels): inputs only (buses such
as Echo, Monitor and the main L/R output are not), not the "immer an"
channels, not the channels of audio Desktop keys (mixer_channels: playback)
and not inputs whose name marks a playback, effect or monitor source
(_NOT_MIC_WORDS, e.g. "PC1", "USB", "AUX", "Echo", "Ear Monitor").

The PDF is written by hand (_Pdf): the standard Helvetica fonts need no font
file and no extra package for the Windows build. This only READS the
program, the groups and the config; nothing is sent to the mixer.
"""

from __future__ import annotations

import re
import unicodedata
import zlib
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from fastapi import APIRouter, Request
from fastapi.responses import Response

from .songs import song_number_text

router = APIRouter()

# -- which rows and channels ----------------------------------------------------------

_ANNOUNCEMENT_WORDS = ("ankündigung", "ankuendigung")

# Words in a channel name that mark it as no microphone: playback sources,
# effect returns and monitor feeds. Whole words of the name, case ignored
# ("PC1" -> "pc", "Ear Monitor" -> "ear", "monitor").
_NOT_MIC_WORDS = frozenset((
    "pc", "usb", "aux", "laptop", "notebook", "handy", "phone", "tablet", "ipad", "bluetooth", "bt",
    "cd", "playback", "zuspieler", "zuspielung", "zuspiel", "musik", "music", "media", "stream", "stereo",
    "echo", "hall", "reverb", "fx", "effekt", "effekte", "effect", "delay",
    "monitor", "return", "main", "summe", "master",
))


def is_announcement(title: str) -> bool:
    """Only announcements: "Ankündigung" in the title and no "+" (a row like
    "Ankündigungen + Gebet" has more in it and stays on the sheet)."""
    folded = unicodedata.normalize("NFC", str(title or "")).casefold()
    return "+" not in folded and any(word in folded for word in _ANNOUNCEMENT_WORDS)


def not_mic_name(name: str) -> bool:
    return any(word in _NOT_MIC_WORDS for word in re.findall(r"[^\W\d_]+", str(name or "").casefold()))


def mic_channels(max_channels: int, labels: Dict[int, str], always_on: Iterable[int],
                 playback: Iterable[int]) -> Set[int]:
    """The input channels that count as microphones (see the module text)."""
    skip = set(always_on) | set(playback)
    return {ch for ch in range(1, max_channels + 1) if ch not in skip and not not_mic_name(labels.get(ch, ""))}


def playback_channels(profiles: dict) -> Set[int]:
    """The mixer channels of the audio Desktop keys (music, playback)."""
    return {ch for p in profiles.values() if getattr(p, "kind", None) == "audio"
            for ch in (getattr(p, "mixer_channels", None) or [])}


# -- the rows ------------------------------------------------------------------------------

@dataclass
class SheetRow:
    time: str
    title: str
    person: str = ""
    song: str = ""            # the song's number ("GHS 440"), "" without
    song_in_title: bool = False  # the title is the song's title: "GHS 440 · Titel"
    group: str = ""
    group_state: str = "none"  # "set" | "keep" (no group: mutes stay) | "missing" | "none" (nothing open yet)
    channels: Optional[List[int]] = None  # the open microphones; None: not known
    new: Optional[List[int]] = None       # None: no change can be worked out
    off: Optional[List[int]] = None


def _same(a, b) -> bool:
    return str(a or "").strip().casefold() == str(b or "").strip().casefold()


def sheet_rows(items: Sequence[dict], groups: Dict[str, List[int]], mics: Set[int],
               exclusive: bool = True, songs: Optional[dict] = None) -> List[SheetRow]:
    """The rows of the sheet with their open microphones and changes.

    A row's group unmutes its channels; with the exclusive unmute (the
    default) it also mutes all others, without it the others stay open.
    A row without a group leaves the mutes as they are. Changes are against
    the row listed before (announcements in between still count)."""
    songs = songs or {}
    rows: List[SheetRow] = []
    open_now: Optional[Set[int]] = None  # all open channels; None: not known
    known = False                        # a group ran (the start is not known)
    last_group = ""
    previous: Optional[Set[int]] = None
    first = True
    for item in items:
        if item.get("hidden"):
            continue  # "Weiter" skips it: it opens nothing
        group = str(item.get("group") or "").strip()
        state = "keep" if known else "none"
        if group:
            channels = groups.get(group)
            if channels is None:
                open_now, state = None, "missing"
            else:
                open_now = set(channels) if exclusive or open_now is None else open_now | set(channels)
                state = "set"
            known, last_group = True, group
        if is_announcement(item.get("title", "")):
            continue
        mic_now = None if open_now is None else sorted(open_now & mics)
        row = SheetRow(time=str(item.get("time") or ""), title=str(item.get("title") or ""),
                       person=str(item.get("person") or "").strip(),
                       group=group if group else (last_group if state == "keep" else ""),
                       group_state=state, channels=mic_now)
        song = songs.get(item.get("song")) if item.get("song") else None
        if isinstance(song, dict):
            row.song = song_number_text(song)
            row.song_in_title = bool(row.song) and _same(row.title, song.get("title"))
        if state != "none":
            if mic_now is None:
                row.new = row.off = None
            elif first or previous is None:
                row.new, row.off = list(mic_now), []
            else:
                row.new = sorted(set(mic_now) - previous)
                row.off = sorted(previous - set(mic_now))
            previous = None if mic_now is None else set(mic_now)
            first = False
        rows.append(row)
    return rows


# -- fonts -----------------------------------------------------------------------------------

# Helvetica and Helvetica-Bold advance widths (1/1000 em) for ASCII 32..126 (Adobe AFM).
_HELV = [278, 278, 355, 556, 556, 889, 667, 191, 333, 333, 389, 584, 278, 333, 278, 278,
         556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 278, 278, 584, 584, 584, 556,
         1015, 667, 667, 722, 722, 667, 611, 778, 722, 278, 500, 667, 556, 833, 722, 778,
         667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 278, 278, 278, 469, 556,
         333, 556, 556, 500, 556, 556, 278, 556, 556, 222, 222, 500, 222, 833, 556, 556,
         556, 556, 333, 500, 278, 556, 500, 722, 500, 500, 500, 334, 260, 334, 584]
_HELV_BOLD = [278, 333, 474, 556, 556, 889, 722, 238, 333, 333, 389, 584, 278, 333, 278, 278,
              556, 556, 556, 556, 556, 556, 556, 556, 556, 556, 333, 333, 584, 584, 584, 611,
              975, 722, 722, 722, 722, 667, 611, 778, 722, 278, 556, 722, 611, 833, 722, 778,
              667, 778, 722, 667, 611, 722, 667, 944, 667, 667, 611, 333, 278, 333, 584, 556,
              333, 556, 611, 556, 611, 556, 333, 611, 611, 278, 278, 556, 278, 889, 611, 611,
              611, 611, 389, 556, 333, 611, 556, 778, 556, 556, 500, 389, 280, 389, 584]
# Other WinAnsi characters likely in names and titles: (regular, bold).
_SPECIAL = {"ß": (611, 611), "·": (278, 278), "–": (556, 556), "—": (1000, 1000), "„": (333, 500),
            "“": (333, 500), "”": (333, 500), "‚": (222, 278), "‘": (222, 278), "’": (222, 278),
            "•": (350, 350), "…": (1000, 1000), "€": (556, 556), "°": (400, 400), "×": (584, 584),
            "«": (556, 556), "»": (556, 556), " ": (278, 278)}
_FALLBACK_WIDTH = 667  # generous: an unknown glyph never runs past its column


def _pdf_char(ch: str) -> str:
    """The character as WinAnsi (cp1252) can write it: accents dropped if
    needed, else "?"."""
    try:
        ch.encode("cp1252")
        return ch
    except UnicodeEncodeError:
        base = unicodedata.normalize("NFKD", ch).encode("cp1252", "ignore").decode("cp1252")
        return base[:1] or "?"


def _char_width(ch: str, bold: bool) -> int:
    code = ord(ch)
    if 32 <= code <= 126:
        return (_HELV_BOLD if bold else _HELV)[code - 32]
    if ch in _SPECIAL:
        return _SPECIAL[ch][1 if bold else 0]
    base = unicodedata.normalize("NFD", ch)[:1]
    if base and 32 <= ord(base) <= 126:
        return _char_width(base, bold)
    return _FALLBACK_WIDTH


def text_width(text: str, size: float, bold: bool = False) -> float:
    return sum(_char_width(_pdf_char(ch), bold) for ch in text) * size / 1000


def _pdf_text(text: str) -> str:
    out = []
    for byte in "".join(_pdf_char(ch) for ch in text).encode("cp1252"):
        if byte in (0x28, 0x29, 0x5C):
            out.append("\\" + chr(byte))
        elif 32 <= byte < 127:
            out.append(chr(byte))
        else:
            out.append(f"\\{byte:03o}")
    return "(" + "".join(out) + ")"


# -- a minimal PDF writer --------------------------------------------------------------------

PAGE_W, PAGE_H = 595.28, 841.89  # A4 portrait in points


class _Pdf:
    """Pages of drawing operators, Helvetica (F1) and Helvetica-Bold (F2)."""

    def __init__(self) -> None:
        self.pages: List[List[str]] = []

    def new_page(self) -> None:
        self.pages.append([])

    def _op(self, op: str) -> None:
        self.pages[-1].append(op)

    def text(self, x: float, y: float, text: str, size: float, bold: bool = False, gray: float = 0.0) -> None:
        if text:
            self._op(f"BT {gray:.2f} g /{'F2' if bold else 'F1'} {size:.2f} Tf {x:.2f} {y:.2f} Td "
                     f"{_pdf_text(text)} Tj ET")

    def rect(self, x: float, y: float, w: float, h: float, fill: Optional[float] = None,
             stroke: Optional[float] = None, line: float = 0.6) -> None:
        if fill is not None:
            self._op(f"{fill:.2f} g {x:.2f} {y:.2f} {w:.2f} {h:.2f} re f")
        if stroke is not None:
            self._op(f"{stroke:.2f} G {line:.2f} w {x:.2f} {y:.2f} {w:.2f} {h:.2f} re S")

    def line(self, x1: float, y1: float, x2: float, y2: float, width: float = 0.5, gray: float = 0.0) -> None:
        self._op(f"{gray:.2f} G {width:.2f} w {x1:.2f} {y1:.2f} m {x2:.2f} {y2:.2f} l S")

    def build(self, title: str = "") -> bytes:
        objects: List[bytes] = []

        def add(body: bytes) -> int:
            objects.append(body)
            return len(objects)

        catalog = add(b"")  # filled in below
        pages_id = add(b"")
        regular = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
        bold = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")
        kids = []
        for ops in self.pages:
            data = zlib.compress("\n".join(ops).encode("latin-1"))
            stream = add(b"<< /Length %d /Filter /FlateDecode >>\nstream\n" % len(data) + data + b"\nendstream")
            kids.append(add((f"<< /Type /Page /Parent {pages_id} 0 R /MediaBox [0 0 {PAGE_W} {PAGE_H}] "
                             f"/Resources << /Font << /F1 {regular} 0 R /F2 {bold} 0 R >> >> "
                             f"/Contents {stream} 0 R >>").encode("ascii")))
        objects[catalog - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("ascii")
        objects[pages_id - 1] = (f"<< /Type /Pages /Kids [{' '.join(f'{k} 0 R' for k in kids)}] "
                                 f"/Count {len(kids)} >>").encode("ascii")
        info = add(f"<< /Title {_pdf_text(title)} /Producer (Mixer Mute Service) >>".encode("latin-1"))
        out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
        offsets = []
        for number, body in enumerate(objects, 1):
            offsets.append(len(out))
            out += b"%d 0 obj\n" % number + body + b"\nendobj\n"
        xref = len(out)
        out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1)
        out += b"".join(b"%010d 00000 n \n" % offset for offset in offsets)
        out += (b"trailer\n<< /Size %d /Root %d 0 R /Info %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
                % (len(objects) + 1, catalog, info, xref))
        return bytes(out)


# -- text in columns -------------------------------------------------------------------------

# A piece of text: (text, style). Styles: "r" regular, "b" bold, "dim" grey
# regular, "new" / "off" a tag (a black box with white text / an outlined box).
# "\n" as text breaks the line.
Piece = Tuple[str, str]
_TAG_PAD = 2.5


def _piece_width(piece: Piece, size: float) -> float:
    text, style = piece
    width = text_width(text, size, bold=style in ("b", "new", "off"))
    return width + 2 * _TAG_PAD if style in ("new", "off") else width


def _words(pieces: Sequence[Piece]) -> List[object]:
    """Pieces split into words (lists of pieces that never break); "\\n" is a break."""
    words: List[object] = []
    current: List[Piece] = []
    for text, style in pieces:
        if text == "\n":
            if current:
                words.append(current)
            words.append("\n")
            current = []
            continue
        parts = text.split(" ")
        for i, part in enumerate(parts):
            if i > 0 and current:
                words.append(current)
                current = []
            if part:
                current.append((part, style))
    if current:
        words.append(current)
    return words


def wrap(pieces: Sequence[Piece], width: float, size: float) -> List[List[Piece]]:
    """Lines of pieces that fit into width (a word longer than a line is cut)."""
    lines: List[List[Piece]] = [[]]
    used = 0.0
    for word in _words(pieces):
        if word == "\n":
            lines.append([])
            used = 0.0
            continue
        w = sum(_piece_width(p, size) for p in word)
        space = text_width(" ", size) if lines[-1] else 0.0
        if lines[-1] and used + space + w > width:
            lines.append([])
            used, space = 0.0, 0.0
        if w > width:  # a single overlong word: cut it by characters
            for text, style in word:
                for ch in text:
                    cw = _piece_width((ch, style), size)
                    if lines[-1] and used + cw > width:
                        lines.append([])
                        used = 0.0
                    lines[-1].append((ch, style))
                    used += cw
            continue
        if space:
            lines[-1].append((" ", lines[-1][-1][1] if lines[-1][-1][1] in ("r", "b", "dim") else "r"))
        lines[-1].extend(word)
        used += space + w
    return lines if any(lines) else []


def _merged(line: Sequence[Piece]) -> List[Piece]:
    """Neighbouring pieces of the same text style as one (one string in the PDF)."""
    out: List[Piece] = []
    for text, style in line:
        if out and style == out[-1][1] and style not in ("new", "off"):
            out[-1] = (out[-1][0] + text, style)
        else:
            out.append((text, style))
    return out


def _draw_line(pdf: _Pdf, x: float, baseline: float, line: Sequence[Piece], size: float) -> None:
    for text, style in _merged(line):
        w = _piece_width((text, style), size)
        if style == "new":
            pdf.rect(x, baseline - size * 0.28, w, size * 1.12, fill=0.0)
            pdf.text(x + _TAG_PAD, baseline, text, size, bold=True, gray=1.0)
        elif style == "off":
            pdf.rect(x + 0.3, baseline - size * 0.28 + 0.3, w - 0.6, size * 1.12 - 0.6, stroke=0.0, line=0.6)
            pdf.text(x + _TAG_PAD, baseline, text, size, bold=True)
        else:
            pdf.text(x, baseline, text, size, bold=style == "b", gray=0.35 if style == "dim" else 0.0)
        x += w


# -- the page --------------------------------------------------------------------------------

MARGIN_X, MARGIN_TOP, MARGIN_BOTTOM = 32.0, 34.0, 34.0
SIZES = (10.5, 10.0, 9.5, 9.0, 8.5, 8.0, 7.5)  # body text; 7.5 pt is the smallest that prints readably
MIN_SIZE = SIZES[-1]
_PAD_X, _PAD_Y = 4.0, 2.5
_COLUMNS = (("Zeit", 0.075), ("Programmpunkt", 0.335), ("Mutegruppe · Mikrofone", 0.31), ("Änderung", 0.28))
_HEADER_H = 46.0   # title, rule and legend
_FOOTER_H = 6.0    # the footer text itself sits in the bottom margin
_WEEKDAYS = ("Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Sabbat", "Sonntag")


def _channel_pieces(channels: Sequence[int], labels: Dict[int, str], style: str) -> List[Piece]:
    pieces: List[Piece] = []
    for i, ch in enumerate(channels):
        if i:
            # The dot stays with the channel before it: no line starts with "·".
            pieces.append(("\u00a0· ", "r" if style != "b" else "b"))
        name = labels.get(ch, "").strip()
        pieces.append((str(ch), "b"))
        if name:
            # No line break inside "6 Headset 1".
            pieces.append((" " + name.replace(" ", " "), style))
    return pieces


def _cells(row: SheetRow, labels: Dict[int, str], compact: bool = False) -> List[List[Piece]]:
    """The four cells of a row. compact: the person on the title's line, the
    channels on the group's, AUS on the line of NEU (where they fit)."""
    brk: Piece = (": ", "b") if compact else ("\n", "")
    if row.song and row.song_in_title:
        title: List[Piece] = [(f"{row.song} · {row.title}", "b")]
    elif row.song:
        title = [(row.title, "b"), (f" · {row.song}", "b")]
    else:
        title = [(row.title, "b")]
    if row.person:
        title += [(" – " if compact else "\n", "r" if compact else ""), (row.person, "r")]

    if row.group_state == "none":
        group: List[Piece] = [("keine Mutegruppe", "dim")]
    elif row.group_state == "missing":
        group = [(f"{row.group} ", "b"), ("(Gruppe fehlt)", "dim")]
    elif row.group_state == "keep":
        group = [("bleibt", "dim")] + ([(f" ({row.group})", "dim")] if row.group else [])
    else:
        group = [(row.group, "b")]
    if row.channels is None:
        group += [brk, ("Mikrofone unbekannt", "dim")] if row.group_state == "missing" else []
    elif row.channels:
        group += [brk] + _channel_pieces(row.channels, labels, "r")
    else:
        group += [brk, ("keine Mikrofone", "dim")]

    change: List[Piece] = []
    if row.group_state == "none":
        change = [("–", "dim")]
    elif row.new is None:
        change = [("?", "b")]
    else:
        if row.new:
            # The tag stays with its first channel (no "NEU" alone at a line's end).
            change += [("NEU", "new"), ("\u00a0", "r")] + _channel_pieces(row.new, labels, "b")
        if row.off:
            if change:
                change.append(("   ", "r") if compact else ("\n", ""))
            change += [("AUS", "off"), ("\u00a0", "r")] + _channel_pieces(row.off, labels, "r")
        if not change:
            change = [("–", "dim")]
    return [[(row.time, "b")], title, group, change]


@dataclass
class _Layout:
    size: float
    widths: List[float]
    compact: bool = False
    rows: List[Tuple[List[List[List[Piece]]], float]] = field(default_factory=list)  # (cells as lines, height)

    @property
    def leading(self) -> float:
        return self.size * 1.2


def _layout(rows: Sequence[SheetRow], labels: Dict[int, str], size: float, compact: bool = False) -> _Layout:
    usable = PAGE_W - 2 * MARGIN_X
    widths = [usable * share for _, share in _COLUMNS]
    layout = _Layout(size=size, widths=widths, compact=compact)
    for row in rows:
        cells = [wrap(cell, w - 2 * _PAD_X, size) for cell, w in zip(_cells(row, labels, compact), widths)]
        height = max(1, *(len(c) for c in cells)) * layout.leading + 2 * _PAD_Y
        layout.rows.append((cells, height))
    return layout


def _table_head_height(size: float) -> float:
    return size * 0.9 * 1.22 + 2 * _PAD_Y


def _body_height() -> float:
    return PAGE_H - MARGIN_TOP - MARGIN_BOTTOM - _HEADER_H - _FOOTER_H


def fit(rows: Sequence[SheetRow], labels: Dict[int, str]) -> _Layout:
    """The largest text size at which all rows fit on one page, at each size
    first with the person on a line of its own, then on the title's line;
    else the smallest, compact (then the sheet goes on over more pages)."""
    for size in SIZES:
        for compact in (False, True):
            layout = _layout(rows, labels, size, compact)
            if _table_head_height(size) + sum(h for _, h in layout.rows) <= _body_height():
                return layout
    return layout


def _pages(layout: _Layout) -> List[List[int]]:
    pages: List[List[int]] = [[]]
    used = _table_head_height(layout.size)
    for index, (_, height) in enumerate(layout.rows):
        if pages[-1] and used + height > _body_height():
            pages.append([])
            used = _table_head_height(layout.size)
        pages[-1].append(index)
        used += height
    return pages


def service_date(ablauf_date: Optional[str], today: date) -> date:
    """The date of the imported Gottesdienstablauf if it is this service's
    (yesterday up to a week ahead), else today."""
    try:
        when = date.fromisoformat(ablauf_date) if ablauf_date else None
    except ValueError:
        when = None
    return when if when and today - timedelta(days=1) <= when <= today + timedelta(days=7) else today


def render(rows: Sequence[SheetRow], labels: Dict[int, str], day: date, printed: datetime) -> Tuple[bytes, _Layout, int]:
    """(PDF bytes, the layout used, the number of pages)."""
    layout = fit(rows, labels)
    size, lead = layout.size, layout.leading
    pages = _pages(layout)
    pdf = _Pdf()
    left, right = MARGIN_X, PAGE_W - MARGIN_X
    day_text = f"{_WEEKDAYS[day.weekday()]}, {day.strftime('%d.%m.%Y')}"
    for page_no, indexes in enumerate(pages, 1):
        pdf.new_page()
        top = PAGE_H - MARGIN_TOP
        # Header: title and date, a rule, the legend.
        pdf.text(left, top - 16, "Programm · Mikrofone", 17, bold=True)
        pdf.text(right - text_width(day_text, 13, True), top - 15, day_text, 13, bold=True)
        pdf.line(left, top - 23, right, top - 23, width=1.2)
        legend: List[Piece] = [("NEU", "new"), (" einschalten / ausgeben", "r"), ("  ·  ", "r"), ("AUS", "off"),
                               (" nicht mehr gebraucht", "r"), ("  ·  ", "r"),
                               ("Nur Mikrofone: ohne Ankündigungen, Effekte, Busse, Zuspieler und immer offene Kanäle",
                                "r")]
        for i, line in enumerate(wrap(legend, right - left, 7.5)[:1]):  # fixed text, one line
            _draw_line(pdf, left, top - 35 - i * 9.5, line, 7.5)
        # Table head.
        y = top - _HEADER_H
        head_h = _table_head_height(size)
        pdf.rect(left, y - head_h, right - left, head_h, fill=0.82)
        x = left
        for (label, _), width in zip(_COLUMNS, layout.widths):
            pdf.text(x + _PAD_X, y - _PAD_Y - size * 0.9, label, size * 0.9, bold=True)
            x += width
        y -= head_h
        # Rows.
        for n, index in enumerate(indexes):
            cells, height = layout.rows[index]
            if n % 2:
                pdf.rect(left, y - height, right - left, height, fill=0.93)
            x = left
            for lines, width in zip(cells, layout.widths):
                for i, line in enumerate(lines):
                    _draw_line(pdf, x + _PAD_X, y - _PAD_Y - size * 0.95 - i * lead, line, size)
                x += width
            y -= height
            pdf.line(left, y, right, y, width=0.5)
        # Column rules and frame.
        table_top = top - _HEADER_H
        x = left
        for width in layout.widths[:-1]:
            x += width
            pdf.line(x, table_top, x, y, width=0.4)
        pdf.rect(left, y, right - left, table_top - y, stroke=0.0, line=0.8)
        # Footer.
        foot = f"Gedruckt am {printed.strftime('%d.%m.%Y um %H:%M')} · Mixer Mute Service"
        pdf.text(left, MARGIN_BOTTOM - 8, foot, 7)
        if len(pages) > 1 or not rows:
            page_text = f"Seite {page_no} / {len(pages)}" if rows else "Keine Programmpunkte"
            pdf.text(right - text_width(page_text, 7), MARGIN_BOTTOM - 8, page_text, 7)
    return pdf.build(f"Programm · Mikrofone {day.strftime('%d.%m.%Y')}"), layout, len(pages)


# -- HTTP --------------------------------------------------------------------------------------

def channel_names(cfg) -> Dict[int, str]:
    """Input channel names as the page shows them; a number without a name is left out."""
    names = {}
    for ch in range(1, cfg.mixer.max_channels + 1):
        label = cfg.channel_label(ch)
        if label and label != f"Channel {ch}":
            names[ch] = label
    return names


@router.get("/program/mic-sheet.pdf")
async def mic_sheet(request: Request):
    """The Programm as a one-page PDF for the microphone helpers (read only)."""
    state = request.app.state
    cfg = state.cfg
    items = await state.program_items.list() if state.program_items is not None else []
    groups = await state.groups.list()
    labels = channel_names(cfg)
    mics = mic_channels(cfg.mixer.max_channels, labels, await state.controller.always_on_channels(),
                        playback_channels(cfg.desktop_display.profiles))
    songs = getattr(getattr(state, "songs", None), "songs", None) or {}
    rows = sheet_rows(items, groups, mics, cfg.safety.exclusive_group_unmute, songs)
    ablauf = await state.program_pdf.last() if getattr(state, "program_pdf", None) is not None else None
    now = datetime.now()
    day = service_date((ablauf or {}).get("date"), now.date())
    data, _, _ = render(rows, labels, day, now)
    return Response(content=data, media_type="application/pdf", headers={
        "Content-Disposition": f'inline; filename="mikrohelfer-{day.isoformat()}.pdf"',
        "Cache-Control": "no-store",
    })
