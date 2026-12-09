"""Bible outputs (app/bible/outputs.py, app/api/bible.py settings).

Verifies: the outputs setting (OBS and PC monitors, each Bauchbinde or
Vollbild) is checked, settings from before it become the OBS output in
their "layout", an old page's "layout" still sets the OBS form, the page
size follows the outputs, and a PC's new address moves its monitors.
Stored rows with a Bibeltext key step get the one Bible step at service
start, and the key's monitors become outputs, once. Showing, hiding and
the agents: tests/test_bible_live.py, tests/test_agent_bible_look.py.

The display agents and OBS are faked; nothing leaves the process.
"""

import email.message
import json
import tempfile
import unittest
import urllib.error
from pathlib import Path

from tests.test_bible_rows import BEAMER_PC, Fixture

from app.bible import outputs
from app.bible.errors import BibleError
from app.bible.service import BibleService

OTHER_PC = "192.168.188.30"


def http_error(url, code):
    return urllib.error.HTTPError(url, code, "refused", email.message.Message(), None)


class Agents(Fixture):
    """The test_bible_rows fixture with agents that can be off or old."""

    def __init__(self, test, install=True):
        super().__init__(test, install)
        self.off, self.old = set(), set()

    def post_agent(self, url, token, payload, timeout):
        pc = url.removeprefix("http://").split(":", 1)[0]
        path = "/" + url.split("/", 3)[3]
        if pc in self.off:
            raise urllib.error.URLError("no route to host")
        if pc in self.old and path == "/bible":
            raise http_error(url, 404)
        return super().post_agent(url, token, payload, timeout)

    def outputs(self, value):
        r = self.client.put("/bible/settings", json={"outputs": value})
        self.test.assertEqual(r.status_code, 200, r.text)
        return r.json()


