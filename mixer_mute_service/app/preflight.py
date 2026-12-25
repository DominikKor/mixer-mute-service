"""Startklar-Check: everything before a church service, in one list.

GET /preflight  {status, summary, checked_at, duration_ms, areas: [{id, title,
                section, status, items: [{id, status, title, detail, hint,
                section, row}]}]}

status: "ok" (green), "warn" (amber), "bad" (red) or "unchecked" (grey:
"nicht geprüft" by design, with the reason in "detail": what can only be
checked by acting). A check that FAILED (time limit, error, no answer) is
never grey but amber with "failed": true, and its area has "answered":
false: "Alles startklar" needs every area answered and nothing amber or
red ("complete" in the answer). "section" is the page
section a tap on the item opens (data-section in index.html), "row" a
program row to scroll to.

STRICTLY READ-ONLY. The check never changes anything: no mixer command, no
OBS scene switch, no light or beamer change, nothing started on a display
PC. It only reads what the service already knows (the mixer state of the
current connection, the program, songs, Bible, keys, Action Buttons) and
asks the devices what they already answer to without acting:

- OBS: Get* requests only (GetSceneList, GetInputList, GetSceneItemList, ...;
  any other request type is refused here before it could be sent);
- display agents: POST /info (version, features, mpv, yt-dlp) without audio
  sources, so the agent's copy list stays as it is;
- room light: the Shellys' Switch.GetStatus (the shared CircuitCache);
- stage light: the Art-Net node's ArtPoll (it reports, nothing is set);
- cameras: a TCP connect to the VISCA port, closed at once, nothing sent.

What can only be checked by acting is "nicht geprüft": the beamer (its
control page only takes commands), files on the display PCs (the agent
cannot tell whether a file is there without opening it), camera presets
(a camera cannot list them; only the names given in the camera section are
known), web and YouTube links, the Bible web API.

Every area runs at the same time with its own time limit, so one dead
device never stalls the others; the whole check takes at most about
TOTAL_SECONDS.
"""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import datetime
from typing import Awaitable, Callable, Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Request

from . import display_agent, pools
from .agent_features import needed as feature_needed
from .buses import main_output_channels
from .camera_program import CAMERA_LABELS, CAMERAS, LIVE_BUTTON_IDS
from .companion_buttons import COMPANION_BUTTONS
from .file_actions import is_file_action, parse_file_action
from .monitors import VIDEO_EXTENSIONS
from .profile_kind import detect_kind, is_clock, is_web_url
from .responses import fail
from .row_files import KEY_PREFIX, PSEUDO_STEPS, STEP_SONG, is_via, parse_via
from .youtube import is_youtube_url

router = APIRouter()
log = logging.getLogger("mixer.preflight")

OK, WARN, BAD, UNCHECKED = "ok", "warn", "bad", "unchecked"
_RANK = {OK: 0, UNCHECKED: 1, WARN: 2, BAD: 3}
# One area may take this long; the slowest device question inside is shorter
# (agent /info 2 s, OBS 3 s, Shelly ~2.5 s, ArtPoll 1.5 s, VISCA connect 1.5 s).
AREA_SECONDS = 4.5
TOTAL_SECONDS = 5.0
# A result serves presses within this time again (and a run in flight is shared).
CACHE_SECONDS = 2.0
# A start time this far from the next row is probably a typo.
ROW_GAP_HOURS = 3
PROGRAM_SPAN_HOURS = 8

# The service's English reasons (app/safety.py, app/controller.py), German
# for the list. The page translates the same reasons in js/mixer-lock.js.
_REASONS_DE = {
    "service disabled (panic)": "Panic: Senden gesperrt",
    "no mixer connection": "keine Verbindung zum Pult",
    "no live mixer session": "keine Verbindung zum Pult",
    "no data from mixer (link stale)": "keine aktuellen Pult-Daten",
    "fader value predates current session": "Faderwert von vor dem Neuverbinden",
    "mute state predates current session": "Mute-Status von vor dem Neuverbinden",
    "fader value stale": "Faderwert zu alt",
    "mute state stale": "Mute-Status zu alt",
    "no fader value known": "Faderwert unbekannt",
    "invalid fader value": "Faderwert ungültig",
    "solo state unknown": "Solo-Status unbekannt",
    "mute state unknown": "Mute-Status unbekannt",
    "invalid channel": "Kanal gibt es nicht",
}


# Global block reasons the connection, dump and Panic items already report.
_SAID_ABOVE = {"service disabled (panic)", "no mixer connection", "no live mixer session",
               "no data from mixer (link stale)"}


def reason_de(reason: Optional[str]) -> str:
    text = str(reason or "")
    return _REASONS_DE.get(text, text)


def item(item_id: str, status: str, title: str, detail: str = "", hint: str = "",
         section: Optional[str] = None, row: Optional[str] = None) -> dict:
    return {"id": item_id, "status": status, "title": title, "detail": detail, "hint": hint,
            "section": section, "row": row}


def failed(item_id: str, what: str, reason: str, hint: str = "Nochmal prüfen.",
           section: Optional[str] = None) -> dict:
    """A check that could not be done (time limit, error, no answer): amber,
    never grey, so a dead check can never look like "Alles startklar"."""
    return {**item(item_id, WARN, f"{what}: konnte nicht geprüft werden", reason, hint, section), "failed": True}


def worst(statuses: Iterable[str]) -> str:
    return max(statuses, key=lambda s: _RANK[s], default=OK)


def _plural(n: int, one: str, many: str) -> str:
    return f"{n} {one if n == 1 else many}"


