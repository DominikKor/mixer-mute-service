"""Bible verses from a web API: only when no translation is installed on
the service (app/bible/store.py) and BIBLE_API_URL is set.

BIBLE_API_URL is an http(s) URL with a ``{reference}`` placeholder, or
without one (then ``?reference=...`` is appended); the reference is sent as
the service writes it ("Johannes 3,16–18"). The endpoint answers JSON with
``text`` (and optionally ``reference``). Every request has a timeout and
runs off the event loop; an answer is kept for a while.
"""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time
import urllib.parse
import urllib.request

from .errors import BibleError

MAX_REFERENCE_LENGTH = 120
REQUEST_TIMEOUT_SECONDS = 6.0
TOTAL_TIMEOUT_SECONDS = 10.0
MAX_RESPONSE_BYTES = 512 * 1024
CACHE_SECONDS = 6 * 3600
_CACHE_SIZE = 200

_cache: dict = {}  # url -> (fetched at, verse)
_cache_lock = threading.Lock()


def configured() -> bool:
    return bool(os.environ.get("BIBLE_API_URL", "").strip())


async def fetch_verse_async(reference: str) -> dict:
    try:
        return await asyncio.wait_for(asyncio.to_thread(fetch_verse, reference), TOTAL_TIMEOUT_SECONDS)
    except asyncio.TimeoutError as exc:
        raise BibleError("Bibel-API antwortet nicht") from exc


def api_url(reference: str) -> str:
    template = os.environ.get("BIBLE_API_URL", "").strip()
    if not template:
        raise BibleError("Keine Bibel-API eingestellt (BIBLE_API_URL)")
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
