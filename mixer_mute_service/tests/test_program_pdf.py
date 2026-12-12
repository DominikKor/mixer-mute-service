"""Gottesdienstablauf PDF import (app/program_pdf.py).

Verifies: the text fields of a filled form are read (nested names like
"Begrüßung1.Stunde" too), songs and persons come out in the order of the
service, the persons land in the template rows with matching titles (order
kept, a missing row does not shift the rest, song slots left out), a bare
hymn book number finds its song, the import is kept across restarts, and
non-PDFs, foreign forms and bad persons are refused.
"""

import io
import os
import pathlib
import tempfile
from datetime import date
from unittest.mock import patch

_tmp = pathlib.Path(tempfile.mkdtemp(prefix="mixer_program_pdf_"))
(_tmp / "config.yaml").write_text("mixer:\n  ip: 127.0.0.1\n  port: 9\n  max_channels: 8\n")
os.environ["MIXER_CONFIG"] = str(_tmp / "config.yaml")

from fastapi.testclient import TestClient  # noqa: E402
from pypdf import PdfWriter  # noqa: E402
from pypdf.generic import ArrayObject, DictionaryObject, NameObject, TextStringObject  # noqa: E402

from app.main import app  # noqa: E402
from app.program_pdf import (PlannerImportError, PlannerPage, _planner_read, assign_persons, next_saturday,  # noqa: E402
                             parse_ablauf, planner_fields, read_form_fields)
from app.program_templates import match_lines  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok  ' if cond else 'FAIL'} {name}")


def make_pdf(fields):
    """A one-page PDF form; "a.b" names become a parent "a" with a kid "b"."""
    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    top = ArrayObject()
    for name, value in fields.items():
        field = DictionaryObject({NameObject("/FT"): NameObject("/Tx")})
        if value is not None:
            field[NameObject("/V")] = TextStringObject(value)
        if "." in name:
            parent_name, kid_name = name.split(".", 1)
            field[NameObject("/T")] = TextStringObject(kid_name)
            parent = DictionaryObject({NameObject("/T"): TextStringObject(parent_name)})
            parent_ref = writer._add_object(parent)
            field[NameObject("/Parent")] = parent_ref
            parent[NameObject("/Kids")] = ArrayObject([writer._add_object(field)])
            top.append(parent_ref)
        else:
            field[NameObject("/T")] = TextStringObject(name)
            top.append(writer._add_object(field))
    writer._root_object[NameObject("/AcroForm")] = writer._add_object(
        DictionaryObject({NameObject("/Fields"): top}))
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


FORM = {
    "Begrüßung1.Stunde": "Anna Leiterin",
    "Textlesung": "Viktor Leser",
    "Lied1": "101",
    "GebetKnie": "Anna Leiterin",
    "Missionsbericht": "Dora Mission",
    "Lied2": "102",
    "Bibelgespräch1": "Klaus Eins",
    "Bibelgespräch2": "Mia Zwei",
    "BibelgesprächJugend": "Jan Jung",
    "KinderSabbatschule": None,
    "Lied3": "Dir sei Ehre",
    "Bekannmachungen": "Anna Leiterin",
    "Predigt": "J. Prediger",
    "Musikbeitrag2": None,
    "Segenswort": "J. Prediger",
}


