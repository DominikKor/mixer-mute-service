"""Worker threads for blocking calls, one bounded pool per kind of device.

asyncio.to_thread puts everything into one shared pool, and that is small on
a PC with few cores (8 threads on 4). A few display PCs that are off then
hold its threads until their timeouts, and a stage light frame or a camera key waits
in the queue behind them. Here each kind of device has its own threads, so
one that hangs only ever delays itself:

    await pools.run("obs", _obs_batch, host, port, requests)

Whatever still uses asyncio.to_thread (the display agents, file work) goes
to the shared pool "shared", which app/main.py sets as the loop's default
with a fixed size. GET /diagnostics/performance shows how busy each one is.
"""

from __future__ import annotations

import asyncio
import contextvars
import functools
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Callable, Dict

SHARED_THREADS = 32
# Kind -> threads. "stage" has one: Art-Net frames leave in order. The cameras
# have theirs one by one (native_controls.visca_run).
SIZES = {"obs": 6, "beamer": 2, "stage": 1, "artnet-poll": 1, "disk": 1}


class Pool(ThreadPoolExecutor):
    """A thread pool that knows how many calls run and wait."""

    def __init__(self, name: str, size: int) -> None:
        super().__init__(max_workers=size, thread_name_prefix=name)
        self.name, self.size = name, size
        self._count_lock = threading.Lock()
        self._open = 0          # calls handed in and not finished
        self.calls = 0
        self.open_max = 0       # the most at one time
        self.wait_max = 0.0     # the longest a call waited for a thread
        self.call_max = 0.0     # the longest call

    def submit(self, fn, /, *args, **kwargs):
        with self._count_lock:
            self._open += 1
            self.calls += 1
            self.open_max = max(self.open_max, self._open)
        try:
            future = super().submit(self._timed, time.monotonic(), fn, *args, **kwargs)
        except BaseException:
            self._finished()
            raise
        future.add_done_callback(self._finished)
        return future

    def _timed(self, handed_in: float, fn, /, *args, **kwargs):
        begun = time.monotonic()
        self.wait_max = max(self.wait_max, begun - handed_in)
        try:
            return fn(*args, **kwargs)
        finally:
            self.call_max = max(self.call_max, time.monotonic() - begun)

    def _finished(self, _future=None) -> None:
        with self._count_lock:
            self._open -= 1

    def report(self) -> dict:
        waiting = max(0, self._open - self.size)
        return {"threads": self.size, "busy": self._open - waiting, "waiting": waiting, "calls": self.calls,
                "most_at_once": self.open_max, "longest_wait_ms": round(1000 * self.wait_max, 1),
                "longest_call_ms": round(1000 * self.call_max, 1)}


_POOLS: Dict[str, Pool] = {}
_POOLS_LOCK = threading.Lock()


def pool(name: str, size: int = 0) -> Pool:
    """The pool of that name, made at first use."""
    with _POOLS_LOCK:
        found = _POOLS.get(name)
        if found is None:
            found = _POOLS[name] = Pool(name, size or SIZES[name])
        return found


async def run(name: str, fn: Callable, /, *args, **kwargs):
    """asyncio.to_thread, in the named pool."""
    call = functools.partial(contextvars.copy_context().run, fn, *args, **kwargs)
    return await asyncio.get_running_loop().run_in_executor(pool(name), call)


def install_shared(loop: asyncio.AbstractEventLoop) -> None:
    """Give the loop a default pool of a fixed size (asyncio.to_thread). A
    new one per loop: the loop shuts it down when it closes."""
    shared = Pool("shared", SHARED_THREADS)
    with _POOLS_LOCK:
        _POOLS["shared"] = shared
    loop.set_default_executor(shared)


def report() -> dict:
    with _POOLS_LOCK:
        found = dict(_POOLS)
    return {name: entry.report() for name, entry in sorted(found.items())}