def summary(items: List[dict]) -> dict:
    counts = {status: sum(1 for i in items if i["status"] == status) for status in _RANK}
    incomplete = any(i.get("failed") for i in items)
    if counts[WARN] == 0 and counts[BAD] == 0:
        text = "Nicht alles geprüft" if incomplete else "Alles startklar"
    else:
        parts = []
        if counts[WARN]:
            parts.append(_plural(counts[WARN], "Warnung", "Warnungen"))
        if counts[BAD]:
            parts.append(_plural(counts[BAD], "Problem", "Probleme"))
        text = ", ".join(parts)
    return {**counts, "text": text}


def row_label(row: dict) -> str:
    title = str(row.get("title") or "").strip() or "ohne Titel"
    when = str(row.get("time") or "").strip()
    return f"{when} {title}" if when else title


def _names(rows: List[dict], limit: int = 4) -> str:
    labels = [row_label(r) for r in rows]
    more = len(labels) - limit
    return ", ".join(labels[:limit]) + (f" und {more} weitere" if more > 0 else "")


# -- what the program uses ------------------------------------------------------

def _row_steps(row: dict) -> List[str]:
    """Every step of a row, the old Playback / Übersetzung / Liedtext fields too."""
    steps = [s for s in (row.get("desktop") or []) if isinstance(s, str)]
    for field in ("playback", "translation", "lyrics"):
        value = row.get(field)
        if isinstance(value, str) and value:
            if is_via(value) or is_file_action(value):
                steps.append(value)
            elif value.startswith("desktop:"):
                steps.append(value[len("desktop:"):])
            else:
                steps.append(KEY_PREFIX + value)
    return steps


def _step_target(step: str, profiles: dict) -> Optional[Tuple[str, Optional[str], str, Optional[object]]]:
    """(profile id or None, PC, path, profile) a step shows or plays, or None
    (a key, a pseudo step, an unknown Action Button)."""
    if step in PSEUDO_STEPS or step.startswith(KEY_PREFIX):
        return None
    if is_via(step):
        try:
            profile_id, path = parse_via(step)
        except ValueError:
            return None
        profile = profiles.get(profile_id)
        return (profile_id, profile.target_ip if profile else None, path, profile)
    if is_file_action(step):
        try:
            target, path = parse_file_action(step)
        except ValueError:
            return None
        return (None, target, path, None)
    profile = profiles.get(step)
    return (step, profile.target_ip if profile else None, profile.path if profile else "", profile)


async def _button(state, button_id: str) -> Optional[dict]:
    store = getattr(state, "companion_button_store", None)
    if store is not None:
        found = await store.get_button(button_id)
        if found is not None:
            return found
        if hasattr(store, "camera_buttons"):
            for button in await store.camera_buttons():
                if button.get("id") == button_id:
                    return button
        return None
    return next((b for b in COMPANION_BUTTONS if b["id"] == button_id), None)


async def used_scenes(state, rows: List[dict]) -> Dict[str, List[dict]]:
    """OBS scene -> the rows that put it on air: a camera's scene, the "Cam N
    Live" key of a camera with a preset, an OBS key among the steps."""
    used: Dict[str, List[dict]] = {}

    def add(scene, row):
        if isinstance(scene, str) and scene and not scene.startswith("@"):
            used.setdefault(scene, [])
            if row not in used[scene]:
                used[scene].append(row)

    for row in rows:
        for cam in CAMERAS:
            if row.get(f"{cam}_scene"):
                add(row[f"{cam}_scene"], row)
            elif row.get(f"{cam}_preset"):
                button = await _button(state, LIVE_BUTTON_IDS[cam])
                add(((button or {}).get("native_action") or {}).get("scene"), row)
        for step in _row_steps(row):
            if step.startswith(KEY_PREFIX):
                button = await _button(state, step[len(KEY_PREFIX):])
                action = (button or {}).get("native_action") or {}
                if action.get("type") in ("obs-live", "obs-scene"):
                    add(action.get("scene"), row)
    return used


# -- areas -----------------------------------------------------------------------