def parsing():
    print("== reading the form ==")
    page = PlannerPage()
    page.feed('<select name="day"><option value="">Datum auswählen</option>'
              '<option value="2">12.12.2026</option><option value="3">19.12.2026</option></select>'
              '<form action="/werkzeuge/gottesdienst/pdf"><input name="csrf_token" value="token">'
              '<input name="row" value="2"></form>')
    check("planner dates and form", page.dates == [{"date": "2026-12-12", "row": "2"},
                                                   {"date": "2026-12-19", "row": "3"}]
          and page.csrf == "token" and page.row == "2")
    check("next Saturday includes today", next_saturday(date(2026, 12, 12)) == date(2026, 12, 12)
          and next_saturday(date(2026, 12, 13)) == date(2026, 12, 19)
          and next_saturday(date(2026, 12, 9)) == date(2026, 12, 12))
    page = PlannerPage()
    page.feed('<table class="service-table"><tr><td>Musik</td><td>'
              '<input name="person" form="service-assignments" value="Musiker"></td><td>'
              '<details class="service-manual-inline"><input name="manual_field" value="Lied1">'
              '<input name="manual_value" value="101"></details></td></tr>'
              '<tr><td>Predigt</td><td><input name="person" form="service-assignments" value="Anna"></td><td>'
              '<details class="service-manual-inline"><input name="manual_field" value="Predigt">'
              '<input name="manual_value" value="Thema"></details></td></tr></table>')
    check("planner overview resolves songs and persons", page.fields == {"lied1": "101", "predigt": "Anna - Thema"} and parse_ablauf(page.fields)["songs"] == ["101"])
    fields = read_form_fields(make_pdf(FORM))
    check("nested and umlaut names normalized", fields.get("begruessung1stunde") == "Anna Leiterin"
          and fields.get("bibelgespraechjugend") == "Jan Jung")
    check("empty field read as empty", fields.get("musikbeitrag2") == "")
    ablauf = parse_ablauf(fields)
    check("songs in order", ablauf["songs"] == ["101", "102", "Dir sei Ehre"])
    points = {p["id"]: p for p in ablauf["points"]}
    check("persons by point", points["begruessung1"]["person"] == "Anna Leiterin"
          and points["predigt"]["person"] == "J. Prediger"
          and points["bekanntmachungen"]["person"] == "Anna Leiterin")
    check("several leaders of the Bibelgespräch joined",
          points["bibelgespraech"]["person"] == "Klaus Eins, Mia Zwei, Jan Jung (Jugend)")
    check("unfilled points kept empty", points["musik2"]["person"] == "" and points["klaviermusik"]["person"] == "")
    for name, data in [("not a PDF", b"hello"), ("foreign form", make_pdf({"Name": "x"})),
                       ("broken PDF", b"%PDF-1.7\n garbage")]:
        try:
            parse_ablauf(read_form_fields(data))
            check(f"{name} refused", False)
        except ValueError:
            check(f"{name} refused", True)


def row(title, slot=False):
    return {"time": "10:00", "title": title, "person": "", "song_slot": slot}


def assigning():
    print("== persons into template rows ==")
    rows = [row("Klaviermusik"), row("Begrüßung"), row("Textlesung"), row("Lied", True), row("Gebet"),
            row("Missionsbericht"), row("Lied", True), row("Bibelgespräch"), row("Gebet"),
            row("Begrüßung zur Predigt"), row("Gebet für die Predigt"), row("Predigt"),
            row("Gebet des Predigers"), row("Segen"), row("Klaviermusik")]
    persons = [
        {"id": "begruessung1", "title": "Begrüßung", "person": "A"},
        {"id": "textlesung", "title": "Textlesung", "person": "B"},
        {"id": "gebet_knie", "title": "Gebet im Knien", "person": "C"},
        {"id": "missionsbericht", "title": "Missionsbericht", "person": "D"},
        {"id": "dankgebet", "title": "Dankgebet", "person": "E"},
        {"id": "bibelgespraech", "title": "Bibelgespräch", "person": "F"},
        {"id": "gebet_ende1", "title": "Gebet", "person": "G"},
        {"id": "begruessung2", "title": "Begrüßung", "person": "H"},
        {"id": "bekanntmachungen", "title": "Bekanntmachungen", "person": "I"},
        {"id": "gebet_predigt", "title": "Gebet für die Predigt", "person": "J"},
        {"id": "predigt", "title": "Predigt", "person": "K"},
        {"id": "gebet_abschluss", "title": "Gebet des Predigers", "person": "K"},
        {"id": "segen", "title": "Segenswort", "person": "K"},
        {"id": "klaviermusik", "title": "Klaviermusik", "person": ""},
    ]
    result, unassigned = assign_persons(rows, persons)
    check("rows matched in order", [r["person"] for r in result] == [
        "", "A", "B", "", "C", "D", "", "F", "G", "H", "J", "K", "K", "K", ""])
    check("points without a row reported (empty ones not)",
          [p["id"] for p in unassigned] == ["dankgebet", "bekanntmachungen"])
    check("template rows not changed", all(r["person"] == "" for r in rows))
    manual, missing = assign_persons(rows, persons, {1: "predigt", 11: "predigt", 2: ""})
    check("manual mappings override titles and can reuse a point", manual[1]["person"] == "K"
          and manual[11]["person"] == "K" and manual[2]["person"] == ""
          and not any(p["id"] == "predigt" for p in missing))
    print("== bare book numbers ==")
    library = {
        "a.foil": {"title": "Lied A", "titles": ["Lied A"], "books": [{"name": "Gemeindelieder", "number": "101"}]},
        "b.foil": {"title": "Lied B", "titles": ["Lied B"], "books": [{"name": "Gemeindelieder", "number": "102"},
                                                                      {"name": "Jugendlieder", "number": "7"}]},
        "c.foil": {"title": "Lied C", "titles": ["Lied C"], "books": [{"name": "Jugendlieder", "number": "102"}]},
    }
    m = {r["line"]: r for r in match_lines(["101", "102"], library)}
    check("unique number found", m["101"]["song_id"] == "a.foil")
    check("number in two books left open", m["102"]["song_id"] is None and len(m["102"]["candidates"]) == 2)


