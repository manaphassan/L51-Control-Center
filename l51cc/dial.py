"""Service for the Huion Keydial K20 (USB 256c:0069) once it is in tablet mode: dial and pad buttons.

Why this exists
---------------
In tablet mode (`huion-switcher` + the kernel's HID-BPF program) the K20 shows up as a tablet pad. Plasma
only maps its buttons to shortcuts one by one in System Settings and has nothing at all for the dial, and
the raw dial stream cannot be used as it is: while touched it chatters +1, -1, +1, -1 about 60 times a
second, and a real click is just one extra notch in that. The *net* position is reliable (1 click = +/-1),
so `DialFilter` tracks the position and only reports a step when it leaves the chatter band.

What the service does (reads the pad read-only, never grabs it):
* every clean dial step runs the current *dial preset*: scroll, zoom, volume, brush size, undo / redo ...
* every pad button (0-17, plus 18 = the dial press) can run an L51 action or send a key shortcut; holding
  the button holds the keys (hold Space to pan, for instance)
* a button bound to ``dial:cycle`` switches to the next preset, and shows it on screen
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import select
import shlex
import signal
import struct
import subprocess
import sys
import threading
import time

from . import control, hotkeys
from .keynames import KEY_CODES

EV_SYN, EV_KEY, EV_REL = 0, 1, 2
REL_X, REL_Y, REL_HWHEEL, REL_WHEEL = 0x00, 0x01, 0x06, 0x08
REL_WHEEL_HI_RES, REL_HWHEEL_HI_RES = 0x0B, 0x0C
BTN_LEFT, BTN_RIGHT, BTN_MIDDLE = 0x110, 0x111, 0x112
KEY_LEFTCTRL = KEY_CODES["KEY_LEFTCTRL"]

_EVENT = struct.Struct("llHHi")
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
UI_SET_RELBIT = 0x40045566
UI_DEV_SETUP = 0x405C5503
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
BUS_VIRTUAL = 0x06

DEVICE_NAME = "HUION Huion Keydial_K20"          # the pad; the keyboard fallback has " Keyboard" appended
VIRTUAL_NAME = "L51 pad"
PID_FILE = os.path.join(control._RUNTIME_DIR, "dial.pid")
LAST_BUTTON_FILE = os.path.join(control._RUNTIME_DIR, "pad-last.json")   # for "press a button to find it"
IDLE_RESET_S = 1.0                               # after this much quiet the chatter band is re-learned
RECHECK_S = 2.0                                  # how often to look for the device when it is missing

EVIOCGRAB = 0x40044590
BT_ID = "0005:256C:8251"                         # bus 5 = Bluetooth; USB is 0003:256C:0069
BT_NAME = "Keydial mini"                         # "Keydial mini-021": the number is per unit

BUTTON_COUNT = 19                                # libinput pad buttons 0..18
DIAL_PRESS = 18


# Over Bluetooth there is no tablet mode: the K20 stays in keyboard mode, where its keys are ordinary keyboard keys.
# Keys 13-15 are Huion's "Ctrl+ / Alt+ / Shift+" prefix keys (modifiers). The firmware may only send those together with
# another key, in which case they cannot be told apart from the keys themselves.
BT_KEYMAP = {name_code: idx for idx, name_code in enumerate(
    KEY_CODES[n] for n in (
        "KEY_K", "KEY_G", "KEY_L", "KEY_DELETE",
        "KEY_I", "KEY_D", "KEY_B", "KEY_E",
        "KEY_S", "KEY_Z", "KEY_C", "KEY_V",
        "KEY_LEFTCTRL", "KEY_LEFTALT", "KEY_LEFTSHIFT", "KEY_ENTER",
        "KEY_SPACE", "KEY_N",
    ))}
BT_DIAL_REPORT = 3                               # the dial's radial-controller report id over Bluetooth


# --------------------------------------------------------------------------- #
# Dial presets
# --------------------------------------------------------------------------- #
MODES = {
    "scroll": "Scroll",
    "hscroll": "Scroll sideways",
    "zoom": "Zoom (Ctrl + scroll)",
    "volume": "Volume",
    "kbd_brightness": "Keyboard backlight",
    "brush_size": "Brush size ( [ and ] )",
    "undo_redo": "Undo / redo",
    "custom": "Custom keys",
}
DEFAULT_MODE = "scroll"
DEFAULT_CYCLE = ["zoom", "scroll", "brush_size"]   # what the Keydial does out of the box

# presets that are just two key shortcuts: mode -> (clockwise, counter-clockwise)
MODE_KEYS = {
    "brush_size": ("]", "["),                        # Krita, GIMP, Photoshop, Inkscape ...
    "undo_redo": ("ctrl+shift+z", "ctrl+z"),
}

# Shortcuts offered for the buttons (label, chord). The UI adds "Custom shortcut".
SHORTCUT_PRESETS = [
    ("Undo", "ctrl+z"),
    ("Redo", "ctrl+shift+z"),
    ("Save", "ctrl+s"),
    ("Brush bigger", "]"),
    ("Brush smaller", "["),
    ("Brush", "b"),
    ("Eraser", "e"),
    ("Pan (hold)", "space"),
    ("Zoom in", "ctrl+equal"),
    ("Zoom out", "ctrl+minus"),
    ("Fit to screen", "ctrl+0"),
    ("Select all", "ctrl+a"),
    ("Deselect", "ctrl+shift+a"),
    ("Hide panels", "tab"),
]


# --------------------------------------------------------------------------- #
# Key shortcuts
# --------------------------------------------------------------------------- #
_ALIASES = {
    "ctrl": "KEY_LEFTCTRL", "control": "KEY_LEFTCTRL",
    "shift": "KEY_LEFTSHIFT",
    "alt": "KEY_LEFTALT",
    "meta": "KEY_LEFTMETA", "super": "KEY_LEFTMETA", "win": "KEY_LEFTMETA",
    "space": "KEY_SPACE", "enter": "KEY_ENTER", "return": "KEY_ENTER", "tab": "KEY_TAB",
    "esc": "KEY_ESC", "escape": "KEY_ESC", "backspace": "KEY_BACKSPACE",
    "delete": "KEY_DELETE", "del": "KEY_DELETE", "insert": "KEY_INSERT",
    "home": "KEY_HOME", "end": "KEY_END", "pageup": "KEY_PAGEUP", "pagedown": "KEY_PAGEDOWN",
    "up": "KEY_UP", "down": "KEY_DOWN", "left": "KEY_LEFT", "right": "KEY_RIGHT",
    "[": "KEY_LEFTBRACE", "]": "KEY_RIGHTBRACE", "bracketleft": "KEY_LEFTBRACE", "bracketright": "KEY_RIGHTBRACE",
    "minus": "KEY_MINUS", "equal": "KEY_EQUAL", "plus": "KEY_KPPLUS",
    "comma": "KEY_COMMA", "period": "KEY_DOT", "slash": "KEY_SLASH", "backslash": "KEY_BACKSLASH",
    "semicolon": "KEY_SEMICOLON", "apostrophe": "KEY_APOSTROPHE", "grave": "KEY_GRAVE",
}
_MODIFIERS = {"KEY_LEFTCTRL", "KEY_LEFTSHIFT", "KEY_LEFTALT", "KEY_LEFTMETA"}


def parse_chord(text: str) -> list[int]:
    """"ctrl+shift+z" -> [KEY_LEFTCTRL, KEY_LEFTSHIFT, KEY_Z] (modifiers first). Raises ValueError."""
    parts = [p.strip() for p in text.strip().split("+")]
    if not text.strip() or any(not p for p in parts):
        raise ValueError("write a shortcut like ctrl+shift+z (use 'plus' for the + key)")
    names: list[str] = []
    for part in parts:
        low = part.lower()
        if low in _ALIASES:
            name = _ALIASES[low]
        elif part.upper().startswith("KEY_") and part.upper() in KEY_CODES:
            name = part.upper()
        elif len(low) == 1 and low.isalnum():
            name = f"KEY_{low.upper()}"
        elif low.startswith("f") and low[1:].isdigit():
            name = f"KEY_F{int(low[1:])}"
        else:
            raise ValueError(f"unknown key {part!r}")
        if name not in KEY_CODES:
            raise ValueError(f"unknown key {part!r}")
        names.append(name)
    mods = [n for n in dict.fromkeys(names) if n in _MODIFIERS]
    keys = [n for n in names if n not in _MODIFIERS]
    if len(keys) > 1:
        raise ValueError("a shortcut can have only one key besides Ctrl / Alt / Shift / Meta")
    return [KEY_CODES[n] for n in mods + keys]


MOUSE_ACTIONS = {
    "left": "Left click", "right": "Right click", "middle": "Middle click", "double": "Double click",
    "wheelup": "Scroll up", "wheeldown": "Scroll down",
}
MOUSE_BUTTONS = {"left": BTN_LEFT, "right": BTN_RIGHT, "middle": BTN_MIDDLE}
_MOUSE_MODS = {"ctrl": "KEY_LEFTCTRL", "shift": "KEY_LEFTSHIFT", "alt": "KEY_LEFTALT", "meta": "KEY_LEFTMETA", "win": "KEY_LEFTMETA"}


def parse_mouse(text: str) -> tuple[list[int], str]:
    """"ctrl+left" -> ([KEY_LEFTCTRL], "left"). Raises ValueError."""
    parts = [p.strip().lower() for p in text.split("+")]
    action = parts[-1]
    if action not in MOUSE_ACTIONS:
        raise ValueError(f"unknown mouse action {action!r}; choose one of: {', '.join(MOUSE_ACTIONS)}")
    mods = []
    for part in parts[:-1]:
        if part not in _MOUSE_MODS:
            raise ValueError(f"unknown modifier {part!r}")
        code = KEY_CODES[_MOUSE_MODS[part]]
        if code not in mods:
            mods.append(code)
    return mods, action


def chord_text(text: str) -> str:
    """Readable form of a chord ("ctrl+shift+z" -> "Ctrl+Shift+Z"); the Meta key is called Super, as on Linux."""
    out = []
    for part in text.split("+"):
        part = part.strip()
        out.append("Super" if part.lower() in ("meta", "super", "win") else part.capitalize() if len(part) > 1 else part.upper())
    return "+".join(out)


# Huion's own default layout for this device (their Windows / macOS driver), buttons 0-17.
HUION_LAYOUT = {
    0: "action:open_huion",          # "Settings Preview"
    1: "action:volume_down", 2: "action:volume_up", 3: "keys:meta+l",
    4: "keys:]", 5: "keys:[", 6: "keys:b", 7: "keys:e",
    8: "keys:l", 9: "keys:ctrl+d", 10: "keys:ctrl+t", 11: "keys:ctrl+shift+n",
    12: "keys:ctrl", 13: "keys:alt", 14: "keys:shift", 15: "keys:ctrl+alt+z",
    16: "keys:space", 17: "keys:ctrl+s",
}

# Physical position of each button on the K20: index -> (row, column, row span, column span).
BUTTON_GRID = {
    0: (0, 0, 1, 1), 1: (0, 1, 1, 1), 2: (0, 2, 1, 1), 3: (0, 3, 1, 1),
    4: (1, 0, 1, 1), 5: (1, 1, 1, 1), 6: (1, 2, 1, 1), 7: (1, 3, 1, 1),
    8: (2, 0, 1, 1), 9: (2, 1, 1, 1), 10: (2, 2, 1, 1), 11: (2, 3, 1, 1),
    12: (3, 0, 1, 1), 13: (3, 1, 1, 1), 14: (3, 2, 1, 1), 15: (3, 3, 2, 1),
    16: (4, 0, 1, 2), 17: (4, 2, 1, 1),
}

DIVIDERS = {1: "Highest: every click", 2: "High: every 2nd click", 3: "Medium: every 3rd click",
            4: "Low: every 4th click", 5: "Lowest: every 5th click"}


# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
def _valid_binding(value: str) -> bool:
    try:
        validate_binding(value, check_action=False)
    except ValueError:
        return False
    return True


def settings() -> dict:
    cfg = control.load_config()
    mode = cfg.get("dial_mode", DEFAULT_MODE)
    cycle = [m for m in (cfg.get("dial_cycle") or []) if m in MODES]
    cycle = list(dict.fromkeys(cycle)) or list(DEFAULT_CYCLE)
    try:
        divider = min(max(int(cfg.get("dial_divider", 1)), 1), max(DIVIDERS))
    except (TypeError, ValueError):
        divider = 1
    buttons = {DIAL_PRESS: "dial:cycle"}
    if cfg.get("creative_mode"):
        # Saved bindings below take priority, including deliberately disabled keys.
        buttons.update({0: "keys:ctrl+z", 1: "keys:ctrl+shift+z", 2: "keys:[", 3: "keys:]",
                        16: "keys:space", 17: "keys:ctrl+s"})
    saved = cfg.get("pad_buttons")
    if isinstance(saved, dict):
        for key, value in saved.items():
            try:
                idx = int(key)
            except (TypeError, ValueError):
                continue
            if 0 <= idx < BUTTON_COUNT and isinstance(value, str) and _valid_binding(value):
                buttons[idx] = value
    return {
        "enabled": bool(cfg.get("dial_enabled", True)),
        "mode": mode if mode in MODES else DEFAULT_MODE,
        "invert": bool(cfg.get("dial_invert", False)),
        "cycle": cycle,
        "custom_cw": str(cfg.get("dial_custom_cw", "")),
        "custom_ccw": str(cfg.get("dial_custom_ccw", "")),
        "osd": bool(cfg.get("dial_osd", True)),
        "divider": divider,
        "buttons": buttons,
    }


def validate_binding(value: str, check_action: bool = True) -> str:
    """Return the cleaned binding or raise ValueError.

    Forms: "" / "none", "keys:<chord>", "mouse:[mods+]<action>", "run:<command>", "action:<l51 action key>",
    "dial:cycle", "dial:mode:<mode>".
    """
    value = (value or "").strip()
    if value in ("", "none"):
        return "none"
    kind, _sep, rest = value.partition(":")
    if kind == "keys":
        if not rest.strip():
            raise ValueError("write a shortcut like ctrl+shift+z")
        parse_chord(rest)
        return f"keys:{rest.strip()}"
    if kind == "mouse":
        parse_mouse(rest)
        return f"mouse:{rest.strip().lower()}"
    if kind == "run":
        if not shlex.split(rest):
            raise ValueError("write the command to run")
        return f"run:{rest.strip()}"
    if kind == "action":
        if check_action:
            from .actions import all_actions

            if rest not in all_actions():
                raise ValueError(f"unknown action {rest!r}")
        return f"action:{rest}"
    if value == "dial:cycle":
        return value
    if kind == "dial" and rest.startswith("mode:") and rest[5:] in MODES:
        return value
    raise ValueError(f"unknown binding {value!r}")


def save_settings(*, enabled: bool | None = None, mode: str | None = None, invert: bool | None = None,
                  cycle: list[str] | None = None, custom_cw: str | None = None, custom_ccw: str | None = None,
                  osd: bool | None = None, divider: int | None = None) -> None:
    updates: dict = {}
    if enabled is not None:
        updates["dial_enabled"] = bool(enabled)
    if mode is not None:
        if mode not in MODES:
            raise ValueError(f"unknown dial mode {mode!r}; choose one of: {', '.join(MODES)}")
        updates["dial_mode"] = mode
    if invert is not None:
        updates["dial_invert"] = bool(invert)
    if cycle is not None:
        bad = [m for m in cycle if m not in MODES]
        if bad or not cycle:
            raise ValueError("the dial needs at least one valid preset")
        updates["dial_cycle"] = list(dict.fromkeys(cycle))
    for key, value in (("dial_custom_cw", custom_cw), ("dial_custom_ccw", custom_ccw)):
        if value is not None:
            if value.strip():
                parse_chord(value)
            updates[key] = value.strip()
    if osd is not None:
        updates["dial_osd"] = bool(osd)
    if divider is not None:
        if divider not in DIVIDERS:
            raise ValueError(f"sensitivity must be one of {sorted(DIVIDERS)} (clicks per step)")
        updates["dial_divider"] = int(divider)
    if updates:
        control.save_config(**updates)


def set_button(index: int, binding: str) -> None:
    """Bind pad button `index` (0-18). Raises ValueError for a bad index or binding."""
    if not 0 <= index < BUTTON_COUNT:
        raise ValueError(f"button must be 0-{BUTTON_COUNT - 1}")
    binding = validate_binding(binding)
    saved = dict(control.load_config().get("pad_buttons") or {})
    saved[str(index)] = binding
    control.save_config(pad_buttons=saved)


def apply_layout(name: str) -> None:
    """"huion" = Huion's default button layout, "clear" = every button (except the dial press) does nothing."""
    if name == "huion":
        layout = {str(i): b for i, b in HUION_LAYOUT.items()}
    elif name == "clear":
        layout = {str(i): "none" for i in range(DIAL_PRESS)}
    else:
        raise ValueError("layout must be 'huion' or 'clear'")
    saved = dict(control.load_config().get("pad_buttons") or {})
    saved.update(layout)
    control.save_config(pad_buttons=saved)


