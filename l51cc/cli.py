"""Command line interface: `l51cc status | kbd | fan | tray`."""

from __future__ import annotations

import argparse
import os
import sys

from . import control
from .effects import EFFECTS, run_animation
from .hw import COLORS, FAN_MIN_PERCENT, Fans, HardwareError, Keyboard, cpu_package_temp, parse_color


def _status(_args) -> int:
    kbd = Keyboard.detect()
    fans = Fans()

    print("Keyboard backlight")
    if kbd.available:
        print(f"  brightness : {kbd.get_brightness()} / {kbd.max_brightness}")
        color = kbd.get_color()
        if kbd.supports_color:
            print(f"  colour     : {color}")
        else:
            print("  colour     : white only")
        print(f"  devices    : {', '.join(led.path.rsplit('/', 1)[-1] for led in kbd.leds)}")
    else:
        print("  not available (tuxedo drivers not loaded? run install-drivers.sh)")

    print("Fans")
    if fans.available():
        state = control.fan_state()
        mode = {"auto": "auto", "curve": f"curve (now {state.get('percent', '?')}%)"}.get(
            state["mode"], f"manual {state.get('percent', '?')}%")
        print(f"  mode       : {mode}")
        for fan in fans.read():
            print(f"  fan {fan.index + 1}      : {fan.duty_percent:3d}%  EC temp {fan.temp_c} C  (raw 0x{fan.raw:08x})")
    else:
        print("  not available (/dev/tuxedo_io missing or no permission)")

    cpu = cpu_package_temp()
    if cpu is not None:
        print(f"CPU package  : {cpu:.0f} C")
    return 0


def _kbd(args) -> int:
    kbd = Keyboard.detect()
    if not kbd.available:
        print("error: no keyboard backlight found (are the drivers loaded?)", file=sys.stderr)
        return 1

    if args.level is None and args.color is None and args.effect is None and args.speed is None:
        state = control.kbd_state(kbd)
        print(f"brightness {kbd.get_brightness()} / {kbd.max_brightness}, "
              f"colour {tuple(state['color'])}, effect {state['effect']}, speed {state['speed']}")
        return 0

    level = None
    if args.level is not None:
        text = args.level.lower()
        if text in ("off", "0"):
            level = 0
        elif text in ("on", "max", "full"):
            level = kbd.max_brightness
        elif text.endswith("%"):
            level = round(int(text[:-1]) * kbd.max_brightness / 100)
        else:
            level = int(text)

    rgb = parse_color(args.color) if args.color is not None else None
    if args.effect is not None and args.effect not in EFFECTS:
        raise ValueError(f"unknown effect {args.effect!r} (choose from {', '.join(EFFECTS)})")
    if args.speed is not None and not 1 <= args.speed <= 100:
        raise ValueError("speed must be 1..100")

    # Picking a colour without an effect means "go back to a static colour".
    effect = args.effect
    if effect is None and rgb is not None:
        effect = "none"
    control.kbd_apply(kbd, brightness=level, color=rgb, effect=effect, speed=args.speed)
    return 0


def _fan(args) -> int:
    fans = Fans()
    if args.speed is None:
        state = control.fan_state()
        if state["mode"] == "curve":
            print("curve " + " ".join(f"{t}C:{d}%" for t, d in state["points"]) + f"  (now {state.get('percent', '?')}%)")
        else:
            print("auto" if state["mode"] == "auto" else f"manual {state['percent']}%")
        return 0
    if args.speed.lower() == "curve":
        from . import curves

        name = args.curve
        points = None
        if name:
            if name not in curves.PRESETS:
                raise ValueError(f"unknown curve {name!r} (choose from {', '.join(curves.PRESETS)})")
            points = curves.PRESETS[name]
        pts = control.set_fan_curve(fans, points)
        print("fans: curve " + " ".join(f"{t}C:{d}%" for t, d in pts))
        return 0
    if args.speed.lower() == "auto":
        control.set_fan_auto(fans)
        print("fans: automatic")
    else:
        percent = int(args.speed.rstrip("%"))
        control.set_fan_manual(fans, percent)
        print(f"fans: manual {max(FAN_MIN_PERCENT, min(100, percent))}% "
              f"(safety guard returns to auto at {control.GUARD_TEMP_C} C)")
    return 0


