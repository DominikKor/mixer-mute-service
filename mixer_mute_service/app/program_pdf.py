"""Import of the filled "Gottesdienstablauf" PDF (AcroForm text fields).

The PDF names who does what (Begrüßung, Textlesung, Predigt, ...) and the
songs (Lied1..Lied6, usually hymn book numbers). Importing it does not touch
the program yet: the page puts the songs into the template dialog and sends
the persons along when a template is applied; assign_persons() then finds
the matching template row for each point by its title, in order.

The last imported PDF is kept (program_pdf.json), so another program (e.g.
the planner that fills the PDF) can send it and the iPad picks it up later.

POST /program/pdf?filename=...   body: the PDF (application/pdf)
                                 -> {ablauf: {filename, date, songs, points, imported_at}}
GET  /program/pdf                -> {ablauf: the last import or null}
"""

from __future__ import annotations

import asyncio
import io
import logging
import os
import re
import unicodedata
from http.cookiejar import CookieJar
from datetime import date, datetime, timedelta
from html.parser import HTMLParser
from pathlib import Path
from typing import Dict, List, Optional, Tuple
from urllib.error import URLError
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, HTTPRedirectHandler, ProxyHandler, Request as UrlRequest, build_opener

from fastapi import APIRouter, Request

from .jsonstore import read_json, write_json_async
from .responses import fail

router = APIRouter()
log = logging.getLogger("mixer.program_pdf")

MAX_PDF_BYTES = 5 * 1024 * 1024
MAX_PERSON = 80
PLANNER_URL = "https://privateplanner.tail4de269.ts.net"
PLANNER_TOKEN_ENV = "PRIVATEPLANNER_MIXER_TOKEN"
PLANNER_TOKEN_FILE_ENV = "PRIVATEPLANNER_MIXER_TOKEN_FILE"
MAX_PLANNER_PAGE = 2 * 1024 * 1024

# (id, title, PDF field names (normalized), keywords for the template row title).
# The first keyword is the strong one; the order is the order of the service.
_SONG = "song"
ABLAUF: Tuple[Tuple[str, str, Tuple[str, ...], Tuple[str, ...]], ...] = (
    ("begruessung1", "Begrüßung", ("begruessung1stunde", "begruessung1"), ("begruessung", "willkommen")),
    ("textlesung", "Textlesung", ("textlesung",), ("lesung",)),
    ("lied1", "Lied", ("lied1",), (_SONG,)),
    ("gebet_knie", "Gebet im Knien", ("gebetknie",), ("knie", "gebet")),
    ("missionsbericht", "Missionsbericht", ("missionsbericht",), ("missionsbericht", "bericht", "mission")),
    ("missionsgaben", "Sammlung der Missionsgaben", ("missionsgaben",),
     ("missionsgaben", "sammlung", "gaben", "kollekte")),
    ("dankgebet", "Dankgebet für die Missionsgaben", ("dankgebetmission",), ("dankgebet", "gebet")),
    ("lied2", "Lied", ("lied2",), (_SONG,)),
    ("bibelgespraech", "Bibelgespräch",
     ("bibelgespraech1", "bibelgespraech2", "bibelgespraechjugend", "kindersabbatschule"),
     ("bibelgespraech", "gespraech", "bibel", "sabbatschule")),
    ("lied3", "Lied", ("lied3",), (_SONG,)),
    ("gebet_ende1", "Gebet eines Gesprächsleiters", ("gebetende1stunde", "gebetende1"), ("gebet",)),
    ("begruessung2", "Begrüßung zur Predigtstunde", ("begruessung2stunde", "begruessung2"),
     ("begruessung", "willkommen")),
    ("bekanntmachungen", "Bekanntmachungen", ("bekanntmachungen", "bekannmachungen"),
     ("bekanntmachung", "bekannmachung", "abkuendigung", "ankuendigung", "info")),
    ("gemeindegaben", "Sammlung der Gemeindegaben", ("gemeindegaben",),
     ("gemeindegaben", "sammlung", "gaben", "kollekte")),
    ("stilles_gebet", "Stilles Gebet", ("stillesgebet",), ("still", "gebet")),
    ("lied4", "Lied", ("lied4",), (_SONG,)),
    ("gebet_predigt", "Gebet für die Predigt", ("gebetpredigtanfang",), ("gebet",)),
    ("musik1", "Musikbeitrag 1", ("musikbeitrag1",), ("musikbeitrag", "musik")),
    ("predigt", "Predigt", ("predigt",), ("predigt",)),
    ("musik2", "Musikbeitrag 2", ("musikbeitrag2",), ("musikbeitrag", "musik")),
    ("lied5", "Lied", ("lied5",), (_SONG,)),
    ("gebet_abschluss", "Gebet des Predigers", ("gebetpredigtende",), ("gebet",)),
    ("lied6", "Lied", ("lied6",), (_SONG,)),
    ("segen", "Segenswort", ("segenswort",), ("segen",)),
    ("verabschiedung", "Verabschiedung", ("verabschiedung",), ("verabschiedung", "abschied")),
    ("klaviermusik", "Klaviermusik zum Ausklang", ("klaviermusik",), ("klavier", "ausklang", "nachspiel")),
)
POINT_IDS = {point[0] for point in ABLAUF if point[3] != (_SONG,)}
PLANNER_SOURCE_RE = re.compile(r"planner:[a-z0-9]{1,120}\Z")
# Extra people in the Bibelgespräch: which group they lead.
_GROUP_LABELS = {"bibelgespraechjugend": "Jugend", "kindersabbatschule": "Kinder"}
_DATE_RE = re.compile(r"(20\d\d)-?(\d\d)-?(\d\d)")


