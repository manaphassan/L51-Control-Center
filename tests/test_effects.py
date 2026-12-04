"""Tests for the key-glow effect and key position map (no hardware needed).

    python3 tests/test_effects.py
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from l51cc import effects, keypos  # noqa: E402
from l51cc.keynames import KEY_CODES  # noqa: E402

FAILURES: list[str] = []


def check(label: str, cond: bool, detail: object = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  -> {detail}"))
    if not cond:
        FAILURES.append(label)


class StubKeys:
    def __init__(self) -> None:
        self.queue: list[tuple[float, float]] = []

    def poll(self):
        out, self.queue = self.queue, []
        return out

    def close(self) -> None:
        pass


def make(effect: str):
    r = effects.ReactiveFrames.__new__(effects.ReactiveFrames)
    r.keys, r.pulses, r.ripples, r.color = StubKeys(), [], [], (255, 255, 255)
    state = {"brightness": 200, "color": [10, 20, 30], "speed": 50, "max_brightness": 255}
    return r, state


def test_positions() -> None:
    lx, _ = keypos.position_of(KEY_CODES["KEY_Q"])
    rx, _ = keypos.position_of(KEY_CODES["KEY_P"])
    _, top = keypos.position_of(KEY_CODES["KEY_F5"])
    _, bottom = keypos.position_of(KEY_CODES["KEY_SPACE"])
    check("Q is left of P", lx < rx, (lx, rx))
    check("F-row is above the space bar", top < bottom, (top, bottom))
    check("all positions are inside 0..1", all(0 <= x <= 1 and 0 <= y <= 1 for x, y in keypos.POSITIONS.values()))
    check("unknown keys map to the centre", keypos.position_of(9999) == (0.5, 0.5))


def test_glow_decays() -> None:
    r, state = make("reactive-pulse")
    idle = r.frame("reactive-pulse", state)[1]
    r.keys.queue = [(0.5, 0.5)]
    hit = r.frame("reactive-pulse", state)[1]
    time.sleep(0.4)
    later = r.frame("reactive-pulse", state)[1]
    time.sleep(1.5)
    settled = r.frame("reactive-pulse", state)[1]
    check("key press jumps to full brightness", hit >= 195, hit)
    check("glow fades afterwards", later < hit, (hit, later))
    check("returns to a dim idle glow", abs(settled - idle) <= 2 and 0 < settled < 30, (idle, settled))


def test_colour_by_position() -> None:
    r, state = make("reactive")
    r.keys.queue = [(0.05, 0.5)]
    left = r.frame("reactive", state)[0]
    r.keys.queue = [(0.95, 0.5)]
    right = r.frame("reactive", state)[0]
    check("colour depends on key position", left != right, (left, right))
    r2, state2 = make("reactive-pulse")
    r2.keys.queue = [(0.9, 0.5)]
    check("pulse mode uses your colour", r2.frame("reactive-pulse", state2)[0] == (10, 20, 30))


def test_ripples_published() -> None:
    r, state = make("reactive")
    r.keys.queue = [(0.25, 0.4), (0.75, 0.6)]
    r.frame("reactive", state)
    got = keypos.read_ripples()
    raw = open(keypos.RIPPLES_FILE).read()
    keypos.clear_ripples()
    check("ripples published with positions and fresh age", len(got) == 2 and all(a < 0.5 for *_p, a in got), got)
    check("ripples file holds no key names", "KEY_" not in raw and "key" not in raw.lower(), raw)
    check("ripples cleared afterwards", keypos.read_ripples() == [])


def test_speed_changes_fade() -> None:
    check("higher speed fades faster", effects.glow_decay_for_speed(90) < effects.glow_decay_for_speed(10))


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASSED" if not FAILURES else f"\n{len(FAILURES)} FAILED: {FAILURES}")
    sys.exit(1 if FAILURES else 0)