def describe(binding: str, long: bool = False) -> str:
    """Readable text for a binding (shown on the key in the window)."""
    kind, _sep, rest = binding.partition(":")
    if binding in ("", "none"):
        return "Nothing" if long else "—"
    if kind == "keys":
        return chord_text(rest)
    if kind == "mouse":
        mods, act = parse_mouse(rest)
        names = [n.capitalize() for n in rest.split("+")[:-1]]
        return "+".join(names + [MOUSE_ACTIONS[act]])
    if kind == "run":
        return f"Run {rest}" if long else rest.split()[0].rsplit("/", 1)[-1]
    if kind == "action":
        try:
            from .actions import all_actions

            label = all_actions()[rest].label
            return label if long else label.replace(" page", "")
        except Exception:
            return rest
    if binding == "dial:cycle":
        return "Next dial preset" if long else "Next preset"
    if kind == "dial" and rest.startswith("mode:") and rest[5:] in MODES:
        return "Dial: " + MODES[rest[5:]].split(" (")[0]
    return binding


def next_mode(current: str, cycle: list[str]) -> str:
    if current in cycle:
        return cycle[(cycle.index(current) + 1) % len(cycle)]
    return cycle[0]


def key_name(index: int) -> str:
    """How a pad button is called on screen and on the command line: key 1-18, or the dial press."""
    return "dial press" if index == DIAL_PRESS else f"key {index + 1}"


