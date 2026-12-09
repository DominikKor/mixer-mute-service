"""A row's Action Buttons step with its own link (app/row_files.py, actions.py
run_via, js/files.js): "via:<key>|<link>" takes what a key takes. A YouTube
link plays its sound through /audio (mpv + yt-dlp, the key's fade), an http(s)
link opens as a web page through /display; the rules are app/profile_kind.py's
(http(s) only, no control characters). The step chip names a link by its host
or "YouTube". The page part runs in quickjs; skips it without quickjs, with
REQUIRE_TK=1 (CI) a missing quickjs is an error.
"""

import json
import os
import re
import unittest
from pathlib import Path
from unittest.mock import patch

from app.row_files import parse_via, path_kind, path_name, start_id, step_error, via_error
from tests.helpers import app_client

try:
    import quickjs
except ImportError:  # pragma: no cover - only where quickjs is not installed
    if os.environ.get("REQUIRE_TK") == "1":  # CI: never skip silently
        raise
    quickjs = None

STATIC = Path(__file__).resolve().parent.parent / "app" / "static"
PC = "192.168.188.11"
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}
YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
PROFILES = (
    "desktop_display:\n  enabled: true\n  profiles:\n"
    f"    logo:\n      title: Logo\n      kind: image\n      path: 'C:\\Bilder\\logo.png'\n"
    f"      target_ip: {PC}\n      monitor: 2\n      fullscreen: true\n"
    f"    musik:\n      title: Musik\n      kind: audio\n      path: 'C:\\Musik\\intro.mp3'\n"
    f"      target_ip: {PC}\n      fade: true\n      fade_seconds: 3\n"
)


class ViaLinkRulesTest(unittest.TestCase):
    def test_links_are_accepted_as_a_key_takes_them(self):
        self.assertEqual(parse_via(f"via:musik|{YT}"), ("musik", YT))
        self.assertEqual(parse_via("via:logo|https://example.org/live?x=1"), ("logo", "https://example.org/live?x=1"))
        self.assertIsNone(step_error("via:logo|http://intranet/seite"))
        # Capitals in scheme and host: stored and sent as the service normalises a key's link.
        self.assertEqual(parse_via("via:musik|HTTPS://WWW.YouTube.com/watch?v=dQw4w9WgXcQ")[1], YT)

    def test_other_links_and_control_characters_are_refused(self):
        for bad in ("javascript:alert(1)", "ftp://example.org/a.mp3", "file:///C:/x.mp3",
                    "https://exa mple.org/", "https://example.org/\x07", "https://example.org/\x7f",
                    "https://", "Musik\\intro.mp3", "www.example.org"):
            with self.subTest(bad=bad):
                self.assertIsNotNone(via_error(f"via:logo|{bad}"))

    def test_kind_and_name(self):
        self.assertEqual(path_kind(YT), "audio")
        self.assertEqual(path_kind("https://example.org/a.pdf"), "file")
        self.assertEqual(path_name(YT), "YouTube")
        self.assertEqual(path_name("https://www.Example.org/live/a.pdf"), "example.org")
        self.assertEqual(path_name("I:\\Musik\\Intro.mp3"), "Intro.mp3")
        self.assertNotEqual(start_id("musik", YT), start_id("musik", "https://youtu.be/dQw4w9WgXcQ"))


class FakeAgents:
    def __init__(self):
        self.calls = []

    def post(self, url, _token, payload, _timeout):
        path = "/" + url.split("/", 3)[3]
        self.calls.append((path, payload))
        if path == "/info":
            return {"ok": True, "version": "1.2.1-999", "features": ["clock", "web", "monitors", "documents"]}
        return {"ok": True}

    def sent(self, route):
        return [payload for path, payload in self.calls if path == route]


