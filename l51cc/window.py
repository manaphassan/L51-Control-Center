"""Control window with sliders for keyboard backlight, colour, effects and fans."""

from __future__ import annotations

import colorsys

import gi

gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GLib, Gtk  # noqa: E402

from . import control  # noqa: E402
from .effects import EFFECTS  # noqa: E402
from .hw import FAN_MIN_PERCENT, Fans, HardwareError, Keyboard  # noqa: E402

_CSS = b"""
scale.hue trough {
    background-image: linear-gradient(to right,
        #f00, #ff0, #0f0, #0ff, #00f, #f0f, #f00);
    min-height: 10px; border-radius: 5px;
}
scale.hue highlight, scale.sat highlight, scale.val highlight { background: transparent; }
scale.sat trough, scale.val trough { min-height: 10px; border-radius: 5px; }
scale.val trough { background-image: linear-gradient(to right, #000, #fff); }
"""

THROTTLE_MS = 50


def _hex(rgb: tuple[int, int, int]) -> str:
    return "#%02x%02x%02x" % rgb


class ControlWindow(Gtk.Window):
    def __init__(self, kbd: Keyboard, fans: Fans, fans_ok: bool) -> None:
        super().__init__(title="Level51 Control Center")
        self.kbd = kbd
        self.fans = fans
        self.fans_ok = fans_ok
        self._loading = False
        self._pending: dict = {}
        self._flush_id = 0
        self._fan_flush_id = 0

        self.set_default_size(420, -1)
        self.set_resizable(False)
        self.set_border_width(12)
        self.connect("delete-event", lambda w, _e: w.hide() or True)

        screen = Gdk.Screen.get_default()
        self._sat_css = Gtk.CssProvider()
        base_css = Gtk.CssProvider()
        base_css.load_from_data(_CSS)
        Gtk.StyleContext.add_provider_for_screen(screen, base_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.StyleContext.add_provider_for_screen(screen, self._sat_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=14)
        self.add(box)
        box.pack_start(self._build_keyboard(), False, False, 0)
        box.pack_start(self._build_fans(), False, False, 0)
        self.load_state()

    # ------------------------------------------------------------- helpers
    @staticmethod
    def _scale(lo: float, hi: float, step: float, css: str | None = None) -> Gtk.Scale:
        s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
        s.set_hexpand(True)
        s.set_draw_value(False)
        if css:
            s.get_style_context().add_class(css)
        return s

    def _row(self, grid: Gtk.Grid, row: int, label: str, widget: Gtk.Widget) -> Gtk.Label:
        title = Gtk.Label(label=label, xalign=0)
        value = Gtk.Label(xalign=1)
        value.set_width_chars(5)
        grid.attach(title, 0, row, 1, 1)
        grid.attach(widget, 1, row, 1, 1)
        grid.attach(value, 2, row, 1, 1)
        return value

    def _frame(self, title: str) -> tuple[Gtk.Frame, Gtk.Grid]:
        frame = Gtk.Frame(label=title)
        grid = Gtk.Grid(column_spacing=10, row_spacing=10)
        grid.set_border_width(10)
        frame.add(grid)
        return frame, grid

    # ------------------------------------------------------------ keyboard
    def _build_keyboard(self) -> Gtk.Widget:
        frame, grid = self._frame("Keyboard backlight")
        if not self.kbd.available:
            grid.attach(Gtk.Label(label="Not available (drivers not loaded)"), 0, 0, 1, 1)
            return frame

        self.bright = self._scale(0, self.kbd.max_brightness, 1, "val")
        self.bright_lbl = self._row(grid, 0, "Brightness", self.bright)
        self.bright.connect("value-changed", self._on_bright)

        row = 1
        self.hue = self.sat = None
        if self.kbd.supports_color:
            self.hue = self._scale(0, 360, 1, "hue")
            self.hue_lbl = self._row(grid, row, "Colour", self.hue)
            self.hue.connect("value-changed", self._on_color)
            self.sat = self._scale(0, 100, 1, "sat")
            self.sat_lbl = self._row(grid, row + 1, "Saturation", self.sat)
            self.sat.connect("value-changed", self._on_color)
            row += 2

        self.effect = Gtk.ComboBoxText()
        for key, label in EFFECTS.items():
            self.effect.append(key, label)
        self.effect.set_hexpand(True)
        grid.attach(Gtk.Label(label="Animation", xalign=0), 0, row, 1, 1)
        grid.attach(self.effect, 1, row, 2, 1)
        self.effect.connect("changed", self._on_effect)

        self.speed = self._scale(1, 100, 1)
        self.speed_lbl = self._row(grid, row + 1, "Speed / sensitivity", self.speed)
        self.speed.connect("value-changed", self._on_speed)
        return frame

    def _current_rgb(self) -> tuple[int, int, int]:
        h = self.hue.get_value() / 360
        s = self.sat.get_value() / 100
        r, g, b = colorsys.hsv_to_rgb(h, s, 1.0)
        return round(r * 255), round(g * 255), round(b * 255)

    def _update_sat_gradient(self) -> None:
        pure = _hex(tuple(round(c * 255) for c in colorsys.hsv_to_rgb(self.hue.get_value() / 360, 1, 1)))
        self._sat_css.load_from_data(
            f"scale.sat trough {{ background-image: linear-gradient(to right, #fff, {pure}); }}".encode()
        )

    def _on_bright(self, scale) -> None:
        self.bright_lbl.set_text(f"{round(scale.get_value() * 100 / self.kbd.max_brightness)}%")
        if not self._loading:
            self._queue(brightness=int(scale.get_value()))

    def _on_color(self, _scale) -> None:
        self.hue_lbl.set_text(f"{round(self.hue.get_value())}°")
        self.sat_lbl.set_text(f"{round(self.sat.get_value())}%")
        self._update_sat_gradient()
        if not self._loading:
            # Moving the colour implies "use this colour", unless an animation owns it.
            self._queue(color=self._current_rgb())

    def _on_effect(self, combo) -> None:
        key = combo.get_active_id() or "none"
        self.speed.set_sensitive(key != "none")
        if not self._loading:
            self._queue(effect=key)

    def _on_speed(self, scale) -> None:
        self.speed_lbl.set_text(f"{int(scale.get_value())}")
        if not self._loading:
            self._queue(speed=int(scale.get_value()))

    def _queue(self, **changes) -> None:
        """Coalesce slider drags into at most one hardware update per THROTTLE_MS."""
        self._pending.update(changes)
        if not self._flush_id:
            self._flush_id = GLib.timeout_add(THROTTLE_MS, self._flush)

    def _flush(self) -> bool:
        self._flush_id = 0
        changes, self._pending = self._pending, {}
        try:
            control.kbd_apply(self.kbd, **changes)
        except HardwareError as exc:
            print(f"keyboard: {exc}")
        return False

    # ---------------------------------------------------------------- fans
    def _build_fans(self) -> Gtk.Widget:
        frame, grid = self._frame("Fans")
        if not self.fans_ok:
            grid.attach(Gtk.Label(label="Not available (drivers not loaded)"), 0, 0, 1, 1)
            return frame

        self.fan_auto = Gtk.CheckButton(label="Automatic (firmware fan curve)")
        grid.attach(self.fan_auto, 0, 0, 3, 1)
        self.fan_slider = self._scale(FAN_MIN_PERCENT, 100, 1)
        self.fan_lbl = self._row(grid, 1, "Speed", self.fan_slider)
        self.fan_status = Gtk.Label(xalign=0)
        grid.attach(self.fan_status, 0, 2, 3, 1)
        self.fan_auto.connect("toggled", self._on_fan_change)
        self.fan_slider.connect("value-changed", self._on_fan_change)
        return frame

    def _on_fan_change(self, _w) -> None:
        manual = not self.fan_auto.get_active()
        self.fan_slider.set_sensitive(manual)
        self.fan_lbl.set_text(f"{int(self.fan_slider.get_value())}%")
        if self._loading:
            return
        if self._fan_flush_id:
            GLib.source_remove(self._fan_flush_id)
        # Longer debounce than the LEDs: the EC needs ~100 ms per fan write.
        self._fan_flush_id = GLib.timeout_add(250, self._fan_flush)

    def _fan_flush(self) -> bool:
        self._fan_flush_id = 0
        try:
            if self.fan_auto.get_active():
                control.set_fan_auto(self.fans)
            else:
                control.set_fan_manual(self.fans, int(self.fan_slider.get_value()))
        except HardwareError as exc:
            self.fan_status.set_text(str(exc))
        return False

    # --------------------------------------------------------------- state
    def load_state(self) -> None:
        """Populate widgets from saved settings / live fan state without writing."""
        self._loading = True
        try:
            if self.kbd.available:
                st = control.kbd_state(self.kbd)
                self.bright.set_value(st["brightness"])
                if self.hue is not None:
                    h, s, _v = colorsys.rgb_to_hsv(*(c / 255 for c in st["color"]))
                    self.hue.set_value(round(h * 360))
                    self.sat.set_value(round(s * 100))
                self.effect.set_active_id(st["effect"] if st["effect"] in EFFECTS else "none")
                self.speed.set_value(st["speed"])
                self.speed.set_sensitive(st["effect"] != "none")
                self._on_bright(self.bright)
                if self.hue is not None:
                    self._on_color(None)
                self._on_speed(self.speed)
            if self.fans_ok:
                fs = control.fan_state()
                self.fan_auto.set_active(fs["mode"] == "auto")
                self.fan_slider.set_value(fs.get("percent", 60))
                self._on_fan_change(None)
        finally:
            self._loading = False

    def update_fan_status(self, text: str, state: dict) -> None:
        """Called by the tray refresh timer; keeps the fan controls in sync."""
        if not self.fans_ok:
            return
        self.fan_status.set_text(text)
        if self._fan_flush_id == 0:  # don't fight the user's drag
            auto = state["mode"] == "auto"
            if auto != self.fan_auto.get_active():
                self._loading = True
                self.fan_auto.set_active(auto)
                self._on_fan_change(None)
                self._loading = False
