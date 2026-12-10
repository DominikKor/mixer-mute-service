"""Phone remote for the song on screen, opened by a QR code.

The operator hands a phone to someone who should only page through the
current song. The main page (Liedanzeige → "Handy-Fernbedienung") shows a QR
code of ``http://<streaming PC>:<port>/remote/songs#t=<token>``; the page
there shows the live slide, the next ones, and two keys: Weiter (up to black
after the last slide, never further: the program's next row stays with the
main page) and Zurück (from black back to the last slide).

Access: the service has no login (request_guard.py: LAN only, no requests
from other web sites), and that stays as it is. The phone remote adds a
token on top that is only good for this:
- one random token (secrets.token_urlsafe, 128 bit) in song_remote.json;
  "Neuer Code" makes a new one, the old one stops working at once; "Aus"
  removes it (the remote refuses everything until a new code is made);
- it travels in the URL's fragment (#t=..., never sent to the server, so it
  is in no access log) and from the page in the X-Remote-Token header;
- every /remote/api/ request checks it (constant-time compare): 401 without
  or with a wrong or revoked token;
- the token opens nothing else: a request that carries X-Remote-Token to any
  path outside /remote/ is refused (main.py, 403), so a page holding it can
  not use it for the main UI's API;
- the remote's answers carry only what the phone draws: the live song's
  slides as shown, their layout and the look (font, colours) - no PCs,
  paths, library or other state.

GET  /remote/songs                  the phone page (no data in it)
GET  /remote/api/songs/state        the live song for the phone [?have=<id>&rev=<n>]
POST /remote/api/songs/next         {expected_step}: one slide on, black after the last, then nothing
POST /remote/api/songs/prev         {expected_step}: one slide back, from black the last slide
GET  /song-remote                   main page: {enabled, url, lan, connected, last_seen_seconds}
                                    (lan false: no LAN address found, the URL may not work on a phone)
POST /song-remote/token             main page: a new token (revokes the old one)
POST /song-remote/off               main page: no token (the remote refuses everything)

Steps go through the song's own step path (songs.remote_song_step): decided
under the song lock and refused (409, "stale") when ``expected_step`` names
a state the song has already left, so a phone and the iPad pressing at once
never skip a slide.
"""

from __future__ import annotations

import hmac
import logging
import secrets
import socket
import time
from ipaddress import ip_address
from pathlib import Path
from typing import Optional, Tuple

from fastapi import APIRouter, Body, Request
from fastapi.responses import HTMLResponse, JSONResponse

from .jsonstore import read_json, write_json_atomic
from .request_guard import _hostname

router = APIRouter()
log = logging.getLogger("mixer.song_remote")

TOKEN_HEADER = "x-remote-token"
REMOTE_PREFIX = "/remote/"
REMOTE_PAGE = "remote-songs.html"
# A phone that polled within this time counts as connected (it polls every second).
CONNECTED_SECONDS = 5.0
REFUSED_REASON = "phone remote code not valid (scan the new QR code)"


def token_scope_refusal(path: str, headers) -> Optional[str]:
    """Why a request carrying the remote's token is refused: it may only
    reach the remote's own paths (main.py runs this before every route)."""
    if TOKEN_HEADER in headers and not path.startswith(REMOTE_PREFIX):
        return "the phone remote code only pages through the song"
    return None


class RemoteToken:
    """The one token of the phone remote, and when a phone last used it."""

    def __init__(self, path: Path) -> None:
        self.path = path
        data = read_json(path, dict, default={})
        token = data.get("token")
        self.token: Optional[str] = token if isinstance(token, str) and len(token) >= 16 else None
        self.created_at: Optional[float] = data.get("created_at") if self.token else None
        # Switched off on the main page: no code is made until "Neuer Code".
        self.switched_off = data.get("off") is True and self.token is None
        self.last_seen: Optional[float] = None

    def _save(self) -> None:
        write_json_atomic(self.path, {"token": self.token, "created_at": self.created_at, "off": self.switched_off})

    def ensure(self) -> Optional[str]:
        """The token; one is made the first time the main page asks (not
        after "Aus": then only "Neuer Code" makes one)."""
        if self.token is None and not self.switched_off:
            self.renew()
        return self.token

    def renew(self) -> str:
        self.token = secrets.token_urlsafe(16)
        self.created_at = time.time()
        self.last_seen, self.switched_off = None, False
        self._save()
        log.info("Phone remote: new code (the old one no longer works)")
        return self.token

    def off(self) -> None:
        self.token, self.created_at, self.last_seen, self.switched_off = None, None, None, True
        self._save()
        log.info("Phone remote: switched off (no code works)")

    def check(self, given: Optional[str]) -> bool:
        if not self.token or not given:
            return False
        return hmac.compare_digest(given.encode("utf-8", "replace"), self.token.encode("utf-8"))

    def seen(self) -> None:
        self.last_seen = time.time()

    def status(self) -> dict:
        age = None if self.last_seen is None else max(0.0, time.time() - self.last_seen)
        return {"enabled": self.token is not None, "connected": age is not None and age <= CONNECTED_SECONDS,
                "last_seen_seconds": None if age is None else round(age, 1)}


def _store(request: Request) -> Optional[RemoteToken]:
    """The token store (main.py lifespan); None if it could not start."""
    return getattr(request.app.state, "song_remote", None)


