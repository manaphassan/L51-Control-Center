"""Software keyboard-backlight animations.

The Clevo firmware on this laptop only exposes a single RGB colour plus a
brightness value, so effects are produced by a small background process that
updates them a few times a second (each write is an ACPI call of ~12 ms).
"""

from __future__ import annotations

import colorsys
import fcntl
import math
import os
import random
import signal
import time

from .hw import HardwareError, Keyboard

EFFECTS = {
    "none": "Static",
    "breathing": "Breathing",
    "rainbow": "Rainbow cycle",
    "rainbow-breathing": "Rainbow breathing",
    "blink": "Blink",
    "random": "Random colours",
    "music": "Music beat (colour shift)",
    "music-pulse": "Music beat (pulse)",
    "reactive": "Key glow (colour by position)",
    "reactive-pulse": "Key glow (your colour)",
}

MUSIC_EFFECTS = ("music", "music-pulse")
REACTIVE_EFFECTS = ("reactive", "reactive-pulse")

FRAME_S = 0.06
MUSIC_FRAME_S = 0.03


def period_for_speed(speed: int) -> float:
    """Speed 1..100 -> seconds per cycle (12 s .. 0.8 s, exponential)."""
    speed = max(1, min(100, speed))
    return 12.0 * (0.8 / 12.0) ** ((speed - 1) / 99)


def _hsv(h: float, s: float = 1.0, v: float = 1.0) -> tuple[int, int, int]:
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, s, v)
    return round(r * 255), round(g * 255), round(b * 255)


def frame(effect: str, t: float, state: dict, memo: dict) -> tuple[tuple[int, int, int], int]:
    """Return (colour, brightness) for time `t` seconds into the effect."""
    base_b = state["brightness"]
    color = tuple(state["color"])
    if base_b <= 0:
        return color, 0
    phase = (t / period_for_speed(state["speed"])) % 1.0

    if effect == "breathing":
        level = 0.5 - 0.5 * math.cos(2 * math.pi * phase)
        return color, max(1, round(base_b * (0.05 + 0.95 * level)))
    if effect == "rainbow":
        return _hsv(phase), base_b
    if effect == "rainbow-breathing":
        level = 0.5 - 0.5 * math.cos(2 * math.pi * ((phase * 4) % 1.0))
        return _hsv(phase), max(1, round(base_b * (0.05 + 0.95 * level)))
    if effect == "blink":
        return color, base_b if phase < 0.5 else 0
    if effect == "random":
        step = int(t / max(0.3, period_for_speed(state["speed"]) / 3))
        if memo.get("step") != step:
            memo["step"] = step
            memo["color"] = _hsv(random.random())
        return memo["color"], base_b
    return color, base_b


class MusicFrames:
    """Turns BeatAnalyzer output into (colour, brightness) frames."""

    FLOOR = 0.10          # idle glow when the beat is quiet
    DECAY_S = 0.13        # how fast a beat flash fades
    COLOR_WRITE_GAP = 0.12

    def __init__(self) -> None:
        from .music import AudioCapture, BeatAnalyzer

        self.analyzer = BeatAnalyzer()
        self.capture = AudioCapture(self.analyzer)
        self.capture.start()
        self.hue = random.random()
        self.env = 0.0
        self.seen_beats = 0
        self.last = time.monotonic()
        self.color = (255, 255, 255)
        self.last_color_write = 0.0

    def stop(self) -> None:
        self.capture.stop()

    def frame(self, effect: str, state: dict) -> tuple[tuple[int, int, int], int, bool]:
        """Return (colour, brightness, colour_changed_now)."""
        now = time.monotonic()
        dt = now - self.last
        self.last = now
        a = self.analyzer
        a.set_sensitivity(state["speed"])

        beat = a.beat_count != self.seen_beats
        self.seen_beats = a.beat_count
        if beat:
            self.env = 1.0
            self.hue += 0.10 + 0.12 * a.bright
        else:
            self.env *= math.exp(-dt / self.DECAY_S)
        self.hue += dt * 0.015 * a.loud

        level = max(self.env, 0.55 * a.bass * a.loud)
        level = self.FLOOR + (1.0 - self.FLOOR) * min(1.0, level)
        brightness = round(state["brightness"] * level)

        if effect == "music":
            wanted = _hsv(self.hue)
        else:
            wanted = tuple(state["color"])
        changed = False
        if wanted != self.color and (beat or now - self.last_color_write > self.COLOR_WRITE_GAP):
            self.color = wanted
            self.last_color_write = now
            changed = True
        return self.color, brightness, changed


