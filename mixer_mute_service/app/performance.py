"""How fast the service answers on the real PC: GET /diagnostics/performance.

The streaming PC also runs OBS, so what is quick on a developer's machine may
not be there. This keeps a few numbers in memory all the time and writes a
warning to the log when something is slow:

- every route: how long its last answers took (until the answer started);
- the event loop: everything runs on it, so while one piece of code holds it
  no page gets an answer. A small timer runs four times a second and notes how
  late it was; a thread looks what the loop is doing while it is late:
  "app/x.py:12 save" is our code, WAITING means the loop had nothing to do and
  the PC gave the service no processor time;
- the worker threads (app/pools.py) and the processor time used.

Only route patterns, numbers and code places are kept: no names, addresses,
tokens or request contents.
"""

from __future__ import annotations

import asyncio
import logging
import os
import sys
import threading
import time
from collections import deque
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse

from . import pools

router = APIRouter()
log = logging.getLogger("mixer.performance")

# The pages ask these all the time, and none of them may wait for a device.
POLLED = frozenset({
    "/health", "/state", "/groups", "/group-presets", "/lights", "/media", "/obs/status", "/beamer/state",
    "/program/items", "/program/status", "/channel-colors", "/channel-views", "/camera-streams",
    "/companion/buttons", "/desktop/profiles", "/power/off-config",
})
SLOW_POLL_SECONDS = 0.25
SLOW_SECONDS = 3.0          # any other route: a key may wait for its device
BEAT_SECONDS = 0.25         # each beat costs a little, also while no page is open
LATE_SECONDS = 0.25         # the event loop: worth a warning
LOOK_SECONDS = 0.05         # so late, the thread looks where it hangs
WARN_EVERY_SECONDS = 60.0   # per route, and for the loop
KEPT_TIMES = 200
KEPT_ROUTES = 300
WAITING = "waiting: the PC gave the service no processor time"
_HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def percentile(values, share: float) -> float:
    ordered = sorted(values)
    return ordered[min(len(ordered) - 1, int(share * len(ordered)))] if ordered else 0.0


def _ms(seconds: float) -> float:
    return round(1000 * seconds, 1)


def _now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def code_place(frame) -> str:
    """Where that frame is: up to four places, the innermost first, those of
    our own code if there are any."""
    places, ours = [], []
    while frame is not None and len(ours) < 4:
        code = frame.f_code
        name = code.co_filename.replace("\\", "/")
        if not places and (code.co_name in ("select", "_poll", "_run_once", "poll") or "selectors" in name):
            return WAITING
        base = _HERE.replace("\\", "/")
        mine = name.startswith(base + "/app/") or name.startswith("app/")
        short = name[name.rindex("app/"):] if mine else "/".join(name.split("/")[-2:])
        place = f"{short}:{frame.f_lineno} {code.co_name}"
        places.append(place)
        if mine and not short.endswith(("web_layer.py", "performance.py")):
            ours.append(place)
        frame = frame.f_back
    return " < ".join(ours or places[:4])


class _Route:
    __slots__ = ("times", "count", "slow", "longest", "warned_at")

    def __init__(self) -> None:
        self.times: deque = deque(maxlen=KEPT_TIMES)
        self.count = self.slow = 0
        self.longest = 0.0
        self.warned_at = float("-inf")


