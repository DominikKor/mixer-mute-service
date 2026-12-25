"""Views of the Channels section: named, ordered lists of channels.

Every device (iPad, desktop) shows the same views, so they are stored on the
service (channel_views.json). A view only decides which channel strips the
page shows and in which order. Nothing here talks to the mixer: hidden
channels keep their fader, mute and solo, groups and the exclusive unmute
are not affected.

"Alle" (id "all") is built in: all channels, never stored, never deleted.

  {"version": 1, "revision": 7, "views": [{"id": "v1a2b3c", "name": "Band", "channels": [3, 4, 17]}]}

GET    /channel-views                 -> {"revision": 7, "views": [{"id": "all", ...}, {...}]}
POST   /channel-views                 {"name": "Band", "channels": [3, 4]}
PUT    /channel-views/{id}            {"name": "..."} and/or {"channels": [...]}, "revision": 7
DELETE /channel-views/{id}            ?revision=7
POST   /channel-views/order           {"ids": ["v...", ...], "revision": 7} (every saved view once)

Two devices editing at once: every change raises the revision; a change
that names an older revision than the current one is refused with 409, so
the page reloads the views instead of overwriting the other device's edit.
(Without "revision" a change is applied as it is.)

Channels must be ones the service knows (inputs and configured buses). On
reading, channels the configuration no longer has are left out; the file
keeps them (also when the view's channels are set anew), so they come back
when the configuration does.
"""

from __future__ import annotations

import asyncio
import secrets
from copy import deepcopy
from pathlib import Path
from typing import Iterable, List, Optional

from fastapi import APIRouter, Body, Request
from fastapi.responses import JSONResponse

from .jsonstore import read_json, write_json_async

ALL_ID = "all"
ALL_NAME = "Alle"
MAX_NAME = 40
MAX_VIEWS = 30
FORMAT_VERSION = 1

router = APIRouter()


class ViewError(ValueError):
    def __init__(self, reason: str, status: int = 400) -> None:
        super().__init__(reason)
        self.status = status


def _clean_name(name) -> str:
    if not isinstance(name, str):
        raise ViewError("name must be text")
    name = " ".join(name.split())
    if not name:
        raise ViewError("name must not be empty")
    if len(name) > MAX_NAME:
        raise ViewError(f"name must be at most {MAX_NAME} characters")
    return name


