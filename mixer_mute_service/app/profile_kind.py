"""The kind of a desktop profile (image, audio, program, file), taken from its
path instead of being chosen by hand.

- a YouTube link: audio (the agent plays its sound),
- Mission Spotlight (the path is a folder): file for a new profile; the
  folder says nothing about the week's file, so an existing Spotlight
  profile keeps its kind (image, file or audio: weekly music plays with mpv),
- an image or audio extension: image / audio,
- .exe: program (only .exe files are started as programs; .lnk, .bat and
  .cmd open through Windows like any other file, which runs them),
- the agent's own clock ("clock:"): image (shown in the agent's window and
  closed like an image),
- the live Bible page ("bible:"): image (shown in the agent's song window;
  the service sends the page, the agent never gets this path),
- an http(s) link or a .url shortcut: file (the agent opens it in its own
  browser window, full screen on the monitor),
- anything else (video, PDF, slides, ...): file, opened with the
  Windows default app.

A name without an extension (e.g. ``obs64*``) says nothing either; then the
kind the profile already has is kept, and a new profile becomes a file.

The dialog picks a key's **type** (PROFILE_TYPES) instead of a path for the
special keys: "path" (a file or link, the kind as above), "spotlight"
(Mission Spotlight: the week's file from the one folder in the service's
settings, app/mission_spotlight.py), "clock" and "bible". The types are kept
in the fields config.yaml always had (type_of / type_fields), so nothing new
reaches config.yaml or an agent.

The page shows the same result live (app/static/js/desktop.js,
profileKindOf); tests/test_profile_kind.py checks both agree.
"""

from __future__ import annotations

import re
from pathlib import PureWindowsPath
from typing import Optional
from urllib.parse import urlsplit

from .youtube import is_youtube_url, normalize_youtube_url

IMAGE_EXTENSIONS = frozenset({
    # Only what the display agent can open (Pillow): no .svg, no .heic (those are files).
    ".png", ".jpg", ".jpeg", ".jfif", ".gif", ".bmp", ".webp", ".tif", ".tiff", ".ico",
})
AUDIO_EXTENSIONS = frozenset({
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".oga", ".opus", ".wma", ".aif", ".aiff", ".mka",
})
PROGRAM_EXTENSIONS = frozenset({".exe"})
KINDS = ("image", "audio", "program", "file")
# The display agent's own clock (desktop_agent/webpage.py CLOCK_PATH).
CLOCK_PATH = "clock:"
# A key that shows the live Bible page (app/api/bible.py). Only the service
# reads it: the page goes to the agent's song window (/song), never /display.
BIBLE_PATH = "bible:"
PROFILE_TYPES = ("path", "spotlight", "clock", "bible")
_WEB_URL_RE = re.compile(r"https?://[^\s\"<>]+", re.IGNORECASE)
MAX_URL = 2000


def is_clock(path) -> bool:
    return isinstance(path, str) and path.strip().lower() == CLOCK_PATH


def is_bible(path) -> bool:
    return isinstance(path, str) and path.strip().lower() == BIBLE_PATH


def is_web_url(path) -> bool:
    """An http(s) link the agent opens in its own browser window (not YouTube:
    that is audio)."""
    if not isinstance(path, str) or len(path) > MAX_URL or any(ord(c) < 0x20 or ord(c) == 0x7F for c in path):
        return False
    if not _WEB_URL_RE.fullmatch(path) or is_youtube_url(path):
        return False
    try:
        return bool(urlsplit(path).hostname)
    except ValueError:
        return False


def detect_kind(path: str, mission_spotlight: bool = False) -> Optional[str]:
    """The kind the path asks for, or None when it says nothing (no extension)."""
    value = normalize_youtube_url((path or "").strip())
    if is_youtube_url(value):
        return "audio"
    if is_clock(value) or is_bible(value):
        return "image"
    if is_web_url(value):
        return "file"
    if mission_spotlight:
        return None  # a folder: the kind is not in the path
    name = PureWindowsPath(value).name
    if not name or name.endswith("*") or "." not in name.strip("."):
        return None
    suffix = "." + name.rsplit(".", 1)[1].lower()
    if suffix in IMAGE_EXTENSIONS:
        return "image"
    if suffix in AUDIO_EXTENSIONS:
        return "audio"
    if suffix in PROGRAM_EXTENSIONS:
        return "program"
    return "file"


def profile_kind(path: str, mission_spotlight: bool = False, *, sent: Optional[str] = None,
                 stored: Optional[dict] = None) -> str:
    """The kind a saved profile gets.

    stored: the profile as it was ({"path", "kind", "mission_spotlight"}) when
    an existing one is edited. Its kind stays while path and Mission
    Spotlight are unchanged (also against a different kind sent by an old
    page). Otherwise the path decides. Only when it says nothing does a
    kind sent by an old page count, then the stored one, then "file".
    """
    if stored and stored.get("kind") in KINDS and (stored.get("path") or "") == (path or "") \
            and bool(stored.get("mission_spotlight")) == bool(mission_spotlight):
        return stored["kind"]
    detected = detect_kind(path, mission_spotlight)
    if detected:
        return detected
    for kind in (sent, (stored or {}).get("kind")):
        if kind in KINDS and not (mission_spotlight and kind == "program"):
            return kind
    return "file"


def type_of(profile) -> str:
    """The type of a saved profile (a DesktopProfileConfig or its dict)."""
    get = profile.get if isinstance(profile, dict) else lambda key, default=None: getattr(profile, key, default)
    if get("mission_spotlight", False):
        return "spotlight"
    path = get("path", "")
    if is_clock(path):
        return "clock"
    if is_bible(path):
        return "bible"
    return "path"


def type_fields(profile_type: str, stored: Optional[dict] = None) -> dict:
    """path, kind and mission_spotlight of a special type, chosen in the
    dialog (no path from the user).

    - clock: "clock:", an image (the agent's own clock);
    - bible: "bible:", an image (the live Bible page in the song window);
    - spotlight: the week's file from the folder in the settings. A new
      Spotlight key opens it as a file (the week's video: the agent plays a
      video in mpv, anything else opens with its Windows app). A key that
      already was one keeps its kind (an old image or audio Spotlight key
      stays as it was) and its old folder, which only counts while no
      folder is set (app/mission_spotlight.py).
    """
    if profile_type == "clock":
        return {"path": CLOCK_PATH, "kind": "image", "mission_spotlight": False}
    if profile_type == "bible":
        return {"path": BIBLE_PATH, "kind": "image", "mission_spotlight": False}
    if profile_type == "spotlight":
        if stored and stored.get("mission_spotlight") and stored.get("kind") in ("image", "audio", "file"):
            return {"path": stored.get("path") or "", "kind": stored["kind"], "mission_spotlight": True}
        return {"path": "", "kind": "file", "mission_spotlight": True}
    raise ValueError(f"no fixed fields for type {profile_type!r}")
