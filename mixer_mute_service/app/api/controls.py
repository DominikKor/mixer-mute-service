"""Steuerung: the user's keys and categories, pressing a key, and the beamer
state."""

from __future__ import annotations

from copy import deepcopy

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from ..actions import press_button
from ..companion_buttons import (
    BUTTON_ALIASES, CATALOG_ONLY_BUTTONS, COMPANION_BUTTONS, COMPANION_BUTTONS_BY_ID, resolve_alias,
)
from ..models import (
    BeamerStateRequest,
    CompanionButtonCreate,
    CompanionButtonUpdate,
    CompanionCategoryCreate,
    CompanionCategoryVisibility,
)
from ..responses import fail, reply

router = APIRouter()


@router.get("/companion/buttons")
async def companion_buttons(request: Request):
    store = request.app.state.companion_button_store
    data = await store.snapshot()
    present = {button["id"] for button in data["buttons"]}
    data["companion_targets"] = [
        button for button in COMPANION_BUTTONS
        if button["kind"] != "channel" and button["id"] in present
    ]
    data["camera_buttons"] = await store.camera_buttons()
    # Light and mixer keys left Steuerung (v8); program rows may still use them.
    data["catalog_buttons"] = deepcopy(CATALOG_ONLY_BUTTONS)
    # Old duplicate key IDs that program rows may still name (catalog v10).
    data["button_aliases"] = dict(BUTTON_ALIASES)
    return JSONResponse(data)


@router.post("/companion/categories")
async def companion_category_create(body: CompanionCategoryCreate, request: Request):
    try:
        category = await request.app.state.companion_button_store.create_category(body.name)
    except ValueError as exc:
        return fail(str(exc), 400)
    return {"ok": True, "category": category}


@router.post("/companion/categories/{category_id}/visibility")
async def companion_category_visibility(category_id: str, body: CompanionCategoryVisibility, request: Request):
    try:
        category = await request.app.state.companion_button_store.set_category_visible(category_id, body.visible)
    except KeyError:
        return fail("unknown category", 404)
    return {"ok": True, "category": category}


@router.post("/companion/buttons")
async def companion_button_create(body: CompanionButtonCreate, request: Request):
    cfg = request.app.state.cfg
    if body.kind == "companion":
        target = COMPANION_BUTTONS_BY_ID.get(resolve_alias(body.target_button_id or ""))
        if target is None or target["kind"] != "native":
            return fail("invalid control button target", 400)
        action = {"kind": "companion", "target_button_id": target["id"]}
    elif body.kind == "channel":
        if body.channel not in cfg.valid_channels():
            return fail("invalid channel", 400)
        if body.operation is None:
            return fail("operation is required", 400)
        action = {"kind": "channel", "channel": body.channel, "operation": body.operation}
    else:
        if not body.group or await request.app.state.groups.get(body.group) is None:
            return fail("unknown group", 404)
        if body.operation is None:
            return fail("operation is required", 400)
        action = {"kind": "group", "group": body.group, "operation": body.operation}
    try:
        button = await request.app.state.companion_button_store.create_button(body.label, body.category_id, action)
    except ValueError as exc:
        return fail(str(exc), 400)
    except KeyError:
        return fail("unknown category", 404)
    return {"ok": True, "button": button}


@router.post("/companion/buttons/{button_id}/update")
async def companion_button_update(button_id: str, body: CompanionButtonUpdate, request: Request):
    try:
        button = await request.app.state.companion_button_store.update_button(
            button_id, body.label, body.category_id
        )
    except ValueError as exc:
        return fail(str(exc), 400)
    except KeyError:
        return fail("unknown button or category", 404)
    return {"ok": True, "button": button}


@router.post("/companion/buttons/{button_id}/delete")
async def companion_button_delete(button_id: str, request: Request):
    try:
        await request.app.state.companion_button_store.delete_button(button_id)
    except KeyError:
        return fail("unknown button", 404)
    return {"ok": True, "button_id": button_id, "deleted": True}


@router.get("/obs/status")
async def obs_status(request: Request):
    """What OBS has on air and in the preview, and its transition time, for
    the live colours of the keys. Cached for a second; ok=false (with
    program/preview null) while OBS does not answer. "bible": whether
    the Bible text is on air and whether OBS is one of its outputs (without
    OBS, or while OBS does not answer, its key takes its colour from here)."""
    status = await request.app.state.obs_status.get()
    bible = getattr(request.app.state, "bible", None)
    if bible is not None and bible.overlay_mode() == "mixer":
        status = {**status, "bible": {"on_air": bible.on_air,
                                      "obs": any(o["kind"] == "obs" for o in bible.outputs())}}
    return JSONResponse(status)


@router.post("/companion/buttons/{button_id}/press")
async def companion_button_press(button_id: str, request: Request):
    return reply(*await press_button(request, button_id))


@router.get("/beamer/state")
async def beamer_state(request: Request):
    native = request.app.state.native_controls
    hidden, frozen = native.beamer_view()   # not waiting for a command under way
    return JSONResponse({
        "ok": True,
        "hidden": hidden,
        "mode": None if hidden is None else ("hide" if hidden else "unhide"),
        # Freeze (a toggle): None while the service does not know it.
        "frozen": frozen,
    })


@router.post("/beamer/state")
async def set_beamer_state(body: BeamerStateRequest, request: Request):
    """Set what the service takes the beamer to be: hidden and/or frozen
    (nothing is sent to the beamer)."""
    native = request.app.state.native_controls
    if body.hidden is None and body.frozen is None:
        return fail("hidden or frozen is required", 400)
    answer = {"ok": True}
    if body.hidden is not None:
        answer.update(await native.set_beamer_state(body.hidden))
    if body.frozen is not None:
        answer.update(await native.set_beamer_frozen_state(body.frozen))
    return answer
