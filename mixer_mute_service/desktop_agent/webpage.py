"""Web pages (a link, or a Windows .url shortcut) shown full screen on a monitor.

Windows opens a .url or a link as a tab of the user's own browser: windowed,
wherever that browser is, and not closable by the agent. Instead the agent
starts Edge (always there on Windows) or else Chrome as a SEPARATE app window
with its own profile folder under the agent's data folder: a new browser
process the agent owns, so the flags apply (the user's browser is never
touched), its window is known (keep, close), and it opens on the profile's
monitor, full screen (kiosk) or as a window of the monitor's size.

The agent's own clock (CLOCK_PATH) replaces the "Uhrzeit" page: a .url that
points to lifeofriley.de is shown as that clock (is_clock_url).

Nothing here touches the screen; show_image_agent.py starts the browser and
finds its window. Without Edge or Chrome the page opens with Windows' default
app as before.
"""

from __future__ import annotations

import configparser
import os
import re
import shutil
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

# A profile whose path is this shows the agent's own clock.
CLOCK_PATH = "clock:"
# The clock page the agent's own clock replaces (Uhr.url).
CLOCK_HOSTS = {"lifeofriley.de", "www.lifeofriley.de"}
MAX_URL = 2000
_WEB_URL_RE = re.compile(r"^https?://[^\s\"<>]+$", re.IGNORECASE)
MAX_URL_FILE_BYTES = 64 * 1024


def is_web_url(value) -> bool:
    """An http(s) link (what a browser may open)."""
    return isinstance(value, str) and len(value) <= MAX_URL and bool(_WEB_URL_RE.match(value)) \
        and bool(urlsplit(value).hostname)


def is_url_file(path) -> bool:
    return PureWindowsPath(str(path)).suffix.lower() == ".url"


def read_url_file(path: Path) -> str | None:
    """The link of a Windows internet shortcut (an INI file: [InternetShortcut]
    URL=...); None when it holds no http(s) link."""
    try:
        raw = Path(path).read_bytes()[:MAX_URL_FILE_BYTES]
    except OSError:
        return None
    for encoding in ("utf-8-sig", "utf-16", "cp1252"):
        try:
            text = raw.decode(encoding)
        except UnicodeDecodeError:
            continue
        if "url" in text.lower():
            break
    else:
        return None
    parser = configparser.ConfigParser(interpolation=None, strict=False)
    try:
        parser.read_string(text)
        url = parser.get("InternetShortcut", "URL", fallback=None)
    except configparser.Error:
        url = None
    if url is None:
        # No section header: the first URL= line.
        match = re.search(r"^\s*URL\s*=\s*(\S+)\s*$", text, re.IGNORECASE | re.MULTILINE)
        url = match.group(1) if match else None
    url = (url or "").strip()
    return url if is_web_url(url) else None


def is_clock_url(url) -> bool:
    """The clock page our own clock replaces."""
    return is_web_url(url) and (urlsplit(url).hostname or "").lower() in CLOCK_HOSTS


# -- the browser ----------------------------------------------------------------

def find_browser(env=None, exists=None) -> tuple[str, str] | None:
    """(path, "edge" | "chrome") of an installed Edge, else Chrome; None
    when neither is found."""
    env = os.environ if env is None else env
    exists = exists or os.path.isfile
    roots = [env.get(name, "") for name in ("ProgramFiles(x86)", "ProgramFiles", "ProgramW6432", "LOCALAPPDATA")]
    candidates = []
    for kind, parts in (("edge", ("Microsoft", "Edge", "Application", "msedge.exe")),
                        ("chrome", ("Google", "Chrome", "Application", "chrome.exe"))):
        candidates += [(str(PureWindowsPath(root, *parts)), kind) for root in roots if root]
        found = shutil.which(parts[-1])
        if found:
            candidates.append((found, kind))
    return next(((path, kind) for path, kind in candidates if exists(path)), None)


def profile_folder(base: Path, profile_id: str) -> Path:
    """The browser's own profile folder for this desktop profile (a
    separate instance: never the user's browser)."""
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", profile_id)[:64] or "page"
    return base / safe


def browser_command(browser: str, kind: str, url: str, bounds: tuple[int, int, int, int], fullscreen: bool,
                    user_data_dir: Path) -> list:
    """The browser in its own window on the monitor ``bounds`` (left, top,
    right, bottom): full screen as kiosk, or an app window of that size."""
    left, top, right, bottom = bounds
    command = [
        browser,
        f"--user-data-dir={user_data_dir}",
        "--no-first-run",
        "--no-default-browser-check",
        "--disable-features=Translate",
        "--disable-session-crashed-bubble",
        "--hide-crash-restore-bubble",
        "--disable-infobars",
        "--autoplay-policy=no-user-gesture-required",
        f"--window-position={left},{top}",
        f"--window-size={right - left},{bottom - top}",
    ]
    if fullscreen:
        command += ["--kiosk", "--start-fullscreen"]
        if kind == "edge":
            command.append("--edge-kiosk-type=fullscreen")
        return command + [url]
    return command + [f"--app={url}"]
