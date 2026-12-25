"""What OBS has on air, for the live colours of the Steuerung keys.

Every page polls GET /obs/status; one OBS query (one connection, see
native_controls.obs_status_blocking) serves all of them for a short while,
and while OBS does not answer it is asked again only every few seconds.
No page waits for a slow OBS: it gets the last answer, and the newer one with
its next poll. A key that switches OBS clears that answer, so the next poll
shows the cut."""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Callable, Optional

from . import pools
from .bible.service import resolve_source
from .companion_buttons import OVERLAY_SOURCES
from .native_controls import NativeControlError, obs_status_blocking


log = logging.getLogger("mixer.obs_status")


def _fetch() -> dict:
    """The overlays under the source names the keys carry ("@bibel" stays
    "@bibel", asked as the Bible source in use)."""
    asked = [(scene, resolve_source(source)) for scene, source in OVERLAY_SOURCES]
    status = obs_status_blocking(asked)
    for entry, (_scene, source) in zip(status["overlays"], OVERLAY_SOURCES):
        entry["obs_source"], entry["source"] = entry["source"], source
    return status

STATUS_TTL_SECONDS = 1.0
ERROR_TTL_SECONDS = 5.0
# A page waits this long for a newer answer, then takes the last one; the
# newer one comes with its next poll. A healthy OBS answers well within it.
GRACE_SECONDS = 0.012
# Without a usable last answer (the first one, right after a key switched
# OBS, or nobody asked for a while) a page waits for a new one, up to this.
WAIT_SECONDS = 1.0
OLD_SECONDS = 10.0
NOT_YET = "OBS has not answered yet"


class ObsStatus:
    def __init__(self, fetch: Callable[[], dict] = _fetch,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._fetch = fetch
        self._clock = clock
        self._value: dict = {}
        self._read_at = float("-inf")
        self._expires = 0.0
        # Counts what may have changed OBS: an answer asked for before the
        # last change is never shown after it.
        self._change = 0
        self._task: Optional[asyncio.Task] = None
        self._task_change = -1
        # Called when OBS answers for the first time since the start or
        # since it stopped answering (on_up), and when it stops (on_down):
        # the Bible overlay page is reloaded then (app/main.py).
        self.on_up: Optional[Callable[[], None]] = None
        self.on_down: Optional[Callable[[], None]] = None
        self._up = False

    async def get(self) -> dict:
        now = self._clock()
        if self._value and now < self._expires:
            return self._value
        # One that did not answer last time is not waited for again.
        usable = bool(self._value) and (not self._value["ok"] or now - self._read_at < OLD_SECONDS)
        await asyncio.wait({self._ask()}, timeout=GRACE_SECONDS if usable else WAIT_SECONDS)
        return self._value or {"ok": False, "reason": NOT_YET, "program": None, "preview": None}

    def _ask(self) -> asyncio.Task:
        """The question under way; a new one if there is none, or if OBS was
        switched since that one was asked."""
        if self._task is None or self._task.done() or self._task_change != self._change:
            self._task_change = self._change
            self._task = asyncio.create_task(self._query(self._change))
        return self._task

    async def _query(self, change: int) -> None:
        try:
            value = {"ok": True, **await pools.run("obs", self._fetch)}
            ttl = STATUS_TTL_SECONDS
        except Exception as exc:  # noqa: BLE001 - nobody else would see it
            if not isinstance(exc, NativeControlError):
                log.exception("OBS status question failed")
            value = {"ok": False, "reason": str(exc), "program": None, "preview": None}
            ttl = ERROR_TTL_SECONDS
        if change != self._change:
            return  # OBS was switched meanwhile: this may be from before
        self._value, self._read_at = value, self._clock()
        self._expires = self._read_at + ttl
        was, self._up = self._up, value["ok"]
        hook = self.on_up if value["ok"] and not was else self.on_down if was and not value["ok"] else None
        if hook is not None:
            hook()

    def invalidate(self) -> None:
        """OBS was switched: what is known is from before, and the next poll
        waits for a new answer."""
        self._change += 1
        self._value, self._expires = {}, 0.0
