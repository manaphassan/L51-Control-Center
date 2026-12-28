"""Scenes page: manage scenes, game auto-switch, quiet hours and the MangoHud preset."""

from __future__ import annotations

import os
import re
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from .. import control, scenes  # noqa: E402
from ..effects import EFFECTS  # noqa: E402
from ..power import PROFILES  # noqa: E402

MANGOHUD_CONF = os.path.expanduser("~/.config/MangoHud/l51.conf")
MANGOHUD_TEXT = """\
# L51 Control Center preset. Use with:  MANGOHUD_CONFIGFILE=~/.config/MangoHud/l51.conf mangohud %command%
legacy_layout=false
background_alpha=0.35
round_corners=10
font_size=20
position=top-left
toggle_hud=Shift_R+F12
fps
frametime
frame_timing
cpu_stats
cpu_temp
cpu_power
cpu_mhz
gpu_stats
gpu_temp
gpu_power
vram
ram
"""
LAUNCH_OPTION = "MANGOHUD_CONFIGFILE=~/.config/MangoHud/l51.conf mangohud %command%"

TIME_RE = re.compile(r"^([01]?\d|2[0-3]):[0-5]\d$")


def summarise(scene: dict) -> str:
    bits = []
    k = scene.get("kbd")
    if k:
        eff = EFFECTS.get(k.get("effect", "none"), "Static")
        bright = k.get("brightness", 255)
        bits.append("Lights off" if not bright else f"{eff} lights")
    f = scene.get("fans")
    if f:
        mode = f.get("mode", "auto")
        bits.append("Fans auto" if mode == "auto" else f"Fans {f.get('percent', '')}%" if mode == "manual"
                    else f"Fan curve{(' ' + f['curve']) if 'curve' in f else ''}")
    p = scene.get("power")
    if p:
        bits.append(f"{PROFILES[p['profile']][0]} power" if "profile" in p else f"{p.get('pl1', '?')} W")
    if scene.get("creative_mode"):
        bits.extend(["Discrete GPU for L51 launches", "Huion shortcuts"])
    return " · ".join(bits) or "Empty scene"