async def check_mixer(state, rows: List[dict]) -> List[dict]:
    client, controller, cfg = state.client, state.controller, state.cfg
    items: List[dict] = []
    connected = bool(client.connected)
    where = f"{cfg.mixer.ip}:{cfg.mixer.port}"
    items.append(item("mixer-connection", OK if connected else BAD,
                      "Verbunden mit dem Pult" if connected else "Keine Verbindung zum Pult",
                      detail=where,
                      hint="" if connected else "Pult eingeschaltet und im Netz? Der Dienst verbindet sich von selbst neu.",
                      section="channels"))
    # A state dump read on THIS connection (values from before a reconnect do not count).
    epoch = getattr(client, "session_epoch", None)
    last = getattr(client, "last_dump_ok_at", None)
    now = time.monotonic()
    if not connected:
        items.append(item("mixer-dump", UNCHECKED, "Zustands-Dump", "Ohne Verbindung nicht prüfbar", section="channels"))
    elif epoch is None or last is None:
        age = await state.store.last_update_age()
        if age is None:
            items.append(item("mixer-dump", BAD, "Noch keine Werte vom Pult", section="channels"))
        else:
            items.append(item("mixer-dump", OK if age < 30 else WARN, "Pult-Daten",
                              f"zuletzt vor {age:.0f} s", section="channels"))
    elif last <= epoch:
        items.append(item("mixer-dump", BAD, "Noch kein Zustands-Dump seit dem Verbinden",
                          "Bis dahin sind alle Kanäle gesperrt.", "Ein paar Sekunden warten, dann nochmal prüfen.",
                          section="channels"))
    elif client.link_stale():
        items.append(item("mixer-dump", BAD, "Pult-Daten zu alt",
                          f"letzter Zustands-Dump vor {now - last:.0f} s", section="channels"))
    else:
        items.append(item("mixer-dump", OK, "Zustands-Dump auf dieser Verbindung",
                          f"vor {now - last:.0f} s", section="channels"))
    enabled = bool(controller.enabled)
    items.append(item("mixer-panic", OK if enabled else BAD,
                      "Senden ans Pult erlaubt" if enabled else "Panic aktiv: Senden gesperrt",
                      hint="" if enabled else "„Senden ein“ oben rechts erlaubt es wieder.", section="channels"))
    reason = controller.global_block_reason()
    main = main_output_channels(cfg)
    # The overall block_reason of GET /state; connection, dump and Panic are said above already.
    # Without one, every channel is asked as the send path would (after a reconnect
    # without a dump all of them are locked: "Keine Sperre" would be wrong).
    if reason is None:
        channels = [ch for ch in cfg.all_channels() if ch not in main]
        locked = []
        for channel in channels:
            why = controller.send_block_reason(channel, await state.store.get_channel(channel))
            if why is not None:
                locked.append(f"{cfg.channel_label(channel)} (Kanal {channel}): {reason_de(why)}")
        if not locked:
            items.append(item("mixer-block", OK, "Keine Sperre", "Mute- und Fader-Befehle würden gesendet.",
                              section="channels"))
        elif len(locked) == len(channels):
            items.append(item("mixer-block", BAD, "Alle Kanäle gesperrt", "; ".join(locked[:2]) + (f" und {len(locked) - 2} weitere" if len(locked) > 2 else ""),
                              "Bis zum nächsten Zustands-Dump wird nichts gesendet.", section="channels"))
        else:
            items.append(item("mixer-block", WARN, _plural(len(locked), "Kanal gesperrt", "Kanäle gesperrt"),
                              "; ".join(locked[:4]) + (f" und {len(locked) - 4} weitere" if len(locked) > 4 else ""),
                              "Mute Gruppen mit diesen Kanälen schalten nicht.", section="channels"))
    elif reason not in _SAID_ABOVE:
        items.append(item("mixer-block", BAD, "Senden gesperrt", reason_de(reason), section="channels"))
    # Mute groups of the program: every channel known, or the row's group is blocked as a whole.
    by_group: Dict[str, List[dict]] = {}
    for row in rows:
        if row.get("group"):
            by_group.setdefault(row["group"], []).append(row)
    for group, group_rows in by_group.items():
        item_id = f"mixer-group-{group}"
        channels = await state.groups.get(group)
        if channels is None:
            items.append(item(item_id, BAD, f"Mute Gruppe „{group}“ gibt es nicht",
                              f"Verwendet von: {_names(group_rows)}", "Im Programmpunkt eine andere Gruppe wählen.",
                              section="program", row=group_rows[0]["id"]))
            continue
        if reason is not None:
            items.append(item(item_id, UNCHECKED, f"Mute Gruppe „{group}“",
                              "Erst prüfbar, wenn das Pult verbunden ist und Senden erlaubt ist.", section="groups"))
            continue
        blocked = []
        for channel in [ch for ch in channels if ch not in main]:
            why = controller.send_block_reason(channel, await state.store.get_channel(channel))
            if why is not None:
                blocked.append(f"{cfg.channel_label(channel)} (Kanal {channel}): {reason_de(why)}")
        if blocked:
            items.append(item(item_id, BAD, f"Mute Gruppe „{group}“ gesperrt",
                              "; ".join(blocked[:4]) + (f" und {len(blocked) - 4} weitere" if len(blocked) > 4 else ""),
                              "Eine Gruppe schaltet nur ganz oder gar nicht. Am Pult den Kanal einmal bewegen "
                              "oder auf den nächsten Zustands-Dump warten.", section="groups"))
        else:
            items.append(item(item_id, OK, f"Mute Gruppe „{group}“",
                              _plural(len(channels), "Kanal bekannt", "Kanäle bekannt"), section="groups"))
    return items