UNAVAILABLE = {"ok": False, "code": "unavailable", "reason": "phone remote unavailable (see the service log)"}


def _local_ip(hostname: str) -> bool:
    try:
        address = ip_address(hostname)
    except ValueError:
        return False
    return not address.is_loopback and not address.is_unspecified


def lan_addresses(prefer: str = "") -> list:
    """This PC's IPv4 addresses in the LAN (name lookup of this host only,
    no connection), the one in the same /24 as ``prefer`` (the mixer) first."""
    try:
        infos = socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET)
    except OSError:
        return []
    found = []
    for info in infos:
        ip = info[4][0]
        if ip not in found and _local_ip(ip) and ip_address(ip).is_private:
            found.append(ip)
    net = prefer.rsplit(".", 1)[0] + "." if prefer.count(".") == 3 else None
    return sorted(found, key=lambda ip: not (net and ip.startswith(net)))


def remote_origin(request: Request) -> Tuple[str, bool]:
    """Where a phone in the LAN reaches the service, and whether that is a
    LAN address: the address the main page was opened under if that is a
    LAN IP (the iPad: the streaming PC's IP), else this PC's LAN address
    (opened as localhost or by name); without one, the page's own host."""
    host = request.headers.get("host", "").strip()
    name = _hostname(host)
    port = host.rsplit(":", 1)[1] if host.count(":") == 1 or "]:" in host else ""
    if _local_ip(name):
        address = ip_address(name)
        shown = f"[{name}]" if address.version == 6 else name
        return f"http://{shown}{':' + port if port else ''}", True
    cfg = request.app.state.cfg
    port = port or str(request.url.port or cfg.server.port)
    addresses = lan_addresses(cfg.mixer.ip)
    if addresses:
        return f"http://{addresses[0]}:{port}", True
    return f"http://{name or 'localhost'}:{port}", name not in ("", "localhost") and "." in name


def _refused(request: Request) -> Optional[JSONResponse]:
    store = _store(request)
    if store is not None and store.check(request.headers.get(TOKEN_HEADER)):
        store.seen()
        return None
    log.warning("Phone remote: refused %s %s (code missing, wrong or revoked)", request.method, request.url.path)
    return JSONResponse({"ok": False, "code": "token", "reason": REFUSED_REASON}, 401)


# ---- the phone ---------------------------------------------------------------

@router.get("/remote/songs", include_in_schema=False)
async def remote_page(request: Request):
    from .main import STATIC_DIR
    html = (Path(STATIC_DIR) / REMOTE_PAGE).read_text(encoding="utf-8")
    html = html.replace("__BUILD_ID__", getattr(request.app.state, "build_id", "dev"))
    # The token is in the fragment: no referrer, no caching of the page.
    return HTMLResponse(html, headers={"Cache-Control": "no-cache", "Referrer-Policy": "no-referrer"})


@router.get("/remote/api/songs/state")
async def remote_state(request: Request, have: Optional[str] = None, rev: Optional[int] = None):
    refused = _refused(request)
    if refused is not None:
        return refused
    from .songs import remote_view
    service = request.app.state.songs
    if service is None:
        return JSONResponse({"ok": False, "code": "no_songs", "reason": "song display unavailable"}, 503)
    view = remote_view(service)
    if have is not None and view["song_id"] == have and view["song"] is not None \
            and (rev is None or rev == view["layout_rev"]):
        view["song"], view["song_unchanged"] = None, True
    return {"ok": True, **view}


async def _remote_step(request: Request, direction: str, body: dict):
    refused = _refused(request)
    if refused is not None:
        return refused
    expected = body.get("expected_step") if isinstance(body, dict) else None
    if not isinstance(expected, str) or not expected:
        return JSONResponse({"ok": False, "code": "expected", "reason": "expected_step required"}, 400)
    if request.app.state.songs is None:
        return JSONResponse({"ok": False, "code": "no_songs", "reason": "song display unavailable"}, 503)
    from .songs import remote_song_step
    return await remote_song_step(request, direction, expected)


@router.post("/remote/api/songs/next")
async def remote_next(request: Request, body: dict = Body(default={})):
    return await _remote_step(request, "next", body)


@router.post("/remote/api/songs/prev")
async def remote_prev(request: Request, body: dict = Body(default={})):
    return await _remote_step(request, "back", body)


# ---- the main page -------------------------------------------------------------

def _status(request: Request):
    store = _store(request)
    if store is None:
        return JSONResponse(UNAVAILABLE, 503)
    status = {"ok": True, **store.status(), "url": None, "lan": True}
    if store.token:
        origin, status["lan"] = remote_origin(request)
        status["url"] = f"{origin}/remote/songs#t={store.token}"
    return status


@router.get("/song-remote")
async def song_remote_status(request: Request):
    """The QR code's URL (a code is made the first time), and whether a phone polls."""
    if _store(request) is not None:
        _store(request).ensure()
    return _status(request)


@router.post("/song-remote/token")
async def song_remote_new_token(request: Request):
    if _store(request) is not None:
        _store(request).renew()
    return _status(request)


@router.post("/song-remote/off")
async def song_remote_off(request: Request):
    if _store(request) is not None:
        _store(request).off()
    return _status(request)
