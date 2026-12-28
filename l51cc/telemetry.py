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
from .hw import FanInfo, Fans, HardwareError, cpu_package_temp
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
    fan_infos: list[FanInfo] | None = None
    ec_temp: int | None = None
    thermal_throttled: bool = False
    power_limited: bool = False
    status: str = "Running free"
    level: str = "ok"          # ok | warn | bad
    time: float = field(default_factory=time.time)
    # RAM
    ram_used_gb: float | None = None
    ram_total_gb: float | None = None
    swap_used_gb: float | None = None
    swap_total_gb: float | None = None
    # GPU
    gpu_mem_used_mb: int | None = None
    gpu_mem_total_mb: int | None = None
    gpu_name: str = ""
    gpu_util: int | None = None      # utilization 0-100%
    gpu_temp: int | None = None      # temperature °C
    # Battery / AC
    battery_percent: int | None = None
    battery_status: str = ""        # "Charging", "Discharging", "Full", "Not charging"
    battery_watts: float | None = None
    ac_online: bool | None = None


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


# --------------------------------------------------------------------------- #
# Standalone sensor readers (no state needed)
# --------------------------------------------------------------------------- #

def _read_ram(path='/proc/meminfo') -> tuple[float, float, float | None, float | None] | None:
    """Return used and total GiB for RAM and swap in one pass."""
    try:
        info: dict[str, int] = {}
        with open(path) as f:
            for line in f:
                if ":" in line:
                    key, val = line.split(":")
                    info[key.strip()] = int(val.split()[0])
        total = info["MemTotal"] / 1024 / 1024
        avail = info["MemAvailable"] / 1024 / 1024
        swap_used = swap_total = None
        if 'SwapTotal' in info and 'SwapFree' in info:
            swap_total = info['SwapTotal'] / 2**20
            swap_used = swap_total - info['SwapFree'] / 2**20
        return total - avail, total, swap_used, swap_total
    except (OSError, KeyError, ValueError):
        return None


def _read_gpu() -> tuple[int, int, str, int | None, int | None] | None:
    """Return (used_mb, total_mb, name, util_percent, temp_c). Tries NVIDIA first, then AMD sysfs."""
    import shutil
    import subprocess

    if shutil.which("nvidia-smi"):
        try:
            r = subprocess.run(
                ["nvidia-smi",
                 "--query-gpu=memory.used,memory.total,gpu_name,utilization.gpu,temperature.gpu",
                 "--format=csv,noheader,nounits"],
                capture_output=True, text=True, timeout=3,
            )
            if r.returncode == 0:
                parts = [p.strip() for p in r.stdout.strip().split(", ")]
                if len(parts) >= 5:
                    util = int(parts[3]) if parts[3] not in ("[N/A]", "") else None
                    temp = int(parts[4]) if parts[4] not in ("[N/A]", "") else None
                    return (int(parts[0]), int(parts[1]), parts[2], util, temp)
                if len(parts) >= 3:
                    return (int(parts[0]), int(parts[1]), parts[2], None, None)
        except (subprocess.TimeoutExpired, ValueError):
            pass
    # AMD / Intel via sysfs
    for path in glob.glob("/sys/class/drm/card*/device/mem_info_vram_used"):
        try:
            used = int(open(path).read()) // (1024 * 1024)
            total_path = path.replace("used", "total")
            total = int(open(total_path).read()) // (1024 * 1024) if os.path.exists(total_path) else 0
            dev = path.rsplit("/", 1)[0]
            name_path = dev + "/product_name"
            name = open(name_path).read().strip() if os.path.exists(name_path) else "GPU"
            # AMD gpu_busy_percent
            busy_path = dev + "/gpu_busy_percent"
            util = int(open(busy_path).read()) if os.path.exists(busy_path) else None
            temp_path = dev + "/hwmon/hwmon*/temp1_input"
            temps = glob.glob(temp_path)
            temp = int(open(temps[0]).read()) // 1000 if temps else None
            return (used, total, name, util, temp)
        except (OSError, ValueError):
            continue
    return None


def _read_battery() -> tuple[int, str, float | None] | None:
    """Return (percent, status, watts) or None if no battery."""
    for bat in glob.glob("/sys/class/power_supply/BAT*"):
        try:
            cap = int(open(f"{bat}/capacity").read())
            status = open(f"{bat}/status").read().strip()
            try:
                watts = int(open(f"{bat}/power_now").read()) / 1_000_000
            except (OSError, ValueError):
                watts = None
            return (cap, status, watts)
        except (OSError, ValueError):
            continue
    return None


def _read_ac() -> bool | None:
    """Return True if AC adapter is online."""
    for ac in glob.glob("/sys/class/power_supply/AC*") + glob.glob("/sys/class/power_supply/ACAD"):
        try:
            return open(f"{ac}/online").read().strip() == "1"
        except OSError:
            continue
    return None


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
                s.fan_infos = infos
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

        # RAM
        ram = _read_ram()
        if ram:
            s.ram_used_gb, s.ram_total_gb, s.swap_used_gb, s.swap_total_gb = ram
        # GPU
        gpu = _read_gpu()
        if gpu:
            s.gpu_mem_used_mb, s.gpu_mem_total_mb, s.gpu_name, s.gpu_util, s.gpu_temp = gpu
        # Battery / AC
        bat = _read_battery()
        if bat:
            s.battery_percent, s.battery_status, s.battery_watts = bat
        s.ac_online = _read_ac()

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
