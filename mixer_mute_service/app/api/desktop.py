"""Desktop profiles: images, programs, files and music on the display PCs
(edited in config.yaml), and the Stage switch cookie."""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError

from .. import display_agent, mission_spotlight
from ..actions import control_audio, network_program, show_profile
from ..config import DesktopProfileConfig, default_config_path
from ..desktop_profiles import ProfileEditError, add_profile, delete_profile, duplicate_profile, update_profile
from ..models import StagePreferenceRequest
from ..profile_kind import PROFILE_TYPES, is_bible, is_clock, profile_kind, type_fields, type_of
from ..profile_stops import close_profile
from ..youtube import normalize_youtube_url
from ..responses import fail, reply
from ..songs import SongSettings, clean_targets, relayout_live
from ..target_pcs import TargetPcError

router = APIRouter()
log = logging.getLogger("mixer.api.desktop")
# One config.yaml edit at a time.
_profile_lock = asyncio.Lock()


@router.get("/desktop/profiles")
async def desktop_profiles(request: Request):
    cfg = request.app.state.cfg.desktop_display
    return JSONResponse({
        "ready": display_agent.is_ready(cfg),
        # Today's quarter and week, for Mission Spotlight profiles, and the
        # one folder they all use.
        "mission_spotlight": mission_spotlight.current(),
        "mission_spotlight_folder": mission_spotlight.state_folder(request.app.state),
        "profiles": [
            {
                "id": profile_id,
                "title": profile.title,
                # path / spotlight / clock / bible: what the dialog offers (app/profile_kind.py).
                "type": type_of(profile),
                "kind": profile.kind,
                "path": profile.path,
                "args": profile.args,
                "target_ip": profile.target_ip,
                "fullscreen": profile.fullscreen,
                "monitor": profile.monitor,
                "monitors": profile.monitors,
                "position": profile.position,
                "fade": profile.fade,
                "fade_seconds": profile.fade_seconds,
                "mixer_channels": profile.mixer_channels,
                "mission_spotlight": profile.mission_spotlight,
                "resolved_path": mission_spotlight.profile_path(
                    profile, folder=mission_spotlight.state_folder(request.app.state)),
            }
            for profile_id, profile in cfg.profiles.items()
        ],
    })


def _validation_reason(exc: ValidationError) -> str:
    err = exc.errors()[0]
    field = ".".join(str(part) for part in err.get("loc", ())) or "profile"
    return f"{field}: {err.get('msg', 'invalid value')}"


async def _edit_config(request: Request, profile_id: str, edit, *args, out: Optional[dict] = None):
    """Run one config.yaml edit and take over the new profile list. An edit
    may return (Config, info); info is then put in out["info"]."""
    path = default_config_path()
    async with _profile_lock:
        try:
            cfg = await asyncio.to_thread(edit, path, profile_id, *args)
            if isinstance(cfg, tuple):
                cfg, info = cfg
                if out is not None:
                    out["info"] = info
        except ProfileEditError as exc:
            log.warning("Desktop profile %s not saved: %s", profile_id, exc)
            return fail(str(exc), exc.status, id=profile_id)
        except OSError as exc:
            log.warning("Desktop profile %s not saved: %s", profile_id, exc)
            return fail(f"config.yaml not writable: {exc}", 500, id=profile_id)
        # Buttons appear/change without a restart; other settings still need one.
        request.app.state.cfg.desktop_display.profiles = cfg.desktop_display.profiles
    return None


async def _save_profile(request: Request, profile_id: str, body: dict, create: bool):
    if not isinstance(body, dict):
        return fail("profile must be a JSON object", 400)
    fields = {k: v for k, v in body.items() if k not in ("id", "type")}
    stored = None
    if not create:
        old = request.app.state.cfg.desktop_display.profiles.get(profile_id)
        stored = old.model_dump() if old is not None else None
    profile_type = body.get("type")
    if profile_type is not None and profile_type not in PROFILE_TYPES:
        return fail(f"type must be one of {', '.join(PROFILE_TYPES)}", 400)
    if profile_type in ("spotlight", "clock"):
        # Picked in the dialog: no path from the user (the Spotlight folder
        # is the service's setting); path and kind are fixed by the type.
        if fields.get("path") or fields.get("kind") or fields.get("mission_spotlight") is not None:
            return fail(f"type {profile_type}: no path, kind or mission_spotlight", 400)
        fields.update(type_fields(profile_type, stored))
    else:
        # A file or link (or a page from before the types): the kind comes
        # from the path (app/profile_kind.py); a kind sent by an older page
        # only counts where the path says nothing.
        fields["path"] = normalize_youtube_url(fields.get("path"))
        path = fields.get("path") if isinstance(fields.get("path"), str) else ""
        if profile_type == "path" and (fields.get("mission_spotlight") or is_clock(path) or is_bible(path)):
            return fail("type path: a file or link (Mission Spotlight, Uhr and Bibeltext are types)", 400)
        fields["kind"] = profile_kind(path, bool(fields.get("mission_spotlight")), sent=fields.get("kind"),
                                      stored=stored)
    try:
        profile = DesktopProfileConfig(**fields)
    except ValidationError as exc:
        return fail(_validation_reason(exc), 400)
    unknown = sorted(set(profile.mixer_channels) - request.app.state.cfg.valid_channels())
    if unknown:
        return fail(f"mixer_channels: channel {', '.join(map(str, unknown))} is not on the mixer", 400)
    if not display_agent.allowed_target(profile.target_ip):
        return fail("target_ip: must be a LAN address", 400)
    if network_program(profile.kind, profile.path):
        return fail("path: programs must be on the target PC, not on a network share", 400)
    failed = await _edit_config(request, profile_id, add_profile if create else update_profile, profile)
    if failed:
        return failed
    log.info("Desktop profile %s %s", profile_id, "added" if create else "updated")
    return {"ok": True, "id": profile_id, "created": create}


