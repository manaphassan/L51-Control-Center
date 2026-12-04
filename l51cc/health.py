"""System health checks for the Level51 NH50_70RH (no GTK, safe to import anywhere).

`run_checks()` inspects everything the control center depends on (drivers, device
permissions, background services) and returns a list of `Check` rows. Every check is
cheap (a few file reads; two tiny subprocesses) and never raises.

`run_fix(fix_id)` starts the matching repair without blocking.
"""

from __future__ import annotations

import glob
import os
import platform
import shutil
import subprocess
import sys
import threading
from dataclasses import dataclass
from typing import Callable

from . import dial, hotkeys
from .hw import DEV_TUXEDO_IO, Fans, Keyboard
from .power import Power

OK, WARN, BAD, INFO = "ok", "warn", "bad", "info"

FIX_INSTALLER = "installer"
FIX_HOTKEYS = "start_hotkeys"
FIX_TRAY = "start_tray"
FIX_HUION = "huion_switcher"
FIX_DIAL = "start_dial"

INSTALLER_NAME = "install-drivers.sh"
SERVICE_NAME = "l51cc-drivers.service"
DEV_UINPUT = "/dev/uinput"

# Huion devices whose pad buttons and dial only work once `huion-switcher` has put them into
# tablet mode (the kernel ships the matching HID-BPF program). The Kamvas pens are handled by
# the kernel's uclogic driver and need nothing.
HUION_VENDOR = "0000256C"
HUION_SWITCHER = "/usr/lib/udev/huion-switcher"
HUION_SWITCHED_DEVICES = {"00000069": "Keydial K20"}   # USB product id -> name


@dataclass
class Check:
    id: str
    title: str
    state: str                  # "ok" | "warn" | "bad" | "info"
    detail: str                 # one short human sentence
    fix: str | None = None      # None, "installer", "start_hotkeys", "start_tray", "huion_switcher" or "start_dial"


# --------------------------------------------------------------------------- #
# Small helpers
# --------------------------------------------------------------------------- #
def _loaded_modules() -> set[str]:
    names: set[str] = set()
    try:
        with open("/proc/modules") as f:
            names = {line.split(" ", 1)[0] for line in f}
    except OSError:
        pass
    return names


def _module_present(name: str, loaded: set[str]) -> bool:
    # /sys/module also lists modules compiled into the kernel
    return name in loaded or os.path.isdir(f"/sys/module/{name}")


