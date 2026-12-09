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

import base64
import configparser
import os
import re
import shutil
import subprocess
import time
from pathlib import Path, PureWindowsPath
from urllib.parse import urlsplit

# A profile whose path is this shows the agent's own clock.
CLOCK_PATH = "clock:"
# The clock page the agent's own clock replaces (Uhr.url).
CLOCK_HOSTS = {"lifeofriley.de", "www.lifeofriley.de"}
MAX_URL = 2000
_WEB_URL_RE = re.compile(r"https?://[^\s\"<>]+", re.IGNORECASE)
MAX_URL_FILE_BYTES = 64 * 1024


def is_web_url(value) -> bool:
    """An http(s) link (what a browser may open): the whole text, no control
    characters, with a host."""
    if not isinstance(value, str) or len(value) > MAX_URL or any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        return False
    if not _WEB_URL_RE.fullmatch(value):
        return False
    try:
        return bool(urlsplit(value).hostname)
    except ValueError:
        return False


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


def profile_folder(base: Path, start_id: str, monitor: int | None = None) -> Path:
    """The browser's own profile folder for a desktop key (a separate
    instance: never the user's browser). One per key: a step's start id
    "<key>--<hash of the link>" uses its key's folder (app/row_files.py).
    A further monitor of the key (a second browser at the same time) has
    its own: "<key>.m<monitor>". A key never holds a dot, so no key's folder
    is another's ("uhr.m2" is never the key "uhr-m2" or "uhr_m2")."""
    key = start_id.split("--", 1)[0]
    safe = re.sub(r"[^A-Za-z0-9_-]", "_", key)[:64] or "page"
    if monitor is not None:
        safe += f".m{int(monitor)}"
    return base / safe


FOLDER_KEEP_SECONDS = 30 * 86400  # a key's folder not used for this long is removed


def stale_folders(base: Path, keep, now: float | None = None) -> list:
    """Profile folders of keys not used for FOLDER_KEEP_SECONDS (never keep:
    one folder or several, e.g. a key's folders for each of its monitors)."""
    now = time.time() if now is None else now
    keep = {keep} if isinstance(keep, Path) else set(keep)
    try:
        entries = list(base.iterdir())
    except OSError:
        return []
    stale = []
    for entry in entries:
        try:
            if entry.is_dir() and entry not in keep and now - entry.stat().st_mtime > FOLDER_KEEP_SECONDS:
                stale.append(entry)
        except OSError:
            continue
    return stale


def remove_stale_folders(base: Path, keep, now: float | None = None) -> list:
    removed = []
    for folder in stale_folders(base, keep, now):
        shutil.rmtree(folder, ignore_errors=True)
        removed.append(folder)
    return removed


# Every Edge / Chrome process with its command line, one "pid<TAB>command
# line" per line; which of them use a folder is decided here (uses_folder),
# so the script takes no input at all.
_BROWSER_PROCESSES_SCRIPT = r"""
Get-CimInstance Win32_Process -Filter "Name = 'msedge.exe' OR Name = 'chrome.exe'" |
    Where-Object { $_.CommandLine } |
    ForEach-Object { "$($_.ProcessId)`t$($_.CommandLine)" }
"""


def uses_folder(command_line: str, folder: Path) -> bool:
    """The command line names exactly this profile folder: the folder ends
    there (a quote, whitespace or the end follows), so the key "uhr" never
    matches the folder of "uhrzeit"."""
    pattern = r'--user-data-dir="?' + re.escape(str(folder).rstrip("\\/")) + r'[\\/]?(?:["\s]|$)'
    return re.search(pattern, command_line, re.IGNORECASE) is not None


def processes_using_folder(folder: Path, run=None) -> list:
    """Process ids of Edge / Chrome running with this profile folder (a
    browser that survived a close or an agent restart); [] where that cannot
    be told."""
    if os.name != "nt" and run is None:
        return []
    run = run or subprocess.run
    encoded = base64.b64encode(_BROWSER_PROCESSES_SCRIPT.encode("utf-16-le")).decode("ascii")
    try:
        finished = run(["powershell.exe", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                        "-EncodedCommand", encoded], stdin=subprocess.DEVNULL, capture_output=True, timeout=20,
                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    found = set()
    for line in (finished.stdout or b"").decode("utf-8", "replace").splitlines():
        pid, _sep, command_line = line.strip().partition("\t")
        if pid.isdigit() and uses_folder(command_line, folder):
            found.add(int(pid))
    return sorted(found)


def end_processes(pids, run=None) -> list:
    """End these processes and their children (taskkill /T /F)."""
    run = run or subprocess.run
    ended = []
    for pid in pids:
        try:
            run(["taskkill", "/PID", str(pid), "/T", "/F"], stdin=subprocess.DEVNULL, capture_output=True,
                timeout=15, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            ended.append(pid)
        except (OSError, subprocess.SubprocessError):
            continue
    return ended


def browser_command(browser: str, kind: str, url: str, bounds: tuple[int, int, int, int], fullscreen: bool,
                    user_data_dir: Path, muted: bool = False) -> list:
    """The browser in its own window on the monitor ``bounds`` (left, top,
    right, bottom): full screen as kiosk, or an app window of that size.
    muted: a further monitor's copy of the page, so its sound plays once."""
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
        # No browser left running in the background once its window closes.
        "--disable-background-mode",
        "--autoplay-policy=no-user-gesture-required",
        f"--window-position={left},{top}",
        f"--window-size={right - left},{bottom - top}",
    ]
    if muted:
        command.append("--mute-audio")
    if fullscreen:
        command += ["--kiosk", "--start-fullscreen"]
        if kind == "edge":
            command.append("--edge-kiosk-type=fullscreen")
        return command + [url]
    return command + [f"--app={url}"]
