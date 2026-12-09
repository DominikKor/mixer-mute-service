"""Bible display routes (app/bible/): the Bibel panel, the OBS overlay page
(static/overlay/bible.html, long-polls GET /bible/live) and the display
agent screens that show the same page."""

from __future__ import annotations

import asyncio
import logging
from typing import List, Optional

from fastapi import APIRouter, Body, Request

from .. import display_agent
from ..bible import obs_setup
from ..bible.errors import BibleError
from ..bible.pages import page_text
from ..bible.store import MAX_IMPORT_BYTES, TRANSLATION_ID_RE, import_file, import_translations
from ..companion_buttons import COMPANION_BUTTONS
from ..file_actions import _from_this_pc
from .. import native_controls
from ..native_controls import NativeControlError
from ..responses import fail

log = logging.getLogger("mixer.bible")
router = APIRouter()

# Used when the song settings cannot be read: the agent takes only #rrggbb colours.
_SCREEN_STYLE = {"font": "Segoe UI", "font_size": 72, "text_color": "#FFFFFF", "background_color": "#000000"}


def _service(request: Request):
    return getattr(request.app.state, "bible", None)


def _unavailable():
    return fail("Bibelanzeige nicht verfügbar", 503)


@router.get("/bible/status")
async def bible_status(request: Request):
    service = _service(request)
    if service is None:
        return _unavailable()
    manage = _from_this_pc(request)
    return {"ok": True, **await asyncio.to_thread(service.status), "live": service.live(), "manage": manage,
            "folder": str(service.library.folder) if manage else None}


@router.put("/bible/settings")
async def bible_settings(request: Request, body: dict = Body(...)):
    service = _service(request)
    if service is None:
        return _unavailable()
    try:
        status = await asyncio.to_thread(service.save_settings, body if isinstance(body, dict) else {})
    except BibleError as exc:
        return fail(str(exc), 400)
    obs_status = getattr(request.app.state, "obs_status", None)
    if obs_status is not None:
        obs_status.invalidate()   # the keys' live colours follow the source in use
    if service.pages:   # the page size changed: page again, same passage
        try:
            await service.show(service.value, service.source_row)
        except BibleError:
            pass
    return {"ok": True, **status}


@router.get("/bible/lookup")
async def bible_lookup(request: Request, ref: str = "", layout: Optional[str] = None):
    """Preview: the pages of a reference, nothing goes live."""
    service = _service(request)
    if service is None:
        return _unavailable()
    try:
        return {"ok": True, **await service.lookup(ref, layout)}
    except BibleError as exc:
        return fail(str(exc), 400)


@router.get("/bible/books")
async def bible_books(request: Request):
    """The book picker: the books of the translation in use, each with its
    genre, testament and verse counts per chapter."""
    service = _service(request)
    if service is None:
        return _unavailable()
    try:
        return {"ok": True, **await asyncio.to_thread(service.books)}
    except BibleError as exc:
        return fail(str(exc), 404)


@router.post("/bible/show")
async def bible_show(request: Request, body: dict = Body(...)):
    """{"ref": "Joh 3,16-18"}: this passage goes live at its first page."""
    service = _service(request)
    if service is None:
        return _unavailable()
    ref = body.get("ref") if isinstance(body, dict) else None
    if not isinstance(ref, str) or not ref.strip():
        return fail("ref is required", 400)
    try:
        await service.show(ref)
    except BibleError as exc:
        return fail(str(exc), 400)
    # The Bibeltext keys that show the passage follow (their first page).
    failures = await send_screens(request)
    live = service.live()
    return {"ok": True, **live, **({"screen_failures": failures} if failures else {})}


@router.post("/bible/page")
async def bible_page(request: Request, body: dict = Body(...)):
    """{"delta": 1} / {"delta": -1} / {"index": 3}."""
    service = _service(request)
    if service is None:
        return _unavailable()
    body = body if isinstance(body, dict) else {}
    delta, index = body.get("delta", 0), body.get("index")
    if not isinstance(delta, int) or isinstance(delta, bool) or (index is not None and (
            not isinstance(index, int) or isinstance(index, bool))):
        return fail("delta / index must be whole numbers", 400)
    try:
        live = service.turn(delta, index)
    except BibleError as exc:
        return fail(str(exc), 409)
    failures = await send_screens(request)
    return {"ok": True, **live, **({"screen_failures": failures} if failures else {})}


@router.post("/bible/clear")
async def bible_clear(request: Request):
    service = _service(request)
    if service is None:
        return _unavailable()
    screens = list(service.screens)
    live = service.clear()
    await send_screens(request, screens, hide=True)
    return {"ok": True, **live}