def _is_channel(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _clean_view(entry: object) -> Optional[dict]:
    """A view as read from the file, or None when it is unusable."""
    if not isinstance(entry, dict):
        return None
    view_id, name, channels = entry.get("id"), entry.get("name"), entry.get("channels", [])
    if not isinstance(view_id, str) or not view_id or view_id == ALL_ID:
        return None
    try:
        name = _clean_name(name)
    except ViewError:
        return None
    if not isinstance(channels, list):
        channels = []
    seen, clean = set(), []
    for ch in channels:
        if _is_channel(ch) and ch not in seen:
            seen.add(ch)
            clean.append(ch)
    return {"id": view_id, "name": name, "channels": clean}


class ChannelViewStore:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._lock = asyncio.Lock()
        data = read_json(path, dict, default={})
        views = data.get("views", []) if isinstance(data, dict) else []
        self._views: List[dict] = []
        revision = data.get("revision", 0) if isinstance(data, dict) else 0
        self.revision = revision if isinstance(revision, int) and not isinstance(revision, bool) and revision >= 0 else 0
        ids, names = set(), set()
        for entry in views if isinstance(views, list) else []:
            view = _clean_view(entry)
            if view and view["id"] not in ids and view["name"].casefold() not in names:
                ids.add(view["id"])
                names.add(view["name"].casefold())
                self._views.append(view)

    async def _commit(self, views: List[dict]) -> None:
        """Write first, then switch: a failed write leaves memory unchanged."""
        revision = self.revision + 1
        await write_json_async(self._path, {"version": FORMAT_VERSION, "revision": revision, "views": views},
                               ensure_ascii=False)
        self._views = views
        self.revision = revision

    def _check_revision(self, revision) -> None:
        if revision is None or revision is ...:
            return
        if not isinstance(revision, int) or isinstance(revision, bool) or revision != self.revision:
            raise ViewError("the views were changed on another device: reload them", 409)

    @staticmethod
    def _channels(channels, valid: Iterable[int]) -> List[int]:
        if not isinstance(channels, list):
            raise ViewError("channels must be a list of channel numbers")
        valid = set(valid)
        unknown = [ch for ch in channels if not _is_channel(ch) or ch not in valid]
        if unknown:
            raise ViewError(f"unknown channels: {', '.join(map(str, unknown))}")
        seen, clean = set(), []
        for ch in channels:
            if ch not in seen:
                seen.add(ch)
                clean.append(ch)
        return clean

    def _check_name(self, views: List[dict], name: str, own_id: Optional[str] = None) -> None:
        if name.casefold() == ALL_NAME.casefold():
            raise ViewError(f'"{ALL_NAME}" is built in', 409)
        if any(v["name"].casefold() == name.casefold() and v["id"] != own_id for v in views):
            raise ViewError(f'a view named "{name}" exists', 409)

    async def listing(self, valid: Iterable[int]) -> List[dict]:
        """"Alle" first, then the saved views with only channels the service knows."""
        return (await self.view(valid))["views"]

    async def view(self, valid: Iterable[int]) -> dict:
        """{"revision", "views"}: the listing and its revision, read at one
        moment (a page sends the revision back with a change)."""
        valid = set(valid)
        async with self._lock:
            revision, views = self.revision, deepcopy(self._views)
        out = [{"id": ALL_ID, "name": ALL_NAME, "builtin": True, "channels": sorted(valid)}]
        for view in views:
            out.append({**view, "builtin": False, "channels": [ch for ch in view["channels"] if ch in valid]})
        return {"revision": revision, "views": out}

    async def create(self, name, channels, valid: Iterable[int]) -> dict:
        name = _clean_name(name)
        channels = self._channels([] if channels is None else channels, valid)
        async with self._lock:
            views = deepcopy(self._views)
            if len(views) >= MAX_VIEWS:
                raise ViewError(f"at most {MAX_VIEWS} views")
            self._check_name(views, name)
            ids = {v["id"] for v in views}
            view_id = "v" + secrets.token_hex(4)
            while view_id in ids:
                view_id = "v" + secrets.token_hex(4)
            view = {"id": view_id, "name": name, "channels": channels}
            views.append(view)
            await self._commit(views)
            return dict(view)

    async def update(self, view_id: str, valid: Iterable[int], name=..., channels=..., revision=None) -> dict:
        if view_id == ALL_ID:
            raise ViewError(f'"{ALL_NAME}" cannot be changed', 409)
        if name is ... and channels is ...:
            raise ViewError("nothing to change: give name and/or channels")
        if name is not ...:
            name = _clean_name(name)
        valid = set(valid)
        if channels is not ...:
            channels = self._channels(channels, valid)
        async with self._lock:
            self._check_revision(revision)
            views = deepcopy(self._views)
            view = next((v for v in views if v["id"] == view_id), None)
            if view is None:
                raise ViewError("no such view", 404)
            if name is not ...:
                self._check_name(views, name, view_id)
                view["name"] = name
            if channels is not ...:
                # Channels the configuration does not have now stay in the file.
                view["channels"] = channels + [ch for ch in view["channels"] if ch not in valid]
            await self._commit(views)
            return dict(view)

    async def delete(self, view_id: str, revision=None) -> None:
        if view_id == ALL_ID:
            raise ViewError(f'"{ALL_NAME}" cannot be deleted', 409)
        async with self._lock:
            self._check_revision(revision)
            if not any(v["id"] == view_id for v in self._views):
                raise ViewError("no such view", 404)
            await self._commit([v for v in self._views if v["id"] != view_id])

    async def reorder(self, ids, revision=None) -> None:
        if not isinstance(ids, list) or not all(isinstance(i, str) for i in ids):
            raise ViewError("ids must be a list of view ids")
        ids = [i for i in ids if i != ALL_ID]  # "Alle" always comes first
        async with self._lock:
            self._check_revision(revision)
            by_id = {v["id"]: v for v in self._views}
            if sorted(ids) != sorted(by_id) or len(set(ids)) != len(ids):
                raise ViewError("ids must name every saved view once")
            await self._commit([deepcopy(by_id[i]) for i in ids])


# ---- Routes ------------------------------------------------------------------

def _store(request: Request) -> Optional[ChannelViewStore]:
    return getattr(request.app.state, "channel_views", None)


def _unavailable():
    return JSONResponse({"ok": False, "reason": "channel views unavailable (see /info)"}, 503)


def _error(exc: ViewError):
    return JSONResponse({"ok": False, "reason": str(exc)}, exc.status)


@router.get("/channel-views")
async def list_channel_views(request: Request):
    store = _store(request)
    if store is None:
        return _unavailable()
    return JSONResponse(await store.view(request.app.state.cfg.valid_channels()))


@router.post("/channel-views")
async def create_channel_view(request: Request, body: dict = Body(...)):
    store = _store(request)
    if store is None:
        return _unavailable()
    try:
        view = await store.create(body.get("name"), body.get("channels"), request.app.state.cfg.valid_channels())
    except ViewError as exc:
        return _error(exc)
    return {"ok": True, "view": view, "revision": store.revision}


@router.post("/channel-views/order")
async def order_channel_views(request: Request, body: dict = Body(...)):
    store = _store(request)
    if store is None:
        return _unavailable()
    try:
        await store.reorder(body.get("ids"), body.get("revision"))
    except ViewError as exc:
        return _error(exc)
    return {"ok": True, **await store.view(request.app.state.cfg.valid_channels())}


@router.put("/channel-views/{view_id}")
async def update_channel_view(view_id: str, request: Request, body: dict = Body(...)):
    store = _store(request)
    if store is None:
        return _unavailable()
    try:
        view = await store.update(view_id, request.app.state.cfg.valid_channels(),
                                  name=body.get("name", ...), channels=body.get("channels", ...),
                                  revision=body.get("revision"))
    except ViewError as exc:
        return _error(exc)
    return {"ok": True, "view": view, "revision": store.revision}


@router.delete("/channel-views/{view_id}")
async def delete_channel_view(view_id: str, request: Request, revision: Optional[int] = None):
    store = _store(request)
    if store is None:
        return _unavailable()
    try:
        await store.delete(view_id, revision)
    except ViewError as exc:
        return _error(exc)
    return {"ok": True, "revision": store.revision}
