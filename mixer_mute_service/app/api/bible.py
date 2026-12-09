"""Bible display routes (app/bible/): the Bibel panel, the OBS overlay page
(static/overlay/bible.html, long-polls GET /bible/live) and the display
agent screens that show the same page."""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, Iterable, List, Optional, Tuple

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from .. import display_agent
from ..bible import obs_setup
from ..bible import service as bible_service
from ..bible import outputs as bible_outputs
from ..config import MAX_DESKTOP_MONITORS
from ..profile_kind import is_bible
from ..bible.errors import BibleError
from ..bible.pages import page_text
from ..bible.store import MAX_IMPORT_BYTES, TRANSLATION_ID_RE, import_file, import_translations
from ..companion_buttons import COMPANION_BUTTONS
from ..file_actions import _from_this_pc
from .. import native_controls, program_steps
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
    before = {o["ip"] for o in bible_outputs.screens(service.outputs())}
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
    # Monitors added or taken away while the text is live: they follow.
    problems = _problems(await push_screens(request.app.state, hide=before)) if service.on_air else []
    return {"ok": True, **status, **({"screen_failures": problems} if problems else {})}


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


def _answer(service, result: dict, status: int) -> JSONResponse:
    return JSONResponse({**service.live(), **result}, status_code=status)


@router.post("/bible/show")
async def bible_show(request: Request, body: dict = Body(...)):
    """{"ref": "Joh 3,16-18"}: this passage is shown at once (its first page)
    on every output that is on; it replaces the one shown."""
    service = _service(request)
    if service is None:
        return _unavailable()
    ref = body.get("ref") if isinstance(body, dict) else None
    if not isinstance(ref, str) or not ref.strip():
        return fail("ref is required", 400)
    async with service.lock:
        try:
            await service.show(ref)
        except BibleError as exc:
            return fail(str(exc), 400)
        result, status = await _apply_live(request.app.state, service, True)
    return _answer(service, result, status)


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
    async with service.lock:
        try:
            live = service.turn(delta, index)
        except BibleError as exc:
            return fail(str(exc), 409)
        failures = await send_screens(request)
    return {"ok": True, **live, **({"screen_failures": failures} if failures else {})}


@router.post("/bible/hide")
async def bible_hide(request: Request):
    """"Ausblenden": off on every output (OBS and the monitors); the passage
    stays for "Bibel ein/aus" and paging."""
    service = _service(request)
    if service is None:
        return _unavailable()
    result, status = await apply_live(request.app.state, False)
    return _answer(service, result, status)


@router.post("/bible/toggle")
async def bible_toggle(request: Request):
    """"Bibel ein/aus" (Companion): the last chosen passage shown, or hidden."""
    service = _service(request)
    if service is None:
        return _unavailable()
    result, status = await apply_live(request.app.state, None)
    return _answer(service, result, status)


@router.post("/bible/output")
async def bible_output(request: Request, body: dict = Body(...)):
    """{"key": "obs" | "<ip>:<monitor>", "on": false}: an output left out for
    the moment (or back); not saved."""
    service = _service(request)
    if service is None:
        return _unavailable()
    key, on = (body.get("key"), body.get("on")) if isinstance(body, dict) else (None, None)
    if not isinstance(key, str) or not isinstance(on, bool):
        return fail("key and on are required", 400)
    result, status = await set_off(request.app.state, key, not on)
    return _answer(service, result, status)


@router.post("/bible/clear")
async def bible_clear(request: Request):
    """No passage any more (hidden everywhere first)."""
    service = _service(request)
    if service is None:
        return _unavailable()
    problems: List[str] = []
    if service.on_air:
        answer, _status = await apply_live(request.app.state, False)
        problems += [answer.get("reason") or answer.get("warning")] if not answer.get("ok") or answer.get("warning") else []
    service.clear()
    return {"ok": True, **service.live(), **({"screen_failures": problems} if problems else {})}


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
    service = _service(request)
    if service is not None:
        service.remember(OBS_ITEMS_ON)   # every item enabled now
    log.info("Bible overlay set up in OBS: %s", "; ".join(step["text"] for step in done["steps"]) or "nothing to do")
    obs_status = getattr(request.app.state, "obs_status", None)
    if obs_status is not None:
        obs_status.invalidate()
    return {"ok": True, **done}


