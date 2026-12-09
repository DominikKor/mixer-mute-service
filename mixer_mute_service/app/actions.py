"""Running things by their ID: Steuerung keys, catalog keys (light, cameras,
OBS, beamer), desktop profiles and files on a PC.

Steuerung, the camera section and Programm rows all go through here, so a
key behaves the same wherever it is pressed. Every function returns
(result, status) (see app/responses.py); nothing here builds HTTP answers.

Values of a program action field:
  "<button id>"           a Steuerung key or a catalog camera key
  "desktop:<profile id>"  a desktop profile (audio profiles start playing)
  "via:<profile>|<path>"  a file shown through a Desktop key (app/row_files.py)
  "file:<ip>|<path>"      older: a file on a PC chosen in the row (app/file_actions.py)
"""

from __future__ import annotations

import logging
from copy import deepcopy
from pathlib import PureWindowsPath
from types import SimpleNamespace
from typing import Optional

from fastapi import Request

from . import agent_features, display_agent, documents, fade_mutes, media
from . import monitors as multi_monitor
from .companion_buttons import CATALOG_ONLY_IDS, COMPANION_BUTTONS_BY_ID, resolve_alias
from .display_agent import AgentError
from .file_actions import (PLAYER_FAILURE_PREFIX, is_file_action, no_file_reason, run_file_action,
                           runs_from_network_share, spotlight_search)
from .mission_spotlight import NO_FOLDER_REASON, profile_path, state_folder
from .profile_kind import is_bible
from .native_controls import NativeControlError
from .profile_stops import program_row
from .responses import Result, controller_result
from .row_files import (KEY_PREFIX, is_link, is_via, parse_via, path_kind, path_name, start_id, step_error, step_profile,
                        via_error)

log = logging.getLogger("mixer.actions")

DESKTOP_PREFIX = "desktop:"
PROGRAM_ACTION_FIELDS = ("playback", "translation", "lyrics")
# Profile fields the agent's /display endpoint does not take (it refuses
# unknown keys).
_AGENT_EXCLUDED_FIELDS = {"target_ip", "fade", "fade_seconds", "mixer_channels", "monitors", "mission_spotlight"}
AUDIO_FADE_FULL_DB = 0.0  # audio fades always go up to full player volume
# Catalog actions that cut to another OBS scene ("Bibeltext live" never cuts).
_OBS_PROGRAM_ACTIONS = {"obs-scene", "obs-live"}
# ... and every action that changes what GET /obs/status reports.
_OBS_STATUS_ACTIONS = _OBS_PROGRAM_ACTIONS | {"obs-overlay-toggle", "obs-transition-adjust"}


# -- keys ------------------------------------------------------------------


async def pressable_button(request: Request, button_id: str) -> Optional[dict]:
    """A key of Steuerung, or a catalog camera, light or mixer key: those are
    not in Steuerung any more but the camera section and program rows still
    run them by ID."""
    store = request.app.state.companion_button_store
    # An old duplicate OBS key ID (catalog v10) is its native key: it runs
    # while that key is in Steuerung (the migration put it there).
    button = await store.get_button(resolve_alias(button_id))
    if button is None and button_id.startswith("native-cam"):
        # A catalog camera key or a preset saved in the camera section.
        button = next((item for item in await store.camera_buttons() if item["id"] == button_id), None)
    if button is None and button_id in CATALOG_ONLY_IDS:
        button = deepcopy(COMPANION_BUTTONS_BY_ID[button_id])
    return button


def native_action_of(button: dict) -> Optional[dict]:
    """The catalog action a key runs, or None for channel/group keys."""
    if button["kind"] == "native":
        return button.get("native_action", {})
    if button["kind"] == "companion":
        target = COMPANION_BUTTONS_BY_ID.get(resolve_alias(button.get("target_button_id", button["id"])))
        if target is not None and target["kind"] == "native":
            return target["native_action"]
    return None


def is_program_step(button: dict) -> bool:
    """"Programm weiter" / "Programm zurück" (or an own key that runs one)."""
    action = native_action_of(button)
    return bool(action) and action.get("type") == "program-step"


