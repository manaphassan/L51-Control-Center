"""Hotkey service: turns Fn chords and the laptop's special keys into app actions.

How it works
------------
* The firmware does not tell the OS about "Fn" as a key. Pressing Fn only produces a bare
  scancode (0x6f) on the "AT Translated Set 2 keyboard", so Fn+Space looks like Space.
  The service tracks that scancode; while Fn is held it grabs the keyboard exclusively
  (EVIOCGRAB) and re-injects every key you did not bind through a uinput clone, so the
  rest of the system sees no difference. The grab lasts only as long as Fn is held.
* The "TUXEDO Keyboard" device only carries special keys (backlight, touchpad, rfkill),
  so it is grabbed permanently; bound keys run an action, others are forwarded unchanged.

If the service dies, the kernel drops its grabs automatically and the keyboard keeps working.
"""

from __future__ import annotations

import fcntl
import json
import os
import re
import select
import signal
import struct
import sys
import threading
import time
from dataclasses import dataclass, field

from . import control
from .keynames import KEY_NAMES

EV_SYN, EV_KEY, EV_MSC = 0, 1, 4
MSC_SCAN = 4
SYN_REPORT = 0
FN_SCANCODE = 0x6F
FN_MAX_HOLD_S = 8.0          # safety: never keep the grab longer than this

_EVENT = struct.Struct("llHHi")

# ioctl numbers (linux/input.h, linux/uinput.h)
EVIOCGRAB = 0x40044590
EVIOCGKEY_96 = (2 << 30) | (96 << 16) | (0x45 << 8) | 0x18
UI_DEV_CREATE = 0x5501
UI_DEV_DESTROY = 0x5502
UI_DEV_SETUP = 0x405C5503
UI_SET_EVBIT = 0x40045564
UI_SET_KEYBIT = 0x40045565
BUS_VIRTUAL = 0x06

RUNTIME = control._RUNTIME_DIR
PID_FILE = os.path.join(RUNTIME, "hotkeys.pid")
GAMEMODE_FILE = os.path.join(RUNTIME, "gamemode")
META_KEYS = ("KEY_LEFTMETA", "KEY_RIGHTMETA")
LEARN_REQUEST = os.path.join(RUNTIME, "hotkey-learn.request")
LEARN_RESULT = os.path.join(RUNTIME, "hotkey-learn.result")

# binding id -> action key.  Ids look like "fn+alt+KEY_SPACE" (Fn chord on the main keyboard,
# modifiers in the fixed order ctrl, alt, shift, meta) or "KEY_KBDILLUMTOGGLE" (a dedicated key
# on the special-keys device).
DEFAULT_BINDINGS = {
    "fn+alt+KEY_SPACE": "open_app",
    "fn+KEY_GRAVE": "media_play_pause",
    "fn+KEY_B": "boost_toggle",
    "fn+KEY_G": "game_mode_toggle",
    "fn+KEY_1": "scene:gaming",
    "fn+KEY_2": "scene:work",
    "fn+KEY_3": "scene:night",
    "fn+KEY_4": "scene:stream",
    "KEY_KBDILLUMTOGGLE": "kbd_toggle",
    "KEY_KBDILLUMUP": "kbd_up",
    "KEY_KBDILLUMDOWN": "kbd_down",
    "KEY_LIGHTS_TOGGLE": "kbd_next_effect",
}

FRIENDLY = {
    "KEY_KBDILLUMTOGGLE": "Backlight toggle key",
    "KEY_KBDILLUMUP": "Backlight brighter key",
    "KEY_KBDILLUMDOWN": "Backlight dimmer key",
    "KEY_LIGHTS_TOGGLE": "Backlight mode key",
    "KEY_F21": "Touchpad toggle key",
    "KEY_RFKILL": "Airplane mode key",
}


