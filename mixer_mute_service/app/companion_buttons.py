"""Persistent category and button data for Companion controls."""

from __future__ import annotations

import asyncio
import logging
import re
import unicodedata
import uuid
from copy import deepcopy
from pathlib import Path
from typing import List, Optional

from .jsonstore import backup_corrupt, read_json, write_json_atomic, write_json_async

log = logging.getLogger("mixer.companion_buttons")

COMPANION_BUTTONS = [
    {"id": "beamer-freeze", "label": "Beamer freeze", "kind": "native", "category_id": "beamer", "native_action": {"type": "beamer-command", "command": "freeze"}},
    {"id": "beamer-hide", "label": "Beamer hide", "kind": "native", "category_id": "beamer", "native_action": {"type": "beamer-set", "hidden": True}},
    {"id": "beamer-unhide", "label": "Beamer unhide", "kind": "native", "category_id": "beamer", "native_action": {"type": "beamer-set", "hidden": False}},
    {"id": "beamer-power-off", "label": "Beamer off", "kind": "native", "category_id": "beamer", "native_action": {"type": "beamer-command", "command": "power-off"}},
    {"id": "beamer-power-on", "label": "Beamer on", "kind": "native", "category_id": "beamer", "native_action": {"type": "beamer-command", "command": "power-on"}},
    {"id": "beamer-live", "label": "Beamer Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-live", "scene": "BeamerVonVorne", "source": "Beamer"}},
    {"id": "pultmikro-mute", "label": "Pultmikro Mute", "kind": "channel", "category_id": "mixer", "channel": 1, "operation": "mute"},
    {"id": "gebetsmikro-unmute", "label": "Gebetsmikro Unmute", "kind": "channel", "category_id": "mixer", "channel": 2, "operation": "unmute"},
]

# Keys of Companion's first page that were the same as the native-obs-* keys
# (Cam 2 Live twice, PC2 Live three times, Start/Ende twice). Since v10 only
# the native key is in Steuerung; program rows, shortcuts and own keys that
# still name an old ID run the native key.
_V10_ALIASES = {
    "cam1-live": "native-obs-cam1-live",
    "cam2-live-top": "native-obs-cam2-live",
    "cam2-live-bottom": "native-obs-cam2-live",
    "pc2-live-top-left": "native-obs-pc2-live",
    "pc2-live-top-right": "native-obs-pc2-live",
    "cam1-toggle": "native-obs-cam1-toggle",
    "start": "native-obs-start",
    "ende": "native-obs-end",
}
# v14: "Bibel Cam1/Cam2 Beamer" are one key, "Bibeltext live" (the scene on
# air). Companion buttons, program rows, shortcuts and own keys that still
# name an old ID run it.
BIBLE_LIVE_ID = "native-obs-bible-live"
# v15: "Antippen ist live": the Bible text has three keys of its own, "Bibel
# ein/aus" (the last chosen passage shown or hidden) and "Bibel ◀ / ▶"; the
# old Bible keys (Cam1 / Cam2, "Bibeltext live") run "Bibel ein/aus".
BIBLE_TOGGLE_ID = "native-bible-toggle"
BIBLE_PREV_ID = "native-bible-prev"
BIBLE_NEXT_ID = "native-bible-next"
_V15_ALIASES = {"native-obs-bible-cam1": BIBLE_TOGGLE_ID, "native-obs-bible-cam2": BIBLE_TOGGLE_ID,
                BIBLE_LIVE_ID: BIBLE_TOGGLE_ID}
BUTTON_ALIASES = {**_V10_ALIASES, **_V15_ALIASES}
# How those old keys came in the catalog (all in the OBS category): one the
# user renamed or moved is kept as an own key (see _merge_duplicate_obs_keys).
_OLD_DUPLICATE_LABELS = {
    "cam1-live": "Cam 1 Live", "cam2-live-top": "Cam 2 Live", "cam2-live-bottom": "Cam 2 Live",
    "pc2-live-top-left": "PC2 Live", "pc2-live-top-right": "PC2 Live", "cam1-toggle": "Cam1 ein/aus",
    "start": "Start", "ende": "Ende",
    "native-obs-bible-cam1": "Bibel Cam1 Beamer", "native-obs-bible-cam2": "Bibel Cam2 Beamer",
    BIBLE_LIVE_ID: "Bibeltext live",
}