@router.get("/bible/live")
async def bible_live(request: Request, after: Optional[int] = None):
    """The live page. With ?after=<version>: answers once something changed
    (or after a few seconds), so the OBS overlay follows at once."""
    service = _service(request)
    if service is None:
        return _unavailable()
    if after is None:
        return {"ok": True, **service.live()}
    return {"ok": True, **await service.wait(after)}


# -- translations -------------------------------------------------------------------

@router.get("/bible/translations")
async def bible_translations(request: Request):
    service = _service(request)
    if service is None:
        return _unavailable()
    return {"ok": True, "translations": await asyncio.to_thread(service.library.list)}


_MANAGE_ONLY_HERE = "Übersetzungen nur am Dienst-PC selbst verwalten (Browser dort öffnen)"


@router.post("/bible/translations/import")
async def bible_import(request: Request, filename: str, id: str = "", name: str = "", abbreviation: str = "",
                       license: str = ""):
    """The file itself as the body (application/octet-stream).

    Whole translations: one .json (our format, e.g. from
    tools/convert_bibleshow.py) or several .json in a .zip; id, name ...
    come from the files. Texts: .zip (USFM or VPL inside), .usfm, .xml
    (Zefania) or .txt (VPL), with the id given here. Only from the PC the
    service runs on (Bible texts are licensed for that PC)."""
    service = _service(request)
    if service is None:
        return _unavailable()
    if not _from_this_pc(request):
        return fail(_MANAGE_ONLY_HERE, 403)
    length = request.headers.get("content-length")
    if length is not None and (not length.isdigit() or int(length) > MAX_IMPORT_BYTES):
        return fail("Datei ist zu groß", 413)
    data = await request.body()
    if len(data) > MAX_IMPORT_BYTES:
        return fail("Datei ist zu groß", 413)
    try:
        whole = await asyncio.to_thread(import_translations, filename, data)
        if not whole:
            if not TRANSLATION_ID_RE.match(id):
                return fail("id: a-z, 0-9, - und _ (z. B. sch2000)", 400)
            books = await asyncio.to_thread(import_file, filename, data)
            whole = [{"id": id, "name": name.strip()[:80] or id, "abbreviation": abbreviation.strip()[:20],
                      "license": license.strip()[:200], "source": filename[:200], "books": books}]
        installed = [await asyncio.to_thread(service.library.save, data) for data in whole]
    except BibleError as exc:
        return fail(str(exc), 400)
    if not installed:
        return fail("Keine Übersetzung in der Datei gefunden", 400)
    service.translation_changed()
    obs_status = getattr(request.app.state, "obs_status", None)
    if obs_status is not None:
        obs_status.invalidate()
    return {"ok": True, "translation": installed[0], "translations": installed}


@router.delete("/bible/translations/{translation_id}")
async def bible_delete(translation_id: str, request: Request):
    service = _service(request)
    if service is None:
        return _unavailable()
    if not _from_this_pc(request):
        return fail(_MANAGE_ONLY_HERE, 403)
    try:
        await asyncio.to_thread(service.library.delete, translation_id)
        if service.settings.get("translation") == translation_id:
            await asyncio.to_thread(service.save_settings, {"translation": None})
    except BibleError as exc:
        return fail(str(exc), 404)
    service.translation_changed()
    return {"ok": True}


# -- OBS ------------------------------------------------------------------------------

def _obs(request_type: str, data: Optional[dict]):
    # Through the module: tests and tools/run_local_test.py swap OBS for a fake.
    return native_controls._obs_batch(native_controls.OBS_HOST, native_controls.OBS_PORT, [(request_type, data)])[0]


def _on_air_scenes() -> List[str]:
    """The scenes the catalog keys put on air: never left out by "OBS
    einrichten" as helper scenes, even when nested in another scene."""
    return sorted({button["native_action"]["scene"] for button in COMPANION_BUTTONS
                   if button.get("native_action", {}).get("type") in ("obs-live", "obs-scene")})


@router.get("/bible/obs-setup")
async def bible_obs_plan(request: Request):
    """What "OBS einrichten" would do (nothing is changed)."""
    try:
        plan = await asyncio.to_thread(obs_setup.plan, _obs, request.app.state.cfg.server.port, _on_air_scenes())
    except NativeControlError as exc:
        return fail(f"OBS nicht erreichbar: {exc}", 503)
    return {"ok": True, **plan}