# modifier key codes -> canonical modifier name
MOD_NAMES = {
    "KEY_LEFTCTRL": "ctrl", "KEY_RIGHTCTRL": "ctrl",
    "KEY_LEFTALT": "alt", "KEY_RIGHTALT": "alt",
    "KEY_LEFTSHIFT": "shift", "KEY_RIGHTSHIFT": "shift",
    "KEY_LEFTMETA": "meta", "KEY_RIGHTMETA": "meta",
}
MOD_ORDER = ("ctrl", "alt", "shift", "meta")
KEY_LABELS = {
    "KEY_GRAVE": "` ~", "KEY_SPACE": "Space", "KEY_MINUS": "-", "KEY_EQUAL": "=",
    "KEY_ESC": "Esc", "KEY_BACKSPACE": "Backspace", "KEY_PAGEUP": "Page Up", "KEY_PAGEDOWN": "Page Down",
}


def friendly_name(binding_id: str) -> str:
    if binding_id in FRIENDLY:
        return FRIENDLY[binding_id]
    parts = binding_id.split("+")
    key = parts[-1]
    pretty = KEY_LABELS.get(key) or key.removeprefix("KEY_").replace("_", " ").title()
    if key.startswith("KEY_F") and key[5:].isdigit():
        pretty = key[4:]
    if parts[0] == "fn":
        mods = [m.capitalize() for m in parts[1:-1]]
        return " + ".join(["Fn", *mods, pretty])
    return f"{pretty} key"


def chord_id(mods, key_name: str) -> str:
    """Canonical binding id for an Fn chord: fn+<mods in fixed order>+<key>."""
    ordered = [m for m in MOD_ORDER if m in set(mods)]
    return "+".join(["fn", *ordered, key_name])


def bindings() -> dict[str, str]:
    """Saved bindings merged over the defaults."""
    merged = dict(DEFAULT_BINDINGS)
    saved = control.load_config().get("hotkeys")
    if isinstance(saved, dict):
        merged.update({str(k): str(v) for k, v in saved.items()})
    return merged


def set_binding(binding_id: str, action: str | None) -> None:
    """Save a binding; action None removes a user binding (defaults become 'none')."""
    saved = dict(control.load_config().get("hotkeys") or {})
    if action is None:
        saved.pop(binding_id, None)
    else:
        saved[binding_id] = action
    control.save_config(hotkeys=saved)


# --------------------------------------------------------------------------- #
# Device helpers
# --------------------------------------------------------------------------- #
def find_event_node(name: str) -> str | None:
    """Return /dev/input/eventN for the input device called `name`."""
    try:
        text = open("/proc/bus/input/devices").read()
    except OSError:
        return None
    for block in text.split("\n\n"):
        m = re.search(r'N: Name="(.*)"', block)
        if m and m.group(1) == name:
            ev = re.search(r"\b(event\d+)\b", block)
            if ev:
                return f"/dev/input/{ev.group(1)}"
    return None


def key_capabilities(event_node: str) -> list[int]:
    """Key codes a device can emit, from sysfs."""
    path = f"/sys/class/input/{os.path.basename(event_node)}/device/capabilities/key"
    words = open(path).read().split()
    bits = 0
    for i, w in enumerate(reversed(words)):
        bits |= int(w, 16) << (64 * i)
    return [c for c in range(768) if bits >> c & 1]


class VirtualKeyboard:
    """A uinput keyboard that re-emits forwarded events."""

    def __init__(self, name: str, codes: list[int]) -> None:
        self.name = name
        self.fd = os.open("/dev/uinput", os.O_WRONLY | os.O_NONBLOCK)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_KEY)
        fcntl.ioctl(self.fd, UI_SET_EVBIT, EV_SYN)
        for code in codes:
            fcntl.ioctl(self.fd, UI_SET_KEYBIT, code)
        setup = struct.pack("HHHH80sI", BUS_VIRTUAL, 0x1209, 0x51C0, 1, name.encode()[:79], 0)
        fcntl.ioctl(self.fd, UI_DEV_SETUP, setup)
        fcntl.ioctl(self.fd, UI_DEV_CREATE)
        self.down: set[int] = set()

    def _emit(self, etype: int, code: int, value: int) -> None:
        os.write(self.fd, _EVENT.pack(0, 0, etype, code, value))

    def key(self, code: int, value: int) -> None:
        self._emit(EV_KEY, code, value)
        if value:
            self.down.add(code)
        else:
            self.down.discard(code)

    def sync(self) -> None:
        self._emit(EV_SYN, SYN_REPORT, 0)

    def release_all(self) -> None:
        if self.down:
            for code in list(self.down):
                self.key(code, 0)
            self.sync()

    def close(self) -> None:
        try:
            self.release_all()
            fcntl.ioctl(self.fd, UI_DEV_DESTROY)
        finally:
            os.close(self.fd)


