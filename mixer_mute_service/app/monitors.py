"""Which sources a desktop key shows on several monitors of its PC.

A key's ``monitors`` (2 to 5 of its PC's monitors, numbered from the left)
show the same thing on each, started together and closed together:

- an image: one agent window per monitor,
- a document the agent shows page by page: one window per monitor, paged together,
- a video: one mpv per monitor; only the first plays the sound,
- a web page (a link or a .url shortcut): one browser window per monitor,
  each with its own profile folder; only the first plays the sound,
- the agent's own clock: one clock window per monitor,
- Mission Spotlight: whatever the week's file is (video, image, document).

Programs and audio have no monitors; a file Windows opens with its own app
gets one window there, which the agent cannot repeat.

Images and documents on several monitors are known to every agent since
documents; the rest needs an agent with the feature "monitors"
(app/agent_features.py). An older agent then gets the first monitor only and
the answer carries a warning that says so.
"""

from __future__ import annotations

from pathlib import PureWindowsPath
from typing import Optional

from .documents import is_document
from .profile_kind import is_bible, is_clock, is_web_url

FEATURE = "monitors"
# As the display agent's VIDEO_SUFFIXES (desktop_agent/show_image_agent.py).
VIDEO_EXTENSIONS = frozenset({".mp4", ".m4v", ".mov", ".mkv", ".avi", ".wmv", ".webm", ".mpg", ".mpeg", ".ts"})
# Shown by every agent that knows "monitors" at all (images, documents).
_KNOWN_TO_OLD_AGENTS = {"image", "document"}


def content(kind: str, path: str) -> Optional[str]:
    """What a start of this kind and path shows, as far as several monitors
    go: image, document, video, web, clock, "unknown" (a name ending in *:
    the agent fills it in; it shows on several monitors when the file it
    finds can), or None: one window only (programs, audio, the Bible page, a
    file Windows opens with its own app)."""
    if kind == "image":
        if is_bible(path):
            return None
        return "clock" if is_clock(path) else "image"
    if kind != "file":
        return None
    if is_web_url(path):
        return "web"
    name = PureWindowsPath(path or "").name
    if name.endswith("*"):
        return "unknown"
    suffix = PureWindowsPath(name).suffix.lower()
    if suffix == ".url":
        return "web"  # or the clock, when it points to the clock page
    if is_document(path):
        return "document"
    if suffix in VIDEO_EXTENSIONS:
        return "video"
    return None


def refusal(kind: str, path: str, mission_spotlight: bool = False) -> Optional[str]:
    """Why a key of this kind and path cannot be saved with several
    monitors; None when it can (also for a Mission Spotlight key: its file
    is known only when it runs)."""
    if kind == "program":
        return "several monitors are not possible for programs (one window)"
    if kind == "audio":
        return "audio has no monitor"
    if is_bible(path):
        return "the Bible page shows on one monitor"
    if mission_spotlight and not (path or "").strip():
        return None
    if content(kind, path) is None:
        return ("several monitors are possible for images, documents, videos, web pages and the clock; "
                "this file opens in its Windows app (one window)")
    return None


def needs_feature(what: Optional[str]) -> bool:
    """Several monitors of this content need an agent with FEATURE."""
    return what is not None and what not in _KNOWN_TO_OLD_AGENTS


def first_only_warning(monitor: int, reason: Optional[str] = None) -> str:
    """The warning of a start shown on its first monitor only (German, for the page)."""
    text = f"Nur auf Monitor {monitor} gezeigt"
    return f"{text}: {reason}" if reason else f"{text}."