_SHELLY_BUTTONS = [
    ("left", "Licht Links"), ("center-left", "Licht Mitte Links"),
    ("center-right", "Licht Mitte Rechts"), ("right", "Licht Rechts"),
    ("front", "Licht Vorne"), ("tech", "Licht Technik"), ("stage", "Licht Bühne"),
]
_ROOM_CIRCUITS = ["light-center-right", "light-left", "light-stage", "light-right", "light-center-left", "light-front"]
NATIVE_BUTTONS = [
    {"id": f"native-shelly-{key}", "label": label, "kind": "native", "category_id": "light",
     "native_action": {"type": "shelly-toggle", "target": f"light-{key}"}}
    for key, label in _SHELLY_BUTTONS
] + [
    # As in Companion: "Licht AN/AUS" leave the Technik circuit alone (the
    # desk must not go dark), "Licht Mitte AN" is the middle and the front.
    {"id": "native-shelly-all-on", "label": "Licht AN", "kind": "native", "category_id": "light",
     "native_action": {"type": "shelly-set-group", "targets": _ROOM_CIRCUITS, "on": True}},
    {"id": "native-shelly-all-off", "label": "Licht AUS", "kind": "native", "category_id": "light",
     "native_action": {"type": "shelly-set-group", "targets": _ROOM_CIRCUITS, "on": False}},
    {"id": "native-shelly-center-on", "label": "Licht Mitte AN", "kind": "native", "category_id": "light",
     "native_action": {"type": "shelly-set-group", "targets": ["light-center-right", "light-center-left", "light-front"], "on": True}},
]
for _zone, _label in (("left", "Links"), ("center-left", "Mitte Links"), ("center-right", "Mitte Rechts"), ("right", "Rechts")):
    NATIVE_BUTTONS.extend([
        {"id": f"native-artnet-{_zone}-up", "label": f"Bühne { _label } Heller", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-zone-adjust", "zone": _zone, "delta": 50}},
        {"id": f"native-artnet-{_zone}-down", "label": f"Bühne { _label } Dunkler", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-zone-adjust", "zone": _zone, "delta": -50}},
    ])
NATIVE_BUTTONS.extend([
    {"id": "native-artnet-all-up", "label": "Bühne Alle Heller", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-all-adjust", "delta": 50}},
    {"id": "native-artnet-all-down", "label": "Bühne Alle Dunkler", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-all-adjust", "delta": -50}},
    {"id": "native-artnet-start-up", "label": "Starthelligkeit Heller", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-start-adjust", "delta": 50}},
    {"id": "native-artnet-start-down", "label": "Starthelligkeit Dunkler", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-start-adjust", "delta": -50}},
    {"id": "native-artnet-steps-up", "label": "Dimm-Schrittweite Größer", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-setting-adjust", "setting": "steps", "delta": 5}},
    {"id": "native-artnet-steps-down", "label": "Dimm-Schrittweite Kleiner", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-setting-adjust", "setting": "steps", "delta": -5}},
    {"id": "native-artnet-fade-faster", "label": "Licht-Übergang Schneller", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-setting-adjust", "setting": "fade_ms", "delta": -250}},
    {"id": "native-artnet-fade-slower", "label": "Licht-Übergang Langsamer", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-setting-adjust", "setting": "fade_ms", "delta": 250}},
    {"id": "native-artnet-warm-up", "label": "Bühne Wärmer", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-global-adjust", "color": "warm", "delta": 50}},
    {"id": "native-artnet-warm-down", "label": "Bühne Weniger warm", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-global-adjust", "color": "warm", "delta": -50}},
    {"id": "native-artnet-cold-up", "label": "Bühne Kälter", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-global-adjust", "color": "cold", "delta": 50}},
    {"id": "native-artnet-cold-down", "label": "Bühne Weniger kalt", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-global-adjust", "color": "cold", "delta": -50}},
])

for _camera in ("cam1", "cam2"):
    for _preset, _label in ((1, "Pult nah"), (2, "Pult weit"), (3, "Klavier"), (4, "Tasten"), (5, "Raum")):
        NATIVE_BUTTONS.append({
            "id": f"native-{_camera}-preset-{_preset}", "label": f"{_camera.upper()} {_label}",
            "kind": "native", "category_id": "cameras",
            "native_action": {"type": "visca-preset", "camera": _camera, "preset": _preset},
        })
    NATIVE_BUTTONS.extend([
        {"id": f"native-{_camera}-zoom-in", "label": f"{_camera.upper()} Zoom IN", "kind": "native", "category_id": "cameras", "native_action": {"type": "visca-zoom", "camera": _camera, "direction": "in"}},
        {"id": f"native-{_camera}-zoom-out", "label": f"{_camera.upper()} Zoom OUT", "kind": "native", "category_id": "cameras", "native_action": {"type": "visca-zoom", "camera": _camera, "direction": "out"}},
    ])
NATIVE_BUTTONS.extend([
    {"id": "native-cam1-preset-logo", "label": "CAM1 PSET Logo", "kind": "native", "category_id": "cameras", "native_action": {"type": "visca-preset", "camera": "cam1", "preset": 7}},
    {"id": "native-cam1-preset-prayer", "label": "CAM1 PSET Gebet", "kind": "native", "category_id": "cameras", "native_action": {"type": "visca-preset", "camera": "cam1", "preset": 8}},
    {"id": "native-cam2-preset-prayer", "label": "CAM2 PSET Gebet", "kind": "native", "category_id": "cameras", "native_action": {"type": "visca-preset", "camera": "cam2", "preset": 8}},
    {"id": "native-artnet-zone-left-toggle", "label": "Bühne Links", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-zone-toggle", "zone": "left"}},
    {"id": "native-artnet-zone-center-left-toggle", "label": "Bühne Mitte Links", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-zone-toggle", "zone": "center-left"}},
    {"id": "native-artnet-zone-center-right-toggle", "label": "Bühne Mitte Rechts", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-zone-toggle", "zone": "center-right"}},
    {"id": "native-artnet-zone-right-toggle", "label": "Bühne Rechts", "kind": "native", "category_id": "light", "native_action": {"type": "artnet-zone-toggle", "zone": "right"}},
    # As on Companion's main page: the camera's source is made visible in its
    # own scene, then that scene goes live (v9; it used to be enabled in the
    # scene on air before the switch).
    {"id": "native-obs-cam1-live", "label": "Cam 1 Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-live", "scene": "Cam 1", "source": "Cam1"}},
    {"id": "native-obs-cam2-live", "label": "Cam 2 Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-live", "scene": "Cam 2", "source": "Cam2"}},
    {"id": "native-obs-pc2-live", "label": "PC2 Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-live", "scene": "PC2", "source_scene": "Current Scene", "source": "Capture_PC2"}},
    {"id": "native-obs-cam1-toggle", "label": "Cam 1 ein/aus", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-source-toggle", "scene": "Preview Scene", "source": "Cam1_klein", "hide_sources": ["Capture_PC2", "Beamer", "Cam2_klein"]}},
    {"id": "native-obs-cam2-toggle", "label": "Cam 2 ein/aus", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-source-toggle", "scene": "Preview Scene", "source": "Cam2_klein", "hide_sources": ["Capture_PC2", "Beamer", "Cam1_klein"]}},
    {"id": "native-obs-pc2-toggle", "label": "PC2 ein/aus", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-source-toggle", "scene": "Preview Scene", "source": "Capture_PC2", "hide_sources": ["Cam1_klein", "Beamer", "Cam2_klein"]}},
    {"id": "native-obs-start", "label": "Start", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Willkommen (neu)"}},
    {"id": "native-obs-end", "label": "Ende", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Ende (neu)"}},
    # v9: the other OBS keys of the Companion page.
    {"id": "native-obs-cam1-cam2-small", "label": "Cam 1 & 2 klein Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Cam 1 & Cam 2 klein"}},
    {"id": "native-obs-cam2-cam1-small", "label": "Cam 2 & 1 klein Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Cam 2 & Cam 1 klein"}},
    {"id": "native-obs-droidcam-live", "label": "Droid Cam Live", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-live", "scene": "DroidCam", "source": "Videoaufnahmegerät"}},
    {"id": "native-obs-cam1-presentation", "label": "Cam 1 & Präsi", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Cam 1 & Droidcam"}},
    {"id": "native-obs-cam2-presentation", "label": "Cam 2 & Präsi", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Cam 2 & Droidcam"}},
    {"id": "native-obs-picture", "label": "Bild", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-scene", "scene": "Bild / Gebet"}},
    # v15: the Bible text on every output (app/api/bible.py press_bible_key):
    # shown / hidden, and paging. Nothing in OBS is switched (the overlay
    # page shows or hides it); "Bibeltext live" and "Bibel Cam1/Cam2 Beamer"
    # are aliases of "Bibel ein/aus" (BUTTON_ALIASES).
    {"id": BIBLE_TOGGLE_ID, "label": "Bibel ein/aus", "kind": "native", "category_id": "obs", "native_action": {"type": "bible-toggle"}},
    {"id": BIBLE_PREV_ID, "label": "Bibel ◀", "kind": "native", "category_id": "obs", "native_action": {"type": "bible-page", "delta": -1}},
    {"id": BIBLE_NEXT_ID, "label": "Bibel ▶", "kind": "native", "category_id": "obs", "native_action": {"type": "bible-page", "delta": 1}},
    # v10: Companion's "Übergang Langsam/Schneller": OBS's transition time.
    {"id": "native-obs-transition-slower", "label": "Übergang Langsamer", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-transition-adjust", "delta": 50}},
    {"id": "native-obs-transition-faster", "label": "Übergang Schneller", "kind": "native", "category_id": "obs", "native_action": {"type": "obs-transition-adjust", "delta": -50}},
    # v16: the program's Weiter and Zurück (app/api/program.py; app/actions.py press_button).
    {"id": "native-program-back", "label": "Programm zurück", "kind": "native", "category_id": "program", "native_action": {"type": "program-step", "direction": "back"}},
    {"id": "native-program-next", "label": "Programm weiter", "kind": "native", "category_id": "program", "native_action": {"type": "program-step", "direction": "next"}},
])

# The Overall keys (native-overall-*, catalog v4 to v11) are gone since v12:
# the migration removes them, the own keys that ran them and the empty
# Overall category (_remove_overall_keys); stored program rows, templates and
# shortcuts drop their steps (remove_overall_references in app/row_files.py).
OVERALL_PREFIX = "native-overall-"
OVERALL_CATEGORY_ID = "overall"


def is_overall_id(button_id) -> bool:
    """An ID of a removed Overall key."""
    return isinstance(button_id, str) and button_id.startswith(OVERALL_PREFIX)


COMPANION_BUTTONS = COMPANION_BUTTONS + NATIVE_BUTTONS
COMPANION_BUTTONS_BY_ID = {button["id"]: button for button in COMPANION_BUTTONS}
# The VISCA keys (presets, zoom) stay catalog actions: program rows and the
# camera section use them by ID. Since v7 they are no
# longer keys in Steuerung; the camera section shows them instead.
CAMERA_BUTTONS = [button for button in COMPANION_BUTTONS if button.get("category_id") == "cameras"]
CAMERA_BUTTON_IDS = {button["id"] for button in CAMERA_BUTTONS}
# Since v8 the light keys (the Licht section controls the light) and the two
# mixer keys are no longer in Steuerung either. Program rows and keys made
# from them still run them by ID.
CATALOG_ONLY_BUTTONS = [b for b in COMPANION_BUTTONS if b.get("category_id") in ("light", "mixer")]
CATALOG_ONLY_IDS = {button["id"] for button in CATALOG_ONLY_BUTTONS}
NOT_IN_STEUERUNG_IDS = CAMERA_BUTTON_IDS | CATALOG_ONLY_IDS
# VISCA preset numbers the service recalls and stores (as in native_controls).
CAMERA_PRESET_MIN, CAMERA_PRESET_MAX = 1, 16
# The catalog's preset key of each (camera, number).
CATALOG_PRESET_IDS = {
    (b["native_action"]["camera"], b["native_action"]["preset"]): b["id"]
    for b in CAMERA_BUTTONS if b["native_action"]["type"] == "visca-preset"
}
PRESET_CAMERAS = tuple(sorted({camera for camera, _ in CATALOG_PRESET_IDS}))
# A preset saved in the camera section at a number the catalog has no key for.
_SAVED_PRESET_ID = re.compile(r"^native-(cam\d+)-preset-(\d+)$")


def valid_camera_preset(value: object) -> bool:
    return type(value) is int and CAMERA_PRESET_MIN <= value <= CAMERA_PRESET_MAX


def saved_preset_id(camera: str, preset: int) -> str:
    return f"native-{camera}-preset-{preset}"


def _saved_preset_key(button_id: str) -> Optional[tuple]:
    """(camera, number) of a saved (not catalog) preset ID, else None."""
    match = _SAVED_PRESET_ID.match(button_id) if isinstance(button_id, str) else None
    if match is None or match.group(2).startswith("0"):
        return None
    key = (match.group(1), int(match.group(2)))
    if key[0] not in PRESET_CAMERAS or not valid_camera_preset(key[1]) or key in CATALOG_PRESET_IDS:
        return None
    return key


# Bidirectional formatting characters: an override (U+202E) shows a name
# reversed and can make one key look like another.
_BIDI_CONTROLS = frozenset("\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
# Invisible characters that are not whitespace to str.split(): zero width
# space, word joiner, byte order mark. (The zero width joiner U+200D stays:
# it glues emoji sequences together.)
_INVISIBLE = frozenset("\u200b\u2060\ufeff")
MAX_LABEL_LENGTH = 64
_CAMERA_PREFIX = re.compile(r"^cam\s*\d+\s*", re.IGNORECASE)


def _visible(text: str) -> bool:
    """At least one letter, digit, punctuation mark or symbol."""
    return any(unicodedata.category(ch)[0] in "LNPS" for ch in text)


def clean_label(label) -> str:
    """A camera key's name: whitespace runs become one space; control, bidi
    formatting and invisible characters (NUL, U+202E, U+200B, ...) are
    dropped; a name with nothing visible left is "". ValueError: not text,
    or longer than MAX_LABEL_LENGTH."""
    if not isinstance(label, str):
        raise ValueError(f"label must be text of at most {MAX_LABEL_LENGTH} characters")
    kept = "".join(
        ch for ch in label
        if ch.isspace() or (unicodedata.category(ch) != "Cc" and ch not in _BIDI_CONTROLS and ch not in _INVISIBLE)
    )
    label = " ".join(kept.split())
    if len(label) > MAX_LABEL_LENGTH:
        raise ValueError(f"label must be text of at most {MAX_LABEL_LENGTH} characters")
    return label if _visible(label) else ""


class DuplicateLabelError(ValueError):
    """A key name is already taken (names are what program files refer to)."""

    def __init__(self, label: str) -> None:
        super().__init__(f"Es gibt schon eine Taste „{label}“ – Namen von Tasten müssen eindeutig sein "
                         "(Groß-/Kleinschreibung zählt nicht).")


def label_key(label) -> str:
    """A name as it is compared: spaces collapsed, any case."""
    return " ".join(str(label).split()).casefold()


def _clean_camera_label(label) -> str:
    """clean_label, and "CAM1" with no name after it counts as empty (the
    camera section would show the key without a name)."""
    label = clean_label(label)
    return label if _visible(_CAMERA_PREFIX.sub("", label)) else ""


def _stored_label(value) -> bool:
    """A label read from the file: text, not too long, a visible name."""
    return isinstance(value, str) and len(value) <= MAX_LABEL_LENGTH and bool(_clean_camera_label(value))
# Bump when catalog actions change; stored native keys then get the new action.
# v3 added the keys below, v4 made the Overall macros switch the light on,
# v5 added state-aware Beamer hide/unhide actions, v6 adds direct projector
# power and freeze commands, v7 removes the camera keys from Steuerung and v8
# the light and mixer keys. v9 runs the Overall keys as Companion does (zone
# pattern, only the off-air camera moves, then the cut) and adds the missing
# Companion keys (Overall Ende, OBS scenes, Bibel). v10 drops the duplicate
# OBS keys (BUTTON_ALIASES) and adds the transition time keys. v11: the
# Bibel keys put the other camera in the OBS preview, as in Companion. v12
# removes the Overall keys (_remove_overall_keys). v13: the Bibel keys switch
# "@bibel", our own Bible overlay (BibleShow until a translation is installed,
# app/bible/service.py). v14: the two Bibel keys become one, "Bibeltext
# live", in the scene on air.
# v15: "Bibel ein/aus", "Bibel ◀ / ▶"; the old Bible keys merge into
# "Bibel ein/aus" (_V15_ALIASES).
# v16 adds "Programm weiter" and "Programm zurück" (category Programm): the
# program's Weiter and Zurück (POST /program/next, /program/back).
_NATIVE_CATALOG_VERSION = 16
_NATIVE_CATALOG_V3_IDS = {
    "native-artnet-start-up", "native-artnet-start-down",
    "native-artnet-steps-up", "native-artnet-steps-down",
    "native-artnet-fade-faster", "native-artnet-fade-slower",
    "native-obs-cam1-toggle", "native-obs-cam2-toggle", "native-obs-pc2-toggle",
}
_NATIVE_CATALOG_V5_IDS = {"beamer-unhide"}
_NATIVE_CATALOG_V6_IDS = {"beamer-power-off", "beamer-power-on"}
_NATIVE_CATALOG_V9_IDS = {
    "native-obs-cam1-cam2-small", "native-obs-cam2-cam1-small", "native-obs-droidcam-live",
    "native-obs-cam1-presentation", "native-obs-cam2-presentation", "native-obs-picture",
}
_NATIVE_CATALOG_V15_IDS = {BIBLE_TOGGLE_ID, BIBLE_PREV_ID, BIBLE_NEXT_ID}
_NATIVE_CATALOG_V10_IDS = {"native-obs-transition-slower", "native-obs-transition-faster"}
PROGRAM_NEXT_ID, PROGRAM_BACK_ID = "native-program-next", "native-program-back"
_NATIVE_CATALOG_V16_IDS = {PROGRAM_NEXT_ID, PROGRAM_BACK_ID}

DEFAULT_CATEGORIES = [
    {"id": "beamer", "name": "Beamer", "visible": True},
    {"id": "obs", "name": "OBS", "visible": True},
    {"id": "program", "name": "Programm", "visible": True},
]


def _updated_action(current: dict, seed_button: dict) -> dict:
    """The catalog's new action for a stored key."""
    return deepcopy(seed_button["native_action"])


def _remove_camera_keys(buttons: List[dict], categories: List[dict], camera_labels: dict):
    """v7: the catalog's camera keys leave Steuerung, wherever the user moved
    them; a renamed one keeps its label for the camera section. The Kameras
    category goes too, unless the user put keys of their own in it."""
    for button in buttons:
        if button.get("id") not in CAMERA_BUTTON_IDS:
            continue
        label = button.get("label")
        if isinstance(label, str) and label.strip() and label != COMPANION_BUTTONS_BY_ID[button["id"]]["label"]:
            camera_labels.setdefault(button["id"], label)
    buttons = [button for button in buttons if button.get("id") not in CAMERA_BUTTON_IDS]
    if not any(button.get("category_id") == "cameras" for button in buttons):
        categories = [category for category in categories if category.get("id") != "cameras"]
    return buttons, categories


def _remove_light_mixer_keys(buttons: List[dict], categories: List[dict]):
    """v8: the catalog's light and mixer keys leave Steuerung, wherever the
    user moved them. The Licht and Mixer categories go too, unless the user
    put keys of their own in them."""
    buttons = [button for button in buttons if button.get("id") not in CATALOG_ONLY_IDS]
    used = {button.get("category_id") for button in buttons}
    categories = [c for c in categories if c.get("id") not in ("light", "mixer") or c.get("id") in used]
    return buttons, categories


def _runs_overall(button: dict) -> bool:
    """An Overall key, or an own key that ran one."""
    action = button.get("native_action")
    return (is_overall_id(button.get("id"))
            or (isinstance(action, dict) and action.get("type") == "group-macro")
            or (button.get("kind") == "companion" and is_overall_id(button.get("target_button_id"))))


def _remove_overall_keys(buttons: List[dict], categories: List[dict]):
    """v12: the Overall keys leave Steuerung, wherever the user moved them,
    and so do the own keys that ran one (logged: a program row that ran such
    a key drops that step, see remove_overall_references). The Overall
    category goes too, unless the user put other keys of their own in it.
    Returns (buttons, categories, IDs of the own keys removed)."""
    removed_own = []
    kept = []
    for button in buttons:
        if not _runs_overall(button):
            kept.append(button)
            continue
        if is_overall_id(button.get("id")):
            log.info("Overall key %s (%s) removed", button.get("id"), button.get("label"))
        else:
            removed_own.append(button.get("id"))
            log.warning("Key „%s“ (%s) ran the Overall key %s, which is gone; key removed",
                        button.get("label"), button.get("id"), button.get("target_button_id"))
    used = {button.get("category_id") for button in kept}
    categories = [c for c in categories if c.get("id") != OVERALL_CATEGORY_ID or c.get("id") in used]
    return kept, categories, removed_own


def resolve_alias(button_id: str) -> str:
    """The catalog key an old duplicate ID stands for (see BUTTON_ALIASES)."""
    return BUTTON_ALIASES.get(button_id, button_id)


def _merge_duplicate_obs_keys(buttons: List[dict], aliases: dict = _V10_ALIASES) -> List[dict]:
    """v10 (v15 with _V15_ALIASES): each old duplicate OBS key leaves
    Steuerung, unless the user made it their own:
    - its native key is gone (the user deleted it, or it is new): the first
      old key becomes the native key in its place, keeping its category and
      the label the user gave it (an unchanged one takes the catalog's);
    - the user renamed it or moved it to another category: it stays where it
      is, with its label, as an own key that runs the native key;
    - otherwise it is dropped (the native key is there).
    Own keys that point at an old key point at the native one."""
    present = {button.get("id") for button in buttons}
    merged = []
    for button in buttons:
        target = aliases.get(button.get("id"))
        if target is None:
            if button.get("kind") == "companion" and button.get("target_button_id") in aliases:
                button["target_button_id"] = aliases[button["target_button_id"]]
            merged.append(button)
        elif target not in present:
            present.add(target)
            label = button.get("label")
            if label == _OLD_DUPLICATE_LABELS[button["id"]]:
                label = COMPANION_BUTTONS_BY_ID[target]["label"]
            merged.append({**button, "id": target, "kind": "native", "label": label,
                           "native_action": deepcopy(COMPANION_BUTTONS_BY_ID[target]["native_action"])})
        elif (button.get("label") != _OLD_DUPLICATE_LABELS[button["id"]]
              or button.get("category_id") != "obs"):
            merged.append({"id": f"user-{uuid.uuid4().hex[:12]}", "label": button.get("label"),
                           "category_id": button.get("category_id"),
                           "kind": "companion", "target_button_id": target})
    return merged


class CompanionButtonStore:
    def __init__(self, path: Path, seed: List[dict]) -> None:
        self._path = path
        self._lock = asyncio.Lock()
        self._categories = deepcopy(DEFAULT_CATEGORIES)
        self._buttons = deepcopy([button for button in seed if button["id"] not in NOT_IN_STEUERUNG_IDS])
        # Labels of the camera keys as they were stored in Steuerung before v7
        # (only those that differ from the catalog); the camera section uses them.
        self._camera_labels: dict = {}
        # Presets saved in the camera section at a number without a catalog
        # key: their ID (native-cam1-preset-9) -> label ("CAM1 Kanzel").
        self._saved_presets: dict = {}
        self._catalog_version = _NATIVE_CATALOG_VERSION
        # Own keys the v12 migration removed because they ran an Overall key
        # (program rows that run them drop that step, app/row_files.py).
        self.removed_overall_keys: List[str] = []
        self._load()
        duplicates = self._duplicate_labels()
        if duplicates:  # kept working (rows refer by ID), but a program file cannot name them
            log.warning("Key names that are not unique (program files refer to keys by name): %s",
                        "; ".join(f"{name} ×{count}" for name, count in duplicates))

    def _named_labels(self) -> dict:
        """id -> label of the keys somebody named: user keys and saved camera presets. Their
        names must be unique, since a program file refers to them by name (the catalog's
        keys have readable IDs; a user key may carry the name of a catalog key, e.g. a
        shortcut to a macro)."""
        labels = {button["id"]: button["label"] for button in self._buttons if button["id"].startswith("user-")}
        labels.update({button["id"]: button["label"] for button in self._camera_buttons() if button.get("saved")})
        return labels

    def _duplicate_labels(self) -> List[tuple]:
        """[(name, how many keys have it)] for the names more than one named key has."""
        groups: dict = {}
        for label in self._named_labels().values():
            groups.setdefault(label_key(label), []).append(label)
        return [(found[0], len(found)) for found in groups.values() if len(found) > 1]

    async def duplicate_labels(self) -> List[tuple]:
        async with self._lock:
            return self._duplicate_labels()

    def _check_unique(self, label: str, own_id: Optional[str] = None) -> None:
        """DuplicateLabelError when another named key has the name. A key that keeps its
        name passes: an existing duplicate must not block other edits (category, ...)."""
        named = self._named_labels()
        if own_id in named and label_key(named[own_id]) == label_key(label):
            return
        for button_id, other in named.items():
            if button_id != own_id and label_key(other) == label_key(label):
                raise DuplicateLabelError(label)

    async def check_preset_label(self, camera: str, preset: int, label: str) -> None:
        """Before anything goes to the camera: ValueError (DuplicateLabelError) when the
        name of this preset would not be accepted by save_camera_preset. A catalog preset
        keeps its readable ID and is not checked."""
        if camera not in PRESET_CAMERAS or not valid_camera_preset(preset):
            raise ValueError("unknown camera or preset number")
        label = _clean_camera_label(label)
        if not label:
            raise ValueError("a preset needs a name")
        if CATALOG_PRESET_IDS.get((camera, preset)) is None:
            async with self._lock:
                self._check_unique(label, saved_preset_id(camera, preset))

    def _load(self) -> None:
        data = read_json(self._path, dict, default=None)
        if data is None:
            # Missing or unreadable (then kept as .corrupt): start from the catalog.
            self._persist()
            return
        migrated = False
        try:
            categories = data["categories"]
            buttons = data["buttons"]
            if not isinstance(categories, list) or not isinstance(buttons, list):
                raise ValueError("invalid Companion button data")
            self._catalog_version = int(data.get("native_catalog_version", 0))
            camera_labels = data.get("camera_labels", {})
            if not isinstance(camera_labels, dict):
                raise ValueError("invalid camera labels")
            saved_presets = data.get("saved_camera_presets", {})
            if not isinstance(saved_presets, dict):
                # Only this field is dropped; keys and categories stay.
                log.error("Invalid saved camera presets in %s, dropped: %r", self._path, saved_presets)
                saved_presets = {}
            if self._catalog_version < 2:
                category_ids = {item["id"] for item in categories}
                categories.extend(item for item in deepcopy(DEFAULT_CATEGORIES) if item["id"] not in category_ids)
                button_map = {item["id"]: item for item in buttons}
                for seed_button in self._buttons:
                    current = button_map.get(seed_button["id"])
                    if current is None and seed_button["id"].startswith("native-"):
                        buttons.append(deepcopy(seed_button))
                    elif current is not None and seed_button.get("kind") == "native":
                        current["kind"] = "native"
                        current["native_action"] = _updated_action(current, seed_button)
                        current["category_id"] = seed_button["category_id"]
                self._catalog_version = 2
                migrated = True
            if self._catalog_version < _NATIVE_CATALOG_VERSION:
                categories_ids = {item["id"] for item in categories}
                categories.extend(item for item in deepcopy(DEFAULT_CATEGORIES) if item["id"] not in categories_ids)
                button_map = {item["id"]: item for item in buttons}
                # Keys added in v3 are added once; one the user deleted later
                # must not come back with a newer catalog version.
                add_v3 = self._catalog_version < 3
                add_v5 = self._catalog_version < 5
                add_v6 = self._catalog_version < 6
                add_v9 = self._catalog_version < 9
                add_v10 = self._catalog_version < 10
                add_v15 = self._catalog_version < 15
                add_v16 = self._catalog_version < 16
                old_bible_key = any(item.get("id") in _V15_ALIASES for item in buttons)
                for seed_button in self._buttons:
                    current = button_map.get(seed_button["id"])
                    add_button = (
                        (add_v3 and seed_button["id"] in _NATIVE_CATALOG_V3_IDS)
                        or (add_v5 and seed_button["id"] in _NATIVE_CATALOG_V5_IDS)
                        or (add_v6 and seed_button["id"] in _NATIVE_CATALOG_V6_IDS)
                        or (add_v9 and seed_button["id"] in _NATIVE_CATALOG_V9_IDS)
                        or (add_v10 and seed_button["id"] in _NATIVE_CATALOG_V10_IDS)
                        or (add_v15 and seed_button["id"] in _NATIVE_CATALOG_V15_IDS
                            # an old Bible key becomes "Bibel ein/aus" in its place (merge below)
                            and not (seed_button["id"] == BIBLE_TOGGLE_ID and old_bible_key))
                        or (add_v16 and seed_button["id"] in _NATIVE_CATALOG_V16_IDS)
                    )
                    if current is None and add_button:
                        current = deepcopy(seed_button)
                        buttons.append(current)
                        button_map[seed_button["id"]] = current
                    elif current is not None and seed_button.get("kind") == "native":
                        current["kind"] = "native"
                        current["native_action"] = _updated_action(current, seed_button)
                if self._catalog_version < 7:
                    buttons, categories = _remove_camera_keys(buttons, categories, camera_labels)
                if self._catalog_version < 8:
                    buttons, categories = _remove_light_mixer_keys(buttons, categories)
                if self._catalog_version < 10:
                    buttons = _merge_duplicate_obs_keys(buttons)
                if self._catalog_version < 12:
                    buttons, categories, self.removed_overall_keys = _remove_overall_keys(buttons, categories)
                if self._catalog_version < 15:   # v14's merge too: straight to "Bibel ein/aus"
                    buttons = _merge_duplicate_obs_keys(buttons, _V15_ALIASES)
                self._catalog_version = _NATIVE_CATALOG_VERSION
                migrated = True
            category_ids = {item["id"] for item in categories}
            if any(item.get("category_id") not in category_ids for item in buttons):
                raise ValueError("button references missing category")
            self._categories = categories
            self._buttons = buttons
            self._camera_labels = {
                key: value for key, value in camera_labels.items()
                if key in CAMERA_BUTTON_IDS and _stored_label(value)
            }
            self._saved_presets = {
                key: value for key, value in saved_presets.items()
                if _saved_preset_key(key) and _stored_label(value)
            }
            if migrated:
                self._persist()
        except (ValueError, TypeError, KeyError) as exc:
            backup = backup_corrupt(self._path)
            log.error("Invalid %s (%s); kept it as %s and restored the catalog", self._path, exc, backup)
            self._categories = deepcopy(DEFAULT_CATEGORIES)
            self._buttons = deepcopy([b for b in COMPANION_BUTTONS if b["id"] not in NOT_IN_STEUERUNG_IDS])
            self._camera_labels = {}
            self._saved_presets = {}
            self._persist()

    def _persist(self) -> None:
        write_json_atomic(self._path, {
            "categories": self._categories,
            "buttons": self._buttons,
            "native_catalog_version": self._catalog_version,
            "camera_labels": self._camera_labels,
            "saved_camera_presets": self._saved_presets,
        })

    async def _save(self) -> None:
        """_persist, off the event loop (the caller holds the lock)."""
        await write_json_async(self._path, {
            "categories": self._categories,
            "buttons": self._buttons,
            "native_catalog_version": self._catalog_version,
            "camera_labels": self._camera_labels,
            "saved_camera_presets": self._saved_presets,
        })

    async def snapshot(self) -> dict:
        """The keys, their categories and the camera keys (camera_buttons), at one moment."""
        async with self._lock:
            return {"categories": deepcopy(self._categories), "buttons": deepcopy(self._buttons),
                    "camera_buttons": self._camera_buttons()}

    async def camera_buttons(self) -> List[dict]:
        """The catalog's camera keys, with the labels they had in Steuerung,
        then the presets saved in the camera section."""
        async with self._lock:
            return self._camera_buttons()

    def _camera_buttons(self) -> List[dict]:
        buttons = deepcopy(CAMERA_BUTTONS)
        for button in buttons:
            button["default_label"] = button["label"]
            button["label"] = self._camera_labels.get(button["id"], button["label"])
        for button_id, label in self._saved_presets.items():
            camera, preset = _saved_preset_key(button_id)
            buttons.append({
                "id": button_id, "label": label, "default_label": label, "kind": "native",
                "category_id": "cameras", "saved": True,
                "native_action": {"type": "visca-preset", "camera": camera, "preset": preset},
            })
        return buttons

    async def camera_preset(self, camera: str, preset: int) -> Optional[dict]:
        """The key of a camera's preset number (catalog or saved), or None."""
        button_id = CATALOG_PRESET_IDS.get((camera, preset), saved_preset_id(camera, preset))
        async with self._lock:
            return next((b for b in self._camera_buttons() if b["id"] == button_id), None)

    async def save_camera_preset(self, camera: str, preset: int, label: str) -> dict:
        """Name a preset number (after the camera stored its position there):
        the catalog key's label, or a saved preset. ValueError: bad input."""
        if camera not in PRESET_CAMERAS or not valid_camera_preset(preset):
            raise ValueError("unknown camera or preset number")
        label = _clean_camera_label(label)
        if not label:
            raise ValueError("a preset needs a name")
        async with self._lock:
            button_id = CATALOG_PRESET_IDS.get((camera, preset))
            if button_id is None:  # a saved preset is a named key (a catalog preset keeps its readable ID)
                self._check_unique(label, saved_preset_id(camera, preset))
            if button_id is not None:
                if label != COMPANION_BUTTONS_BY_ID[button_id]["label"]:
                    self._camera_labels[button_id] = label
                else:
                    self._camera_labels.pop(button_id, None)
            else:
                button_id = saved_preset_id(camera, preset)
                self._saved_presets[button_id] = label
            await self._save()
            return next(b for b in self._camera_buttons() if b["id"] == button_id)

    async def set_camera_label(self, button_id: str, label) -> dict:
        """Rename a camera key (camera section, program rows); an empty label
        goes back to the catalog's (a saved preset needs a name). KeyError:
        not a camera key."""
        saved = _saved_preset_key(button_id) is not None
        if button_id not in CAMERA_BUTTON_IDS and not (saved and button_id in self._saved_presets):
            raise KeyError(button_id)
        label = _clean_camera_label(label)
        async with self._lock:
            if label and saved:
                self._check_unique(label, button_id)
            if saved:
                if button_id not in self._saved_presets:
                    raise KeyError(button_id)
                if not label:
                    raise ValueError("a saved preset needs a name")
                self._saved_presets[button_id] = label
            elif label and label != COMPANION_BUTTONS_BY_ID[button_id]["label"]:
                self._camera_labels[button_id] = label
            else:
                self._camera_labels.pop(button_id, None)
            await self._save()
            return next(b for b in self._camera_buttons() if b["id"] == button_id)

    async def get_button(self, button_id: str):
        async with self._lock:
            button = next((item for item in self._buttons if item["id"] == button_id), None)
            return deepcopy(button)

    async def create_category(self, name: str) -> dict:
        name = (name or "").strip()
        if not name or len(name) > 40:
            raise ValueError("category name must be 1 to 40 characters")
        async with self._lock:
            if any(item["name"].casefold() == name.casefold() for item in self._categories):
                raise ValueError("category already exists")
            category = {"id": f"category-{uuid.uuid4().hex[:10]}", "name": name, "visible": True}
            self._categories.append(category)
            await self._save()
            return deepcopy(category)

    async def set_category_visible(self, category_id: str, visible: bool) -> dict:
        async with self._lock:
            category = next((item for item in self._categories if item["id"] == category_id), None)
            if category is None:
                raise KeyError(category_id)
            category["visible"] = visible
            await self._save()
            return deepcopy(category)

    async def rename_category(self, category_id: str, name) -> dict:
        name = (name or "").strip() if isinstance(name, str) else ""
        if not name or len(name) > 40:
            raise ValueError("category name must be 1 to 40 characters")
        async with self._lock:
            category = next((item for item in self._categories if item["id"] == category_id), None)
            if category is None:
                raise KeyError(category_id)
            if any(item is not category and item["name"].casefold() == name.casefold() for item in self._categories):
                raise ValueError("category already exists")
            category["name"] = name
            await self._save()
            return deepcopy(category)

    async def create_button(self, label: str, category_id: str, action: dict) -> dict:
        label = (label or "").strip()
        if not label or len(label) > 40:
            raise ValueError("button label must be 1 to 40 characters")
        async with self._lock:
            if not any(item["id"] == category_id for item in self._categories):
                raise KeyError(category_id)
            self._check_unique(label)
            button = {"id": f"user-{uuid.uuid4().hex[:12]}", "label": label, "category_id": category_id, **action}
            self._buttons.append(button)
            await self._save()
            return deepcopy(button)

    async def update_button(self, button_id: str, label: str, category_id: str) -> dict:
        label = (label or "").strip()
        if not label or len(label) > 40:
            raise ValueError("button label must be 1 to 40 characters")
        async with self._lock:
            button = next((item for item in self._buttons if item["id"] == button_id), None)
            if button is None:
                raise KeyError(button_id)
            if not any(item["id"] == category_id for item in self._categories):
                raise KeyError(category_id)
            self._check_unique(label, button_id)
            button["label"] = label
            button["category_id"] = category_id
            await self._save()
            return deepcopy(button)

    async def rename_group(self, old: str, new: str) -> int:
        """Point the group keys at a renamed mute group."""
        async with self._lock:
            changed = 0
            for button in self._buttons:
                if button.get("kind") == "group" and button.get("group") == old:
                    button["group"] = new
                    changed += 1
            if changed:
                await self._save()
            return changed

    async def delete_button(self, button_id: str) -> None:
        async with self._lock:
            before = len(self._buttons)
            self._buttons = [item for item in self._buttons if item["id"] != button_id]
            if len(self._buttons) == before:
                raise KeyError(button_id)
            await self._save()


# The overlay sources the Bibel key switches, for its live state in GET
# /obs/status: (scene, source) pairs; "@live" is the scene on air and
# "@bibel" is resolved when OBS is asked (app/obs_status.py).
OVERLAY_SOURCES = sorted({
    (button["native_action"]["scene"], button["native_action"]["source"])
    for button in COMPANION_BUTTONS if button.get("native_action", {}).get("type") == "obs-overlay-toggle"
})