def switches_mutes(button: dict) -> bool:
    """Channel and group keys change mutes."""
    return button["kind"] in ("channel", "group")


async def press_native(request: Request, button_id: str, action: dict) -> Result:
    """Run one catalog action (light, camera, OBS, beamer)."""
    if action.get("type") in _OBS_PROGRAM_ACTIONS:
        # A key that puts something on air wins over a camera cut still
        # waiting from a program row.
        camera_program = getattr(request.app.state, "camera_program", None)
        if camera_program is not None:
            camera_program.cancel()
    if action.get("type") in ("bible-toggle", "bible-page") or (
            action.get("type") == "obs-overlay-toggle" and action.get("source") == "@bibel"):
        # "Bibel ein/aus", "Bibel ◀ / ▶" (and an old "Bibeltext live"
        # action): the Bible text on every output, app/api/bible.py.
        from .api.bible import press_bible_key  # api imports this module
        result, status = await press_bible_key(request.app.state, action)
        return {**result, "button": button_id}, status
    try:
        result = await request.app.state.native_controls.press(action)
    except NativeControlError as exc:
        log.warning("Native action failed button=%s reason=%s", button_id, exc)
        return {"ok": False, "button": button_id, "reason": str(exc)}, 503
    finally:
        obs_status = getattr(request.app.state, "obs_status", None)
        if obs_status is not None and action.get("type") in _OBS_STATUS_ACTIONS:
            obs_status.invalidate()  # the next poll shows the cut at once
    return {**result, "button": button_id}, 200


async def press_button(request: Request, button_id: str) -> Result:
    button = await pressable_button(request, button_id)
    if button is None:
        return {"ok": False, "reason": "unknown Companion button"}, 404
    controller = request.app.state.controller
    kind = button["kind"]
    if kind == "channel":
        if button["operation"] == "toggle":
            result = await controller.channel_toggle(button["channel"])
        else:
            result = await controller.channel_set(button["channel"], button["operation"] == "mute")
        return controller_result({**result, "button": button_id})
    if kind == "group":
        if button["operation"] == "toggle":
            result = await controller.group_toggle(button["group"])
        else:
            result = await controller.group_set(button["group"], button["operation"] == "mute")
        return controller_result({**result, "button": button_id})
    action = native_action_of(button)
    if action is None:
        return {"ok": False, "reason": "invalid control button target"}, 400
    if action.get("type") == "program-step":
        # The program's Weiter / Zurück: the same call as the page's keys.
        from .api.program import program_key_press   # (the API imports this module)
        result, status = await program_key_press(request, action.get("direction"))
        return {**result, "button": button_id}, status
    result, status = await press_native(request, button_id, action)
    if kind == "companion":
        result["target_button"] = button.get("target_button_id", button["id"])
    return result, status


# -- desktop profiles --------------------------------------------------------


def _profile(request: Request, profile_id: str):
    return request.app.state.cfg.desktop_display.profiles.get(profile_id)


def network_program(kind: str, path: str) -> bool:
    """A program on a network share: never started (anyone who can write
    there could swap it)."""
    # A name ending in "*" may resolve to an .exe on the target PC, too; a
    # "file" profile opening an .exe or .bat would run it just the same.
    return runs_from_network_share(path, may_be_program=kind == "program")


async def _no_file_reason(request: Request, profile, path: str) -> str:
    """Why a profile's file was not found; Mission Spotlight names its week."""
    spotlight = spotlight_search() if profile.mission_spotlight else None
    return await no_file_reason(request, profile.target_ip, path, spotlight)


