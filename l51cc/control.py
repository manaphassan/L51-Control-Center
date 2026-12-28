"""Shared logic: saved settings, fan state and the thermal safety guard."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from pathlib import Path

from . import curves
from .hw import FAN_MIN_PERCENT, Fans, HardwareError, Keyboard, cpu_package_temp

# If any temperature reaches this while the fans are pinned manually, the guard
# hands control back to the firmware.
GUARD_TEMP_C = 85
GUARD_INTERVAL_S = 2

_CONFIG_DIR = os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "l51cc"
)
_CONFIG_FILE = os.path.join(_CONFIG_DIR, "config.json")

_RUNTIME_DIR = os.path.join(
    os.environ.get("XDG_RUNTIME_DIR", f"/tmp/l51cc-{os.getuid()}"), "l51cc"
)
_FAN_STATE = os.path.join(_RUNTIME_DIR, "fan.json")
_FAN_NOW = os.path.join(_RUNTIME_DIR, "fan-now.json")
_GUARD_PID = os.path.join(_RUNTIME_DIR, "guard.pid")
ANIM_STATE = os.path.join(_RUNTIME_DIR, "anim.json")
ANIM_PID = os.path.join(_RUNTIME_DIR, "anim.pid")


# --------------------------------------------------------------------------- #
# Saved settings and private, local recovery points
# --------------------------------------------------------------------------- #
def _read_config() -> dict:
    try:
        with open(_CONFIG_FILE) as f:
            cfg = json.load(f)
    except FileNotFoundError:
        return {}
    if not isinstance(cfg, dict):
        raise ValueError("Invalid configuration file")
    return cfg


def load_config() -> dict:
    try:
        return _read_config()
    except (OSError, ValueError):
        return {}


def _write_json(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as tmp:
        try:
            json.dump(data, tmp, indent=2, allow_nan=False)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def save_config(**updates) -> None:
    cfg = _read_config()
    cfg.update(updates)
    _write_json(Path(_CONFIG_FILE), cfg)


def color_scheme(cfg: dict) -> str:
    # Before 0.5 the appearance selector lived on the AI page.
    return cfg.get('ui_color_scheme', cfg.get('ai', {}).get('color_scheme', 'system'))


def list_backups() -> list[Path]:
    return sorted((Path(_CONFIG_DIR) / 'backups').glob('l51-*.json'), reverse=True)


def backup_config() -> Path:
    settings = _read_config()
    settings['ui_color_scheme'] = color_scheme(settings)
    settings.pop('ai', None)
    stamp = datetime.now().strftime('%Y-%m-%d_%H-%M-%S-%f')
    path = Path(_CONFIG_DIR) / 'backups' / f'l51-{stamp}.json'
    _write_json(path, {'format': 1, 'settings': settings})
    return path


def restore_config(path: Path) -> Path:
    """Restore only private local snapshots, preserving current AI credentials."""
    if path not in list_backups() or path.is_symlink() or not path.is_file():
        raise ValueError('Not a local L51 backup')
    st = path.stat()
    if st.st_uid != os.getuid() or st.st_mode & 0o077 or st.st_size > 4 * 1024 * 1024:
        raise ValueError('Backup must be private and under 4 MiB')
    data = json.loads(path.read_text())
    if not isinstance(data, dict) or data.get('format') != 1:
        raise ValueError('Unsupported backup format')
    settings = data.get('settings')
    if not isinstance(settings, dict) or 'ai' in settings or settings.get('ui_color_scheme') not in ('system', 'light', 'dark'):
        raise ValueError('Invalid backup settings')
    current = _read_config()
    if 'ai' in current:
        settings['ai'] = current['ai']
    undo = backup_config()
    _write_json(Path(_CONFIG_FILE), settings)
    return undo


def kbd_state(kbd: Keyboard) -> dict:
    """Saved keyboard settings with defaults filled in."""
    cfg = load_config()
    return {
        "brightness": int(cfg.get("kbd_brightness", kbd.max_brightness)),
        "color": list(cfg.get("kbd_color", [255, 255, 255])),
        "effect": cfg.get("kbd_effect", "none"),
        "speed": int(cfg.get("kbd_speed", 50)),
    }


def kbd_live_state(kbd: Keyboard) -> dict:
    """What the keyboard is doing right now, including temporary (unsaved) scene changes.

    kbd_state() is the *saved* preference; this is reality: a running animation's parameters,
    otherwise the static colour and brightness read back from the hardware.
    """
    anim = read_anim_state()
    if anim and anim.get("effect", "none") != "none":
        return {k: anim[k] for k in ("brightness", "color", "effect", "speed")}
    st = kbd_state(kbd)
    try:
        st["brightness"] = kbd.get_brightness()
        st["color"] = list(kbd.get_color() or st["color"])
    except (OSError, ValueError):
        pass
    st["effect"] = "none"
    return st


def kbd_apply(
    kbd: Keyboard,
    brightness: int | None = None,
    color: tuple[int, int, int] | list[int] | None = None,
    effect: str | None = None,
    speed: int | None = None,
    persist: bool = True,
) -> dict:
    """Single entry point for keyboard changes (static colour or animation).

    With effect "none" the LED is written directly; otherwise the parameters are
    handed to the background animation process, which picks them up live.
    """
    if not kbd.available:
        raise HardwareError("no keyboard backlight found (are the drivers loaded?)")
    # Only touch the LED for the values that were actually given (each write is
    # an ~12 ms ACPI call); a bare apply or an effect change rewrites everything.
    full = effect is not None or (brightness is None and color is None)
    state = kbd_state(kbd)
    for key, value in (
        ("brightness", brightness),
        ("color", list(color) if color is not None else None),
        ("effect", effect),
        ("speed", speed),
    ):
        if value is not None:
            state[key] = value
    state["brightness"] = max(0, min(kbd.max_brightness, int(state["brightness"])))
    state["speed"] = max(1, min(100, int(state["speed"])))

    if persist:
        save_config(
            kbd_brightness=state["brightness"],
            kbd_color=state["color"],
            kbd_effect=state["effect"],
            kbd_speed=state["speed"],
        )

    if state["effect"] == "none":
        stop_animation()
        if kbd.supports_color and (full or color is not None):
            kbd.set_color(tuple(state["color"]))
        if full or brightness is not None:
            kbd.set_brightness(state["brightness"])
    else:
        os.makedirs(_RUNTIME_DIR, exist_ok=True)
        tmp = ANIM_STATE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(state, f)
        os.replace(tmp, ANIM_STATE)
        _ensure_process(ANIM_PID, "anim")
    return state


def read_anim_state() -> dict | None:
    try:
        with open(ANIM_STATE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def stop_animation() -> None:
    """Stop the animation process (if any) and wait until it is gone."""
    pid = _pid_from(ANIM_PID)
    try:
        os.remove(ANIM_STATE)
    except FileNotFoundError:
        pass
    if pid is None:
        return
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline and _pid_running(ANIM_PID):
        time.sleep(0.02)


def power_apply(power, profile: str | None = None, persist: bool = True, **settings):
    """Apply a CPU power profile or individual settings, and remember them."""
    state = power.apply_profile(profile) if profile else power.apply(**settings)
    if persist:
        save_config(
            power={"pl1": state.pl1, "pl2": state.pl2, "turbo": state.turbo, "epp": state.epp}
        )
    return state


def apply_saved_power(power) -> None:
    saved = load_config().get("power")
    if saved and power.available() and power.writable():
        power.apply(**saved)


def apply_saved_keyboard(kbd: Keyboard) -> None:
    if kbd.available and load_config():
        kbd_apply(kbd, persist=False)


# --------------------------------------------------------------------------- #
# Fan state + guard
# --------------------------------------------------------------------------- #
def fan_state() -> dict:
    """Return {"mode": "auto"}, {"mode": "manual", "percent": N} or {"mode": "curve", "points": [...], "percent": N}."""
    try:
        with open(_FAN_STATE) as f:
            state = json.load(f)
    except (OSError, ValueError):
        return {"mode": "auto"}
    if state.get("mode") == "curve":
        try:
            with open(_FAN_NOW) as f:
                state["percent"] = int(json.load(f)["percent"])
        except (OSError, ValueError, KeyError):
            pass
    return state


def _write_fan_now(percent: int) -> None:
    """Duty the curve is currently applying. Owned by the guard; never touches fan.json."""
    os.makedirs(_RUNTIME_DIR, exist_ok=True)
    with open(_FAN_NOW, "w") as f:
        json.dump({"percent": percent}, f)


def _write_fan_state(state: dict | None) -> None:
    os.makedirs(_RUNTIME_DIR, exist_ok=True)
    if state is None:
        try:
            os.remove(_FAN_STATE)
        except FileNotFoundError:
            pass
        return
    with open(_FAN_STATE, "w") as f:
        json.dump(state, f)


def max_temperature(fans: Fans) -> float:
    temps = []
    cpu = cpu_package_temp()
    if cpu is not None:
        temps.append(cpu)
    try:
        temps.extend(f.temp_c for f in fans.read() if f.temp_c)
    except HardwareError:
        pass
    return max(temps) if temps else 0.0


def set_fan_manual(fans: Fans, percent: int) -> None:
    percent = max(FAN_MIN_PERCENT, min(100, int(percent)))
    if max_temperature(fans) >= GUARD_TEMP_C:
        raise HardwareError(
            f"refusing manual fan speed: system is already at {GUARD_TEMP_C} C or hotter"
        )
    fans.set_percent(percent)
    _write_fan_state({"mode": "manual", "percent": percent})
    _ensure_guard()


def fan_curve_points() -> list[tuple[int, int]]:
    """The saved custom curve, or the default preset."""
    saved = load_config().get("fan_curve")
    return curves.sanitize(saved) if saved else list(curves.PRESETS[curves.DEFAULT_CURVE])


def set_fan_curve(fans: Fans, points=None, persist: bool = True) -> list[tuple[int, int]]:
    """Let the guard process drive the fans along a temperature curve."""
    pts = curves.sanitize(points) if points is not None else fan_curve_points()
    if persist:
        save_config(fan_curve=[list(p) for p in pts])
    duty = max(FAN_MIN_PERCENT, min(100, curves.duty_for(pts, max_temperature(fans), GUARD_TEMP_C)))
    fans.set_percent(duty)
    _write_fan_state({"mode": "curve", "points": [list(p) for p in pts]})
    _write_fan_now(duty)
    _ensure_guard()
    return pts


def set_fan_auto(fans: Fans) -> None:
    _write_fan_state(None)      # first: tells the guard to stop touching the fans
    try:
        os.remove(_FAN_NOW)
    except OSError:
        pass
    fans.set_auto()


def _pid_from(pidfile: str) -> int | None:
    try:
        with open(pidfile) as f:
            pid = int(f.read())
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return pid if b"l51cc" in f.read() else None
    except (OSError, ValueError):
        return None


def _pid_running(pidfile: str) -> bool:
    return _pid_from(pidfile) is not None


def _guard_running() -> bool:
    return _pid_running(_GUARD_PID)


def _ensure_guard() -> None:
    _ensure_process(_GUARD_PID, "guard")


def _needs_group(group: str) -> bool:
    """True if the user is a member of *group* but the running process hasn't picked it up yet."""
    import grp
    try:
        info = grp.getgrnam(group)
    except KeyError:
        return False
    if info.gr_gid in os.getgroups():
        return False  # already active
    import pwd
    return pwd.getpwuid(os.getuid()).pw_name in info.gr_mem