async def check_program(state, rows: List[dict], now: Optional[datetime] = None) -> List[dict]:
    items: List[dict] = []
    if not rows:
        return [item("program-empty", WARN, "Kein Programm angelegt",
                     hint="Eine Vorlage anwenden oder Programmpunkte anlegen.", section="program")]
    items.append(item("program-rows", OK, _plural(len(rows), "Programmpunkt", "Programmpunkte"), section="program"))

    # Songs.
    song_rows = [r for r in rows if r.get("song")]
    songs = getattr(state, "songs", None)
    if song_rows:
        if songs is None:
            items.append(item("program-songs", BAD, "Liedanzeige nicht verfügbar",
                              f"Lieder in: {_names(song_rows)}", section="songs"))
        elif not songs.songs and songs.loaded_at is None:
            items.append(failed("program-songs", "Lieder", "Die Liedbibliothek ist noch nicht geladen.",
                                "Unter Lieder „Neu laden“.", section="songs"))
        else:
            missing = [r for r in song_rows if r["song"] not in songs.songs]
            for row in missing:
                items.append(item(f"program-song-{row['id']}", BAD, f"Lied nicht in der Bibliothek: {row_label(row)}",
                                  str(row["song"]), "Bibliothek neu laden oder im Programmpunkt ein anderes Lied wählen.",
                                  section="program", row=row["id"]))
            if not missing:
                items.append(item("program-songs", OK, "Alle Lieder in der Bibliothek",
                                  _plural(len(song_rows), "Lied", "Lieder"), section="songs"))

    # Bible passages in the translation in use.
    bible_rows = [r for r in rows if r.get("bible")]
    bible = getattr(state, "bible", None)
    if bible_rows:
        if bible is None:
            items.append(item("program-bible", BAD, "Bibelanzeige nicht verfügbar",
                              f"Bibelstellen in: {_names(bible_rows)}", section="bible"))
        else:
            from .bible import BibleError, parse as parse_references
            translation = await asyncio.to_thread(bible.translation)
            if translation is None:
                from .bible import online
                if online.configured():
                    items.append(item("program-bible", UNCHECKED, "Bibelstellen",
                                      "Nur die Online-Bibel ist eingerichtet; sie wird hier nicht abgefragt.", section="bible"))
                else:
                    items.append(item("program-bible", BAD, "Keine Bibelübersetzung installiert",
                                      hint="Bibel → Übersetzung importieren.", section="bible"))
            else:
                bad_rows = 0
                for row in bible_rows:
                    try:
                        for reference in parse_references(row["bible"]):
                            translation.resolve(reference)
                    except BibleError as exc:
                        bad_rows += 1
                        items.append(item(f"program-bible-{row['id']}", BAD, f"Bibelstelle: {row_label(row)}",
                                          f"„{row['bible']}“: {exc}", section="program", row=row["id"]))
                if not bad_rows:
                    name = translation.abbreviation or translation.name
                    items.append(item("program-bible", OK, f"Alle Bibelstellen gefunden ({name})",
                                      _plural(len(bible_rows), "Programmpunkt", "Programmpunkte"), section="bible"))

    # Action Buttons, Steuerung keys and light scenes the rows use.
    profiles = state.cfg.desktop_display.profiles
    lights = getattr(state, "light_scenes", None)
    missing_refs = 0
    for row in rows:
        problems = []
        for step in _row_steps(row):
            if step in PSEUDO_STEPS:
                continue
            if step.startswith(KEY_PREFIX):
                if await _button(state, step[len(KEY_PREFIX):]) is None:
                    problems.append(f"Taste „{step[len(KEY_PREFIX):]}“ gibt es nicht mehr")
                continue
            target = _step_target(step, profiles)
            if target is not None and target[0] is not None and target[3] is None:
                problems.append(f"Action Button „{target[0]}“ gibt es nicht mehr")
        if row.get("light") and lights is not None and await lights.get(row["light"]) is None:
            problems.append("Licht-Preset gibt es nicht mehr")
        if problems:
            missing_refs += 1
            items.append(item(f"program-refs-{row['id']}", BAD, f"Fehlt: {row_label(row)}", "; ".join(problems),
                              "Den Programmpunkt bearbeiten.", section="program", row=row["id"]))
    if not missing_refs:
        items.append(item("program-refs", OK, "Alle Action Buttons, Tasten und Licht-Presets vorhanden",
                          section="program"))

    items.extend(_time_items(state, rows, now))

    no_group = [r for r in rows if not r.get("group")]
    if no_group:
        items.append(item("program-no-group", WARN, _plural(len(no_group), "Programmpunkt ohne Mute Gruppe",
                                                           "Programmpunkte ohne Mute Gruppe"),
                          f"{_names(no_group, 6)}. Dort bleiben die Mutes, wie sie sind.",
                          "Nur zur Info – gewollt etwa bei einem Kamerawechsel.", section="program", row=no_group[0]["id"]))
    return items


def _time_items(state, rows: List[dict], now: Optional[datetime]) -> List[dict]:
    items = []
    now = now or datetime.now().astimezone()
    minutes = []
    for row in rows:
        try:
            hh, mm = str(row["time"]).split(":")
            minutes.append((int(hh) * 60 + int(mm), row))
        except (KeyError, ValueError):
            items.append(item(f"program-time-{row.get('id')}", BAD, f"Startzeit ungültig: {row_label(row)}",
                              section="program", row=row.get("id")))
    minutes.sort(key=lambda pair: pair[0])
    # Around the clock: the largest gap (also over midnight) is the time
    # between two services; the program runs from the row after it.
    if minutes:
        gaps = [((minutes[(i + 1) % len(minutes)][0] - m) % 1440 or (1440 if len(minutes) == 1 else 0), i)
                for i, (m, _row) in enumerate(minutes)]
        start = (max(gaps)[1] + 1) % len(minutes)
        minutes = minutes[start:] + minutes[:start]
    problems = []
    for (a, row_a), (b, row_b) in zip(minutes, minutes[1:]):
        gap = (b - a) % 1440
        if gap > ROW_GAP_HOURS * 60:
            problems.append((row_b, f"{gap // 60} h {gap % 60:02d} min nach „{row_label(row_a)}“"))
    if len(minutes) > 1 and (minutes[-1][0] - minutes[0][0]) % 1440 > PROGRAM_SPAN_HOURS * 60:
        problems.append((minutes[-1][1], f"das Programm umfasst über {PROGRAM_SPAN_HOURS} Stunden"))
    for row, why in problems:
        items.append(item(f"program-time-{row['id']}", WARN, f"Startzeit prüfen: {row_label(row)}", why,
                          section="program", row=row["id"]))
    today = now.date().isoformat()
    started = [r for r in rows if isinstance(r.get("last_played_at"), str) and r["last_played_at"].startswith(today)]
    if started:
        items.append(item("program-started", WARN, "Der Ablauf von heute läuft schon",
                          f"{_plural(len(started), 'Punkt ist', 'Punkte sind')} heute schon gestartet worden.",
                          "Vor dem Gottesdienst ⋮ → „Ablauf zurücksetzen…“ (Probe vergessen).", section="program"))
    if not problems and not started and minutes:
        first, last = minutes[0][1]["time"], minutes[-1][1]["time"]
        items.append(item("program-times", OK, "Startzeiten plausibel", f"{first} bis {last}", section="program"))
    return items


