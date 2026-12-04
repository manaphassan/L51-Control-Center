"""Pure-logic tests: fan curves, throttle classification, game detection, quiet hours, game mode.

    python3 tests/test_core.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))

from l51cc import control, curves, dial, gamedetect, health, hotkeys, telemetry  # noqa: E402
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
    real = (health._huion_devices, health.HUION_SWITCHER, health.shutil.which, dial.bluetooth_present)
    try:
        dial.bluetooth_present = lambda: False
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

        health._huion_devices = lambda: {}
        dial.bluetooth_present = lambda: True
        c = health._check_huion()
        check("Bluetooth Keydial is fine, and says rotation needs USB",
              c.state == health.INFO and c.fix is None and "Bluetooth" in c.detail and "USB" in c.detail, c)
    finally:
        health._huion_devices, health.HUION_SWITCHER, health.shutil.which, dial.bluetooth_present = real


def _fake_config():
    saved = control.load_config, control.save_config
    store: dict = {}
    control.load_config = lambda: dict(store)
    control.save_config = lambda **kw: store.update(kw)
    return store, saved


def test_dial_settings() -> None:
    store, saved = _fake_config()
    try:
        s = dial.settings()
        check("dial defaults: on, scroll, normal direction", s["enabled"] and s["mode"] == "scroll" and not s["invert"], s)
        check("dial press cycles presets by default", s["buttons"] == {dial.DIAL_PRESS: "dial:cycle"}, s["buttons"])
        check("default cycle is the Keydial's own: zoom, scroll, brush", s["cycle"] == ["zoom", "scroll", "brush_size"], s["cycle"])
        dial.save_settings(mode="volume", invert=True, cycle=["zoom", "undo_redo", "zoom"])
        s = dial.settings()
        check("dial settings are saved", s["mode"] == "volume" and s["invert"], s)
        check("duplicate presets are dropped, order kept", s["cycle"] == ["zoom", "undo_redo"], s["cycle"])
        store["dial_mode"] = "nonsense"
        store["dial_cycle"] = ["nonsense"]
        check("unknown saved mode falls back to scroll", dial.settings()["mode"] == "scroll")
        check("unusable saved cycle falls back to the default", dial.settings()["cycle"] == dial.DEFAULT_CYCLE)
        for bad in ({"mode": "nonsense"}, {"cycle": []}, {"cycle": ["nonsense"]}, {"custom_cw": "ctrl+"}, {"divider": 0}, {"divider": 9}):
            try:
                dial.save_settings(**bad)
                check(f"rejects {bad}", False)
            except ValueError:
                check(f"rejects {bad}", True)
        dial.save_settings(custom_cw="ctrl+plus", custom_ccw="ctrl+minus")
        check("custom shortcuts are saved", dial.settings()["custom_cw"] == "ctrl+plus")
        check("sensitivity defaults to every click", dial.settings()["divider"] == 1)
        dial.save_settings(divider=3)
        check("sensitivity is saved", dial.settings()["divider"] == 3)
        store["dial_divider"] = "junk"
        check("junk sensitivity falls back to 1", dial.settings()["divider"] == 1)
    finally:
        control.load_config, control.save_config = saved


def test_dial_buttons() -> None:
    store, saved = _fake_config()
    try:
        dial.set_button(3, "keys:ctrl+z")
        dial.set_button(4, "none")
        dial.set_button(5, "dial:mode:volume")
        dial.set_button(18, "action:mute")
        b = dial.settings()["buttons"]
        check("button bindings are saved", b[3] == "keys:ctrl+z" and b[4] == "none" and b[5] == "dial:mode:volume", b)
        check("dial press can be rebound", b[18] == "action:mute", b)
        dial.set_button(6, "mouse:ctrl+left")
        dial.set_button(7, "run:krita --new-image")
        dial.set_button(8, "keys:ctrl")
        b = dial.settings()["buttons"]
        check("mouse, program and modifier bindings are saved", b[6] == "mouse:ctrl+left" and b[7] == "run:krita --new-image" and b[8] == "keys:ctrl", b)
        for idx, bind in ((19, "none"), (-1, "none"), (1, "keys:"), (1, "keys:ctrl+a+b"), (1, "action:no_such_action"),
                          (1, "dial:mode:nope"), (1, "nonsense"), (1, "mouse:"), (1, "mouse:fly"), (1, "mouse:hyper+left"), (1, "run:")):
            try:
                dial.set_button(idx, bind)
                check(f"rejects button {idx} {bind!r}", False)
            except ValueError:
                check(f"rejects button {idx} {bind!r}", True)
        store["pad_buttons"] = {"2": "keys:ctrl+x", "99": "keys:a", "x": "keys:a", "6": "bogus"}
        check("bad saved buttons are ignored", dial.settings()["buttons"] == {2: "keys:ctrl+x", 18: "dial:cycle"},
              dial.settings()["buttons"])
    finally:
        control.load_config, control.save_config = saved


def test_dial_shortcuts() -> None:
    from l51cc.keynames import KEY_CODES as K

    check("single key", dial.parse_chord("b") == [K["KEY_B"]])
    check("modifiers come first", dial.parse_chord("z+ctrl+shift") == [K["KEY_LEFTCTRL"], K["KEY_LEFTSHIFT"], K["KEY_Z"]])
    check("brackets", dial.parse_chord("[") == [K["KEY_LEFTBRACE"]] and dial.parse_chord("]") == [K["KEY_RIGHTBRACE"]])
    check("names and function keys", dial.parse_chord("ctrl+equal") == [K["KEY_LEFTCTRL"], K["KEY_EQUAL"]]
          and dial.parse_chord("alt+F4") == [K["KEY_LEFTALT"], K["KEY_F4"]] and dial.parse_chord("space") == [K["KEY_SPACE"]])
    check("digits", dial.parse_chord("ctrl+0") == [K["KEY_LEFTCTRL"], K["KEY_0"]])
    check("a modifier on its own is a held key", dial.parse_chord("ctrl") == [K["KEY_LEFTCTRL"]]
          and dial.parse_chord("ctrl+shift") == [K["KEY_LEFTCTRL"], K["KEY_LEFTSHIFT"]])
    for bad in ("", "ctrl+", "a+b", "ctrl+nonsense", "+"):
        try:
            dial.parse_chord(bad)
            check(f"rejects shortcut {bad!r}", False)
        except ValueError:
            check(f"rejects shortcut {bad!r}", True)
    check("every built-in shortcut parses", all(dial.parse_chord(c) for _l, c in dial.SHORTCUT_PRESETS))
    check("every built-in dial preset shortcut parses", all(dial.parse_chord(k) for pair in dial.MODE_KEYS.values() for k in pair))
    check("presets are offered with their label", dial.chord_text("ctrl+shift+z") == "Ctrl+Shift+Z")
    check("Meta is shown as Super", dial.chord_text("meta+l") == "Super+L" and dial.chord_text("win+l") == "Super+L")


def test_dial_mouse_and_labels() -> None:
    from l51cc.keynames import KEY_CODES as K

    check("plain click", dial.parse_mouse("left") == ([], "left"))
    check("click with modifiers", dial.parse_mouse("ctrl+shift+right") == ([K["KEY_LEFTCTRL"], K["KEY_LEFTSHIFT"]], "right"))
    check("win is meta", dial.parse_mouse("win+wheelup") == ([K["KEY_LEFTMETA"]], "wheelup"))
    check("labels", dial.describe("keys:ctrl+z") == "Ctrl+Z" and dial.describe("none") == "—"
          and dial.describe("mouse:ctrl+left") == "Ctrl+Left click" and dial.describe("dial:cycle") == "Next preset"
          and dial.describe("dial:mode:zoom") == "Dial: Zoom" and dial.describe("run:/usr/bin/krita --new") == "krita"
          and dial.describe("action:mute") == "Mute / unmute")
    check("keys are numbered 1-18 for people", dial.parse_key("1") == 0 and dial.parse_key("18") == 17 and dial.parse_key("dial") == 18)
    for bad in ("0", "19", "x", ""):
        try:
            dial.parse_key(bad)
            check(f"rejects key {bad!r}", False)
        except ValueError:
            check(f"rejects key {bad!r}", True)
    check("key names", dial.key_name(0) == "key 1" and dial.key_name(17) == "key 18" and dial.key_name(18) == "dial press")
    # the picture of the device: every key once, nothing overlapping
    cells = set()
    ok = True
    for idx, (r, c, rs, cs) in dial.BUTTON_GRID.items():
        for dr in range(rs):
            for dc in range(cs):
                ok &= (r + dr, c + dc) not in cells
                cells.add((r + dr, c + dc))
    check("layout covers keys 1-18 once, without overlap", sorted(dial.BUTTON_GRID) == list(range(18)) and ok and len(cells) == 20)
    check("Huion's default layout fills keys 1-18 with valid bindings",
          sorted(dial.HUION_LAYOUT) == list(range(18)) and all(dial.validate_binding(b, check_action=False) for b in dial.HUION_LAYOUT.values()))


def test_dial_layouts() -> None:
    store, saved = _fake_config()
    try:
        dial.set_button(18, "action:mute")
        dial.apply_layout("huion")
        b = dial.settings()["buttons"]
        check("Huion layout sets key 5 to brush bigger and key 7 to brush", b[4] == "keys:]" and b[6] == "keys:b", b)
        check("it leaves the dial press alone", b[18] == "action:mute", b)
        dial.apply_layout("clear")
        b = dial.settings()["buttons"]
        check("clear empties keys 1-18", all(b.get(i) == "none" for i in range(18)), b)
        check("and still leaves the dial press", b[18] == "action:mute")
        try:
            dial.apply_layout("nope")
            check("unknown layout is rejected", False)
        except ValueError:
            check("unknown layout is rejected", True)
    finally:
        control.load_config, control.save_config = saved


def test_dial_bluetooth() -> None:
    from l51cc.keynames import KEY_CODES as K

    check("Bluetooth keys map to key numbers like the firmware's letters",
          [dial.BT_KEYMAP[K[n]] for n in ("KEY_K", "KEY_G", "KEY_L", "KEY_DELETE", "KEY_I", "KEY_D", "KEY_B", "KEY_E",
                                          "KEY_S", "KEY_Z", "KEY_C", "KEY_V", "KEY_ENTER", "KEY_SPACE", "KEY_N")]
          == [0, 1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 15, 16, 17])
    check("the prefix keys are keys 13-15",
          [dial.BT_KEYMAP[K[n]] for n in ("KEY_LEFTCTRL", "KEY_LEFTALT", "KEY_LEFTSHIFT")] == [12, 13, 14])
    check("all 18 keys are covered, once", sorted(dial.BT_KEYMAP.values()) == list(range(18)))

    store, saved = _fake_config()
    real = dial.DialService._note_button
    dial.DialService._note_button = staticmethod(lambda idx: None)
    try:
        svc = dial.DialService()
        svc.pad = _FakePad()
        store.update(pad_buttons={"0": "keys:ctrl+z", "16": "keys:space", "5": "action:mute"})
        svc._cfg = dial.settings()
        svc.handle_bt_key(K["KEY_K"], 1)
        svc.handle_bt_key(K["KEY_K"], 2)            # auto-repeat is ignored
        svc.handle_bt_key(K["KEY_K"], 0)
        check("a Bluetooth key press types its binding and releases it",
              svc.pad.log == [("down", [K["KEY_LEFTCTRL"], K["KEY_Z"]]), ("up", [K["KEY_LEFTCTRL"], K["KEY_Z"]])], svc.pad.log)
        svc.pad.log.clear()
        svc.handle_bt_key(K["KEY_SPACE"], 1)
        check("space key (key 17) is held while pressed", svc.pad.log == [("down", [K["KEY_SPACE"]])], svc.pad.log)
        svc.handle_bt_key(K["KEY_SPACE"], 0)
        svc.pad.log.clear()
        svc.handle_bt_key(K["KEY_A"], 1)
        svc.handle_bt_key(K["KEY_F1"], 1)
        check("keys that are not on the Keydial are ignored", svc.pad.log == [])

        # dial press from the radial-controller report: [id 3, 0xf1, flags, ...]
        store.update(pad_buttons={"18": "dial:cycle"})
        store["dial_cycle"] = ["scroll", "zoom"]
        svc._cfg = dial.settings()
        press = bytes.fromhex("03f10300000000000000")
        touch = bytes.fromhex("03f10200000000000000")
        idle = bytes.fromhex("03f10000000000000000")
        noise = bytes.fromhex("03f10080ff0000000000")
        svc.handle_bt_dial(touch)
        check("touching the dial does not press it", store.get("dial_mode") is None)
        svc.handle_bt_dial(press)
        svc.handle_bt_dial(press)
        svc.handle_bt_dial(press)
        check("holding the dial press acts once", store.get("dial_mode") == "zoom", store)
        svc.handle_bt_dial(idle)
        svc.handle_bt_dial(noise)
        check("dial rotation noise does nothing", store.get("dial_mode") == "zoom" and svc.pad.log == [], (store, svc.pad.log))
        svc.handle_bt_dial(press)
        check("a second press cycles on", store.get("dial_mode") == "scroll", store)
        svc.handle_bt_dial(b"\x11\x00\x00")
        svc.handle_bt_dial(b"")
        check("other or short reports are ignored", store.get("dial_mode") == "scroll")
    finally:
        dial.DialService._note_button = real
        control.load_config, control.save_config = saved


def test_dial_presets() -> None:
    check("press moves to the next preset", dial.next_mode("scroll", ["scroll", "volume", "brush_size"]) == "volume")
    check("and wraps around", dial.next_mode("brush_size", ["scroll", "volume", "brush_size"]) == "scroll")
    check("a preset outside the cycle jumps to its first", dial.next_mode("zoom", ["scroll", "volume"]) == "scroll")
    check("one preset stays put", dial.next_mode("scroll", ["scroll"]) == "scroll")
    check("pad button numbers follow libinput", [dial.button_index(c) for c in (0x100, 0x109, 0x130, 0x138)] == [0, 9, 10, 18])
    check("other codes are not pad buttons", dial.button_index(0x110) is None and dial.button_index(0x13A) is None)


class _FakePad:
    def __init__(self):
        self.log = []

    def keys_down(self, codes): self.log.append(("down", codes))
    def keys_up(self, codes): self.log.append(("up", codes))
    def tap(self, codes): self.log.append(("tap", codes))
    def scroll(self, d, ctrl=False): self.log.append(("scroll", d, ctrl))
    def mouse_button(self, code, value): self.log.append(("mouse", code, value))
    def hscroll(self, d): self.log.append(("hscroll", d))


def test_dial_service() -> None:
    from l51cc.keynames import KEY_CODES as K

    store, saved = _fake_config()
    real = (dial._run_action_async, dial._osd, dial.DialService._note_button)
    ran = []
    dial._run_action_async = ran.append
    dial._osd = lambda text: ran.append(("osd", text))
    dial.DialService._note_button = staticmethod(lambda idx: None)
    try:
        def make(**cfg):
            store.clear()
            store.update(cfg)
            svc = dial.DialService()
            svc.pad = _FakePad()
            return svc

        svc = make()
        svc.step(+1)
        svc.step(-1)
        check("scroll: clockwise scrolls down, counter-clockwise up", svc.pad.log == [("scroll", -1, False), ("scroll", 1, False)], svc.pad.log)
        svc = make(dial_invert=True)
        svc.step(+1)
        check("reverse direction flips it", svc.pad.log == [("scroll", 1, False)], svc.pad.log)
        svc = make(dial_mode="zoom")
        svc.step(+1)
        check("zoom: clockwise zooms in with Ctrl", svc.pad.log == [("scroll", 1, True)], svc.pad.log)
        svc = make(dial_mode="hscroll")
        svc.step(+1)
        check("sideways scroll", svc.pad.log == [("hscroll", 1)], svc.pad.log)
        svc = make(dial_mode="volume")
        svc.step(+1)
        svc.step(-1)
        check("volume", ran[-2:] == ["volume_up", "volume_down"], ran)
        svc = make(dial_mode="brush_size")
        svc.step(+1)
        svc.step(-1)
        check("brush size taps ] then [", svc.pad.log == [("tap", [K["KEY_RIGHTBRACE"]]), ("tap", [K["KEY_LEFTBRACE"]])], svc.pad.log)
        svc = make(dial_mode="undo_redo")
        svc.step(-1)
        check("undo on counter-clockwise", svc.pad.log == [("tap", [K["KEY_LEFTCTRL"], K["KEY_Z"]])], svc.pad.log)
        svc = make(dial_mode="custom", dial_custom_cw="ctrl+plus")
        svc.step(+1)
        svc.step(-1)
        check("custom: only the shortcuts you set", svc.pad.log == [("tap", [K["KEY_LEFTCTRL"], K["KEY_KPPLUS"]])], svc.pad.log)
        svc = make(dial_enabled=False)
        svc.step(+1)
        svc.button(3, True)
        check("disabled does nothing", svc.pad.log == [])

        # dial press cycles and saves the new preset
        svc = make(dial_cycle=["scroll", "zoom"])
        svc.button(dial.DIAL_PRESS, True)
        svc.button(dial.DIAL_PRESS, False)
        check("dial press switches preset", store.get("dial_mode") == "zoom" and svc._cfg["mode"] == "zoom", store)
        check("and shows it on screen", ("osd", "Dial: Zoom (Ctrl + scroll)") in ran, ran[-3:])
        svc.button(dial.DIAL_PRESS, True)
        check("second press wraps to the first", store.get("dial_mode") == "scroll", store)
        svc = make(dial_osd=False)
        ran.clear()
        svc.button(dial.DIAL_PRESS, True)
        check("OSD can be turned off", not any(isinstance(r, tuple) for r in ran), ran)

        # buttons: shortcuts are held while the button is held
        svc = make(pad_buttons={"2": "keys:ctrl+z", "3": "action:mute", "4": "dial:mode:volume"})
        svc.button(2, True)
        check("button down presses the shortcut", svc.pad.log == [("down", [K["KEY_LEFTCTRL"], K["KEY_Z"]])], svc.pad.log)
        svc.button(2, False)
        check("button up releases it", svc.pad.log[-1] == ("up", [K["KEY_LEFTCTRL"], K["KEY_Z"]]) and not svc.held, svc.pad.log)
        ran.clear()
        svc.button(3, True)
        svc.button(3, False)
        check("action runs once, on press", ran == ["mute"], ran)
        svc.button(4, True)
        check("a button can pick a preset", store.get("dial_mode") == "volume", store)
        svc.pad.log.clear()
        svc.button(7, True)
        svc.button(7, False)
        check("unbound buttons do nothing", svc.pad.log == [])
        svc = make(pad_buttons={"2": "keys:space"})
        svc.button(2, True)
        svc._release_held()
        check("held keys are released on shutdown", svc.pad.log[-1] == ("up", [K["KEY_SPACE"]]), svc.pad.log)

        # modifier on its own is held while the button is held
        svc = make(pad_buttons={"3": "keys:shift"})
        svc.button(3, True)
        svc.button(3, False)
        check("a modifier button holds and releases Shift", svc.pad.log == [("down", [K["KEY_LEFTSHIFT"]]), ("up", [K["KEY_LEFTSHIFT"]])], svc.pad.log)

        # mouse buttons
        svc = make(pad_buttons={"1": "mouse:ctrl+left", "2": "mouse:double", "3": "mouse:wheeldown", "4": "mouse:middle"})
        svc.button(1, True)
        svc.button(1, False)
        check("mouse button with Ctrl is held then released",
              svc.pad.log == [("down", [K["KEY_LEFTCTRL"]]), ("mouse", dial.BTN_LEFT, 1), ("mouse", dial.BTN_LEFT, 0), ("up", [K["KEY_LEFTCTRL"]])],
              svc.pad.log)
        svc.pad.log.clear()
        svc.button(2, True)
        svc.button(2, False)
        check("double click is two clicks on press", svc.pad.log.count(("mouse", dial.BTN_LEFT, 1)) == 2 and svc.pad.log.count(("mouse", dial.BTN_LEFT, 0)) == 2, svc.pad.log)
        svc.pad.log.clear()
        svc.button(3, True)
        svc.button(3, False)
        check("wheel button scrolls once", svc.pad.log == [("down", []), ("scroll", -1, False), ("up", [])], svc.pad.log)
        svc.pad.log.clear()
        svc._release_held()
        svc.button(4, True)
        svc._release_held()
        check("held mouse buttons are released on shutdown", svc.pad.log[-1] == ("up", []) and ("mouse", dial.BTN_MIDDLE, 0) in svc.pad.log, svc.pad.log)

        # run a program
        launched = []
        real_popen = dial.subprocess.Popen
        dial.subprocess.Popen = lambda cmd, **kw: launched.append(cmd)
        try:
            svc = make(pad_buttons={"5": "run:krita --new-image"})
            svc.button(5, True)
            svc.button(5, False)
        finally:
            dial.subprocess.Popen = real_popen
        check("run starts the program once, on press", launched == [["krita", "--new-image"]], launched)

        # sensitivity: act on every Nth click, and restart when the direction changes
        svc = make(dial_divider=3)
        for _ in range(5):
            svc.click(+1)
        check("sensitivity 3: five clicks make one step", len(svc.pad.log) == 1, svc.pad.log)
        svc.click(+1)
        check("the sixth click makes the second", len(svc.pad.log) == 2, svc.pad.log)
        svc = make(dial_divider=3)
        svc.click(+1)
        svc.click(+1)
        svc.click(-1)
        svc.click(-1)
        check("turning back starts counting again", svc.pad.log == [], svc.pad.log)
        svc = make()
        svc.click(+1)
        svc.click(-1)
        check("default: every click acts", len(svc.pad.log) == 2)

        # events as the kernel sends them
        svc = make()
        svc.handle(dial.EV_KEY, 0x102, 1)       # BTN_2
        svc.handle(dial.EV_KEY, 0x102, 0)
        svc.handle(dial.EV_KEY, 0x110, 1)       # not a pad button
        svc.handle(dial.EV_KEY, 0x102, 2)       # autorepeat is ignored
        check("raw events: only pad buttons, no repeats", svc.pad.log == [], svc.pad.log)
    finally:
        dial._run_action_async, dial._osd, dial.DialService._note_button = real
        control.load_config, control.save_config = saved


def test_dial_check() -> None:
    real = (dial.connection, dial.can_read_device, dial.bt_access, dial.service_running, dial.settings)
    try:
        on = {"enabled": True, "mode": "scroll", "invert": False}
        dial.settings = lambda: dict(on)
        dial.connection = lambda: None
        check("no K20 means no dial row", health._check_dial() is None)

        dial.connection = lambda: "usb"
        dial.can_read_device = lambda: False
        check("unreadable pad asks for the installer", health._check_dial().fix == health.FIX_INSTALLER)
        dial.can_read_device = lambda: True
        dial.service_running = lambda: False
        check("stopped service can be started", health._check_dial().fix == health.FIX_DIAL)
        dial.service_running = lambda: True
        check("running service is ok", health._check_dial().state == health.OK)
        dial.settings = lambda: {**on, "enabled": False}
        check("disabled dial is just info", health._check_dial().state == health.INFO)
        dial.settings = lambda: dict(on)

        dial.connection = lambda: "bluetooth"
        dial.bt_access = lambda: False
        check("unreadable Bluetooth Keydial asks for the installer", health._check_dial().fix == health.FIX_INSTALLER)
        dial.bt_access = lambda: True
        dial.service_running = lambda: False
        check("Bluetooth: stopped service can be started", health._check_dial().fix == health.FIX_DIAL)
        dial.service_running = lambda: True
        c = health._check_dial()
        check("Bluetooth: running service is ok and mentions Bluetooth", c.state == health.OK and "Bluetooth" in c.detail, c)
    finally:
        dial.connection, dial.can_read_device, dial.bt_access, dial.service_running, dial.settings = real


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn) and fn.__module__ == "__main__":
            fn()
    print("\nALL PASSED" if not FAILURES else f"\n{len(FAILURES)} FAILED: {FAILURES}")
    sys.exit(1 if FAILURES else 0)