class OutputsSettingTests(unittest.TestCase):
    def test_check(self):
        good = [{"kind": "obs", "mode": "lower"}, {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"}]
        self.assertEqual(outputs.clean(good), good)
        self.assertEqual(outputs.clean([]), [])
        for bad in ("obs", [{"kind": "obs"}], [{"kind": "obs", "mode": "half"}],
                    [{"kind": "screen", "ip": "8.8.8.8", "monitor": 1, "mode": "full"}],
                    [{"kind": "screen", "ip": BEAMER_PC, "monitor": 9, "mode": "full"}],
                    [{"kind": "screen", "ip": BEAMER_PC, "monitor": True, "mode": "full"}],
                    [{"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full", "x": 1}],
                    [{"kind": "obs", "mode": "full"}, {"kind": "obs", "mode": "lower"}],
                    [good[1], dict(good[1], mode="lower")]):
            with self.subTest(bad=bad), self.assertRaises(BibleError):
                outputs.clean(bad)

    def test_page_size_and_new_addresses(self):
        full = [{"kind": "obs", "mode": "full"}, {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full"}]
        self.assertEqual(outputs.page_layout(full), "full")
        self.assertEqual(outputs.page_layout([*full[:1], dict(full[1], mode="lower")]), "lower")
        self.assertEqual(outputs.page_layout([]), "lower")
        moved = outputs.retarget([*full, dict(full[1], ip=OTHER_PC)], {BEAMER_PC: OTHER_PC})
        self.assertEqual(moved, [full[0], dict(full[1], ip=OTHER_PC)], "two on one monitor become one")

    def test_settings_from_before_outputs(self):
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            (folder / "bible_settings.json").write_text(json.dumps({"layout": "full", "numbers": False}))
            service = BibleService(folder)
            self.assertEqual(service.outputs(), [{"kind": "obs", "mode": "full"}])
            self.assertEqual(service.page_layout(), "full")
            # A stored list is taken; a broken one falls back to OBS
            (folder / "bible_settings.json").write_text(json.dumps({"layout": "lower", "outputs": [
                {"kind": "screen", "ip": BEAMER_PC, "monitor": 1, "mode": "full"}]}))
            self.assertEqual(BibleService(folder).outputs()[0]["ip"], BEAMER_PC)
            (folder / "bible_settings.json").write_text(json.dumps({"layout": "full", "outputs": "kaputt"}))
            with self.assertLogs("mixer.bible", "ERROR"):
                self.assertEqual(BibleService(folder).outputs(), [{"kind": "obs", "mode": "full"}])

    def test_api(self):
        with Agents(self) as f:
            self.assertEqual(f.client.get("/bible/status").json()["settings"]["outputs"],
                             [{"kind": "obs", "mode": "lower"}])
            status = f.outputs([{"kind": "obs", "mode": "full"},
                                {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "lower"}])
            self.assertEqual(status["settings"]["layout"], "full", "the overlay page reads the OBS form")
            r = f.client.put("/bible/settings", json={"outputs": [{"kind": "screen", "ip": "1.1.1.1", "monitor": 1,
                                                                   "mode": "full"}]})
            self.assertEqual(r.status_code, 400)
            # An older page sets "layout": the OBS output's form
            settings = f.client.put("/bible/settings", json={"layout": "lower"}).json()["settings"]
            self.assertEqual(settings["outputs"][0], {"kind": "obs", "mode": "lower"})
            # A PC's new address (Ziel-PCs) moves its monitors
            pcs = f.client.get("/target-pcs").json()["pcs"]
            moved = [dict(pc, ip=OTHER_PC) if pc["ip"] == BEAMER_PC else pc for pc in pcs]
            self.assertEqual(f.client.put("/target-pcs", json={"pcs": moved}).status_code, 200)
            self.assertEqual(f.client.get("/bible/status").json()["settings"]["outputs"][1]["ip"], OTHER_PC)


class OneBibleStepTests(unittest.TestCase):
    def test_stored_rows_at_service_start(self):
        """Rows saved with a Bibeltext key step (and "@bible") get the one step;
        the key's monitors become outputs (Vollbild); once only, logged."""
        import asyncio
        from types import SimpleNamespace

        from app import row_files
        from app.program_items import ProgramItemStore

        key = SimpleNamespace(path="bible:", target_ip=BEAMER_PC, monitor=2, monitors=[2, 3])
        picture = SimpleNamespace(path="C:\\Bilder\\logo.png", target_ip=BEAMER_PC, monitor=1, monitors=[])
        with tempfile.TemporaryDirectory() as name:
            folder = Path(name)
            store = ProgramItemStore(folder / "program_items.json")
            asyncio.run(store.create({"time": "10:00", "title": "Lesung", "person": "", "group": "",
                                      "bible": "Joh 3,16", "desktop": ["bibel", "monitor1", "@bible"]}))
            state = SimpleNamespace(cfg=SimpleNamespace(desktop_display=SimpleNamespace(
                profiles={"bibel": key, "monitor1": picture})), program_items=store, program_templates=None,
                shortcuts=None, target_pcs=None, bible=BibleService(folder))
            with self.assertLogs("mixer.row_files", "INFO") as logs, self.assertLogs("mixer.bible", "INFO"):
                first = asyncio.run(row_files.migrate_stores(state))
            self.assertEqual((first["program"], first["bible_outputs"]), (1, 2))
            self.assertIn("'bibel' -> '@bible'", "\n".join(logs.output))
            self.assertEqual(asyncio.run(store.list())[0]["desktop"], ["monitor1", "@bible"])
            self.assertEqual(state.bible.outputs(), [
                {"kind": "obs", "mode": "lower"},
                {"kind": "screen", "ip": BEAMER_PC, "monitor": 2, "mode": "full"},
                {"kind": "screen", "ip": BEAMER_PC, "monitor": 3, "mode": "full"}])
            self.assertEqual(asyncio.run(row_files.migrate_stores(state))["program"], 0, "once")
            self.assertEqual(len(BibleService(folder).outputs()), 3, "saved")


if __name__ == "__main__":
    unittest.main()
