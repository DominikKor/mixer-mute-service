"""What a display agent can show besides files ("features" in its /info).

The agent's own clock ("clock:") and web links in their own browser window
need an agent that knows them: an older one would refuse the start (400) or
open the link as a tab. The service asks the agent's /info before such a
start; an agent that does not name the feature gets nothing, and the answer
says to update it. A positive answer is remembered for a few minutes (the
same agent process), a negative one is asked again next time (an update
fixes it).
"""

from __future__ import annotations

import logging
import time
from typing import Optional

from fastapi import Request

log = logging.getLogger("mixer.agent_features")

CACHE_SECONDS = 300.0
NAMES = {"clock": "die eigene Uhr", "web": "Webseiten im eigenen Fenster",
         "monitors": "Videos, Webseiten und die Uhr auf mehreren Monitoren",
         "song_monitors": "die Liedanzeige auf mehreren Monitoren",
         "bible": "den Bibeltext im Aussehen der Einblendung"}


def needed(path: str) -> Optional[str]:
    """The feature a profile's path needs from the agent, or None."""
    from .profile_kind import is_clock, is_web_url

    if is_clock(path):
        return "clock"
    if is_web_url(path):
        return "web"
    return None


async def missing_reason(request: Request, target: str, feature: str) -> Optional[str]:
    """None when the agent at target has the feature (or cannot be asked: the
    start then fails as any other would); else why it is not sent (German,
    for the page)."""
    from .agent_update import _agent_info, agent_pcs

    cache = getattr(request.app.state, "agent_features", None)
    if cache is None:
        cache = request.app.state.agent_features = {}
    known = cache.get(target)
    if known and known[1] > time.monotonic() and feature in known[0]:
        return None
    info = await _agent_info(request, target)
    if not info.get("present"):
        return None
    features = info.get("features")
    features = set(features) if isinstance(features, list) else set()
    if feature in features:
        cache[target] = (features, time.monotonic() + CACHE_SECONDS)
        return None
    pc = target
    try:
        pc = next((item["name"] for item in await agent_pcs(request) if item["pc"] == target), target)
    except Exception:  # noqa: BLE001 - the name is nice to have
        log.debug("Name of %s not available", target, exc_info=True)
    version = info.get("version") or "unbekannt"
    log.warning("Agent %s (version %s) does not know %s; not sent", target, version, feature)
    return (f"Der Display Service auf {pc} (Version {version}) kennt {NAMES[feature]} noch nicht; "
            f"bitte über UPDATE aktualisieren.")