def planner():
    print("== PrivatePlanner overview ==")
    calls = []
    page = ('<select name="day"><option value="0">12.12.2026</option>'
            '<option value="1">19.12.2026</option></select>'
            '<form action="/werkzeuge/gottesdienst/pdf"><input name="csrf_token" value="token">'
            '<input name="row" value="1"></form>'
            '<table class="service-table"><tr><td><input name="person" form="service-assignments" value="Anna">'
            '</td><td><details class="service-manual-inline"><input name="manual_field" value="Predigt">'
            '<input name="manual_value" value=""></details></td></tr></table>').encode()

    def fake_read(opener, path, data=None, limit=None):
        calls.append((path, data))
        return page

    with patch("app.program_pdf._planner_read", side_effect=fake_read):
        fields = planner_fields(date(2026, 12, 19))
        check("selected row read without PDF request", len(calls) == 2 and calls[1][0].endswith("day=1") and all(data is None for path, data in calls) and fields["predigt"] == "Anna")
        calls.clear()
        try:
            planner_fields(date(2026, 12, 26))
            check("missing date refused", False)
        except PlannerImportError:
            check("missing date refused without PDF request", len(calls) == 1)
        calls.clear()
        try:
            planner_fields(date(2026, 12, 12))
            check("changed row refused", False)
        except PlannerImportError:
            check("changed row refused without PDF request", len(calls) == 2)


def planner_cases():
    page = PlannerPage()
    page.feed('<table class="service-table"><tr><td>'
              '<input name="person" form="service-assignments" value="Musiker"></td><td>'
              '<details class="service-manual-inline"><input name="manual_field" value="Lied1">'
              '<input name="manual_value" value=""></details>'
              '<details class="service-manual-inline"><input name="manual_field" value="Lied2">'
              '<input name="manual_value" value="202"></details></td></tr>'
              '<tr><td>Nicht zugeordnet</td><td>-</td><td><details class="service-manual-inline">'
              '<input name="manual_field" value="Predigt"><input name="manual_value" value="Gastreferent">'
              '</details></td></tr></table>')
    ablauf = parse_ablauf(page.fields)
    check("empty song does not import musician", ablauf["songs"] == ["202"])
    check("unassigned manual field has no previous person", next(p for p in ablauf["points"] if p["id"] == "predigt")["person"] == "Gastreferent")
    duplicate = PlannerPage()
    try:
        duplicate.feed('<table class="service-table"><tr><td><details class="service-manual-inline">'
                       '<input name="manual_field" value="Lied1"></details>'
                       '<details class="service-manual-inline"><input name="manual_field" value="Lied1">'
                       '</details></td></tr></table>')
        check("duplicate fields refused", False)
    except PlannerImportError:
        check("duplicate fields refused", True)


def planner_transport():
    print("== PrivatePlanner HTTPS transport ==")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def read(self, _limit):
            return b"service page"

    class Opener:
        def open(self, request, timeout):
            self.request = request
            self.timeout = timeout
            return Response()

    opener = Opener()
    with patch.dict(os.environ, {"PRIVATEPLANNER_MIXER_TOKEN": "test-mixer-token"}):
        with patch("app.program_pdf.PLANNER_URL", "https://planner.example"):
            content = _planner_read(opener, "/werkzeuge?view=service")
    check("HTTPS request carries bearer token", content == b"service page"
          and opener.request.full_url == "https://planner.example/werkzeuge?view=service"
          and opener.request.get_header("Authorization") == "Bearer test-mixer-token"
          and opener.timeout == 8)

    with patch.dict(os.environ, {"PRIVATEPLANNER_MIXER_TOKEN": ""}):
        try:
            _planner_read(opener, "/werkzeuge?view=service")
            check("missing token refused before request", False)
        except PlannerImportError:
            check("missing token refused before request", True)

    token_file = _tmp / "privateplanner-token.txt"
    token_file.write_text("file-based-token\n", encoding="utf-8")
    with patch.dict(os.environ, {"PRIVATEPLANNER_MIXER_TOKEN_FILE": str(token_file)}):
        with patch("app.program_pdf.PLANNER_URL", "https://planner.example"):
            _planner_read(opener, "/werkzeuge?view=service")
    check("service token file is read", opener.request.get_header("Authorization") == "Bearer file-based-token")
    token_file.unlink()