@dataclass
class SourceSpec:
    name: str            # input device name
    role: str            # "chord": main keyboard, grab while Fn is held; "keys": grab permanently
    virtual_name: str


DEFAULT_SOURCES = [
    SourceSpec("AT Translated Set 2 keyboard", "chord", "L51 Fn chords"),
    SourceSpec("TUXEDO Keyboard", "keys", "L51 special keys"),
]


@dataclass
class _Source:
    spec: SourceSpec
    node: str
    fd: int
    vk: VirtualKeyboard
    grabbed: bool = False
    consumed: set = field(default_factory=set)
    dirty: bool = False
    fn_down: bool = False
    fn_since: float = 0.0
    held_mods: dict = field(default_factory=dict)   # code -> modifier name, currently held
    pending_mods: list = field(default_factory=list)  # held but not forwarded yet
    swallowed_mods: set = field(default_factory=set)  # part of a handled chord: drop their release
    permanent: bool = False                          # game mode: keep the grab after Fn is released


class HotkeyService:
    def __init__(self, sources: list[SourceSpec] | None = None, runner=None) -> None:
        self.specs = sources if sources is not None else DEFAULT_SOURCES
        self.sources: dict[int, _Source] = {}
        self.runner = runner or self._run_action_threaded
        self.table = bindings()
        self._cfg_mtime = 0.0
        self._stop = False

    # ------------------------------------------------------------ lifecycle
    def open(self) -> None:
        for spec in self.specs:
            node = find_event_node(spec.name)
            if node is None:
                print(f"hotkeys: device {spec.name!r} not found, skipping", file=sys.stderr)
                continue
            try:
                fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
                vk = VirtualKeyboard(spec.virtual_name, key_capabilities(node))
            except OSError as exc:
                print(f"hotkeys: cannot use {spec.name!r}: {exc}", file=sys.stderr)
                continue
            src = _Source(spec, node, fd, vk)
            self.sources[fd] = src
            if spec.role == "keys":
                self._grab(src, True)

    def close(self) -> None:
        for src in self.sources.values():
            src.permanent = False
            try:
                self._grab(src, False)
                src.vk.close()
                os.close(src.fd)
            except OSError:
                pass
        self.sources.clear()

    def stop(self, *_a) -> None:
        self._stop = True

    # ---------------------------------------------------------------- grabs
    def _grab(self, src: _Source, on: bool) -> None:
        if src.grabbed == on:
            return
        try:
            fcntl.ioctl(src.fd, EVIOCGRAB, 1 if on else 0)
        except OSError:
            return
        src.grabbed = on
        if not on:
            self._reset_after_grab(src)

    @staticmethod
    def _reset_chord_state(src: _Source) -> None:
        """Drop pending chord bookkeeping but keep the grab (game mode)."""
        for code in list(src.pending_mods):
            src.vk.key(code, 1)
            src.vk.key(code, 0)
        src.pending_mods.clear()
        src.held_mods.clear()
        src.swallowed_mods.clear()
        src.consumed.clear()

    @staticmethod
    def _reset_after_grab(src: _Source) -> None:
        src.vk.release_all()   # never leave a forwarded key stuck down
        src.consumed.clear()
        src.held_mods.clear()
        src.pending_mods.clear()
        src.swallowed_mods.clear()

    def _any_key_held(self, src: _Source) -> bool:
        try:
            buf = bytearray(96)
            fcntl.ioctl(src.fd, EVIOCGKEY_96, buf, True)
            return any(buf)
        except OSError:
            return True   # unknown: be safe and do not grab

    def _follow_game_mode(self) -> None:
        want = os.path.exists(GAMEMODE_FILE)
        for src in self.sources.values():
            if src.spec.role != "chord":
                continue
            if want and not src.permanent:
                if src.grabbed or not self._any_key_held(src):
                    self._grab(src, True)
                    src.permanent = src.grabbed
            elif not want and src.permanent:
                src.permanent = False
                if not src.fn_down:
                    self._grab(src, False)

    # ---------------------------------------------------------------- events
    def run(self) -> int:
        os.makedirs(RUNTIME, exist_ok=True)
        with open(PID_FILE, "w") as f:
            f.write(str(os.getpid()))
        signal.signal(signal.SIGTERM, self.stop)
        signal.signal(signal.SIGINT, self.stop)
        try:
            self.open()
            if not self.sources:
                print("hotkeys: no input devices available", file=sys.stderr)
                return 1
            while not self._stop:
                r, _w, _x = select.select(list(self.sources), [], [], 0.25)
                for fd in r:
                    self._read(self.sources[fd])
                self._housekeeping()
        finally:
            self.close()
            try:
                os.remove(PID_FILE)
            except OSError:
                pass
        return 0

    def _read(self, src: _Source) -> None:
        try:
            data = os.read(src.fd, _EVENT.size * 64)
        except BlockingIOError:
            return
        except OSError:
            self._stop = True
            return
        for off in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
            _s, _us, etype, code, value = _EVENT.unpack_from(data, off)
            self.handle(src, etype, code, value)

    def handle(self, src: _Source, etype: int, code: int, value: int) -> None:
        if src.spec.role == "chord" and etype == EV_MSC and code == MSC_SCAN and value == FN_SCANCODE:
            self._fn_toggle(src)
            return
        if etype == EV_KEY and src.grabbed:
            self._key(src, code, value)
        elif etype == EV_SYN and src.grabbed and src.dirty:
            src.vk.sync()
            src.dirty = False

    def _fn_toggle(self, src: _Source) -> None:
        if not src.fn_down:
            src.fn_down = True
            src.fn_since = time.monotonic()
            # Only take over for a clean chord: with other keys held the compositor would
            # miss their releases.
            if not src.grabbed and not self._any_key_held(src):
                self._grab(src, True)
        else:
            src.fn_down = False
            if not src.permanent:
                self._grab(src, False)
            else:
                self._reset_chord_state(src)

    def _lookup(self, src: _Source, code: int) -> tuple[str, str] | None:
        name = KEY_NAMES.get(code)
        if not name:
            return None
        bid = chord_id(src.held_mods.values(), name) if src.spec.role == "chord" else name
        action = self.table.get(bid)
        if action and action != "none":
            return bid, action
        return None

    def _flush_pending(self, src: _Source) -> None:
        for mod_code in src.pending_mods:
            src.vk.key(mod_code, 1)
        if src.pending_mods:
            src.dirty = True
        src.pending_mods.clear()

    def _modifier(self, src: _Source, code: int, name: str, value: int) -> None:
        """Modifiers are held back while Fn is down so a chord like Fn+Alt+Space never shows the
        application a lone Alt (which would open menus or KRunner)."""
        if value == 1:
            src.held_mods[code] = name
            src.pending_mods.append(code)
        elif value == 0:
            src.held_mods.pop(code, None)
            if code in src.swallowed_mods:
                src.swallowed_mods.discard(code)             # part of a handled chord
            elif code in src.pending_mods:                   # plain tap: replay it
                src.pending_mods.remove(code)
                src.vk.key(code, 1)
                src.vk.key(code, 0)
                src.dirty = True
            else:
                src.vk.key(code, 0)
                src.dirty = True
        elif code not in src.pending_mods and code not in src.swallowed_mods:
            src.vk.key(code, 2)
            src.dirty = True

    def _key(self, src: _Source, code: int, value: int) -> None:
        name = KEY_NAMES.get(code, str(code))
        if src.permanent and name in META_KEYS:
            return                                   # game mode: the Windows key does nothing
        if src.permanent and not src.fn_down and src.spec.role == "chord":
            src.vk.key(code, value)                  # game mode without Fn: plain pass-through
            src.dirty = True
            return
        mod = MOD_NAMES.get(name) if src.spec.role == "chord" else None
        if mod:
            self._modifier(src, code, mod, value)
            return
        if os.path.exists(LEARN_REQUEST) and value == 1:
            bid = chord_id(src.held_mods.values(), name) if src.spec.role == "chord" else name
            self._finish_learn(bid)
            src.consumed.add(code)
            src.swallowed_mods.update(src.pending_mods)
            src.pending_mods.clear()
            return
        if code in src.consumed:
            if value == 0:
                src.consumed.discard(code)
            elif value == 2:
                hit = self._lookup(src, code)
                if hit and self._repeats(hit[1]):
                    self.runner(hit[1])
            return
        hit = self._lookup(src, code)
        if hit:
            src.consumed.add(code)
            src.swallowed_mods.update(src.pending_mods)
            src.pending_mods.clear()
            if value == 1:
                self.runner(hit[1])
            return
        self._flush_pending(src)
        src.vk.key(code, value)
        src.dirty = True

    @staticmethod
    def _repeats(action: str) -> bool:
        from .actions import ACTIONS

        return bool(ACTIONS.get(action) and ACTIONS[action].repeat)

    @staticmethod
    def _run_action_threaded(action: str) -> None:
        from .actions import run_action

        threading.Thread(target=run_action, args=(action,), daemon=True).start()

    def _finish_learn(self, binding_id: str) -> None:
        try:
            with open(LEARN_RESULT, "w") as f:
                json.dump({"id": binding_id, "label": friendly_name(binding_id)}, f)
        finally:
            try:
                os.remove(LEARN_REQUEST)
            except OSError:
                pass

    def _housekeeping(self) -> None:
        now = time.monotonic()
        for src in self.sources.values():
            if src.spec.role == "chord" and src.fn_down and now - src.fn_since > FN_MAX_HOLD_S:
                # lost a release scancode: reset and give the keyboard back
                src.fn_down = False
                self._grab(src, False)
        self._follow_game_mode()
        try:
            mtime = os.stat(control._CONFIG_FILE).st_mtime
        except OSError:
            mtime = 0.0
        if mtime != self._cfg_mtime:
            self._cfg_mtime = mtime
            self.table = bindings()