def _guarded_obs(request_type: str, data: Optional[dict] = None):
    """One OBS request, read-only: only Get* requests ever leave."""
    if not isinstance(request_type, str) or not request_type.startswith("Get"):
        raise RuntimeError(f"Startklar-Check is read-only: {request_type} refused")
    from .api import bible as bible_api   # through the module: tests and tools/run_local_test.py swap OBS
    return bible_api._obs(request_type, data)


def obs_items_blocking(scenes: Dict[str, List[dict]], bible_obs: bool, port: int,
                       obs: Callable = _guarded_obs) -> List[dict]:
    """The OBS area (blocking: runs in a thread)."""
    from .bible import obs_setup
    from .native_controls import NativeControlError

    try:
        scene_list = obs("GetSceneList", None)
    except NativeControlError as exc:
        scene_list, error = None, str(exc)
    else:
        error = "keine Antwort"
    if not isinstance(scene_list, dict):
        return [item("obs-reachable", BAD, "OBS nicht erreichbar", error,
                     "OBS auf dem Streaming-PC starten (WebSocket an).", section="companion")]
    names = [e.get("sceneName") for e in scene_list.get("scenes") or [] if isinstance(e, dict)]
    names = [n for n in names if isinstance(n, str)]
    items = [item("obs-reachable", OK, "OBS erreichbar", _plural(len(names), "Szene", "Szenen"), section="companion")]
    missing = {scene: rows for scene, rows in scenes.items() if scene not in names}
    for scene, rows in missing.items():
        items.append(item(f"obs-scene-{scene}", BAD, f"Szene „{scene}“ fehlt in OBS", f"Verwendet von: {_names(rows)}",
                          "In OBS anlegen oder im Programmpunkt eine vorhandene Szene wählen.",
                          section="program", row=rows[0]["id"]))
    if scenes and not missing:
        items.append(item("obs-scenes", OK, "Alle Szenen aus dem Programm vorhanden", ", ".join(sorted(scenes)),
                          section="companion"))
    if bible_obs:
        from .api.bible import _on_air_scenes
        try:
            plan = obs_setup.plan(obs, port, _on_air_scenes())
        except NativeControlError as exc:
            items.append(failed("obs-bible", f"Browserquelle „{obs_setup.MIXER_SOURCE}“", str(exc), section="bible"))
            return items
        open_steps = [s for s in plan["steps"] if s["do"] in ("create", "add", "enable", "settings")]
        lacking = {s.get("scene") for s in open_steps if s.get("scene")}
        used_lacking = sorted(scene for scene in scenes if scene in lacking and scene not in missing)
        if any(s["do"] == "create" for s in open_steps):
            items.append(item("obs-bible", BAD, f"Browserquelle „{obs_setup.MIXER_SOURCE}“ fehlt in OBS",
                              "Der Bibeltext erscheint nicht im Stream.", "Bibel → „OBS einrichten…“ (am Streaming-PC).",
                              section="bible"))
        elif used_lacking:
            items.append(item("obs-bible", BAD, f"„{obs_setup.MIXER_SOURCE}“ fehlt in Szenen des Programms",
                              ", ".join(used_lacking), "Bibel → „OBS einrichten…“ (am Streaming-PC).", section="bible"))
        elif open_steps:
            items.append(item("obs-bible", WARN, f"OBS einrichten: {_plural(len(open_steps), 'Schritt', 'Schritte')} offen",
                              "; ".join(s["text"] for s in open_steps[:3]), "Bibel → „OBS einrichten…“ (am Streaming-PC).",
                              section="bible"))
        else:
            items.append(item("obs-bible", OK, f"Browserquelle „{obs_setup.MIXER_SOURCE}“ eingerichtet",
                              _plural(len(plan.get("scenes") or []), "Szene", "Szenen"), section="bible"))
    return items


async def check_obs(state, rows: List[dict]) -> List[dict]:
    scenes = await used_scenes(state, rows)
    bible = getattr(state, "bible", None)
    bible_obs = bool(bible is not None and any(r.get("bible") for r in rows) and bible.overlay_mode() == "mixer"
                     and any(o.get("kind") == "obs" for o in bible.outputs()))
    return await pools.run("obs", obs_items_blocking, scenes, bible_obs, state.cfg.server.port)


async def check_cameras(state, rows: List[dict]) -> List[dict]:
    from . import native_controls

    items: List[dict] = []
    used: Dict[str, Dict[int, List[dict]]] = {cam: {} for cam in CAMERAS}
    for row in rows:
        for cam in CAMERAS:
            preset = row.get(f"{cam}_preset")
            if type(preset) is int:
                used[cam].setdefault(preset, []).append(row)
    cams = [cam for cam in CAMERAS if cam in native_controls.VISCA_CAMERAS]

    async def probe(cam):
        host, port = native_controls.VISCA_CAMERAS[cam]
        return await native_controls.visca_run(cam, "check", native_controls.visca_reachable, host, port)

    reachable = await asyncio.gather(*(probe(cam) for cam in cams))
    store = getattr(state, "companion_button_store", None)
    for cam, up in zip(cams, reachable):
        label = CAMERA_LABELS[cam]
        host = native_controls.VISCA_CAMERAS[cam][0]
        needed = bool(used[cam])
        if up:
            items.append(item(f"camera-{cam}", OK, f"{label} erreichbar", f"Steuerung {host} (nur Verbindung, nichts gesendet)",
                              section="cameras"))
        else:
            items.append(item(f"camera-{cam}", BAD if needed else WARN, f"{label} nicht erreichbar",
                              host + (f" – Presets im Programm: {_names([r for rs in used[cam].values() for r in rs])}"
                                      if needed else ""),
                              "Kamera eingeschaltet und im Netz?", section="cameras"))
        unknown = []
        for preset, preset_rows in sorted(used[cam].items()):
            known = await store.camera_preset(cam, preset) if store is not None else None
            if known is None:
                unknown.append((preset, preset_rows))
        if unknown:
            items.append(item(f"camera-{cam}-presets", WARN, f"{label}: Preset ohne Namen",
                              "; ".join(f"Preset {n} ({_names(rs, 2)})" for n, rs in unknown),
                              "Ob die Kamera es gespeichert hat, lässt sich nicht abfragen. Unter Kameras benennen, "
                              "wenn es eingerichtet ist.", section="cameras"))
        elif used[cam]:
            items.append(item(f"camera-{cam}-presets", OK, f"{label}: Presets benannt",
                              ", ".join(str(n) for n in sorted(used[cam])) + " (gespeicherte Positionen sind nicht abfragbar)",
                              section="cameras"))
    streams, relay = getattr(state, "camera_streams", None), getattr(state, "camera_relay", None)
    if streams is not None and relay is not None and await streams.public_snapshot() and not relay.ready:
        items.append(item("camera-relay", WARN, "Kamerabilder auf der Seite nicht bereit", str(relay.reason or ""),
                          section="cameras"))
    return items