def parse_key(text: str) -> int:
    """"4" -> 3 (keys are numbered 1-18 for people); "dial" -> 18. Raises ValueError."""
    text = text.strip().lower()
    if text in ("dial", "press", "dial-press"):
        return DIAL_PRESS
    try:
        n = int(text)
    except ValueError:
        raise ValueError("key must be a number from 1 to 18, or 'dial'") from None
    if not 1 <= n <= DIAL_PRESS:
        raise ValueError("key must be a number from 1 to 18, or 'dial'")
    return n - 1


def button_index(code: int) -> int | None:
    """Evdev pad button code -> libinput's pad button number (BTN_0..9 are 0-9, BTN_A.. are 10-18)."""
    if 0x100 <= code <= 0x109:
        return code - 0x100
    if 0x130 <= code <= 0x138:
        return 10 + code - 0x130
    return None


# --------------------------------------------------------------------------- #
# The filter
# --------------------------------------------------------------------------- #
class DialFilter:
    """Turns the chattering +/-1 notch stream into clean steps.

    While touched, the raw position flips between two neighbouring values (a band of width 2).
    A real click moves the whole band by one. `out` is the lower edge of the band: a step is
    reported when `raw` climbs above `out + 1` (band moved up) or drops below `out` (band moved
    down). The first event after a quiet period decides which band we are in.
    """

    def __init__(self, idle_reset: float = IDLE_RESET_S) -> None:
        self.idle_reset = idle_reset
        self.raw = 0
        self.out: int | None = None
        self.last = 0.0

    def feed(self, delta: int, now: float | None = None) -> int:
        """Add a raw notch change; returns the clean steps it produced (+n clockwise, -n counter)."""
        now = time.monotonic() if now is None else now
        if self.out is None or now - self.last > self.idle_reset:
            self.raw = 0
            self.out = None
        self.last = now
        self.raw += delta
        if self.out is None:
            self.out = min(self.raw, 0)       # raw is +1 -> band {0,1}; raw is -1 -> band {-1,0}
            return 0
        steps = 0
        while self.raw > self.out + 1:
            self.out += 1
            steps += 1
        while self.raw < self.out:
            self.out -= 1
            steps -= 1
        return steps