@router.post("/desktop/profiles")
async def create_desktop_profile(request: Request, body: dict = Body(...)):
    profile_id = body.get("id") if isinstance(body, dict) else None
    if not isinstance(profile_id, str):
        return fail("id is required", 400)
    return await _save_profile(request, profile_id, body, create=True)


@router.put("/desktop/profiles/{profile_id}")
@router.post("/desktop/profiles/{profile_id}/update")
async def update_desktop_profile(profile_id: str, request: Request, body: dict = Body(...)):
    return await _save_profile(request, profile_id, body, create=False)


@router.post("/desktop/upload")
async def upload_desktop_file(request: Request):
    """Upload a browser-selected file to the selected PC's Action Button folder."""
    target_ip = request.query_params.get("target_ip", "")
    filename = request.query_params.get("filename", "")
    if not display_agent.allowed_target(target_ip):
        return fail("target_ip: must be a LAN address", 400)
    if (not filename or len(filename) > 180 or filename in (".", "..")
            or any(char in filename for char in ("/", "\\", "\x00", "\r", "\n"))):
        return fail("filename: invalid file name", 400)
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/octet-stream":
        return fail("Content-Type must be application/octet-stream", 415)
    content_length = request.headers.get("content-length")
    if content_length:
        try:
            if not 0 < int(content_length) <= display_agent.ACTION_UPLOAD_MAX_BYTES:
                return fail("uploaded file must be between 1 byte and 100 MB", 413)
        except ValueError:
            return fail("invalid content length", 400)
    content = bytearray()
    async for chunk in request.stream():
        content.extend(chunk)
        if len(content) > display_agent.ACTION_UPLOAD_MAX_BYTES:
            return fail("uploaded file must be between 1 byte and 100 MB", 413)
    if not content:
        return fail("uploaded file is empty", 400)
    try:
        result = await display_agent.upload_action_file(
            request.app.state.cfg.desktop_display, target_ip, filename, bytes(content),
        )
    except display_agent.AgentError as exc:
        return fail(exc.reason, exc.status)
    if not isinstance(result.get("path"), str):
        return fail("display agent returned no file path", 502)
    return {"ok": True, "path": result["path"]}


@router.post("/desktop/profiles/{profile_id}/duplicate")
async def duplicate_desktop_profile(profile_id: str, request: Request):
    """Copy a profile; the copy ("… (Kopie)") sits right after the original."""
    out: dict = {}
    failed = await _edit_config(request, profile_id, duplicate_profile, out=out)
    if failed:
        return failed
    new_id = out["info"]
    log.info("Desktop profile %s duplicated as %s", profile_id, new_id)
    return {"ok": True, "id": new_id, "source": profile_id, "created": True}


@router.delete("/desktop/profiles/{profile_id}")
async def delete_desktop_profile(profile_id: str, request: Request):
    failed = await _edit_config(request, profile_id, delete_profile)
    if failed:
        return failed
    log.info("Desktop profile %s deleted", profile_id)
    return {"ok": True, "id": profile_id, "deleted": True}


@router.put("/desktop/spotlight")
async def set_spotlight_folder(request: Request, body: dict = Body(...)):
    """{"folder": "I:\\Mission Spotlight"}: the one folder of every Mission
    Spotlight key (app/mission_spotlight.py)."""
    settings = getattr(request.app.state, "spotlight", None)
    if settings is None:
        return fail("Mission Spotlight settings are unavailable", 503)
    try:
        folder = await asyncio.to_thread(settings.set, body.get("folder") if isinstance(body, dict) else None)
    except ValueError as exc:
        return fail(str(exc), 400)
    except OSError as exc:
        return fail(f"mission_spotlight.json not writable: {exc}", 500)
    return {"ok": True, "folder": folder, "mission_spotlight": mission_spotlight.current()}


