"""Song display (app/foil.py, app/songs.py) with the display agent stubbed.

Verifies: .foil parsing (order with a repeated refrain, old DOCTYPE accepted,
entities refused, songs without text refused), settings validation, reading
the library through the agent, the slide sequence show -> next -> ... ->
blank after the last slide -> back, blank/hide, that a failing agent leaves
the live state alone, and program rows with a song (unknown songs refused,
starting a row shows its first slide).
"""

import json
import os
import urllib.error
from urllib.parse import quote

from tests.helpers import use_app_config  # noqa: E402

_tmp = use_app_config("mixer_songs_",
    "desktop_display:\n  enabled: true\n  token_env: SONG_TEST_TOKEN\n  profiles: {}\n")
os.environ["SONG_TEST_TOKEN"] = "test-token"

from fastapi.testclient import TestClient  # noqa: E402

import app.songs as songs  # noqa: E402
from app.foil import FoilError, parse_foil  # noqa: E402
import app.display_agent as display_agent  # noqa: E402
from app.main import app  # noqa: E402

PASS = 0
FAIL = 0


def check(name, cond):
    global PASS, FAIL
    PASS, FAIL = (PASS + 1, FAIL) if cond else (PASS, FAIL + 1)
    print(f"  {'ok  ' if cond else 'FAIL'} {name}")


SONG = """<?xml version="1.0" encoding="UTF-8"?>
<foilpresenterfolie version="00300.000105">
<titel><titelstring>Allein deine Gnade</titelstring><titelstring>Your grace</titelstring></titel>
<reihenfolge><name>Standard</name>
<strophennummer>2</strophennummer><strophennummer>0</strophennummer>
<strophennummer>2</strophennummer><strophennummer>1</strophennummer>
<strophennummer>7</strophennummer></reihenfolge>
<strophen>
<strophe><key>1</key><text>Erste Strophe
zweite Zeile</text></strophe>
<strophe><key>2</key><text>Zweite Strophe</text></strophe>
<strophe><key>Ref</key><text>Refrain</text></strophe>
</strophen>
<copyright><font>Verdana</font><text>Text und Melodie: Test</text></copyright>
<buch><bucheintrag><name>Glauben Hoffen Singen</name><nummer>371</nummer></bucheintrag></buch>
</foilpresenterfolie>"""

OLD = """<?xml version="1.0" encoding="UTF-8"?><!DOCTYPE foilpresenterfolie SYSTEM "http://www.andreasbe.de/foil/foil.dtd">
<foilpresenterfolie version="00204.029004"><titel><titelstring>Lobe den Herren</titelstring></titel>
<strophen><strophe><key>1</key><text>Lobe den Herren</text></strophe><strophe><key>2</key><text>Lobe den Herren, der alles</text></strophe></strophen>
</foilpresenterfolie>"""


class FakeAgent:
    def __init__(self):
        self.calls = []
        self.fail = False
        self.old = False   # an agent from before the preview/alignment
        self.no_layout = False  # an agent from before the service's layout (no /song/metrics)
        self.files = []

    def __call__(self, url, token, payload, timeout):
        self.calls.append((url, token, payload))
        if self.fail:
            raise urllib.error.URLError("down")
        if url.endswith("/song/metrics"):
            if self.old or self.no_layout:
                raise urllib.error.HTTPError(url, 404, "Not Found", None, None)
            # 0.6 em per character at 100 px, a 1920 x 1080 screen.
            return {"ok": True, "width": 1920, "height": 1080, "ref": 100, "widths": [60] * len(payload["chars"])}
        if self.old and ("next" in payload or "align" in payload.get("style", {}) or "layout" in payload):
            raise urllib.error.HTTPError(url, 400, "Bad Request", None, None)
        if self.no_layout and "layout" in payload:
            raise urllib.error.HTTPError(url, 400, "Bad Request", None, None)
        if url.endswith("/songs/library"):
            return {"ok": True, "files": self.files, "truncated": False}
        return {"ok": True, "action": payload["action"]}

    def last(self):
        return [c for c in self.calls if not c[0].endswith("/song/metrics")][-1][2]

    def song_calls(self):
        return [c for c in self.calls if c[0].endswith("/song")]


