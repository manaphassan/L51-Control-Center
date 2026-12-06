"""Detect a running game so the app can switch scenes by itself.

Heuristics only (no launcher integration needed): Steam/Proton games run from `steamapps/common`,
Lutris and Heroic start wine/proton processes, and gamescope is a game-session compositor.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass

_STEAM_RE = re.compile(r"/steamapps/common/([^/\x00]+)/")
_IGNORE_RE = re.compile(r"(steamwebhelper|SteamLinuxRuntime|/Steamworks Shared/|\bProton\b.*\bdownload|crashhandler|CrashReporter|UnityCrashHandler)", re.I)
_WRAPPERS = ("gamescope", "lutris-wrapper", "heroic", "gamemoderun")


def _cmdlines():
    try:
        pids = [p for p in os.listdir("/proc") if p.isdigit()]
    except OSError:
        return
    for pid in pids:
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                raw = f.read(4096)
        except OSError:
            continue
        if raw:
            yield raw.replace(b"\x00", b" ").decode("utf-8", "replace")


def match_game(cmd: str) -> str | None:
    """Name of the game a command line belongs to, or None."""
    if _IGNORE_RE.search(cmd):
        return None
    m = _STEAM_RE.search(cmd)
    if m:
        return m.group(1)
    head = cmd.split(" ", 1)[0].rsplit("/", 1)[-1]
    if head in _WRAPPERS:
        return {
            "gamescope": "Gamescope session",
            "lutris-wrapper": "Lutris game",
            "heroic": "Heroic game",
            "gamemoderun": "GameMode game",
        }[head]
    return None


def running_game() -> str | None:
    for cmd in _cmdlines() or ():
        name = match_game(cmd)
        if name:
            return name
    return None


@dataclass
class GameWatcher:
    """Debounced started/stopped events from successive polls."""
    start_after: int = 2     # consecutive polls with a game before it counts as started
    stop_after: int = 3      # consecutive polls without before it counts as stopped
    game: str | None = None
    _seen: int = 0
    _gone: int = 0
    _candidate: str | None = None

    def update(self, name: str | None) -> tuple[str, str | None] | None:
        """Feed one poll result; returns ("started", name) / ("stopped", name) or None."""
        if name:
            self._gone = 0
            if self.game:
                return None
            if name == self._candidate:
                self._seen += 1
            else:
                self._candidate, self._seen = name, 1
            if self._seen >= self.start_after:
                self.game = name
                return ("started", name)
            return None
        self._seen = 0
        self._candidate = None
        if not self.game:
            return None
        self._gone += 1
        if self._gone >= self.stop_after:
            old, self.game, self._gone = self.game, None, 0
            return ("stopped", old)
        return None


def in_window(now_minutes: int, start: str, end: str) -> bool:
    """Is a time (minutes since midnight) inside HH:MM-HH:MM, which may wrap past midnight?"""
    def mins(text: str) -> int:
        h, m = text.split(":")
        return int(h) * 60 + int(m)

    s, e = mins(start), mins(end)
    if s == e:
        return False
    return s <= now_minutes < e if s < e else (now_minutes >= s or now_minutes < e)
