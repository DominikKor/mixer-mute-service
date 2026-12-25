"""Media dock: what plays or is shown on the display PCs, and its keys.

Every display agent answers POST /media (desktop_agent, "media control")
with what it plays or shows: its music, its videos (mpv), its image, its
document, a file it opened in another app. The page's media dock
(js/media-dock.js) shows them at the running program row and under the
Desktop keys: the remaining time, a thin progress bar, restart, pause,
-10 s / +10 s and stop.

GET  /media                     {"ok", "media": [entry + "pc"], "pcs": {ip: state}}
POST /media/{id}/{action}       {"pc"?: ip, "seconds"?: for seek}  -> {"ok", "media": entry}
                                action: status, pause, resume, toggle, restart, seek, stop

entry (desktop_agent media_command): {"id", "kind": audio | video | image |
document | window, "title", "state": playing | paused | ended | shown |
unknown, "controls", "position", "duration", "remaining", "media_title",
"page", "pages"}. The id is the one the agent knows the start by: a Desktop
key's id, a key with another file (app/row_files.py start_id), a PC's
document ("doc-192-168-188-11"), "program-file" (an older file step).

A PC's state: "ok"; "old": its agent is from before /media (404): the page
then says "Display Service zu alt" and offers only the stop; "down": it
did not answer; "off": desktop display is not set up.

The pages ask about once a second while something runs. One answer per PC
serves every page for FRESH_SECONDS; a PC with nothing on is asked again
after IDLE_SECONDS, an old one after OLD_SECONDS, one that is off after
DOWN_SECONDS (asked quietly: an agent that is off fills no log). One question
per PC at a time, and no page waits for a slow PC: after GRACE_SECONDS it gets
the last answer (a playing position moved on by its age), and the new one with
its next poll. After a start, a key or a stop through the service, what was
known of that PC does not count any more: the next poll waits for an answer
asked for after it, and one asked for before is dropped.

Stop goes the ways the keys already go (app/profile_stops.py): a start the
program noted stops like its chip's stop key; otherwise music fades out
with its key's fade, and a window, image or document is closed (POST
/close, every agent version), each naming the latest start the service
knows (a newer one stays).
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from typing import Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from . import display_agent
from .display_agent import AgentError
from .row_files import profile_of_start

router = APIRouter()
log = logging.getLogger("mixer.media")

ACTIONS = ("status", "pause", "resume", "toggle", "restart", "seek", "stop")
KINDS = ("audio", "video", "image", "document", "window")
STATES = ("playing", "paused", "ended", "shown", "unknown")
LIST_TIMEOUT_SECONDS = 1.5   # the agent answers within its 0.8 s mpv limit
ACTION_TIMEOUT_SECONDS = 2.0
SEEK_LIMIT_SECONDS = 3600.0
FRESH_SECONDS = 0.6
IDLE_SECONDS = 5.0
OLD_SECONDS = 60.0
OLD_DOCUMENT_SECONDS = 2.0  # an old agent's document page (GET /documents/current), asked this often
DOWN_SECONDS = 30.0
# A page waits this long for a newer answer, then takes the last one.
GRACE_SECONDS = 0.012
# Without a usable last answer (the first one, right after a key, or nobody
# asked for LAST_SECONDS) it waits for the PC's: a little longer than the
# question itself takes at most.
WAIT_SECONDS = LIST_TIMEOUT_SECONDS + 0.1
LAST_SECONDS = 10.0
# A playing position younger than this is given as the PC told it.
MOVE_ON_SECONDS = 0.25
OLD_AGENT_REASON = "Display Service zu alt"
_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")
_DOC_ID_RE = re.compile(r"^doc-(\d{1,3})-(\d{1,3})-(\d{1,3})-(\d{1,3})$")


class MediaPcs:
    """The last answer of each PC (in memory only)."""

    def __init__(self) -> None:
        # ip -> {"at": time.monotonic(), "state": ok/old/down/off, "media": [entries],
        #        "stale": something was done there since}
        self._answers: dict[str, dict] = {}
        self._noted: set[str] = set()
        # ip -> how often something was done there: an answer asked for
        # before the last time is not kept.
        self._changes: dict[str, int] = {}
        self._questions: dict[str, tuple] = {}   # ip -> (change, task) of the newest one
        self._tasks: set = set()

    def note(self, ip: str) -> None:
        """Something was started there: ask it at the next poll."""
        self._noted.add(ip)
        self.stale(ip)

    def changed(self, ip: str) -> None:
        """Something was done there: a question already out may be answered
        with the state from before."""
        self._changes[ip] = self._changes.get(ip, 0) + 1

    def stale(self, ip: str) -> None:
        self.changed(ip)
        answer = self._answers.get(ip)
        if answer is not None:
            answer["stale"] = True

    def noted(self) -> set:
        return set(self._noted)

    def answer(self, ip: str) -> Optional[dict]:
        return self._answers.get(ip)

    def fresh(self, ip: str) -> Optional[dict]:
        answer = self._answers.get(ip)
        if answer is None or answer.get("stale"):
            return None
        age = time.monotonic() - answer["at"]
        limit = {"ok": FRESH_SECONDS if answer["media"] else IDLE_SECONDS,
                 "old": OLD_DOCUMENT_SECONDS if answer.get("document") else OLD_SECONDS}.get(
            answer["state"], DOWN_SECONDS)
        return answer if age < limit else None

    def store(self, ip: str, state: str, media: list, **extra) -> dict:
        answer = {"at": time.monotonic(), "state": state, "media": media, **extra}
        self._answers[ip] = answer
        return answer

    def question(self, ip: str, ask) -> asyncio.Task:
        """The question to that PC under way; a new one if there is none, or
        if something was done there since that one was asked. ``ask`` gives
        the answer as store()'s arguments."""
        change = self._changes.get(ip, 0)
        asked, task = self._questions.get(ip, (None, None))
        if task is not None and not task.done() and asked == change:
            return task

        async def run():
            try:
                state, media, extra = await ask()
            except Exception:  # noqa: BLE001 - nobody else would see it
                log.exception("Media: asking %s failed", ip)
                state, media, extra = "down", [], {}
            if change == self._changes.get(ip, 0):
                self.store(ip, state, media, **extra)
        task = asyncio.create_task(run())
        self._questions[ip] = (change, task)
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    def find(self, media_id: str) -> Optional[tuple]:
        """(ip, entry) of the newest answer naming that id."""
        for ip, answer in self._answers.items():
            for entry in answer["media"]:
                if entry["id"] == media_id:
                    return ip, entry
        return None