class PdfImportError(ValueError):
    pass


class PlannerPage(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.dates = []
        self.csrf = ""
        self.row = ""
        self._date_select = False
        self._option = None
        self._pdf_form = False
        self.fields = {}
        self._service_table = False
        self._service_row = False
        self._service_details = None
        self._person = ""
        self._row_fields = []
        self.sources = []
        self._column = 0
        self._duty = ""
        self._has_person = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "select" and attrs.get("name") == "day":
            self._date_select = True
        elif tag == "option" and self._date_select:
            self._option = [attrs.get("value", ""), ""]
        elif tag == "table" and "service-table" in attrs.get("class", "").split():
            self._service_table = True
        elif tag == "tr" and self._service_table:
            self._service_row = True
            self._person = ""
            self._row_fields = []
            self._column = 0
            self._duty = ""
            self._has_person = False
        elif tag == "td" and self._service_row:
            self._column += 1
        elif tag == "details" and self._service_row and "service-manual-inline" in attrs.get("class", "").split():
            self._service_details = {}
        elif tag == "form":
            self._pdf_form = attrs.get("action") == "/werkzeuge/gottesdienst/pdf"
        elif tag == "input":
            name = attrs.get("name")
            if self._service_row and name == "person" and attrs.get("form") == "service-assignments":
                self._person = attrs.get("value", "")
                self._has_person = True
            elif self._service_details is not None and name in ("manual_field", "manual_value"):
                self._service_details[name] = attrs.get("value", "")
            elif self._pdf_form and name == "csrf_token":
                self.csrf = attrs.get("value", "")
            elif self._pdf_form and name == "row":
                self.row = attrs.get("value", "")

    def handle_data(self, data):
        if self._option is not None:
            self._option[1] += data
        if self._service_row and self._column == 1:
            self._duty += data

    def handle_endtag(self, tag):
        if tag == "option" and self._option is not None:
            index, text = self._option
            try:
                day = datetime.strptime(text.strip(), "%d.%m.%Y").date()
                if index.isdigit():
                    self.dates.append({"date": day.isoformat(), "row": index})
            except ValueError:
                pass
            self._option = None
        elif tag == "select":
            self._date_select = False
        elif tag == "details" and self._service_details is not None:
            self._row_fields.append(self._service_details)
            self._service_details = None
        elif tag == "tr" and self._service_row:
            duty = _clean(self._duty)
            if self._has_person and duty:
                source_id = "planner:" + _key(duty)
                if not PLANNER_SOURCE_RE.fullmatch(source_id) or any(source["id"] == source_id for source in self.sources):
                    raise PlannerImportError("Dienst in der PrivatePlanner-Tagesübersicht nicht eindeutig")
                self.sources.append({"id": source_id, "title": duty, "person": _clean(self._person)[:MAX_PERSON]})
            for entry in self._row_fields:
                key = _key(entry.get("manual_field", ""))
                manual = _clean(entry.get("manual_value", ""))
                person = _clean(self._person)
                if key:
                    if key in self.fields:
                        raise PlannerImportError("Ablauf-Feld in der PrivatePlanner-Tagesübersicht mehrfach vorhanden")
                    if key in {"lied1", "lied2", "lied3", "lied4", "lied5", "lied6"}:
                        self.fields[key] = manual
                    else:
                        self.fields[key] = " - ".join(filter(None, (person, manual)))
            self._service_row = False
        elif tag == "table" and self._service_table:
            self._service_table = False
        elif tag == "form":
            self._pdf_form = False


def next_saturday(today: date) -> date:
    return today + timedelta(days=(5 - today.weekday()) % 7)


class PlannerImportError(ValueError):
    pass


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def _planner_opener():
    return build_opener(ProxyHandler({}), HTTPCookieProcessor(CookieJar()), _NoRedirect())


def _planner_read(opener, path, data=None, limit=MAX_PLANNER_PAGE):
    token_file = os.environ.get(PLANNER_TOKEN_FILE_ENV, "").strip()
    try:
        token = (Path(token_file).read_text(encoding="utf-8").strip() if token_file
                 else os.environ.get(PLANNER_TOKEN_ENV, "").strip())
    except OSError as exc:
        raise PlannerImportError("PrivatePlanner-Zugriff ist nicht konfiguriert") from exc
    if not token:
        raise PlannerImportError("PrivatePlanner-Zugriff ist nicht konfiguriert")
    try:
        request = UrlRequest(PLANNER_URL + path, data=data, headers={"Authorization": f"Bearer {token}"})
        with opener.open(request, timeout=8) as response:
            content = response.read(limit + 1)
    except (OSError, URLError, TimeoutError) as exc:
        raise PlannerImportError("PrivatePlanner nicht erreichbar oder Anfrage abgelehnt") from exc
    if len(content) > limit:
        raise PlannerImportError("Antwort des PrivatePlanner ist zu groß")
    return content


def _planner_page(opener, row=None):
    path = "/werkzeuge?" + urlencode({"view": "service", **({"day": row} if row is not None else {})})
    page = PlannerPage()
    content = _planner_read(opener, path)
    try:
        page.feed(content.decode("utf-8"))
    except PlannerImportError:
        raise
    except (UnicodeError, ValueError) as exc:
        raise PlannerImportError("PrivatePlanner-Seite konnte nicht gelesen werden") from exc
    if not page.dates:
        raise PlannerImportError("Keine Gottesdiensttermine im PrivatePlanner gefunden")
    return page


def planner_dates():
    return _planner_page(_planner_opener()).dates


def planner_fields(day: date):
    opener = _planner_opener()
    dates = _planner_page(opener).dates
    rows = [entry["row"] for entry in dates if entry["date"] == day.isoformat()]
    if len(rows) != 1:
        raise PlannerImportError("Das ausgewählte Datum ist im PrivatePlanner nicht eindeutig vorhanden")
    page = _planner_page(opener, rows[0])
    if page.row != rows[0] or not any(
        entry["date"] == day.isoformat() and entry["row"] == rows[0] for entry in page.dates
    ):
        raise PlannerImportError("Der gewählte Gottesdienst konnte im PrivatePlanner nicht geöffnet werden")
    if not page.fields:
        raise PlannerImportError("Keine Ablauf-Felder in der PrivatePlanner-Tagesübersicht gefunden")
    return {**page.fields, "__sources": page.sources}


def _key(text: str) -> str:
    """Lower case, umlauts spelled out, only letters and digits."""
    text = text.casefold().replace("ä", "ae").replace("ö", "oe").replace("ü", "ue").replace("ß", "ss")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if c.isascii() and c.isalnum())


