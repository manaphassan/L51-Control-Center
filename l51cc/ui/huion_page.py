"""Huion page: the Keydial K20 drawn as it looks, with a click-to-edit editor for every key and the dial."""

from __future__ import annotations

import math
import time

import cairo
import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Gdk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from .. import dial, health  # noqa: E402
from ..actions import all_actions  # noqa: E402
from .health_page import set_dot_state, status_dot  # noqa: E402
from .helpers import _label  # noqa: E402

REFRESH_MS = 400
FLASH_SECONDS = 2.0

# Drawn at a fixed size, like the real device. The keys are ordinary buttons placed on top of the drawing.
PAD = 24
KEY_W, KEY_H, GAP = 62, 56, 8
DIAL_R = 44
KEYS_TOP = PAD + 2 * DIAL_R + 22
DEV_W = 2 * PAD + 4 * KEY_W + 3 * GAP
DEV_H = KEYS_TOP + 5 * KEY_H + 4 * GAP + PAD
DIAL_C = (PAD + DIAL_R, PAD + DIAL_R)

CSS = b"""
.k20-key {
  min-width: 0; min-height: 0; padding: 0 2px; margin: 0; border-radius: 11px;
  background-image: linear-gradient(to bottom, #4b4c54, #393a41);
  border: 1px solid #5a5b64; color: #eceef2; box-shadow: 0 2px 0 #1a1b1e;
}
.k20-key:hover { background-image: linear-gradient(to bottom, #565861, #41424a); }
.k20-key:active { box-shadow: none; }
.k20-dialbtn {
  min-width: 0; min-height: 0; padding: 0; margin: 0; border-radius: 50%;
  background-image: linear-gradient(to bottom, #5a5c64, #34353b);
  border: 2px solid #aeb2b9; color: #eceef2; box-shadow: 0 1px 3px rgba(0, 0, 0, 0.6);
}
.k20-dialbtn:hover { background-image: linear-gradient(to bottom, #6a6c75, #3e3f46); }
.k20-key.flash, .k20-dialbtn.flash { background-image: none; background-color: @accent_bg_color; color: @accent_fg_color; }
.k20-num { font-size: 0.7em; opacity: 0.55; }
.k20-text { font-size: 0.82em; font-weight: bold; }
.k20-key.flash .k20-num { opacity: 0.9; }
.k20-note { color: #aeb1b9; font-size: 0.78em; }
"""
_css_loaded = False