def _run(cmd: list[str], timeout: float) -> tuple[int, str] | None:
    """Run a short command; None if it is missing, times out or fails to start."""
    try:
        res = subprocess.run(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            timeout=timeout,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return res.returncode, res.stdout.strip()


def _secure_boot() -> bool | None:
    """True/False for Secure Boot on/off, None if it cannot be determined."""
    # Fast path: the EFI variable (4 attribute bytes, then the value byte). `mokutil`
    # reports the same thing but takes ~75 ms to start.
    for path in glob.glob("/sys/firmware/efi/efivars/SecureBoot-*"):
        try:
            with open(path, "rb") as f:
                data = f.read(5)
            if len(data) == 5:
                return data[4] == 1
        except OSError:
            continue
    if shutil.which("mokutil"):
        res = _run(["mokutil", "--sb-state"], 1.5)
        if res:
            text = res[1].lower()
            if "disabled" in text:
                return False
            if "enabled" in text:
                return True
            if "not supported" in text or "doesn't support" in text:
                return False
    if not os.path.isdir("/sys/firmware/efi"):
        return False  # legacy BIOS boot: no Secure Boot
    return None


def _process_args() -> list[list[str]]:
    """Command lines of all processes (best effort)."""
    out = []
    try:
        entries = os.listdir("/proc")
    except OSError:
        return out
    for entry in entries:
        if not entry.isdigit():
            continue
        try:
            with open(f"/proc/{entry}/cmdline", "rb") as f:
                raw = f.read(1024)
        except OSError:
            continue
        if raw:
            out.append(raw.decode("utf-8", "replace").split("\0"))
    return out


def _tray_running() -> bool:
    for args in _process_args():
        for i in range(len(args) - 2):
            if args[i] == "-m" and args[i + 1] == "l51cc" and args[i + 2] == "tray":
                return True
    return False


# --------------------------------------------------------------------------- #
# Individual checks
# --------------------------------------------------------------------------- #
def _check_drivers(sb: bool | None) -> Check:
    loaded = _loaded_modules()
    kernel = platform.release()
    missing = [m for m in ("tuxedo_io", "tuxedo_keyboard") if not _module_present(m, loaded)]
    if not any(_module_present(m, loaded) for m in ("clevo_acpi", "clevo_wmi")):
        missing.append("clevo_acpi")
    if missing:
        return Check(
            "drivers", "Hardware drivers", BAD,
            f"Not loaded for kernel {kernel}: {', '.join(missing)}.",
            FIX_INSTALLER,
        )
    signed = " and signed" if sb else ""
    return Check("drivers", "Hardware drivers", OK, f"Loaded{signed} for kernel {kernel}.")


def _check_fans() -> Check:
    title = "Fan control"
    if not os.path.exists(DEV_TUXEDO_IO):
        return Check("fans", title, BAD, "The fan interface is missing (driver not loaded).", FIX_INSTALLER)
    if not os.access(DEV_TUXEDO_IO, os.R_OK | os.W_OK):
        return Check("fans", title, BAD, "No permission to use the fan interface.", FIX_INSTALLER)
    if not Fans().available():
        return Check("fans", title, WARN, "The driver does not report a supported fan controller.")
    return Check("fans", title, OK, "Fan interface is ready and writable.")


def _check_keyboard() -> Check:
    title = "Keyboard backlight"
    kbd = Keyboard.detect()
    if not kbd.available:
        return Check("keyboard", title, BAD, "No keyboard backlight found (driver not loaded).", FIX_INSTALLER)
    for led in kbd.leds:
        files = [os.path.join(led.path, "brightness")]
        if led.multicolor:
            files.append(os.path.join(led.path, "multi_intensity"))
        if not all(os.access(p, os.W_OK) for p in files):
            return Check("keyboard", title, BAD, "No permission to change the backlight.", FIX_INSTALLER)
    kind = "RGB" if kbd.supports_color else "White"
    return Check("keyboard", title, OK, f"{kind} backlight found and writable.")


def _check_power() -> Check:
    title = "CPU power controls"
    power = Power()
    if not power.available():
        return Check("power", title, INFO, "Power limits are not exposed on this system.")
    if not power.writable():
        return Check("power", title, WARN, "Power limits are visible but not writable.", FIX_INSTALLER)
    return Check("power", title, OK, "Power limits, turbo and energy preference are writable.")


def _check_hotkeys() -> Check:
    title = "Hotkey service"
    if hotkeys.service_running():
        return Check("hotkeys", title, OK, "Running; Fn shortcuts are active.")
    return Check("hotkeys", title, WARN, "Not running, so Fn shortcuts do nothing.", FIX_HOTKEYS)


def _check_uinput() -> Check:
    title = "Virtual keyboard access"
    if not os.path.exists(DEV_UINPUT):
        return Check("uinput", title, WARN, "/dev/uinput is missing, hotkeys cannot forward keys.", FIX_INSTALLER)
    if not os.access(DEV_UINPUT, os.W_OK):
        return Check("uinput", title, WARN, "No permission to write /dev/uinput.", FIX_INSTALLER)
    return Check("uinput", title, OK, "/dev/uinput is writable.")


def _check_rebuild() -> Check:
    title = "Automatic driver rebuild"
    if not shutil.which("systemctl"):
        return Check("rebuild", title, INFO, "systemd was not found on this system.")
    res = _run(["systemctl", "is-enabled", SERVICE_NAME], 2.0)
    if res is not None and res[1].splitlines()[:1] == ["enabled"]:
        return Check("rebuild", title, OK, "Drivers rebuild themselves after kernel updates.")
    return Check(
        "rebuild", title, WARN,
        "Not set up, so a kernel update would disable the drivers.",
        FIX_INSTALLER,
    )


def _check_tray() -> Check:
    title = "Tray icon"
    if _tray_running():
        return Check("tray", title, OK, "Running in the system tray.")
    return Check("tray", title, WARN, "Not running, so there is no quick access from the panel.", FIX_TRAY)


def _check_music() -> Check:
    title = "Music capture"
    if shutil.which("parec"):
        return Check("music", title, OK, "Audio capture (parec) is available for music lighting.")
    return Check("music", title, WARN, "Install pulseaudio-utils (parec) for music-reactive lighting.")


def _huion_devices() -> dict[str, bool]:
    """Connected Huion devices that need the switcher: {product id: already in tablet mode}.

    huion-switcher publishes HUION_FIRMWARE_ID on the device's udev record once it has switched it.
    """
    found: dict[str, bool] = {}
    for node in glob.glob("/sys/class/hidraw/hidraw*"):
        try:
            with open(os.path.join(node, "device", "uevent")) as f:
                uevent = f.read()
        except OSError:
            continue
        hid_id = next((ln.split("=", 1)[1] for ln in uevent.splitlines() if ln.startswith("HID_ID=")), "")
        parts = hid_id.upper().split(":")
        if len(parts) != 3 or parts[1] != HUION_VENDOR or parts[2] not in HUION_SWITCHED_DEVICES:
            continue
        switched = False
        try:
            with open(os.path.join(node, "dev")) as f:
                devnum = f.read().strip()
            with open(f"/run/udev/data/c{devnum}") as f:
                switched = any(ln.startswith("E:HUION_FIRMWARE_ID=") for ln in f)
        except OSError:
            pass
        found[parts[2]] = found.get(parts[2], False) or switched
    return found


def _check_huion() -> Check | None:
    """Only shown while a device that needs the switcher is plugged in (or a Keydial is on Bluetooth)."""
    title = "Huion tablet mode"
    found = _huion_devices()
    if not found:
        if dial.bluetooth_present():
            return Check("huion", title, INFO,
                         "Keydial K20 is connected over Bluetooth: its keys and the dial press work; "
                         "the dial's rotation needs the USB cable.")
        return None
    names = ", ".join(HUION_SWITCHED_DEVICES[pid] for pid in sorted(found))
    if not os.path.exists(HUION_SWITCHER):
        fix = FIX_HUION if shutil.which("dnf") else None
        return Check("huion", title, WARN,
                     f"{names}: install huion-switcher so the buttons and dial work.", fix)
    if not all(found.values()):
        return Check("huion", title, WARN,
                     f"{names} is still in keyboard mode. Unplug it and plug it in again.")
    return Check("huion", title, OK, f"{names} is in tablet mode (pad buttons and dial available).")


def _check_dial() -> Check | None:
    """Only shown once the K20 is usable: in tablet mode over USB, or connected over Bluetooth."""
    how = dial.connection()
    if how is None:
        return None
    title = "Huion dial"
    access = dial.can_read_device() if how == "usb" else dial.bt_access()
    if access is False:
        return Check("dial", title, WARN, "No permission to read the Keydial (udev rule missing).", FIX_INSTALLER)
    cfg = dial.settings()
    if not cfg["enabled"]:
        return Check("dial", title, INFO, "Turned off on the Huion page.")
    if not dial.service_running():
        return Check("dial", title, WARN, "The dial service is not running, so the Keydial does nothing.", FIX_DIAL)
    if how == "bluetooth":
        return Check("dial", title, OK, "Keys and dial press are active over Bluetooth (turn the dial over USB).")
    return Check("dial", title, OK, f"Dial is active: {dial.MODES[cfg['mode']].lower()}.")


def _check_secure_boot(sb: bool | None) -> Check:
    title = "Secure Boot"
    if sb is None:
        return Check("secureboot", title, INFO, "State could not be determined.")
    if sb:
        return Check("secureboot", title, INFO, "On. The installer signs the drivers for it.")
    return Check("secureboot", title, INFO, "Off. Drivers load without signing.")


def _safe(fn: Callable[..., Check | None], ident: str, title: str, *args) -> Check | None:
    try:
        return fn(*args)
    except Exception as exc:  # a broken check must never take the page down
        return Check(ident, title, INFO, f"Could not check ({type(exc).__name__}).")


def run_checks() -> list[Check]:
    """Run every check, in the order they should be shown. Never raises."""
    try:
        sb = _secure_boot()
    except Exception:
        sb = None
    checks = [
        _safe(_check_drivers, "drivers", "Hardware drivers", sb),
        _safe(_check_fans, "fans", "Fan control"),
        _safe(_check_keyboard, "keyboard", "Keyboard backlight"),
        _safe(_check_power, "power", "CPU power controls"),
        _safe(_check_hotkeys, "hotkeys", "Hotkey service"),
        _safe(_check_uinput, "uinput", "Virtual keyboard access"),
        _safe(_check_tray, "tray", "Tray icon"),
        _safe(_check_rebuild, "rebuild", "Automatic driver rebuild"),
        _safe(_check_music, "music", "Music capture"),
        _safe(_check_huion, "huion", "Huion tablet mode"),
        _safe(_check_dial, "dial", "Huion dial"),
        _safe(_check_secure_boot, "secureboot", "Secure Boot", sb),
    ]
    return [c for c in checks if c is not None]


def summary(checks: list[Check]) -> tuple[str, str]:
    """(overall_state, one-line text), e.g. ("ok", "All systems go")."""
    bad = sum(1 for c in checks if c.state == BAD)
    warn = sum(1 for c in checks if c.state == WARN)
    n = bad + warn
    if n == 0:
        return OK, "All systems go"
    text = "1 thing needs attention" if n == 1 else f"{n} things need attention"
    return (BAD if bad else WARN), text


# --------------------------------------------------------------------------- #
# Fixes
# --------------------------------------------------------------------------- #
def installer_path() -> str | None:
    """install-drivers.sh, found by walking up from this file's directory."""
    folder = os.path.dirname(os.path.abspath(__file__))
    while True:
        candidate = os.path.join(folder, INSTALLER_NAME)
        if os.path.isfile(candidate):
            return candidate
        parent = os.path.dirname(folder)
        if parent == folder:
            return None
        folder = parent


def _spawn(cmd: list[str], env: dict[str, str]) -> None:
    proc = subprocess.Popen(
        cmd,
        env=env,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    # reap the child when it exits so it does not linger as a zombie
    threading.Thread(target=proc.wait, daemon=True).start()


def run_fix(fix_id: str) -> str:
    """Start the repair without blocking; returns a short message for a toast."""
    try:
        if fix_id == FIX_INSTALLER:
            path = installer_path()
            packaged = "/usr/libexec/l51cc-build-drivers"
            if not path and os.access(packaged, os.X_OK):
                # RPM install: the permissions and the service are already packaged; (re)build the modules.
                _spawn(["pkexec", packaged], dict(os.environ))
                return "Building the drivers. Enter your password when asked."
            if not path:
                return "Could not find install-drivers.sh"
            env = dict(os.environ)
            env["L51CC_ELEVATE"] = "pkexec"   # the script elevates itself (pkexec drops the env)
            _spawn(["bash", path], env)
            return "Installer started. Enter your password when asked."
        if fix_id == FIX_HOTKEYS:
            hotkeys.ensure_service()
            return "Starting the hotkey service"
        if fix_id == FIX_DIAL:
            dial.ensure_service()
            return "Starting the dial service"
        if fix_id == FIX_HUION:
            dnf = shutil.which("dnf")
            if not dnf:
                return "dnf was not found; install huion-switcher with your package manager"
            _spawn(["pkexec", dnf, "install", "-y", "huion-switcher"], dict(os.environ))
            return "Installing huion-switcher. Enter your password, then replug the tablet."
        if fix_id == FIX_TRAY:
            pkg_parent = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
            env = dict(os.environ)
            env["PYTHONPATH"] = pkg_parent + os.pathsep + env.get("PYTHONPATH", "")
            _spawn([sys.executable, "-m", "l51cc", "tray"], env)
            return "Starting the tray icon"
    except Exception as exc:
        return f"Could not start the fix: {exc}"
    return "Unknown fix"