def tracker(state) -> MediaPcs:
    pcs = getattr(state, "media_pcs", None)
    if pcs is None:
        pcs = state.media_pcs = MediaPcs()
    return pcs


def note_started(state, ip: str) -> None:
    """A start went to that PC (app/actions.py): its dock line comes at once."""
    tracker(state).note(ip)


async def media_pcs(state) -> list:
    """The PCs to ask: those of the Desktop keys (not programs), the named
    target PCs, the song screens, and any a start went to."""
    pcs: set = set()
    for profile in state.cfg.desktop_display.profiles.values():
        if profile.kind != "program":
            pcs.add(profile.target_ip)
    target_pcs = getattr(state, "target_pcs", None)
    if target_pcs is not None:
        try:
            pcs.update(pc["ip"] for pc in await target_pcs.get())
        except Exception:  # noqa: BLE001 - a broken file never stops the dock
            log.debug("target PCs unavailable", exc_info=True)
    songs = getattr(state, "songs", None)
    if songs is not None:
        try:
            pcs.update(target.ip for target in songs.settings.targets)
        except AttributeError:
            pass
    shown = getattr(state, "shown_profiles", None)
    if shown is not None:
        pcs.update(ip for ip, _kind in shown.shown().values())
    document = getattr(state, "document_shown", None)
    if document:
        pcs.add(document[0])
    pcs |= tracker(state).noted()
    return sorted(ip for ip in pcs if isinstance(ip, str) and display_agent.allowed_target(ip))


