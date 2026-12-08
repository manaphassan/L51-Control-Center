"""L51 Control Center main window (GTK4 + libadwaita)."""

from __future__ import annotations

import colorsys
import os
import sys
import time
from collections import deque

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gio, GLib, Gtk, Pango  # noqa: E402

from .. import __version__, control, hotkeys, scenes  # noqa: E402
from ..actions import all_actions, game_mode_on, game_mode_toggle  # noqa: E402
from ..telemetry import Sampler, read_session  # noqa: E402
from ..effects import EFFECTS, MUSIC_EFFECTS, REACTIVE_EFFECTS  # noqa: E402
from ..keypos import read_ripples  # noqa: E402
from ..hw import COLORS, FAN_MIN_PERCENT, Fans, HardwareError, Keyboard, cpu_package_temp  # noqa: E402
from ..power import (  # noqa: E402
    EPP_CHOICES,
    EPP_LABELS,
    PL1_MIN_W,
    PL2_MIN_W,
    PROFILES,
    CpuLoad,
    Power,
    cpu_freq_mhz,
)
from .curve_editor import CurveEditor  # noqa: E402
from .ai_page import AiPage  # noqa: E402
from .git_page import GitPage  # noqa: E402
from .health_page import HealthPage  # noqa: E402
from .huion_page import HuionPage  # noqa: E402
from .onboarding import present_onboarding  # noqa: E402
from .scenes_page import ScenesPage  # noqa: E402
from .thumbnails import EffectTile, ThumbnailClock, set_reduce_motion  # noqa: E402
from .widgets import ACCENT, Gauge, KeyboardPreview, Sparkline, Swatch, heat_color  # noqa: E402
from .helpers import _label  # noqa: E402
from .. import curves  # noqa: E402

APP_ID = "io.github.manaphassan.L51ControlCenter"
HERE = os.path.dirname(os.path.abspath(__file__))
HISTORY = 120   # samples (about 2 minutes at 1 Hz)
LED_THROTTLE_MS = 50
FAN_DEBOUNCE_MS = 300
POWER_DEBOUNCE_MS = 350

# effects whose colour comes from the animation itself, not from the colour sliders
SELF_COLORED = ("rainbow", "rainbow-breathing", "random", "music", "reactive")
FAN_PRESETS = [30, 50, 70, 100]

PAGES = [
    ("dashboard", "Dashboard", "l51-dashboard-symbolic"),
    ("scenes", "Scenes", "l51-scenes-symbolic"),
    ("keyboard", "Keyboard", "l51-keyboard-symbolic"),
    ("fans", "Fans", "l51-fan-symbolic"),
    ("power", "Power", "l51-bolt-symbolic"),
    ("hotkeys", "Hotkeys", "l51-keys-symbolic"),
    ("huion", "Huion", "l51-pad-symbolic"),
    ("ai", "AI", "applications-science-symbolic"),
    ("git", "Git", "accessories-text-editor-symbolic"),
    ("health", "Health", "l51-health-symbolic"),
]

# keys that always get a row, even before they are customised
KNOWN_BINDINGS = [
    "fn+alt+KEY_SPACE",
    "fn+KEY_GRAVE",
    "fn+KEY_B",
    "fn+KEY_G",
    *[f"fn+KEY_{i}" for i in range(1, 5)],
    *[f"fn+KEY_F{i}" for i in range(1, 13)],
    "KEY_KBDILLUMTOGGLE",
    "KEY_KBDILLUMUP",
    "KEY_KBDILLUMDOWN",
    "KEY_LIGHTS_TOGGLE",
    "KEY_F21",
    "KEY_RFKILL",
]


# --------------------------------------------------------------------------- #
# Small builders
# --------------------------------------------------------------------------- #


def _card(title: str, icon: str | None = None) -> tuple[Gtk.Box, Gtk.Box]:
    """A rounded card with a small uppercase heading. Returns (card, body)."""
    card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
    card.add_css_class("card")
    card.add_css_class("stat-card")
    card.set_hexpand(True)
    # Allow the card to shrink narrow so FlowBox can fit 3 per row
    card.set_size_request(120, -1)
    head = Gtk.Box(spacing=8)
    if icon:
        img = Gtk.Image.new_from_icon_name(icon)
        img.set_opacity(0.6)
        head.append(img)
    head.append(_label(title.upper(), "card-title"))
    card.append(head)
    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
    card.append(body)
    return card, body


def _big_value(unit: str) -> tuple[Gtk.Box, Gtk.Label]:
    row = Gtk.Box(spacing=2)
    row.set_valign(Gtk.Align.END)
    number = _label("-", "big-number")
    row.append(number)
    row.append(_label(unit, "big-unit"))
    return row, number


def _scale(lo: float, hi: float, step: float = 1, css: str | None = None, width: int = 260) -> Gtk.Scale:
    s = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, lo, hi, step)
    s.set_draw_value(False)
    s.set_size_request(width, -1)
    s.set_valign(Gtk.Align.CENTER)
    if css:
        s.add_css_class(css)
    return s


def _page(content: Gtk.Widget, max_width: int = 1400) -> Gtk.ScrolledWindow:
    clamp = Adw.Clamp(maximum_size=max_width, tightening_threshold=max(500, max_width - 400))
    clamp.set_margin_top(14)
    clamp.set_margin_bottom(20)
    clamp.set_margin_start(20)
    clamp.set_margin_end(20)
    clamp.set_child(content)
    sw = Gtk.ScrolledWindow()
    sw.set_child(clamp)
    sw.set_policy(Gtk.PolicyType.NEVER, Gtk.PolicyType.AUTOMATIC)
    return sw


