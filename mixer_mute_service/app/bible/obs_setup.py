"""The OBS browser source of the Bible overlay ("Bibel (Mixer)").

plan() says what is missing in OBS (nothing is changed); apply() carries
out exactly the plan the operator confirmed (refused if OBS changed since):
one browser source showing this service's overlay page, enabled in every
scene: the page itself shows the passage or is transparent (nothing in OBS
is switched, so studio mode and the preview do not matter), and it follows
every cut. An item left hidden (by the old "Bibeltext live" key) is enabled. Both run only when the operator asks for them
(Bibel panel: "OBS einrichten").

All scenes rather than one nested "Bibel" scene: every scene keeps its own
item of the one source, so a scene can be left out or moved by hand in OBS,
an existing setup (the source in Cam 1 and Cam 2) just gets the other
scenes, and nothing changes how the scenes themselves are built. Two kinds
of scene are left out, so the text is never drawn twice or shrunk:
- a helper scene that only sits inside other scenes (e.g. "Preview
  Scene") and is never put on air by a key;
- a scene that already shows the text through a scene nested in it.
"""

from __future__ import annotations

import hashlib
import json
from typing import Callable, Iterable, List

from .service import MIXER_SOURCE

BROWSER_KIND = "browser_source"
WIDTH, HEIGHT = 1920, 1080


def overlay_url(port: int) -> str:
    # OBS runs on the streaming PC next to this service.
    return f"http://127.0.0.1:{port}/overlay/bible.html"


def browser_settings(port: int) -> dict:
    return {"url": overlay_url(port), "width": WIDTH, "height": HEIGHT, "css": "",
            # Kept running: the text is there the moment it is shown.
            "shutdown": False, "restart_when_active": False, "reroute_audio": False, "fps_custom": False}


SCENE_SOURCE = "OBS_SOURCE_TYPE_SCENE"


def _scene_names(obs: Callable) -> List[str]:
    """OBS's scenes, top to bottom as in its scene list."""
    scenes = (obs("GetSceneList", None) or {}).get("scenes") or []
    named = [entry for entry in scenes if isinstance(entry.get("sceneName"), str)]
    named.sort(key=lambda entry: -entry.get("sceneIndex", 0) if isinstance(entry.get("sceneIndex"), int) else 0)
    return [entry["sceneName"] for entry in named]