# -- outputs: OBS and display agent monitors ---------------------------------------------
#
# Two states only: nothing shown, or one passage shown on every output of
# the Bibel settings (app/bible/outputs.py) that is not switched off for the
# moment (the chips of the live bar). Choosing a passage shows it.
#
# OBS: the browser source "Bibel (Mixer)" stays enabled in every scene; our
# overlay page shows the passage or is transparent (GET /bible/live "obs").
# Nothing in OBS is switched, so studio mode (its program is a copy of the
# scene: a switched item would show only in the preview until the next
# transition) and the preview do not matter. Showing checks that the scene
# on air has the source, enabled; items hidden by the old "Bibeltext live"
# key are enabled once (logged). With BibleShow (no translation) its source
# is still switched in the scene on air.
#
# A PC gets one call for all its monitors (POST /bible: a window per monitor,
# the overlay's look, full screen or the lower card). An agent from before
# that refuses it (400/404): the song window shows the page full screen on
# its first monitor instead, and the answer says to update it.

OLD_AGENT = (400, 404)    # an agent from before /bible: unknown path or fields
OBS_ITEMS_ON = "obs_items_on"   # bible settings: the hidden items were enabled once


def _screen_style(state) -> dict:
    """The look of the song lyrics: only for an agent from before /bible."""
    settings = getattr(getattr(state, "songs", None), "settings", None)
    if settings is None:
        return dict(_SCREEN_STYLE)
    style = {"font": settings.font, "font_size": settings.font_size,
             "text_color": settings.text_color, "background_color": settings.background_color}
    if settings.text_align != "center":  # "align" only when needed: an older agent does not take it
        style["align"] = settings.text_align
    return style


def _wanted(state, service) -> Dict[str, List[dict]]:
    """PC -> its monitors that show the page: [{"monitor", "band"}]."""
    wanted: Dict[str, List[dict]] = {}
    if service.current() is None or not service.on_air:
        return wanted
    for output in bible_outputs.screens(service.outputs()):
        if bible_outputs.key(output) in service.off:
            continue
        monitors = wanted.setdefault(output["ip"], [])
        if all(entry["monitor"] != output["monitor"] for entry in monitors):
            monitors.append({"monitor": output["monitor"], "band": output["mode"] == "lower"})
    return wanted


async def _pc_names(state) -> Dict[str, str]:
    store = getattr(state, "target_pcs", None)
    try:
        return {pc["ip"]: pc["name"] for pc in await store.get()} if store is not None else {}
    except Exception:  # noqa: BLE001 - names are nice to have
        return {}


def _reason(exc: display_agent.AgentError) -> str:
    body = exc.body if isinstance(getattr(exc, "body", None), dict) else {}
    return str(body.get("reason") or exc)


def agent_page(service) -> dict:
    """The page as the agent draws it (the overlay's look: numbers, marks)."""
    page = service.current()
    following = service.pages[service.page + 1] if service.page + 1 < len(service.pages) else None
    more = bool(following and following.get("verses") and following["verses"][0].get("cont")
                and following.get("reference") == page.get("reference"))
    return {"label": str(page["label"])[:200], "part": int(page.get("part") or 1),
            "parts": int(page.get("parts") or 1), "translation": (service.translation_name or "")[:40],
            "numbers": bool(service.settings.get("numbers", True)), "more": more,
            "verses": [{"n": v.get("n") if isinstance(v.get("n"), int) else None, "text": str(v.get("text", ""))[:2000],
                        "cont": bool(v.get("cont"))} for v in page["verses"][:60]]}


AGENT_FEATURE = "bible"
# One PC or OBS that hangs never holds up the other outputs for longer.
PC_TIMEOUT_SECONDS = display_agent.AUDIO_TIMEOUT_SECONDS + 2
OBS_TIMEOUT_SECONDS = 6.0   # desktop_agent/show_image_agent.py FEATURES


