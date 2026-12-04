"""Key positions and a read-only key-press source for the reactive keyboard effects.

The laptop's backlight is a single zone, so the hardware can only glow as a whole. We still
compute where on the keyboard each press happened (normalised x, y in 0..1) so the glow colour
can depend on the position and the app's live preview can draw a radial ripple from that key.
Only the position and time of the last couple of seconds is kept (in the runtime directory);
no key names or text are stored.
"""

from __future__ import annotations

import json
import os
import select
import struct
import time

from . import control
from .keynames import KEY_NAMES

RIPPLES_FILE = os.path.join(control._RUNTIME_DIR, "ripples.json")
RIPPLE_KEEP_S = 1.6

_EVENT = struct.Struct("llHHi")
EV_KEY = 1

# (row, left offset in key units, [(key name, width), ...])
_LAYOUT = [
    (0, 0.0, [("KEY_ESC", 1.0)] + [(f"KEY_F{i}", 1.0) for i in range(1, 13)] + [("KEY_DELETE", 1.0), ("KEY_HOME", 1.0)]),
    (1, 0.0, [(k, 1.0) for k in (
        "KEY_GRAVE", "KEY_1", "KEY_2", "KEY_3", "KEY_4", "KEY_5", "KEY_6", "KEY_7", "KEY_8", "KEY_9", "KEY_0",
        "KEY_MINUS", "KEY_EQUAL")] + [("KEY_BACKSPACE", 2.0)]),
    (2, 0.0, [("KEY_TAB", 1.5)] + [(k, 1.0) for k in (
        "KEY_Q", "KEY_W", "KEY_E", "KEY_R", "KEY_T", "KEY_Y", "KEY_U", "KEY_I", "KEY_O", "KEY_P",
        "KEY_LEFTBRACE", "KEY_RIGHTBRACE")] + [("KEY_BACKSLASH", 1.5)]),
    (3, 0.0, [("KEY_CAPSLOCK", 1.75)] + [(k, 1.0) for k in (
        "KEY_A", "KEY_S", "KEY_D", "KEY_F", "KEY_G", "KEY_H", "KEY_J", "KEY_K", "KEY_L", "KEY_SEMICOLON",
        "KEY_APOSTROPHE")] + [("KEY_ENTER", 2.25)]),
    (4, 0.0, [("KEY_LEFTSHIFT", 2.25)] + [(k, 1.0) for k in (
        "KEY_Z", "KEY_X", "KEY_C", "KEY_V", "KEY_B", "KEY_N", "KEY_M", "KEY_COMMA", "KEY_DOT", "KEY_SLASH")]
     + [("KEY_RIGHTSHIFT", 2.75)]),
    (5, 0.0, [("KEY_LEFTCTRL", 1.25), ("KEY_LEFTMETA", 1.25), ("KEY_LEFTALT", 1.25), ("KEY_SPACE", 6.25),
              ("KEY_RIGHTALT", 1.25), ("KEY_RIGHTCTRL", 1.25), ("KEY_LEFT", 1.0), ("KEY_DOWN", 1.0), ("KEY_UP", 1.0),
              ("KEY_RIGHT", 1.0)]),
]
_ROWS = 6
_WIDTH = 15.0


def _build() -> dict[str, tuple[float, float]]:
    pos: dict[str, tuple[float, float]] = {}
    for row, x0, keys in _LAYOUT:
        x = x0
        for name, width in keys:
            pos[name] = (min(1.0, (x + width / 2) / _WIDTH), (row + 0.5) / _ROWS)
            x += width
    return pos


POSITIONS = _build()
_CODE_POS = {code: POSITIONS[name] for code, name in KEY_NAMES.items() if name in POSITIONS}


def position_of(code: int) -> tuple[float, float]:
    """Normalised keyboard position of a key code; unknown keys map to the centre."""
    return _CODE_POS.get(code, (0.5, 0.5))


class KeyPresses:
    """Non-blocking, read-only stream of key presses from the built-in keyboard."""

    DEVICE = "AT Translated Set 2 keyboard"

    def __init__(self) -> None:
        self.fd: int | None = None
        self._last_open_try = 0.0
        self._open()

    def _open(self) -> None:
        from .hotkeys import find_event_node

        self._last_open_try = time.monotonic()
        node = find_event_node(self.DEVICE)
        if node:
            try:
                self.fd = os.open(node, os.O_RDONLY | os.O_NONBLOCK)
            except OSError:
                self.fd = None

    def poll(self) -> list[tuple[float, float]]:
        """Positions of keys pressed since the last call."""
        if self.fd is None:
            if time.monotonic() - self._last_open_try > 3.0:
                self._open()
            return []
        out: list[tuple[float, float]] = []
        while select.select([self.fd], [], [], 0)[0]:
            try:
                data = os.read(self.fd, _EVENT.size * 32)
            except (BlockingIOError, OSError):
                break
            if not data:
                break
            for off in range(0, len(data) - _EVENT.size + 1, _EVENT.size):
                _s, _u, etype, code, value = _EVENT.unpack_from(data, off)
                if etype == EV_KEY and value == 1:
                    out.append(position_of(code))
        return out

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


# --------------------------------------------------------------------------- #
# Ripple hand-off between the animation process and the window preview
# --------------------------------------------------------------------------- #
def publish_ripples(ripples: list[tuple[float, float, float]]) -> None:
    """ripples: (x, y, wall-clock time of the press)."""
    os.makedirs(os.path.dirname(RIPPLES_FILE), exist_ok=True)
    tmp = RIPPLES_FILE + ".tmp"
    with open(tmp, "w") as f:
        json.dump([[round(x, 3), round(y, 3), t] for x, y, t in ripples], f)
    os.replace(tmp, RIPPLES_FILE)


def clear_ripples() -> None:
    try:
        os.remove(RIPPLES_FILE)
    except OSError:
        pass


def read_ripples() -> list[tuple[float, float, float]]:
    """Active ripples as (x, y, age in seconds)."""
    try:
        with open(RIPPLES_FILE) as f:
            raw = json.load(f)
    except (OSError, ValueError):
        return []
    now = time.time()
    return [(x, y, now - t) for x, y, t in raw if 0 <= now - t < RIPPLE_KEEP_S]