# --------------------------------------------------------------------------- #
# Helpers used by the UI / CLI
# --------------------------------------------------------------------------- #
def service_running() -> bool:
    return control._pid_running(PID_FILE)


def ensure_service() -> None:
    control._ensure_process(PID_FILE, "keys")


def stop_service() -> None:
    pid = control._pid_from(PID_FILE)
    if pid:
        try:
            os.kill(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


def request_learn() -> None:
    os.makedirs(RUNTIME, exist_ok=True)
    try:
        os.remove(LEARN_RESULT)
    except OSError:
        pass
    open(LEARN_REQUEST, "w").close()


def cancel_learn() -> None:
    try:
        os.remove(LEARN_REQUEST)
    except OSError:
        pass


def poll_learned() -> dict | None:
    try:
        with open(LEARN_RESULT) as f:
            data = json.load(f)
        os.remove(LEARN_RESULT)
        return data
    except (OSError, ValueError):
        return None


def listen() -> int:
    """Debug helper: print raw events from the laptop's key devices without grabbing anything."""
    fds = {}
    for name in ("AT Translated Set 2 keyboard", "Intel HID events", "TUXEDO Keyboard"):
        node = find_event_node(name)
        if node:
            fds[os.open(node, os.O_RDONLY | os.O_NONBLOCK)] = name
    print("Listening (Ctrl+C to stop)…", flush=True)
    try:
        while True:
            r, _w, _x = select.select(list(fds), [], [], 1)
            for fd in r:
                try:
                    data = os.read(fd, _EVENT.size * 32)
                except BlockingIOError:
                    continue
                for off in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
                    _s, _u, t, c, v = _EVENT.unpack_from(data, off)
                    if t == EV_KEY and v in (0, 1):
                        print(f"{fds[fd]:30s} {KEY_NAMES.get(c, c):24s} {'down' if v else 'up'}", flush=True)
                    elif t == EV_MSC and c == MSC_SCAN:
                        print(f"{fds[fd]:30s} scancode 0x{v:x}", flush=True)
    except KeyboardInterrupt:
        return 0