# --------------------------------------------------------------------------- #
# Output
# --------------------------------------------------------------------------- #
class VirtualPad:
    """One uinput device that can type shortcuts and scroll.

    It also declares pointer axes and buttons (never used) so libinput and Plasma treat it as an ordinary
    keyboard + mouse combination and deliver its wheel events.
    """

    def __init__(self) -> None:
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        self.down: set[int] = set()
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_REL)
        for code in list(range(1, 249)) + [BTN_LEFT, BTN_RIGHT, BTN_MIDDLE]:
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
        for rel in (REL_X, REL_Y, REL_HWHEEL, REL_WHEEL, REL_WHEEL_HI_RES, REL_HWHEEL_HI_RES):
            fcntl.ioctl(self.fd, UI_SET_RELBIT, rel)
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0x51C1, 1, VIRTUAL_NAME.encode(), 0)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        time.sleep(0.2)   # let the compositor notice the new device

    def _emit(self, etype: int, code: int, value: int) -> None:
        os.write(self.fd, _EVENT.pack(0, 0, etype, code, value))

    def _sync(self) -> None:
        self._emit(EV_SYN, 0, 0)

    def keys_down(self, codes: list[int]) -> None:
        for code in codes:
            self._emit(EV_KEY, code, 1)
            self.down.add(code)
        self._sync()

    def keys_up(self, codes: list[int]) -> None:
        for code in reversed(codes):
            self._emit(EV_KEY, code, 0)
            self.down.discard(code)
        self._sync()

    def tap(self, codes: list[int]) -> None:
        self.keys_down(codes)
        self.keys_up(codes)

    def scroll(self, direction: int, ctrl: bool = False) -> None:
        """direction: +1 scrolls up (away from you), -1 scrolls down."""
        if ctrl:
            self.keys_down([KEY_LEFTCTRL])
        self._emit(EV_REL, REL_WHEEL_HI_RES, 120 * direction)
        self._emit(EV_REL, REL_WHEEL, direction)
        self._sync()
        if ctrl:
            self.keys_up([KEY_LEFTCTRL])

    def mouse_button(self, code: int, value: int) -> None:
        self._emit(EV_KEY, code, value)
        if value:
            self.down.add(code)
        else:
            self.down.discard(code)
        self._sync()

    def hscroll(self, direction: int) -> None:
        """direction: +1 scrolls right."""
        self._emit(EV_REL, REL_HWHEEL_HI_RES, 120 * direction)
        self._emit(EV_REL, REL_HWHEEL, direction)
        self._sync()

    def close(self) -> None:
        try:
            if self.down:
                self.keys_up(sorted(self.down))
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