def _number(value) -> Optional[float]:
    if type(value) in (int, float) and value == value and 0 <= value < 10**7:
        return round(float(value), 3)
    return None


def clean_entry(entry, ip: str) -> Optional[dict]:
    """An agent's entry with only known fields and sane values, or None."""
    if not isinstance(entry, dict) or not isinstance(entry.get("id"), str) or not _ID_RE.match(entry["id"]):
        return None
    if entry.get("kind") not in KINDS:
        return None
    clean = {"id": entry["id"], "kind": entry["kind"], "pc": ip,
             "state": entry.get("state") if entry.get("state") in STATES else "unknown",
             "controls": entry.get("controls") is True and entry["kind"] in ("audio", "video")}
    for field in ("title", "media_title"):
        value = entry.get(field)
        clean[field] = value[:200] if isinstance(value, str) else None
    for field in ("position", "duration", "remaining"):
        clean[field] = _number(entry.get(field))
    if entry["kind"] == "document":
        page, pages = entry.get("page"), entry.get("pages")
        if type(page) is int and type(pages) is int and 1 <= page <= pages:
            clean.update(page=page, pages=pages)
    return clean


async def _old_document(state, ip: str) -> list:
    """An agent from before /media that shows a document (desktop agents
    with page keys, app/documents.py): its line with page keys, paged
    through /documents/{prev|next} as before. [] when it shows none."""
    shown = getattr(state, "document_shown", None)
    if not shown or shown[0] != ip:
        return []
    try:
        answer = await display_agent.call(state.cfg.desktop_display, ip, "/document", {"action": "status"},
                                          timeout=LIST_TIMEOUT_SECONDS, quiet=True)
    except AgentError:
        return []
    entry = clean_entry({"id": answer.get("id") or shown[1], "kind": "document", "state": "shown",
                         "title": answer.get("title"), "page": answer.get("page"), "pages": answer.get("pages")}, ip)
    if entry is None or "pages" not in entry:
        return []
    entry["legacy"] = True  # stop and pages only (no /media there)
    return [entry]


async def _ask(state, ip: str) -> tuple:
    """(state, media, more) of that PC, for MediaPcs.store."""
    cfg = state.cfg.desktop_display
    last = tracker(state).answer(ip) or {}
    before = last.get("state")
    if before == "old" and time.monotonic() - last.get("checked", 0.0) < OLD_SECONDS:
        # Still old (asked less than OLD_SECONDS ago): only its document's page.
        media = await _old_document(state, ip)
        return "old", media, {"checked": last["checked"], "document": bool(media)}
    try:
        answer = await display_agent.call(cfg, ip, "/media", {"action": "list"}, timeout=LIST_TIMEOUT_SECONDS,
                                          quiet=True)
    except AgentError as exc:
        # Logged once when it changes, never at every poll.
        if exc.agent_status == 404:
            if before != "old":
                log.info("Media: the agent on %s is older than /media (update the desktop agent)", ip)
            media = await _old_document(state, ip)
            return "old", media, {"checked": time.monotonic(), "document": bool(media)}
        if exc.status == 503:
            return "off", [], {}
        if before != "down":
            log.info("Media: the agent on %s does not answer (%s); asked again every %.0f s", ip, exc.reason,
                     DOWN_SECONDS)
        return "down", [], {}
    raw = answer.get("media")
    media = [clean for clean in (clean_entry(entry, ip) for entry in (raw if isinstance(raw, list) else []))
             if clean is not None]
    return "ok", media, {}


