"""Fetch Bible verses for program items.

Uses a configurable GET endpoint. The default is bible-api.com; set
BIBLE_API_URL to another URL with a ``{reference}`` placeholder.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request


class BibleError(ValueError):
    pass


def split_references(value: str) -> list[str]:
    """Line-separated Bible references; semicolons are accepted as separators too."""
    parts = []
    for line in value.replace("\r", "").split("\n"):
        parts.extend(part.strip() for part in line.split(";") if part.strip())
    return parts


def fetch_verses(value: str) -> list[dict]:
    references = split_references(value)
    if not references:
        raise BibleError("Bibelvers ist leer")
    if len(references) > 20:
        raise BibleError("Maximal 20 Bibelverse möglich")
    verses = [fetch_verse(reference) for reference in references]
    return verses


def fetch_verse(reference: str) -> dict:
    reference = reference.strip()
    if not reference:
        raise BibleError("Bibelvers ist leer")
    if len(reference) > 120:
        raise BibleError("Bibelvers ist zu lang")

    template = os.environ.get("BIBLE_API_URL", "https://bible-api.com/{reference}").strip()
    if "{reference}" in template:
        url = template.replace("{reference}", urllib.parse.quote(reference, safe=""))
    else:
        separator = "&" if "?" in template else "?"
        url = f"{template}{separator}reference={urllib.parse.quote(reference, safe='')}"

    try:
        with urllib.request.urlopen(url, timeout=8) as response:
            data = json.loads(response.read().decode("utf-8-sig"))
    except Exception as exc:
        raise BibleError(f"Bibel-API nicht erreichbar: {exc}") from exc

    text = data.get("text") if isinstance(data, dict) else None
    resolved = data.get("reference") if isinstance(data, dict) else None
    if not isinstance(text, str) or not text.strip():
        raise BibleError("Bibel-API lieferte keinen Vers")
    return {"reference": resolved if isinstance(resolved, str) and resolved.strip() else reference,
            "text": " ".join(text.split())}
