"""Mission Spotlight: a desktop profile whose path is a folder; the file of
the current week is picked by date.

    <folder>\\<YYYY>_<Q>.Quartal\\<WW>*   e.g. I:\\Spotlight\\2026_3.Quartal\\01_Testvideo.mp4

YYYY is the year and Q the quarter of today's date (one folder per year and
quarter, no fallback to a folder without the year), WW the week within the
quarter, two digits. Weeks are calendar weeks that start on Monday 00:00 (=
Sunday 24:00): week 01 is the week with the quarter's first day (it may be
partial, e.g. 1-4 Oct 2026, a Thursday start), every following Monday starts
the next week (the last days of a quarter may make a week 14). Today is the
date of the service PC's local clock, so the week changes at local midnight.
The display agent fills in "*" on the target PC; with several matching files
the newest one wins.

The folder is one setting of the service (mission_spotlight.json next to
config.yaml, set in the Desktop key dialog, "Ordner…"), not a path per key.
Keys from before kept their folder as their path in config.yaml; at start
the first such folder becomes the setting when none is set (logged, see
migrate), and a key's own folder only counts while no folder is set, so
nothing is lost and old keys keep working.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timedelta
from pathlib import Path, PureWindowsPath
from typing import Optional

from .jsonstore import read_json, write_json_atomic

log = logging.getLogger("mixer.mission_spotlight")
MAX_FOLDER = 260
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
NO_FOLDER_REASON = "Mission Spotlight: noch kein Ordner festgelegt (Action Button bearbeiten → Mission Spotlight → Ordner…)"


def quarter_and_week(today: Optional[date] = None) -> tuple[int, int]:
    today = today or date.today()
    if isinstance(today, datetime):
        today = today.date()
    quarter = (today.month - 1) // 3 + 1
    start = date(today.year, 3 * (quarter - 1) + 1, 1)
    # Calendar weeks from Monday: week 01 is the week of the quarter's first day.
    first_monday = start - timedelta(days=start.weekday())
    return quarter, (today - first_monday).days // 7 + 1


def _day(today: Optional[date]) -> date:
    today = today or date.today()
    return today.date() if isinstance(today, datetime) else today


def subfolder(year: int, quarter: int) -> str:
    return f"{year}_{quarter}.Quartal"


def week_prefix(week: int) -> str:
    return f"{week:02d}"


def spotlight_path(folder: str, today: Optional[date] = None) -> str:
    today = _day(today)
    quarter, week = quarter_and_week(today)
    return f"{folder.rstrip(chr(92) + '/')}\\{subfolder(today.year, quarter)}\\{week_prefix(week)}*"


def current(today: Optional[date] = None) -> dict:
    """What the settings show: year, quarter, week and the names that are looked for."""
    today = _day(today)
    quarter, week = quarter_and_week(today)
    return {"year": today.year, "quarter": quarter, "week": week,
            "subfolder": subfolder(today.year, quarter), "file_prefix": week_prefix(week)}


def folder_of(profile, folder: Optional[str] = None) -> str:
    """The folder a Spotlight key uses: the setting, else (a key from before
    the setting) its own old folder; "" when there is none."""
    return (folder or "").strip() or (profile.path or "").strip()


def state_folder(state) -> str:
    """The folder setting of a running service (app.state), "" when unset."""
    settings = getattr(state, "spotlight", None)
    return settings.folder if settings is not None else ""


def profile_path(profile, today: Optional[date] = None, *, folder: Optional[str] = None) -> str:
    """The path the display agent gets for a profile ("" for a Spotlight key
    without a folder: nothing to send)."""
    if not profile.mission_spotlight:
        return profile.path
    base = folder_of(profile, folder)
    return spotlight_path(base, today) if base else ""


def check_folder(value) -> str:
    """The folder, cleaned; ValueError with the reason when it is not one."""
    if not isinstance(value, str):
        raise ValueError("folder must be a text")
    folder = value.strip()
    if not folder:
        return ""
    if len(folder) > MAX_FOLDER or _CONTROL_RE.search(folder):
        raise ValueError(f"folder: at most {MAX_FOLDER} characters, no line breaks")
    if not PureWindowsPath(folder).is_absolute():
        raise ValueError(r"folder must be an absolute Windows path, e.g. I:\Mission Spotlight")
    if "*" in folder or "?" in folder:
        raise ValueError("folder: without * or ?")
    return folder.rstrip("\\/") if len(folder.rstrip("\\/")) > 2 else folder


class SpotlightSettings:
    """The one Mission Spotlight folder (mission_spotlight.json)."""

    def __init__(self, path: Path) -> None:
        self._path = path
        data = read_json(path, dict, default={})
        try:
            self.folder = check_folder(data.get("folder", ""))
        except ValueError as exc:
            log.warning("Mission Spotlight: folder in %s ignored (%s)", path.name, exc)
            self.folder = ""

    def set(self, value) -> str:
        folder = check_folder(value)
        write_json_atomic(self._path, {"folder": folder})
        if folder != self.folder:
            log.info("Mission Spotlight: folder set to %r (was %r)", folder, self.folder)
        self.folder = folder
        return folder

    def migrate(self, profiles: dict) -> Optional[str]:
        """Keys from before the setting kept their folder as path: with no
        folder set, the first one (file order) becomes the setting. The keys
        stay as they are in config.yaml. Returns the folder taken over."""
        folders = {}
        for profile_id, profile in profiles.items():
            if getattr(profile, "mission_spotlight", False) and (profile.path or "").strip():
                try:
                    folders.setdefault(check_folder(profile.path), []).append(profile_id)
                except ValueError:
                    log.warning("Mission Spotlight key %s: folder %r is not usable", profile_id, profile.path)
        if not folders:
            return None
        if self.folder:
            other = {folder: ids for folder, ids in folders.items() if folder.casefold() != self.folder.casefold()}
            if other:
                log.warning("Mission Spotlight: keys %s still name another folder in config.yaml (%s); "
                            "the setting %r is used", sum(other.values(), []), ", ".join(other), self.folder)
            return None
        first, ids = next(iter(folders.items()))
        self.set(first)
        log.info("Mission Spotlight: folder %r of key(s) %s is now the setting for all Spotlight keys "
                 "(config.yaml unchanged)", first, ", ".join(ids))
        if len(folders) > 1:
            log.warning("Mission Spotlight: keys %s named other folders (%s); all use %r now",
                        sum(list(folders.values())[1:], []), ", ".join(list(folders)[1:]), first)
        return first