@router.post("/desktop/{profile_id}/open")
async def open_desktop_profile(profile_id: str, request: Request):
    return reply(*await show_profile(request, profile_id))


@router.post("/desktop/{profile_id}/audio/{action}")
async def control_desktop_audio(profile_id: str, action: str, request: Request):
    return reply(*await control_audio(request, profile_id, action))


@router.post("/desktop/{profile_id}/close")
async def close_desktop_profile(profile_id: str, request: Request):
    """The stop key of a Desktop key that shows something: close it on its
    PC (app/profile_stops.py close_profile)."""
    return reply(*await close_profile(request.app.state, profile_id))


# The Stage switch is kept per browser. The page stores it in localStorage, but
# Safari wipes script-written storage of a site unused for 7 days (a weekly
# service). A cookie set by the server is not subject to that, so it is kept
# here as well, for 10 years; the page reads it back on load.
@router.get("/target-pcs")
async def target_pcs(request: Request):
    store = request.app.state.target_pcs
    if store is None:
        return fail("target PCs are unavailable", 503)
    return {"ok": True, "pcs": await store.get()}


@router.put("/target-pcs")
async def update_target_pcs(request: Request, body: dict = Body(...)):
    """Save the names and addresses of the Streaming PC and the Anzeige PC.
    A changed address is carried over to everything that used the old one, so
    keys, songs and program rows keep their PC."""
    store = request.app.state.target_pcs
    if store is None:
        return fail("target PCs are unavailable", 503)
    pcs = body.get("pcs") if isinstance(body, dict) else None
    if isinstance(pcs, list) and any(
            isinstance(pc, dict) and not display_agent.allowed_target(str(pc.get("ip", "")).strip()) for pc in pcs):
        return fail("ip: must be a LAN address", 400)
    try:
        moves = await store.set(pcs)
    except TargetPcError as exc:
        return fail(str(exc), 400)
    moved = await _move_targets(request, moves) if moves else {"problems": []}
    if moves:
        log.info("Target PCs moved %s: %s", moves, moved)
    return {"ok": True, "pcs": await store.get(), "moved": moved}


async def _move_targets(request: Request, moves: dict) -> dict:
    """Point everything that names a moved PC by its old address at the new one
    (all at once, so swapping the two addresses works)."""
    state = request.app.state
    result = {"profiles": 0, "songs": False, "power": False, "program_rows": 0, "template_rows": 0, "problems": []}
    path = default_config_path()
    async with _profile_lock:
        for profile_id, profile in list(state.cfg.desktop_display.profiles.items()):
            if profile.target_ip not in moves:
                continue
            moved = profile.model_copy(update={"target_ip": moves[profile.target_ip]})
            try:
                cfg = await asyncio.to_thread(update_profile, path, profile_id, moved)
            except (ProfileEditError, OSError) as exc:
                result["problems"].append(f"{profile.title}: {exc}")
                continue
            state.cfg.desktop_display.profiles = cfg.desktop_display.profiles
            result["profiles"] += 1
    songs = state.songs
    if songs is not None and ({songs.settings.target_ip} | {t.ip for t in songs.settings.targets}) & set(moves):
        async with songs.lock:
            current = songs.settings
            # Validated again; two screens that end up on one PC become one.
            targets = clean_targets([{**t.model_dump(), "ip": moves.get(t.ip, t.ip)} for t in current.targets])
            try:
                moved_songs = SongSettings(**{**current.model_dump(), "targets": targets,
                                              "target_ip": moves.get(current.target_ip, current.target_ip)})
            except (ValidationError, ValueError) as exc:
                result["problems"].append(f"Liedanzeige: {exc}")
            else:
                songs.save_settings(moved_songs)
                result["songs"] = True
        if result["songs"]:
            # Other screens may split the live song differently (its slide follows).
            await relayout_live(request)
    if state.power_control is not None:
        result["power"] = await state.power_control.retarget(moves)
    bible = getattr(state, "bible", None)
    if bible is not None:
        try:
            result["bible"] = await asyncio.to_thread(bible.retarget, moves)
        except OSError as exc:
            result["problems"].append(f"Bibel: {exc}")
    if state.program_items is not None:
        result["program_rows"] = await state.program_items.retarget_files(moves)
    if getattr(state, "shortcuts", None) is not None:
        result["shortcuts"] = await state.shortcuts.retarget_files(moves)
    if state.program_templates is not None:
        result["template_rows"] = await state.program_templates.retarget_files(moves)
    return result


STAGE_COOKIE = "mixer_stage"
STAGE_COOKIE_MAX_AGE = 10 * 365 * 24 * 3600


@router.post("/ui/stage")
async def remember_stage(body: StagePreferenceRequest):
    response = JSONResponse({"ok": True, "on": body.on})
    response.set_cookie(
        STAGE_COOKIE, "1" if body.on else "0",
        max_age=STAGE_COOKIE_MAX_AGE, path="/", samesite="lax",
    )
    return response