class Performance:
    def __init__(self) -> None:
        self._routes: dict = {}
        self._slow: deque = deque(maxlen=30)
        self._lag: deque = deque(maxlen=int(60 / BEAT_SECONDS))
        self._late: deque = deque(maxlen=20)
        self._late_count = 0
        self._late_warned_at = float("-inf")
        self._started, self._cpu_started = time.monotonic(), time.process_time()
        self._cpu: deque = deque([(self._started, self._cpu_started)], maxlen=13)   # one minute, every 5 s
        self._beat = 0.0
        self._place: Optional[str] = None
        self._thread_id = 0
        self._stop = threading.Event()
        self._timer: Optional[asyncio.TimerHandle] = None

    # -- requests (called by app/web_layer.py for every answer) --

    def note(self, route: str, method: str, status: int, seconds: float, waits: bool = False) -> None:
        """``waits``: this one is meant to take long (a long poll, a video)."""
        key = f"{method} {route}"
        entry = self._routes.get(key)
        if entry is None:
            if len(self._routes) >= KEPT_ROUTES:
                return
            entry = self._routes[key] = _Route()
        entry.count += 1
        if waits:
            return
        entry.times.append(seconds)
        if seconds > entry.longest:
            entry.longest = seconds
        if seconds < (SLOW_POLL_SECONDS if route in POLLED and method == "GET" else SLOW_SECONDS):
            return
        entry.slow += 1
        self._slow.append({"at": _now(), "request": key, "status": status, "ms": _ms(seconds)})
        now = time.monotonic()
        if now - entry.warned_at >= WARN_EVERY_SECONDS:
            entry.warned_at = now
            log.warning("Slow answer: %s took %.0f ms (%d slow ones of %d so far)",
                        key, 1000 * seconds, entry.slow, entry.count)

    # -- the event loop --

    def start(self) -> None:
        self._thread_id = threading.get_ident()
        self._beat = time.monotonic()
        self._timer = asyncio.get_running_loop().call_later(BEAT_SECONDS, self._tick, asyncio.get_running_loop())
        threading.Thread(target=self._look, name="loop-watch", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()
        if self._timer is not None:
            self._timer.cancel()

    def _tick(self, loop) -> None:
        now = time.monotonic()
        late, self._beat = max(0.0, now - self._beat - BEAT_SECONDS), now
        place, self._place = self._place, None
        self.note_lag(late, place)
        if now - self._cpu[-1][0] >= 5.0:
            self._cpu.append((now, time.process_time()))
        self._timer = loop.call_later(BEAT_SECONDS, self._tick, loop)

    def note_lag(self, late: float, place: Optional[str] = None) -> None:
        self._lag.append(late)
        if late < LATE_SECONDS:
            return
        self._late_count += 1
        self._late.append({"at": _now(), "ms": _ms(late), "where": place})
        now = time.monotonic()
        if now - self._late_warned_at >= WARN_EVERY_SECONDS:
            self._late_warned_at = now
            log.warning("The service stood still for %.0f ms (%d times so far): %s",
                        1000 * late, self._late_count, place or "place not seen")

    def _look(self) -> None:
        """Thread: what the loop's thread is at while the beat is overdue."""
        while not self._stop.wait(BEAT_SECONDS):
            if self._place is None and time.monotonic() - self._beat > BEAT_SECONDS + LOOK_SECONDS:
                frame = sys._current_frames().get(self._thread_id)
                if frame is not None:
                    self._place = code_place(frame)

    # -- the answer --

    def _cpu_share(self, since: tuple) -> float:
        """Percent of one processor core."""
        passed = time.monotonic() - since[0]
        return round(100 * (time.process_time() - since[1]) / passed, 1) if passed > 0 else 0.0

    def report(self) -> dict:
        routes = {}
        for key, entry in sorted(self._routes.items(), key=lambda pair: -percentile(pair[1].times, 0.95)):
            times = entry.times
            routes[key] = {"count": entry.count, "median_ms": _ms(percentile(times, 0.5)),
                           "p95_ms": _ms(percentile(times, 0.95)), "longest_ms": _ms(entry.longest),
                           "slow": entry.slow}
        return {
            "ok": True,
            "running_seconds": round(time.monotonic() - self._started),
            "cpu": {"cores": os.cpu_count(), "percent_of_one_core": self._cpu_share(self._cpu[0]),
                    "since_start": self._cpu_share((self._started, self._cpu_started))},
            "event_loop": {"median_ms": _ms(percentile(self._lag, 0.5)), "p95_ms": _ms(percentile(self._lag, 0.95)),
                           "longest_ms": _ms(max(self._lag, default=0.0)),
                           "stood_still": self._late_count, "last": list(self._late)},
            "pools": pools.report(),
            "routes": routes,
            "slow_requests": list(self._slow),
        }


@router.get("/diagnostics/performance")
async def performance(request: Request):
    """How fast the service answers here: the last 200 answers of every
    route, how late the event loop was in the last minute and where it stood
    still, processor time, worker threads. Reads memory only."""
    return JSONResponse(request.app.state.performance.report())
