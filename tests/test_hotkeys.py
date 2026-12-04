"""Logic tests for the hotkey service with stubbed device I/O (no root, no real keyboard needed).

    python3 tests/test_hotkeys.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from l51cc import hotkeys  # noqa: E402
from l51cc.keynames import KEY_CODES  # noqa: E402

EV_KEY, EV_MSC, EV_SYN = hotkeys.EV_KEY, hotkeys.EV_MSC, hotkeys.EV_SYN


class StubVK:
    def __init__(self) -> None:
        self.log: list[tuple[int, int]] = []
        self.down: set[int] = set()
        self.syncs = 0

    def key(self, code: int, value: int) -> None:
        self.log.append((code, value))
        (self.down.add if value else self.down.discard)(code)

    def sync(self) -> None:
        self.syncs += 1

    def release_all(self) -> None:
        for code in list(self.down):
            self.key(code, 0)

    def close(self) -> None:
        pass


def make_service(role: str) -> tuple[hotkeys.HotkeyService, hotkeys._Source, list[str], list[bool]]:
    fired: list[str] = []
    grabs: list[bool] = []
    svc = hotkeys.HotkeyService(sources=[], runner=fired.append)
    svc.table = {
        "fn+alt+KEY_SPACE": "open_app",
        "fn+KEY_GRAVE": "media_play_pause",
        "KEY_KBDILLUMTOGGLE": "kbd_toggle",
    }
    src = hotkeys._Source(hotkeys.SourceSpec("stub", role, "stub vk"), "/dev/null", -1, StubVK())

    def fake_grab(s: hotkeys._Source, on: bool) -> None:
        if s.grabbed != on:
            grabs.append(on)
            s.grabbed = on
            if not on:
                hotkeys.HotkeyService._reset_after_grab(s)

    svc._grab = fake_grab                       # type: ignore[method-assign]
    svc._any_key_held = lambda s: False         # type: ignore[method-assign]
    return svc, src, fired, grabs


def press(svc, src, name: str) -> None:
    code = KEY_CODES[name]
    svc.handle(src, EV_KEY, code, 1)
    svc.handle(src, EV_SYN, 0, 0)
    svc.handle(src, EV_KEY, code, 0)
    svc.handle(src, EV_SYN, 0, 0)


FAILURES: list[str] = []


def check(label: str, cond: bool, detail: object = "") -> None:
    print(("PASS " if cond else "FAIL ") + label + ("" if cond else f"  -> {detail}"))
    if not cond:
        FAILURES.append(label)


def press_fn(svc, src) -> None:
    svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)


def key(svc, src, name: str, value: int) -> None:
    svc.handle(src, EV_KEY, KEY_CODES[name], value)
    svc.handle(src, EV_SYN, 0, 0)


def test_fn_alt_space() -> None:
    svc, src, fired, grabs = make_service("chord")
    press_fn(svc, src)                                                    # Fn down
    check("Fn down grabs the keyboard", src.grabbed and grabs == [True])
    key(svc, src, "KEY_LEFTALT", 1)
    check("Alt is held back while Fn is down", src.vk.log == [], src.vk.log)
    press(svc, src, "KEY_SPACE")
    key(svc, src, "KEY_LEFTALT", 0)
    press_fn(svc, src)                                                    # Fn up
    check("Fn+Alt+Space fires open_app once", fired == ["open_app"], fired)
    check("neither Alt nor Space leak to the system", src.vk.log == [], src.vk.log)
    check("keyboard released after Fn up", not src.grabbed and grabs == [True, False], grabs)


def test_fn_grave_media() -> None:
    svc, src, fired, _g = make_service("chord")
    press_fn(svc, src)
    press(svc, src, "KEY_GRAVE")
    press_fn(svc, src)
    check("Fn+` fires media_play_pause", fired == ["media_play_pause"], fired)
    check("grave is not typed", src.vk.log == [], src.vk.log)


def test_fn_space_without_alt_is_plain() -> None:
    svc, src, fired, _g = make_service("chord")
    press_fn(svc, src)
    press(svc, src, "KEY_SPACE")
    press_fn(svc, src)
    sp = KEY_CODES["KEY_SPACE"]
    check("Fn+Space (no Alt) is not bound", not fired, fired)
    check("Fn+Space still types a space", src.vk.log == [(sp, 1), (sp, 0)], src.vk.log)


def test_alt_tap_replayed() -> None:
    svc, src, fired, _g = make_service("chord")
    press_fn(svc, src)
    key(svc, src, "KEY_LEFTALT", 1)
    key(svc, src, "KEY_LEFTALT", 0)
    press_fn(svc, src)
    alt = KEY_CODES["KEY_LEFTALT"]
    check("a lone Alt tap is replayed intact", src.vk.log == [(alt, 1), (alt, 0)] and not fired, (src.vk.log, fired))


def test_alt_chord_order_preserved() -> None:
    svc, src, fired, _g = make_service("chord")
    press_fn(svc, src)
    key(svc, src, "KEY_LEFTALT", 1)
    press(svc, src, "KEY_A")                       # Fn+Alt+A is unbound
    key(svc, src, "KEY_LEFTALT", 0)
    press_fn(svc, src)
    alt, a = KEY_CODES["KEY_LEFTALT"], KEY_CODES["KEY_A"]
    check("unbound Fn+Alt+A forwards Alt down, A, Alt up in order",
          src.vk.log == [(alt, 1), (a, 1), (a, 0), (alt, 0)] and not fired, (src.vk.log, fired))


def test_alt_released_after_fn() -> None:
    svc, src, fired, _g = make_service("chord")
    press_fn(svc, src)
    key(svc, src, "KEY_LEFTALT", 1)
    press(svc, src, "KEY_SPACE")
    press_fn(svc, src)                                   # Fn released first
    key(svc, src, "KEY_LEFTALT", 0)                # real release now reaches the desktop directly
    check("chord handled when Fn is released before Alt", fired == ["open_app"] and not src.vk.log, (fired, src.vk.log))
    check("no modifier state left behind", not src.held_mods and not src.pending_mods and not src.swallowed_mods)


def test_unbound_chord_forwarded() -> None:
    svc, src, fired, _g = make_service("chord")
    press_fn(svc, src)
    press(svc, src, "KEY_A")
    press_fn(svc, src)
    a = KEY_CODES["KEY_A"]
    check("unbound Fn+A fires nothing", not fired, fired)
    check("unbound Fn+A is forwarded as down+up", src.vk.log == [(a, 1), (a, 0)], src.vk.log)
    check("forwarded events are synced", src.vk.syncs == 2, src.vk.syncs)


def test_plain_space_untouched() -> None:
    svc, src, fired, grabs = make_service("chord")
    press(svc, src, "KEY_SPACE")      # Fn not held: device is not grabbed, events are not ours
    check("plain Space does not fire", not fired and not grabs and not src.vk.log)


def test_held_key_not_grabbed() -> None:
    svc, src, fired, grabs = make_service("chord")
    svc._any_key_held = lambda s: True  # type: ignore[method-assign]
    svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)
    check("no grab when another key is already held", not src.grabbed and not grabs)


def test_release_with_held_forwarded_key() -> None:
    svc, src, _f, _g = make_service("chord")
    svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)
    a = KEY_CODES["KEY_A"]
    svc.handle(src, EV_KEY, a, 1)                                         # A held...
    svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)       # ...Fn released first
    check("forwarded key is released when grab drops", a not in src.vk.down and (a, 0) in src.vk.log, src.vk.log)


def test_special_keys() -> None:
    svc, src, fired, _g = make_service("keys")
    src.grabbed = True
    press(svc, src, "KEY_KBDILLUMTOGGLE")
    check("backlight key fires kbd_toggle", fired == ["kbd_toggle"], fired)
    check("backlight key is swallowed", not src.vk.log, src.vk.log)
    press(svc, src, "KEY_F21")
    f21 = KEY_CODES["KEY_F21"]
    check("unbound special key passes through", src.vk.log == [(f21, 1), (f21, 0)], src.vk.log)


def test_pass_through_binding() -> None:
    svc, src, fired, _g = make_service("keys")
    src.grabbed = True
    svc.table["KEY_KBDILLUMTOGGLE"] = "none"
    press(svc, src, "KEY_KBDILLUMTOGGLE")
    k = KEY_CODES["KEY_KBDILLUMTOGGLE"]
    check("action 'none' passes the key through", not fired and src.vk.log == [(k, 1), (k, 0)], (fired, src.vk.log))


def test_safety_timeout() -> None:
    svc, src, _f, grabs = make_service("chord")
    svc.sources = {-1: src}
    svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)
    src.fn_since -= hotkeys.FN_MAX_HOLD_S + 1
    svc._housekeeping()
    check("lost Fn release does not trap the keyboard", not src.grabbed and not src.fn_down, grabs)


def test_learn_mode() -> None:
    svc, src, fired, _g = make_service("chord")
    hotkeys.request_learn()
    try:
        svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)
        press(svc, src, "KEY_F5")
        svc.handle(src, EV_MSC, hotkeys.MSC_SCAN, hotkeys.FN_SCANCODE)
        got = hotkeys.poll_learned()
        check("learn mode reports fn+KEY_F5", got and got["id"] == "fn+KEY_F5", got)
        check("learned key does not fire or leak", not fired and not src.vk.log, (fired, src.vk.log))
    finally:
        hotkeys.cancel_learn()


def test_real_uinput_smoke() -> None:
    try:
        vk = hotkeys.VirtualKeyboard("L51 smoke test", [KEY_CODES["KEY_A"]])
    except OSError as exc:
        print(f"SKIP uinput smoke test ({exc})")
        return
    vk.key(KEY_CODES["KEY_A"], 1)
    vk.sync()
    vk.release_all()
    vk.close()
    check("real uinput device can be created, used and destroyed", True)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            fn()
    print("\nALL PASSED" if not FAILURES else f"\n{len(FAILURES)} FAILED: {FAILURES}")
    sys.exit(1 if FAILURES else 0)