def _load_css() -> None:
    global _css_loaded
    if _css_loaded:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(CSS)
    Gtk.StyleContext.add_provider_for_display(Gdk.Display.get_default(), provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
    _css_loaded = True


# --------------------------------------------------------------------------- #
# Editor (shown in a popover when a key is clicked)
# --------------------------------------------------------------------------- #
MEDIA = [
    ("Previous song", "action:media_prev"),
    ("Next song", "action:media_next"),
    ("Play / pause", "action:media_play_pause"),
    ("Volume up", "action:volume_up"),
    ("Volume down", "action:volume_down"),
    ("Mute", "action:mute"),
]
TYPES = [
    ("keys", "Keyboard shortcut"),
    ("mouse", "Mouse"),
    ("media", "Multimedia"),
    ("action", "L51 action"),
    ("dial", "Dial preset"),
    ("run", "Run a program"),
    ("none", "Nothing"),
]
_MODIFIER_KEYVALS = {
    Gdk.KEY_Control_L: "ctrl", Gdk.KEY_Control_R: "ctrl",
    Gdk.KEY_Alt_L: "alt", Gdk.KEY_Alt_R: "alt", Gdk.KEY_ISO_Level3_Shift: "alt",
    Gdk.KEY_Shift_L: "shift", Gdk.KEY_Shift_R: "shift",
    Gdk.KEY_Super_L: "meta", Gdk.KEY_Super_R: "meta", Gdk.KEY_Meta_L: "meta", Gdk.KEY_Meta_R: "meta",
}


def _dropdown(name: str, labels: list[str]) -> Gtk.DropDown:
    dd = Gtk.DropDown(model=Gtk.StringList.new(labels))
    dd.update_property([Gtk.AccessibleProperty.LABEL], [name])
    dd.set_hexpand(True)
    return dd


class _Editor(Gtk.Box):
    """Pick what a key does, like the Huion driver: a type on the left, its details below."""

    def __init__(self, on_save, on_toast) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        self.set_size_request(340, -1)
        self.set_margin_top(12)
        self.set_margin_bottom(12)
        self.set_margin_start(12)
        self.set_margin_end(12)
        self.on_save = on_save
        self.on_toast = on_toast
        self.index = 0
        self._loading = False

        self.heading = _label("", "heading")
        self.append(self.heading)

        self.type_dd = _dropdown("Binding type", [label for _k, label in TYPES])
        self.type_dd.connect("notify::selected", self._on_type)
        self.append(self.type_dd)

        self.stack = Gtk.Stack()
        self.append(self.stack)

        # keyboard shortcut ----------------------------------------------------
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self.keys_entry = Gtk.Entry(placeholder_text="Click here, then press the shortcut", hexpand=True)
        self.keys_entry.update_property([Gtk.AccessibleProperty.LABEL], ["Record keyboard shortcut"])
        self.keys_entry.set_editable(False)
        self._pending_mods: list[str] = []
        ctl = Gtk.EventControllerKey()
        ctl.connect("key-pressed", self._on_key)
        self.keys_entry.add_controller(ctl)
        box.append(self.keys_entry)
        self.quick = _dropdown("Shortcut preset", ["Quick pick…"] + [
                    f"{label} ({dial.chord_text(c)})" for label, c in dial.SHORTCUT_PRESETS])
        self.quick.connect("notify::selected", self._on_quick)
        box.append(self.quick)
        hint = _label(
            "Press Ctrl, Alt or Shift on their own to hold that key while the button is held.",
            ["dim-label", "caption"], wrap=True,
        )
        box.append(hint)
        self.stack.add_named(box, "keys")

        # mouse ---------------------------------------------------------------
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        self._mouse_keys = list(dial.MOUSE_ACTIONS)
        self.mouse_dd = _dropdown("Mouse action", list(dial.MOUSE_ACTIONS.values()))
        box.append(self.mouse_dd)
        mods = Gtk.Box(spacing=12)
        self.mouse_mods: dict[str, Gtk.CheckButton] = {}
        for key, label in (("ctrl", "Ctrl"), ("alt", "Alt"), ("shift", "Shift"), ("meta", "Win")):
            cb = Gtk.CheckButton(label=label)
            self.mouse_mods[key] = cb
            mods.append(cb)
        box.append(mods)
        self.stack.add_named(box, "mouse")

        # multimedia -----------------------------------------------------------
        self.media_dd = _dropdown("Media action", [label for label, _v in MEDIA])
        self.stack.add_named(self.media_dd, "media")

        # L51 action -------------------------------------------------------------
        self._action_keys = [k for k in all_actions() if k != "none"]
        self.action_dd = _dropdown("L51 action", [all_actions()[k].label for k in self._action_keys])
        self.stack.add_named(self.action_dd, "action")

        # dial preset ------------------------------------------------------------
        self._dial_values = ["dial:cycle"] + [f"dial:mode:{m}" for m in dial.MODES]
        self.dial_dd = _dropdown("Dial preset", ["Next dial preset"] + [
                    f"Switch dial to: {v.split(' (')[0]}" for v in dial.MODES.values()])
        self.stack.add_named(self.dial_dd, "dial")

        # run a program -------------------------------------------------------------
        self.run_entry = Gtk.Entry(placeholder_text="e.g. krita  or  /usr/bin/flameshot gui", hexpand=True)
        self.run_entry.update_property([Gtk.AccessibleProperty.LABEL], ["Command to run"])
        self.stack.add_named(self.run_entry, "run")

        # nothing -------------------------------------------------------------------
        note = _label("This button does nothing here. Plasma's Drawing Tablet page can still use it.",
                      "dim-label", wrap=True)
        self.stack.add_named(note, "none")

        self.error = _label("", "error", wrap=True)
        self.error.set_visible(False)
        self.append(self.error)

        actions = Gtk.Box(spacing=8, halign=Gtk.Align.END)
        self.popover: Gtk.Popover | None = None
        cancel = Gtk.Button(label="Cancel")
        cancel.connect("clicked", lambda _b: self._close())
        save = Gtk.Button(label="Save")
        save.add_css_class("suggested-action")
        save.connect("clicked", self._on_save)
        actions.append(cancel)
        actions.append(save)
        self.append(actions)

    # -------------------------------------------------------------- loading
    def edit(self, index: int, binding: str, title: str) -> None:
        self.index = index
        self.heading.set_label(title)
        self.error.set_visible(False)
        self._loading = True
        try:
            kind, _sep, rest = binding.partition(":")
            self.keys_entry.set_text("")
            self.run_entry.set_text("")
            self.quick.set_selected(0)
            self._pending_mods = []
            for cb in self.mouse_mods.values():
                cb.set_active(False)
            tkey = "none"
            if kind == "keys":
                tkey = "keys"
                self.keys_entry.set_text(rest)
            elif kind == "mouse":
                tkey = "mouse"
                _mods, action = dial.parse_mouse(rest)
                self.mouse_dd.set_selected(self._mouse_keys.index(action))
                for part in rest.lower().split("+")[:-1]:
                    cb = self.mouse_mods.get("meta" if part == "win" else part)
                    if cb:
                        cb.set_active(True)
            elif kind == "run":
                tkey = "run"
                self.run_entry.set_text(rest)
            elif kind == "action":
                media = [v for _l, v in MEDIA]
                if binding in media:
                    tkey = "media"
                    self.media_dd.set_selected(media.index(binding))
                elif rest in self._action_keys:
                    tkey = "action"
                    self.action_dd.set_selected(self._action_keys.index(rest))
            elif kind == "dial" and binding in self._dial_values:
                tkey = "dial"
                self.dial_dd.set_selected(self._dial_values.index(binding))
            self.type_dd.set_selected([k for k, _l in TYPES].index(tkey))
            self.stack.set_visible_child_name(tkey)
        finally:
            self._loading = False

    # ------------------------------------------------------------- handlers
    def _on_type(self, *_a) -> None:
        self.stack.set_visible_child_name(TYPES[self.type_dd.get_selected()][0])
        self.error.set_visible(False)

    def _on_quick(self, dd, _p) -> None:
        i = dd.get_selected()
        if self._loading or i == 0:
            return
        self.keys_entry.set_text(dial.SHORTCUT_PRESETS[i - 1][1])

    def _on_key(self, _ctl, keyval, keycode, state) -> bool:
        """Capture a shortcut from the keyboard, the way Huion's driver does."""
        held = []
        for mask, name in ((Gdk.ModifierType.CONTROL_MASK, "ctrl"), (Gdk.ModifierType.ALT_MASK, "alt"),
                           (Gdk.ModifierType.SHIFT_MASK, "shift"), (Gdk.ModifierType.SUPER_MASK, "meta")):
            if state & mask:
                held.append(name)
        if keyval in _MODIFIER_KEYVALS:
            name = _MODIFIER_KEYVALS[keyval]
            if name not in held:
                held.append(name)
            self.keys_entry.set_text("+".join(held))        # modifiers alone are allowed (held while pressed)
            return True
        display = Gdk.Display.get_default()
        base = keyval
        ok, keys, vals = display.map_keycode(keycode)
        if ok:
            for k, v in zip(keys, vals):
                if k.group == 0 and k.level == 0:
                    base = v
                    break
        token = (Gdk.keyval_name(Gdk.keyval_to_lower(base)) or "").lower().replace("_", "")
        text = "+".join(held + [token])
        try:
            dial.parse_chord(text)
        except ValueError:
            self._show_error(f"That key cannot be used here ({token or 'unknown'}).")
            return True
        self.error.set_visible(False)
        self.keys_entry.set_text(text)
        return True

    def _show_error(self, text: str) -> None:
        self.error.set_label(text)
        self.error.set_visible(True)

    def _compose(self) -> str:
        kind = TYPES[self.type_dd.get_selected()][0]
        if kind == "keys":
            return f"keys:{self.keys_entry.get_text().strip()}"
        if kind == "mouse":
            mods = [k for k, cb in self.mouse_mods.items() if cb.get_active()]
            return "mouse:" + "+".join(mods + [self._mouse_keys[self.mouse_dd.get_selected()]])
        if kind == "media":
            return MEDIA[self.media_dd.get_selected()][1]
        if kind == "action":
            return f"action:{self._action_keys[self.action_dd.get_selected()]}"
        if kind == "dial":
            return self._dial_values[self.dial_dd.get_selected()]
        if kind == "run":
            return f"run:{self.run_entry.get_text().strip()}"
        return "none"

    def _on_save(self, *_a) -> None:
        try:
            binding = dial.validate_binding(self._compose())
        except ValueError as exc:
            self._show_error(str(exc))
            return
        self.on_save(self.index, binding)
        self._close()

    def _close(self) -> None:
        if self.popover:
            self.popover.popdown()


# --------------------------------------------------------------------------- #
# The page
# --------------------------------------------------------------------------- #
class _Key(Gtk.Button):
    def __init__(self, index: int, on_click) -> None:
        super().__init__()
        self.index = index
        self.shown = ""
        self.flash_until = 0.0
        if index == dial.DIAL_PRESS:
            self.add_css_class("k20-dialbtn")
            self.set_size_request(44, 44)
        else:
            self.add_css_class("k20-key")
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=1, halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
            self.num = Gtk.Label(label=str(index + 1))
            self.num.add_css_class("k20-num")
            self.text = Gtk.Label(justify=Gtk.Justification.CENTER, wrap=True, max_width_chars=9, lines=2,
                                  ellipsize=3)   # Pango.EllipsizeMode.END
            self.text.add_css_class("k20-text")
            box.append(self.num)
            box.append(self.text)
            self.set_child(box)
        self.connect("clicked", lambda b: on_click(self))

    def show(self, binding: str) -> None:
        if self.index != dial.DIAL_PRESS:
            label = dial.describe(binding)
            if label != self.shown:
                self.shown = label
                # a zero-width space after "+" lets "Ctrl+Shift+N" wrap instead of stretching the key
                self.text.set_label(label.replace("+", "+\u200b"))
        name = f"{dial.key_name(self.index).capitalize()}: {dial.describe(binding, long=True)}"
        tooltip = f"{name}. Click to change."
        if tooltip != self.get_tooltip_text():
            self.update_property([Gtk.AccessibleProperty.LABEL], [name])
            self.set_tooltip_text(tooltip)

    def flash(self, on: bool) -> None:
        if on:
            self.add_css_class("flash")
        else:
            self.remove_css_class("flash")


def _round_rect(cr: cairo.Context, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _draw_device(_area, cr: cairo.Context, width: int, height: int) -> None:
    """The K20 itself: body, header plate with the logo, the dial ring and the recessed key panel."""
    # body
    _round_rect(cr, 0.5, 0.5, DEV_W - 1, DEV_H - 1, 36)
    g = cairo.LinearGradient(0, 0, 0, DEV_H)
    g.add_color_stop_rgb(0, 0.20, 0.205, 0.225)
    g.add_color_stop_rgb(1, 0.13, 0.135, 0.15)
    cr.set_source(g)
    cr.fill_preserve()
    cr.set_source_rgb(0.34, 0.35, 0.38)
    cr.set_line_width(1)
    cr.stroke()

    # header plate (the dial sits on its left end)
    cx, cy = DIAL_C
    _round_rect(cr, cx, cy - 34, DEV_W - PAD - cx, 68, 34)
    cr.set_source_rgb(0.255, 0.26, 0.285)
    cr.fill()
    cr.select_font_face("Sans", cairo.FONT_SLANT_NORMAL, cairo.FONT_WEIGHT_BOLD)
    cr.set_font_size(15)
    text = "HUION"
    ext = cr.text_extents(text)
    cr.set_source_rgb(0.29, 0.56, 0.88)
    cr.move_to(DEV_W - PAD - 18 - ext.x_advance, cy - 10)
    cr.show_text(text)

    # dial ring: silver, with a darker well for the press button
    ring = cairo.LinearGradient(cx - DIAL_R, cy - DIAL_R, cx + DIAL_R, cy + DIAL_R)
    ring.add_color_stop_rgb(0, 0.93, 0.94, 0.95)
    ring.add_color_stop_rgb(1, 0.58, 0.60, 0.64)
    cr.arc(cx, cy, DIAL_R, 0, 2 * math.pi)
    cr.set_source(ring)
    cr.fill()
    cr.arc(cx, cy, DIAL_R - 1, 0, 2 * math.pi)
    cr.set_source_rgba(0, 0, 0, 0.25)
    cr.set_line_width(1)
    cr.stroke()
    inner = cairo.LinearGradient(cx, cy - 30, cx, cy + 30)
    inner.add_color_stop_rgb(0, 0.70, 0.72, 0.75)
    inner.add_color_stop_rgb(1, 0.86, 0.87, 0.89)
    cr.arc(cx, cy, 30, 0, 2 * math.pi)
    cr.set_source(inner)
    cr.fill()

    # recessed panel behind the keys
    _round_rect(cr, 14, KEYS_TOP - 12, DEV_W - 28, 5 * KEY_H + 4 * GAP + 24, 22)
    cr.set_source_rgb(0.105, 0.108, 0.12)
    cr.fill()


class HuionPage(Gtk.Box):
    def __init__(self, toast) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        _load_css()
        self.toast = toast
        self._syncing = False
        self._timer = 0
        self._last_seen = 0.0

        # --- status banner --------------------------------------------------
        self._dot = status_dot("info", 14)
        self._title = _label("", "title-3", wrap=True)
        self._sub = _label("", "dim-label", wrap=True)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, hexpand=True)
        texts.append(self._title)
        texts.append(self._sub)
        banner = Gtk.Box(spacing=16)
        banner.add_css_class("card")
        banner.add_css_class("stat-card")
        banner.add_css_class("metro-kbd")
        banner.append(self._dot)
        banner.append(texts)
        self.append(banner)

        cfg = dial.settings()

        # --- the device ------------------------------------------------------
        canvas = Gtk.DrawingArea()
        canvas.set_content_width(DEV_W)
        canvas.set_content_height(DEV_H)
        canvas.set_draw_func(_draw_device)
        fixed = Gtk.Fixed()
        fixed.set_size_request(DEV_W, DEV_H)
        overlay = Gtk.Overlay(halign=Gtk.Align.CENTER)
        overlay.set_child(canvas)
        overlay.add_overlay(fixed)
        self.keys: dict[int, _Key] = {}
        dial_key = _Key(dial.DIAL_PRESS, self._edit_key)
        self.keys[dial.DIAL_PRESS] = dial_key
        fixed.put(dial_key, DIAL_C[0] - 22, DIAL_C[1] - 22)
        for idx, (row, col, rspan, cspan) in dial.BUTTON_GRID.items():
            key = _Key(idx, self._edit_key)
            key.set_size_request(cspan * KEY_W + (cspan - 1) * GAP, rspan * KEY_H + (rspan - 1) * GAP)
            self.keys[idx] = key
            fixed.put(key, PAD + col * (KEY_W + GAP), KEYS_TOP + row * (KEY_H + GAP))
        self._dial_note = _label("", "k20-note", wrap=True)
        self._dial_note.set_justify(Gtk.Justification.LEFT)
        self._dial_note.set_size_request(DEV_W - PAD - DIAL_C[0] - DIAL_R - 24, -1)
        fixed.put(self._dial_note, DIAL_C[0] + DIAL_R + 8, DIAL_C[1] - 2)
        self.append(overlay)
        hint = _label("Click a key to change what it does. Press a key on the Keydial and it lights up here.",
                      ["dim-label", "caption"], wrap=True)
        self.append(hint)

        # --- editor popover (one, moved to whichever key was clicked) ----------
        self._editor = _Editor(self._save_key, self.toast)
        self._popover = Gtk.Popover()
        self._popover.set_child(self._editor)
        self._editor.popover = self._popover
        self._popover_parent: Gtk.Widget | None = None

        # --- dial -----------------------------------------------------------
        group = Adw.PreferencesGroup(
            title="Dial",
            description="The dial's raw signal chatters, so it is filtered into one step per click. "
            "Press the dial to switch between presets, like the Keydial's own alternate function.",
        )
        self.enable = Adw.SwitchRow(title="Use the Keydial with L51 Control Center")
        self.enable.connect("notify::active", self._on_enable)
        group.add(self.enable)

        self._modes = list(dial.MODES)
        self.mode = Adw.ComboRow(title="Current preset")
        self.mode.set_model(Gtk.StringList.new(list(dial.MODES.values())))
        self.mode.connect("notify::selected", self._on_mode)
        group.add(self.mode)

        self.cycle = Adw.ExpanderRow(
            title="Presets the dial press cycles through",
            subtitle="Each press switches to the next one that is turned on.",
        )
        self._cycle_rows: dict[str, Adw.SwitchRow] = {}
        for key, label in dial.MODES.items():
            row = Adw.SwitchRow(title=label)
            row.connect("notify::active", self._on_cycle, key)
            self.cycle.add_row(row)
            self._cycle_rows[key] = row
        group.add(self.cycle)

        self.custom_cw = Adw.EntryRow(title="Custom preset: clockwise shortcut", show_apply_button=True)
        self.custom_cw.connect("apply", self._on_custom, "cw")
        self.custom_ccw = Adw.EntryRow(title="Custom preset: counter-clockwise shortcut", show_apply_button=True)
        self.custom_ccw.connect("apply", self._on_custom, "ccw")
        group.add(self.custom_cw)
        group.add(self.custom_ccw)

        self._dividers = list(dial.DIVIDERS)
        self.sens = Adw.ComboRow(title="Dial sensitivity")
        self.sens.set_model(Gtk.StringList.new(list(dial.DIVIDERS.values())))
        self.sens.connect("notify::selected", self._on_sens)
        group.add(self.sens)

        self.invert = Adw.SwitchRow(title="Reverse direction")
        self.invert.connect("notify::active", self._on_invert)
        group.add(self.invert)
        self.osd = Adw.SwitchRow(title="Show the preset on screen when it changes")
        self.osd.connect("notify::active", self._on_osd)
        group.add(self.osd)
        self.append(group)

        # --- layouts --------------------------------------------------------
        layouts = Adw.PreferencesGroup(
            title="Layouts",
            description="Plasma's own Drawing Tablet page can also map these keys. Use one or the other for a key, not both. "
            "The Keydial's backlight, sleep time and dial speed are stored in the device and are not reachable from Linux.",
        )
        for title, subtitle, name in (
            ("Huion's default layout", "Settings, volume, brush size, brush, eraser, lasso, undo, space and the rest, "
             "as the Huion driver sets them up.", "huion"),
            ("Clear all keys", "Every key does nothing. The dial press keeps switching presets.", "clear"),
        ):
            row = Adw.ActionRow(title=title, subtitle=subtitle)
            btn = Gtk.Button(label="Apply", valign=Gtk.Align.CENTER)
            btn.update_property([Gtk.AccessibleProperty.LABEL], [f"Apply: {title}"])
            btn.connect("clicked", self._on_layout, name, title)
            row.add_suffix(btn)
            layouts.add(row)
        self.append(layouts)

        self._load(cfg)
        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)

    # ------------------------------------------------------------ keys
    def _edit_key(self, key: _Key) -> None:
        cfg = dial.settings()
        title = dial.key_name(key.index).capitalize()
        self._editor.edit(key.index, cfg["buttons"].get(key.index, "none"), title)
        if self._popover_parent is not key:
            if self._popover_parent is not None:
                self._popover.unparent()
            self._popover.set_parent(key)
            self._popover_parent = key
        self._popover.popup()

    def _save_key(self, index: int, binding: str) -> None:
        try:
            dial.set_button(index, binding)
        except ValueError as exc:
            self.toast(str(exc))
            return
        self.keys[index].show(binding)
        self.toast(f"{dial.key_name(index).capitalize()}: {dial.describe(binding, long=True)}")

    def _on_layout(self, _btn, name: str, title: str) -> None:
        dlg = Adw.AlertDialog(heading=f"Apply {title.lower()}?",
                              body="This replaces what the keys currently do. The dial press is not changed.")
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("apply", "Apply")
        dlg.set_response_appearance("apply", Adw.ResponseAppearance.SUGGESTED)

        def done(_d, response: str) -> None:
            if response != "apply":
                return
            dial.apply_layout(name)
            self._load(dial.settings())
            self.toast("Layout applied")

        dlg.connect("response", done)
        dlg.present(self)

    # ------------------------------------------------------------ syncing
    def _load(self, cfg: dict) -> None:
        self._syncing = True
        try:
            self.enable.set_active(cfg["enabled"])
            self.mode.set_selected(self._modes.index(cfg["mode"]))
            for key, row in self._cycle_rows.items():
                row.set_active(key in cfg["cycle"])
            if self.custom_cw.get_text() != cfg["custom_cw"]:
                self.custom_cw.set_text(cfg["custom_cw"])
            if self.custom_ccw.get_text() != cfg["custom_ccw"]:
                self.custom_ccw.set_text(cfg["custom_ccw"])
            self.sens.set_selected(self._dividers.index(cfg["divider"]))
            self.invert.set_active(cfg["invert"])
            self.osd.set_active(cfg["osd"])
        finally:
            self._syncing = False
        for idx, key in self.keys.items():
            key.show(cfg["buttons"].get(idx, "none"))
        press = dial.describe(cfg["buttons"].get(dial.DIAL_PRESS, "none"), long=True)
        self._dial_note.set_label(f"Dial: {dial.MODES[cfg['mode']].split(' (')[0]}\nPress: {press}")

    def _on_map(self, *_a) -> None:
        self._tick()
        if not self._timer:
            self._timer = GLib.timeout_add(REFRESH_MS, self._tick)

    def _on_unmap(self, *_a) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0

    def _tick(self) -> bool:
        """Mirror changes made elsewhere (a dial press, the CLI) and light up a pressed key."""
        if not self._busy_editing():
            self._load(dial.settings())
        self._update_status()
        got = dial.last_button()
        now = time.time()
        if got and got[1] > self._last_seen and now - got[1] < FLASH_SECONDS:
            self._last_seen = got[1]
            key = self.keys.get(got[0])
            if key:
                key.flash_until = now + FLASH_SECONDS
        for key in self.keys.values():
            key.flash(now < key.flash_until)
        return GLib.SOURCE_CONTINUE

    def _busy_editing(self) -> bool:
        """Do not overwrite a text box the user is typing in."""
        return any(w.get_focus_child() is not None for w in (self.custom_cw, self.custom_ccw))

    def _update_status(self) -> None:
        how = dial.connection()
        found = health._huion_devices().get("00000069")
        if how is None and found is None:
            state, title, sub = "info", "No Keydial K20 found", (
                "Plug it in by USB, or connect it over Bluetooth. The dial works fully over USB in tablet mode."
            )
        elif how is None:
            state, title, sub = "warn", "Keydial is in keyboard mode", (
                "Open the Health page and use Fix on 'Huion tablet mode', then unplug and replug the Keydial."
            )
        elif (dial.can_read_device() if how == "usb" else dial.bt_access()) is False:
            state, title, sub = "warn", "Cannot read the Keydial", "The udev rule is missing. Use Fix on the Health page."
        elif not dial.settings()["enabled"]:
            state, title, sub = "info", "Keydial is turned off here", "Turn it on below."
        elif not dial.service_running():
            state, title, sub = "warn", "The dial service is not running", "Use Fix on the Health page, or run: l51cc tray"
        elif how == "bluetooth":
            state, title, sub = "ok", "Keydial K20 is ready (Bluetooth)", (
                "All keys and the dial press work. The dial's rotation needs the USB cable: over Bluetooth the "
                "Keydial has no tablet mode and its dial signal is unusable."
            )
        else:
            state, title, sub = "ok", "Keydial K20 is ready", "Turn the dial or press a key to try it."
        set_dot_state(self._dot, state)
        self._title.set_label(title)
        self._sub.set_label(sub)

    # ------------------------------------------------------------ handlers
    def _on_enable(self, row, _p) -> None:
        if self._syncing:
            return
        on = row.get_active()
        dial.save_settings(enabled=on)
        if on:
            dial.ensure_service()
        self.toast("Keydial turned on" if on else "Keydial turned off")

    def _on_mode(self, row, _p) -> None:
        if self._syncing:
            return
        mode = self._modes[row.get_selected()]
        dial.save_settings(mode=mode)
        self.toast(f"Dial: {dial.MODES[mode]}")

    def _on_cycle(self, row, _p, key: str) -> None:
        if self._syncing:
            return
        chosen = [k for k, r in self._cycle_rows.items() if r.get_active()]
        if not chosen:
            self.toast("The dial needs at least one preset to cycle through")
            self._syncing = True
            row.set_active(True)
            self._syncing = False
            return
        dial.save_settings(cycle=chosen)

    def _on_custom(self, row, which: str) -> None:
        if self._syncing:
            return
        try:
            dial.save_settings(**{f"custom_{which}": row.get_text()})
        except ValueError as exc:
            row.add_css_class("error")
            self.toast(str(exc))
            return
        row.remove_css_class("error")
        self.toast("Custom shortcut saved")

    def _on_sens(self, row, _p) -> None:
        if not self._syncing:
            dial.save_settings(divider=self._dividers[row.get_selected()])

    def _on_invert(self, row, _p) -> None:
        if not self._syncing:
            dial.save_settings(invert=row.get_active())

    def _on_osd(self, row, _p) -> None:
        if not self._syncing:
            dial.save_settings(osd=row.get_active())