def _power(args) -> int:
    from .power import EPP_CHOICES, EPP_LABELS, PROFILES, Power

    power = Power()
    if not power.available():
        print("error: CPU power controls not available on this machine", file=sys.stderr)
        return 1
    settings = {}
    if args.pl1 is not None:
        settings["pl1"] = args.pl1
    if args.pl2 is not None:
        settings["pl2"] = args.pl2
    if args.turbo is not None:
        settings["turbo"] = args.turbo == "on"
    if args.epp is not None:
        if args.epp not in EPP_CHOICES:
            raise ValueError(f"epp must be one of {', '.join(EPP_CHOICES)}")
        settings["epp"] = args.epp
    if args.profile and settings:
        raise ValueError("use either a profile or individual settings, not both")
    if args.profile:
        if args.profile not in PROFILES:
            raise ValueError(f"unknown profile {args.profile!r} (choose from {', '.join(PROFILES)})")
        control.power_apply(power, profile=args.profile)
    elif settings:
        control.power_apply(power, **settings)
    st = power.read()
    name = Power.matching_profile(st)
    print(f"profile : {PROFILES[name][0] if name else 'Custom'}")
    print(f"limits  : {st.pl1} W sustained / {st.pl2} W burst (max PL1 {st.pl1_max} W)")
    print(f"turbo   : {'on' if st.turbo else 'off'}")
    print(f"energy  : {EPP_LABELS.get(st.epp, st.epp)}")
    if not power.writable():
        print("note    : read-only. Run install-drivers.sh once to allow changes without root.")
    return 0


def _scene(args) -> int:
    from . import scenes

    all_scenes = scenes.load_scenes()
    if args.name is None:
        active = scenes.active_scene()
        for key, sc in all_scenes.items():
            print(f"{'*' if key == active else ' '} {key:10s} {sc.get('title', key):12s} {scenes_summary(sc)}")
        return 0
    if args.name not in all_scenes:
        raise ValueError(f"unknown scene {args.name!r} (choose from {', '.join(all_scenes)})")
    problems = scenes.apply_scene(args.name)
    print(f"scene {args.name} applied" + (f" ({'; '.join(problems)})" if problems else ""))
    return 0


def scenes_summary(sc: dict) -> str:
    from .ui.scenes_page import summarise

    return summarise(sc)


def _boost(args) -> int:
    from . import scenes

    if args.state == "status":
        print("on" if scenes.boost_active() else "off")
        return 0
    want = None if args.state is None else args.state == "on"
    if want is not None and want == scenes.boost_active():
        print("boost already " + ("on" if want else "off"))
        return 0
    on, problems = scenes.boost_toggle()
    print("boost " + ("on" if on else "off") + (f" ({'; '.join(problems)})" if problems else ""))
    return 0


def _doctor(_args) -> int:
    """Print a diagnostic report suitable for pasting into a bug report."""
    import platform
    import subprocess

    from . import __version__, health

    def read(path: str) -> str:
        try:
            with open(path) as f:
                return f.read().strip()
        except OSError:
            return "?"

    def run(*cmd: str) -> str:
        try:
            return subprocess.run(cmd, capture_output=True, text=True, timeout=3).stdout.strip() or "?"
        except (OSError, subprocess.SubprocessError):
            return "?"

    print(f"L51 Control Center {__version__}")
    print(f"Machine      : {read('/sys/class/dmi/id/sys_vendor')} {read('/sys/class/dmi/id/product_name')}"
          f" (BIOS {read('/sys/class/dmi/id/bios_version')})")
    print(f"Kernel       : {platform.release()}   Python {platform.python_version()}")
    print(f"Desktop      : {os.environ.get('XDG_CURRENT_DESKTOP', '?')} / {os.environ.get('XDG_SESSION_TYPE', '?')}")
    print(f"Modules      : {', '.join(m for m in ('tuxedo_io', 'tuxedo_keyboard', 'clevo_acpi', 'clevo_wmi') if f'{m} ' in read('/proc/modules')) or 'none loaded'}")
    print(f"Rebuild unit : {run('systemctl', 'is-enabled', 'l51cc-drivers.service')} / {run('systemctl', 'is-active', 'l51cc-drivers.service')}")
    print("Checks:")
    marks = {"ok": "ok  ", "warn": "WARN", "bad": "FAIL", "info": "info"}
    for c in health.run_checks():
        print(f"  [{marks.get(c.state, c.state)}] {c.title}: {c.detail}")
    return 0


