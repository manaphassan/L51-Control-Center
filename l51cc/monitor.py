"""Interval CPU and resident memory readings, sampled only on the Monitor page."""

import os
import time
from pathlib import Path
from typing import NamedTuple


class Process(NamedTuple):
    pid: int
    name: str
    cpu: float | None
    rss_mib: float


class Activity:
    def __init__(self, root: Path = Path('/proc')):
        self.root = root
        self.cores = {}
        self.ticks = {}
        self.last = None
        self.hz = os.sysconf('SC_CLK_TCK')
        self.page_mib = os.sysconf('SC_PAGE_SIZE') / 2**20

    def _cores(self) -> dict[int, float | None]:
        previous, self.cores = self.cores, {}
        loads = {}
        try:
            lines = (self.root / 'stat').read_text().splitlines()
        except OSError:
            return loads
        for line in lines:
            if not line.startswith('cpu') or not line[3:4].isdigit():
                continue
            fields = line.split()
            try:
                index = int(fields[0][3:])
                # Guest time is already counted in user and nice ticks.
                values = [int(v) for v in fields[1:9]]
                total = sum(values)
                if len(values) < 4:
                    continue
                idle = sum(values[3:5])  # idle and I/O wait
            except ValueError:
                continue
            self.cores[index] = total, idle
            old_total, old_idle = previous.get(index, (total, idle))
            delta = total - old_total
            loads[index] = min(100, max(0, 100 * (1 - (idle - old_idle) / delta))) if delta > 0 else None
        return loads

    def read(self) -> tuple[dict[int, float | None], list[Process]]:
        now = time.monotonic()
        elapsed = now - self.last if self.last is not None else 0
        self.last = now
        previous, self.ticks = self.ticks, {}
        processes = []
        for directory in self.root.glob('[0-9]*'):
            try:
                line = (directory / 'stat').read_text(errors='replace')
                # comm can contain spaces and closing parentheses. Fields below start at state (3).
                name, _, tail = line.partition('(')[2].rpartition(')')
                fields = tail.split()
                pid = int(directory.name)
                ticks = int(fields[11]) + int(fields[12])
                key = pid, int(fields[19])  # start time distinguishes reused PIDs
                rss = int(fields[21]) * self.page_mib
            except (OSError, ValueError, IndexError):
                continue
            self.ticks[key] = ticks
            cpu = None
            if key in previous and elapsed > 0:
                cpu = max(0, ticks - previous[key]) * 100 / (self.hz * elapsed)
            processes.append(Process(pid, ' '.join(name.split()), cpu, rss))
        return self._cores(), processes