def _pc_needs(state, rows: List[dict]) -> Dict[str, dict]:
    """PC -> what today's program needs from its display agent."""
    profiles = state.cfg.desktop_display.profiles
    pcs: Dict[str, dict] = {}

    def need(ip: Optional[str], why: str) -> Optional[dict]:
        if not ip:
            return None
        entry = pcs.setdefault(ip, {"why": [], "features": set(), "mpv": [], "ytdlp": [], "video": [], "files": []})
        if why not in entry["why"]:
            entry["why"].append(why)
        return entry

    for row in rows:
        for step in _row_steps(row):
            target = _step_target(step, profiles)
            if target is None or target[1] is None:
                continue
            profile_id, ip, path, profile = target
            title = profile.title if profile is not None else (profile_id or "Datei")
            entry = need(ip, f"Action Button „{title}“" if profile is not None else "Datei aus dem Programm")
            path = path or ""
            feature = feature_needed(path)
            if feature:
                entry["features"].add(feature)
            if profile is not None and len(profile.monitors) > 1 and profile.kind != "image":
                entry["features"].add("monitors")
            kind = detect_kind(path, bool(profile and profile.mission_spotlight)) or (profile.kind if profile else None)
            if is_youtube_url(path):
                entry["mpv"].append(title)
                entry["ytdlp"].append(title)
            elif kind == "audio":
                entry["mpv"].append(title)
            elif "." + path.rsplit(".", 1)[-1].lower() in VIDEO_EXTENSIONS:
                entry["video"].append(title)
            if path and not is_clock(path) and not is_web_url(path) and not is_youtube_url(path):
                if path not in entry["files"]:
                    entry["files"].append(path)
    songs = getattr(state, "songs", None)
    if songs is not None and any(r.get("song") for r in rows):
        for target in songs.settings.targets:
            entry = need(target.ip, "Liedanzeige")
            if len(target.all_monitors()) > 1:
                entry["features"].add("song_monitors")
    bible = getattr(state, "bible", None)
    if bible is not None and any(r.get("bible") for r in rows):
        for output in bible.outputs():
            entry = need(output.get("ip"), "Bibeltext") if output.get("kind") == "screen" else None
            if entry is not None:   # a screen output without a PC is said in the Bible section
                entry["features"].add("bible")
    return {ip: entry for ip, entry in pcs.items() if display_agent.allowed_target(ip)}


async def _pc_names(request: Request) -> Dict[str, str]:
    from .agent_update import agent_pcs
    try:
        return {pc["pc"]: pc["name"] for pc in await agent_pcs(request)}
    except Exception:  # noqa: BLE001 - names are nice to have
        return {}


