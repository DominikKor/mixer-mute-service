"""When a display agent refuses a link or misses its player (app/file_actions.py
refusal_reason): a YouTube link or a web page is never "Datei … nicht
gefunden", and a missing mpv / yt-dlp says so (with how to install it) instead
of looking like a missing file. Live bug v1.2.1-457: a row's YouTube step on a
PC without yt-dlp said "Datei auf dem PC1 nicht gefunden". Checked for a row's
step through every key kind, a key's own link, "Weiter" (Companion) and an
older row file; a real missing file still says so.
"""

import unittest
from unittest.mock import patch

from tests.helpers import app_client

PC = "192.168.188.11"
ENV = {"DESKTOP_AGENT_TOKEN": "test-token"}
YT = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
WEB = "https://example.org/live"
NO_YTDLP = ("yt-dlp was not found on this PC (searched: YTDLP_PATH, PATH); install it "
            "(winget install yt-dlp.yt-dlp, or put yt-dlp.exe next to mpv.exe) or set YTDLP_PATH")
NO_MPV = "mpv was not found on this PC (searched: MPV_PATH, PATH); install it (winget install mpv) or set MPV_PATH"
KEYS = {"au": ("audio", r"C:\Musik\a.mp3"), "im": ("image", r"C:\Bilder\a.png"), "vi": ("file", r"C:\Video\a.mp4"),
        "we": ("file", WEB), "pr": ("program", r"C:\Programme\a.exe"), "yt": ("audio", YT)}
PROFILES = "desktop_display:\n  enabled: true\n  profiles:\n" + "".join(
    f"    {key}:\n      title: Taste {key}\n      kind: {kind}\n      path: '{path}'\n      target_ip: {PC}\n"
    for key, (kind, path) in KEYS.items())


class RefusingAgents:
    """/audio and /display answer 503 with the reason given (the agent's answer)."""

    def __init__(self, audio=None, display=None):
        self.audio, self.display, self.calls = audio, display, []

    def post(self, url, _token, payload, _timeout):
        import io
        import json
        import urllib.error

        path = "/" + url.split("/", 3)[3]
        self.calls.append((path, payload))
        reason = self.audio if path == "/audio" and payload.get("action") == "play" else \
            self.display if path == "/display" else None
        if reason is not None:
            body = json.dumps({"ok": False, "reason": reason}).encode()
            raise urllib.error.HTTPError(url, 503, "refused", {}, io.BytesIO(body))
        if path == "/info":
            return {"ok": True, "version": "1.2.1-999", "features": ["clock", "web", "monitors", "documents"]}
        return {"ok": True}


class LinkRefusalTest(unittest.TestCase):
    def run_row(self, client, steps, via_next=False):
        item = client.post("/program/items", json={"time": "10:00", "title": "Link", "person": "", "group": "",
                                                   "desktop": steps}).json()
        self.assertTrue(item["ok"], item)
        if via_next:  # Companion's "Weiter"
            client.post("/program/reset")
            answer = client.post("/program/next").json()
        else:
            answer = client.post(f"/program/items/{item['item']['id']}/play").json()
        failed = [a for a in answer.get("linked_actions", []) if not a.get("ok")]
        self.assertEqual(len(failed), 1, answer)
        return failed[0]["reason"]

    def test_a_youtube_step_without_yt_dlp_says_so_for_every_key_kind(self):
        agents = RefusingAgents(audio=NO_YTDLP)
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            for key in KEYS:
                with self.subTest(key=key):
                    reason = self.run_row(client, [f"via:{key}|{YT}"])
                    self.assertNotIn("nicht gefunden", reason)
                    self.assertIn("yt-dlp fehlt", reason)
                    self.assertIn("winget install yt-dlp.yt-dlp", reason)
            self.assertIn("yt-dlp fehlt", self.run_row(client, [f"via:im|{YT}"], via_next=True))

    def test_a_keys_own_youtube_link(self):
        agents = RefusingAgents(audio=NO_YTDLP)
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            answer = client.post("/desktop/yt/audio/play")
            self.assertEqual(answer.status_code, 502)
            self.assertIn("yt-dlp fehlt", answer.json()["reason"])
            self.assertIn("yt-dlp fehlt", self.run_row(client, ["yt"]))

    def test_a_link_refused_for_another_reason_is_no_missing_file(self):
        agents = RefusingAgents(audio="Configured audio file is not available", display="no browser window")
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", agents.post):
            reason = self.run_row(client, [f"via:au|{YT}"])
            self.assertNotIn("Datei", reason)
            self.assertIn("YouTube-Link", reason)
            web = self.run_row(client, [f"via:im|{WEB}"])
            self.assertNotIn("Datei", web)
            self.assertIn("Webseite", web)
            own = client.post("/desktop/we/open").json()["reason"]
            self.assertIn("Webseite", own)

    def test_yt_dlp_being_fetched_by_the_agent(self):
        # Agents with "ytdlp_install" fetch yt-dlp themselves: meanwhile "try again".
        pending = RefusingAgents(audio="yt-dlp is being installed on this PC, try again in a moment")
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", pending.post):
            for reason in (self.run_row(client, [f"via:im|{YT}"]), client.post("/desktop/yt/audio/play").json()["reason"]):
                self.assertIn("yt-dlp wird gerade auf dem", reason)
                self.assertIn("gleich nochmal versuchen", reason)
                self.assertNotIn("nicht gefunden", reason)
        failed = RefusingAgents(audio=NO_YTDLP + "; fetching it automatically failed: network down")
        with app_client(PROFILES, env=ENV) as (client, _folder), patch("app.display_agent._post", failed.post):
            reason = self.run_row(client, [f"via:au|{YT}"])
            self.assertIn("yt-dlp fehlt", reason)
            self.assertIn("Selbst laden ging nicht (network down)", reason)
            self.assertIn("winget install yt-dlp.yt-dlp", reason)

    def test_missing_mpv_and_a_real_missing_file(self):
        with app_client(PROFILES, env=ENV) as (client, _folder):
            with patch("app.display_agent._post", RefusingAgents(audio=NO_MPV).post):
                self.assertIn("mpv fehlt", self.run_row(client, [r"via:au|C:\Musik\b.mp3"]))
                self.assertIn("mpv fehlt", client.post("/desktop/au/audio/play").json()["reason"])
            with patch("app.display_agent._post", RefusingAgents(audio="Configured audio file is not available").post):
                self.assertIn("nicht gefunden", self.run_row(client, [r"via:au|C:\Musik\b.mp3"]))


if __name__ == "__main__":
    unittest.main()
