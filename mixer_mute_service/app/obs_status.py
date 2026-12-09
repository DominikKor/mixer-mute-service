"""What OBS has on air, for the live colours of the Steuerung keys.

Every page polls GET /obs/status; one OBS query (one connection, see
native_controls.obs_status_blocking) serves all of them for a short while,
and while OBS does not answer it is asked again only every few seconds.
A key that switches OBS clears the cache, so the next poll shows the cut."""

from __future__ import annotations

import asyncio
import time
from typing import Callable, Optional

from .bible.service import resolve_source
from .companion_buttons import OVERLAY_SOURCES
from .native_controls import NativeControlError, obs_status_blocking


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


class ObsStatus:
    def __init__(self, fetch: Callable[[], dict] = _fetch,
                 clock: Callable[[], float] = time.monotonic) -> None:
        self._fetch = fetch
        self._clock = clock
        self._lock = asyncio.Lock()
        self._value: dict = {}
        self._expires = 0.0
        # Called when OBS answers for the first time since the start or
        # since it stopped answering (on_up), and when it stops (on_down):
        # the Bible overlay page is reloaded then (app/main.py).
        self.on_up: Optional[Callable[[], None]] = None
        self.on_down: Optional[Callable[[], None]] = None
        self._up = False

    async def get(self) -> dict:
        async with self._lock:
            if self._value and self._clock() < self._expires:
                return self._value
            try:
                value = {"ok": True, **await asyncio.to_thread(self._fetch)}
                ttl = STATUS_TTL_SECONDS
            except NativeControlError as exc:
                value = {"ok": False, "reason": str(exc), "program": None, "preview": None}
                ttl = ERROR_TTL_SECONDS
            self._value, self._expires = value, self._clock() + ttl
            was, self._up = self._up, value["ok"]
            hook = self.on_up if value["ok"] and not was else self.on_down if was and not value["ok"] else None
            if hook is not None:
                hook()
            return value

    def invalidate(self) -> None:
        self._expires = 0.0