async def check_display_pcs(request: Request, rows: List[dict]) -> List[dict]:
    from .agent_download import _version
    from .agent_features import NAMES as FEATURE_NAMES
    from .agent_update import _agent_info

    state = request.app.state
    pcs = _pc_needs(state, rows)
    if not pcs:
        return [item("pcs-none", OK, "Kein Display-PC im Programm", "Das Programm zeigt nichts auf den PCs.",
                     section="desktop")]
    if not display_agent.is_ready(state.cfg.desktop_display):
        return [item("pcs-config", BAD, "Display Service nicht eingerichtet",
                     f"Gebraucht für: {', '.join(sorted(pcs))}", section="desktop")]
    names = await _pc_names(request)
    latest = _version(request)
    infos = await asyncio.gather(*(_agent_info(request, ip, audio=False) for ip in pcs))
    items: List[dict] = []
    for (ip, need), info in zip(pcs.items(), infos):
        name = names.get(ip, ip)
        label = f"{name} ({ip})" if name != ip else ip
        why = ", ".join(need["why"][:3]) + (" …" if len(need["why"]) > 3 else "")
        if not info.get("present"):
            items.append(item(f"pc-{ip}", BAD, f"{label}: Display Service antwortet nicht", f"Gebraucht für: {why}",
                              "PC eingeschaltet und Display Service gestartet?", section="desktop"))
            continue
        if not info.get("self_update"):
            items.append(item(f"pc-{ip}", BAD, f"{label}: Display Service zu alt",
                              "Kennt keine Abfrage seiner Version.", "Einmal die .cmd-Datei unter Action Buttons laden.",
                              section="desktop"))
            continue
        version = info.get("version") or "unbekannt"
        features = set(info.get("features") or [])
        lacking = sorted(need["features"] - features)
        if lacking:
            items.append(item(f"pc-{ip}", BAD, f"{label}: Display Service zu alt ({version})",
                              "Kennt noch nicht: " + ", ".join(FEATURE_NAMES.get(f, f) for f in lacking),
                              "Oben „Update“ drücken.", section="desktop"))
        elif not info.get("current"):
            items.append(item(f"pc-{ip}", WARN, f"{label}: Display Service {version}", f"Aktuell wäre {latest}.",
                              "Oben „Update“ drücken.", section="desktop"))
        else:
            items.append(item(f"pc-{ip}", OK, f"{label}: Display Service bereit", f"Version {version} – {why}",
                              section="desktop"))
        if need["mpv"] or need["video"]:
            if "mpv" not in info:
                items.append(item(f"pc-{ip}-mpv", UNCHECKED, f"{label}: mpv",
                                  "Der Display Service sucht gerade noch (kurz nach dem Start).", section="desktop"))
            elif not info.get("mpv"):
                users = need["mpv"] or need["video"]
                items.append(item(f"pc-{ip}-mpv", BAD if need["mpv"] else WARN, f"{label}: mpv fehlt",
                                  ("Ohne mpv keine Musik: " if need["mpv"] else "Videos öffnen dann mit der Windows-App: ")
                                  + ", ".join(dict.fromkeys(users)),
                                  "Dort installieren (winget install mpv).", section="desktop"))
            else:
                items.append(item(f"pc-{ip}-mpv", OK, f"{label}: mpv vorhanden", section="desktop"))
        if need["ytdlp"]:
            own = info.get("ytdlp_own") if isinstance(info.get("ytdlp_own"), dict) else {}
            if "ytdlp" not in info:
                items.append(item(f"pc-{ip}-ytdlp", UNCHECKED, f"{label}: yt-dlp",
                                  "Der Display Service sucht gerade noch.", section="desktop"))
            elif info.get("ytdlp") or own.get("path"):
                items.append(item(f"pc-{ip}-ytdlp", OK, f"{label}: yt-dlp vorhanden", section="desktop"))
            elif "ytdlp_install" in features and own.get("enabled", True):
                items.append(item(f"pc-{ip}-ytdlp", WARN, f"{label}: yt-dlp fehlt noch",
                                  "Der Display Service lädt es selbst; bis dahin spielen keine YouTube-Links.",
                                  section="desktop"))
            else:
                items.append(item(f"pc-{ip}-ytdlp", BAD, f"{label}: yt-dlp fehlt",
                                  "Ohne yt-dlp keine YouTube-Links: " + ", ".join(dict.fromkeys(need["ytdlp"])),
                                  "Dort installieren (winget install yt-dlp.yt-dlp).", section="desktop"))
        if need["files"]:
            items.append(item(f"pc-{ip}-files", UNCHECKED, f"{label}: {_plural(len(need['files']), 'Datei', 'Dateien')}",
                              "Nicht geprüft: der Display Service kann nicht sagen, ob eine Datei da ist, ohne sie "
                              "zu öffnen.", section="desktop"))
    return items


async def check_lights(state, rows: List[dict]) -> List[dict]:
    from . import native_controls
    from .native_controls import SHELLY_HOSTS, SHELLY_LABELS

    native = getattr(state, "native_controls", None)
    if native is None:
        return [failed("lights", "Licht und Beamer", "Die Licht-Steuerung ist nicht verfügbar.", section="lights")]
    items: List[dict] = []
    cache = state.light_circuits
    try:
        circuits = await asyncio.wait_for(cache.get(native, wait=0.4), timeout=3.0)
    except asyncio.TimeoutError:
        circuits = cache.snapshot()
    names = state.names.get("light-circuit") if getattr(state, "names", None) else {}
    label = lambda k: (names or {}).get(k) or SHELLY_LABELS.get(k, k)  # noqa: E731
    dead = [label(k) for k in SHELLY_HOSTS if circuits.get(k) is None]
    on = [label(k) for k in SHELLY_HOSTS if circuits.get(k)]
    state_text = "an: " + ", ".join(on) if on else "alle aus"
    if dead:
        items.append(item("lights-room", WARN, "Raumlicht: nicht erreichbar: " + ", ".join(dead),
                          state_text, "Shelly ohne Strom oder nicht im WLAN?", section="lights"))
    else:
        items.append(item("lights-room", OK, f"Raumlicht erreichbar ({len(SHELLY_HOSTS)} Kreise)", state_text,
                          section="lights"))
    try:
        node = await pools.run("artnet-poll", native_controls.artnet_status)
    except (native_controls.NativeControlError, OSError) as exc:
        node, error = None, str(exc)
    else:
        error = "keine Antwort auf die Abfrage"
    if node is None:
        items.append(item("lights-stage", WARN, "Bühnenlicht (Art-Net) antwortet nicht", error, section="lights"))
    elif any(o.get("merging") for o in node.get("outputs") or []):
        items.append(item("lights-stage", WARN, "Bühnenlicht: ein zweiter Sender schickt Werte",
                          "Das Licht springt dann zwischen zwei Quellen.", "Altes Companion oder Lichtpult ausschalten.",
                          section="lights"))
    else:
        items.append(item("lights-stage", OK, "Bühnenlicht (Art-Net) erreichbar", str(node.get("short_name") or ""),
                          section="lights"))
    hidden = await native.get_beamer_state()
    frozen = await native.get_beamer_frozen()
    shown = {None: "unbekannt", True: "versteckt (Hide)", False: "sichtbar"}[hidden]
    still = {None: "unbekannt", True: "eingefroren", False: "live"}[frozen]
    uses = [r for r in rows if r.get("beamer") or any(s in ("@freeze", "@unfreeze") for s in r.get("desktop") or [])]
    items.append(item("beamer", UNCHECKED, f"Beamer: {shown}, {still} (laut Dienst)",
                      "Nicht geprüft: der Beamer nimmt nur Befehle an, er meldet seinen Zustand nicht."
                      + (f" Im Programm: {_names(uses, 3)}." if uses else ""), section="companion"))
    return items