async def _answer_of(state, ip: str) -> dict:
    pcs = tracker(state)
    fresh = pcs.fresh(ip)
    if fresh is not None:
        return fresh
    question = pcs.question(ip, lambda: _ask(state, ip))
    last = pcs.answer(ip)
    if last is None or last["state"] == "down":
        # One that did not answer last time is not waited for again.
        wait = WAIT_SECONDS if last is None else 0.0
    elif last.get("stale") or (last["media"] and time.monotonic() - last["at"] >= LAST_SECONDS):
        wait = WAIT_SECONDS
    else:
        wait = GRACE_SECONDS
    if wait:
        await asyncio.wait({question}, timeout=wait)
    answer = pcs.answer(ip)
    if answer is None or (answer.get("stale") and answer["state"] != "down"):
        return {"at": time.monotonic(), "state": "down", "media": []}   # not within the wait: not known
    return answer


def _moved_on(entry: dict, age: float) -> dict:
    """What plays now, by an answer that old."""
    if entry["state"] != "playing" or age < MOVE_ON_SECONDS or entry["position"] is None:
        return entry
    position = entry["position"] + age
    if entry["duration"] is not None:
        position = max(entry["position"], min(position, entry["duration"]))
    moved = {**entry, "position": round(position, 3)}
    if entry["remaining"] is not None:
        moved["remaining"] = round(max(0.0, entry["remaining"] - age), 3)
    return moved


async def list_media(state) -> dict:
    if not display_agent.is_ready(state.cfg.desktop_display):
        return {"ok": True, "media": [], "pcs": {}}
    pcs = await media_pcs(state)
    answers = await asyncio.gather(*(_answer_of(state, ip) for ip in pcs))
    now = time.monotonic()
    media = [_moved_on(entry, now - answer.get("read", {}).get(entry["id"], answer["at"]))
             for answer in answers for entry in answer["media"]]
    return {"ok": True, "media": media, "pcs": {ip: answer["state"] for ip, answer in zip(pcs, answers)},
            "old_reason": OLD_AGENT_REASON}


def _pc_of(state, media_id: str) -> Optional[str]:
    """Where a start runs: the last answer naming it, the program's note,
    its Desktop key's PC, or the PC in a document id."""
    found = tracker(state).find(media_id)
    if found:
        return found[0]
    shown = getattr(state, "shown_profiles", None)
    if shown is not None and media_id in shown.shown():
        return shown.shown()[media_id][0]
    profiles = state.cfg.desktop_display.profiles
    profile = profiles.get(media_id) or profiles.get(profile_of_start(media_id))
    if profile is not None:
        return profile.target_ip
    match = _DOC_ID_RE.match(media_id)
    return ".".join(match.groups()) if match else None


def _kind_of(state, media_id: str, ip: str) -> Optional[str]:
    answer = tracker(state).answer(ip)
    for entry in (answer or {}).get("media", []):
        if entry["id"] == media_id:
            return entry["kind"]
    shown = getattr(state, "shown_profiles", None)
    if shown is not None and media_id in shown.shown():
        return shown.shown()[media_id][1]
    profiles = state.cfg.desktop_display.profiles
    profile = profiles.get(media_id) or profiles.get(profile_of_start(media_id))
    if profile is not None and profile.kind == "audio":
        return "audio"
    return None


async def stop_media(state, media_id: str, ip: str) -> tuple:
    from .profile_stops import _send_stop, stop_started  # profile_stops imports display_agent too

    pcs = tracker(state)
    shown = getattr(state, "shown_profiles", None)
    try:
        if shown is not None and shown.program_has(media_id):
            # Started by the program: as its chip's stop key (the note goes too).
            answer, status = await stop_started(state, media_id)
            return {**answer, "id": media_id, "pc": ip}, status
        kind = _kind_of(state, media_id, ip)
        stamp = shown.latest(media_id) if shown is not None else None
        try:
            answer = await _send_stop(state, media_id, ip, "audio" if kind == "audio" else "file", stamp)
        except AgentError as exc:
            if exc.agent_status is None and exc.status == 502:
                pcs.store(ip, "down", [])
            return {"ok": False, "id": media_id, "pc": ip, "reason": exc.reason}, exc.status
        if shown is not None and kind == "audio":
            shown.audio_stopped(ip)
        elif shown is not None:
            shown.forget(media_id)
        log.info("Media dock: %s %s on %s stopped (%s)", kind or "file", media_id, ip, answer)
        return {"ok": True, "id": media_id, "pc": ip, "kind": kind}, 200
    finally:
        pcs.stale(ip)


