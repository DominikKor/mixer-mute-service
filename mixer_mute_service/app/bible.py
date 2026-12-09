"""Fetch Bible verses for program items.

Uses a configurable GET endpoint. The default is bible-api.com; set the
environment variable BIBLE_API_URL (on the streaming PC: next to the other
service settings) to another http(s) URL, with a ``{reference}`` placeholder
or without one (then ``?reference=...`` is appended). The endpoint answers
JSON with ``text`` and optionally ``reference``.

Every request has a timeout and runs off the event loop (fetch_verses_async,
with an overall deadline), so a slow or unreachable API never holds up the
service; a verse once fetched is kept for a while, so a row that shows its
verses on several screens asks the API only once.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import urllib.parse
import urllib.request

DEFAULT_API_URL = "https://bible-api.com/{reference}"
MAX_REFERENCES = 20
MAX_REFERENCE_LENGTH = 120
# The desktop agent's song window takes at most 8000 characters per field
# (desktop_agent/show_image_agent.py _valid_song_request).
MAX_TEXT_LENGTH = 8000
REQUEST_TIMEOUT_SECONDS = 6.0
# The whole lookup (up to MAX_REFERENCES requests, one after the other).
TOTAL_TIMEOUT_SECONDS = 20.0
MAX_RESPONSE_BYTES = 512 * 1024
CACHE_SECONDS = 6 * 3600
_CACHE_SIZE = 200

_cache: dict = {}  # url -> (fetched at, verse)
_cache_lock = threading.Lock()


class BibleError(ValueError):
    pass


def split_references(value: str) -> list[str]:
    """Line-separated Bible references; semicolons are accepted as separators too."""
    parts = []
    for line in value.replace("\r", "").split("\n"):
        parts.extend(part.strip() for part in line.split(";") if part.strip())
    return parts


def check_references(value: str) -> list[str]:
    """The references of a value, or BibleError (what a program row may hold)."""
    references = split_references(value)
    if not references:
        raise BibleError("Bibelvers ist leer")
    if len(references) > MAX_REFERENCES:
        raise BibleError(f"Maximal {MAX_REFERENCES} Bibelverse möglich")
    for reference in references:
        if len(reference) > MAX_REFERENCE_LENGTH:
            raise BibleError("Bibelvers ist zu lang")
    return references


def fetch_verses(value: str) -> list[dict]:
    """[{"reference", "text"}, ...] in the order given. Blocking: from async
    code use fetch_verses_async."""
    return [fetch_verse(reference) for reference in check_references(value)]


async def fetch_verses_async(value: str) -> list[dict]:
    check_references(value)  # a bad value is refused at once, without a thread
    try:
        return await asyncio.wait_for(asyncio.to_thread(fetch_verses, value), TOTAL_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise BibleError("Bibel-API antwortet nicht") from exc


def combined(verses: list[dict]) -> tuple[str, str]:
    """(reference line, text) of several verses, as shown on a screen."""
    reference = "; ".join(verse["reference"] for verse in verses)
    text = "\n".join(verse["text"] for verse in verses)
    if len(reference) > MAX_TEXT_LENGTH or len(text) > MAX_TEXT_LENGTH:
        raise BibleError("Bibeltext ist zu lang für die Anzeige (weniger Verse wählen)")
    return reference, text


def api_url(reference: str) -> str:
    template = os.environ.get("BIBLE_API_URL", "").strip() or DEFAULT_API_URL
    quoted = urllib.parse.quote(reference, safe="")
    if "{reference}" in template:
        url = template.replace("{reference}", quoted)
    else:
        separator = "&" if "?" in template else "?"
        url = f"{template}{separator}reference={quoted}"
    parts = urllib.parse.urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise BibleError("BIBLE_API_URL muss eine http(s)-Adresse sein")
    return url


def fetch_verse(reference: str) -> dict:
    reference = reference.strip()
    if not reference:
        raise BibleError("Bibelvers ist leer")
    if len(reference) > MAX_REFERENCE_LENGTH:
        raise BibleError("Bibelvers ist zu lang")
    url = api_url(reference)
    now = time.monotonic()
    with _cache_lock:
        hit = _cache.get(url)
        if hit is not None and now - hit[0] < CACHE_SECONDS:
            return dict(hit[1])

    try:
        request = urllib.request.Request(url, headers={"Accept": "application/json"})
        with urllib.request.urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise BibleError("Antwort der Bibel-API ist zu groß")
        data = json.loads(raw.decode("utf-8-sig"))
    except BibleError:
        raise
    except Exception as exc:  # noqa: BLE001 - network, HTTP and JSON errors all mean: no verse
        raise BibleError(f"Bibel-API nicht erreichbar: {exc}") from exc

    text = data.get("text") if isinstance(data, dict) else None
    resolved = data.get("reference") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise BibleError(f"Bibel-API lieferte keinen Vers für {reference}")
    verse = {"reference": resolved.strip() if isinstance(resolved, str) and resolved.strip() else reference,
             "text": " ".join(text.split())}
    with _cache_lock:
        if len(_cache) >= _CACHE_SIZE:
            _cache.pop(next(iter(_cache)))
        _cache[url] = (now, verse)
    return dict(verse)