def _run_action_async(key: str) -> None:
    from .actions import run_action

    threading.Thread(target=run_action, args=(key,), daemon=True).start()


def _osd(text: str) -> None:
    try:
        from .actions import osd

        osd(text)
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# Service
# --------------------------------------------------------------------------- #
def device_ready() -> bool:
    """True when a K20 is plugged in and has been put into tablet mode."""
    from . import health

    return bool(health._huion_devices().get("00000069", False))


def bluetooth_present() -> bool:
    """True when a Huion Keydial mini is connected over Bluetooth."""
    import glob

    return bool(glob.glob(f"/sys/bus/hid/devices/{BT_ID}.*"))


def find_bt_keyboard() -> str | None:
    """/dev/input/eventN of the Bluetooth Keydial's keyboard (its keys), or None."""
    try:
        text = open("/proc/bus/input/devices").read()
    except OSError:
        return None
    for block in text.split("\n\n"):
        m = re.search(r'N: Name="(.*)"', block)
        if (m and m.group(1).startswith(BT_NAME) and m.group(1).endswith(" Keyboard")
                and "Vendor=256c" in block and "Product=8251" in block):
            ev = re.search(r"\b(event\d+)\b", block)
            if ev:
                return f"/dev/input/{ev.group(1)}"
    return None


