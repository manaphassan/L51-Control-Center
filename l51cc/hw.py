"""Hardware access for the Level51 NH50_70RH (Clevo NH50/NH70).

Everything here talks to the tuxedo-drivers kernel modules:

* keyboard backlight -> /sys/class/leds/*kbd_backlight* (clevo_acpi / tuxedo_keyboard)
* fans               -> /dev/tuxedo_io ioctl interface (tuxedo_io)
"""

from __future__ import annotations

import fcntl
import glob
import os
import struct
from dataclasses import dataclass, field

# --------------------------------------------------------------------------- #
# ioctl numbers (mirrors src/tuxedo_io/tuxedo_io_ioctl.h)
# --------------------------------------------------------------------------- #
_IOC_WRITE = 1
_IOC_READ = 2
_PTR = struct.calcsize("P")  # the driver declares the argument as `int32_t *`


def _ioc(direction: int, magic: int, nr: int) -> int:
    return (direction << 30) | (_PTR << 16) | (magic << 8) | nr


_MAGIC = 0xEC
_MAGIC_READ_CL = _MAGIC + 1
_MAGIC_WRITE_CL = _MAGIC + 2

R_HWCHECK_CL = _ioc(_IOC_READ, _MAGIC, 0x05)
R_CL_FANINFO = [_ioc(_IOC_READ, _MAGIC_READ_CL, 0x10 + i) for i in range(3)]
W_CL_FANSPEED = _ioc(_IOC_WRITE, _MAGIC_WRITE_CL, 0x10)
W_CL_FANAUTO = _ioc(_IOC_WRITE, _MAGIC_WRITE_CL, 0x11)

DEV_TUXEDO_IO = "/dev/tuxedo_io"
LEDS_DIR = "/sys/class/leds"

# The driver turns fans fully off below ~12 % and clamps 12-25 % up to 25 %.
# Never let the user pick anything that low from this tool.
FAN_MIN_PERCENT = 30
FAN_MAX_PERCENT = 100


class HardwareError(RuntimeError):
    pass


# --------------------------------------------------------------------------- #
# Fans
# --------------------------------------------------------------------------- #
@dataclass
class FanInfo:
    index: int          # 0-based
    duty_percent: int   # current PWM duty reported by the EC
    temp_c: int         # EC temperature associated with this fan
    raw: int


class Fans:
    """Clevo EC fan control through /dev/tuxedo_io."""

    def __init__(self, path: str = DEV_TUXEDO_IO):
        self.path = path

    # -- low level ---------------------------------------------------------- #
    def _ioctl_read(self, request: int) -> int:
        try:
            with open(self.path, "rb", buffering=0) as dev:
                buf = bytearray(4)
                fcntl.ioctl(dev, request, buf, True)
                return struct.unpack("<I", buf)[0]
        except OSError as exc:
            raise HardwareError(f"{self.path}: {exc.strerror}") from exc

    def _ioctl_write(self, request: int, value: int) -> None:
        try:
            with open(self.path, "rb", buffering=0) as dev:
                buf = bytearray(struct.pack("<I", value & 0xFFFFFFFF))
                fcntl.ioctl(dev, request, buf)
        except OSError as exc:
            raise HardwareError(f"{self.path}: {exc.strerror}") from exc

    # -- public API --------------------------------------------------------- #
    def available(self) -> bool:
        try:
            return self._ioctl_read(R_HWCHECK_CL) == 1
        except HardwareError:
            return False

    def read(self) -> list[FanInfo]:
        """Return info for every fan the EC reports (usually 2 on this model)."""
        fans = []
        for i, req in enumerate(R_CL_FANINFO):
            raw = self._ioctl_read(req)
            duty = raw & 0xFF
            temp = (raw >> 16) & 0xFF  # EC reports 0/1 when the sensor is unused
            if temp <= 1:
                temp = 0
            if duty == 0 and temp == 0:
                continue  # fan not fitted (the EC answers 0x100 for a missing fan)
            fans.append(
                FanInfo(
                    index=i,
                    duty_percent=round(duty * 100 / 255),
                    temp_c=temp,
                    raw=raw,
                )
            )
        return fans

    def set_percent(self, percent: int, fan_count: int | None = None) -> None:
        """Pin every fan to `percent` duty (manual mode)."""
        percent = max(FAN_MIN_PERCENT, min(FAN_MAX_PERCENT, int(percent)))
        if fan_count is None:
            fan_count = len(self.read())
        duty = round(percent * 255 / 100)
        value = 0
        for i in range(min(fan_count, 3)):
            value |= duty << (8 * i)
        self._ioctl_write(W_CL_FANSPEED, value)

    def set_auto(self) -> None:
        """Give control back to the firmware fan curve."""
        self._ioctl_write(W_CL_FANAUTO, 0x07)


