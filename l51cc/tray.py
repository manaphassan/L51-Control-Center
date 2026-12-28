"""System tray front-end (GTK3 + AppIndicator, works on KDE Plasma via StatusNotifierItem).

The tray shows status and quick actions and runs the background automation (game auto-switch,
quiet hours, throttle alerts, session statistics). The full UI is the separate `l51cc window`
process (GTK4 + libadwaita).
"""

from __future__ import annotations

import os
import shutil
import signal
import subprocess
import sys

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AppIndicator3", "0.1")
from gi.repository import AppIndicator3, GLib, Gtk  # noqa: E402

from . import control, curves, dial, hotkeys, scenes  # noqa: E402
from .actions import game_mode_on, game_mode_toggle  # noqa: E402
from .automation import Automation  # noqa: E402
from .hw import Fans, HardwareError, Keyboard  # noqa: E402
from .power import PROFILES, Power  # noqa: E402

FAN_PRESETS = [30, 40, 50, 60, 70, 80, 100]
REFRESH_MS = 3000
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "icons")
ICONS = {"normal": "l51cc", "hot": "l51cc-hot", "boost": "l51cc-boost", "game": "l51cc-game"}


def _notify(summary: str, body: str = "") -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-i", "l51cc", summary, body], check=False)


class TrayApp:
    def __init__(self) -> None:
        self.kbd = Keyboard.detect()
        self.fans = Fans()
        self.fans_ok = self.fans.available()
        self.power = Power()
        self.power_ok = self.power.available()
        self.auto = Automation(notify=_notify)
        self._syncing = False
        self._icon = "normal"

        self.indicator = AppIndicator3.Indicator.new_with_path(
            "l51-control-center",
            ICONS["normal"],
            AppIndicator3.IndicatorCategory.HARDWARE,
            ICON_DIR,
        )
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title("L51 Control Center")

        self.menu = Gtk.Menu()
        self._build_menu()
        self.indicator.set_menu(self.menu)

        # A restart during automation must not overwrite the active temporary scene.
        if not any(scenes.has_snapshot(key) for key in ("quiet", "game", "boost")):
            try:
                control.apply_saved_keyboard(self.kbd)
            except HardwareError as exc:
                _notify("Keyboard backlight", str(exc))
            try:
                control.apply_saved_power(self.power)
            except HardwareError as exc:
                _notify("CPU power", str(exc))
        if control.load_config().get("hotkeys_enabled", True):
            hotkeys.ensure_service()
        if dial.settings()["enabled"]:
            dial.ensure_service()   # idles until a Huion Keydial K20 in tablet mode is plugged in

        self._refresh()
        GLib.timeout_add(REFRESH_MS, self._refresh)

        # Periodic git workspace scanning
        self._git_state: dict[str, str] = {}       # path → "clean"/"dirty"/"behind"
        self._git_notify_cooldown: dict[str, float] = {}  # path → last notify time
        self._git_first_scan = True
        GLib.timeout_add_seconds(300, self._git_scan_tick)   # every 5 minutes
        GLib.timeout_add_seconds(30, lambda: (self._git_scan_tick(), False)[-1])  # first scan after 30s
        if not (self.kbd.available and self.fans_ok):
            # Drivers still missing, e.g. right after a kernel update while l51cc-drivers.service
            # is rebuilding them: restart ourselves as soon as they appear.
            GLib.timeout_add_seconds(10, self._wait_for_drivers)

    def _wait_for_drivers(self) -> bool:
        if Keyboard.detect().available and Fans().available():
            _notify("L51 Control Center", "Drivers are ready")
            os.execv(sys.executable, [sys.executable, "-m", "l51cc", "tray"])
        return True

    # ------------------------------------------------------------------ menu
    def _build_menu(self) -> None:
        self.cpu_item = Gtk.MenuItem(label="CPU: …")
        self.cpu_item.set_sensitive(False)
        self.fan_item = Gtk.MenuItem(label="Fans: …")
        self.fan_item.set_sensitive(False)
        self.menu.append(self.cpu_item)
        self.menu.append(self.fan_item)
        self.menu.append(Gtk.SeparatorMenuItem())

        open_item = Gtk.MenuItem(label="Open L51 Control Center")
        open_item.connect("activate", lambda *_: control.launch_window())
        self.menu.append(open_item)
        self.indicator.set_secondary_activate_target(open_item)  # middle-click

        self._build_scene_menu()

        self.boost_item = Gtk.CheckMenuItem(label="Boost (performance + max fans)")
        self.boost_item.connect("toggled", self._on_boost)
        self.menu.append(self.boost_item)

        self.game_item = Gtk.CheckMenuItem(label="Game mode (Windows key off)")
        self.game_item.connect("toggled", self._on_game_mode)
        self.menu.append(self.game_item)

        self.kbd_toggle = Gtk.CheckMenuItem(label="Keyboard light")
        self.kbd_toggle.set_sensitive(self.kbd.available)
        self.kbd_toggle.connect("toggled", self._on_kbd_toggle)
        self.menu.append(self.kbd_toggle)

        self._build_power_menu()
        self._build_fan_menu()

        self.menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label="Quit tray")
        quit_item.connect("activate", self._quit)
        self.menu.append(quit_item)
        self.menu.show_all()

    def _radio_submenu(self, title: str, entries, handler) -> dict:
        root = Gtk.MenuItem(label=title)
        sub = Gtk.Menu()
        root.set_submenu(sub)
        self.menu.append(root)
        items: dict = {}
        group = None
        for key, label in entries:
            if key == "---":
                sub.append(Gtk.SeparatorMenuItem())
                continue
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            group = group or item
            item.connect("toggled", handler, key)
            sub.append(item)
            items[key] = item
        # invisible member so "custom" settings can leave every visible item unchecked
        hidden = Gtk.RadioMenuItem.new_with_label_from_widget(group, "")
        hidden.set_no_show_all(True)
        sub.append(hidden)
        items[None] = hidden
        return items

    def _build_scene_menu(self) -> None:
        entries = [(k, s.get("title", k)) for k, s in scenes.load_scenes().items()]
        self.scene_items = self._radio_submenu("Scene", entries, self._on_scene)

    def _build_power_menu(self) -> None:
        if not self.power_ok:
            self.power_items = {}
            return
        self.power_items = self._radio_submenu(
            "CPU power", [(k, v[0]) for k, v in PROFILES.items()], self._on_power
        )

    def _build_fan_menu(self) -> None:
        if not self.fans_ok:
            self.fan_items = {}
            return
        entries = [("auto", "Automatic (firmware)")]
        entries += [(("curve", n), f"Curve: {n.capitalize()}") for n in curves.PRESETS]
        entries += [(("curve", "custom"), "Curve: Mine")]
        entries += [("---", "")]
        entries += [(p, "Max (100%)" if p == 100 else f"{p}%") for p in FAN_PRESETS]
        self.fan_items = self._radio_submenu("Fan speed", entries, self._on_fan)

    # -------------------------------------------------------------- handlers
    def _on_scene(self, item, key) -> None:
        if self._syncing or not item.get_active() or key is None:
            return
        problems = scenes.apply_scene(key)
        title = scenes.load_scenes().get(key, {}).get("title", key)
        _notify(f"{title} scene", problems[0] if problems else "Applied")
        self._refresh()

    def _on_boost(self, item) -> None:
        if self._syncing or item.get_active() == scenes.boost_active():
            return
        on, problems = scenes.boost_toggle()
        _notify("Boost on" if on else "Boost off", problems[0] if problems else "")
        self._refresh()

    def _on_game_mode(self, item) -> None:
        if self._syncing or item.get_active() == game_mode_on():
            return
        game_mode_toggle()
        if item.get_active() and not hotkeys.service_running():
            hotkeys.ensure_service()
        self._refresh()

    def _on_kbd_toggle(self, item: Gtk.CheckMenuItem) -> None:
        if self._syncing:
            return
        try:
            if item.get_active():
                st = control.kbd_state(self.kbd)
                control.kbd_apply(self.kbd, brightness=st["brightness"] or self.kbd.max_brightness)
            else:
                # Turn off without losing the saved brightness for the next "on".
                control.kbd_apply(self.kbd, brightness=0, persist=False)
        except HardwareError as exc:
            _notify("Keyboard backlight", str(exc))

    def _on_power(self, item: Gtk.RadioMenuItem, key) -> None:
        if self._syncing or not item.get_active() or key is None:
            return
        try:
            control.power_apply(self.power, profile=key)
        except HardwareError as exc:
            _notify("CPU power", f"{exc}\nRun install-drivers.sh once to grant permission.")
        self._refresh()

    def _on_fan(self, item: Gtk.RadioMenuItem, key) -> None:
        if self._syncing or not item.get_active() or key is None:
            return
        try:
            if key == "auto":
                control.set_fan_auto(self.fans)
            elif isinstance(key, tuple):
                name = key[1]
                control.set_fan_curve(self.fans, None if name == "custom" else curves.PRESETS[name],
                                      persist=name == "custom")
            else:
                control.set_fan_manual(self.fans, key)
        except HardwareError as exc:
            _notify("Fan control", str(exc))
        self._refresh()

    def _quit(self, *_args) -> None:
        hotkeys.stop_service()
        dial.stop_service()
        # Leave the LED in its static colour; the saved effect resumes on next start.
        try:
            if self.kbd.available:
                control.kbd_apply(self.kbd, effect="none", persist=False)
        except HardwareError:
            pass
        Gtk.main_quit()

    # ----------------------------------------------------------- git scan
    def _git_scan_tick(self) -> bool:
        import threading

        def scan():
            from .git_workspace import _check_project, _discover_projects

            projects = [_check_project(p) for p in _discover_projects()]
            GLib.idle_add(self._handle_git_results, projects)

        threading.Thread(target=scan, daemon=True).start()
        return True  # keep the timer

    def _handle_git_results(self, projects: list[dict]) -> bool:
        import time

        now = time.monotonic()

        # First scan: populate state silently (no notification flood on startup)
        if self._git_first_scan:
            self._git_state = {
                p["path"]: (
                    "dirty" if p["status"] == "dirty"
                    else "behind" if p.get("behind", 0) > 0
                    else "clean"
                )
                for p in projects
            }
            self._git_first_scan = False
            return False

        for p in projects:
            path = p["path"]
            name = p["name"]
            old = self._git_state.get(path, "clean")

            # Determine current state
            if p["status"] == "dirty":
                new = "dirty"
            elif p.get("behind", 0) > 0:
                new = "behind"
            else:
                new = "clean"

            self._git_state[path] = new

            # Only notify on transitions
            if old == new:
                continue

            # Throttle: 30 minutes per repo
            last = self._git_notify_cooldown.get(path, 0)
            if now - last < 1800:
                continue

            if new == "dirty" and old != "dirty":
                _notify(
                    f"Git: {name}",
                    f"{p['uncommitted']} uncommitted file{'s' if p['uncommitted'] != 1 else ''}",
                )
                self._git_notify_cooldown[path] = now
            elif new == "behind" and old != "behind":
                _notify(
                    f"Git: {name}",
                    f"{p['behind']} commit{'s' if p['behind'] != 1 else ''} behind remote",
                )
                self._git_notify_cooldown[path] = now

        return False

    # --------------------------------------------------------------- refresh
    def _fan_menu_key(self, state: dict):
        if state["mode"] == "auto":
            return "auto"
        if state["mode"] == "curve":
            pts = [tuple(p) for p in state.get("points", [])]
            for name, preset in curves.PRESETS.items():
                if pts == [tuple(p) for p in preset]:
                    return ("curve", name)
            return ("curve", "custom")
        return state.get("percent")

    def _refresh(self) -> bool:
        self._syncing = True
        try:
            try:
                sample = self.auto.tick()
            except Exception as exc:     # automation must never take the tray down
                print(f"automation error: {exc}", file=sys.stderr)
                sample = self.auto.last
            if sample is not None and sample.temp is not None:
                extra = "" if sample.level == "ok" else f" · {sample.status}"
                self.cpu_item.set_label(f"CPU: {sample.temp:.0f} °C{extra}")
            else:
                self.cpu_item.set_label("CPU: n/a")

            if self.fans_ok:
                try:
                    infos = self.fans.read()
                    speeds = " / ".join(f"{f.duty_percent}%" for f in infos)
                    state = control.fan_state()
                    mode = {"auto": "auto", "curve": "curve"}.get(state["mode"], f"manual {state.get('percent', '')}%")
                    self.fan_item.set_label(f"Fans: {speeds}  ({mode})")
                    item = self.fan_items.get(self._fan_menu_key(state)) or self.fan_items[None]
                    if not item.get_active():
                        item.set_active(True)
                except HardwareError:
                    self.fan_item.set_label("Fans: error reading EC")
            else:
                self.fan_item.set_label("Fans: unavailable")

            if self.power_ok:
                try:
                    profile = Power.matching_profile(self.power.read())
                    item = self.power_items.get(profile) or self.power_items[None]
                    if not item.get_active():
                        item.set_active(True)
                except HardwareError:
                    pass

            try:
                active = scenes.active_scene()
                item = self.scene_items.get(active) or self.scene_items[None]
                if not item.get_active():
                    item.set_active(True)
            except Exception:
                pass

            boost = scenes.boost_active()
            if self.boost_item.get_active() != boost:
                self.boost_item.set_active(boost)
            gm = game_mode_on()
            if self.game_item.get_active() != gm:
                self.game_item.set_active(gm)

            if self.kbd.available:
                try:
                    on = self.kbd.get_brightness() > 0
                    if self.kbd_toggle.get_active() != on:
                        self.kbd_toggle.set_active(on)
                except (OSError, ValueError):
                    pass

            icon = self.auto.icon_state()
            if icon != self._icon:
                self._icon = icon
                self.indicator.set_icon_full(ICONS[icon], "L51 Control Center")
        finally:
            self._syncing = False
        return True


def run() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    TrayApp()
    Gtk.main()
    return 0