def plan(obs: Callable, port: int, on_air: Iterable[str] = ()) -> dict:
    """{"source", "url", "steps": [{"do", "text"}], "ready"} from OBS's current state.
    obs(request_type, data) -> answer (None: OBS refused). on_air: the
    scenes the keys put on air (never left out as a helper scene)."""
    inputs = (obs("GetInputList", {"inputKind": BROWSER_KIND}) or {}).get("inputs") or []
    exists = any(entry.get("inputName") == MIXER_SOURCE for entry in inputs)
    steps = []
    url = overlay_url(port)
    if exists:
        settings = (obs("GetInputSettings", {"inputName": MIXER_SOURCE}) or {}).get("inputSettings") or {}
        if settings.get("url") != url or settings.get("width") != WIDTH or settings.get("height") != HEIGHT:
            steps.append({"do": "settings", "text": f"Browserquelle „{MIXER_SOURCE}“ auf {url} ({WIDTH}×{HEIGHT}) stellen"})
    scenes = _scene_names(obs)
    if not scenes:
        steps.append({"do": "missing-scene", "text": "OBS hat keine Szenen"})
    listed = {scene: (obs("GetSceneItemList", {"sceneName": scene}) or {}).get("sceneItems") or [] for scene in scenes}
    children = {scene: [item.get("sourceName") for item in items
                        if item.get("sourceType") == SCENE_SOURCE and not item.get("isGroup")
                        and item.get("sourceName") in listed]
                for scene, items in listed.items()}
    nested = {child for found in children.values() for child in found}
    has = {scene: any(item.get("sourceName") == MIXER_SOURCE for item in items) for scene, items in listed.items()}
    on_air = set(on_air)

    def via(scene, seen=()):
        """The nested scene the text already shows through, if any."""
        for child in children[scene]:
            if child not in seen and (has[child] or via(child, (*seen, scene))):
                return child
        return None

    # Nested scenes first: a scene that shows them gets no second copy.
    order, done = [], set()

    def visit(scene, seen=()):
        if scene in done or scene in seen:
            return
        for child in children[scene]:
            visit(child, (*seen, scene))
        done.add(scene)
        order.append(scene)
    for scene in scenes:
        visit(scene)
    planned = {}
    created = exists
    for scene in order:
        if has[scene]:
            item = next(item for item in listed[scene] if item.get("sourceName") == MIXER_SOURCE)
            if not item.get("sceneItemEnabled", True) and isinstance(item.get("sceneItemId"), int):
                planned[scene] = {"do": "enable", "scene": scene, "item": item["sceneItemId"],
                                  "text": f"„{MIXER_SOURCE}“ in „{scene}“ einblenden (die Seite blendet selbst aus)"}
            continue
        if scene in nested and scene not in on_air:
            planned[scene] = {"do": "skip", "scene": scene,
                              "text": f"„{scene}“ steckt nur in anderen Szenen: ausgelassen"}
            continue
        inner = via(scene)
        if inner is not None:
            planned[scene] = {"do": "skip", "scene": scene,
                              "text": f"„{scene}“ zeigt den Text schon über „{inner}“: ausgelassen"}
            continue
        has[scene] = True
        if not created:
            planned[scene] = {"do": "create", "scene": scene,
                              "text": f"Browserquelle „{MIXER_SOURCE}“ ({url}, {WIDTH}×{HEIGHT}) anlegen, in „{scene}“"}
            created = True
        else:
            planned[scene] = {"do": "add", "scene": scene, "text": f"„{MIXER_SOURCE}“ zu „{scene}“ hinzufügen"}
    # Carried out in the planned order (the source is created first), listed as OBS lists the scenes.
    work = [planned[scene] for scene in order if scene in planned and planned[scene]["do"] != "skip"]
    notes = [planned[scene] for scene in scenes if scene in planned and planned[scene]["do"] == "skip"]
    steps += work + notes
    plan_id = hashlib.sha256(json.dumps([url, steps], sort_keys=True).encode()).hexdigest()[:16]
    return {"source": MIXER_SOURCE, "url": url, "id": plan_id, "steps": steps,
            "scenes": [scene for scene in scenes if has[scene]],
            "ready": not [s for s in steps if s["do"] not in ("missing-scene", "skip")]}


def apply(obs: Callable, port: int, confirmed: str, on_air: Iterable[str] = ()) -> dict:
    """Carry out the plan the operator saw (its "id"); PlanChanged when OBS
    now needs something else, so nothing unconfirmed is done."""
    done = plan(obs, port, on_air)
    if done["id"] != confirmed:
        raise PlanChanged(done)
    for step in done["steps"]:
        if step["do"] == "settings":
            _must(obs("SetInputSettings", {"inputName": MIXER_SOURCE, "inputSettings": browser_settings(port),
                                           "overlay": True}), step)
        elif step["do"] == "create":
            _must(obs("CreateInput", {"sceneName": step["scene"], "inputName": MIXER_SOURCE, "inputKind": BROWSER_KIND,
                                      "inputSettings": browser_settings(port), "sceneItemEnabled": True}), step)
        elif step["do"] == "add":
            _must(obs("CreateSceneItem", {"sceneName": step["scene"], "sourceName": MIXER_SOURCE,
                                          "sceneItemEnabled": True}), step)
        elif step["do"] == "enable":
            _must(obs("SetSceneItemEnabled", {"sceneName": step["scene"], "sceneItemId": step["item"],
                                              "sceneItemEnabled": True}), step)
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