def _clean(value) -> str:
    return " ".join(str(value or "").split())


def read_form_fields(data: bytes) -> Dict[str, str]:
    """The filled text fields of a PDF form: {normalized name: value}."""
    if not data.startswith(b"%PDF"):
        raise PdfImportError("not a PDF file")
    if len(data) > MAX_PDF_BYTES:
        raise PdfImportError(f"PDF larger than {MAX_PDF_BYTES // (1024 * 1024)} MB")
    from pypdf import PdfReader  # only needed here; keeps the service start light

    try:
        fields = PdfReader(io.BytesIO(data)).get_fields() or {}
    except Exception as exc:  # noqa: BLE001 - any broken PDF is just "unreadable"
        raise PdfImportError(f"PDF unreadable: {type(exc).__name__}") from exc
    result = {}
    for name, field in fields.items():
        value = field.get("/V") if hasattr(field, "get") else None
        if isinstance(value, (str, bytes)) or value is None:
            text = _clean(value.decode("latin-1") if isinstance(value, bytes) else value)
            key = _key(str(name))
            if text or key not in result:
                result[key] = text
    return result


def parse_ablauf(fields: Dict[str, str]) -> dict:
    """Songs and persons of the service from the form fields."""
    known = {name for point in ABLAUF for name in point[2]}
    if not known & set(fields):
        raise PdfImportError("no fields of the Gottesdienstablauf form found")
    songs, points = [], []
    for point_id, title, names, keywords in ABLAUF:
        values = []
        for name in names:
            value = fields.get(name, "")
            if value and name in _GROUP_LABELS:
                value = f"{value} ({_GROUP_LABELS[name]})"
            if value and value not in values:
                values.append(value)
        if keywords == (_SONG,):
            if values:
                songs.append(values[0][:200])
        else:
            points.append({"id": point_id, "title": title, "person": ", ".join(values)[:MAX_PERSON]})
    return {"songs": songs, "points": points}