class ScenesPage(Gtk.Box):
    def __init__(self, toast: Callable[[str], None], on_changed: Callable[[], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self.toast = toast
        self.on_changed = on_changed
        self._rows: list[Adw.ActionRow] = []
        self._loading = False

        self.group = Adw.PreferencesGroup(
            title="Scenes",
            description="A scene sets keyboard lighting, fans and CPU power in one click. "
            "Switch from here, the Dashboard, the tray, or Fn+1 to Fn+4.",
        )
        add = Gtk.Button(label="Save current as scene…")
        add.add_css_class("pill")
        add.connect("clicked", self._on_save_current)
        self.group.set_header_suffix(add)
        self.append(self.group)

        self._build_automation()
        self._build_overlay()
        self.refresh()

    # --------------------------------------------------------------- scene list
    def refresh(self) -> None:
        for row in self._rows:
            self.group.remove(row)
        self._rows.clear()
        all_scenes = scenes.load_scenes()
        active = scenes.active_scene()
        for key, scene in all_scenes.items():
            title = scene.get("title", key)
            row = Adw.ActionRow(title=title, subtitle=summarise(scene), use_markup=False)
            row.add_prefix(Gtk.Image.new_from_icon_name(scene.get("icon", "l51-star-symbolic")))
            if key == active:
                tag = Gtk.Label(label="ACTIVE")
                tag.add_css_class("status-chip")
                tag.set_valign(Gtk.Align.CENTER)
                row.add_suffix(tag)
            apply_btn = Gtk.Button(label="Apply")
            apply_btn.add_css_class("pill")
            apply_btn.update_property([Gtk.AccessibleProperty.LABEL], [f"Apply {title} scene"])
            apply_btn.set_valign(Gtk.Align.CENTER)
            apply_btn.connect("clicked", self._on_apply, key)
            row.add_suffix(apply_btn)
            menu = Gtk.MenuButton(icon_name="view-more-symbolic", valign=Gtk.Align.CENTER)
            menu.add_css_class("flat")
            menu.set_tooltip_text(f"Manage {title} scene")
            menu.update_property([Gtk.AccessibleProperty.LABEL], [f"Manage {title} scene"])
            pop = Gtk.Popover()
            box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
            for label, handler in (
                ("Update from current settings", self._on_update),
                ("Rename…", self._on_rename),
                ("Reset to default" if scene.get("builtin") else "Delete", self._on_delete),
            ):
                b = Gtk.Button(label=label)
                b.add_css_class("flat")
                b.connect("clicked", lambda _b, h=handler, k=key, p=pop: (p.popdown(), h(k)))
                box.append(b)
            pop.set_child(box)
            menu.set_popover(pop)
            row.add_suffix(menu)
            self.group.add(row)
            self._rows.append(row)
        self._refresh_combos()

    def _on_apply(self, _btn, key: str) -> None:
        problems = scenes.apply_scene(key)
        title = scenes.load_scenes()[key].get("title", key)
        self.toast(f"{title} applied" + (f" ({problems[0]})" if problems else ""))
        self.on_changed()

    def _on_update(self, key: str) -> None:
        old = scenes.load_scenes()[key]
        new = scenes.scene_from_current(old.get("title", key), old.get("icon", "l51-star-symbolic"))
        new["subtitle"] = old.get("subtitle", new["subtitle"])
        if old.get("creative_mode"):
            new["creative_mode"] = True
        scenes.save_scene(key, new)
        self.toast(f"{new['title']} updated from your current settings")
        self.on_changed()

    def _on_delete(self, key: str) -> None:
        was_builtin = scenes.load_scenes()[key].get("builtin")
        scenes.delete_scene(key)
        self.toast("Scene reset to default" if was_builtin else "Scene deleted")
        self.on_changed()

    def _ask_name(self, heading: str, initial: str, done: Callable[[str], None]) -> None:
        dlg = Adw.AlertDialog(heading=heading)
        entry = Gtk.Entry(text=initial, activates_default=True)
        dlg.set_extra_child(entry)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("ok", "Save")
        dlg.set_response_appearance("ok", Adw.ResponseAppearance.SUGGESTED)
        dlg.set_default_response("ok")

        def response(_d, resp: str) -> None:
            text = entry.get_text().strip()
            if resp == "ok" and text:
                done(text)

        dlg.connect("response", response)
        dlg.present(self.get_root())

    def _on_save_current(self, *_a) -> None:
        def done(title: str) -> None:
            scenes.save_scene(scenes.unique_key(title), scenes.scene_from_current(title))
            self.toast(f"Saved scene “{title}”")
            self.on_changed()

        self._ask_name("Name this scene", "My scene", done)

    def _on_rename(self, key: str) -> None:
        scene = scenes.load_scenes()[key]

        def done(title: str) -> None:
            scene["title"] = title
            scenes.save_scene(key, scene)
            self.on_changed()

        self._ask_name("Rename scene", scene.get("title", key), done)

    # --------------------------------------------------------------- automation
    def _build_automation(self) -> None:
        cfg = control.load_config()
        group = Adw.PreferencesGroup(title="Automation")

        self.auto_game = Adw.SwitchRow(
            title="Switch scene when a game starts",
            subtitle="Detects Steam, Lutris and Gamescope games. Your settings come back when the game closes.",
        )
        self.auto_game.set_active(cfg.get("auto_game", True))
        self.auto_game.connect("notify::active", lambda r, _p: self._save(auto_game=r.get_active()))
        group.add(self.auto_game)

        self.game_scene = Adw.ComboRow(title="Game scene")
        self.game_scene.connect("notify::selected", self._on_combo, "game_scene")
        group.add(self.game_scene)

        q = cfg.get("quiet_hours") or {}
        self.quiet = Adw.SwitchRow(title="Quiet hours", subtitle="Switch to a calm scene on a schedule")
        self.quiet.set_active(bool(q.get("enabled")))
        self.quiet.connect("notify::active", lambda *_a: self._save_quiet())
        group.add(self.quiet)
        self.q_start = Adw.EntryRow(title="From (HH:MM)")
        self.q_start.set_text(q.get("start", "23:00"))
        self.q_end = Adw.EntryRow(title="Until (HH:MM)")
        self.q_end.set_text(q.get("end", "07:00"))
        for e in (self.q_start, self.q_end):
            e.connect("changed", lambda *_a: self._save_quiet())
            group.add(e)
        self.quiet_scene = Adw.ComboRow(title="Quiet scene")
        self.quiet_scene.connect("notify::selected", self._on_combo, "quiet_scene")
        group.add(self.quiet_scene)
        self.append(group)

    def _refresh_combos(self) -> None:
        cfg = control.load_config()
        keys = list(scenes.load_scenes())
        titles = [scenes.load_scenes()[k].get("title", k) for k in keys]
        self._keys = keys
        self._loading = True
        for combo, current in (
            (self.game_scene, cfg.get("game_scene", "gaming")),
            (self.quiet_scene, (cfg.get("quiet_hours") or {}).get("scene", "night")),
        ):
            combo.set_model(Gtk.StringList.new(titles))
            combo.set_selected(keys.index(current) if current in keys else 0)
        self._loading = False

    def _on_combo(self, combo: Adw.ComboRow, _p, what: str) -> None:
        if self._loading or not getattr(self, "_keys", None):
            return
        key = self._keys[combo.get_selected()]
        if what == "game_scene":
            self._save(game_scene=key)
        else:
            self._save_quiet()

    def _save(self, **updates) -> None:
        control.save_config(**updates)

    def _save_quiet(self) -> None:
        if self._loading:
            return
        start, end = self.q_start.get_text().strip(), self.q_end.get_text().strip()
        for entry, text in ((self.q_start, start), (self.q_end, end)):
            (entry.remove_css_class if TIME_RE.match(text) else entry.add_css_class)("error")
        if not (TIME_RE.match(start) and TIME_RE.match(end)):
            return
        keys = getattr(self, "_keys", ["night"])
        scene = keys[self.quiet_scene.get_selected()] if self.quiet_scene.get_model() else "night"
        control.save_config(quiet_hours={
            "enabled": self.quiet.get_active(), "start": start, "end": end, "scene": scene})

    # ---------------------------------------------------------------- overlay
    def _build_overlay(self) -> None:
        group = Adw.PreferencesGroup(
            title="In-game overlay",
            description="Adds FPS, frame times, CPU and GPU temperature and power to games through MangoHud.",
        )
        row = Adw.ActionRow(title="MangoHud preset", subtitle=MANGOHUD_CONF.replace(os.path.expanduser("~"), "~"))
        make = Gtk.Button(label="Create preset")
        make.add_css_class("pill")
        make.set_valign(Gtk.Align.CENTER)
        make.connect("clicked", self._on_make_preset)
        row.add_suffix(make)
        group.add(row)
        row2 = Adw.ActionRow(title="Steam launch option", subtitle=LAUNCH_OPTION)
        row2.set_subtitle_selectable(True)
        copy = Gtk.Button(icon_name="edit-copy-symbolic", valign=Gtk.Align.CENTER)
        copy.add_css_class("flat")
        copy.set_tooltip_text("Copy")
        copy.connect("clicked", self._on_copy)
        row2.add_suffix(copy)
        group.add(row2)
        self.append(group)

    def _on_make_preset(self, *_a) -> None:
        os.makedirs(os.path.dirname(MANGOHUD_CONF), exist_ok=True)
        with open(MANGOHUD_CONF, "w") as f:
            f.write(MANGOHUD_TEXT)
        from shutil import which

        self.toast("Preset written" + ("" if which("mangohud") else ". MangoHud is not installed yet (dnf install mangohud)"))

    def _on_copy(self, *_a) -> None:
        Gdk.Display.get_default().get_clipboard().set(LAUNCH_OPTION)
        self.toast("Launch option copied")
