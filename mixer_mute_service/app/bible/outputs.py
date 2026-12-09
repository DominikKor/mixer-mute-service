"""Where a Bible passage is shown ("Ausgaben" in the Bibel settings).

An output is OBS (the browser source „Bibel (Mixer)“ in the scene on air)
or one monitor of a PC with the display agent, each as a lower third
("lower", Bauchbinde) or the whole picture ("full", Vollbild):

    {"kind": "obs", "mode": "lower"}
    {"kind": "screen", "ip": "192.168.188.11", "monitor": 2, "mode": "full"}

"Bibeltext live" (and a program row's verse key) shows the passage on all
of them at once; paging and clearing follow on all of them. Each output is
tried on its own: one that fails (OBS closed, a PC off) is reported and the
others still show the text.

Settings from before outputs had one "layout" for the OBS overlay: they
become the OBS output in that form. "layout" stays in the settings as the
OBS output's form (the overlay page and older pages read it).
"""

from __future__ import annotations

from typing import Dict, List, Optional

from .. import display_agent
from ..config import MAX_DESKTOP_MONITORS
from .errors import BibleError

OBS = "obs"
SCREEN = "screen"
MODES = ("lower", "full")
MAX_SCREENS = 8


def default_outputs(layout: str = "lower") -> List[dict]:
    return [{"kind": OBS, "mode": layout if layout in MODES else "lower"}]


def clean(value) -> List[dict]:
    """The outputs of a request or file, checked; BibleError (German) when
    one is not valid. OBS at most once, each PC monitor at most once."""
    if not isinstance(value, list):
        raise BibleError("outputs: eine Liste")
    out: List[dict] = []
    seen = set()
    for entry in value:
        if not isinstance(entry, dict):
            raise BibleError("outputs: jede Ausgabe ist ein Objekt")
        mode = entry.get("mode")
        if mode not in MODES:
            raise BibleError("outputs: mode lower oder full")
        if entry.get("kind") == OBS and set(entry) == {"kind", "mode"}:
            key = (OBS,)
            item = {"kind": OBS, "mode": mode}
        elif entry.get("kind") == SCREEN and set(entry) == {"kind", "ip", "monitor", "mode"}:
            ip, monitor = entry["ip"], entry["monitor"]
            if not isinstance(ip, str) or not display_agent.allowed_target(ip):
                raise BibleError("outputs: ip muss eine LAN-Adresse sein")
            if type(monitor) is not int or not 1 <= monitor <= MAX_DESKTOP_MONITORS:
                raise BibleError(f"outputs: monitor 1 bis {MAX_DESKTOP_MONITORS}")
            key = (SCREEN, ip, monitor)
            item = {"kind": SCREEN, "ip": ip, "monitor": monitor, "mode": mode}
        else:
            raise BibleError("outputs: kind obs oder screen (ip, monitor)")
        if key in seen:
            raise BibleError("outputs: jede Ausgabe nur einmal")
        seen.add(key)
        out.append(item)
    if len(out) > MAX_SCREENS + 1:
        raise BibleError(f"outputs: höchstens {MAX_SCREENS} Monitore")
    return out


def key(output: dict) -> str:
    """An output's key: "obs", or "<ip>:<monitor>" for a monitor."""
    return OBS if output["kind"] == OBS else f"{output['ip']}:{output['monitor']}"


def obs_output(outputs: List[dict]) -> Optional[dict]:
    return next((output for output in outputs if output["kind"] == OBS), None)


def screens(outputs: List[dict]) -> List[dict]:
    return [output for output in outputs if output["kind"] == SCREEN]


def page_layout(outputs: List[dict]) -> str:
    """The page size of the passage: a lower third as soon as one output is
    one (all outputs page together, so they always show the same verses;
    the whole picture then shows a shorter page)."""
    return "full" if outputs and all(output["mode"] == "full" for output in outputs) else "lower"


def retarget(outputs: List[dict], moves: Dict[str, str]) -> List[dict]:
    """A PC's address changed (Ziel-PCs): its monitors move with it. Two that
    end up on the same monitor become one."""
    moved: List[dict] = []
    seen = set()
    for output in outputs:
        if output["kind"] == SCREEN:
            output = {**output, "ip": moves.get(output["ip"], output["ip"])}
            key = (output["ip"], output["monitor"])
        else:
            key = (OBS,)
        if key not in seen:
            seen.add(key)
            moved.append(output)
    return moved
