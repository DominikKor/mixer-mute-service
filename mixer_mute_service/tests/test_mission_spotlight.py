"""Mission Spotlight profiles (app/mission_spotlight.py): the path is a folder
and the file of the current quarter week is picked by date. No device is
contacted (the agent call is faked)."""

import unittest
from datetime import date, datetime, timedelta
from unittest import mock

from app import mission_spotlight
from app.config import DesktopProfileConfig
from app.desktop_profiles import ProfileEditError, validate_profile
from tests.helpers import app_client

DESKTOP = "desktop_display:\n  enabled: true\n  token_env: MS_TEST_TOKEN\n  profiles: {}\n"


class QuarterWeekTests(unittest.TestCase):
    def test_quarter_and_week(self):
        for day, expected in (
            (date(2026, 1, 1), (1, 1)), (date(2026, 1, 4), (1, 1)), (date(2026, 1, 5), (1, 2)),
            (date(2026, 1, 8), (1, 2)), (date(2026, 3, 31), (1, 14)), (date(2026, 4, 1), (2, 1)),
            (date(2026, 7, 15), (3, 3)), (date(2026, 9, 30), (3, 14)), (date(2026, 12, 31), (4, 14)),
        ):
            self.assertEqual(mission_spotlight.quarter_and_week(day), expected, day)

    def test_weeks_start_on_monday(self):
        week = lambda *day: mission_spotlight.quarter_and_week(date(*day))
        # Q4 2026 starts on a Thursday: week 01 is 1-4 Oct, Monday 5 Oct is week 02.
        self.assertEqual((week(2026, 10, 1), week(2026, 10, 4), week(2026, 10, 5)), ((4, 1), (4, 1), (4, 2)))
        # The reported case: Wednesday 9 Dec 2026 is week 11, not 10.
        self.assertEqual(week(2026, 12, 9), (4, 11))
        self.assertEqual((week(2026, 11, 29), week(2026, 11, 30)), ((4, 9), (4, 10)))
        self.assertEqual((week(2026, 12, 6), week(2026, 12, 7)), ((4, 10), (4, 11)))
        # A quarter starting on a Monday (Q2 2024): week 01 is 1-7 Apr.
        self.assertEqual((week(2024, 4, 1), week(2024, 4, 7), week(2024, 4, 8)), ((2, 1), (2, 1), (2, 2)))
        # A quarter starting on a Sunday (Q1 and Q4 2023): week 01 is that one day.
        self.assertEqual((week(2023, 1, 1), week(2023, 1, 2), week(2023, 1, 8), week(2023, 1, 9)),
                         ((1, 1), (1, 2), (1, 2), (1, 3)))
        self.assertEqual((week(2023, 10, 1), week(2023, 10, 2)), ((4, 1), (4, 2)))

    def test_every_quarter_start_2026_and_2027(self):
        starts = {(2026, 1): "Thu", (2026, 4): "Wed", (2026, 7): "Wed", (2026, 10): "Thu",
                  (2027, 1): "Fri", (2027, 4): "Thu", (2027, 7): "Thu", (2027, 10): "Fri"}
        for (year, month), weekday in starts.items():
            first = date(year, month, 1)
            self.assertEqual(first.strftime("%a"), weekday)
            self.assertEqual(mission_spotlight.quarter_and_week(first), ((month - 1) // 3 + 1, 1), first)
            # Week 01 lasts until the first Sunday, the next Monday is week 02.
            monday = first + timedelta(days=7 - first.weekday())
            self.assertEqual(mission_spotlight.quarter_and_week(monday - timedelta(days=1))[1], 1, first)
            self.assertEqual(mission_spotlight.quarter_and_week(monday)[1], 2, first)

    def test_week_equals_mondays_counted_since_quarter_start(self):
        # An independent way of counting, for every day of five years.
        day = date(2024, 1, 1)
        while day < date(2029, 1, 1):
            quarter, week = mission_spotlight.quarter_and_week(day)
            start = date(day.year, 3 * (quarter - 1) + 1, 1)
            mondays = sum(1 for n in range((day - start).days + 1)
                          if (start + timedelta(days=n)).weekday() == 0 and start + timedelta(days=n) > start)
            self.assertEqual(week, 1 + mondays, day)
            day += timedelta(days=1)

    def test_switch_at_local_midnight_from_sunday_to_monday(self):
        self.assertEqual(mission_spotlight.quarter_and_week(datetime(2026, 12, 6, 23, 59, 59)), (4, 10))
        self.assertEqual(mission_spotlight.quarter_and_week(datetime(2026, 12, 7, 0, 0, 0)), (4, 11))
        self.assertEqual(mission_spotlight.spotlight_path("I:\\S", datetime(2026, 12, 6, 23, 59)), "I:\\S\\2026_4.Quartal\\10*")
        self.assertEqual(mission_spotlight.current(datetime(2026, 12, 7, 0, 0))["file_prefix"], "11")

        class Clock(date):  # "now" of the service PC (its local date)
            moment = datetime(2026, 12, 6, 23, 59)

            @classmethod
            def today(cls):
                return cls.moment.date()
        with mock.patch.object(mission_spotlight, "date", Clock):
            self.assertEqual(mission_spotlight.current()["week"], 10)
            Clock.moment = datetime(2026, 12, 7, 0, 0)
            self.assertEqual(mission_spotlight.current()["week"], 11)

    def test_path(self):
        self.assertEqual(mission_spotlight.spotlight_path("I:\\Spotlight\\", date(2026, 7, 2)),
                         "I:\\Spotlight\\2026_3.Quartal\\01*")
        self.assertEqual(mission_spotlight.spotlight_path("I:\\Spotlight", date(2026, 11, 14)),
                         "I:\\Spotlight\\2026_4.Quartal\\07*")  # Saturday
        self.assertEqual(mission_spotlight.spotlight_path("I:\\Spotlight", date(2026, 11, 26)),
                         "I:\\Spotlight\\2026_4.Quartal\\09*")
        self.assertEqual(mission_spotlight.spotlight_path("I:\\Spotlight", date(2027, 1, 3)),
                         "I:\\Spotlight\\2027_1.Quartal\\01*")
        self.assertEqual(mission_spotlight.spotlight_path("I:\\Spotlight", date(2026, 12, 31)),
                         "I:\\Spotlight\\2026_4.Quartal\\14*")
        plain = DesktopProfileConfig(title="Bild", kind="image", path="I:\\a.png")
        self.assertEqual(mission_spotlight.profile_path(plain), "I:\\a.png")

    def test_current_info_has_the_year(self):
        self.assertEqual(mission_spotlight.current(date(2026, 11, 26)),
                         {"year": 2026, "quarter": 4, "week": 9, "subfolder": "2026_4.Quartal", "file_prefix": "09"})
        self.assertEqual(mission_spotlight.current(date(2027, 1, 1))["subfolder"], "2027_1.Quartal")

    def test_validation(self):
        validate_profile(DesktopProfileConfig(title="MS", kind="file", path="I:\\Spotlight", mission_spotlight=True))
        for kind, path in (("program", "C:\\a.exe"), ("file", "I:\\Spot*"),
                           ("audio", "https://www.youtube.com/watch?v=dQw4w9WgXcQ")):
            with self.assertRaises(ProfileEditError, msg=kind):
                validate_profile(DesktopProfileConfig(title="MS", kind=kind, path=path, mission_spotlight=True))


class ApiTests(unittest.TestCase):
    def test_saved_listed_and_sent_with_the_week_file(self):
        with app_client(DESKTOP, env={"MS_TEST_TOKEN": "t"}) as (client, folder):
            body = {"id": "spotlight", "title": "Mission Spotlight", "kind": "file", "path": "I:\\Spotlight",
                    "target_ip": "192.168.188.11", "mission_spotlight": True}
            r = client.post("/desktop/profiles", json=body)
            self.assertEqual(r.status_code, 200, r.text)
            self.assertIn("mission_spotlight: true", (folder / "config.yaml").read_text(encoding="utf-8"))
            listed = client.get("/desktop/profiles").json()
            today = mission_spotlight.current()
            self.assertEqual(listed["mission_spotlight"], today)
            self.assertTrue(listed["profiles"][0]["mission_spotlight"])
            expected = f"I:\\Spotlight\\{today['year']}_{today['quarter']}.Quartal\\{today['file_prefix']}*"
            self.assertEqual(listed["profiles"][0]["resolved_path"], expected)
            with mock.patch("app.display_agent.call", mock.AsyncMock(return_value={"ok": True})) as call:
                r = client.post("/desktop/spotlight/open")
            self.assertEqual(r.status_code, 200, r.text)
            payload = call.call_args.args[3]
            self.assertEqual(payload["path"], expected)
            self.assertNotIn("mission_spotlight", payload, "the agent refuses unknown keys")

    def test_not_found_names_pc_week_and_only_a_really_old_agent(self):
        from app.display_agent import AgentError
        today = mission_spotlight.current()
        searched = f"(Woche {today['file_prefix']}, {today['quarter']}. Quartal {today['year']})"
        for kind in ("file", "audio"):
            for version, old in (("1.2.1-237", False), ("1.2.1-134", True), (None, True)):
                async def fake(cfg, target, route, payload, **kwargs):
                    if route == "/info":
                        if version is None:
                            raise AgentError("unknown", 502, agent_status=404)
                        return {"version": version}
                    if route == "/audio":
                        raise AgentError("missing", 502, agent_status=503,
                                         body={"ok": False, "reason": "Configured audio file is not available"})
                    raise AgentError("missing", 502, agent_status=503)
                with app_client(DESKTOP, env={"MS_TEST_TOKEN": "t"}) as (client, folder):
                    body = {"id": "spotlight", "title": "Mission Spotlight", "kind": kind, "path": "I:\\Spotlight",
                            "target_ip": "192.168.188.11", "mission_spotlight": True}
                    self.assertEqual(client.post("/desktop/profiles", json=body).status_code, 200)
                    with mock.patch("app.display_agent.call", fake):
                        url = "/desktop/spotlight/audio/play" if kind == "audio" else "/desktop/spotlight/open"
                        r = client.post(url)
                    self.assertEqual(r.status_code, 502, r.text)
                    reason = r.json()["reason"]
                    label = f"{kind} {version}"
                    self.assertTrue(reason.startswith(f"Keine Datei „{today['file_prefix']}…“ in I:\\Spotlight\\"
                                                      f"{today['subfolder']} auf dem "), (label, reason))
                    self.assertIn(searched, reason, label)
                    self.assertNotIn("*", reason.replace("„*“", ""), label)
                    self.assertEqual("älter als v1.2.1-135" in reason, old, (label, reason))


if __name__ == "__main__":
    unittest.main()