def is_spotlight_title(title: str) -> bool:
    """The Mission Spotlight row (instead of the Missionsbericht): never gets a person from the PDF."""
    return re.search(r"missions?spotlight", _key(title)) is not None


def _row_score(point_id: str, title: str) -> int:
    keywords = next(point[3] for point in ABLAUF if point[0] == point_id)
    title = _key(title)
    if keywords[0] in title:
        return 10
    return 5 if any(k in title for k in keywords[1:]) else 0


def assign_persons(rows: List[dict], persons: List[dict], mapping: Optional[Dict[int, str]] = None) -> Tuple[List[dict], List[dict]]:
    """Put the persons of the PDF into the template rows.

    persons: [{"id": point id, "person": name}] in the order of the service.
    Each point goes to at most one row and the order is kept (best overall
    match of the titles), so a template without e.g. "Gebet im Knien" does
    not shift everything after it. Song slots and the Mission Spotlight row are
    left out. Returns the rows (copies; "_point" marks the row a point found)
    and the points with a name that found no row.
    """
    mapping = mapping or {}
    chosen = {point for point in mapping.values() if point}
    by_id = {person["id"]: person for person in persons}
    candidates = [i for i, row in enumerate(rows)
                  if i not in mapping and not row.get("song_slot") and not is_spotlight_title(row["title"])]
    persons = [person for person in persons if person["id"] in POINT_IDS]
    n, m = len(persons), len(candidates)
    score = [[_row_score(p["id"], rows[i]["title"]) for i in candidates] for p in persons]
    best = [[0] * (m + 1) for _ in range(n + 1)]
    for a in range(n - 1, -1, -1):
        for b in range(m - 1, -1, -1):
            take = score[a][b] + best[a + 1][b + 1] if score[a][b] else 0
            best[a][b] = max(take, best[a + 1][b], best[a][b + 1])
    result = [dict(row) for row in rows]
    for index, point in mapping.items():
        if point and point in by_id:
            result[index]["_point"] = point
            result[index]["person"] = by_id[point]["person"]
    unassigned = []
    a = b = 0
    while a < n:
        if b < m and score[a][b] and best[a][b] == score[a][b] + best[a + 1][b + 1]:
            result[candidates[b]]["_point"] = persons[a]["id"]  # which row the point found (also without a name)
            if persons[a]["person"]:
                result[candidates[b]]["person"] = persons[a]["person"]
            a, b = a + 1, b + 1
        elif b < m and best[a][b] == best[a][b + 1]:
            b += 1
        else:
            if persons[a]["person"] and persons[a]["id"] not in chosen:
                unassigned.append(persons[a])
            a += 1
    return result, unassigned


