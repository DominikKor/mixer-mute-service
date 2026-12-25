"""What every request passes on its way in and every answer on its way out.

- requests from other web sites are refused (app/request_guard.py), and the
  phone remote's token opens nothing but its own paths (app/song_remote.py);
- how long a browser may keep an answer (Cache-Control);
- the time each answer took (app/performance.py);
- one log line for a request that does something or was refused. The pages
  poll about ten times a second, and a line for each of those hid the others
  and cost more than some of the answers.

One plain ASGI class instead of two @app.middleware("http") functions: each of
those starts a task and passes the answer through a stream of its own, which
was a third of the service's processor time.
"""

from __future__ import annotations

import logging
import time
from urllib.parse import parse_qs

from starlette.datastructures import Headers, MutableHeaders
from starlette.responses import JSONResponse

from .request_guard import refusal
from .song_remote import token_scope_refusal

log = logging.getLogger("mixer.requests")

PAGE_FILES = (".html", ".js", ".css")
# A page file named with the running version in its address ("?v=<build id>")
# never changes: after an update the page names another address.
KEEP = "public, max-age=31536000, immutable"
CHECK = "no-cache"      # keep it, but ask every time whether it changed (304)
DISCARD = "no-store"    # API answers: old a second later, not worth a write to the browser's disk


def route_name(scope) -> str:
    """The route's pattern ("/channels/{channel}/mute"), never its values."""
    path = getattr(scope.get("route"), "path", None)
    if isinstance(path, str):
        return path
    path = scope["path"]
    if path == "/" or path.endswith(PAGE_FILES):
        return "(page files)"
    return "(other)"


def _waits(name: str, scope) -> bool:
    """Answers that are meant to take long: long polls and the videos."""
    return name.startswith(("/camera-hls", "/camera-webrtc")) or (
        name == "/bible/live" and b"after=" in scope.get("query_string", b""))


def cache_control(scope, status: int, headers) -> str:
    """The Cache-Control of an answer, or "" to leave it as it is."""
    path = scope["path"]
    if path == "/" or path.endswith(PAGE_FILES):
        state = scope["app"].state
        build = getattr(state, "build_id", "dev")
        if (getattr(state, "static_is_release", False) and build != "dev" and status in (200, 304)
                and path.endswith((".js", ".css"))
                and parse_qs(scope.get("query_string", b"").decode("latin-1")).get("v") == [build]):
            return KEEP
        # Browsers (iPad Safari in particular) may otherwise keep showing an
        # old UI after an update.
        return CHECK
    if (headers.get("content-type", "").startswith("application/json")
            and "cache-control" not in headers and "content-disposition" not in headers):
        return DISCARD
    return ""


class WebLayer:
    def __init__(self, app) -> None:
        self.app = app

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        begun = time.perf_counter()
        state = scope["app"].state
        method, path = scope["method"], scope["path"]
        request_headers = Headers(scope=scope)
        cfg = getattr(state, "cfg", None)
        reason = (refusal(method, request_headers, cfg.server.allowed_hosts if cfg is not None else ())
                  or token_scope_refusal(path, request_headers))
        if reason is not None:
            log.warning("Refused %s %s: %s", method, path, reason)
            await JSONResponse({"ok": False, "reason": reason}, status_code=403)(scope, receive, send)
            return
        status, took = 500, None

        async def answer(message) -> None:
            nonlocal status, took
            if message["type"] == "http.response.start":
                status, took = message["status"], time.perf_counter() - begun
                headers = MutableHeaders(scope=message)
                value = cache_control(scope, status, headers)
                if value:
                    headers["Cache-Control"] = value
            await send(message)

        try:
            await self.app(scope, receive, answer)
        finally:
            if took is None:
                took = time.perf_counter() - begun
            name = route_name(scope)
            performance = getattr(state, "performance", None)
            if performance is not None:
                performance.note(name, method, status, took, _waits(name, scope))
            if status >= 400 or method not in ("GET", "HEAD"):
                log.info("%s %s -> %d (%.0f ms)", method, path, status, 1000 * took)
