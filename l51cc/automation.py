"""Background automation run by the tray: game auto-switch, quiet hours, session stats, alerts."""

from __future__ import annotations

import datetime
import time
from typing import Callable

from . import control, gamedetect, scenes
from .actions import osd
from .telemetry import Sample, Sampler, Session

THROTTLE_ALERT_GAP_S = 300


class Automation:
    def __init__(self, notify: Callable[[str, str], None] | None = None) -> None:
        self.sampler = Sampler()
        self.session = Session()
        self.watcher = gamedetect.GameWatcher()
        self.notify = notify or (lambda title, body: osd(f"{title}: {body}" if body else title))
        self.last: Sample | None = None
        self._last_save = 0.0
        self._last_alert = 0.0
        self._was_throttled = False
        self._ticks = 0

    # ------------------------------------------------------------------ config
    @staticmethod
    def _cfg() -> dict:
        return control.load_config()

    # -------------------------------------------------------------------- tick
    def tick(self) -> Sample:
        """Call every ~3 s."""
        self._ticks += 1
        sample = self.sampler.read()
        self.last = sample
        self.session.add(sample)
        now = time.monotonic()
        if now - self._last_save > 10:
            self._last_save = now
            try:
                self.session.save()
            except OSError:
                pass
        self._thermal_alert(sample, now)
        cfg = self._cfg()
        self._games(cfg)
        if self._ticks % 10 == 1:           # about every 30 s
            self._quiet_hours(cfg)
        return sample

    # ------------------------------------------------------------------ alerts
    def _thermal_alert(self, sample: Sample, now: float) -> None:
        if (sample.thermal_throttled and sample.level == "bad" and not self._was_throttled
                and now - self._last_alert > THROTTLE_ALERT_GAP_S):
            self._last_alert = now
            self.notify("CPU is thermal throttling", "Lower the power limit, raise the fan curve, or clean the vents.")
        self._was_throttled = sample.thermal_throttled

    # ------------------------------------------------------------------- games
    def _games(self, cfg: dict) -> None:
        if not cfg.get("auto_game", True):
            if self.watcher.game and scenes.has_snapshot("game"):
                scenes.restore_snapshot("game")
            self.watcher.game = None
            return
        event = self.watcher.update(gamedetect.running_game())
        if not event:
            return
        kind, name = event
        scene_key = cfg.get("game_scene", "gaming")
        if kind == "started":
            if scenes.boost_active():
                return                       # Boost already gives everything; do not fight it
            scenes.take_snapshot("game")
            problems = scenes.apply_scene(scene_key, persist=False)
            title = scenes.load_scenes().get(scene_key, {}).get("title", scene_key)
            self.notify(f"{name} detected", f"{title} scene on" + (f" ({problems[0]})" if problems else ""))
        elif scenes.has_snapshot("game"):
            scenes.restore_snapshot("game")
            self.notify(f"{name} closed", "Your previous settings are back")

    # ------------------------------------------------------------ quiet hours
    def _quiet_hours(self, cfg: dict) -> None:
        q = cfg.get("quiet_hours") or {}
        if not q.get("enabled"):
            if scenes.has_snapshot("quiet"):
                scenes.restore_snapshot("quiet")
            return
        if self.watcher.game or scenes.boost_active():
            return
        now = datetime.datetime.now()
        inside = gamedetect.in_window(now.hour * 60 + now.minute, q.get("start", "23:00"), q.get("end", "07:00"))
        if inside and not scenes.has_snapshot("quiet"):
            scenes.take_snapshot("quiet")
            scenes.apply_scene(q.get("scene", "night"), persist=False)
            self.notify("Quiet hours", "Night scene on")
        elif not inside and scenes.has_snapshot("quiet"):
            scenes.restore_snapshot("quiet")
            self.notify("Quiet hours over", "Your previous settings are back")

    # ------------------------------------------------------------------ state
    def icon_state(self) -> str:
        """Which tray icon variant to show."""
        if self.last and self.last.level == "bad":
            return "hot"
        if scenes.boost_active():
            return "boost"
        if self.watcher.game:
            return "game"
        return "normal"
