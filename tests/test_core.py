"""Pure-logic tests: fan curves, throttle classification, game detection, quiet hours, game mode.

    python3 tests/test_core.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from l51cc import curves, gamedetect, health, hotkeys, telemetry  # noqa: E402
from l51cc.keynames import KEY_CODES  # noqa: E402

FAILURES: list[str] = []


def check(label: str, cond: bool, detail: object = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  -> {detail}"))
    if not cond:
        FAILURES.append(label)


def test_curves() -> None:
    pts = curves.PRESETS["balanced"]
    check("curve is flat below the first point", curves.interpolate(pts, 20) == pts[0][1])
    check("curve is flat above the last point", curves.interpolate(pts, 99) == pts[-1][1])
    check("curve interpolates linearly", abs(curves.interpolate([(40, 40), (80, 100)], 60) - 70) < 0.01)
    messy = curves.sanitize([(80, 90), (40, 50), (41, 30), (200, 500), (-5, 0)])
    check("sanitize sorts, spaces and keeps duty rising",
          all(b[0] - a[0] >= curves.MIN_GAP and b[1] >= a[1] for a, b in zip(messy, messy[1:])), messy)
    check("sanitize clamps to the axes", all(curves.TEMP_MIN <= t < curves.TEMP_MAX and curves.DUTY_MIN <= d <= curves.DUTY_MAX for t, d in messy), messy)
    check("sanitize pads a single point", len(curves.sanitize([(60, 70)])) == 2)
    check("never below the fan floor", min(d for _t, d in curves.sanitize([(40, 0), (60, 5)])) >= curves.DUTY_MIN)
    for name, preset in curves.PRESETS.items():
        check(f"preset {name} is already valid", curves.sanitize(preset) == list(preset), curves.sanitize(preset))


def test_guard_in_curve_mode() -> None:
    pts = curves.PRESETS["quiet"]
    check("at the guard temperature a curve goes to 100 %, not to firmware auto", curves.duty_for(pts, 85) == 100)
    check("below the guard the curve decides", curves.duty_for(pts, 50) == round(curves.interpolate(pts, 50)))
    check("next_duty jumps to 100 % at the guard", curves.next_duty(pts, 90, 40) == 100)


def test_smoothing() -> None:
    pts = curves.PRESETS["gaming"]
    check("first duty is applied immediately", curves.next_duty(pts, 60, None) is not None)
    check("rises at once when it gets hot", curves.next_duty(pts, 72, 45) == 100)
    check("falls gently, 5 % at a time", curves.next_duty(pts, 40, 100) == 95)
    check("small wobble does nothing", curves.next_duty(pts, 60, curves.interpolate(pts, 60).__round__()) is None)


def test_classify() -> None:
    check("thermal throttling wins when hot", telemetry.classify(95, 100, 45, 45, True)[:2] == ("Thermal throttling", "bad"))
    check("firmware throttling when busy but cool is not called thermal", telemetry.classify(50, 80, 10, 45, True)[:2] == ("Throttled by firmware", "warn"))
    check("firmware throttle counter is ignored at idle", telemetry.classify(50, 5, 5, 45, True)[:2] == ("Running free", "ok"))
    status, level, limited = telemetry.classify(80, 95, 44.0, 45, False)
    check("power limited near PL1 under load", limited and level == "warn" and "45 W" in status, status)
    check("light load is never 'limited'", not telemetry.classify(60, 20, 44.0, 45, False)[2])
    check("no watts reading means no power-limit claim", not telemetry.classify(70, 99, None, 45, False)[2])
    check("normal operation", telemetry.classify(70, 50, 20.0, 45, False)[:2] == ("Running free", "ok"))


def test_game_detection() -> None:
    steam = "/home/u/.local/share/Steam/steamapps/common/Cyberpunk 2077/bin/x64/Cyberpunk2077.exe"
    check("steam game by path", gamedetect.match_game(steam) == "Cyberpunk 2077")
    check("steam web helper is ignored", gamedetect.match_game("/x/steamapps/common/foo/steamwebhelper --type") is None)
    check("gamescope counts", gamedetect.match_game("/usr/bin/gamescope -f -- game") == "Gamescope session")
    check("a browser is not a game", gamedetect.match_game("/usr/bin/brave --type=renderer") is None)
    w = gamedetect.GameWatcher()
    events = [w.update(n) for n in ("g", "g", "g", None, None, None, None)]
    check("watcher debounces start and stop", events == [None, ("started", "g"), None, None, None, ("stopped", "g"), None], events)
    w2 = gamedetect.GameWatcher()
    check("a one-poll blip is not a game", [w2.update(n) for n in ("g", None, "g", None)] == [None] * 4)


def test_quiet_hours() -> None:
    f = gamedetect.in_window
    check("same-day window", f(10 * 60, "09:00", "17:00") and not f(18 * 60, "09:00", "17:00"))
    check("window wrapping midnight", f(23 * 60 + 30, "23:00", "07:00") and f(3 * 60, "23:00", "07:00") and not f(12 * 60, "23:00", "07:00"))
    check("empty window", not f(5, "08:00", "08:00"))


# ---- game mode (stubbed devices, as in test_hotkeys) ---------------------------------------------
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_hotkeys as th  # noqa: E402


def test_game_mode() -> None:
    svc, src, fired, grabs = th.make_service("chord")
    src.grabbed = True
    src.permanent = True
    th.key(svc, src, "KEY_LEFTMETA", 1)
    th.key(svc, src, "KEY_LEFTMETA", 0)
    check("Windows key is dropped in game mode", src.vk.log == [], src.vk.log)
    th.press(svc, src, "KEY_W")
    w = KEY_CODES["KEY_W"]
    check("other keys pass straight through", src.vk.log == [(w, 1), (w, 0)], src.vk.log)
    src.vk.log.clear()
    th.press_fn(svc, src)                       # Fn down in game mode
    th.press(svc, src, "KEY_GRAVE")
    th.press_fn(svc, src)                       # Fn up
    check("Fn chords still fire in game mode", fired == ["media_play_pause"], fired)
    check("grab is kept after Fn is released in game mode", src.grabbed and src.permanent)


def test_game_mode_off_releases() -> None:
    svc, src, _f, grabs = th.make_service("chord")
    svc.sources = {-1: src}
    src.grabbed = True
    src.permanent = True
    os.environ["_L51_TEST"] = "1"
    hotkeys.GAMEMODE_FILE = "/nonexistent/l51-gamemode"
    svc._follow_game_mode()
    check("leaving game mode drops the grab", not src.grabbed and not src.permanent, (src.grabbed, src.permanent))


def test_huion_check() -> None:
    real = (health._huion_devices, health.HUION_SWITCHER, health.shutil.which)
    try:
        health._huion_devices = lambda: {}
        check("no Huion device means no row", health._check_huion() is None)

        health._huion_devices = lambda: {"00000069": False}
        health.HUION_SWITCHER = "/nonexistent/huion-switcher"
        health.shutil.which = lambda name: "/usr/bin/dnf" if name == "dnf" else None
        c = health._check_huion()
        check("missing switcher offers the install fix", c.state == health.WARN and c.fix == health.FIX_HUION, c)
        health.shutil.which = lambda name: None
        check("no dnf means no one-click fix", health._check_huion().fix is None)

        health.HUION_SWITCHER = os.path.abspath(__file__)          # any existing file
        c = health._check_huion()
        check("installed but not switched asks for a replug", c.state == health.WARN and c.fix is None and "again" in c.detail, c)

        health._huion_devices = lambda: {"00000069": True}
        check("switched device is ok", health._check_huion().state == health.OK)
    finally:
        health._huion_devices, health.HUION_SWITCHER, health.shutil.which = real


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn) and fn.__module__ == "__main__":
            fn()
    print("\nALL PASSED" if not FAILURES else f"\n{len(FAILURES)} FAILED: {FAILURES}")
    sys.exit(1 if FAILURES else 0)