def _ensure_process(pidfile: str, subcommand: str) -> None:
    if _pid_running(pidfile):
        return
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_parent + os.pathsep + env.get("PYTHONPATH", "")
    cmd = [sys.executable, "-m", "l51cc", subcommand]
    # The hotkey service needs the 'input' group to open /dev/input/*.
    # If the user was added to the group after login, `sg` picks it up
    # without requiring a re-login.
    if subcommand == "keys" and _needs_group("input"):
        import shlex
        cmd = ["sg", "input", "-c", shlex.join(cmd)]
    subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def launch_window(page: str | None = None) -> None:
    """Open (or raise) the control center window as its own process."""
    pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    env = dict(os.environ)
    env["PYTHONPATH"] = pkg_parent + os.pathsep + env.get("PYTHONPATH", "")
    # On Wayland, the window manager won't raise a window unless the launcher
    # provides a startup-notification token.  We ask the running instance to
    # raise itself through D-Bus first (Gtk4 `app.activate` → `win.present()`)
    # and also try dbus-send directly so the compositor sees the activation.
    _dbus_activate_window(page)
    cmd = [sys.executable, "-m", "l51cc", "window"] + (["--page", page] if page else [])
    subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


def _dbus_activate_window(page: str | None = None) -> None:
    """Ask an already-running window to raise itself via D-Bus.

    Uses org.freedesktop.Application.Activate (which carries the sender's
    desktop-startup-id) so the Wayland compositor grants focus.
    """
    app_id = "io.github.manaphassan.L51ControlCenter"
    obj_path = "/" + app_id.replace(".", "/")
    try:
        if page:
            subprocess.run([
                "dbus-send", "--session", "--type=method_call",
                f"--dest={app_id}", obj_path,
                "org.gtk.Actions.Activate",
                "string:show-page",
                f"array:variant:string:{page}",
                "dict:string:string:",
            ], check=False, timeout=2,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        else:
            subprocess.run([
                "dbus-send", "--session", "--type=method_call",
                f"--dest={app_id}", obj_path,
                "org.freedesktop.Application.Activate",
                "dict:string:string:",
            ], check=False, timeout=2,
               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        pass  # dbus-send not available or timed out — the Popen fallback will start one


def _notify(summary: str, body: str) -> None:
    if shutil.which("notify-send"):
        subprocess.run(
            ["notify-send", "-u", "critical", "-i", "dialog-warning", summary, body],
            check=False,
        )


def run_guard() -> int:
    """Background watchdog: runs only while the fans are in manual mode."""
    os.makedirs(_RUNTIME_DIR, exist_ok=True)

    # Acquire an exclusive lock so a second guard instance exits immediately,
    # even if the first hasn't written its PID file yet.
    lock_path = _GUARD_PID + ".lock"
    lock_fd = open(lock_path, "w")
    try:
        fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (IOError, OSError):
        lock_fd.close()
        return 0  # another guard is already running
    # lock_fd stays open (and locked) for the lifetime of this process.

    with open(_GUARD_PID, "w") as f:
        f.write(str(os.getpid()))

    fans = Fans()

    def restore_and_exit(*_):
        try:
            set_fan_auto(fans)
        finally:
            sys.exit(0)

    # Logging out / killing the guard must never leave fans pinned.
    signal.signal(signal.SIGTERM, restore_and_exit)
    signal.signal(signal.SIGINT, restore_and_exit)
    signal.signal(signal.SIGHUP, restore_and_exit)

    failures = 0
    try:
        state = fan_state()
        while state.get("mode") in ("manual", "curve"):
            try:
                temp = max_temperature(fans)
                failures = 0
            except Exception:
                failures += 1
                if failures >= 3:
                    break
                time.sleep(GUARD_INTERVAL_S)
                state = fan_state()
                continue
            if temp >= GUARD_TEMP_C and state.get("mode") != "curve":
                set_fan_auto(fans)
                _notify(
                    "Fans returned to automatic",
                    f"Temperature reached {temp:.0f} C while fans were set manually.",
                )
                break
            if state.get("mode") == "curve":
                # The state file is the source of truth: a new curve (or a scene change) may have
                # set the fans since our last pass, and we must continue from there.
                applied = state.get("percent")
                duty = curves.next_duty(state.get("points"), temp, applied, GUARD_TEMP_C)
                if duty is not None and state.get("mode") == "curve":   # still wanted?
                    try:
                        fans.set_percent(duty)
                    except HardwareError:
                        failures += 1
                        if failures >= 3:
                            break
                    else:
                        _write_fan_now(duty)
            time.sleep(GUARD_INTERVAL_S)
            state = fan_state()
        if state.get("mode") == "auto":
            # Auto was requested while we were mid-write: the last word is always "auto".
            try:
                fans.set_auto()
            except HardwareError:
                pass
    finally:
        try:
            os.remove(_GUARD_PID)
        except OSError:
            pass
    return 0
