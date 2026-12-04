"""Live telemetry: temperature, load, power draw and the reason performance is limited.

Everything is read-only and cheap; safe to call every second or two.
"""

from __future__ import annotations

import glob
import json
import os
import time
from dataclasses import dataclass, field

from . import control
from .hw import Fans, HardwareError, cpu_package_temp
from .power import CpuLoad, Power, cpu_freq_mhz

RAPL_ENERGY = "/sys/class/powercap/intel-rapl:0/energy_uj"
THROTTLE_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/thermal_throttle/package_throttle_count"
SESSION_FILE = os.path.join(control._RUNTIME_DIR, "session.json")

THROTTLE_HOLD_S = 15.0       # how long "thermal throttling" stays shown after the last event


@dataclass
class Sample:
    temp: float | None = None
    load: float = 0.0
    freq_mhz: float | None = None
    watts: float | None = None
    pl1: int | None = None
    fan_duty: int | None = None
    ec_temp: int | None = None
    thermal_throttled: bool = False
    power_limited: bool = False
    status: str = "Running free"
    level: str = "ok"          # ok | warn | bad
    time: float = field(default_factory=time.time)


def classify(temp: float | None, load: float, watts: float | None, pl1: int | None, throttled: bool) -> tuple[str, str, bool]:
    """Pure decision logic: (status text, level, power_limited)."""
    if throttled and temp is not None and temp >= 85:
        return "Thermal throttling", "bad", False
    if throttled and load >= 50:
        # The kernel counter also ticks when the firmware asserts PROCHOT for power reasons
        # (adapter limit, EC policy). That only matters while the CPU is actually busy.
        return "Throttled by firmware", "warn", False
    if watts is not None and pl1 and load >= 70 and watts >= pl1 * 0.95:
        return f"Power-limited at {pl1} W", "warn", True
    if temp is not None and temp >= 90:
        return "Very hot", "bad", False
    return "Running free", "ok", False


class Sampler:
    def __init__(self) -> None:
        self.fans = Fans()
        self.fans_ok = self.fans.available()
        self.power = Power()
        self.load = CpuLoad()
        self._energy: tuple[float, int] | None = None
        self._throttle_count = self._read_throttle()
        self._last_throttle = 0.0

    @staticmethod
    def _read_throttle() -> int | None:
        total, seen = 0, False
        for path in glob.glob(THROTTLE_GLOB):
            try:
                with open(path) as f:
                    total += int(f.read())
                    seen = True
            except (OSError, ValueError):
                continue
        return total if seen else None

    def _watts(self, now: float) -> float | None:
        try:
            with open(RAPL_ENERGY) as f:
                uj = int(f.read())
        except (OSError, ValueError):
            return None
        prev, self._energy = self._energy, (now, uj)
        if not prev or now <= prev[0]:
            return None
        delta = uj - prev[1]
        if delta < 0:      # counter wrapped
            return None
        return delta / 1e6 / (now - prev[0])

    def read(self) -> Sample:
        now = time.monotonic()
        s = Sample(temp=cpu_package_temp(), load=self.load.read())
        freq = cpu_freq_mhz()
        s.freq_mhz = freq[0] if freq else None
        s.watts = self._watts(now)
        if self.power.available():
            try:
                s.pl1 = self.power.read().pl1
            except HardwareError:
                pass
        if self.fans_ok:
            try:
                infos = self.fans.read()
                s.fan_duty = max((f.duty_percent for f in infos), default=None)
                s.ec_temp = max((f.temp_c for f in infos), default=None) or None
            except HardwareError:
                pass
        count = self._read_throttle()
        if count is not None and self._throttle_count is not None and count > self._throttle_count:
            self._last_throttle = now
        self._throttle_count = count
        s.thermal_throttled = now - self._last_throttle < THROTTLE_HOLD_S and self._last_throttle > 0
        s.status, s.level, s.power_limited = classify(s.temp, s.load, s.watts, s.pl1, s.thermal_throttled)
        return s


@dataclass
class Session:
    """Running statistics since the tray started (or was reset)."""
    started: float = field(default_factory=time.time)
    samples: int = 0
    temp_sum: float = 0.0
    temp_peak: float = 0.0
    fan_sum: float = 0.0
    fan_samples: int = 0
    watts_peak: float = 0.0
    throttle_events: int = 0
    limited_seconds: float = 0.0
    _was_throttled: bool = False
    _last: float = field(default_factory=time.monotonic)

    def add(self, s: Sample) -> None:
        now = time.monotonic()
        dt = min(10.0, now - self._last)
        self._last = now
        self.samples += 1
        if s.temp is not None:
            self.temp_sum += s.temp
            self.temp_peak = max(self.temp_peak, s.temp)
        if s.fan_duty is not None:
            self.fan_sum += s.fan_duty
            self.fan_samples += 1
        if s.watts is not None:
            self.watts_peak = max(self.watts_peak, s.watts)
        if s.thermal_throttled and not self._was_throttled:
            self.throttle_events += 1
        self._was_throttled = s.thermal_throttled
        if s.power_limited:
            self.limited_seconds += dt

    def to_dict(self) -> dict:
        return {
            "started": self.started,
            "minutes": round((time.time() - self.started) / 60, 1),
            "temp_avg": round(self.temp_sum / self.samples, 1) if self.samples else None,
            "temp_peak": round(self.temp_peak, 1),
            "fan_avg": round(self.fan_sum / self.fan_samples) if self.fan_samples else None,
            "watts_peak": round(self.watts_peak, 1) if self.watts_peak else None,
            "throttle_events": self.throttle_events,
            "limited_minutes": round(self.limited_seconds / 60, 1),
        }

    def save(self) -> None:
        os.makedirs(os.path.dirname(SESSION_FILE), exist_ok=True)
        tmp = SESSION_FILE + ".tmp"
        with open(tmp, "w") as f:
            json.dump(self.to_dict(), f)
        os.replace(tmp, SESSION_FILE)


def read_session() -> dict | None:
    try:
        with open(SESSION_FILE) as f:
            return json.load(f)
    except (OSError, ValueError):
        return None