async def show_profile(request: Request, profile_id: str) -> Result:
    """Show an image, start a program or open a file on the profile's PC."""
    profile = _profile(request, profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    if profile.kind == "audio":
        return {"ok": False, "reason": "audio profiles use the audio endpoint"}, 400
    if is_bible(profile.path):
        # Bibeltext keys are gone (moved into the Bible outputs at start).
        return {"ok": False, "reason": "Bibeltext-Tasten gibt es nicht mehr (Bibel → Ausgaben)"}, 410
    path = profile_path(profile, folder=state_folder(request.app.state))
    if not path:
        return {"ok": False, "reason": NO_FOLDER_REASON}, 409
    if network_program(profile.kind, profile.path):
        return {"ok": False, "reason": "programs must be on the target PC, not on a network share"}, 400
    # The clock and web links only to an agent that knows them (app/agent_features.py).
    feature = agent_features.needed(profile.path)
    if feature:
        reason = await agent_features.missing_reason(request, profile.target_ip, feature)
        if reason:
            return {"ok": False, "reason": reason, "update_agent": True}, 409
    cfg = request.app.state.cfg.desktop_display
    # Exactly the keys the agent expects (it rejects any other).
    payload = {"id": profile_id, **profile.model_dump(exclude=_AGENT_EXCLUDED_FIELDS), "path": path}
    # A document the agent shows page by page (app/documents.py); its start
    # is answered once the first page is on screen.
    document = profile.kind == "file" and documents.is_document(profile.path)
    # Several monitors (app/monitors.py). Only sent when used, so a
    # single-monitor profile still works with an older agent.
    screens, warning = await _monitors_to_send(request, profile.target_ip, profile.kind, path, profile.monitors,
                                               profile.monitor)
    if screens:
        payload["monitors"] = screens
    # A video plays in mpv on the right monitor if the agent finds mpv.exe
    # there (desktop_agent: its own choice, for every video).
    timeout = documents.DISPLAY_TIMEOUT_SECONDS if document else 3.0

    async def send(extra: dict) -> dict:
        try:
            return await display_agent.call(cfg, profile.target_ip, "/display", {**payload, **extra}, timeout=timeout)
        except AgentError as exc:
            if not (exc.agent_status == 400 and document and "monitors" in payload):
                raise
        # An agent from before documents knows several monitors only for images:
        # its default app on the first monitor.
        log.warning("Agent %s rejected several monitors for a document; sent with one (update the agent)",
                    profile.target_ip)
        single = {key: value for key, value in payload.items() if key != "monitors"}
        return await display_agent.call(cfg, profile.target_ip, "/display", {**single, **extra}, timeout=timeout)

    try:
        answer = await _tracked_start(request, profile_id, profile, send)
    except AgentError as exc:
        if exc.agent_status == 503:
            return {"ok": False, "reason": await _no_file_reason(request, profile, payload["path"])}, 502
        refused = _refused_shortcut(exc)
        if refused:
            return {"ok": False, "reason": refused}, 422
        return exc.answer(), exc.status
    if document and answer.get("ok") is not False:
        # Shown page by page by the agent: paging goes there (app/documents.py).
        documents.note_shown(request.app.state, profile.target_ip, profile_id)
    if answer.get("clock") is True and profile.kind == "file":
        # Its .url points to the clock page: from now on the agent's own clock.
        await _switch_to_clock(request, profile_id, profile)
    if warning and answer.get("ok") is not False:
        answer = {**answer, "warning": warning}
    return answer, 200


async def _monitors_to_send(request: Request, target_ip: str, kind: str, path: str, monitors: list,
                            monitor: int):
    """(the monitors a start sends, or None for its first one only; a
    warning for the page when it was meant for several and shows on one).
    Videos, web pages and the clock on several monitors need an agent that
    knows it (app/monitors.py); an older one gets the first monitor."""
    if not monitors:
        return None, None
    what = multi_monitor.content(kind, path)
    if what is None:
        # A Mission Spotlight week's file that opens in its Windows app.
        log.info("%s opens in its Windows app: monitor %s only (of %s)", path, monitor, monitors)
        return None, multi_monitor.first_only_warning(monitor, "die Datei öffnet in ihrer Windows-App (ein Fenster).")
    if multi_monitor.needs_feature(what):
        reason = await agent_features.missing_reason(request, target_ip, multi_monitor.FEATURE)
        if reason:
            return None, multi_monitor.first_only_warning(monitor, reason)
    return list(monitors), None


SHORTCUT_REFUSED = ("Die Verknüpfung (.url) zeigt auf keine Webseite (http/https); der Display Service "
                    "öffnet sie aus Sicherheitsgründen nicht.")


def _refused_shortcut(exc: AgentError) -> Optional[str]:
    """The agent refused a .url that holds no http(s) link (422): why, for the page."""
    reason = (exc.body or {}).get("reason") if exc.agent_status == 422 else None
    return SHORTCUT_REFUSED if reason == "the shortcut holds no http(s) link" else None


async def _switch_to_clock(request: Request, profile_id: str, profile) -> bool:
    """The profile becomes the agent's own clock ("clock:", an image profile),
    keeping its PC, monitor and full screen. The agent said its .url points
    to the clock page (it showed the clock instead). True when saved."""
    from .api.desktop import _edit_config  # api imports this module
    from .desktop_profiles import update_profile
    from .profile_kind import CLOCK_PATH

    clock = profile.model_copy(update={"path": CLOCK_PATH, "kind": "image"})
    failed = await _edit_config(request, profile_id, update_profile, clock)
    if failed is not None:
        log.warning("Desktop profile %s (%s) not switched to the own clock: %s", profile_id, profile.path,
                    getattr(failed, "body", failed))
        return False
    log.info("Desktop profile %s: %s points to the clock page; switched to the own clock (%s), PC %s, "
             "monitor %s, full screen %s", profile_id, profile.path, CLOCK_PATH, profile.target_ip, profile.monitor,
             profile.fullscreen)
    return True


def _shown_profiles(request: Request):
    """What desktop profiles are shown (app/profile_stops.py), or None."""
    return getattr(request.app.state, "shown_profiles", None)


async def _tracked_start(request: Request, profile_id: str, profile, send) -> dict:
    """Send a profile's start (send(extra): the agent call, extra fields
    added) through the notes of app/profile_stops.py. A program row's start
    is noted once the agent accepted it (it stops when the program moves
    on), or noted without its stamp when the agent did not answer in time;
    one by hand takes the profile over (it keeps running). A program row
    asks the agent to keep music that still plays as it is, and a video
    window still open if an earlier program row opened it (one left open by
    hand is opened again). An agent without these fields (stamp, keep)
    gets the start without them. Never waits for a stop. Raises AgentError
    as send()."""
    shown = _shown_profiles(request)
    if shown is None:
        return await send({})
    by_program_row = program_row() is not None
    keep_window = by_program_row and profile.kind == "file" and shown.program_has(profile_id)
    stamp = shown.starting(profile_id)
    extra = {"stamp": stamp}
    if by_program_row and profile.kind == "audio":
        extra["keep_if_playing"] = True
    if keep_window:
        extra["keep_if_open"] = True
    try:
        answer = await send(extra)
    except AgentError as exc:
        if exc.agent_status is None and exc.status == 502:
            shown.timed_out(profile_id, profile.target_ip, profile.kind, stamp)
        if exc.agent_status != 400:
            raise
        # An agent from before start stamps rejects the extra fields (stamp,
        # keep_if_playing / keep_if_open): the start as it knows it.
        log.warning("Agent %s rejected %s; sent again without (update the desktop agent)",
                    profile.target_ip, ", ".join(sorted(extra)))
        answer = await send({})
    if answer.get("ok") is not False:
        shown.accepted(profile_id, profile.target_ip, profile.kind, stamp)
        if profile.kind != "program":
            media.note_started(request.app.state, profile.target_ip)  # its media dock line at once
    return answer


async def control_audio(request: Request, profile_id: str, action: str) -> Result:
    profile = _profile(request, profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    if profile.kind != "audio":
        return {"ok": False, "reason": "profile is not an audio profile"}, 400
    if action not in ("play", "stop"):
        return {"ok": False, "reason": "unknown audio action"}, 404
    path = profile_path(profile, folder=state_folder(request.app.state)) if action == "play" else None
    if action == "play" and not path:
        return {"ok": False, "reason": NO_FOLDER_REASON}, 409
    payload = {"id": profile_id, "action": action, "path": path}
    if profile.fade:
        # Play fades in from silence to full volume (0 dB = mpv 100 %), stop
        # fades out again. The agent's protocol still names the level; it is
        # always full volume now, so every agent version accepts it.
        payload["fade"] = {"db": AUDIO_FADE_FULL_DB, "seconds": profile.fade_seconds}
    cfg = request.app.state.cfg.desktop_display

    def send(extra: dict):
        return display_agent.call(cfg, profile.target_ip, "/audio", {**payload, **extra},
                                  timeout=display_agent.AUDIO_TIMEOUT_SECONDS)

    try:
        answer = await (_tracked_start(request, profile_id, profile, send) if action == "play" else send({}))
    except AgentError as exc:
        if exc.agent_status is None:
            return exc.answer(), exc.status
        if exc.agent_status == 503 and action == "play":
            # The agent says why the player did not start; anything else at 503
            # means the file is missing there.
            agent_reason = (exc.body or {}).get("reason")
            if not (isinstance(agent_reason, str) and agent_reason.startswith(PLAYER_FAILURE_PREFIX)):
                return {"ok": False, "reason": await _no_file_reason(request, profile, payload["path"])}, 502
        if exc.body is not None:
            return exc.body, exc.agent_status
        reason = "display agent rejected the audio request"
        if "fade" in payload and exc.agent_status == 400:
            # Agents before fading reject the extra field.
            reason += "; update the desktop agent on this PC for fading"
        return {"ok": False, "reason": reason}, exc.agent_status
    shown = _shown_profiles(request)
    if shown is not None and action == "stop" and answer.get("ok") is not False:
        shown.audio_stopped(profile.target_ip)
    if action == "stop" and answer.get("ok") is not False:
        # A mute still held for its channels waits for this fade (app/fade_mutes.py).
        fade_mutes.stopping_profile(request.app.state, profile_id)
    return answer, 200


async def run_profile(request: Request, profile_id: str) -> Result:
    """A profile from a program row: audio profiles start playing."""
    profile = _profile(request, profile_id)
    if profile is not None and profile.kind == "audio":
        return await control_audio(request, profile_id, "play")
    return await show_profile(request, profile_id)


async def run_via(request: Request, value: str) -> Result:
    """A row's file through its Desktop key ("via:<profile>|<path>"): the
    key's PC, monitor(s), full screen, position and fade, the row's path; the
    kind comes from the path. Started (and stopped when the program moves
    on) like a profile, by the id start_id() gives (key and file)."""
    profile_id, path = parse_via(value)
    profile = _profile(request, profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    kind = path_kind(path)
    if network_program(kind, path):
        return {"ok": False, "reason": "programs must be on the target PC, not on a network share"}, 400
    feature = agent_features.needed(path)
    if feature:
        reason = await agent_features.missing_reason(request, profile.target_ip, feature)
        if reason:
            return {"ok": False, "reason": reason, "update_agent": True, "profile": profile_id}, 409
    cfg = request.app.state.cfg.desktop_display
    start = start_id(profile_id, path)
    name = path_name(path)
    output = SimpleNamespace(target_ip=profile.target_ip, kind=kind)  # what _tracked_start notes
    document = False
    warning = None
    if kind == "audio":
        payload = {"id": start, "action": "play", "path": path}
        if profile.fade:
            payload["fade"] = {"db": AUDIO_FADE_FULL_DB, "seconds": profile.fade_seconds}
        route, timeout = "/audio", display_agent.AUDIO_TIMEOUT_SECONDS
    else:
        payload = {"id": start, "title": f"{profile.title}: {name}", "kind": kind, "path": path,
                   # The key's arguments belong to its own program: only for a program.
                   "args": list(profile.args) if kind == "program" and profile.kind == "program" else [],
                   "fullscreen": profile.fullscreen, "monitor": profile.monitor, "position": profile.position}
        # A document the agent shows page by page (app/documents.py):
        # answered once its first page shows.
        document = kind == "file" and not is_link(path) and documents.is_document(path)
        # The key's monitors for whatever the row's file can show on several
        # (app/monitors.py); a program or a file in its Windows app: the first.
        if multi_monitor.content(kind, path) is not None:
            screens, warning = await _monitors_to_send(request, profile.target_ip, kind, path, profile.monitors,
                                                       profile.monitor)
            if screens:
                payload["monitors"] = screens
        route = "/display"
        timeout = documents.DISPLAY_TIMEOUT_SECONDS if document else display_agent.AUDIO_TIMEOUT_SECONDS

    async def send(extra: dict) -> dict:
        try:
            return await display_agent.call(cfg, profile.target_ip, route, {**payload, **extra}, timeout=timeout)
        except AgentError as exc:
            if not (exc.agent_status == 400 and document and "monitors" in payload):
                raise
        # An agent from before documents knows several monitors only for images.
        log.warning("Agent %s rejected several monitors for a document; sent with one (update the agent)",
                    profile.target_ip)
        single = {key: value for key, value in payload.items() if key != "monitors"}
        return await display_agent.call(cfg, profile.target_ip, route, {**single, **extra}, timeout=timeout)

    try:
        answer = await _tracked_start(request, start, output, send)
    except AgentError as exc:
        if exc.agent_status == 503:
            agent_reason = (exc.body or {}).get("reason")
            if kind == "audio" and isinstance(agent_reason, str) and agent_reason.startswith(PLAYER_FAILURE_PREFIX):
                return {"ok": False, "reason": agent_reason, "file": name, "profile": profile_id}, 502
            return {"ok": False, "reason": await no_file_reason(request, profile.target_ip, path),
                    "file": name, "profile": profile_id}, 502
        refused = _refused_shortcut(exc)
        if refused:
            return {"ok": False, "reason": refused, "file": name, "profile": profile_id}, 422
        return {**exc.answer(), "file": name, "profile": profile_id}, exc.status
    log.info("FILE %s %s via %s on %s", "play" if kind == "audio" else "open", path, profile_id, profile.target_ip)
    result = {"ok": answer.get("ok", True) is not False, "file": name, "kind": kind,
              "target": profile.target_ip, "monitor": profile.monitor, "profile": profile_id}
    if answer.get("kept"):
        result["kept"] = True
    if warning and result["ok"]:
        result["warning"] = warning
    if "shown" in answer:  # the agent drew it (true) or did not get it on screen in time (false)
        result["shown"] = answer["shown"] is True
    if document and result["ok"]:
        # Shown page by page by the agent: paging goes there (app/documents.py).
        documents.note_shown(request.app.state, profile.target_ip, start)
    return result, 200


# -- program action fields --------------------------------------------------


async def run_action(request: Request, value: str) -> Result:
    """Run the value of a program action field."""
    if is_via(value):
        return await run_via(request, value)
    if is_file_action(value):
        return await run_file_action(request, value)
    if value.startswith(DESKTOP_PREFIX):
        return await run_profile(request, value.removeprefix(DESKTOP_PREFIX))
    return await press_button(request, value)


async def program_reference_error(request: Request, item: dict) -> Optional[str]:
    """Reason why a program row (or a shortcut) cannot run, or None. Checked
    on save and again before play, since a key or group may have been
    deleted since."""
    state = request.app.state
    if item.get("group") and await state.groups.get(item["group"]) is None:
        return "unknown group"
    for field in PROGRAM_ACTION_FIELDS:
        value = item.get(field)
        if not value or is_file_action(value):
            continue  # file paths are checked when saved; the file itself when it runs
        if is_via(value):
            problem = via_error(value)
            if problem:
                return f"{field}: {problem}"
            if parse_via(value)[0] not in state.cfg.desktop_display.profiles:
                return f"unknown {field} desktop profile"
            continue
        if value.startswith(DESKTOP_PREFIX):
            profile_id = value.removeprefix(DESKTOP_PREFIX)
            if not profile_id or profile_id not in state.cfg.desktop_display.profiles:
                return f"unknown {field} desktop profile"
        elif await pressable_button(request, value) is None:
            return f"unknown {field} button"
    for step in item.get("desktop") or []:  # the Desktop steps (app/row_files.py)
        problem = step_error(step)
        if problem:
            return f"desktop step {step}: {problem}"
        profile_id = step_profile(step)
        if profile_id is not None and profile_id not in state.cfg.desktop_display.profiles:
            return f"unknown desktop profile {profile_id}"
        if step.startswith(KEY_PREFIX) and await pressable_button(request, step.removeprefix(KEY_PREFIX)) is None:
            return f"unknown desktop step key {step.removeprefix(KEY_PREFIX)}"
    # Only checked once the library has been read (it lives on the display PC).
    songs = state.songs.songs
    if item.get("song") and songs and item["song"] not in songs:
        return "unknown song"
    scenes = getattr(state, "light_scenes", None)
    if item.get("light") and (scenes is None or await scenes.get(item["light"]) is None):
        return "unknown light scene"
    return None


async def program_conflict_error(request: Request, item: dict) -> Optional[str]:
    """Rows that would fight over the mutes: a row with a mute group sets
    the mutes itself, so it may not also run a key that switches mutes."""
    if not item.get("group"):
        return None
    for field in PROGRAM_ACTION_FIELDS:
        value = item.get(field)
        if not value or is_file_action(value) or is_via(value) or value.startswith(DESKTOP_PREFIX):
            continue
        button = await pressable_button(request, value)
        if button is not None and switches_mutes(button):
            return f"{field}: this key switches mutes; a row with a mute group sets them itself"
    for step in item.get("desktop") or []:
        if isinstance(step, str) and step.startswith(KEY_PREFIX):
            button = await pressable_button(request, step.removeprefix(KEY_PREFIX))
            if button is not None and switches_mutes(button):
                return f"desktop step {step}: this key switches mutes; a row with a mute group sets them itself"
    return None


async def program_area_problems(request: Request, item: dict) -> dict:
    """Per area of a program row (or shortcut), why it cannot run: "mixer",
    "playback", "translation", "lyrics", "desktop" (profiles that are gone;
    the others run), "song", "light". A row runs every area without one
    (app/api/program.py), so a deleted key or light scene costs only its
    own part. A key that switches mutes in a row with a mute group is
    skipped too (the group sets the mutes itself)."""
    state = request.app.state
    problems = {}
    if item.get("group") and await state.groups.get(item["group"]) is None:
        problems["mixer"] = "unknown group"
    for field in PROGRAM_ACTION_FIELDS:
        value = item.get(field)
        if not value or is_file_action(value):
            continue
        if is_via(value):
            problem = via_error(value)
            if problem:
                problems[field] = problem
            elif parse_via(value)[0] not in state.cfg.desktop_display.profiles:
                problems[field] = "unknown desktop profile"
            continue
        if value.startswith(DESKTOP_PREFIX):
            profile_id = value.removeprefix(DESKTOP_PREFIX)
            if not profile_id or profile_id not in state.cfg.desktop_display.profiles:
                problems[field] = "unknown desktop profile"
            continue
        button = await pressable_button(request, value)
        if button is None:
            problems[field] = "unknown button"
        elif item.get("group") and switches_mutes(button):
            problems[field] = "this key switches mutes; the row's mute group sets them itself"
    gone = [p for p in (step_profile(s) for s in item.get("desktop") or [] if isinstance(s, str))
            if p is not None and p not in state.cfg.desktop_display.profiles]
    if gone:
        problems["desktop"] = "unknown desktop profile " + ", ".join(gone)
    songs = state.songs.songs
    if item.get("song") and songs and item["song"] not in songs:
        problems["song"] = "unknown song"
    scenes = getattr(state, "light_scenes", None)
    if item.get("light") and (scenes is None or await scenes.get(item["light"]) is None):
        problems["light"] = "unknown light scene"
    return problems