def api():
    with TestClient(app) as client:
        print("== HTTP ==")
        check("nothing imported yet", client.get("/program/pdf").json()["ablauf"] is None)
        r = client.post("/program/pdf?filename=Gottesdienstablauf-20261126.pdf", content=make_pdf(FORM),
                        headers={"Content-Type": "application/pdf"})
        ablauf = r.json().get("ablauf", {})
        check("imported", r.status_code == 200 and ablauf["songs"] == ["101", "102", "Dir sei Ehre"]
              and ablauf["date"] == "2026-11-26" and ablauf["filename"] == "Gottesdienstablauf-20261126.pdf")
        check("not a PDF refused", client.post("/program/pdf", content=b"nope").status_code == 400)
        check("too large refused", client.post("/program/pdf", content=b"%PDF" + b"0" * (5 * 1024 * 1024)).status_code == 413)

        with patch("app.program_pdf.planner_dates", return_value=[{"date": "2026-12-19", "row": "1"}]):
            result = client.get("/program/planner")
            check("planner dates exposed", result.status_code == 200 and result.json()["dates"] == ["2026-12-19"])
        with patch("app.program_pdf.planner_fields", return_value=read_form_fields(make_pdf(FORM))) as fetch:
            result = client.post("/program/planner?day=2026-12-19")
            imported = result.json().get("ablauf", {})
            check("planner import stored with selected date", result.status_code == 200
                  and imported["date"] == "2026-12-19" and imported["songs"] == ablauf["songs"]
                  and client.get("/program/pdf").json()["ablauf"]["date"] == "2026-12-19"
                  and fetch.call_args.args == (date(2026, 12, 19),))
        with patch("app.program_pdf.planner_fields", side_effect=PlannerImportError("offline")):
            result = client.post("/program/planner?day=2026-12-12")
            check("planner failure preserves last import", result.status_code == 502
                  and client.get("/program/pdf").json()["ablauf"]["date"] == "2026-12-19")

        overview = ('<select name="day"><option value="1">19.12.2026</option></select>'
                    '<form action="/werkzeuge/gottesdienst/pdf"><input name="row" value="1"></form>'
                    '<table class="service-table"><tr><td>Musikbegleitung</td><td>'
                    '<input name="person" form="service-assignments" value="Musiker"></td><td>'
                    '<details class="service-manual-inline"><input name="manual_field" value="Lied1">'
                    '<input name="manual_value" value="101"></details></td></tr><tr><td>Predigt</td><td>'
                    '<input name="person" form="service-assignments" value="Anna"></td><td>'
                    '<details class="service-manual-inline"><input name="manual_field" value="Predigt">'
                    '<input name="manual_value" value=""></details></td></tr><tr><td>Bibelgespräch 1</td><td>'
                    '<input name="person" form="service-assignments" value="Bogdan"></td><td>-</td></tr></table>').encode()
        with patch("app.program_pdf._planner_read", return_value=overview):
            result = client.post("/program/planner?day=2026-12-19")
            imported = result.json().get("ablauf", {})
            check("HTTP import reads flattened-PDF planner overview", result.status_code == 200
                  and imported["songs"] == ["101"]
                  and next(p for p in imported["points"] if p["id"] == "predigt")["person"] == "Anna")
            check("individual duties retained", next(p for p in imported["sources"]
                if p["id"] == "planner:bibelgespraech1")["person"] == "Bogdan")
        with patch("app.program_pdf.planner_fields", return_value=read_form_fields(make_pdf(FORM))):
            client.post("/program/planner?day=2026-12-19")

        ids = [client.post("/program/items", json={"time": t, "title": title, "person": "", "group": ""}).json()["item"]["id"]
               for t, title in [("09:30", "Begrüßung"), ("09:35", "Lied"), ("10:30", "Predigt")]]
        tpl = client.post("/program/templates", json={"name": "GD", "slots": [ids[1]]}).json()["template"]
        persons = [{"id": p["id"], "person": p["person"]} for p in ablauf["points"]]
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": persons})
        check("preview with persons", [x["person"] for x in r.json()["rows"]] == ["Anna Leiterin", "", "J. Prediger"]
              and "textlesung" in [p["id"] for p in r.json()["unassigned"]])
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"songs": [], "persons": persons})
        check("applied with persons", [i["person"] for i in r.json()["items"]] == ["Anna Leiterin", "", "J. Prediger"])
        check("unknown point refused", client.post(f"/program/templates/{tpl['id']}/apply", json={
            "songs": [], "persons": [{"id": "lied1", "person": "x"}]}).status_code == 400)

        mapping_url = f"/program/templates/{tpl['id']}/person-mapping"
        mapping = client.get(mapping_url).json()
        check("mapping excludes song slots", [row["title"] for row in mapping["rows"]] == ["Begrüßung", "Predigt"])
        row_key = mapping["rows"][0]["key"]
        check("manual source saved", client.put(mapping_url, json={"row": row_key, "point": "predigt"}).status_code == 200)
        check("unknown mapping source refused", client.put(mapping_url, json={"row": row_key, "point": "lied1"}).status_code == 400)
        check("unknown row refused", client.put(mapping_url, json={"row": "missing", "point": "predigt"}).status_code == 409)
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": persons})
        check("preview uses manual source", [x["person"] for x in r.json()["rows"]] == ["J. Prediger", "", "J. Prediger"])
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"songs": [], "persons": persons})
        check("apply matches preview", [x["person"] for x in r.json()["items"]] == ["J. Prediger", "", "J. Prediger"])
        client.put(mapping_url, json={"row": row_key, "point": ""})
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": persons})
        check("do not change preserves existing person", r.json()["rows"][0]["person"] == "J. Prediger")
        with patch("app.program_pdf._planner_read", return_value=overview):
            imported = client.post("/program/planner?day=2026-12-19").json()["ablauf"]
        check("individual duty offered", any(point["id"] == "planner:bibelgespraech1"
              for point in client.get(mapping_url).json()["points"]))
        check("individual duty mapping saved", client.put(mapping_url, json={
            "row": row_key, "point": "planner:bibelgespraech1"}).status_code == 200)
        direct_persons = persons + [{"id": p["id"], "person": p["person"]} for p in imported["sources"]]
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": direct_persons})
        check("individual duty in preview", r.status_code == 200 and r.json()["rows"][0]["person"] == "Bogdan")
        before = client.get("/program/items").json()
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"songs": [], "persons": persons})
        check("missing duty refuses changes", r.status_code == 400 and client.get("/program/items").json() == before)
        empty_persons = [{**person, "person": ""} if person["id"] == "planner:bibelgespraech1" else person
                 for person in direct_persons]
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": empty_persons})
        check("empty duty clears old person", r.status_code == 200 and r.json()["rows"][0]["person"] == "")

    with TestClient(app) as client:
        check("kept across restarts", (client.get("/program/pdf").json()["ablauf"] or {}).get("songs") == ["101"])
        mapping = client.get(mapping_url).json()
        check("manual mapping survives restart", mapping["rows"][0]["point"] == "planner:bibelgespraech1")
        for item_id in ids:
            client.delete(f"/program/items/{item_id}")
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": direct_persons})
        check("mapping works when creating program from template", r.status_code == 200 and r.json()["rows"][0]["person"] == "Bogdan")
        client.post("/program/items", json={"time": "09:30", "title": "Umbenannt", "person": "", "group": ""})
        r = client.post(f"/program/templates/{tpl['id']}/apply", json={"dry_run": True, "songs": [], "persons": direct_persons})
        check("changed program refuses stale mapping", r.status_code == 409 and client.get(mapping_url).json()["unavailable"] == 1)
        check("reset mappings", client.delete(mapping_url).status_code == 200
              and client.get(mapping_url).json()["rows"][0]["point"] is None)


def main():
    parsing()
    assigning()
    planner()
    planner_cases()
    planner_transport()
    api()
    print(f"\n{PASS} passed, {FAIL} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
