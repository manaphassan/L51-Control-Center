"""Command line interface: `l51cc status | kbd | fan | tray`."""

from __future__ import annotations

import argparse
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
        mode = "auto" if state["mode"] == "auto" else f"manual {state['percent']}%"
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
        print("auto" if state["mode"] == "auto" else f"manual {state['percent']}%")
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


def _tray(_args) -> int:
    from .tray import run

    return run()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="l51cc", description="Level51 NH50_70RH control center")
    sub = parser.add_subparsers(dest="cmd")

    sub.add_parser("status", help="show keyboard and fan status").set_defaults(func=_status)

    p = sub.add_parser("kbd", help="keyboard backlight")
    p.add_argument("level", nargs="?", help="off | on | max | N | N%%")
    p.add_argument("--color", help=f"colour name ({', '.join(COLORS)}) or RRGGBB")
    p.add_argument("--effect", help=f"animation: {', '.join(EFFECTS)}")
    p.add_argument("--speed", type=int, help="animation speed 1..100 (beat sensitivity for music effects)")
    p.set_defaults(func=_kbd)

    p = sub.add_parser("fan", help="fan speed")
    p.add_argument("speed", nargs="?", help=f"auto | {FAN_MIN_PERCENT}..100 (percent)")
    p.set_defaults(func=_fan)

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