def validated_persons(value) -> List[dict]:
    if not isinstance(value, list) or len(value) > len(POINT_IDS) + 100:
        raise PdfImportError("persons must be a list of {id, person}")
    result = []
    for entry in value:
        if (not isinstance(entry, dict) or not valid_person_source(entry.get("id"))
                or not isinstance(entry.get("person", ""), str)):
            raise PdfImportError("persons must be a list of {id, person}")
        person = _clean(entry.get("person"))
        if len(person) > MAX_PERSON:
            raise PdfImportError(f"person must be at most {MAX_PERSON} characters")
        title = next((p[1] for p in ABLAUF if p[0] == entry["id"]), entry["id"])
        result.append({"id": entry["id"], "title": title, "person": person})
    order = [p[0] for p in ABLAUF]
    return sorted(result, key=lambda p: order.index(p["id"]) if p["id"] in order else len(order))


def valid_person_source(value) -> bool:
    return isinstance(value, str) and (value in POINT_IDS or PLANNER_SOURCE_RE.fullmatch(value) is not None)


def _date_from(filename: str) -> Optional[str]:
    match = _DATE_RE.search(filename)
    if not match:
        return None
    try:
        return datetime(*map(int, match.groups())).date().isoformat()
    except ValueError:
        return None


class ProgramPdfStore:
    """The last imported Ablauf, kept across restarts."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = asyncio.Lock()
        last = read_json(path, dict, default={})
        self._last = last if last.get("points") else None

    async def last(self) -> Optional[dict]:
        async with self._lock:
            return dict(self._last) if self._last else None

    async def save(self, ablauf: dict) -> None:
        async with self._lock:
            self._last = dict(ablauf)
            await write_json_async(self._path, self._last, ensure_ascii=False)


# ---- HTTP ------------------------------------------------------------------------

@router.post("/program/pdf")
async def import_pdf(request: Request, filename: str = ""):
    store = request.app.state.program_pdf
    if store is None:
        return fail("PDF import unavailable", 503)
    length = request.headers.get("content-length", "")
    if length.isdigit() and int(length) > MAX_PDF_BYTES:
        return fail(f"PDF larger than {MAX_PDF_BYTES // (1024 * 1024)} MB", 413)
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_PDF_BYTES:
            return fail(f"PDF larger than {MAX_PDF_BYTES // (1024 * 1024)} MB", 413)
    filename = _clean(Path(filename.replace("\\", "/")).name)[:120]
    try:
        fields = await asyncio.to_thread(read_form_fields, bytes(data))
        ablauf = parse_ablauf(fields)
    except PdfImportError as exc:
        return fail(str(exc))
    ablauf.update(filename=filename, date=_date_from(filename),
                  imported_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    await store.save(ablauf)
    log.info("Gottesdienstablauf imported: %s (%s songs, %s persons)", filename or "(no name)",
             len(ablauf["songs"]), sum(bool(p["person"]) for p in ablauf["points"]))
    return {"ok": True, "ablauf": ablauf}


@router.get("/program/pdf")
async def last_pdf(request: Request):
    store = request.app.state.program_pdf
    return {"ablauf": await store.last() if store is not None else None}


@router.get("/program/planner")
async def get_planner_dates():
    try:
        dates = await asyncio.to_thread(planner_dates)
    except PlannerImportError as exc:
        return fail(str(exc), 502)
    return {"dates": [entry["date"] for entry in dates], "next_saturday": next_saturday(date.today()).isoformat()}


@router.post("/program/planner")
async def import_planner(request: Request, day: date):
    store = request.app.state.program_pdf
    if store is None:
        return fail("PDF import unavailable", 503)
    try:
        fields = await asyncio.to_thread(planner_fields, day)
        ablauf = parse_ablauf(fields)
        ablauf["sources"] = fields.get("__sources", [])
    except (PlannerImportError, PdfImportError) as exc:
        return fail(str(exc), 502)
    ablauf.update(filename=f"PrivatePlanner-{day.isoformat()}", date=day.isoformat(),
                  imported_at=datetime.now().astimezone().isoformat(timespec="seconds"))
    await store.save(ablauf)
    return {"ok": True, "ablauf": ablauf}
