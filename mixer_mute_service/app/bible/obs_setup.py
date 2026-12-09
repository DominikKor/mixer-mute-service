"""The OBS browser source of the Bible overlay ("Bibel (Mixer)").

plan() says what is missing in OBS (nothing is changed); apply() carries
out exactly the plan the operator confirmed (refused if OBS changed since): one browser source showing this service's overlay page,
added hidden to each camera scene the "Bibel Cam N" keys switch. Both run
only when the operator asks for them (Bibel panel: "OBS einrichten").
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable, List

from .service import MIXER_SOURCE

BROWSER_KIND = "browser_source"
WIDTH, HEIGHT = 1920, 1080


def overlay_url(port: int) -> str:
    # OBS runs on the streaming PC next to this service.
    return f"http://127.0.0.1:{port}/overlay/bible.html"


def browser_settings(port: int) -> dict:
    return {"url": overlay_url(port), "width": WIDTH, "height": HEIGHT, "css": "",
            # Kept running while hidden: the text is there the moment it is shown.
            "shutdown": False, "restart_when_active": False, "reroute_audio": False, "fps_custom": False}


def plan(obs: Callable, scenes: List[str], port: int) -> dict:
    """{"source", "url", "steps": [{"do", "text"}], "ready"} from OBS's current state.
    obs(request_type, data) -> answer (None: OBS refused)."""
    inputs = (obs("GetInputList", {"inputKind": BROWSER_KIND}) or {}).get("inputs") or []
    exists = any(entry.get("inputName") == MIXER_SOURCE for entry in inputs)
    steps = []
    url = overlay_url(port)
    if exists:
        settings = (obs("GetInputSettings", {"inputName": MIXER_SOURCE}) or {}).get("inputSettings") or {}
        if settings.get("url") != url or settings.get("width") != WIDTH or settings.get("height") != HEIGHT:
            steps.append({"do": "settings", "text": f"Browserquelle „{MIXER_SOURCE}“ auf {url} ({WIDTH}×{HEIGHT}) stellen"})
    created = exists
    for scene in scenes:
        listed = obs("GetSceneItemList", {"sceneName": scene})
        if listed is None:
            steps.append({"do": "missing-scene", "scene": scene, "text": f"Szene „{scene}“ fehlt in OBS (übersprungen)"})
            continue
        if any(item.get("sourceName") == MIXER_SOURCE for item in listed.get("sceneItems") or []):
            continue
        if not created:
            steps.append({"do": "create", "scene": scene,
                          "text": f"Browserquelle „{MIXER_SOURCE}“ ({url}, {WIDTH}×{HEIGHT}) anlegen, ausgeblendet in „{scene}“"})
            created = True
        else:
            steps.append({"do": "add", "scene": scene, "text": f"„{MIXER_SOURCE}“ ausgeblendet zu „{scene}“ hinzufügen"})
    plan_id = hashlib.sha256(json.dumps([url, steps], sort_keys=True).encode()).hexdigest()[:16]
    return {"source": MIXER_SOURCE, "url": url, "id": plan_id,
            "steps": steps, "ready": not [s for s in steps if s["do"] != "missing-scene"]}


def apply(obs: Callable, scenes: List[str], port: int, confirmed: str) -> dict:
    """Carry out the plan the operator saw (its "id"); PlanChanged when OBS
    now needs something else, so nothing unconfirmed is done."""
    done = plan(obs, scenes, port)
    if done["id"] != confirmed:
        raise PlanChanged(done)
    for step in done["steps"]:
        if step["do"] == "settings":
            _must(obs("SetInputSettings", {"inputName": MIXER_SOURCE, "inputSettings": browser_settings(port),
                                           "overlay": True}), step)
        elif step["do"] == "create":
            _must(obs("CreateInput", {"sceneName": step["scene"], "inputName": MIXER_SOURCE, "inputKind": BROWSER_KIND,
                                      "inputSettings": browser_settings(port), "sceneItemEnabled": False}), step)
        elif step["do"] == "add":
            _must(obs("CreateSceneItem", {"sceneName": step["scene"], "sourceName": MIXER_SOURCE,
                                          "sceneItemEnabled": False}), step)
    return done


class SetupError(Exception):
    pass


class PlanChanged(Exception):
    def __init__(self, plan: dict):
        super().__init__("OBS hat sich seit der Prüfung geändert: bitte die neuen Schritte ansehen und erneut bestätigen")
        self.plan = plan


def _must(answer, step) -> None:
    if answer is None:
        raise SetupError(f"OBS hat abgelehnt: {step['text']}")
