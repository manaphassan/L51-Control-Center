"""Scenes (one-click bundles of keyboard look + fan mode + CPU power), snapshots and Boost.

A scene part set to None is left untouched. Snapshots let temporary states (Boost, game
auto-switch, quiet hours) put everything back exactly as it was.
"""

from __future__ import annotations

import copy
import json
import os
import time

from . import control, curves
from .hw import Fans, HardwareError, Keyboard
from .power import PROFILES, Power

DEFAULT_SCENES: dict[str, dict] = {
    "gaming": {
        "title": "Gaming",
        "subtitle": "Performance power, key glow, quick fans",
        "icon": "l51-game-symbolic",
        "kbd": {"effect": "reactive", "brightness": 255, "color": [255, 255, 255], "speed": 60},
        "fans": {"mode": "curve", "curve": "gaming"},
        "power": {"profile": "performance"},
    },
    "work": {
        "title": "Work",
        "subtitle": "Balanced power, calm white keys",
        "icon": "l51-work-symbolic",
        "kbd": {"effect": "none", "brightness": 150, "color": [255, 255, 255], "speed": 50},
        "fans": {"mode": "auto"},
        "power": {"profile": "balanced"},
    },
    "night": {
        "title": "Night",
        "subtitle": "Quiet power, lights off, calm fans",
        "icon": "l51-moon-symbolic",
        "kbd": {"effect": "none", "brightness": 0, "color": [255, 255, 255], "speed": 50},
        "fans": {"mode": "curve", "curve": "quiet"},
        "power": {"profile": "quiet"},
    },
    "stream": {
        "title": "Stream",
        "subtitle": "Balanced power, music-reactive lights",
        "icon": "l51-broadcast-symbolic",
        "kbd": {"effect": "music", "brightness": 255, "color": [255, 255, 255], "speed": 55},
        "fans": {"mode": "curve", "curve": "balanced"},
        "power": {"profile": "balanced"},
    },
    "creative": {
        "title": "Creative",
        "subtitle": "Performance power, warm white keys, discrete GPU and Huion shortcuts",
        "icon": "applications-graphics-symbolic",
        "kbd": {"effect": "none", "brightness": 160, "color": [255, 230, 200], "speed": 50},
        "fans": {"mode": "auto"},
        "power": {"profile": "performance"},
        "creative_mode": True,
    },
}

_RUNTIME = control._RUNTIME_DIR
SNAPSHOTS = os.path.join(_RUNTIME, "snapshots.json")


# --------------------------------------------------------------------------- #
# Scene storage
# --------------------------------------------------------------------------- #
def load_scenes() -> dict[str, dict]:
    """Defaults merged with the user's saved scenes (saved ones win; custom ones are added)."""
    scenes = copy.deepcopy(DEFAULT_SCENES)
    saved = control.load_config().get("scenes")
    if isinstance(saved, dict):
        for key, scene in saved.items():
            if isinstance(scene, dict):
                # A pre-existing user scene named Creative must not inherit new hardware settings.
                if key == "creative" and not scene.get("creative_mode"):
                    scenes[key] = dict(scene)
                else:
                    scenes[key] = {**scenes.get(key, {}), **scene}
    for key, scene in scenes.items():
        scene["builtin"] = key in DEFAULT_SCENES and (key != "creative" or bool(scene.get("creative_mode")))
    return scenes


def save_scene(key: str, scene: dict) -> None:
    saved = dict(control.load_config().get("scenes") or {})
    saved[key] = {k: v for k, v in scene.items() if k != "builtin"}
    control.save_config(scenes=saved)


def delete_scene(key: str) -> None:
    """Custom scenes are removed; built-ins are reset to their defaults."""
    saved = dict(control.load_config().get("scenes") or {})
    saved.pop(key, None)
    control.save_config(scenes=saved)


def slugify(title: str) -> str:
    key = "".join(c.lower() if c.isalnum() else "-" for c in title).strip("-")
    return key or "scene"


def unique_key(title: str) -> str:
    scenes = load_scenes()
    base = slugify(title)
    key, i = base, 2
    while key in scenes:
        key, i = f"{base}-{i}", i + 1
    return key


# --------------------------------------------------------------------------- #
# Reading the current state
# --------------------------------------------------------------------------- #
def current_parts(kbd: Keyboard | None = None) -> dict:
    """The live settings in the same shape a scene uses."""
    kbd = kbd or Keyboard.detect()
    parts: dict = {}
    if kbd.available:
        st = control.kbd_live_state(kbd)
        parts["kbd"] = {
            "effect": st["effect"], "brightness": st["brightness"],
            "color": list(st["color"]), "speed": st["speed"],
        }
    fs = control.fan_state()
    if fs["mode"] == "curve":
        parts["fans"] = {"mode": "curve", "points": [list(p) for p in fs["points"]]}
    elif fs["mode"] == "manual":
        parts["fans"] = {"mode": "manual", "percent": fs["percent"]}
    else:
        parts["fans"] = {"mode": "auto"}
    power = Power()
    if power.available():
        st = power.read()
        parts["power"] = {"pl1": st.pl1, "pl2": st.pl2, "turbo": st.turbo, "epp": st.epp}
    return parts


def scene_from_current(title: str, icon: str = "l51-star-symbolic") -> dict:
    return {"title": title, "subtitle": "Saved from your current settings", "icon": icon, **current_parts()}


def _curve_points(fans_part: dict) -> list[tuple[int, int]]:
    if "points" in fans_part:
        return curves.sanitize(fans_part["points"])
    return list(curves.PRESETS.get(fans_part.get("curve", curves.DEFAULT_CURVE), curves.PRESETS["balanced"]))