def _keys(args) -> int:
    from . import hotkeys
    from .actions import all_actions

    ACTIONS = all_actions()

    if args.listen:
        return hotkeys.listen()
    if args.list:
        table = hotkeys.bindings()
        for bid, action in sorted(table.items()):
            label = ACTIONS[action].label if action in ACTIONS else f"(unknown action {action})"
            print(f"{hotkeys.friendly_name(bid):28s} {bid:28s} -> {label}")
        return 0
    if args.actions:
        for key, act in ACTIONS.items():
            print(f"{key:18s} {act.label}")
        return 0
    if args.bind:
        bid, action = args.bind
        if action not in ACTIONS:
            raise ValueError(f"unknown action {action!r}; see: l51cc keys --actions")
        hotkeys.set_binding(bid, action)
        print(f"bound {bid} -> {action}")
        return 0
    if args.unbind:
        hotkeys.set_binding(args.unbind, "none")
        print(f"{args.unbind} now passes through unchanged")
        return 0
    return hotkeys.HotkeyService().run()


def _dial(args) -> int:
    from . import dial

    changed = False
    if any(v is not None for v in (args.mode, args.invert, args.cycle, args.custom_cw, args.custom_ccw, args.osd, args.clicks_per_step)) \
            or args.enable or args.disable:
        dial.save_settings(
            enabled=True if args.enable else False if args.disable else None,
            mode=args.mode,
            invert=args.invert,
            cycle=[m.strip() for m in args.cycle.split(",") if m.strip()] if args.cycle is not None else None,
            custom_cw=args.custom_cw,
            custom_ccw=args.custom_ccw,
            osd=args.osd,
            divider=args.clicks_per_step,
        )
        changed = True
    if args.layout:
        dial.apply_layout(args.layout)
        print(f"applied the {args.layout!r} button layout")
        changed = True
    if args.button:
        key, binding = args.button
        index = dial.parse_key(key)
        dial.set_button(index, binding)
        print(f"{dial.key_name(index)} -> {dial.validate_binding(binding, check_action=False)}")
        changed = True
    if changed or args.status or args.buttons:
        s = dial.settings()
        print(f"dial: {'on' if s['enabled'] else 'off'}, preset {s['mode']} ({dial.MODES[s['mode']]}), "
              f"direction {'inverted' if s['invert'] else 'normal'}")
        print(f"press cycles through: {', '.join(s['cycle'])}")
        if args.buttons or args.status:
            for i in range(dial.BUTTON_COUNT):
                print(f"  {dial.key_name(i):11s} -> {s['buttons'].get(i, 'none')}")
        print(f"dial acts every {s['divider']} click(s)")
        if changed and dial.service_running():
            print("(the running service picks this up by itself)")
        return 0
    return dial.DialService(dump=args.dump).run()


def _window(args) -> int:
    from .ui.app import run

    return run(args.page)