async def _agent_lacks_bible(state, ip: str) -> bool:
    """The agent at ip does not name "bible" in its features (its /info):
    an older one. One that cannot be asked counts as able (the show then
    fails as any other would)."""
    from types import SimpleNamespace
    from .. import agent_features
    shim = SimpleNamespace(app=SimpleNamespace(state=state), client=None)   # missing_reason reads app.state
    try:
        return await agent_features.missing_reason(shim, ip, AGENT_FEATURE) is not None
    except Exception:  # noqa: BLE001 - asking is best effort
        log.debug("Features of the agent on %s not asked", ip, exc_info=True)
        return False


async def _show_on_pc(state, service, ip: str, monitors: List[dict], name: str) -> dict:
    """The current page on these monitors of one PC: {"ok", "reason"?, "warning"?}."""
    page = service.current()
    display = state.cfg.desktop_display
    if not await _agent_lacks_bible(state, ip):
        try:
            await display_agent.call(display, ip, "/bible",
                                     {"action": "show", "screens": monitors, "page": agent_page(service)},
                                     timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
            service.agent_shown[ip] = "bible"
            return {"ok": True}
        except display_agent.AgentError as exc:
            return {"ok": False, "reason": f"{name}: {_reason(exc)}"}
    # An agent from before /bible (no "bible" feature): the song window, full screen, one monitor.
    first = next((m for m in monitors if not m["band"]), monitors[0])
    numbers = service.settings.get("numbers", True)
    base = {"style": _screen_style(state), "text": page_text(page, numbers)[:8000],
            "title": page["label"][:200], "copyright": (service.translation_name or "")[:200]}
    try:
        await display_agent.call(display, ip, "/song",
                                 {"action": "show", "monitor": first["monitor"], "fullscreen": True, **base},
                                 timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
    except display_agent.AgentError as exc:
        return {"ok": False, "reason": f"{name}: {_reason(exc)}"}
    service.agent_shown[ip] = "song"
    log.warning("Agent %s has no Bible windows: song window, full screen on monitor %s", ip, first["monitor"])
    return {"ok": True, "warning": f"{name}: Display Service zu alt für das Bibel-Aussehen – nur als Liedtext im "
                                   f"Vollbild auf Monitor {first['monitor']} (bitte über UPDATE aktualisieren)"}


async def _hide_on_pc(state, service, ip: str, name: str) -> dict:
    display = state.cfg.desktop_display
    how = service.agent_shown.pop(ip, "bible")
    try:
        if how == "bible":
            try:
                await display_agent.call(display, ip, "/bible", {"action": "hide"},
                                         timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
                return {"ok": True}
            except display_agent.AgentError as exc:
                if exc.agent_status not in OLD_AGENT:
                    raise
        await display_agent.call(display, ip, "/song", {"action": "hide"}, timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
        return {"ok": True}
    except display_agent.AgentError as exc:
        return {"ok": False, "reason": f"{name}: {_reason(exc)}"}


async def push_screens(state, only: Optional[set] = None, hide: Iterable[str] = ()) -> Dict[str, dict]:
    """Every PC shows what it should now: the live page on its monitors;
    the PCs ``hide`` names that show nothing now are hidden. ``only``: just
    these PCs. All PCs at once; PC -> its result ("hidden": True for a PC
    that was hidden)."""
    service = getattr(state, "bible", None)
    if service is None:
        return {}
    wanted = _wanted(state, service)
    hidden = set(hide) - set(wanted)
    targets = [ip for ip in [*wanted, *sorted(hidden)] if only is None or ip in only]
    if not targets:
        return {}
    names = await _pc_names(state)

    async def hide_pc(ip: str) -> dict:
        return {**await _hide_on_pc(state, service, ip, names.get(ip, ip)), "hidden": True}

    async def bounded(ip: str) -> dict:
        job = _show_on_pc(state, service, ip, wanted[ip], names.get(ip, ip)) if ip in wanted else hide_pc(ip)
        try:
            return await asyncio.wait_for(job, PC_TIMEOUT_SECONDS)
        except asyncio.TimeoutError:
            return {"ok": False, "reason": f"{names.get(ip, ip)}: keine Antwort", **({} if ip in wanted else {"hidden": True})}

    results = await asyncio.gather(*(bounded(ip) for ip in targets))
    service.note_agents()
    return dict(zip(targets, results))


def _problems(results: Dict[str, dict]) -> List[str]:
    return [r.get("reason") or r.get("warning") for r in results.values() if not r["ok"] or r.get("warning")]


async def send_screens(request: Request, screens: Optional[List[str]] = None, hide: bool = False) -> List[str]:
    """The current page on every monitor that shows the passage; the problems."""
    return _problems(await push_screens(request.app.state))


async def hide_left_over(state) -> None:
    """Start: Bible windows the last run left open on agents (a restart or an
    update while the text showed; bible_screens.json) are closed, best
    effort; nothing is on air after a start."""
    service = getattr(state, "bible", None)
    if service is None or not service.agent_shown:
        return
    left = sorted(service.agent_shown)
    async with service.lock:
        results = await push_screens(state, hide=left)
    closed = [ip for ip, outcome in results.items() if outcome["ok"]]
    log.info("Bible windows left open by the last run closed on %s%s", ", ".join(closed) or "no PC",
             f" (not reached: {', '.join(ip for ip in left if ip not in closed)})" if len(closed) < len(left) else "")


def refresh_overlay_blocking(service, why: str) -> bool:
    """Reload our browser source in OBS ("refresh cache of current page"):
    the item is always enabled, so a page that failed to load (OBS started
    before the service, at boot) would otherwise stay broken in every scene.
    Done once per OBS connection: when OBS comes up (ObsStatus.on_up) and
    before the first show through OBS. True when reloaded; False without the
    source (nothing to reload) or in BibleShow mode. Raises
    NativeControlError when OBS does not answer (then still due)."""
    if service.overlay_mode() != "mixer":
        return False
    try:
        answer = _obs("PressInputPropertiesButton",
                      {"inputName": bible_service.MIXER_SOURCE, "propertyName": "refreshnocache"})
    except NativeControlError:
        service.overlay_fresh = False
        raise
    service.overlay_fresh = True
    if answer is not None:
        log.info("Bible overlay page reloaded in OBS (%s)", why)
    return answer is not None


async def refresh_overlay(state, why: str) -> None:
    """refresh_overlay_blocking in the background; OBS away: said in the debug log only."""
    service = getattr(state, "bible", None)
    if service is None or service.overlay_fresh:   # reloaded on this connection already
        return
    try:
        await asyncio.to_thread(refresh_overlay_blocking, service, why)
    except NativeControlError as exc:
        log.debug("Bible overlay not reloaded (%s): %s", why, exc)


def obs_went_down(state) -> None:
    """OBS stopped answering: the page is reloaded again once it is back."""
    service = getattr(state, "bible", None)
    if service is not None:
        service.overlay_fresh = False


def _obs_ready_blocking(service) -> dict:
    """Showing on OBS: the scene on air has our source, enabled. Items the
    old key left hidden are enabled once (every scene). Raises
    NativeControlError when OBS does not answer."""
    source = bible_service.MIXER_SOURCE
    if not service.overlay_fresh:
        refresh_overlay_blocking(service, "first show since OBS connected")
    program, items = native_controls.overlay_items(source)
    hidden = [scene for scene, item in items.items() if not item.get("sceneItemEnabled")]
    note = None
    if hidden and not service.settings.get(OBS_ITEMS_ON):
        answers = native_controls._obs_batch(native_controls.OBS_HOST, native_controls.OBS_PORT, [
            ("SetSceneItemEnabled", {"sceneName": scene, "sceneItemId": items[scene]["sceneItemId"],
                                     "sceneItemEnabled": True}) for scene in hidden])
        done = [scene for scene, answer in zip(hidden, answers) if answer is not None]
        log.info("Bible overlay: „%s“ enabled for good in %s (the page shows or hides the text itself now)",
                 source, ", ".join(done) or "no scene")
        if len(done) == len(hidden):
            service.remember(OBS_ITEMS_ON)
        for scene in done:
            items[scene]["sceneItemEnabled"] = True
        if done:   # OBS's studio mode keeps its copy on air until the next transition
            note = (f"OBS: „{source}“ einmalig dauerhaft eingeblendet ({', '.join(done)}); im Studiomodus "
                    "erst nach dem nächsten Übergang sichtbar")
    item = items.get(program)
    if item is None:
        return {"ok": False, "reason": f"OBS: „{program}“ hat keine Quelle „{source}“ (Bibel → OBS einrichten)"}
    if not item.get("sceneItemEnabled"):
        return {"ok": False, "reason": f"OBS: „{source}“ ist in „{program}“ ausgeblendet (Bibel → OBS einrichten)"}
    return {"ok": True, **({"warning": note} if note else {})}


async def _obs_output(state, service, shown: bool) -> dict:
    """OBS's part of showing / hiding: {"ok", "reason"?}."""
    obs_status = getattr(state, "obs_status", None)
    try:
        if service.overlay_mode() == "mixer":
            if not shown:
                return {"ok": True}   # the page goes transparent by itself
            return await asyncio.to_thread(_obs_ready_blocking, service)
        # BibleShow: its own source, switched in the scene on air. It cannot
        # stay enabled like ours: it is a capture of BibleShow's window, which
        # we do not draw and which is not transparent when empty, so it would
        # show BibleShow's window in every scene. In OBS studio mode this
        # switch reaches the program only with the next transition; with a
        # translation installed our own overlay is used (README "Bibel").
        await state.native_controls.press({"type": "obs-overlay-toggle", "scene": "@live",
                                           "source": bible_service.OVERLAY_TOKEN, "set": shown})
        return {"ok": True}
    except NativeControlError as exc:
        return {"ok": False, "reason": f"OBS: {exc}"}
    finally:
        if obs_status is not None:
            obs_status.invalidate()


async def _obs_bounded(state, service, shown: bool) -> dict:
    try:
        return await asyncio.wait_for(_obs_output(state, service, shown), OBS_TIMEOUT_SECONDS)
    except asyncio.TimeoutError:
        return {"ok": False, "reason": "OBS: keine Antwort"}


async def apply_live(state, shown: Optional[bool] = None) -> Tuple[dict, int]:
    """Show (True), hide (False) or toggle (None) the passage on every output
    that is not switched off. Best effort: ok while one output did it; every
    failure is in the answer ("outputs", "warning"). One change at a time
    (service.lock); OBS and the PCs at once, each with its time limit."""
    service = getattr(state, "bible", None)
    if service is None:
        return {"ok": False, "reason": "Bibelanzeige nicht verfügbar"}, 503
    async with service.lock:
        return await _apply_live(state, service, shown)


async def _apply_live(state, service, shown: Optional[bool]) -> Tuple[dict, int]:
    if shown is None:
        shown = not service.on_air
    # BibleShow (no translation) shows its own text: no passage of ours needed.
    if shown and service.current() is None and service.overlay_mode() == "mixer":
        return {"ok": False, "reason": "Erst eine Bibelstelle wählen (Bibel)"}, 409
    outputs = service.outputs()
    obs, screens = bible_outputs.obs_output(outputs), bible_outputs.screens(outputs)
    if shown and not [o for o in outputs if bible_outputs.key(o) not in service.off]:
        return {"ok": False, "reason": "Keine Ausgabe an (Bibel → Einstellungen → Ausgaben)"}, 409
    was = service.on_air
    service.set_on_air(shown)
    report: List[dict] = []
    use_obs = obs is not None and (bible_outputs.OBS not in service.off or not shown)

    async def nothing() -> None:
        return None
    names = await _pc_names(state)
    obs_outcome, pcs = await asyncio.gather(
        _obs_bounded(state, service, shown) if use_obs else nothing(),
        push_screens(state, hide={o["ip"] for o in screens} if not shown else ()))
    if obs_outcome is not None:
        report.append({"output": "OBS", **obs_outcome})
    for ip, outcome in pcs.items():
        report.append({"output": names.get(ip, ip), **outcome})
    # Showing counts where the text shows (a PC hidden on the way does not).
    counted = [entry for entry in report if not (shown and entry.get("hidden"))]
    problems = [entry.get("reason") or entry.get("warning") for entry in report
                if not entry["ok"] or entry.get("warning")]
    if counted and not any(entry["ok"] for entry in counted):
        if shown:
            service.set_on_air(was)   # nothing shows it anywhere
        return {"ok": False, "shown": service.on_air, "outputs": report,
                "reason": "; ".join(p for p in problems if p) or "Keine Ausgabe erreicht"}, 503
    if shown:
        service.note_shown()   # only what reached an output goes into "Zuletzt gezeigt"
    log.info("Bible text %s%s", "shown: " + (service.current() or {}).get("label", "BibleShow") if shown else "hidden",
             f" ({'; '.join(p for p in problems if p)})" if problems else "")
    result = {"ok": True, "shown": shown, "outputs": report}
    if problems:
        result["warning"] = "; ".join(p for p in problems if p)
    return result, 200


BIBLE_START_HINT = "Erste Seite – Zurück bleibt im Bibeltext (den Punkt davor mit PLAY starten)"


def bible_step_state(service, row_id: Optional[str], direction: str = "next") -> Optional[dict]:
    """What Weiter ("next") or Zurück ("back") does while the running row's
    Bible text is shown (as song_step_state does for its song). Weiter:
    {"step": "page", "page": the one it shows}, after the last page
    {"step": "hide"}. Zurück: the page before, on the first one
    {"step": "start"} (it stays there, with a hint). With "key" (sent back
    as "expected_step": a double press is refused instead of stepping
    twice). None when that text is not shown (any more): the program moves."""
    if service is None or not row_id or not service.on_air or service.source_row != row_id or service.current() is None:
        return None
    key = f"bible:{row_id}:{service.version}:{service.page}"
    count = len(service.pages)
    if direction == "back":
        if service.page > 0:
            return {"step": "page", "key": key, "page": service.page - 1, "page_count": count}
        return {"step": "start", "key": key, "page": 0, "page_count": count}
    if service.page + 1 < count:
        return {"step": "page", "key": key, "page": service.page + 1, "page_count": count}
    return {"step": "hide", "key": key, "page_count": count}


def bible_weiter_state(service, row_id: Optional[str]) -> Optional[dict]:
    return bible_step_state(service, row_id, "next")


async def bible_step(request: Request, row_id: Optional[str], direction: str = "next",
                     expected: Optional[str] = None):
    """Weiter / Zurück in the running row's Bible text: the next / previous
    page; Weiter after the last one hides it everywhere, Zurück on the first
    one stays (hint). None when the row's text is not shown (the program
    moves); 409 "program moved on" when ``expected`` names a state already
    left. A hide that fails still leaves the text "off", so the next press
    starts the next row instead of holding the program up."""
    service = getattr(request.app.state, "bible", None)
    state = bible_step_state(service, row_id, direction)
    if state is None:
        return None
    field = "weiter_step" if direction == "next" else "zurueck_step"
    view = "weiter" if direction == "next" else "zurueck"
    if expected is not None and expected != state["key"]:
        return JSONResponse({"ok": False, "reason": "program moved on", view: state}, 409)
    if state["step"] == "start":
        return {"ok": True, field: "start", "hint": BIBLE_START_HINT, "bible": service.live()}
    if state["step"] == "page":
        async with service.lock:
            service.turn(index=state["page"])
            failures = await send_screens(request)
        return {"ok": True, field: "page", "bible": service.live(),
                **({"screen_failures": failures} if failures else {})}
    result, status = await apply_live(request.app.state, False)
    log.info("Weiter: Bible text %s hidden after its last page", service.value)
    return JSONResponse({**result, "weiter_step": "hide", "bible": service.live()}, status)


async def bible_weiter(request: Request, row_id: Optional[str], expected: Optional[str] = None):
    return await bible_step(request, row_id, "next", expected)


# The running row's Bible text as a stepper of Weiter / Zurück
# (app/program_steps.py): after its song for Weiter, before it for Zurück.
program_steps.register(program_steps.FunctionStepper(
    "bible", 20,
    lambda app_state, item, direction: bible_step_state(getattr(app_state, "bible", None), item.get("id"), direction),
    lambda request, item, direction, expected: bible_step(request, item.get("id"), direction, expected)))


async def set_off(state, key: str, off: bool) -> Tuple[dict, int]:
    """An output left out for the moment, or back (a chip of the live bar);
    while a passage shows, that output follows at once."""
    service = state.bible
    known = {bible_outputs.key(o): o for o in service.outputs()}
    if key not in known:
        return {"ok": False, "reason": "unknown output"}, 404
    async with service.lock:
        service.set_off(key, off)
        result: dict = {"ok": True}
        if service.on_air:
            output = known[key]
            if output["kind"] == bible_outputs.OBS:
                if not off:
                    outcome = await _obs_bounded(state, service, True)
                    if not outcome["ok"]:
                        result["warning"] = outcome["reason"]
                elif service.overlay_mode() != "mixer":
                    await _obs_bounded(state, service, False)
            else:
                problems = _problems(await push_screens(state, only={output["ip"]}, hide=[output["ip"]]))
                if problems:
                    result["warning"] = "; ".join(problems)
    return result, 200


async def press_bible_key(state, action: dict) -> Tuple[dict, int]:
    """A catalog key: "bible-toggle" (Bibel ein/aus; an old "Bibeltext live"
    action with "set" shows / hides), "bible-page" (delta)."""
    service = getattr(state, "bible", None)
    if service is None:
        return {"ok": False, "reason": "Bibelanzeige nicht verfügbar"}, 503
    if action.get("type") == "bible-page":
        delta = action.get("delta")
        if not isinstance(delta, int) or isinstance(delta, bool):
            return {"ok": False, "reason": "invalid Bible page action"}, 400
        async with service.lock:
            try:
                service.turn(delta)
            except BibleError as exc:
                return {"ok": False, "reason": str(exc)}, 409
            problems = _problems(await push_screens(state))
        return {"ok": True, "page": service.page, **({"warning": "; ".join(problems)} if problems else {})}, 200
    wanted = action.get("set")
    return await apply_live(state, wanted if isinstance(wanted, bool) else None)


BIBLE_KEYS_BACKUP = "bibeltext_keys_backup.json"


def _backup_keys(config_path, entries: List[dict]) -> None:
    """The full entries of the Bibeltext keys about to be deleted, added to
    bibeltext_keys_backup.json next to config.yaml (config.yaml.bak only
    holds the last state). Raises OSError / ValueError when it cannot."""
    import json
    import os
    import time
    path = config_path.with_name(BIBLE_KEYS_BACKUP)
    kept = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if not isinstance(kept, list):
        raise ValueError(f"{path.name} is not a list")
    stamp = time.strftime("%Y-%m-%dT%H:%M:%S")
    kept += [{"deleted": stamp, **entry} for entry in entries]
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(kept, ensure_ascii=False, indent=2), encoding="utf-8")
    os.replace(temp, path)


def deleted_bible_keys() -> Dict[str, str]:
    """The Bibeltext keys deleted by migrate_bible_keys, {id: title}, from
    bibeltext_keys_backup.json: an old program file's step that ran one
    becomes the row step "Bibeltext" (app/program_file.py)."""
    import json
    from ..config import default_config_path
    path = default_config_path().with_name(BIBLE_KEYS_BACKUP)
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    keys = {}
    for entry in entries if isinstance(entries, list) else ():
        if isinstance(entry, dict) and isinstance(entry.get("id"), str):
            profile = entry.get("profile") if isinstance(entry.get("profile"), dict) else {}
            keys[entry["id"]] = profile.get("title") if isinstance(profile.get("title"), str) else ""
    return keys


async def migrate_bible_keys(state) -> List[str]:
    """The Bibeltext key type is gone: where the Bible text shows is set in
    the Bibel settings only. At start, each such key's PC and monitors become
    Bible outputs (Vollbild, as it showed them; a monitor already an output
    stays as it is); only a key whose outputs were saved is deleted, after
    its full entry went into bibeltext_keys_backup.json. A key whose outputs
    could not be saved (no Bible service, a refused PC address, too many
    outputs) stays, said in the log, and is tried again at the next start.
    Its row steps became the one step "Bibeltext" before (app/row_files.py).
    Returns the deleted key IDs."""
    from ..config import default_config_path
    from ..desktop_profiles import ProfileEditError, delete_profile
    profiles = state.cfg.desktop_display.profiles
    keys = [pid for pid, profile in profiles.items() if is_bible(getattr(profile, "path", ""))]
    if not keys:
        return []
    if getattr(state, "bible", None) is None:
        log.error("Bibeltext keys %s kept: the Bible display is not available, their monitors cannot become "
                  "Bible outputs (next start tries again)", ", ".join(keys))
        return []
    moved = []
    for pid in keys:
        saved = add_key_monitors(state, [pid])
        if saved is None:
            log.error("Bibeltext key %s kept: its monitors could not be saved as Bible outputs "
                      "(see above; set them in Bibel → Einstellungen → Ausgaben, next start tries again)", pid)
            continue
        moved.append(pid)
    if not moved:
        return []
    config_path = default_config_path()
    try:
        await asyncio.to_thread(_backup_keys, config_path, [
            {"id": pid, "profile": profiles[pid].model_dump(mode="json")} for pid in moved])
    except (OSError, ValueError) as exc:
        log.error("Bibeltext keys %s kept: no backup in %s (%s)", ", ".join(moved), BIBLE_KEYS_BACKUP, exc)
        return []
    deleted = []
    for pid in moved:
        try:
            cfg = await asyncio.to_thread(delete_profile, config_path, pid)
        except (ProfileEditError, OSError) as exc:
            log.error("Bibeltext key %s not deleted (it does nothing any more): %s", pid, exc)
            continue
        state.cfg.desktop_display.profiles = cfg.desktop_display.profiles
        deleted.append(pid)
        log.info("Bibeltext key %s deleted (backup in %s): its monitors are Bible outputs now "
                 "(Bibel → Einstellungen)", pid, BIBLE_KEYS_BACKUP)
    return deleted


def add_key_monitors(state, profile_ids: List[str]) -> Optional[int]:
    """Bibeltext keys (rows' steps, or the keys themselves at start): their
    monitors become Bible outputs (Vollbild, as they showed it). Monitors
    already outputs stay as they are. Returns how many were added (logged),
    None when they could not be saved (no Bible service, refused settings)."""
    service = getattr(state, "bible", None)
    if service is None:
        return None
    profiles = state.cfg.desktop_display.profiles
    outputs = service.outputs()
    taken = {(o["ip"], o["monitor"]) for o in bible_outputs.screens(outputs)}
    added = []
    for profile_id in profile_ids:
        profile = profiles.get(profile_id)
        for monitor in (profile.monitors or [profile.monitor]) if profile is not None else ():
            if (profile.target_ip, monitor) not in taken and 1 <= monitor <= MAX_DESKTOP_MONITORS:
                taken.add((profile.target_ip, monitor))
                added.append((profile_id, {"kind": bible_outputs.SCREEN, "ip": profile.target_ip, "monitor": monitor,
                                           "mode": "full"}))
    if added:
        try:
            service.save_settings({"outputs": [*outputs, *(output for _pid, output in added)]})
        except (BibleError, OSError) as exc:
            log.error("Bible outputs of the Bibeltext keys %s not saved: %s", ", ".join(profile_ids), exc)
            return None
        for profile_id, output in added:
            log.info("Bibeltext key %s: monitor %s on %s is now a Bible output (Vollbild)",
                     profile_id, output["monitor"], output["ip"])
    return len(added)