def glow_decay_for_speed(speed: int) -> float:
    """Speed 1..100 -> seconds for a key glow to fade (1.0 s .. 0.12 s)."""
    speed = max(1, min(100, speed))
    return 1.0 * (0.12 / 1.0) ** ((speed - 1) / 99)


class ReactiveFrames:
    """Whole-keyboard glow on every key press.

    The backlight has a single zone, so the glow cannot be spatial in hardware. The colour can
    still depend on where the key is (reactive), and the window preview draws the radial
    ripple from the real key position (see keypos.py).
    """

    FLOOR = 0.08
    MAX_RIPPLES = 12

    def __init__(self) -> None:
        from .keypos import KeyPresses

        self.keys = KeyPresses()
        self.pulses: list[float] = []
        self.ripples: list[tuple[float, float, float]] = []
        self.color = (255, 255, 255)

    def stop(self) -> None:
        from .keypos import clear_ripples

        self.keys.close()
        clear_ripples()

    def frame(self, effect: str, state: dict) -> tuple[tuple[int, int, int], int]:
        from .keypos import RIPPLE_KEEP_S, publish_ripples

        now, wall = time.monotonic(), time.time()
        pressed = self.keys.poll()
        for x, y in pressed:
            self.pulses.append(now)
            self.ripples.append((x, y, wall))
            if effect == "reactive":
                self.color = _hsv(0.85 * x)          # red on the left through to magenta on the right
        if effect == "reactive-pulse":
            self.color = tuple(state["color"])
        if pressed:
            self.ripples = [r for r in self.ripples if wall - r[2] < RIPPLE_KEEP_S][-self.MAX_RIPPLES:]
            publish_ripples(self.ripples)

        decay = glow_decay_for_speed(state["speed"])
        self.pulses = [t for t in self.pulses if now - t < decay * 6]
        level = max((math.exp(-(now - t) / decay) for t in self.pulses), default=0.0)
        brightness = round(state["brightness"] * (self.FLOOR + (1.0 - self.FLOOR) * level))
        return self.color, brightness


def run_animation(pidfile: str, state_file: str) -> int:
    kbd = Keyboard.detect()
    if not kbd.available:
        return 1

    # Acquire an exclusive lock so a second animation instance exits immediately,
    # even if the first hasn't written its PID file yet.
    lock_path = pidfile + ".lock"
    os.makedirs(os.path.dirname(lock_path), exist_ok=True)
    lock_fd = open(lock_path, "w")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (IOError, OSError):
        lock_fd.close()
        return 0  # another animation is already running
    # lock_fd stays open (and locked) for the lifetime of this process.

    with open(pidfile, "w") as f:
        f.write(str(os.getpid()))

    running = True

    def stop(*_):
        nonlocal running
        running = False

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)

    import json

    state: dict | None = None
    mtime = 0.0
    memo: dict = {}
    last: tuple | None = None
    start = time.monotonic()
    music: MusicFrames | None = None
    reactive: ReactiveFrames | None = None
    try:
        while running:
            try:
                m = os.stat(state_file).st_mtime
            except FileNotFoundError:
                break  # animation was stopped
            if m != mtime:
                mtime = m
                try:
                    with open(state_file) as f:
                        state = json.load(f)
                except (OSError, ValueError):
                    time.sleep(0.02)
                    continue
                state["max_brightness"] = kbd.max_brightness
                if state["effect"] == "none":
                    break
                last = None  # force a redraw after any change

            assert state is not None
            if state["effect"] not in REACTIVE_EFFECTS and reactive is not None:
                reactive.stop()
                reactive = None
            if state["effect"] in REACTIVE_EFFECTS:
                if music is not None:
                    music.stop()
                    music = None
                if reactive is None:
                    reactive = ReactiveFrames()
                color, brightness = reactive.frame(state["effect"], state)
            elif state["effect"] in MUSIC_EFFECTS:
                if music is None:
                    from .music import AudioCapture

                    if not AudioCapture.available():
                        break  # parec missing: nothing sensible to show
                    music = MusicFrames()
                color, brightness, _ = music.frame(state["effect"], state)
            else:
                if music is not None:
                    music.stop()
                    music = None
                color, brightness = frame(state["effect"], time.monotonic() - start, state, memo)
            current = (color, brightness)
            if current != last:
                try:
                    if kbd.supports_color and (last is None or last[0] != color):
                        kbd.set_color(color)
                    if last is None or last[1] != brightness:
                        kbd.set_brightness(brightness)
                except HardwareError:
                    break
                last = current
            time.sleep(MUSIC_FRAME_S if (music is not None or reactive is not None) else FRAME_S)
    finally:
        if music is not None:
            music.stop()
        if reactive is not None:
            reactive.stop()
        try:
            os.remove(pidfile)
        except OSError:
            pass
    return 0