def find_bt_dial() -> str | None:
    """/dev/hidrawN of the Bluetooth Keydial's dial interface (the radial controller), or None."""
    import glob

    for node in sorted(glob.glob("/sys/class/hidraw/hidraw*")):
        dev = os.path.realpath(os.path.join(node, "device"))
        if BT_ID not in dev.upper():
            continue
        try:
            with open(os.path.join(dev, "report_descriptor"), "rb") as f:
                if b"\x09\x0e" in f.read():          # Generic Desktop: System Multi-Axis Controller
                    return "/dev/" + os.path.basename(node)
        except OSError:
            continue
    return None


def connection() -> str | None:
    """"usb" when the K20 is in tablet mode, "bluetooth" when it is connected wirelessly, else None."""
    if device_ready():
        return "usb"
    return "bluetooth" if bluetooth_present() else None


def bt_access() -> bool | None:
    """True/False if the Bluetooth Keydial's keyboard and dial can be read, None when it is not connected."""
    if not bluetooth_present():
        return None
    nodes = [find_bt_keyboard(), find_bt_dial()]
    return all(n is not None and os.access(n, os.R_OK) for n in nodes)


class DialService:
    def __init__(self, dump: bool = False) -> None:
        self.dump = dump
        self.filter = DialFilter()
        self.srcs: dict[int, str] = {}            # open device fd -> "usb" | "btkeys" | "btdial"
        self._grabbed: set[int] = set()
        self._bt_pressed = False
        self.pad: VirtualPad | None = None
        self.held: dict[int, object] = {}         # pad button -> function that lets go of what it is holding
        self._acc = 0                             # clicks collected towards the next dial action
        self._stop = False
        self._cfg = settings()
        self._cfg_mtime = 0.0
        self._next_check = 0.0
        self._warned = False

    # ----------------------------------------------------------- lifecycle
    def stop(self, *_a) -> None:
        self._stop = True

    def _open(self) -> None:
        if device_ready():
            self._open_usb()
        elif bluetooth_present():
            self._open_bluetooth()

    def _open_node(self, node: str | None, kind: str) -> bool:
        if node is None:
            return False
        try:
            fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
        except PermissionError:
            if not self._warned:
                print(f"dial: no permission to read {node}; re-run the L51 installer (udev rule)", file=sys.stderr)
                self._warned = True
            return False
        except OSError:
            return False
        self.srcs[fd] = kind
        print(f"dial: reading {node}", file=sys.stderr, flush=True)
        return True

    def _open_usb(self) -> None:
        if self._open_node(hotkeys.find_event_node(DEVICE_NAME), "usb"):
            self._warned = False
            self.filter = DialFilter()

    def _open_bluetooth(self) -> None:
        """Keyboard mode over Bluetooth: the keys are keyboard keys, the dial press is on the radial-controller interface."""
        if self._open_node(find_bt_keyboard(), "btkeys"):
            self._warned = False
            self._bt_pressed = False
            self._open_node(find_bt_dial(), "btdial")
            self._sync_grab()

    def _sync_grab(self) -> None:
        """Hold the Keydial's keyboard while the service is on, so its keys do not type letters into your apps.

        The grab is dropped by the kernel if this process dies, and here when the service is turned off.
        """
        want = self._cfg["enabled"]
        for fd, kind in self.srcs.items():
            if kind != "btkeys":
                continue
            if want and fd not in self._grabbed:
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 1)
                    self._grabbed.add(fd)
                except OSError:
                    pass
            elif not want and fd in self._grabbed:
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 0)
                except OSError:
                    pass
                self._grabbed.discard(fd)

    def _close(self) -> None:
        for fd in list(self.srcs):
            if fd in self._grabbed:
                try:
                    fcntl.ioctl(fd, EVIOCGRAB, 0)
                except OSError:
                    pass
            try:
                os.close(fd)
            except OSError:
                pass
        self.srcs.clear()
        self._grabbed.clear()
        self._release_held()

    def _release_held(self) -> None:
        for release in list(self.held.values()):
            try:
                release()
            except OSError:
                pass
        self.held.clear()

    # ---------------------------------------------------------------- loop
    def run(self) -> int:
        os.makedirs(control._RUNTIME_DIR, exist_ok=True)
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        try:
            while not self._stop:
                if not self.srcs:
                    now = time.monotonic()
                    if now >= self._next_check:
                        self._next_check = now + RECHECK_S
                        self._open()
                    if not self.srcs:
                        time.sleep(0.25)
                        continue
                ready, _w, _x = select.select(list(self.srcs), [], [], 0.5)
                for fd in ready:
                    if fd in self.srcs:
                        self._read(fd)
                self._reload_settings()
                self._sync_grab()
        finally:
            self._close()
            if self.pad:
                self.pad.close()
            try:
                os.remove(PID_FILE)
            except OSError:
                pass
        return 0

    def _reload_settings(self) -> None:
        try:
            mtime = os.stat(control._CONFIG_FILE).st_mtime
        except OSError:
            mtime = 0.0
        if mtime != self._cfg_mtime:
            self._cfg_mtime = mtime
            self._cfg = settings()

    def _read(self, fd: int) -> None:
        kind = self.srcs.get(fd)
        try:
            data = os.read(fd, 4096 if kind == "btdial" else _EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:                  # unplugged / disconnected
            self._close()
            return
        if kind == "btdial":
            self.handle_bt_dial(data)
            return
        for off in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
            _s, _u, etype, code, value = _EVENT.unpack_from(data, off)
            if kind == "btkeys":
                if etype == EV_KEY:
                    self.handle_bt_key(code, value)
            else:
                self.handle(etype, code, value)

    def handle(self, etype: int, code: int, value: int) -> None:
        if etype == EV_REL and code == REL_WHEEL and value:
            steps = self.filter.feed(1 if value > 0 else -1)
            for _ in range(abs(steps)):
                self.click(1 if steps > 0 else -1)
        elif etype == EV_KEY and value in (0, 1):
            idx = button_index(code)
            if idx is not None:
                self.button(idx, value == 1)

    def handle_bt_key(self, code: int, value: int) -> None:
        """A key of the Bluetooth Keydial (an ordinary keyboard key). Auto-repeat (2) is ignored."""
        idx = BT_KEYMAP.get(code)
        if idx is not None and value in (0, 1):
            self.button(idx, value == 1)

    def handle_bt_dial(self, report: bytes) -> None:
        """Dial-interface report over Bluetooth: [id 3, 0xf1, flags, ...]. Only the press is usable.

        flags: bit 0 = pressed, bit 1 = touched. The rotation bytes that follow are noise in this mode.
        """
        if len(report) < 3 or report[0] != BT_DIAL_REPORT:
            return
        pressed = bool(report[2] & 1)
        if pressed != self._bt_pressed:
            self._bt_pressed = pressed
            self.button(DIAL_PRESS, pressed)

    # -------------------------------------------------------------- output
    def _pad(self) -> VirtualPad:
        if self.pad is None:
            self.pad = VirtualPad()
        return self.pad

    def click(self, direction: int) -> None:
        """One clean dial click; a step is made every `divider` clicks in the same direction."""
        divider = self._cfg["divider"]
        if divider > 1:
            if self._acc and (self._acc > 0) != (direction > 0):
                self._acc = 0
            self._acc += direction
            if abs(self._acc) < divider:
                return
            self._acc = 0
        self.step(direction)

    def step(self, direction: int) -> None:
        """One dial action; direction +1 = clockwise."""
        if self.dump:
            print("step", "clockwise" if direction > 0 else "counter-clockwise", flush=True)
            return
        cfg = self._cfg
        if not cfg["enabled"]:
            return
        if cfg["invert"]:
            direction = -direction
        mode = cfg["mode"]
        try:
            if mode == "scroll":
                self._pad().scroll(-direction)             # clockwise scrolls down
            elif mode == "hscroll":
                self._pad().hscroll(direction)
            elif mode == "zoom":
                self._pad().scroll(direction, ctrl=True)   # clockwise zooms in
            elif mode == "volume":
                _run_action_async("volume_up" if direction > 0 else "volume_down")
            elif mode == "kbd_brightness":
                _run_action_async("kbd_up" if direction > 0 else "kbd_down")
            elif mode in MODE_KEYS or mode == "custom":
                if mode == "custom":
                    cw, ccw = cfg["custom_cw"], cfg["custom_ccw"]
                else:
                    cw, ccw = MODE_KEYS[mode]
                chord = cw if direction > 0 else ccw
                if chord:
                    self._pad().tap(parse_chord(chord))
        except (OSError, ValueError) as exc:
            print(f"dial: cannot run {mode} ({exc})", file=sys.stderr)

    def set_mode(self, mode: str) -> None:
        if self.dump:
            print("dial mode ->", mode, flush=True)
        else:
            save_settings(mode=mode)
            self._cfg["mode"] = mode
        if self._cfg["osd"] and not self.dump:
            _osd(f"Dial: {MODES[mode]}")

    def button(self, index: int, down: bool) -> None:
        """A pad button went down or up."""
        if down:
            self._note_button(index)
        if self.dump:
            print(f"{key_name(index)} {'down' if down else 'up'}", flush=True)
            return
        if not self._cfg["enabled"]:
            return
        binding = self._cfg["buttons"].get(index, "none")
        kind, _sep, rest = binding.partition(":")
        try:
            if kind == "keys":
                if down:
                    codes = parse_chord(rest)
                    pad = self._pad()
                    pad.keys_down(codes)
                    self.held[index] = lambda pad=pad, codes=codes: pad.keys_up(codes)
                else:
                    self._let_go(index)
            elif kind == "mouse":
                self._mouse(index, rest, down)
            elif not down:
                return
            elif kind == "run":
                subprocess.Popen(shlex.split(rest), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            elif kind == "action":
                _run_action_async(rest)
            elif binding == "dial:cycle":
                self.set_mode(next_mode(self._cfg["mode"], self._cfg["cycle"]))
            elif kind == "dial" and rest.startswith("mode:"):
                self.set_mode(rest[5:])
        except (OSError, ValueError) as exc:
            print(f"dial: button {index} failed ({exc})", file=sys.stderr)

    def _let_go(self, index: int) -> None:
        release = self.held.pop(index, None)
        if release:
            release()

    def _mouse(self, index: int, spec: str, down: bool) -> None:
        mods, action = parse_mouse(spec)
        pad = self._pad()
        if action in MOUSE_BUTTONS:                       # held while the button is held
            code = MOUSE_BUTTONS[action]
            if down:
                pad.keys_down(mods)
                pad.mouse_button(code, 1)

                def release(pad=pad, code=code, mods=mods) -> None:
                    pad.mouse_button(code, 0)
                    pad.keys_up(mods)

                self.held[index] = release
            else:
                self._let_go(index)
            return
        if not down:
            return
        pad.keys_down(mods)
        if action == "double":
            for _ in range(2):
                pad.mouse_button(BTN_LEFT, 1)
                pad.mouse_button(BTN_LEFT, 0)
        else:
            pad.scroll(1 if action == "wheelup" else -1)
        pad.keys_up(mods)

    @staticmethod
    def _note_button(index: int) -> None:
        """Tell the window which button was pressed (it highlights that row)."""
        try:
            with open(LAST_BUTTON_FILE, "w") as f:
                json.dump({"button": index, "t": time.time()}, f)
        except OSError:
            pass


# --------------------------------------------------------------------------- #
# Helpers used by the UI / CLI / tray
# --------------------------------------------------------------------------- #
def service_running() -> bool:
    return control._pid_running(PID_FILE)


def ensure_service() -> None:
    control._ensure_process(PID_FILE, "dial")


def stop_service() -> None:
    pid = control._pid_from(PID_FILE)
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def last_button() -> tuple[int, float] | None:
    """(button, timestamp) of the most recent pad button press, or None."""
    try:
        with open(LAST_BUTTON_FILE) as f:
            data = json.load(f)
        return int(data["button"]), float(data["t"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def can_read_device() -> bool | None:
    """True/False if the pad node is readable, None when the pad is not there."""
    node = hotkeys.find_event_node(DEVICE_NAME)
    if node is None:
        return None
    return os.access(node, os.R_OK)
