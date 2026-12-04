"""Actions that hotkeys (and the UI) can trigger. Each returns a short message for the on-screen display."""

from __future__ import annotations

import shutil
import subprocess
from dataclasses import dataclass
from typing import Callable

from . import control
from .effects import EFFECTS
from .hw import COLORS, Fans, HardwareError, Keyboard
from .power import PROFILES, Power


@dataclass
class Action:
    key: str
    label: str
    run: Callable[[], str]
    repeat: bool = False   # keep firing while the key is held


def osd(text: str, icon: str = "l51cc") -> None:
    """Show text on screen: Plasma's OSD if available, else a notification."""
    if shutil.which("gdbus"):
        subprocess.Popen(
            [
                "gdbus", "call", "--session",
                "--dest", "org.kde.plasmashell",
                "--object-path", "/org/kde/osdService",
                "--method", "org.kde.osdService.showText",
                icon, text,
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    elif shutil.which("notify-send"):
        subprocess.Popen(["notify-send", "-t", "1500", "-i", icon, "L51", text])


def _kbd() -> Keyboard:
    kbd = Keyboard.detect()
    if not kbd.available:
        raise HardwareError("keyboard backlight not available")
    return kbd


def _pct(kbd: Keyboard, level: int) -> int:
    return round(level * 100 / max(1, kbd.max_brightness))


def open_app() -> str:
    control.launch_window()
    return ""


def open_page(page: str) -> Callable[[], str]:
    def run() -> str:
        control.launch_window(page)
        return ""

    return run


def kbd_toggle() -> str:
    kbd = _kbd()
    live = kbd.get_brightness()
    if live > 0:
        control.kbd_apply(kbd, brightness=0, persist=False)
        return "Keyboard light off"
    st = control.kbd_state(kbd)
    control.kbd_apply(kbd, brightness=st["brightness"] or kbd.max_brightness)
    return "Keyboard light on"


def _kbd_step(direction: int) -> Callable[[], str]:
    def run() -> str:
        kbd = _kbd()
        step = max(1, kbd.max_brightness // 10)
        st = control.kbd_state(kbd)
        level = st["brightness"] if kbd.get_brightness() > 0 else 0
        level = max(0, min(kbd.max_brightness, level + direction * step))
        control.kbd_apply(kbd, brightness=level)
        return f"Keyboard brightness {_pct(kbd, level)}%"

    return run


def kbd_next_effect() -> str:
    kbd = _kbd()
    keys = list(EFFECTS)
    cur = control.kbd_state(kbd)["effect"]
    nxt = keys[(keys.index(cur) + 1) % len(keys)] if cur in keys else keys[0]
    control.kbd_apply(kbd, effect=nxt)
    return f"Keyboard: {EFFECTS[nxt]}"


def kbd_next_color() -> str:
    kbd = _kbd()
    names = list(COLORS)
    cur = tuple(control.kbd_state(kbd)["color"])
    idx = next((i for i, n in enumerate(names) if COLORS[n] == cur), -1)
    name = names[(idx + 1) % len(names)]
    control.kbd_apply(kbd, color=COLORS[name], effect="none")
    return f"Keyboard colour: {name.capitalize()}"


def kbd_music_toggle() -> str:
    kbd = _kbd()
    cur = control.kbd_state(kbd)["effect"]
    if cur.startswith("music"):
        control.kbd_apply(kbd, effect="none")
        return "Music lighting off"
    control.kbd_apply(kbd, effect="music")
    return "Music lighting on"


def fan_auto() -> str:
    control.set_fan_auto(Fans())
    return "Fans: automatic"


def fan_max() -> str:
    control.set_fan_manual(Fans(), 100)
    return "Fans: maximum"


def fan_toggle_max() -> str:
    fans = Fans()
    if control.fan_state()["mode"] == "manual":
        control.set_fan_auto(fans)
        return "Fans: automatic"
    control.set_fan_manual(fans, 100)
    return "Fans: maximum"


def power_profile(name: str) -> Callable[[], str]:
    def run() -> str:
        control.power_apply(Power(), profile=name)
        return f"CPU power: {PROFILES[name][0]}"

    return run


def power_next() -> str:
    power = Power()
    names = list(PROFILES)
    cur = Power.matching_profile(power.read())
    name = names[(names.index(cur) + 1) % len(names)] if cur in names else names[0]
    control.power_apply(power, profile=name)
    return f"CPU power: {PROFILES[name][0]}"


def turbo_toggle() -> str:
    power = Power()
    on = not power.read().turbo
    control.power_apply(power, turbo=on)
    return f"CPU turbo {'on' if on else 'off'}"


ACTIONS: dict[str, Action] = {}


def _add(key: str, label: str, fn: Callable[[], str], repeat: bool = False) -> None:
    ACTIONS[key] = Action(key, label, fn, repeat)


_add("none", "Do nothing (pass through)", lambda: "")
_add("open_app", "Open L51 Control Center", open_app)
for _page, _title in (("dashboard", "Dashboard"), ("keyboard", "Keyboard"), ("fans", "Fans"), ("power", "Power")):
    _add(f"open_{_page}", f"Open {_title} page", open_page(_page))
_add("kbd_toggle", "Keyboard light on / off", kbd_toggle)
_add("kbd_up", "Keyboard brighter", _kbd_step(+1), repeat=True)
_add("kbd_down", "Keyboard dimmer", _kbd_step(-1), repeat=True)
_add("kbd_next_effect", "Next keyboard animation", kbd_next_effect)
_add("kbd_next_color", "Next keyboard colour", kbd_next_color)
_add("kbd_music", "Music lighting on / off", kbd_music_toggle)
_add("fan_auto", "Fans: automatic", fan_auto)
_add("fan_max", "Fans: maximum", fan_max)
_add("fan_toggle_max", "Fans: toggle maximum / automatic", fan_toggle_max)
for _p, (_t, _s, _x) in PROFILES.items():
    _add(f"power_{_p}", f"CPU power: {_t}", power_profile(_p))
_add("power_next", "CPU power: next profile", power_next)
_add("turbo_toggle", "CPU turbo on / off", turbo_toggle)


def run_action(key: str) -> None:
    """Run an action by key and show its result; errors are shown instead of raised."""
    action = ACTIONS.get(key)
    if action is None or key == "none":
        return
    try:
        msg = action.run()
    except HardwareError as exc:
        msg = f"{action.label}: {exc}"
    except Exception as exc:  # a hotkey must never take the service down
        msg = f"{action.label} failed: {exc}"
    if msg:
        osd(msg)