class ViaLinkServiceTest(unittest.TestCase):
    def play(self, client, steps):
        item = client.post("/program/items", json={"time": "10:00", "title": "Link", "person": "", "group": "",
                                                   "desktop": steps}).json()
        self.assertTrue(item["ok"], item)
        return client.post(f"/program/items/{item['item']['id']}/play").json()

    def test_a_youtube_link_plays_its_sound_with_the_keys_fade(self):
        agents = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            played = self.play(client, [f"via:musik|{YT}"])
            self.assertTrue(played["ok"], played)
            audio = agents.sent("/audio")
            self.assertEqual(len(audio), 1, agents.calls)
            self.assertEqual((audio[0]["action"], audio[0]["path"], audio[0]["id"]),
                             ("play", YT, start_id("musik", YT)))
            self.assertEqual(audio[0]["fade"]["seconds"], 3)
            self.assertEqual(agents.sent("/display"), [])

    def test_a_web_link_opens_as_a_web_page_on_the_keys_monitor(self):
        agents = FakeAgents()
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            played = self.play(client, ["via:logo|https://www.example.org/stream.pdf"])
            self.assertTrue(played["ok"], played)
            shown = agents.sent("/display")[0]
            self.assertEqual((shown["kind"], shown["path"], shown["monitor"], shown["fullscreen"]),
                             ("file", "https://www.example.org/stream.pdf", 2, True))
            self.assertEqual(shown["title"], "Logo: example.org")

    def test_a_bad_link_is_refused_when_saving(self):
        with app_client(PROFILES, env=ENV) as (client, _folder):
            answer = client.post("/program/items", json={"time": "10:00", "title": "X", "person": "", "group": "",
                                                         "desktop": ["via:logo|javascript:alert(1)"]})
            self.assertGreaterEqual(answer.status_code, 400)


@unittest.skipIf(quickjs is None, "needs quickjs")
class ViaLinkPageTest(unittest.TestCase):
    """files.js with desktop.js' link checks, as the page runs them."""

    def setUp(self):
        desktop = (STATIC / "js" / "desktop.js").read_text(encoding="utf-8")
        files = (STATIC / "js" / "files.js").read_text(encoding="utf-8")
        parts = [re.search(rf"const {name} = .*?;\n", desktop).group(0) for name in ("YOUTUBE_URL_RE", "WEB_URL_RE")]
        parts += [re.search(rf"\nfunction {name}\(.*?\n\}}\n", desktop, re.S).group(0)
                  for name in ("isWebUrl", "isYoutubeUrl", "normalizeYoutubeUrl")]
        parts += [re.search(rf"\nfunction {name}\(.*?\n\}}\n", files, re.S).group(0)
                  for name in ("rowLinkName", "fileKindText", "fileActionLabel", "rowFilePath", "isViaAction",
                               "parseViaAction", "isFileAction")]
        parts.append(re.search(r"\nfunction fileBaseName\(.*?\n", files).group(0))
        parts.append('function filePathKind() { return "file"; }')
        self.js = quickjs.Context()
        self.js.eval("\n".join(parts))

    def value(self, expression):
        return json.loads(self.js.eval(f"JSON.stringify({expression})"))

    def test_the_chip_names_a_link_by_its_host(self):
        self.assertEqual(self.value(f'fileBaseName("{YT}")'), "YouTube")
        self.assertEqual(self.value('fileBaseName("https://www.Example.org:8080/live?x=1")'), "example.org")
        self.assertEqual(self.value('fileBaseName("https://user@example.org/a")'), "example.org")
        self.assertEqual(self.value(r'fileBaseName("I:\\Musik\\Intro.mp3")'), "Intro.mp3")
        self.assertEqual(self.value('fileActionLabel("via:logo|https://example.org/a")'), "Link · example.org")

    def test_the_editor_takes_links_and_says_what_they_do(self):
        self.assertIn("YouTube-Link", self.value(f'fileKindText("{YT}")'))
        self.assertIn("Webseite", self.value('fileKindText("https://example.org/live")'))
        for bad in ("ftp://example.org/a.mp3", "https://exa mple.org/", "Musik\\\\intro.mp3"):
            with self.subTest(bad=bad):
                self.assertTrue(self.value(f'fileKindText("{bad}")').startswith("Bitte"))
        self.assertFalse(self.value(r'fileKindText("I:\\Musik\\Intro.mp3")').startswith("Bitte"))


if __name__ == "__main__":
    unittest.main()