def _tray(_args) -> int:
    from .tray import run

    return run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="l51cc", description="Level51 NH50_70RH control center")
    from . import __version__

    parser.add_argument("--version", action="version", version=f"l51cc {__version__}")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("status", help="show keyboard and fan status").set_defaults(func=_status)

    p = sub.add_parser("kbd", help="keyboard backlight")
    p.add_argument("level", nargs="?", help="off | on | max | N | N%%")
    p.add_argument("--color", help=f"colour name ({', '.join(COLORS)}) or RRGGBB")
    p.add_argument("--effect", help=f"animation: {', '.join(EFFECTS)}")
    p.add_argument("--speed", type=int, help="animation speed 1..100 (beat sensitivity for music effects)")
    p.set_defaults(func=_kbd)

    p = sub.add_parser("fan", help="fan speed")
    p.add_argument("speed", nargs="?", help=f"auto | curve | {FAN_MIN_PERCENT}..100 (percent)")
    p.add_argument("curve", nargs="?", help="with 'curve': quiet | balanced | gaming (default: your saved curve)")
    p.set_defaults(func=_fan)

    p = sub.add_parser("power", help="CPU power profile and limits")
    p.add_argument("profile", nargs="?", help="quiet | balanced | performance")
    p.add_argument("--pl1", type=int, help="sustained limit in watts")
    p.add_argument("--pl2", type=int, help="burst limit in watts")
    p.add_argument("--turbo", choices=["on", "off"])
    p.add_argument("--epp", help="performance | balance_performance | balance_power | power")
    p.set_defaults(func=_power)

    sub.add_parser("doctor", help="print a diagnostic report for bug reports").set_defaults(func=_doctor)

    p = sub.add_parser("scene", help="list or apply a scene")
    p.add_argument("name", nargs="?", help="scene key, e.g. gaming | work | night | stream")
    p.set_defaults(func=_scene)

    p = sub.add_parser("boost", help="Boost: performance power + maximum fans")
    p.add_argument("state", nargs="?", choices=["on", "off", "status"])
    p.set_defaults(func=_boost)

    p = sub.add_parser("keys", help="hotkey service (Fn chords and special keys)")
    p.add_argument("--listen", action="store_true", help="print raw key events (debugging)")
    p.add_argument("--list", action="store_true", help="show current key bindings")
    p.add_argument("--actions", action="store_true", help="list available actions")
    p.add_argument("--bind", nargs=2, metavar=("KEY", "ACTION"), help='e.g. fn+KEY_SPACE open_app')
    p.add_argument("--unbind", metavar="KEY", help="make a key pass through unchanged")
    p.set_defaults(func=_keys)

    p = sub.add_parser("dial", help="Huion Keydial K20: dial presets and pad buttons")
    p.add_argument("--mode", choices=["scroll", "hscroll", "zoom", "volume", "kbd_brightness", "brush_size", "undo_redo", "custom"],
                   help="switch the dial to this preset now")
    p.add_argument("--cycle", metavar="A,B,C", help="presets the dial-press button cycles through, e.g. scroll,volume,brush_size")
    p.add_argument("--invert", action=argparse.BooleanOptionalAction, default=None, help="reverse the direction")
    p.add_argument("--custom-cw", metavar="KEYS", help='"custom" preset, clockwise shortcut, e.g. "ctrl+plus"')
    p.add_argument("--custom-ccw", metavar="KEYS", help='"custom" preset, counter-clockwise shortcut')
    p.add_argument("--osd", action=argparse.BooleanOptionalAction, default=None, help="show the preset on screen when it changes")
    p.add_argument("--clicks-per-step", type=int, metavar="N", help="dial sensitivity: act on every Nth click (1-5, default 1)")
    p.add_argument("--button", nargs=2, metavar=("KEY", "BINDING"),
                   help='bind key 1-18 (as drawn on the Huion page) or "dial" (the press): none | keys:ctrl+z | keys:ctrl (hold) | mouse:ctrl+left | '
                        'run:firefox | action:mute | dial:cycle | dial:mode:volume')
    p.add_argument("--layout", choices=["huion", "clear"], help="fill all buttons with Huion's default layout, or clear them")
    p.add_argument("--buttons", action="store_true", help="list the button bindings")
    p.add_argument("--enable", action="store_true", help="turn the service on")
    p.add_argument("--disable", action="store_true", help="turn the service off")
    p.add_argument("--status", action="store_true", help="show the settings and button bindings")
    p.add_argument("--dump", action="store_true", help="run in the foreground and only print dial steps and button presses (debugging)")
    p.set_defaults(func=_dial)

    p = sub.add_parser("window", help="open the control center window")
    p.add_argument("--page", choices=["dashboard", "scenes", "keyboard", "fans", "power", "hotkeys", "huion", "health", "gpu", "monitor", "settings"], help="page to show")
    p.set_defaults(func=_window)
    sub.add_parser("tray", help="run the system tray app").set_defaults(func=_tray)
    sub.add_parser("guard", help=argparse.SUPPRESS).set_defaults(func=lambda _a: control.run_guard())
    sub.add_parser("anim", help=argparse.SUPPRESS).set_defaults(
        func=lambda _a: run_animation(control.ANIM_PID, control.ANIM_STATE)
    )

    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        return _tray(args)
    try:
        return args.func(args)
    except HardwareError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