@router.get("/media")
async def get_media(request: Request):
    return JSONResponse(await list_media(request.app.state))


@router.post("/media/{media_id}/{action}")
async def media_action(media_id: str, action: str, request: Request, body: Optional[dict] = Body(None)):
    state = request.app.state
    if action not in ACTIONS:
        return JSONResponse({"ok": False, "reason": "unknown media action"}, 404)
    if not _ID_RE.match(media_id):
        return JSONResponse({"ok": False, "reason": "invalid media id"}, 400)
    body = body if isinstance(body, dict) else {}
    seconds = body.get("seconds")
    if action == "seek" and not (type(seconds) in (int, float) and seconds == seconds
                                 and 0 < abs(seconds) <= SEEK_LIMIT_SECONDS):
        return JSONResponse({"ok": False, "reason": "seconds: -3600..3600, not 0"}, 400)
    if not display_agent.is_ready(state.cfg.desktop_display):
        return JSONResponse({"ok": False, "reason": "desktop display is not configured"}, 503)
    ip = body.get("pc")
    if ip is not None and ip not in await media_pcs(state):
        return JSONResponse({"ok": False, "reason": "pc: not a display PC of this service"}, 400)
    ip = ip or _pc_of(state, media_id)
    if ip is None:
        return JSONResponse({"ok": False, "reason": "unknown media id"}, 404)
    if action == "stop":
        answer, status = await stop_media(state, media_id, ip)
        return JSONResponse(answer, status)
    payload = {"id": media_id, "action": action, **({"seconds": seconds} if action == "seek" else {})}
    pcs = tracker(state)
    try:
        answer = await display_agent.call(state.cfg.desktop_display, ip, "/media", payload,
                                          timeout=ACTION_TIMEOUT_SECONDS)
    except AgentError as exc:
        reason = (exc.body or {}).get("reason") if isinstance(exc.body, dict) else None
        if exc.agent_status == 404:
            pcs.store(ip, "old", [])
            return JSONResponse({"ok": False, "id": media_id, "pc": ip, "old": True,
                                 "reason": OLD_AGENT_REASON}, 409)
        if exc.agent_status == 409:
            pcs.stale(ip)
            return JSONResponse({"ok": False, "id": media_id, "pc": ip, "gone": True,
                                 "reason": "Läuft nicht mehr"}, 409)
        if exc.agent_status in (422, 503):
            return JSONResponse({"ok": False, "id": media_id, "pc": ip,
                                 "reason": reason or "Der Player antwortet nicht"}, 409)
        if exc.agent_status is None and exc.status == 502:
            pcs.store(ip, "down", [])
        return JSONResponse({"ok": False, "id": media_id, "pc": ip, "reason": exc.reason}, exc.status)
    entry = clean_entry(answer.get("media"), ip)
    if entry is not None:
        # The new state at once for every page (a later poll asks again).
        pcs.changed(ip)
        cached = pcs.answer(ip)
        if cached is not None:
            cached.setdefault("read", {})[media_id] = time.monotonic()
            cached["media"] = [entry if old["id"] == media_id else old for old in cached["media"]]
    if action != "status":
        log.info("Media dock: %s %s on %s -> %s", action, media_id, ip, entry and entry["state"])
    return {"ok": True, "media": entry}
