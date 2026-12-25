"""The one client for the display agents (desktop_agent/show_image_agent.py,
port 8766 on each PC): desktop profiles, audio, songs, program files and
shutdown all go through ``call``.

Every request carries the shared agent token, so it is only ever sent to a
LAN address: a private or loopback IPv4 address. A target typed into a
setting or a program row cannot send the token anywhere else.

Speed: a song slide must reach its screen at once, whatever else the service
waits for. So the calls run in threads of their own (_LIVE_POOL for what is
being shown live, _POOL for the rest), never in the event loop's shared ones,
which a PC, OBS or a camera that does not answer can hold for seconds. Live
calls keep their connection open between two slides (_post) where the
agent does (HTTP/1.1; older agents close it, then each call opens its own).
They never ask for or use a proxy.
"""

from __future__ import annotations

import asyncio
import http.client
import io
import json
import logging
import os
import threading
import time
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote, urlsplit
import urllib.request
from ipaddress import IPv4Address
from typing import Any, Optional

log = logging.getLogger("mixer.display_agent")

AGENT_PORT = 8766
# Starting music: the agent waits up to 10 s for mpv on a cold start
# (desktop_agent IPC_CONNECT_SECONDS), so its answer may take that long.
AUDIO_TIMEOUT_SECONDS = 15.0
ACTION_UPLOAD_MAX_BYTES = 100 * 1024 * 1024
# What the operator is waiting for right now: at most one call per song screen
# plus the font questions, so these threads are never all busy.
LIVE_PATHS = frozenset({"/song", "/song/metrics", "/bible"})
_LIVE_POOL = ThreadPoolExecutor(max_workers=16, thread_name_prefix="agent-live")
_POOL = ThreadPoolExecutor(max_workers=24, thread_name_prefix="agent")
# A kept connection is used again for this long; the agent closes an idle one
# later than that (its KEEP_ALIVE_SECONDS), so it is not closed under a slide.
KEEP_CONNECTION_SECONDS = 90.0
_kept: dict = {}   # (host, port) -> [(connection, last used)], not in use now
_kept_lock = threading.Lock()


class AgentError(Exception):
    """A call that did not succeed.

    ``status`` is the status code for our own answer; ``agent_status`` and
    ``body`` are the agent's HTTP status and JSON answer when it refused.
    """

    def __init__(self, reason: str, status: int, agent_status: Optional[int] = None,
                 body: Optional[dict] = None) -> None:
        super().__init__(reason)
        self.reason = reason
        self.status = status
        self.agent_status = agent_status
        self.body = body

    def answer(self) -> dict:
        return {"ok": False, "reason": self.reason}


def agent_token(display_cfg) -> str:
    """The token, or "" when desktop display is switched off or has none."""
    if not display_cfg.enabled:
        return ""
    return os.environ.get(display_cfg.token_env, "")


def is_ready(display_cfg) -> bool:
    return bool(agent_token(display_cfg))


def allowed_target(ip: str) -> bool:
    """A private or loopback IPv4 address (never the internet)."""
    try:
        address = IPv4Address(ip)
    except ValueError:
        return False
    if address.is_unspecified or address.is_multicast or address.is_reserved:
        return False
    return address.is_private or address.is_loopback


def _take_kept(address: tuple) -> Optional[http.client.HTTPConnection]:
    """An open connection to that agent, if one is free and not too old."""
    with _kept_lock:
        free = _kept.get(address, [])
        while free:
            conn, used = free.pop()
            if time.monotonic() - used < KEEP_CONNECTION_SECONDS:
                return conn
            conn.close()
    return None


def _keep(address: tuple, conn: http.client.HTTPConnection) -> None:
    with _kept_lock:
        free = _kept.setdefault(address, [])
        if len(free) < 2:
            free.append((conn, time.monotonic()))
            return
    conn.close()


def _exchange(conn: http.client.HTTPConnection, path: str, body: bytes, headers: dict) -> tuple:
    """(status, reason, headers, body, whether the connection stays open)"""
    conn.request("POST", path, body=body, headers=headers)
    response = conn.getresponse()
    content = response.read()
    return response.status, response.reason, response.headers, content, not response.will_close


