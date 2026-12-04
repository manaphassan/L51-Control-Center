"""CPU power control for Intel laptops: RAPL power limits, turbo and energy preference.

All files involved are root-owned in sysfs; `system/90-l51cc.rules` and
`system/l51cc-tmpfiles.conf` hand write access to the `wheel` group.
"""

from __future__ import annotations

import glob
import os
import time
from dataclasses import dataclass

from .hw import HardwareError

RAPL = "/sys/class/powercap/intel-rapl:0"
NO_TURBO = "/sys/devices/system/cpu/intel_pstate/no_turbo"
EPP_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/energy_performance_preference"
FREQ_GLOB = "/sys/devices/system/cpu/cpu[0-9]*/cpufreq/scaling_cur_freq"

EPP_CHOICES = ["performance", "balance_performance", "balance_power", "power"]
EPP_LABELS = {
    "performance": "Performance",
    "balance_performance": "Balanced performance",
    "balance_power": "Balanced power saving",
    "power": "Power saving",
}

PL1_MIN_W = 15
PL2_MIN_W = 25

# name -> (title, subtitle, settings). pl1/pl2 are Watts.
PROFILES = {
    "quiet": (
        "Quiet",
        "Cool and silent. Turbo off.",
        {"pl1": 25, "pl2": 35, "turbo": False, "epp": "balance_power"},
    ),
    "balanced": (
        "Balanced",
        "Everyday use with short boosts.",
        {"pl1": 35, "pl2": 55, "turbo": True, "epp": "balance_performance"},
    ),
    "performance": (
        "Performance",
        "Factory limits, full turbo.",
        {"pl1": 45, "pl2": 78, "turbo": True, "epp": "performance"},
    ),
}


@dataclass
class PowerState:
    pl1: int          # sustained limit, W
    pl2: int          # burst limit, W
    turbo: bool
    epp: str
    pl1_max: int      # hardware maximum for PL1, W


def _read(path: str) -> str:
    with open(path) as f:
        return f.read().strip()


def _write(path: str, value: str) -> None:
    try:
        with open(path, "w") as f:
            f.write(value)
    except OSError as exc:
        raise HardwareError(f"{path}: {exc.strerror}") from exc


class Power:
    def available(self) -> bool:
        return os.path.isdir(RAPL) and os.path.exists(NO_TURBO)

    def writable(self) -> bool:
        epp = glob.glob(EPP_GLOB)
        return (
            os.access(f"{RAPL}/constraint_0_power_limit_uw", os.W_OK)
            and os.access(f"{RAPL}/constraint_1_power_limit_uw", os.W_OK)
            and os.access(NO_TURBO, os.W_OK)
            and bool(epp)
            and all(os.access(p, os.W_OK) for p in epp)
        )

    def read(self) -> PowerState:
        try:
            pl1 = int(_read(f"{RAPL}/constraint_0_power_limit_uw")) // 1_000_000
            pl2 = int(_read(f"{RAPL}/constraint_1_power_limit_uw")) // 1_000_000
            pl1_max = int(_read(f"{RAPL}/constraint_0_max_power_uw")) // 1_000_000
            turbo = _read(NO_TURBO) == "0"
            epp_files = glob.glob(EPP_GLOB)
            epp = _read(epp_files[0]) if epp_files else "balance_performance"
        except (OSError, ValueError) as exc:
            raise HardwareError(f"cannot read CPU power state: {exc}") from exc
        return PowerState(pl1, pl2, turbo, epp, pl1_max or 45)

    def apply(
        self,
        pl1: int | None = None,
        pl2: int | None = None,
        turbo: bool | None = None,
        epp: str | None = None,
    ) -> PowerState:
        cur = self.read()
        new1 = cur.pl1 if pl1 is None else int(pl1)
        new2 = cur.pl2 if pl2 is None else int(pl2)
        new1 = max(PL1_MIN_W, min(cur.pl1_max, new1))
        new2 = max(max(PL2_MIN_W, new1), min(150, new2))   # burst must not be below sustained

        c0 = f"{RAPL}/constraint_0_power_limit_uw"
        c1 = f"{RAPL}/constraint_1_power_limit_uw"
        # Keep PL2 >= PL1 at every step.
        if new1 >= cur.pl1:
            _write(c1, str(new2 * 1_000_000))
            _write(c0, str(new1 * 1_000_000))
        else:
            _write(c0, str(new1 * 1_000_000))
            _write(c1, str(new2 * 1_000_000))

        if turbo is not None:
            _write(NO_TURBO, "0" if turbo else "1")
        if epp is not None:
            if epp not in EPP_CHOICES:
                raise HardwareError(f"unknown power preference {epp!r}")
            for path in glob.glob(EPP_GLOB):
                _write(path, epp)
        return self.read()

    def apply_profile(self, name: str) -> PowerState:
        try:
            settings = PROFILES[name][2]
        except KeyError:
            raise HardwareError(f"unknown profile {name!r} (choose from {', '.join(PROFILES)})") from None
        return self.apply(**settings)

    @staticmethod
    def matching_profile(state: PowerState) -> str | None:
        for name, (_t, _s, p) in PROFILES.items():
            if (state.pl1, state.pl2, state.turbo, state.epp) == (p["pl1"], p["pl2"], p["turbo"], p["epp"]):
                return name
        return None


# --------------------------------------------------------------------------- #
# Read-only CPU telemetry for the dashboard
# --------------------------------------------------------------------------- #
def cpu_freq_mhz() -> tuple[float, float] | None:
    """(average, maximum) current core frequency in MHz."""
    vals = []
    for path in glob.glob(FREQ_GLOB):
        try:
            vals.append(int(_read(path)) / 1000)
        except (OSError, ValueError):
            continue
    return (sum(vals) / len(vals), max(vals)) if vals else None


class CpuLoad:
    """CPU utilisation in percent, computed between successive calls."""

    def __init__(self) -> None:
        self._last = self._sample()

    @staticmethod
    def _sample() -> tuple[int, int]:
        with open("/proc/stat") as f:
            fields = [int(x) for x in f.readline().split()[1:]]
        idle = fields[3] + fields[4]
        return idle, sum(fields)

    def read(self) -> float:
        idle, total = self._sample()
        d_idle, d_total = idle - self._last[0], total - self._last[1]
        self._last = (idle, total)
        return 0.0 if d_total <= 0 else max(0.0, min(100.0, 100.0 * (1 - d_idle / d_total)))
