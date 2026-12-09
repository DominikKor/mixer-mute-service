"""Bible display routes (app/bible/): the Bibel panel, the OBS overlay page
(static/overlay/bible.html, long-polls GET /bible/live) and the display
agent screens that show the same page."""

from __future__ import annotations

import asyncio
import logging
from typing import Dict, Iterable, List, Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from .. import display_agent
from ..bible import obs_setup
from ..bible import outputs as bible_outputs
from ..config import MAX_DESKTOP_MONITORS
from ..profile_kind import is_bible
from ..bible.errors import BibleError
from ..bible.pages import page_text
from ..bible.store import MAX_IMPORT_BYTES, TRANSLATION_ID_RE, import_file, import_translations
from ..companion_buttons import BIBLE_LIVE_ID, COMPANION_BUTTONS, COMPANION_BUTTONS_BY_ID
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
    state = request.app.state
    problems: List[str] = []
    profiles = state.cfg.desktop_display.profiles
    hide = [profiles[p].target_ip for p in service.screens if p in profiles]   # the Bibeltext keys' PCs
    if service.on_air:   # off on every output (OBS too: the key turns grey, the projector comes back)
        answer, _status = await set_live(state, BIBLE_LIVE_ID, {**_live_action(), "set": False})
        problems += [answer["reason"]] if not answer.get("ok") else ([answer["warning"]] if answer.get("warning") else [])
    else:
        hide += [o["ip"] for o in bible_outputs.screens(service.outputs())]
    service.clear()
    problems += _problems(await push_screens(state, hide=hide))
    return {"ok": True, **service.live(), **({"screen_failures": problems} if problems else {})}


@router.post("/bible/hide")
async def bible_hide(request: Request):
    """The Bible text off on every output (OBS and the monitors), the
    passage stays: the stop next to a program row's verse keys. The same as
    "Bibeltext live" set to hidden."""
    service = _service(request)
    if service is None:
        return _unavailable()
    if service.overlay_mode() != "mixer":   # BibleShow: OBS only, through the key
        from ..actions import press_native  # actions imports this module
        result, status = await press_native(request, BIBLE_LIVE_ID, {**_live_action(), "set": False})
    else:
        result, status = await set_live(request.app.state, BIBLE_LIVE_ID, {**_live_action(), "set": False})
    return JSONResponse({**result, **service.live(), "ok": result.get("ok", False)}, status_code=status)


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


# -- outputs: OBS and display agent monitors ---------------------------------------------
#
# "Bibeltext live" shows the passage on every output of the Bibel settings
# (app/bible/outputs.py): OBS (the source in the scene on air, through the
# key's own OBS action) and monitors of PCs with the display agent. Each
# output is tried on its own; the others show the text all the same.
#
# A PC gets one call for all its monitors (POST /bible: a window per monitor,
# full screen or a band at the bottom over what the monitor shows). An agent
# from before that refuses it (400): the song window shows the page full
# screen on its first monitor instead, and the answer says to update it.
#
# Bibeltext Desktop keys (path "bible:") are extra monitors on top of the
# outputs: a key shows the live page on its PC and monitor (in the form that
# monitor has as an output, else full screen) whether or not "Bibeltext
# live" is on, follows paging and new passages, and its stop takes it away.

OLD_AGENT = (400, 404)    # an agent from before /bible: unknown path or fields


def _live_action() -> dict:
    """The "Bibeltext live" key's catalog action."""
    return dict(COMPANION_BUTTONS_BY_ID[BIBLE_LIVE_ID]["native_action"])


def _screen_style(state) -> dict:
    """The look of the song lyrics (Lieder settings), so verses and songs match."""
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
    if service.current() is None:
        return wanted
    modes = {(o["ip"], o["monitor"]): o["mode"] for o in bible_outputs.screens(service.outputs())}

    def add(ip: str, monitor: int, mode: str) -> None:
        monitors = wanted.setdefault(ip, [])
        if all(entry["monitor"] != monitor for entry in monitors):
            monitors.append({"monitor": monitor, "band": mode == "lower"})

    if service.on_air:
        for (ip, monitor), mode in modes.items():
            add(ip, monitor, mode)
    profiles = state.cfg.desktop_display.profiles
    for profile_id in service.screens:
        profile = profiles.get(profile_id)
        for monitor in (profile.monitors or [profile.monitor]) if profile is not None else ():
            add(profile.target_ip, monitor, modes.get((profile.target_ip, monitor), "full"))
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


