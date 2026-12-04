"""System tray front-end (GTK3 + AppIndicator, works on KDE Plasma via StatusNotifierItem)."""

from __future__ import annotations

import signal
import subprocess
import shutil

import gi

gi.require_version("Gtk", "3.0")
gi.require_version("AppIndicator3", "0.1")
from gi.repository import AppIndicator3, GLib, Gtk  # noqa: E402

from . import control  # noqa: E402
from .hw import Fans, HardwareError, Keyboard, cpu_package_temp  # noqa: E402
from .window import ControlWindow  # noqa: E402

FAN_PRESETS = [30, 40, 50, 60, 70, 80, 100]
REFRESH_MS = 2000


def _notify(summary: str, body: str = "") -> None:
    if shutil.which("notify-send"):
        subprocess.run(["notify-send", "-i", "computer-laptop", summary, body], check=False)


class TrayApp:
    def __init__(self) -> None:
        self.kbd = Keyboard.detect()
        self.fans = Fans()
        self.fans_ok = self.fans.available()
        self._syncing = False
        self.window: ControlWindow | None = None

        self.indicator = AppIndicator3.Indicator.new(
            "l51-control-center",
            "computer-laptop",
            AppIndicator3.IndicatorCategory.HARDWARE,
        )
        self.indicator.set_status(AppIndicator3.IndicatorStatus.ACTIVE)
        self.indicator.set_title("Level51 Control Center")

        self.menu = Gtk.Menu()
        self._build_menu()
        self.indicator.set_menu(self.menu)

        try:
            control.apply_saved_keyboard(self.kbd)
        except HardwareError as exc:
            _notify("Keyboard backlight", str(exc))

        self._refresh()
        GLib.timeout_add(REFRESH_MS, self._refresh)

    # ------------------------------------------------------------------ menu
    def _build_menu(self) -> None:
        self.cpu_item = Gtk.MenuItem(label="CPU: …")
        self.cpu_item.set_sensitive(False)
        self.fan_item = Gtk.MenuItem(label="Fans: …")
        self.fan_item.set_sensitive(False)
        self.menu.append(self.cpu_item)
        self.menu.append(self.fan_item)
        self.menu.append(Gtk.SeparatorMenuItem())

        open_item = Gtk.MenuItem(label="Open Control Center…")
        open_item.connect("activate", self._show_window)
        self.menu.append(open_item)
        self.indicator.set_secondary_activate_target(open_item)  # middle-click

        self.kbd_toggle = Gtk.CheckMenuItem(label="Keyboard light")
        self.kbd_toggle.set_sensitive(self.kbd.available)
        self.kbd_toggle.connect("toggled", self._on_kbd_toggle)
        self.menu.append(self.kbd_toggle)

        self._build_fan_menu()

        self.menu.append(Gtk.SeparatorMenuItem())
        quit_item = Gtk.MenuItem(label="Quit")
        quit_item.connect("activate", self._quit)
        self.menu.append(quit_item)
        self.menu.show_all()

    def _build_fan_menu(self) -> None:
        root = Gtk.MenuItem(label="Fan speed")
        sub = Gtk.Menu()
        root.set_submenu(sub)
        self.menu.append(root)

        self.fan_items: dict[object, Gtk.RadioMenuItem] = {}
        if not self.fans_ok:
            item = Gtk.MenuItem(label="Not available (drivers not loaded)")
            item.set_sensitive(False)
            sub.append(item)
            return

        group = None
        for key, label in [("auto", "Automatic (firmware)")] + [
            (p, "Max (100%)" if p == 100 else f"{p}%") for p in FAN_PRESETS
        ]:
            item = Gtk.RadioMenuItem.new_with_label_from_widget(group, label)
            group = group or item
            item.connect("toggled", self._on_fan, key)
            sub.append(item)
            self.fan_items[key] = item

    # -------------------------------------------------------------- handlers
    def _show_window(self, *_args) -> None:
        if self.window is None:
            self.window = ControlWindow(self.kbd, self.fans, self.fans_ok)
        self.window.load_state()
        self.window.show_all()
        self.window.present()

    def _on_kbd_toggle(self, item: Gtk.CheckMenuItem) -> None:
        if self._syncing:
            return
        try:
            if item.get_active():
                st = control.kbd_state(self.kbd)
                level = st["brightness"] or self.kbd.max_brightness
                control.kbd_apply(self.kbd, brightness=level)
            else:
                # Turn off without losing the saved brightness for the next "on".
                control.kbd_apply(self.kbd, brightness=0, persist=False)
        except HardwareError as exc:
            _notify("Keyboard backlight", str(exc))
        if self.window is not None:
            self.window.load_state()

    def _quit(self, *_args) -> None:
        # Leave the LED in its static colour; the saved effect resumes on next start.
        try:
            if self.kbd.available:
                control.kbd_apply(self.kbd, effect="none", persist=False)
        except HardwareError:
            pass
        Gtk.main_quit()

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
                    if self.window is not None:
                        temps = " / ".join(f"{f.temp_c} °C" for f in infos if f.temp_c)
                        self.window.update_fan_status(
                            f"Now: {speeds}" + (f"  ·  EC temp {temps}" if temps else ""), state
                        )
                    key = "auto" if state["mode"] == "auto" else state["percent"]
                    item = self.fan_items.get(key) or self.fan_items["auto"]
                    if not item.get_active():
                        item.set_active(True)
                except HardwareError:
                    self.fan_item.set_label("Fans: error reading EC")
            else:
                self.fan_item.set_label("Fans: unavailable")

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