async def check_service(request: Request) -> List[dict]:
    from . import updater

    state = request.app.state
    build = getattr(state, "build_id", "dev")
    installed = updater._installed_release()
    items = [item("service-version", OK, f"Mixer Service {installed or build}",
                  "" if not installed or installed == build else f"Build {build}")]
    available, why = updater._support_check()
    status = updater._read_status() or {}
    if not available:
        items.append(item("service-update", UNCHECKED, "Update-Stand", "Nur im installierten Windows-Dienst bekannt."))
    elif updater._is_active(status):
        items.append(item("service-update", WARN, "Ein Update läuft gerade", str(status.get("message") or "")))
    elif status.get("state") == "failed":
        items.append(item("service-update", WARN, "Letztes Update fehlgeschlagen", str(status.get("message") or "")))
    else:
        items.append(item("service-update", UNCHECKED, "Neueres Release",
                          "Nicht geprüft (GitHub wird hier nicht gefragt). Oben „Update“ holt das neueste."))
    for feature, error in (getattr(state, "feature_errors", None) or {}).items():
        items.append(item(f"service-feature-{feature}", WARN, f"Funktion nicht gestartet: {feature}", str(error)))
    return items


AREAS = (
    ("mixer", "Mischpult", "channels"),
    ("program", "Programm", "program"),
    ("obs", "OBS", "companion"),
    ("cameras", "Kameras", "cameras"),
    ("pcs", "Display-PCs", "desktop"),
    ("lights", "Licht und Beamer", "lights"),
    ("service", "Dienst", None),
)


async def _run_area(area_id: str, make: Callable[[], Awaitable[List[dict]]]) -> List[dict]:
    try:
        return await asyncio.wait_for(make(), timeout=AREA_SECONDS)
    except asyncio.TimeoutError:
        return [failed(f"{area_id}-timeout", "Bereich",
                       f"Keine Antwort nach {AREA_SECONDS:g} s; abgebrochen, damit der Check nicht hängt.")]
    except Exception as exc:  # noqa: BLE001 - one area must never cost the others
        log.exception("Startklar-Check: area %s failed", area_id)
        return [failed(f"{area_id}-error", "Bereich", f"Fehler bei der Prüfung: {type(exc).__name__}: {exc}")]


async def run_checks(request: Request, now: Optional[datetime] = None, only: Optional[str] = None) -> dict:
    started = time.monotonic()
    state = request.app.state
    program = getattr(state, "program_items", None)
    rows = [r for r in await program.list() if not r.get("hidden")] if program is not None else []
    makers = {
        "mixer": lambda: check_mixer(state, rows),
        "program": lambda: check_program(state, rows, now),
        "obs": lambda: check_obs(state, rows),
        "cameras": lambda: check_cameras(state, rows),
        "pcs": lambda: check_display_pcs(request, rows),
        "lights": lambda: check_lights(state, rows),
        "service": lambda: check_service(request),
    }
    chosen = [area for area in AREAS if only is None or area[0] == only]
    results = await asyncio.gather(*(_run_area(area_id, makers[area_id]) for area_id, _t, _s in chosen))
    areas = []
    for (area_id, title, section), items in zip(chosen, results):
        for entry in items:
            entry["id"] = f"{area_id}:{entry['id']}" if not entry["id"].startswith(area_id) else entry["id"]
            if entry["section"] is None:
                entry["section"] = section
        areas.append({"id": area_id, "title": title, "section": section,
                      "status": worst(i["status"] for i in items), "answered": not any(i.get("failed") for i in items),
                      "items": items})
    every = [i for a in areas for i in a["items"]]
    complete = all(a["answered"] for a in areas)
    status = worst(i["status"] for i in every if i["status"] != UNCHECKED)
    return {
        "ok": True,
        # Grey by design does not count against the result; a failed check does (it is amber).
        "status": WARN if status == OK and not complete else status,
        "complete": complete,
        "summary": summary(every),
        "checked_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "duration_ms": int((time.monotonic() - started) * 1000),
        "areas": areas,
    }


def _shared_run(request: Request, only: Optional[str]) -> "asyncio.Future":
    """One run per area at a time: presses on two devices (or a double tap)
    share the run in flight, and its answer serves again for CACHE_SECONDS,
    so the devices are asked once, not once per press."""
    state = request.app.state
    runs = getattr(state, "preflight_runs", None)
    if runs is None:
        runs = state.preflight_runs = {}
    key = only or "*"
    entry = runs.get(key)
    if entry is not None:
        task, done_at = entry["task"], entry["done_at"]
        if not task.done() or (done_at is not None and time.monotonic() - done_at < CACHE_SECONDS):
            return task
    task = asyncio.ensure_future(run_checks(request, only=only))
    entry = runs[key] = {"task": task, "done_at": None}
    task.add_done_callback(lambda _t: entry.__setitem__("done_at", time.monotonic()))
    return task


@router.get("/preflight")
async def preflight(request: Request, area: Optional[str] = None):
    """Startklar-Check: read-only, see the module docstring. ?area=<id> runs
    one area only (the page asks for every area at once and shows each as
    it comes: its progress)."""
    if area is not None and area not in {a[0] for a in AREAS}:
        return fail(f"unknown area; one of: {', '.join(a[0] for a in AREAS)}", 404)
    try:
        # Shielded: a client that gives up does not cancel the run the others wait for.
        return await asyncio.wait_for(asyncio.shield(_shared_run(request, area)), timeout=TOTAL_SECONDS + 1.0)
    except asyncio.TimeoutError:
        return fail("Startklar-Check hat zu lange gedauert", 504)