def cpu_package_temp() -> float | None:
    """CPU package temperature in Celsius, from the coretemp hwmon."""
    for hwmon in glob.glob("/sys/class/hwmon/hwmon*"):
        try:
            with open(os.path.join(hwmon, "name")) as f:
                if f.read().strip() != "coretemp":
                    continue
            with open(os.path.join(hwmon, "temp1_input")) as f:
                return int(f.read()) / 1000
        except (OSError, ValueError):
            continue
    return None


# --------------------------------------------------------------------------- #
# Keyboard backlight
# --------------------------------------------------------------------------- #
COLORS = {
    "white": (255, 255, 255),
    "red": (255, 0, 0),
    "orange": (255, 100, 0),
    "yellow": (255, 200, 0),
    "green": (0, 255, 0),
    "cyan": (0, 255, 255),
    "blue": (0, 0, 255),
    "purple": (140, 0, 255),
    "magenta": (255, 0, 255),
    "pink": (255, 60, 120),
}


def parse_color(text: str) -> tuple[int, int, int]:
    text = text.strip().lower()
    if text in COLORS:
        return COLORS[text]
    text = text.lstrip("#")
    if len(text) == 6:
        try:
            return int(text[0:2], 16), int(text[2:4], 16), int(text[4:6], 16)
        except ValueError:
            pass
    raise ValueError(f"unknown colour {text!r} (use a name or RRGGBB)")


@dataclass
class _Led:
    path: str
    max_brightness: int
    multicolor: bool

    def _write(self, name: str, value: str) -> None:
        try:
            with open(os.path.join(self.path, name), "w") as f:
                f.write(value)
        except OSError as exc:
            raise HardwareError(f"{self.path}/{name}: {exc.strerror}") from exc

    def _read(self, name: str) -> str:
        with open(os.path.join(self.path, name)) as f:
            return f.read().strip()


@dataclass
class Keyboard:
    leds: list[_Led] = field(default_factory=list)

    @classmethod
    def detect(cls) -> "Keyboard":
        leds = []
        for path in sorted(glob.glob(os.path.join(LEDS_DIR, "*kbd_backlight*"))):
            try:
                with open(os.path.join(path, "max_brightness")) as f:
                    maxb = int(f.read())
            except (OSError, ValueError):
                continue
            leds.append(
                _Led(path, maxb, os.path.exists(os.path.join(path, "multi_intensity")))
            )
        return cls(leds)

    @property
    def available(self) -> bool:
        return bool(self.leds)

    @property
    def supports_color(self) -> bool:
        return any(led.multicolor for led in self.leds)

    @property
    def max_brightness(self) -> int:
        return self.leds[0].max_brightness if self.leds else 0

    def get_brightness(self) -> int:
        return int(self.leds[0]._read("brightness")) if self.leds else 0

    def set_brightness(self, level: int) -> None:
        if not self.leds:
            raise HardwareError("no keyboard backlight found (are the drivers loaded?)")
        for led in self.leds:
            led._write("brightness", str(max(0, min(led.max_brightness, level))))

    def get_color(self) -> tuple[int, int, int] | None:
        for led in self.leds:
            if led.multicolor:
                try:
                    r, g, b = (int(x) for x in led._read("multi_intensity").split())
                    return r, g, b
                except (OSError, ValueError):
                    return None
        return None

    def set_color(self, rgb: tuple[int, int, int]) -> None:
        if not self.supports_color:
            raise HardwareError("this keyboard backlight is white-only")
        value = " ".join(str(max(0, min(255, c))) for c in rgb)
        for led in self.leds:
            if led.multicolor:
                led._write("multi_intensity", value)