def _post(url: str, token: str, payload: dict, timeout: float) -> dict:
    """One blocking request (tests replace this function)."""
    parts = urlsplit(url)
    address = (parts.hostname, parts.port)
    body = json.dumps(payload).encode("utf-8")
    headers = {"Content-Type": "application/json", "X-Display-Token": token}
    keep = parts.path in LIVE_PATHS
    if not keep:
        headers["Connection"] = "close"
    answer = None
    conn = _take_kept(address) if keep else None
    if conn is not None:
        try:
            conn.sock.settimeout(timeout)
            answer = _exchange(conn, parts.path, body, headers)
        except (ConnectionError, http.client.BadStatusLine, http.client.CannotSendRequest, AttributeError):
            # Closed meanwhile (the agent was restarted, its PC too): once
            # more on a new connection. A slide or a font question sent twice
            # does no harm. No answer in time is not tried again.
            conn.close()
        except BaseException:
            conn.close()
            raise
    if answer is None:
        conn = http.client.HTTPConnection(*address, timeout=timeout)   # TCP_NODELAY is its default
        try:
            answer = _exchange(conn, parts.path, body, headers)
        except BaseException:
            conn.close()
            raise
    status, reason, answer_headers, content, stays = answer
    if keep and stays:
        _keep(address, conn)
    else:
        conn.close()
    if not 200 <= status < 300:
        raise urllib.error.HTTPError(url, status, reason, answer_headers, io.BytesIO(content))
    data = json.loads(content.decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("agent answer is not a JSON object")
    return data


def _post_file(url: str, token: str, filename: str, content: bytes, timeout: float) -> dict:
    req = urllib.request.Request(
        url,
        data=content,
        headers={"Content-Type": "application/octet-stream", "X-Display-Token": token,
                 "X-Upload-Filename": quote(filename, safe="")},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as response:
        data = json.loads(response.read().decode("utf-8"))
    if not isinstance(data, dict):
        raise ValueError("agent answer is not a JSON object")
    return data


def _error_body(exc: urllib.error.HTTPError) -> Optional[dict]:
    try:
        data: Any = json.loads(exc.read().decode("utf-8"))
    except (ValueError, UnicodeDecodeError, OSError, AttributeError, TypeError):
        return None
    return data if isinstance(data, dict) else None


async def call(display_cfg, target_ip: str, path: str, payload: dict, timeout: float = 3.0,
               quiet: bool = False) -> dict:
    """POST ``payload`` to ``path`` on the agent at ``target_ip``.

    Returns the agent's JSON answer, or raises AgentError:
    503 not configured, 400 address not allowed, 502 refused or unreachable.
    quiet: a refusal or no answer is logged at debug level only (a poll that
    asks every few seconds, app/media.py).
    """
    token = agent_token(display_cfg)
    if not token:
        raise AgentError("desktop display is not configured", 503)
    if not allowed_target(target_ip):
        log.warning("Display agent call to %s%s refused: not a LAN address", target_ip, path)
        raise AgentError("display agent address must be a LAN address", 400)
    url = f"http://{target_ip}:{AGENT_PORT}{path}"
    try:
        return await asyncio.get_running_loop().run_in_executor(
            _LIVE_POOL if path in LIVE_PATHS else _POOL, _post, url, token, payload, timeout)
    except urllib.error.HTTPError as exc:
        log.log(logging.DEBUG if quiet else logging.WARNING, "Display agent %s refused %s: HTTP %s",
                target_ip, path, exc.code)
        raise AgentError("display agent rejected the request", 502,
                         agent_status=exc.code, body=_error_body(exc)) from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as exc:
        log.log(logging.DEBUG if quiet else logging.WARNING, "Display agent %s unavailable for %s: %s",
                target_ip, path, exc)
        raise AgentError("display agent unavailable", 502) from exc


async def upload_action_file(display_cfg, target_ip: str, filename: str, content: bytes,
                             timeout: float = 30.0) -> dict:
    """Store one uploaded Action Button file on its selected display PC."""
    token = agent_token(display_cfg)
    if not token:
        raise AgentError("desktop display is not configured", 503)
    if not allowed_target(target_ip):
        raise AgentError("display agent address must be a LAN address", 400)
    if not isinstance(content, bytes) or not 0 < len(content) <= ACTION_UPLOAD_MAX_BYTES:
        raise AgentError("uploaded file must be between 1 byte and 100 MB", 413)
    url = f"http://{target_ip}:{AGENT_PORT}/action-file"
    try:
        return await asyncio.get_running_loop().run_in_executor(
            _POOL, _post_file, url, token, filename, content, timeout)
    except urllib.error.HTTPError as exc:
        raise AgentError("display agent rejected the upload", 502,
                         agent_status=exc.code, body=_error_body(exc)) from exc
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError, ValueError) as exc:
        raise AgentError("display agent unavailable", 502) from exc