def matches(scene: dict, parts: dict | None = None) -> bool:
    """True when the live settings equal what the scene would set."""
    parts = parts or current_parts()
    k = scene.get("kbd")
    if k:
        live = parts.get("kbd")
        if not live:
            return False
        if k.get("effect") != live["effect"] or int(k.get("brightness", live["brightness"])) != live["brightness"]:
            return False
        if k.get("effect") != "none" and k.get("speed") not in (None, live["speed"]):
            return False
        if k.get("effect") in ("none", "breathing", "blink", "music-pulse", "reactive-pulse") and k.get("color") not in (
            None, live["color"]
        ) and int(k.get("brightness", 1)) > 0:
            return False
    f = scene.get("fans")
    if f:
        live = parts["fans"]
        if f["mode"] != live["mode"]:
            return False
        if f["mode"] == "manual" and f.get("percent") != live.get("percent"):
            return False
        if f["mode"] == "curve" and [list(p) for p in _curve_points(f)] != [list(p) for p in live["points"]]:
            return False
    p = scene.get("power")
    if p:
        live = parts.get("power")
        if not live:
            return False
        want = PROFILES[p["profile"]][2] if "profile" in p else p
        if (want.get("pl1"), want.get("pl2"), want.get("turbo"), want.get("epp")) != (
            live["pl1"], live["pl2"], live["turbo"], live["epp"]
        ):
            return False
    return True


def active_scene() -> str | None:
    parts = current_parts()
    for key, scene in load_scenes().items():
        if matches(scene, parts):
            return key
    return None


# --------------------------------------------------------------------------- #
# Applying
# --------------------------------------------------------------------------- #
def apply_parts(parts: dict, persist: bool = True) -> list[str]:
    """Apply scene parts. Returns human-readable problems (empty when everything worked)."""
    problems: list[str] = []
    k = parts.get("kbd")
    if k:
        kbd = Keyboard.detect()
        try:
            control.kbd_apply(
                kbd,
                brightness=k.get("brightness"),
                color=k.get("color"),
                effect=k.get("effect", "none"),
                speed=k.get("speed"),
                persist=persist,
            )
        except HardwareError as exc:
            problems.append(f"keyboard: {exc}")
    f = parts.get("fans")
    if f:
        fans = Fans()
        try:
            mode = f.get("mode", "auto")
            if mode == "auto":
                control.set_fan_auto(fans)
            elif mode == "manual":
                control.set_fan_manual(fans, int(f.get("percent", 60)))
            else:
                control.set_fan_curve(fans, _curve_points(f), persist=False)
        except HardwareError as exc:
            problems.append(f"fans: {exc}")
            try:
                control.set_fan_auto(fans)
            except HardwareError:
                pass
    p = parts.get("power")
    if p:
        power = Power()
        if not power.available():
            problems.append("power: not available")
        else:
            try:
                if "profile" in p:
                    control.power_apply(power, profile=p["profile"], persist=persist)
                else:
                    control.power_apply(power, persist=persist, **{
                        k2: p[k2] for k2 in ("pl1", "pl2", "turbo", "epp") if k2 in p})
            except HardwareError as exc:
                problems.append(f"power: {exc}")
    return problems


def apply_scene(key: str, persist: bool = True) -> list[str]:
    scenes = load_scenes()
    if key not in scenes:
        raise HardwareError(f"unknown scene {key!r}")
    scene = scenes[key]
    problems = apply_parts(scene, persist=persist)
    # Temporary game/quiet-hour snapshots own hardware only, not workspace preferences.
    creative = bool(scene.get("creative_mode"))
    if persist and creative != bool(control.load_config().get("creative_mode")):
        try:
            control.save_config(creative_mode=creative)
        except OSError as exc:
            problems.append(f"workspace: {exc}")
    return problems


# --------------------------------------------------------------------------- #
# Snapshots (Boost, game auto-switch, quiet hours)
# --------------------------------------------------------------------------- #
def _read_snapshots() -> dict:
    try:
        with open(SNAPSHOTS) as f:
            return json.load(f)
    except (OSError, ValueError):
        return {}


def _write_snapshots(data: dict) -> None:
    os.makedirs(_RUNTIME, exist_ok=True)
    tmp = SNAPSHOTS + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f)
    os.replace(tmp, SNAPSHOTS)


def take_snapshot(name: str) -> None:
    data = _read_snapshots()
    if name not in data:   # never overwrite the original with an already-modified state
        data[name] = {"parts": current_parts(), "at": time.time()}
        _write_snapshots(data)


def has_snapshot(name: str) -> bool:
    return name in _read_snapshots()


def restore_snapshot(name: str) -> list[str]:
    data = _read_snapshots()
    snap = data.pop(name, None)
    _write_snapshots(data)
    if not snap:
        return []
    return apply_parts(snap["parts"], persist=False)


# --------------------------------------------------------------------------- #
# Boost
# --------------------------------------------------------------------------- #
BOOST_PARTS = {"fans": {"mode": "manual", "percent": 100}, "power": {"profile": "performance"}}


def boost_active() -> bool:
    return has_snapshot("boost")


def boost_toggle() -> tuple[bool, list[str]]:
    """Turn Boost on/off. Returns (now_active, problems)."""
    if boost_active():
        return False, restore_snapshot("boost")
    take_snapshot("boost")
    problems = apply_parts(BOOST_PARTS, persist=False)
    return True, problems
