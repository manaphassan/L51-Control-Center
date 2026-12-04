"""System tray front-end (GTK3 + AppIndicator, works on KDE Plasma via StatusNotifierItem).

The tray only shows status and quick actions; the full UI is the separate
`l51cc window` process (GTK4 + libadwaita).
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

from . import control, hotkeys  # noqa: E402
from .hw import Fans, HardwareError, Keyboard, cpu_package_temp  # noqa: E402
from .power import PROFILES, Power  # noqa: E402

FAN_PRESETS = [30, 40, 50, 60, 70, 80, 100]
REFRESH_MS = 2000
ICON_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ui", "icons")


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
        self._syncing = False

        self.indicator = AppIndicator3.Indicator.new_with_path(
            "l51-control-center",
            "l51cc",
            AppIndicator3.IndicatorCategory.HARDWARE,
            ICON_DIR,
        )
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title("L51 Control Center")

        self.menu = Gtk.Menu()
        self._build_menu()
        self.indicator.set_menu(self.menu)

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

        self._refresh()
        GLib.timeout_add(REFRESH_MS, self._refresh)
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
        entries = [("auto", "Automatic (firmware)")] + [
            (p, "Max (100%)" if p == 100 else f"{p}%") for p in FAN_PRESETS
        ]
        self.fan_items = self._radio_submenu("Fan speed", entries, self._on_fan)

    # -------------------------------------------------------------- handlers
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
        if self._syncing or not item.get_active():
            return
        try:
            control.power_apply(self.power, profile=key)
        except HardwareError as exc:
            _notify("CPU power", f"{exc}\nRun install-drivers.sh once to grant permission.")
        self._refresh()

    def _on_fan(self, item: Gtk.RadioMenuItem, key) -> None:
        if self._syncing or not item.get_active():
            return
        try:
            if key == "auto":
                control.set_fan_auto(self.fans)
            else:
                control.set_fan_manual(self.fans, key)
        except HardwareError as exc:
            _notify("Fan control", str(exc))
        self._refresh()

    def _quit(self, *_args) -> None:
        hotkeys.stop_service()
        # Leave the LED in its static colour; the saved effect resumes on next start.
        try:
            if self.kbd.available:
                control.kbd_apply(self.kbd, effect="none", persist=False)
        except HardwareError:
            pass
        Gtk.main_quit()

    # --------------------------------------------------------------- refresh
    def _refresh(self) -> bool:
        self._syncing = True
        try:
            cpu = cpu_package_temp()
            self.cpu_item.set_label(f"CPU: {cpu:.0f} °C" if cpu is not None else "CPU: n/a")

            if self.fans_ok:
                try:
                    infos = self.fans.read()
                    speeds = " / ".join(f"{f.duty_percent}%" for f in infos)
                    state = control.fan_state()
                    mode = "auto" if state["mode"] == "auto" else f"manual {state['percent']}%"
                    self.fan_item.set_label(f"Fans: {speeds}  ({mode})")
                    key = "auto" if state["mode"] == "auto" else state["percent"]
                    item = self.fan_items.get(key) or self.fan_items[None]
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

            if self.kbd.available:
                try:
                    on = self.kbd.get_brightness() > 0
                    if self.kbd_toggle.get_active() != on:
                        self.kbd_toggle.set_active(on)
                except (OSError, ValueError):
                    pass
        finally:
            self._syncing = False
        return True


def run() -> int:
    signal.signal(signal.SIGINT, signal.SIG_DFL)
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    TrayApp()
    Gtk.main()
    return 0