class MainWindow(Adw.ApplicationWindow):
    def __init__(self, app: Adw.Application) -> None:
        super().__init__(application=app, title="L51 Control Center")
        self.set_default_size(1020, 720)
        self.set_size_request(360, 400)

        self.kbd = Keyboard.detect()
        self.fans = Fans()
        self.fans_ok = self.fans.available()
        self.power = Power()
        self.power_ok = self.power.available()
        self.cpuload = CpuLoad()
        self.sampler = Sampler()

        self._syncing = False
        self._touched = 0.0
        self._led_pending: dict = {}
        self._led_flush = 0
        self._git_activity_counter = 0
        self._git_activity: list[int] = []
        self._fan_flush = 0
        self._power_flush = 0
        self.temp_hist: deque[float] = deque(maxlen=HISTORY)
        self.fan_hist: deque[float] = deque(maxlen=HISTORY)
        self.load_hist: deque[float] = deque(maxlen=HISTORY)
        self.ram_hist: deque[float] = deque(maxlen=HISTORY)
        self.gpu_hist: deque[float] = deque(maxlen=HISTORY)
        self.power_hist: deque[float] = deque(maxlen=HISTORY)

        self.toasts = Adw.ToastOverlay()
        self.set_content(self.toasts)

        self.stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.stack.add_named(_page(self._build_dashboard()), "dashboard")
        self.scenes_page = ScenesPage(self.toast, self.on_scenes_changed)
        self.stack.add_named(_page(self.scenes_page), "scenes")
        self.stack.add_named(_page(self._build_keyboard()), "keyboard")
        self.stack.add_named(_page(self._build_fans()), "fans")
        self.stack.add_named(_page(self._build_power()), "power")
        self.stack.add_named(_page(self._build_hotkeys()), "hotkeys")
        self.stack.add_named(_page(HuionPage(self.toast)), "huion")
        self.stack.add_named(_page(AiPage(self.toast)), "ai")
        self.git_page = GitPage(self.toast, self._set_subtitle)
        self.stack.add_named(_page(self.git_page, max_width=1800), "git")
        self.stack.add_named(_page(HealthPage(self.toast)), "health")

        self._build_shell()
        self.sync_from_state(force=True)
        self._tick()
        GLib.timeout_add(1000, self._tick)
        GLib.timeout_add(50, self._tick_preview)
        GLib.idle_add(self._maybe_onboard)
        GLib.timeout_add_seconds(3, lambda: (self._refresh_git_activity(), False)[-1])

    def _maybe_onboard(self) -> bool:
        if not control.load_config().get("onboarded"):
            present_onboarding(self, lambda: control.save_config(onboarded=True))
        return False

    def on_scenes_changed(self) -> None:
        """Scenes were added / edited / applied: refresh everything that lists them."""
        self._fill_scene_tiles()
        self.scenes_page.refresh()
        self._refresh_hotkey_actions()
        self.sync_from_state(force=True)

    # ------------------------------------------------------------------ shell
    def _build_shell(self) -> None:
        split = Adw.NavigationSplitView()
        split.set_min_sidebar_width(210)
        split.set_max_sidebar_width(250)
        self.split = split

        # sidebar
        side_head = Adw.HeaderBar()
        side_head.set_title_widget(Adw.WindowTitle(title="L51", subtitle="Level51"))
        side_head.set_show_end_title_buttons(False)
        side_menu = Gtk.MenuButton(icon_name="open-menu-symbolic")
        pop = Gtk.Popover()
        pbox = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        pbox.set_margin_top(6)
        pbox.set_margin_bottom(6)
        pbox.set_margin_start(6)
        pbox.set_margin_end(6)
        cfg = control.load_config()
        self.pref_motion = Gtk.CheckButton(label="Reduce motion")
        self.pref_motion.set_active(bool(cfg.get("ui_reduce_motion")))
        self.pref_motion.connect("toggled", self._on_pref_motion)
        self.pref_accent = Gtk.CheckButton(label="Use system accent colour")
        self.pref_accent.set_active(bool(cfg.get("ui_system_accent")))
        self.pref_accent.connect("toggled", self._on_pref_accent)
        tour_btn = Gtk.Button(label="Replay welcome tour")
        tour_btn.add_css_class("flat")
        tour_btn.connect("clicked", lambda *_: (pop.popdown(), present_onboarding(self, lambda: control.save_config(onboarded=True))))
        about_btn = Gtk.Button(label="About")
        about_btn.add_css_class("flat")
        about_btn.connect("clicked", self._show_about)
        for w in (self.pref_motion, self.pref_accent, Gtk.Separator(), tour_btn, about_btn):
            pbox.append(w)
        pop.set_child(pbox)
        side_menu.set_popover(pop)
        side_head.pack_end(side_menu)

        self.nav = Gtk.ListBox()
        self.nav.add_css_class("navigation-sidebar")
        self.nav.add_css_class("sidebar-list")
        self.nav.set_selection_mode(Gtk.SelectionMode.SINGLE)
        self._page_rows: dict[str, Gtk.ListBoxRow] = {}
        _sidebar_sections = {1: "HARDWARE", 5: "INPUT", 7: "TOOLS"}
        for idx, (name, title, icon) in enumerate(PAGES):
            section = _sidebar_sections.get(idx)
            if section:
                hdr = Gtk.ListBoxRow(selectable=False, activatable=False)
                hdr.page_name = None
                lbl = Gtk.Label(label=section, xalign=0)
                lbl.add_css_class("metro-section")
                lbl.set_margin_top(14)
                lbl.set_margin_bottom(2)
                lbl.set_margin_start(16)
                hdr.set_child(lbl)
                self.nav.append(hdr)
            row = Gtk.ListBoxRow()
            row.page_name = name
            box = Gtk.Box(spacing=12)
            box.set_margin_top(4)
            box.set_margin_bottom(4)
            box.set_margin_start(6)
            box.append(Gtk.Image.new_from_icon_name(icon))
            box.append(Gtk.Label(label=title, xalign=0))
            row.set_child(box)
            self.nav.append(row)
            self._page_rows[name] = row
        self.nav.connect("row-selected", self._on_nav)

        side_view = Adw.ToolbarView()
        side_view.add_top_bar(side_head)
        side_view.set_content(self.nav)
        split.set_sidebar(Adw.NavigationPage.new(side_view, "L51"))

        # content
        self.content_head = Adw.HeaderBar()
        self.content_title = Adw.WindowTitle(title="Dashboard", subtitle="")
        self.content_head.set_title_widget(self.content_title)
        content_view = Adw.ToolbarView()
        content_view.add_top_bar(self.content_head)
        content_view.set_content(self.stack)
        self.content_page = Adw.NavigationPage.new(content_view, "Dashboard")
        split.set_content(self.content_page)

        bp = Adw.Breakpoint.new(Adw.BreakpointCondition.parse("max-width: 760sp"))
        bp.add_setter(split, "collapsed", True)
        self.add_breakpoint(bp)

        self.toasts.set_child(split)
        self.nav.select_row(self._page_rows["dashboard"])

    def _on_nav(self, _box, row) -> None:
        if row is None:
            return
        name = getattr(row, "page_name", None)
        if not name:
            return
        title = next(t for n, t, _i in PAGES if n == name)
        self.stack.set_visible_child_name(name)
        self.content_page.set_title(title)
        self.content_title.set_title(title)
        self.content_title.set_subtitle("")  # clear breadcrumb on page switch
        self.split.set_show_content(True)
        self._update_thumb_clock()

    def go_to(self, name: str) -> None:
        row = self._page_rows.get(name)
        if row:
            self.nav.select_row(row)

    def toast(self, text: str) -> None:
        self.toasts.add_toast(Adw.Toast.new(text))

    def _set_subtitle(self, subtitle: str) -> None:
        """Called by child pages to show breadcrumb context in the header."""
        self.content_title.set_subtitle(subtitle)

    def _show_about(self, *_a) -> None:
        about = Adw.AboutDialog(
            application_name="L51 Control Center",
            application_icon="l51cc",
            developer_name="manaphassan",
            version=__version__,
            website="https://github.com/manaphassan/L51-Control-Center",
            comments="Keyboard lighting, fans and CPU power for the Level51 NH50_70RH.",
        )
        about.present(self)

    def _touch(self) -> None:
        self._touched = time.monotonic()

    def _on_pref_motion(self, btn) -> None:
        on = btn.get_active()
        control.save_config(ui_reduce_motion=on)
        apply_motion_preference(on)

    def _on_pref_accent(self, btn) -> None:
        on = btn.get_active()
        control.save_config(ui_system_accent=on)
        apply_brand(not on)

    # -------------------------------------------------------------- dashboard
    def _build_dashboard(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)

        # --- status line + quick actions (wraps on narrow windows)
        top = Gtk.Box(spacing=12)
        top.set_valign(Gtk.Align.CENTER)
        self.d_status_chip = _label("Running free", "status-chip")
        self.d_status_chip.set_valign(Gtk.Align.CENTER)
        top.append(self.d_status_chip)
        self.d_status_sub = _label("", ["sub", "numeric"])
        self.d_status_sub.set_valign(Gtk.Align.CENTER)
        self.d_status_sub.set_hexpand(True)
        top.append(self.d_status_sub)

        gm = Gtk.Box(spacing=8)
        gm.set_valign(Gtk.Align.CENTER)
        gm.append(_label("Game mode", "sub"))
        self.game_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.game_switch.set_tooltip_text("Turns the Windows key off so it cannot pull you out of a game")
        self.game_switch.connect("state-set", self._on_game_mode)
        gm.append(self.game_switch)
        top.append(gm)

        self.boost_btn = Gtk.ToggleButton()
        self.boost_btn.add_css_class("boost-btn")
        bbox = Gtk.Box(spacing=8)
        bbox.append(Gtk.Image.new_from_icon_name("l51-speed-symbolic"))
        bbox.append(Gtk.Label(label="Boost"))
        self.boost_btn.set_child(bbox)
        self.boost_btn.set_tooltip_text("Performance power and fans at maximum. Press again to undo. (Fn + B)")
        self.boost_btn.connect("toggled", self._on_boost)
        top.append(self.boost_btn)
        root.append(top)

        # --- scenes
        self.d_scene_flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True)
        self.d_scene_flow.set_min_children_per_line(2)
        self.d_scene_flow.set_max_children_per_line(4)
        self.d_scene_flow.set_row_spacing(12)
        self.d_scene_flow.set_column_spacing(12)
        root.append(self.d_scene_flow)
        self._fill_scene_tiles()

        grid = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            min_children_per_line=2,
            max_children_per_line=3,
            row_spacing=12,
            column_spacing=12,
        )
        root.append(grid)


        # CPU temperature
        card, body = _card("CPU temperature", "l51-cpu-symbolic")
        card.add_css_class("metro-temp")
        row, self.d_temp = _big_value("°C")
        body.append(row)
        self.d_temp_sub = _label("", "sub")
        self.d_temp_sub.set_ellipsize(Pango.EllipsizeMode.END)
        body.append(self.d_temp_sub)
        self.d_temp_spark = Sparkline(lo=30, hi=100, thresholds=[
            (60, Sparkline.CLR_GOOD, "good"),
            (80, Sparkline.CLR_WARN, "warm"),
            (90, Sparkline.CLR_BAD, "hot"),
        ])
        body.append(self.d_temp_spark)
        grid.append(card)

        # Fans
        card, body = _card("Fans", "l51-fan-symbolic")
        card.add_css_class("metro-fan")
        row, self.d_fan = _big_value("%")
        body.append(row)
        self.d_fan_sub = _label("", "sub")
        self.d_fan_sub.set_ellipsize(Pango.EllipsizeMode.END)
        body.append(self.d_fan_sub)
        self.d_fan_spark = Sparkline(lo=0, hi=100, thresholds=[
            (50, Sparkline.CLR_GOOD, "quiet"),
            (80, Sparkline.CLR_WARN, "loud"),
            (95, Sparkline.CLR_BAD, "max"),
        ])
        body.append(self.d_fan_spark)
        grid.append(card)

        # CPU load
        card, body = _card("CPU load", "l51-wave-symbolic")
        card.add_css_class("metro-load")
        row, self.d_load = _big_value("%")
        body.append(row)
        self.d_load_sub = _label("", "sub")
        self.d_load_sub.set_ellipsize(Pango.EllipsizeMode.END)
        body.append(self.d_load_sub)
        self.d_load_spark = Sparkline(lo=0, hi=100, thresholds=[
            (50, Sparkline.CLR_GOOD, "normal"),
            (85, Sparkline.CLR_WARN, "heavy"),
            (95, Sparkline.CLR_BAD, "max"),
        ])
        body.append(self.d_load_spark)
        grid.append(card)

        # RAM
        card, body = _card("Memory", "l51-cpu-symbolic")
        card.add_css_class("metro-session")
        row, self.d_ram = _big_value("GB")
        body.append(row)
        self.d_ram_sub = _label("", "sub")
        self.d_ram_sub.set_ellipsize(Pango.EllipsizeMode.END)
        body.append(self.d_ram_sub)
        self.d_ram_spark = Sparkline(lo=0, hi=16, thresholds=[
            (10, Sparkline.CLR_WARN, "high"),
            (14, Sparkline.CLR_BAD, "full"),
        ])
        body.append(self.d_ram_spark)
        grid.append(card)

        # GPU memory
        card, body = _card("GPU", "l51-cpu-symbolic")
        card.add_css_class("metro-load")
        row, self.d_gpu = _big_value("%")
        body.append(row)
        self.d_gpu_sub = _label("", "sub")
        self.d_gpu_sub.set_ellipsize(Pango.EllipsizeMode.END)
        body.append(self.d_gpu_sub)
        self.d_gpu_spark = Sparkline(lo=0, hi=100, thresholds=[
            (50, Sparkline.CLR_GOOD, "normal"),
            (85, Sparkline.CLR_WARN, "heavy"),
            (95, Sparkline.CLR_BAD, "max"),
        ])
        body.append(self.d_gpu_spark)
        grid.append(card)

        # Battery / Power
        card, body = _card("Power", "l51-bolt-symbolic")
        card.add_css_class("metro-power")
        row, self.d_bat = _big_value("")
        body.append(row)
        self.d_bat_sub = _label("", "sub")
        self.d_bat_sub.set_ellipsize(Pango.EllipsizeMode.END)
        body.append(self.d_bat_sub)
        self.d_power_spark = Sparkline(lo=0, hi=60, thresholds=[
            (25, Sparkline.CLR_GOOD, "normal"),
            (45, Sparkline.CLR_WARN, "high"),
            (55, Sparkline.CLR_BAD, "peak"),
        ])
        body.append(self.d_power_spark)
        grid.append(card)

        # Keyboard
        card, body = _card("Keyboard lighting", "l51-keyboard-symbolic")
        card.add_css_class("metro-kbd")
        self.d_preview = KeyboardPreview(self._led_source, height=130, ripples=read_ripples)
        body.append(self.d_preview)
        foot = Gtk.Box(spacing=10)
        self.d_kbd_sub = _label("", "sub")
        self.d_kbd_sub.set_hexpand(True)
        foot.append(self.d_kbd_sub)
        self.d_kbd_switch = Gtk.Switch(valign=Gtk.Align.CENTER)
        self.d_kbd_switch.connect("state-set", self._on_dash_kbd_switch)
        foot.append(self.d_kbd_switch)
        body.append(foot)
        edit = Gtk.Button(label="Customise…")
        edit.add_css_class("pill")
        edit.connect("clicked", lambda *_: self.go_to("keyboard"))
        edit.set_halign(Gtk.Align.START)
        body.append(edit)
        grid.append(card)

        # Power
        card, body = _card("CPU power", "l51-bolt-symbolic")
        card.add_css_class("metro-power")
        self.d_power_title = _label("-", "hero-title")
        body.append(self.d_power_title)
        self.d_power_sub = _label("", "sub", wrap=True)
        body.append(self.d_power_sub)
        chips = Gtk.Box(spacing=6, orientation=Gtk.Orientation.VERTICAL)
        chips.set_margin_top(6)
        self.d_profile_btns: dict[str, Gtk.ToggleButton] = {}
        first = None
        for key, (title, _sub, _s) in PROFILES.items():
            b = Gtk.ToggleButton(label=title)
            b.add_css_class("chip")
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_profile_btn, key)
            chips.append(b)
            self.d_profile_btns[key] = b
        body.append(chips)
        grid.append(card)

        # Session summary (recorded by the tray)
        card, body = _card("This session", "l51-health-symbolic")
        card.add_css_class("metro-session")
        stats = Gtk.FlowBox(
            selection_mode=Gtk.SelectionMode.NONE,
            homogeneous=True,
            min_children_per_line=2,
            max_children_per_line=5,
            row_spacing=6,
            column_spacing=16,
        )
        self.d_session: dict[str, Gtk.Label] = {}
        for key, title in (
            ("temp_peak", "Peak temperature"), ("fan_avg", "Average fan"),
            ("throttle_events", "Throttle events"), ("limited_minutes", "Power-limited"), ("minutes", "Recorded"),
        ):
            cell = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=0)
            val = _label("-", ["hero-title", "numeric"])
            cell.append(val)
            cell.append(_label(title, "sub"))
            stats.append(cell)
            self.d_session[key] = val
        body.append(stats)
        self.d_session_note = _label("", "sub", wrap=True)
        body.append(self.d_session_note)

        # Git activity sparkline (commits per day, last 30 days)
        self.d_git_activity_lbl = _label("", "sub")
        self.d_git_activity_lbl.set_ellipsize(Pango.EllipsizeMode.END)
        self.d_git_activity_lbl.set_margin_top(8)
        body.append(self.d_git_activity_lbl)
        self.d_git_spark = Sparkline(lo=0, hi=10, thresholds=[
            (3, Sparkline.CLR_GOOD, "active"),
        ])
        body.append(self.d_git_spark)

        grid.append(card)
        return root

    # --- scenes on the dashboard
    def _fill_scene_tiles(self) -> None:
        flow = self.d_scene_flow
        child = flow.get_first_child()
        while child is not None:
            nxt = child.get_next_sibling()
            flow.remove(child)
            child = nxt
        self.d_scene_btns: dict[str, Gtk.ToggleButton] = {}
        first = None
        for key, scene in scenes.load_scenes().items():
            btn = Gtk.ToggleButton()
            btn.add_css_class("scene-tile")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            inner.set_halign(Gtk.Align.START)
            head = Gtk.Box(spacing=8)
            head.append(Gtk.Image.new_from_icon_name(scene.get("icon", "l51-star-symbolic")))
            head.append(_label(scene.get("title", key), "scene-title"))
            inner.append(head)
            inner.append(_label(scene.get("subtitle", ""), "sub", wrap=True))
            btn.set_child(inner)
            if first is None:
                first = btn
            else:
                btn.set_group(first)
            btn.connect("clicked", self._on_scene_clicked, key)
            flow.append(btn)
            self.d_scene_btns[key] = btn
        self.d_scene_none = Gtk.ToggleButton()
        if first is not None:
            self.d_scene_none.set_group(first)

    def _on_scene_clicked(self, _btn, key: str) -> None:
        self._touch()
        problems = scenes.apply_scene(key)
        title = scenes.load_scenes().get(key, {}).get("title", key)
        self.toast(f"{title} on" + (f" ({problems[0]})" if problems else ""))
        self.sync_from_state(force=True)
        self.scenes_page.refresh()

    def _on_boost(self, btn: Gtk.ToggleButton) -> None:
        if self._syncing:
            return
        self._touch()
        if btn.get_active() != scenes.boost_active():
            on, problems = scenes.boost_toggle()
            self.toast("Boost on" + (f" ({problems[0]})" if problems else "") if on else "Boost off: settings restored")
        self.sync_from_state(force=True)

    def _on_game_mode(self, _sw, state: bool) -> bool:
        if self._syncing:
            return False
        if state != game_mode_on():
            game_mode_toggle()
            if state and not hotkeys.service_running():
                hotkeys.ensure_service()
            self.toast("Game mode on: Windows key disabled" if state else "Game mode off")
        return False

    def _refresh_git_activity(self) -> None:
        """Scan all tracked git projects for commit activity (runs in a thread)."""
        import threading

        def scan():
            from .git_page import _discover_projects, _check_project
            projects = [_check_project(p) for p in _discover_projects()]
            combined = [0] * 30
            for p in projects:
                for i, c in enumerate(p.get("commit_activity", [])):
                    if i < 30:
                        combined[i] += c
            GLib.idle_add(self._apply_git_activity, combined)

        threading.Thread(target=scan, daemon=True).start()

    def _apply_git_activity(self, activity: list[int]) -> bool:
        """Update dashboard git widgets from the main thread."""
        self._git_activity = activity
        total = sum(activity)
        if hasattr(self, "d_git_spark"):
            self.d_git_spark.hi = max(max(activity) + 1, 5) if activity else 10
            self.d_git_spark.set_data(activity, ACCENT)
        if hasattr(self, "d_git_activity_lbl"):
            self.d_git_activity_lbl.set_text(
                f"{total} commits across all projects (last 30 days)"
                if total else "No recent commits"
            )
        return False

    def _led_source(self) -> tuple[tuple[int, int, int], float]:
        if not self.kbd.available:
            return (120, 120, 120), 0.0
        try:
            rgb = self.kbd.get_color() or (255, 255, 255)
            level = self.kbd.get_brightness() / max(1, self.kbd.max_brightness)
        except (OSError, ValueError):
            rgb, level = (120, 120, 120), 0.0
        return rgb, level

    def _on_dash_kbd_switch(self, _sw, state: bool) -> bool:
        if self._syncing:
            return False
        self._touch()
        try:
            if state:
                st = control.kbd_state(self.kbd)
                control.kbd_apply(self.kbd, brightness=st["brightness"] or self.kbd.max_brightness)
            else:
                control.kbd_apply(self.kbd, brightness=0, persist=False)
        except HardwareError as exc:
            self.toast(str(exc))
        return False

    # --------------------------------------------------------------- keyboard
    def _build_keyboard(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        if not self.kbd.available:
            status = Adw.StatusPage(
                icon_name="l51-keyboard-symbolic",
                title="Keyboard backlight not found",
                description="Load the drivers with install-drivers.sh, then reopen this window.",
            )
            root.append(status)
            return root

        card, body = _card("Live preview", "l51-keyboard-symbolic")
        self.k_preview = KeyboardPreview(self._led_source, height=190, ripples=read_ripples)
        body.append(self.k_preview)
        root.append(card)

        light = Adw.PreferencesGroup(title="Light")
        self.k_bright = _scale(0, self.kbd.max_brightness, 1, "val")
        self.k_bright_lbl = _label("", "dim-label")
        self.k_bright_lbl.set_width_chars(5)
        row = Adw.ActionRow(title="Brightness")
        row.add_prefix(Gtk.Image.new_from_icon_name("l51-sun-symbolic"))
        row.add_suffix(self.k_bright)
        row.add_suffix(self.k_bright_lbl)
        self.k_bright.connect("value-changed", self._on_bright)
        light.add(row)

        self.k_hue = self.k_sat = None
        self.k_color_rows: list[Adw.ActionRow] = []
        if self.kbd.supports_color:
            self.k_hue = _scale(0, 360, 1, "hue")
            self.k_hue_lbl = _label("", "dim-label")
            self.k_hue_lbl.set_width_chars(5)
            hue_row = Adw.ActionRow(title="Colour")
            hue_row.add_suffix(self.k_hue)
            hue_row.add_suffix(self.k_hue_lbl)
            self.k_hue.connect("value-changed", self._on_color)
            light.add(hue_row)

            self.k_sat = _scale(0, 100, 1, "sat")
            self.k_sat_lbl = _label("", "dim-label")
            self.k_sat_lbl.set_width_chars(5)
            sat_row = Adw.ActionRow(title="Saturation")
            sat_row.add_suffix(self.k_sat)
            sat_row.add_suffix(self.k_sat_lbl)
            self.k_sat.connect("value-changed", self._on_color)
            light.add(sat_row)

            sw_row = Adw.ActionRow(title="Presets")
            sw_box = Gtk.Box(spacing=2)
            for name, rgb in COLORS.items():
                b = Swatch(rgb)
                b.set_tooltip_text(name.capitalize())
                b.connect("clicked", self._on_swatch, rgb)
                sw_box.append(b)
            sw_scroll = Gtk.ScrolledWindow(vscrollbar_policy=Gtk.PolicyType.NEVER)
            sw_scroll.set_child(sw_box)
            sw_scroll.set_propagate_natural_width(True)
            sw_scroll.set_max_content_width(360)
            sw_row.add_suffix(sw_scroll)
            light.add(sw_row)
            self.k_color_rows = [hue_row, sat_row, sw_row]
            self._sat_css = Gtk.CssProvider()
            Gtk.StyleContext.add_provider_for_display(
                Gdk.Display.get_default(), self._sat_css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
            )
        self.k_light_group = light

        anim = Adw.PreferencesGroup(title="Animation")
        flow = Gtk.FlowBox(selection_mode=Gtk.SelectionMode.NONE, homogeneous=True)
        flow.set_min_children_per_line(2)
        flow.set_max_children_per_line(5)
        flow.set_row_spacing(10)
        flow.set_column_spacing(10)
        self.k_effect_btns: dict[str, EffectTile] = {}
        first = None
        for key, label in EFFECTS.items():
            tile = EffectTile(key, label)
            if first is None:
                first = tile
            else:
                tile.set_group(first)
            tile.connect("toggled", self._on_effect, key)
            flow.append(tile)
            self.k_effect_btns[key] = tile
        chips_row = Adw.PreferencesRow()
        chips_box = Gtk.Box(margin_top=12, margin_bottom=12, margin_start=12, margin_end=12)
        chips_box.set_hexpand(True)
        flow.set_hexpand(True)
        chips_box.append(flow)
        chips_row.set_child(chips_box)
        chips_row.set_activatable(False)
        anim.add(chips_row)

        self.k_speed = _scale(1, 100, 1)
        self.k_speed_lbl = _label("", "dim-label")
        self.k_speed_lbl.set_width_chars(4)
        self.k_speed_row = Adw.ActionRow(title="Speed")
        self.k_speed_row.add_suffix(self.k_speed)
        self.k_speed_row.add_suffix(self.k_speed_lbl)
        self.k_speed.connect("value-changed", self._on_speed)
        anim.add(self.k_speed_row)
        self.k_music_hint = _label(
            "Music effects listen to whatever is playing on your speakers. Key glow reads only where each key "
            "is on the keyboard, never which key it was. Nothing is recorded.",
            "sub",
            wrap=True,
        )
        self.k_music_hint.set_margin_top(8)
        self.k_music_hint.set_visible(False)
        anim.add(self.k_music_hint)
        self.k_anim_group = anim

        # Light / Animation tabs under the preview
        self.k_tabs = Adw.ToggleGroup()
        self.k_tabs.add(Adw.Toggle(label="Light", name="light"))
        self.k_tabs.add(Adw.Toggle(label="Animation", name="anim"))
        self.k_tabs.set_active_name("light")
        self.k_tabs.set_halign(Gtk.Align.CENTER)
        self.k_stack = Gtk.Stack(transition_type=Gtk.StackTransitionType.CROSSFADE)
        self.k_stack.add_named(self.k_light_group, "light")
        self.k_stack.add_named(self.k_anim_group, "anim")
        self.k_tabs.connect("notify::active-name", self._on_kbd_tab)
        root.append(self.k_tabs)
        root.append(self.k_stack)
        return root

    def _on_kbd_tab(self, group, _p) -> None:
        self.k_stack.set_visible_child_name(group.get_active_name() or "light")
        self._update_thumb_clock()

    def _update_thumb_clock(self) -> None:
        on_page = self.stack.get_visible_child_name() == "keyboard"
        on_tab = hasattr(self, "k_tabs") and self.k_tabs.get_active_name() == "anim"
        ThumbnailClock.set_running(bool(on_page and on_tab and self.get_visible()))

    def _tint_tiles(self, rgb) -> None:
        for tile in getattr(self, "k_effect_btns", {}).values():
            tile.set_color(tuple(rgb))

    def _queue_led(self, **changes) -> None:
        self._touch()
        self._led_pending.update(changes)
        if not self._led_flush:
            self._led_flush = GLib.timeout_add(LED_THROTTLE_MS, self._flush_led)

    def _flush_led(self) -> bool:
        self._led_flush = 0
        changes, self._led_pending = self._led_pending, {}
        try:
            control.kbd_apply(self.kbd, **changes)
        except HardwareError as exc:
            self.toast(str(exc))
        return False

    def _current_rgb(self) -> tuple[int, int, int]:
        r, g, b = colorsys.hsv_to_rgb(self.k_hue.get_value() / 360, self.k_sat.get_value() / 100, 1.0)
        return round(r * 255), round(g * 255), round(b * 255)

    def _on_bright(self, scale) -> None:
        self.k_bright_lbl.set_text(f"{round(scale.get_value() * 100 / max(1, self.kbd.max_brightness))}%")
        if not self._syncing:
            self._queue_led(brightness=int(scale.get_value()))

    def _on_color(self, _scale) -> None:
        self._update_color_labels()
        if not self._syncing:
            self._queue_led(color=self._current_rgb())

    def _update_color_labels(self) -> None:
        self._tint_tiles(self._current_rgb())
        self.k_hue_lbl.set_text(f"{round(self.k_hue.get_value())}°")
        self.k_sat_lbl.set_text(f"{round(self.k_sat.get_value())}%")
        pure = tuple(round(c * 255) for c in colorsys.hsv_to_rgb(self.k_hue.get_value() / 360, 1, 1))
        css = "scale.sat trough { background-image: linear-gradient(to right, #ffffff, #%02x%02x%02x); }" % pure
        self._sat_css.load_from_string(css)

    def _on_swatch(self, _btn, rgb) -> None:
        h, s, _v = colorsys.rgb_to_hsv(*(c / 255 for c in rgb))
        self._syncing = True
        self.k_hue.set_value(round(h * 360))
        self.k_sat.set_value(round(s * 100))
        self._syncing = False
        self._update_color_labels()
        # Picking a colour means "use this colour": leave self-coloured animations.
        if control.kbd_state(self.kbd)["effect"] in SELF_COLORED:
            self._select_effect("none")
            self._queue_led(color=rgb, effect="none")
        else:
            self._queue_led(color=rgb)

    def _on_effect(self, btn: Gtk.ToggleButton, key: str) -> None:
        if not btn.get_active():
            return
        self._apply_effect_ui(key)
        if not self._syncing:
            self._queue_led(effect=key)

    def _select_effect(self, key: str) -> None:
        was = self._syncing
        self._syncing = True
        self.k_effect_btns[key].set_active(True)
        self._syncing = was
        self._apply_effect_ui(key)

    def _apply_effect_ui(self, key: str) -> None:
        music = key in MUSIC_EFFECTS
        self.k_speed_row.set_title("Beat sensitivity" if music else "Fade speed" if key in REACTIVE_EFFECTS else "Speed")
        self.k_speed_row.set_sensitive(key != "none")
        self.k_music_hint.set_visible(music or key in REACTIVE_EFFECTS)
        for row in self.k_color_rows:
            row.set_sensitive(key not in SELF_COLORED)

    def _on_speed(self, scale) -> None:
        self.k_speed_lbl.set_text(f"{int(scale.get_value())}")
        if not self._syncing:
            self._queue_led(speed=int(scale.get_value()))

    # ------------------------------------------------------------------- fans
    def _build_fans(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        if not self.fans_ok:
            root.append(
                Adw.StatusPage(
                    icon_name="l51-fan-symbolic",
                    title="Fan control not available",
                    description="Load the drivers with install-drivers.sh, then reopen this window.",
                )
            )
            return root

        card, body = _card("Live status", "l51-fan-symbolic")
        gauges = Gtk.Box(spacing=14, homogeneous=True)
        self.f_gauges: list[Gauge] = []
        self.f_gauge_titles: list[Gtk.Label] = []
        for title in ("Fan 1", "Fan 2", "CPU"):
            col = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            g = Gauge(150)
            col.append(g)
            t = _label(title, "sub", xalign=0.5)
            col.append(t)
            gauges.append(col)
            self.f_gauges.append(g)
            self.f_gauge_titles.append(t)
        body.append(gauges)
        root.append(card)

        group = Adw.PreferencesGroup(title="Control")
        mode_row = Adw.ActionRow(title="Mode", subtitle="Auto: firmware · Manual: fixed speed · Curve: your temperature curve")
        self.f_mode = Adw.ToggleGroup()
        self.f_mode.add(Adw.Toggle(label="Auto", name="auto"))
        self.f_mode.add(Adw.Toggle(label="Manual", name="manual"))
        self.f_mode.add(Adw.Toggle(label="Curve", name="curve"))
        self.f_mode.set_valign(Gtk.Align.CENTER)
        self.f_mode.connect("notify::active-name", self._on_fan_mode)
        mode_row.add_suffix(self.f_mode)
        group.add(mode_row)

        self.f_speed = _scale(FAN_MIN_PERCENT, 100, 1)
        self.f_speed_lbl = _label("", "dim-label")
        self.f_speed_lbl.set_width_chars(5)
        speed_row = Adw.ActionRow(title="Manual speed")
        speed_row.add_suffix(self.f_speed)
        speed_row.add_suffix(self.f_speed_lbl)
        self.f_speed.connect("value-changed", self._on_fan_speed)
        self.f_speed_row = speed_row
        group.add(speed_row)

        preset_row = Adw.ActionRow(title="Presets")
        pbox = Gtk.Box(spacing=6)
        pbox.set_valign(Gtk.Align.CENTER)
        for p in FAN_PRESETS:
            b = Gtk.Button(label="Max" if p == 100 else f"{p}%")
            b.add_css_class("chip")
            b.connect("clicked", self._on_fan_preset, p)
            pbox.append(b)
        preset_row.add_suffix(pbox)
        self.f_preset_row = preset_row
        group.add(preset_row)
        root.append(group)

        # temperature -> speed curve
        self.f_curve_card, body = _card("Fan curve", "l51-fan-symbolic")
        chips = Gtk.Box(spacing=6)
        for name in curves.PRESETS:
            b = Gtk.Button(label=name.capitalize())
            b.add_css_class("chip")
            b.connect("clicked", self._on_curve_preset, name)
            chips.append(b)
        body.append(chips)
        self.f_curve = CurveEditor(control.fan_curve_points(), on_change=self._on_curve_changed)
        body.append(self.f_curve)
        body.append(_label(
            "Drag points to shape the curve, click the line to add one, right-click a point to remove it. "
            "Fans speed up immediately when it gets hot and slow down gently.", "sub", wrap=True))
        root.append(self.f_curve_card)

        note = _label(
            f"Safety: at {control.GUARD_TEMP_C} °C a curve runs the fans at 100 % and fixed speeds hand back to "
            "Auto. Fans also return to Auto when you log out or the guard is stopped. Minimum speed is "
            f"{FAN_MIN_PERCENT}%.",
            "sub",
            wrap=True,
        )
        root.append(note)
        return root

    def _on_fan_mode(self, group, _p) -> None:
        name = group.get_active_name()
        manual = name == "manual"
        self.f_speed_row.set_sensitive(manual)
        self.f_preset_row.set_sensitive(manual)
        self.f_curve_card.set_visible(name == "curve")
        if self._syncing:
            return
        self._touch()
        self._schedule_fan()

    def _on_curve_preset(self, _btn, name: str) -> None:
        self.f_curve.set_points(curves.PRESETS[name])
        self._on_curve_changed(curves.PRESETS[name])

    def _on_curve_changed(self, points) -> None:
        self._touch()
        control.save_config(fan_curve=[list(p) for p in points])
        if self.f_mode.get_active_name() == "curve":
            self._schedule_fan()

    def _on_fan_speed(self, scale) -> None:
        self.f_speed_lbl.set_text(f"{int(scale.get_value())}%")
        if not self._syncing and self.f_mode.get_active_name() == "manual":
            self._touch()
            self._schedule_fan()

    def _on_fan_preset(self, _btn, percent: int) -> None:
        self.f_speed.set_value(percent)

    def _schedule_fan(self) -> None:
        if self._fan_flush:
            GLib.source_remove(self._fan_flush)
        self._fan_flush = GLib.timeout_add(FAN_DEBOUNCE_MS, self._apply_fan)

    def _apply_fan(self) -> bool:
        self._fan_flush = 0
        try:
            mode = self.f_mode.get_active_name()
            if mode == "manual":
                control.set_fan_manual(self.fans, int(self.f_speed.get_value()))
            elif mode == "curve":
                control.set_fan_curve(self.fans, self.f_curve.get_points())
            else:
                control.set_fan_auto(self.fans)
        except HardwareError as exc:
            self.toast(str(exc))
            self._syncing = True
            self.f_mode.set_active_name("auto")
            self._syncing = False
        return False

    # ------------------------------------------------------------------ power
    def _build_power(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        if not self.power_ok:
            root.append(
                Adw.StatusPage(
                    icon_name="l51-bolt-symbolic",
                    title="CPU power control not available",
                    description="This CPU does not expose Intel RAPL / pstate controls.",
                )
            )
            return root

        self.p_banner = Adw.Banner(
            title="Power controls need one-time permission setup. Run: bash install-drivers.sh",
            revealed=not self.power.writable(),
        )
        root.append(self.p_banner)

        tiles = Gtk.Box(spacing=12, homogeneous=True)
        self.p_tiles: dict[str, Gtk.ToggleButton] = {}
        first = None
        for key, (title, sub, s) in PROFILES.items():
            b = Gtk.ToggleButton()
            b.add_css_class("profile-card")
            inner = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
            inner.set_halign(Gtk.Align.START)
            inner.append(_label(title, "profile-title"))
            inner.append(_label(sub, "sub", wrap=True))
            detail = f"{s['pl1']} W sustained · {s['pl2']} W burst · turbo {'on' if s['turbo'] else 'off'}"
            lbl = _label(detail, "sub", wrap=True)
            lbl.set_margin_top(6)
            inner.append(lbl)
            b.set_child(inner)
            if first is None:
                first = b
            else:
                b.set_group(first)
            b.connect("toggled", self._on_profile_btn, key)
            tiles.append(b)
            self.p_tiles[key] = b
        # hidden member so "custom" settings can deselect every tile
        self.p_none = Gtk.ToggleButton()
        self.p_none.set_group(first)
        root.append(tiles)

        adv = Adw.PreferencesGroup(title="Advanced", description="Changes apply immediately and are restored at login.")
        st = self.power.read()
        self.p_pl1 = Adw.SpinRow.new_with_range(PL1_MIN_W, st.pl1_max, 1)
        self.p_pl1.set_title("Sustained limit (PL1)")
        self.p_pl1.set_subtitle("Watts the CPU may draw continuously")
        self.p_pl2 = Adw.SpinRow.new_with_range(PL2_MIN_W, 120, 1)
        self.p_pl2.set_title("Burst limit (PL2)")
        self.p_pl2.set_subtitle("Watts allowed for short boosts")
        self.p_turbo = Adw.SwitchRow(title="Turbo boost", subtitle="Off lowers heat and fan noise the most")
        self.p_epp = Adw.ComboRow(title="Energy preference", subtitle="How eagerly the CPU raises its clock")
        self.p_epp.set_model(Gtk.StringList.new([EPP_LABELS[e] for e in EPP_CHOICES]))
        for w, sig in (
            (self.p_pl1, "notify::value"),
            (self.p_pl2, "notify::value"),
            (self.p_turbo, "notify::active"),
            (self.p_epp, "notify::selected"),
        ):
            w.connect(sig, self._on_power_adv)
            adv.add(w)
        root.append(adv)
        return root

    def _on_profile_btn(self, btn: Gtk.ToggleButton, key: str) -> None:
        if self._syncing or not btn.get_active() or not self.power_ok:
            return
        self._touch()
        try:
            state = control.power_apply(self.power, profile=key)
            self._show_power(state)
            self.toast(f"{PROFILES[key][0]} profile applied")
        except HardwareError as exc:
            self.toast(f"Could not apply profile: {exc}")
            self._show_power(self.power.read())

    def _on_power_adv(self, *_a) -> None:
        if self._syncing:
            return
        self._touch()
        if self._power_flush:
            GLib.source_remove(self._power_flush)
        self._power_flush = GLib.timeout_add(POWER_DEBOUNCE_MS, self._apply_power_adv)

    def _apply_power_adv(self) -> bool:
        self._power_flush = 0
        try:
            state = control.power_apply(
                self.power,
                pl1=int(self.p_pl1.get_value()),
                pl2=int(self.p_pl2.get_value()),
                turbo=self.p_turbo.get_active(),
                epp=EPP_CHOICES[self.p_epp.get_selected()],
            )
            self._show_power(state)
        except HardwareError as exc:
            self.toast(f"Could not apply power settings: {exc}")
            self._show_power(self.power.read())
        return False

    def _show_power(self, st) -> None:
        """Reflect a PowerState in every widget without triggering writes."""
        was = self._syncing
        self._syncing = True
        try:
            profile = Power.matching_profile(st)
            title = PROFILES[profile][0] if profile else "Custom"
            self.d_power_title.set_text(title)
            self.d_power_sub.set_text(
                f"{st.pl1} W sustained · {st.pl2} W burst\nTurbo {'on' if st.turbo else 'off'} · {EPP_LABELS.get(st.epp, st.epp)}"
            )
            for key, b in self.d_profile_btns.items():
                b.set_active(key == profile)
            if hasattr(self, "p_tiles"):
                for key, b in self.p_tiles.items():
                    b.set_active(key == profile)
                if profile is None:
                    self.p_none.set_active(True)
                self.p_pl1.set_range(PL1_MIN_W, st.pl1_max)
                self.p_pl1.set_value(st.pl1)
                self.p_pl2.set_value(st.pl2)
                self.p_turbo.set_active(st.turbo)
                if st.epp in EPP_CHOICES:
                    self.p_epp.set_selected(EPP_CHOICES.index(st.epp))
                self.p_banner.set_revealed(not self.power.writable())
        finally:
            self._syncing = was


    # ---------------------------------------------------------------- hotkeys
    def _build_hotkeys(self) -> Gtk.Widget:
        root = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=18)
        self._hk_actions = all_actions()
        self._action_keys = list(self._hk_actions)
        self._hk_rows: dict[str, Adw.ComboRow] = {}
        self._hk_learn_timer = 0

        top = Adw.PreferencesGroup(
            title="Hotkeys",
            description="Fn is invisible to the system, so Fn combinations are caught by a small background service. "
            "Anything you do not bind keeps working normally.",
        )
        self.hk_enable = Adw.SwitchRow(title="Enable hotkeys")
        self.hk_enable.set_active(control.load_config().get("hotkeys_enabled", True))
        self.hk_enable.connect("notify::active", self._on_hk_enable)
        top.add(self.hk_enable)
        root.append(top)

        self.hk_group = Adw.PreferencesGroup(
            title="Fn combinations",
            description="Hold Fn first, then add Alt / Ctrl / Shift if the shortcut uses them, then press the key.",
        )
        add = Gtk.Button(label="Add shortcut…")
        add.add_css_class("pill")
        add.connect("clicked", self._on_hk_learn)
        self.hk_group.set_header_suffix(add)
        root.append(self.hk_group)
        self.hk_special = Adw.PreferencesGroup(
            title="Special keys",
            description="The laptop's dedicated backlight, touchpad and airplane keys.",
        )
        root.append(self.hk_special)
        self._hk_fill()
        return root

    def _hk_fill(self) -> None:
        for bid, row in list(self._hk_rows.items()):
            (self.hk_group if bid.startswith("fn+") else self.hk_special).remove(row)
        self._hk_rows.clear()
        table = hotkeys.bindings()
        ids = list(KNOWN_BINDINGS) + [b for b in table if b not in KNOWN_BINDINGS]
        labels = Gtk.StringList.new([self._hk_actions[k].label for k in self._action_keys])
        for bid in ids:
            row = Adw.ComboRow(title=hotkeys.friendly_name(bid), subtitle=bid.replace("KEY_", "").replace("+", " + "))
            row.set_model(labels)
            action = table.get(bid, "none")
            row.set_selected(self._action_keys.index(action) if action in self._action_keys else 0)
            row.connect("notify::selected", self._on_hk_action, bid)
            if bid not in KNOWN_BINDINGS:
                rm = Gtk.Button(icon_name="user-trash-symbolic", valign=Gtk.Align.CENTER)
                rm.add_css_class("flat")
                rm.set_tooltip_text("Remove shortcut")
                rm.connect("clicked", self._on_hk_remove, bid)
                row.add_suffix(rm)
            (self.hk_group if bid.startswith("fn+") else self.hk_special).add(row)
            self._hk_rows[bid] = row

    def _refresh_hotkey_actions(self) -> None:
        if hasattr(self, "hk_group"):
            self._hk_actions = all_actions()
            self._action_keys = list(self._hk_actions)
            self._hk_fill()

    def _on_hk_action(self, row: Adw.ComboRow, _p, bid: str) -> None:
        action = self._action_keys[row.get_selected()]
        hotkeys.set_binding(bid, action)

    def _on_hk_remove(self, _btn, bid: str) -> None:
        hotkeys.set_binding(bid, None)
        self._hk_fill()

    def _on_hk_enable(self, row, _p) -> None:
        on = row.get_active()
        control.save_config(hotkeys_enabled=on)
        if on:
            hotkeys.ensure_service()
            self.toast("Hotkeys enabled")
        else:
            hotkeys.stop_service()
            self.toast("Hotkeys disabled; keys work as the system sees them")

    def _on_hk_learn(self, *_a) -> None:
        if not hotkeys.service_running():
            hotkeys.ensure_service()
            self.hk_enable.set_active(True)
        hotkeys.request_learn()
        dlg = Adw.AlertDialog(
            heading="Press a shortcut",
            body="Hold Fn first, add Alt / Ctrl / Shift if you want them, then press the key. Or press one of the laptop's special keys.",
        )
        dlg.add_response("cancel", "Cancel")
        self._hk_dialog = dlg

        def poll() -> bool:
            got = hotkeys.poll_learned()
            if got is None:
                return True
            self._hk_learn_timer = 0
            dlg.force_close()
            bid = got["id"]
            if bid not in hotkeys.bindings():
                hotkeys.set_binding(bid, "none")
            self._hk_fill()
            self.toast(f"Captured {got['label']}. Choose its action below.")
            return False

        def closed(*_a) -> None:
            hotkeys.cancel_learn()
            if self._hk_learn_timer:
                GLib.source_remove(self._hk_learn_timer)
                self._hk_learn_timer = 0

        dlg.connect("response", closed)
        self._hk_learn_timer = GLib.timeout_add(150, poll)
        dlg.present(self)

    # ------------------------------------------------------------------ state
    def sync_from_state(self, force: bool = False) -> None:
        """Pull saved/live state into the controls (skipped while the user is dragging)."""
        if not force and time.monotonic() - self._touched < 2.0:
            return
        was = self._syncing
        self._syncing = True
        try:
            if self.kbd.available:
                st = control.kbd_live_state(self.kbd)
                live = self.kbd.get_brightness()
                if hasattr(self, "k_bright"):
                    if self.k_bright.get_value() != st["brightness"]:
                        self.k_bright.set_value(st["brightness"])
                    self.k_bright_lbl.set_text(f"{round(st['brightness'] * 100 / max(1, self.kbd.max_brightness))}%")
                    if self.k_hue is not None:
                        h, s, _v = colorsys.rgb_to_hsv(*(c / 255 for c in st["color"]))
                        if round(self.k_hue.get_value()) != round(h * 360):
                            self.k_hue.set_value(round(h * 360))
                        if round(self.k_sat.get_value()) != round(s * 100):
                            self.k_sat.set_value(round(s * 100))
                        self._update_color_labels()
                    effect = st["effect"] if st["effect"] in EFFECTS else "none"
                    if not self.k_effect_btns[effect].get_active():
                        self.k_effect_btns[effect].set_active(True)
                    self._apply_effect_ui(effect)
                    if self.k_speed.get_value() != st["speed"]:
                        self.k_speed.set_value(st["speed"])
                    self.k_speed_lbl.set_text(str(st["speed"]))
                self.d_kbd_switch.set_active(live > 0)
                eff_label = EFFECTS.get(st["effect"], "Static")
                self.d_kbd_sub.set_text(f"{eff_label} · {round(live * 100 / max(1, self.kbd.max_brightness))}%")
            else:
                self.d_kbd_switch.set_sensitive(False)
                self.d_kbd_sub.set_text("Drivers not loaded")

            if self.fans_ok and hasattr(self, "f_mode"):
                fs = control.fan_state()
                mode = fs["mode"]
                manual = mode == "manual"
                if self.f_mode.get_active_name() != mode:
                    self.f_mode.set_active_name(mode)
                if mode in ("manual", "curve") and int(self.f_speed.get_value()) != fs.get("percent", 0) and manual:
                    self.f_speed.set_value(fs["percent"])
                elif mode == "auto" and not self._fan_flush and self.f_speed.get_value() < FAN_MIN_PERCENT + 1:
                    self.f_speed.set_value(60)
                if mode == "curve" and fs.get("points") and not self._fan_flush:
                    if [list(p) for p in self.f_curve.get_points()] != [list(p) for p in fs["points"]]:
                        self.f_curve.set_points(fs["points"])
                self.f_speed_lbl.set_text(f"{int(self.f_speed.get_value())}%")
                self.f_speed_row.set_sensitive(manual)
                self.f_preset_row.set_sensitive(manual)
                self.f_curve_card.set_visible(mode == "curve")

            # scenes, boost and game mode
            active = scenes.active_scene()
            for key, btn in getattr(self, "d_scene_btns", {}).items():
                btn.set_active(key == active)
            if active is None and hasattr(self, "d_scene_none"):
                self.d_scene_none.set_active(True)
            self.boost_btn.set_active(scenes.boost_active())
            self.game_switch.set_active(game_mode_on())

            if self.power_ok:
                self._show_power(self.power.read())
            else:
                self.d_power_title.set_text("Unavailable")
        except (HardwareError, OSError, ValueError):
            pass
        finally:
            self._syncing = was

    def _tick_preview(self) -> bool:
        if self.is_active() or self.get_visible():
            if self.stack.get_visible_child_name() == "keyboard" and hasattr(self, "k_preview"):
                self.k_preview.refresh()
            elif self.stack.get_visible_child_name() == "dashboard":
                self.d_preview.refresh()
        return True

    def _tick(self) -> bool:
        if not self.get_visible():
            return True
        sample = self.sampler.read()
        cpu, load = sample.temp, sample.load
        if cpu is not None:
            self.temp_hist.append(cpu)
            self.d_temp.set_text(f"{cpu:.0f}")
            state = "Cool" if cpu < 60 else "Warm" if cpu < 80 else "Hot"
            self.d_temp_sub.set_text(f"{state} · package sensor")
            self.d_temp_spark.set_data(self.temp_hist, heat_color((cpu - 40) / 55))
        self.load_hist.append(load)
        self.d_load.set_text(f"{load:.0f}")
        bits = []
        if sample.freq_mhz:
            bits.append(f"{sample.freq_mhz / 1000:.1f} GHz")
        if sample.watts is not None:
            bits.append(f"{sample.watts:.0f} W")
        self.d_load_sub.set_text(" · ".join(bits))
        self.d_load_spark.set_data(self.load_hist, ACCENT)

        # RAM
        if sample.ram_used_gb is not None:
            self.ram_hist.append(sample.ram_used_gb)
            self.d_ram.set_text(f"{sample.ram_used_gb:.1f}")
            pct = sample.ram_used_gb / sample.ram_total_gb * 100 if sample.ram_total_gb else 0
            state = "OK" if pct < 65 else "High" if pct < 85 else "Full"
            self.d_ram_sub.set_text(f"{sample.ram_used_gb:.1f} / {sample.ram_total_gb:.1f} GB · {state}")
            if sample.ram_total_gb:
                self.d_ram_spark.hi = sample.ram_total_gb
                # Update RAM thresholds based on actual total
                t = sample.ram_total_gb
                self.d_ram_spark.thresholds = [
                    (t * 0.65, Sparkline.CLR_WARN, "high"),
                    (t * 0.85, Sparkline.CLR_BAD, "full"),
                ]
            self.d_ram_spark.set_data(self.ram_hist, ACCENT)

        # GPU
        if sample.gpu_util is not None:
            self.gpu_hist.append(sample.gpu_util)
            self.d_gpu.set_text(f"{sample.gpu_util}")
            parts = []
            if sample.gpu_name:
                parts.append(sample.gpu_name)
            if sample.gpu_mem_used_mb is not None:
                parts.append(f"{sample.gpu_mem_used_mb}/{sample.gpu_mem_total_mb} MB")
            if sample.gpu_temp is not None:
                parts.append(f"{sample.gpu_temp} °C")
            self.d_gpu_sub.set_text(" · ".join(parts))
            self.d_gpu_spark.set_data(self.gpu_hist, ACCENT)
        elif sample.gpu_mem_used_mb is not None:
            self.d_gpu.set_text(f"{sample.gpu_mem_used_mb}")
            self.d_gpu_sub.set_text(f"{sample.gpu_mem_used_mb} / {sample.gpu_mem_total_mb} MB · {sample.gpu_name}")
        else:
            self.d_gpu.set_text("-")
            self.d_gpu_sub.set_text("No GPU detected")

        # Battery / Power
        power_w = None
        if sample.battery_percent is not None:
            self.d_bat.set_text(f"{sample.battery_percent}%")
            parts = [sample.battery_status]
            if sample.battery_watts:
                parts.append(f"{sample.battery_watts:.1f} W")
                power_w = sample.battery_watts
            self.d_bat_sub.set_text(" · ".join(parts))
        elif sample.ac_online is not None:
            self.d_bat.set_text("AC")
            power_w = sample.watts
            watts_text = f"{sample.watts:.0f} W" if sample.watts else ""
            self.d_bat_sub.set_text(f"Mains power{' · ' + watts_text if watts_text else ''}")
        else:
            self.d_bat.set_text("-")
            self.d_bat_sub.set_text("")
        if power_w is not None:
            self.power_hist.append(power_w)
            self.d_power_spark.set_data(self.power_hist, heat_color(min(power_w, 60) / 60))

        # status chip: why performance is (or is not) limited
        chip = self.d_status_chip
        chip.set_text(sample.status)
        for cls in ("warn", "bad"):
            chip.remove_css_class(cls)
        if sample.level != "ok":
            chip.add_css_class("warn" if sample.level == "warn" else "bad")
        game = control.load_config().get("auto_game", True)
        self.d_status_sub.set_text("Game auto-switch on" if game else "")

        if self.fans_ok:
            try:
                infos = self.fans.read()
                fs = control.fan_state()
                duty = max((f.duty_percent for f in infos), default=0)
                self.fan_hist.append(duty)
                self.d_fan.set_text(f"{duty}")
                mode = {"auto": "Auto", "curve": "Curve"}.get(fs["mode"], f"Manual {fs.get('percent', '')}%")
                ec = max((f.temp_c for f in infos), default=0)
                self.d_fan_sub.set_text(f"{mode}" + (f" · EC {ec} °C" if ec else ""))
                self.d_fan_spark.set_data(self.fan_hist, heat_color(duty / 100))
                if hasattr(self, "f_curve"):
                    self.f_curve.set_live(cpu, duty if fs["mode"] != "auto" else None)
                if hasattr(self, "f_gauges"):
                    for i, g in enumerate(self.f_gauges[:2]):
                        if i < len(infos):
                            f = infos[i]
                            g.update(f.duty_percent / 100, f"{f.duty_percent}%", f"EC {f.temp_c} °C" if f.temp_c else "", heat_color(f.duty_percent / 100))
                        else:
                            g.update(0, "-", "not fitted")
                    if cpu is not None:
                        self.f_gauges[2].update((cpu - 30) / 70, f"{cpu:.0f}°", "package", heat_color((cpu - 40) / 55))
            except HardwareError:
                self.d_fan_sub.set_text("EC not responding")
        else:
            self.d_fan.set_text("-")
            self.d_fan_sub.set_text("Drivers not loaded")

        # session summary recorded by the tray
        sess = read_session()
        if sess:
            self.d_session["temp_peak"].set_text(f"{sess['temp_peak']:.0f} °C")
            self.d_session["fan_avg"].set_text(f"{sess['fan_avg']}%" if sess.get("fan_avg") is not None else "-")
            self.d_session["throttle_events"].set_text(str(sess["throttle_events"]))
            self.d_session["limited_minutes"].set_text(f"{sess['limited_minutes']:.0f} min")
            self.d_session["minutes"].set_text(f"{sess['minutes']:.0f} min")
            self.d_session_note.set_text(
                "Thermal throttling happened during this session. Lower the power limit or raise the fan curve."
                if sess["throttle_events"] else "")
        else:
            self.d_session_note.set_text("Start the tray (l51cc tray) to record session statistics.")

        # Git activity (refresh every 60 seconds)
        self._git_activity_counter += 1
        if self._git_activity_counter >= 60:
            self._git_activity_counter = 0
            self._refresh_git_activity()

        self.sync_from_state()
        return True


_BRAND: Gtk.CssProvider | None = None


def apply_brand(on: bool) -> None:
    """Install (or remove) the signature violet accent."""
    global _BRAND
    display = Gdk.Display.get_default()
    if _BRAND is not None:
        Gtk.StyleContext.remove_provider_for_display(display, _BRAND)
        _BRAND = None
    if on:
        _BRAND = Gtk.CssProvider()
        _BRAND.load_from_path(os.path.join(HERE, "brand.css"))
        Gtk.StyleContext.add_provider_for_display(display, _BRAND, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)


def apply_motion_preference(reduce: bool) -> None:
    set_reduce_motion(reduce)
    Gtk.Settings.get_default().set_property("gtk-enable-animations", not reduce)


class L51App(Adw.Application):
    def __init__(self) -> None:
        super().__init__(application_id=APP_ID)
        self.win: MainWindow | None = None
        self.pending_page: str | None = None
        self.connect("activate", self._on_activate)
        show_page = Gio.SimpleAction.new("show-page", GLib.VariantType.new("s"))
        show_page.connect("activate", self._on_show_page)
        self.add_action(show_page)

    def do_startup(self) -> None:
        Adw.Application.do_startup(self)
        display = Gdk.Display.get_default()
        Gtk.IconTheme.get_for_display(display).add_search_path(os.path.join(HERE, "icons"))
        provider = Gtk.CssProvider()
        provider.load_from_path(os.path.join(HERE, "style.css"))
        Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION)
        Gtk.Window.set_default_icon_name("l51cc")
        cfg = control.load_config()
        apply_brand(not cfg.get("ui_system_accent", False))
        apply_motion_preference(bool(cfg.get("ui_reduce_motion", False)))
        # Apply saved color scheme (system / force-light / force-dark)
        ai = cfg.get("ai", {})
        scheme_name = ai.get("color_scheme", "system")
        scheme_map = {"system": Adw.ColorScheme.DEFAULT, "light": Adw.ColorScheme.FORCE_LIGHT, "dark": Adw.ColorScheme.FORCE_DARK}
        Adw.StyleManager.get_default().set_color_scheme(scheme_map.get(scheme_name, Adw.ColorScheme.DEFAULT))
        self.set_accels_for_action("window.close", ["<Primary>w", "<Primary>q"])
        for i, (name, _t, _i) in enumerate(PAGES, start=1):
            self.set_accels_for_action(f"app.show-page('{name}')", [f"<Alt>{i}"])

    def _on_activate(self, _app) -> None:
        if self.win is None:
            self.win = MainWindow(self)
        if self.pending_page:
            self.win.go_to(self.pending_page)
            self.pending_page = None
        # present() + raise on Wayland: set urgent first so the compositor
        # knows this is a user-initiated activation, not a background pop-up.
        self.win.set_urgency_hint(True) if hasattr(self.win, 'set_urgency_hint') else None
        self.win.present()
        # Clear urgency after presenting
        GLib.idle_add(lambda: (setattr(self.win, 'urgency_hint', False) if hasattr(self.win, 'urgency_hint') else None, False)[-1])

    def _on_show_page(self, _action, param) -> None:
        self.pending_page = param.get_string()
        self.activate()


def run(page: str | None = None) -> int:
    """Open the window; if one is already running, just raise it (optionally on `page`)."""
    app = L51App()
    app.register()
    if app.get_is_remote():
        if page:
            app.activate_action("show-page", GLib.Variant("s", page))
        else:
            app.activate()
        return 0
    app.pending_page = page if page in {n for n, _t, _i in PAGES} else None
    return app.run([])