async def _show_on_pc(state, service, ip: str, monitors: List[dict], name: str) -> dict:
    """The current page on these monitors of one PC: {"ok", "reason"?, "warning"?}."""
    page = service.current()
    numbers = service.settings.get("numbers", True)
    base = {"style": _screen_style(state), "text": page_text(page, numbers)[:8000],
            "title": page["label"][:200], "copyright": (service.translation_name or "")[:200]}
    display = state.cfg.desktop_display
    try:
        await display_agent.call(display, ip, "/bible", {"action": "show", "screens": monitors, **base},
                                 timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
        service.agent_shown[ip] = "bible"
        return {"ok": True}
    except display_agent.AgentError as exc:
        if exc.agent_status not in OLD_AGENT:
            return {"ok": False, "reason": f"{name}: {_reason(exc)}"}
    # An agent from before /bible: the song window, full screen, one monitor.
    first = next((m for m in monitors if not m["band"]), monitors[0])
    try:
        await display_agent.call(display, ip, "/song",
                                 {"action": "show", "monitor": first["monitor"], "fullscreen": True, **base},
                                 timeout=display_agent.AUDIO_TIMEOUT_SECONDS)
    except display_agent.AgentError as exc:
        return {"ok": False, "reason": f"{name}: {_reason(exc)}"}
    service.agent_shown[ip] = "song"
    result = {"ok": True}
    if len(monitors) > 1 or first["band"]:
        log.warning("Agent %s has no Bible windows: full screen on monitor %s only", ip, first["monitor"])
        result["warning"] = (f"{name}: Display Service zu alt für Bauchbinde und mehrere Monitore – nur Vollbild "
                             f"auf Monitor {first['monitor']} (bitte über UPDATE aktualisieren)")
    return result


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
    the PCs ``hide`` names and that show nothing now are hidden (a PC that
    is no longer driven, such as the last row's Bibeltext key, keeps its
    page). ``only``: just these PCs. All PCs at once; PC -> its result
    ("hidden": True for a PC that was hidden)."""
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

    results = await asyncio.gather(*(
        _show_on_pc(state, service, ip, wanted[ip], names.get(ip, ip)) if ip in wanted else hide_pc(ip)
        for ip in targets))
    return dict(zip(targets, results))


def _problems(results: Dict[str, dict]) -> List[str]:
    return [r.get("reason") or r.get("warning") for r in results.values() if not r["ok"] or r.get("warning")]


async def send_screens(request: Request, screens: Optional[List[str]] = None, hide: bool = False) -> List[str]:
    """The current page on every monitor that shows the passage; the problems."""
    return _problems(await push_screens(request.app.state))


async def set_live(state, button_id: str, action: dict):
    """"Bibeltext live" (its key, the step "@bible", a program row's verse
    key): the passage shown (or hidden) on all outputs. OBS through the key's
    own action (the scene on air, never a cut), the monitors through their
    agents. ``action["set"]``: show / hide; without it the key toggles (OBS
    tells whether it shows, else the last state). Best effort: ok while one
    output did it; every failure is in the answer."""
    service = getattr(state, "bible", None)
    outputs = service.outputs()
    obs, screens = bible_outputs.obs_output(outputs), bible_outputs.screens(outputs)
    wanted = action.get("set") if isinstance(action.get("set"), bool) else None
    report: List[dict] = []
    result: dict = {"button": button_id}
    shown: Optional[bool] = wanted
    obs_ok = False
    if obs is not None:
        # The projector hides while the text shows on the stream only when
        # no monitor shows the text (it may be the projector's).
        obs_action = {**action, "hide_beamer_while_shown": bool(action.get("hide_beamer_while_shown")) and not screens}
        try:
            native = await state.native_controls.press(obs_action)
        except NativeControlError as exc:
            report.append({"output": "OBS", "ok": False, "reason": str(exc)})
        else:
            obs_ok = True
            shown = native.get("shown", shown)
            result.update({k: v for k, v in native.items() if k in ("scene", "warning")})
            report.append({"output": "OBS", "ok": True})
        finally:
            obs_status = getattr(state, "obs_status", None)
            if obs_status is not None:
                obs_status.invalidate()
    if shown is None:
        shown = not service.on_air
    if shown and service.current() is None:
        if not obs_ok:
            return {"ok": False, **result, "reason": "Erst eine Bibelstelle wählen (Bibel)"}, 409
        shown = False
    if not screens and obs is None:
        return {"ok": False, **result, "reason": "Keine Ausgabe gewählt (Bibel → Einstellungen → Ausgaben)"}, 409
    was = service.on_air
    service.set_on_air(shown)
    names = await _pc_names(state)
    screen_ips = {o["ip"] for o in screens}
    pcs = await push_screens(state, hide=screen_ips if not shown else ())
    for ip, outcome in pcs.items():
        report.append({"output": names.get(ip, ip), **outcome})
    # Showing counts where the text shows (a PC hidden on the way does not).
    counted = [entry for entry in report if not (shown and entry.get("hidden"))]
    if not any(entry["ok"] for entry in counted):
        service.set_on_air(was)   # nothing changed anywhere
    problems = [entry.get("reason") or entry.get("warning") for entry in report
                if not entry["ok"] or entry.get("warning")]
    if not any(entry["ok"] for entry in counted):
        return {"ok": False, **result, "shown": shown, "outputs": report,
                "reason": "; ".join(problems) or "Keine Ausgabe erreicht"}, 503
    if problems:
        result["warning"] = "; ".join(p for p in [result.get("warning"), *problems] if p)
    return {"ok": True, **result, "shown": shown, "outputs": report}, 200


def log_key_fullscreen(profiles: dict) -> List[str]:
    """Bibeltext keys saved with "Vollbild" off: that switch is gone, each
    monitor shows the page as its Bible output says (Bauchbinde or Vollbild,
    else Vollbild). The stored value stays and is ignored; said once per
    start. Returns those key IDs."""
    ignored = [pid for pid, profile in profiles.items()
               if is_bible(getattr(profile, "path", "")) and getattr(profile, "fullscreen", True) is False]
    for pid in ignored:
        log.info("Bibeltext key %s: its stored Vollbild=off is ignored; the Bible outputs (Bauchbinde / "
                 "Vollbild per monitor) decide", pid)
    return ignored


def add_key_monitors(state, profile_ids: List[str]) -> int:
    """Bibeltext keys that were steps of program rows became the one Bible
    step: their monitors become Bible outputs (Vollbild, as they showed it),
    so a row still shows its passage there. Monitors already outputs stay
    as they are. Returns how many were added (logged)."""
    service = getattr(state, "bible", None)
    if service is None:
        return 0
    profiles = state.cfg.desktop_display.profiles
    outputs = service.outputs()
    taken = {(o["ip"], o["monitor"]) for o in bible_outputs.screens(outputs)}
    added = []
    for profile_id in profile_ids:
        profile = profiles.get(profile_id)
        for monitor in (profile.monitors or [profile.monitor]) if profile is not None else ():
            if (profile.target_ip, monitor) not in taken and 1 <= monitor <= MAX_DESKTOP_MONITORS:
                taken.add((profile.target_ip, monitor))
                added.append({"kind": bible_outputs.SCREEN, "ip": profile.target_ip, "monitor": monitor, "mode": "full"})
                log.info("Bibeltext key %s: monitor %s on %s is now a Bible output (Vollbild)",
                         profile_id, monitor, profile.target_ip)
    if added:
        try:
            service.save_settings({"outputs": [*outputs, *added]})
        except (BibleError, OSError) as exc:
            log.error("Bible outputs of the Bibeltext keys not saved: %s", exc)
            return 0
    return len(added)


async def show_key(request: Request, profile_id: str):
    """A Bibeltext Desktop key (path "bible:", app/profile_kind.py): the live
    page on its PC and monitor. From then on it follows the Bibel panel and
    program rows (paging, a new passage, clearing) until its stop key or a
    program row without a passage."""
    service = _service(request)
    if service is None:
        return {"ok": False, "reason": "Bibelanzeige nicht verfügbar"}, 503
    state = request.app.state
    profile = state.cfg.desktop_display.profiles.get(profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    if service.current() is None:
        return {"ok": False, "reason": "Erst eine Bibelstelle wählen (Bibel)"}, 409
    before = list(service.screens)
    if profile_id not in service.screens:
        service.screens = [*service.screens, profile_id]
    outcome = (await push_screens(state, only={profile.target_ip})).get(profile.target_ip, {"ok": True})
    if not outcome["ok"]:
        service.screens = before
        return {"ok": False, "reason": f"Bibelanzeige: {outcome['reason']}"}, 503
    return {k: v for k, v in outcome.items() if k != "ok"} | {"ok": True}, 200


async def close_key(request_state, profile_id: str):
    """A Bibeltext key's stop: its monitor no longer shows the passage (the
    PC's other Bible monitors stay), and it no longer follows it."""
    service = getattr(request_state, "bible", None)
    profile = request_state.cfg.desktop_display.profiles.get(profile_id)
    if profile is None:
        return {"ok": False, "reason": "unknown desktop profile"}, 404
    if service is None:
        return {"ok": True, "profile": profile_id}, 200
    if profile_id in service.screens:
        service.screens = [screen for screen in service.screens if screen != profile_id]
    ip = profile.target_ip
    outcome = (await push_screens(request_state, only={ip}, hide=[ip])).get(ip, {"ok": True})
    if not outcome["ok"]:
        return {"ok": False, "profile": profile_id, "reason": f"Bibelanzeige: {outcome['reason']}"}, 503
    log.info("Bibeltext key %s closed on %s", profile_id, ip)
    return {"ok": True, "profile": profile_id}, 200