@router.post("/bible/obs-setup")
async def bible_obs_apply(request: Request, body: dict = Body(default_factory=dict)):
    """Carry out the plan GET showed ({"plan": its "id"}), only on this PC: the
    browser source "Bibel (Mixer)", hidden, in every scene (app/bible/obs_setup.py)."""
    if not _from_this_pc(request):
        return fail("OBS nur am Dienst-PC selbst einrichten (Browser dort öffnen)", 403)
    confirmed = body.get("plan") if isinstance(body, dict) else None
    if not isinstance(confirmed, str) or not confirmed:
        return fail("Erst „OBS einrichten…“ prüfen, dann bestätigen", 400)
    try:
        done = await asyncio.to_thread(obs_setup.apply, _obs, request.app.state.cfg.server.port,
                                       confirmed, _on_air_scenes())
    except NativeControlError as exc:
        return fail(f"OBS nicht erreichbar: {exc}", 503)
    except obs_setup.PlanChanged as exc:
        return fail(str(exc), 409, plan=exc.plan)
    except obs_setup.SetupError as exc:
        return fail(str(exc), 502)
    log.info("Bible overlay set up in OBS: %s", "; ".join(step["text"] for step in done["steps"]) or "nothing to do")
    obs_status = getattr(request.app.state, "obs_status", None)
    if obs_status is not None:
        obs_status.invalidate()
    return {"ok": True, **done}


# -- display agent screens --------------------------------------------------------------

def _screen_style(request: Request) -> dict:
    """The look of the song lyrics (Lieder settings), so verses and songs match."""
    settings = getattr(getattr(request.app.state, "songs", None), "settings", None)
    if settings is None:
        return dict(_SCREEN_STYLE)
    style = {"font": settings.font, "font_size": settings.font_size,
             "text_color": settings.text_color, "background_color": settings.background_color}
    if settings.text_align != "center":  # "align" only when needed: an older agent does not take it
        style["align"] = settings.text_align
    return style


async def show_on_screen(request: Request, profile, page: Optional[dict], hide: bool = False):
    """One page in the song window of a Desktop key's PC and monitor."""
    state = request.app.state
    if hide or page is None:
        payload = {"action": "hide"}
    else:
        service = _service(request)
        numbers = service.settings.get("numbers", True) if service is not None else True
        payload = {"action": "show", "monitor": profile.monitor, "fullscreen": profile.fullscreen,
                   "style": _screen_style(request), "text": page_text(page, numbers)[:8000],
                   "title": page["label"], "copyright": service.translation_name if service is not None else ""}
    try:
        answer = await display_agent.call(state.cfg.desktop_display, profile.target_ip, "/song", payload,
                                          timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
    except display_agent.AgentError as exc:
        return {"ok": False, "reason": f"Bibelanzeige: {exc}"}, 503
    return {**answer, "ok": True}, 200


async def send_screens(request: Request, screens: Optional[List[str]] = None, hide: bool = False) -> List[str]:
    """The current page on every screen that shows the passage; the failures."""
    service = _service(request)
    if service is None:
        return []
    profiles = request.app.state.cfg.desktop_display.profiles
    failures = []
    for profile_id in screens if screens is not None else service.screens:
        profile = profiles.get(profile_id)
        if profile is None:
            continue
        result, status = await show_on_screen(request, profile, service.current(), hide=hide)
        if status != 200:
            failures.append(f"{profile.title}: {result.get('reason')}")
    return failures


async def show_key(request: Request, profile_id: str):
    """A Bibeltext Desktop key (path "bible:", app/profile_kind.py): the live
    page in the song window of its PC and monitor. From then on it follows
    the Bibel panel and program rows (paging, a new passage, clearing) until
    its stop key or a program row without a passage."""
    service = _service(request)
    if service is None:
        return {"ok": False, "reason": "Bibelanzeige nicht verfügbar"}, 503
    profile = request.app.state.cfg.desktop_display.profiles.get(profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    page = service.current()
    if page is None:
        return {"ok": False, "reason": "Erst eine Bibelstelle wählen (Bibel)"}, 409
    result, status = await show_on_screen(request, profile, page)
    if status == 200 and profile_id not in service.screens:
        service.screens = [*service.screens, profile_id]
    return result, status


async def close_key(request_state, profile_id: str):
    """A Bibeltext key's stop: its song window hides, and it no longer follows
    the passage."""
    service = getattr(request_state, "bible", None)
    profile = request_state.cfg.desktop_display.profiles.get(profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    if service is not None and profile_id in service.screens:
        service.screens = [screen for screen in service.screens if screen != profile_id]
    try:
        answer = await display_agent.call(request_state.cfg.desktop_display, profile.target_ip, "/song",
                                          {"action": "hide"}, timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
    except display_agent.AgentError as exc:
        return {"ok": False, "profile": profile_id, "reason": f"Bibelanzeige: {exc}"}, 503
    log.info("Bibeltext key %s closed on %s", profile_id, profile.target_ip)
    return {**answer, "ok": True, "profile": profile_id}, 200