def main():
    print("== foil parsing ==")
    song = parse_foil(SONG.encode())
    check("title and alternative titles", song["title"] == "Allein deine Gnade" and song["titles"] == ["Allein deine Gnade", "Your grace"])
    check("order with repeated refrain, out-of-range index skipped",
          [s["key"] for s in song["slides"]] == ["Ref", "1", "Ref", "2"])
    check("multi-line verse kept", song["slides"][1]["text"] == "Erste Strophe\nzweite Zeile")
    check("copyright and book", song["copyright"] == "Text und Melodie: Test"
          and song["books"] == [{"name": "Glauben Hoffen Singen", "number": "371"}])
    check("old file with external DOCTYPE: verses in file order",
          [s["key"] for s in parse_foil(OLD.encode())["slides"]] == ["1", "2"])
    for name, data in [
        ("entity definitions refused", b'<!DOCTYPE x [<!ENTITY a "b">]><foilpresenterfolie/>'),
        ("not XML refused", b"<foilpresenterfolie>"),
        ("other XML refused", b"<other/>"),
        ("song without text refused", b"<foilpresenterfolie><strophen><strophe><text></text></strophe></strophen></foilpresenterfolie>"),
    ]:
        try:
            parse_foil(data)
            check(name, False)
        except FoilError:
            check(name, True)

    agent = FakeAgent()
    display_agent._post = agent
    with TestClient(app) as client:
        print("== settings ==")
        s = client.get("/songs/settings").json()
        check("defaults: .11, monitor 2, full screen, title slide", s["target_ip"] == "192.168.188.11" and s["monitor"] == 2
              and s["fullscreen"] and s["title_slide"] is True)
        r = client.put("/songs/settings", json={"text_color": "red"})
        check("bad colour refused", r.status_code == 400 and "text_color" in r.json()["reason"])
        r = client.put("/songs/settings", json={"library_path": "foilpresenter"})
        check("relative path refused", r.status_code == 400)
        r = client.post("/songs/library/reload")
        check("reload without folder -> 400", r.status_code == 400)
        # The slide sequence below without title slide; it is tested on its own further down.
        r = client.put("/songs/settings", json={"library_path": r"C:\Users\Beamer\foilpresenter Bibliothek", "monitor": 3,
                                                "text_color": "#FFFF00", "title_slide": False})
        check("valid settings saved", r.status_code == 200 and r.json()["settings"]["monitor"] == 3
              and r.json()["settings"]["text_color"] == "#ffff00")
        check("stored in song_display.json", json.loads((_tmp / "song_display.json").read_text())["monitor"] == 3)

        print("== library ==")
        agent.files = [
            {"name": "Allein deine Gnade.foil", "xml": SONG},
            {"name": "Lobe den Herren.foil", "xml": OLD},
            {"name": "Kaputt.foil", "xml": "<nope"},
            {"name": "notes.txt", "xml": SONG},
        ]
        r = client.post("/songs/library/reload")
        check("library read through the agent", r.status_code == 200 and r.json()["count"] == 2
              and [e["file"] for e in r.json()["errors"]] == ["Kaputt.foil"])
        check("agent asked with the folder and token",
              agent.last() == {"path": r"C:\Users\Beamer\foilpresenter Bibliothek"} and agent.calls[-1][1] == "test-token"
              and agent.calls[-1][0] == "http://192.168.188.11:8766/songs/library")
        lst = client.get("/songs").json()["songs"]
        check("list sorted by title with slide counts",
              [(x["title"], x["slide_count"]) for x in lst] == [("Allein deine Gnade", 4), ("Lobe den Herren", 2)])
        r = client.get("/songs/" + quote("Allein deine Gnade.foil"))
        check("one song by file name", r.status_code == 200 and r.json()["slides"][0]["key"] == "Ref")
        check("unknown song -> 404", client.get("/songs/nope.foil").status_code == 404)

        print("== live slides ==")
        r = client.post("/songs/next")
        check("next without a song -> 409", r.status_code == 409)
        r = client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 0})
        p = agent.last()
        check("first slide shown with title and copyright", r.status_code == 200 and p["action"] == "show"
              and p["text"] == "Refrain" and p["title"] == "Allein deine Gnade" and p["copyright"] == "Text und Melodie: Test")
        check("screen settings sent", p["monitor"] == 3 and p["fullscreen"] is True
              and p["style"] == {"font": "Verdana", "font_size": 72, "text_color": "#ffff00",
                                 "background_color": "#000000", "align": "center"})
        check("next slide sent as preview", p["next"] == "Erste Strophe\nzweite Zeile")
        check("laid out by the service: lines and size for the agent's 1920x1080 screen",
              p["layout"]["screen"] == [1920, 1080] and p["layout"]["lines"] == ["Refrain"]
              and p["layout"]["px"] == 72 and p["layout"]["preview"]["lines"] == ["Erste Strophe", "zweite Zeile"])
        metrics = [c for c in agent.calls if c[0].endswith("/song/metrics")]
        check("font widths asked once, for the song's characters", len(metrics) == 1
              and set("Erste Strophe") <= set(metrics[0][2]["chars"]) and metrics[0][2]["font"] == "Verdana"
              and metrics[0][2]["monitor"] == 3)
        check("live state", r.json()["song_id"] == "Allein deine Gnade.foil" and r.json()["slide"] == 0
              and r.json()["song"]["title"] == "Allein deine Gnade")
        client.post("/songs/next")
        p = agent.last()
        check("next: slide 2 without title/copyright", p["text"] == "Erste Strophe\nzweite Zeile" and p["title"] == "" and p["copyright"] == "")
        client.post("/songs/next")
        client.post("/songs/next")
        check("on the last slide", client.get("/songs/live").json()["slide"] == 3)
        check("last slide: no preview (next goes dark)", agent.last()["next"] == "")
        r = client.post("/songs/next")
        check("next after the last slide blanks", agent.last()["action"] == "blank" and r.json()["blank"] is True)
        n = len(agent.calls)
        r = client.post("/songs/next")
        check("next while dark at the end sends nothing", len(agent.calls) == n and r.json()["blank"] is True)
        client.post("/songs/prev")
        live = client.get("/songs/live").json()
        check("back from dark shows the last slide again", agent.last()["text"] == "Zweite Strophe" and live["slide"] == 3 and not live["blank"])
        client.post("/songs/prev")
        check("back one slide", client.get("/songs/live").json()["slide"] == 2)
        r = client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 9})
        check("missing slide -> 400", r.status_code == 400)

        print("== preview and alignment settings ==")
        r = client.put("/songs/settings", json={"text_align": "justify"})
        check("unknown alignment refused", r.status_code == 400 and "text_align" in r.json()["reason"])
        r = client.put("/songs/settings", json={"text_align": "left", "show_next_preview": False})
        check("alignment and preview switch saved", r.status_code == 200
              and r.json()["settings"]["text_align"] == "left" and r.json()["settings"]["show_next_preview"] is False)
        client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 0})
        p = agent.last()
        check("preview off: nothing sent, alignment sent", p["next"] == "" and p["style"]["align"] == "left")
        client.put("/songs/settings", json={"text_align": "center", "show_next_preview": True})

        print("== older display agent ==")
        agent.old = True
        service = app.state.songs
        service.agent_memory.clear()
        service.metrics.clear()
        n = len(agent.song_calls())
        r = client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 1})
        retried = agent.song_calls()[n:]
        check("old agent: no layout (no font widths), plain slide after one refusal",
              r.status_code == 200 and len(retried) == 2
              and "layout" not in retried[0][2] and "next" in retried[0][2]
              and "next" not in retried[1][2] and "align" not in retried[1][2]["style"]
              and retried[1][2]["text"] == "Erste Strophe\nzweite Zeile")
        n = len(agent.calls)
        client.post("/songs/next")
        check("remembered: the next slide in one request, no font widths asked again",
              len(agent.calls) == n + 1 and "next" not in agent.last() and agent.last()["text"] == "Refrain")
        r = client.post("/songs/blank")
        check("blank works on the old agent too", r.status_code == 200 and "next" not in agent.last())
        agent.old = False
        service.agent_memory.clear()
        service.metrics.clear()
        agent.no_layout = True
        n = len(agent.song_calls())
        r = client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 1})
        retried = agent.song_calls()[n:]
        check("agent before the service's layout: slide with preview, without layout", r.status_code == 200
              and len(retried) == 1 and "layout" not in retried[0][2] and retried[0][2]["next"] == "Refrain"
              and retried[0][2]["style"]["align"] == "center")
        agent.no_layout = False
        service.agent_memory.clear()
        service.metrics.clear()
        agent.no_layout = False
        # Agent fine again, but a stale memory says it refuses layouts: it
        # gets the older form for AGENT_MEMORY_SECONDS, then the new one.
        service.agent_memory[("192.168.188.11", "song_level")] = (1, songs.time.monotonic() - songs.AGENT_MEMORY_SECONDS - 1)
        client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 1})
        check("an agent's refusal is forgotten after a while (updated agent)", "layout" in agent.last())
        client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 2})

        print("== agent down ==")
        agent.fail = True
        r = client.post("/songs/next")
        live = client.get("/songs/live").json()
        check("502 with reason, live state unchanged", r.status_code == 502 and r.json()["reason"] == "display agent unavailable"
              and live["slide"] == 2)
        agent.fail = False

        print("== blank / hide ==")
        r = client.post("/songs/blank")
        check("blank keeps the song", r.json()["blank"] is True and r.json()["song_id"] == "Allein deine Gnade.foil")
        r = client.post("/songs/hide")
        check("hide closes the window", agent.last() == {"action": "hide"} and r.json()["song_id"] is None)

        print("== program rows ==")
        row = {"time": "10:00", "title": "Lied", "group": "", "song": "nope.foil"}
        r = client.post("/program/items", json=row)
        check("unknown song refused", r.status_code == 400 and r.json()["reason"] == "unknown song")
        r = client.post("/program/items", json={**row, "song": "Lobe den Herren.foil"})
        check("row with a song saved", r.status_code == 200 and r.json()["item"]["song"] == "Lobe den Herren.foil")
        item_id = r.json()["item"]["id"]
        r = client.post(f"/program/items/{item_id}/play")
        check("starting the row shows its first slide", r.status_code == 200 and agent.last()["text"] == "Lobe den Herren"
              and agent.last()["title"] == "Lobe den Herren" and r.json()["song"]["slide"] == 0)
        agent.fail = True
        r = client.post(f"/program/items/{item_id}/play")
        check("display PC down: row start reports it", r.status_code == 200 and r.json()["areas"]["song"]["ok"] is False
              and r.json()["reason"].startswith("song: "))
        agent.fail = False

        print("== title slide ==")
        client.put("/songs/settings", json={"title_slide": True, "text_align": "left"})
        r = client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 0})
        p = agent.last()
        check("slide 0 is the title slide: title as text, copyright, centred, no preview",
              r.status_code == 200 and p["text"] == "Allein deine Gnade" and p["title"] == ""
              and p["copyright"] == "Text und Melodie: Test" and p["next"] == "" and p["style"]["align"] == "center")
        check("live counts the title slide", r.json()["slide_count"] == 5 and r.json()["slide"] == 0)
        r = client.post("/songs/next")
        p = agent.last()
        check("then the first lyrics slide, without title/copyright, own alignment",
              p["text"] == "Refrain" and p["title"] == "" and p["copyright"] == "" and p["style"]["align"] == "left"
              and r.json()["slide"] == 1)
        r = client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 4})
        check("last lyrics slide is slide 4", r.status_code == 200 and agent.last()["text"] == "Zweite Strophe")
        check("slide 5 does not exist", client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 5}).status_code == 400)
        client.post("/songs/next")
        check("next after the last slide still blanks", agent.last()["action"] == "blank")
        client.put("/songs/settings", json={"show_copyright": False})
        client.post("/songs/show", json={"song_id": "Allein deine Gnade.foil", "slide": 0})
        check("copyright switched off: title only", agent.last()["text"] == "Allein deine Gnade" and agent.last()["copyright"] == "")
        r = client.post(f"/program/items/{item_id}/play")
        check("a program row starts with the title slide", r.status_code == 200 and agent.last()["text"] == "Lobe den Herren"
              and agent.last()["title"] == "" and r.json()["song"]["slide"] == 0)
        current, one_monitor, without_number, without_layout, legacy = songs.song_payload_levels(agent.last())
        check("older display agents get it without the number, without layout, then as a plain slide",
              "layout" in current and one_monitor == current and "subtitle" not in without_number and "layout" in without_number
              and "layout" not in without_layout and without_layout["next"] == ""
              and "next" not in legacy and "align" not in legacy["style"] and "layout" not in legacy
              and legacy["text"] == "Lobe den Herren")

    print(f"\n{PASS} passed, {FAIL} failed")
    raise SystemExit(1 if FAIL else 0)


if __name__ == "__main__":
    main()
