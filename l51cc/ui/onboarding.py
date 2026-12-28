"""First-run welcome: a three-page carousel (health summary, scenes, shortcuts)."""

from __future__ import annotations

from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, Gdk, Gtk  # noqa: E402

from .. import health  # noqa: E402
from .health_page import status_dot  # noqa: E402
from .helpers import _label  # noqa: E402

MAX_PROBLEMS = 3

SCENES = [
    ("Gaming", "Performance power, key glow, boosted fans", "l51-bolt-symbolic"),
    ("Work", "Balanced, calm white keyboard, automatic fans", "l51-cpu-symbolic"),
    ("Night", "Quiet, lights off", "weather-clear-night-symbolic"),
    ("Stream", "Quiet, music-reactive lighting", "l51-music-symbolic"),
    ("Creative", "Warm white, discrete GPU, Huion shortcuts", "applications-graphics-symbolic"),
]

# (keys, title, subtitle)
SHORTCUTS = [
    ("Fn + Alt + Space", "Open this app", None),
    ("Ctrl + K", "Search commands and applications", "In Control Center"),
    ("Fn + B", "Boost", "Performance + max fans; press again to undo"),
    ("Fn + G", "Game mode", "Windows key off"),
    ("Fn + 1…4", "Switch scene", None),
    ("Fn + `", "Play / pause media", None),
]

# Used only until the app's own style.css defines .keycap (this provider has the lowest priority).
_KEYCAP_FALLBACK = b"""
.keycap {
  padding: 2px 9px;
  min-width: 16px;
  border-radius: 7px;
  font-weight: 700;
  font-size: 12px;
  background: alpha(currentColor, 0.08);
  box-shadow: 0 1px 0 alpha(currentColor, 0.28), inset 0 0 0 1px alpha(currentColor, 0.14);
}
"""
_fallback_installed = False


def _install_keycap_fallback() -> None:
    global _fallback_installed
    display = Gdk.Display.get_default()
    if _fallback_installed or display is None:
        return
    provider = Gtk.CssProvider()
    provider.load_from_data(_KEYCAP_FALLBACK)
    Gtk.StyleContext.add_provider_for_display(display, provider, Gtk.STYLE_PROVIDER_PRIORITY_FALLBACK)
    _fallback_installed = True


def _keycaps(text: str) -> Gtk.Box:
    """'Fn + Alt + Space' -> [Fn] + [Alt] + [Space] as keycap labels."""
    box = Gtk.Box(spacing=6, valign=Gtk.Align.CENTER)
    for i, key in enumerate(part.strip() for part in text.split(" + ")):
        if i:
            box.append(_label("+", css="dim-label", xalign=0.5))
        cap = _label(key, css="keycap", xalign=0.5)
        box.append(cap)
    return box


def _boxed_list() -> Gtk.ListBox:
    lb = Gtk.ListBox(selection_mode=Gtk.SelectionMode.NONE)
    lb.add_css_class("boxed-list")
    return lb


def _status_page(icon: str, title: str, description: str, child: Gtk.Widget) -> Adw.StatusPage:
    page = Adw.StatusPage(icon_name=icon, title=title, description=description, vexpand=True, hexpand=True)
    page.add_css_class("compact")
    clamp = Adw.Clamp(maximum_size=460, tightening_threshold=400)
    clamp.set_child(child)
    page.set_child(clamp)
    return page


# --------------------------------------------------------------------------- #
# Pages
# --------------------------------------------------------------------------- #
def _welcome_page() -> Adw.StatusPage:
    try:
        checks = health.run_checks()
    except Exception:
        checks = []
    state, text = health.summary(checks)
    problems = [c for c in checks if c.state in ("warn", "bad")]

    lb = _boxed_list()
    head = Adw.ActionRow(use_markup=False, title=text)
    head.add_prefix(status_dot(state, 14))
    if not checks:
        head.set_subtitle("Health checks are unavailable")
    elif state == "ok":
        head.set_subtitle("Drivers, permissions and services look healthy")
    else:
        head.set_subtitle("You can fix these later on the Health page")
    lb.append(head)

    for c in problems[:MAX_PROBLEMS]:
        row = Adw.ActionRow(use_markup=False, title=c.title, subtitle=c.detail)
        row.add_prefix(status_dot(c.state, 10))
        lb.append(row)
    extra = len(problems) - MAX_PROBLEMS
    if extra > 0:
        more = Adw.ActionRow(use_markup=False, title=f"and {extra} more")
        more.add_css_class("dim-label")
        lb.append(more)

    return _status_page(
        "l51cc",
        "Welcome to L51 Control Center",
        "Keyboard lighting, fans and CPU power for your Level51, in one place.",
        lb,
    )


def _scenes_page() -> Adw.StatusPage:
    grid = Gtk.Grid(row_spacing=12, column_spacing=12, column_homogeneous=True, row_homogeneous=True)
    for i, (name, desc, icon) in enumerate(SCENES):
        tile = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        tile.add_css_class("card")
        tile.add_css_class("stat-card")
        tile.add_css_class("metro-kbd")
        head = Gtk.Box(spacing=8)
        img = Gtk.Image.new_from_icon_name(icon)
        img.set_opacity(0.7)
        head.append(img)
        head.append(_label(name, css="profile-title"))
        tile.append(head)
        d = _label(desc, css="sub", wrap=True)
        d.set_vexpand(True)
        d.set_valign(Gtk.Align.START)
        tile.append(d)
        grid.attach(tile, i % 2, i // 2, 1, 1)

    box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=16)
    box.append(grid)
    hint = _label("Switch from the Dashboard or tray. Fn+1 to Fn+4 select the first four defaults.", css="sub", wrap=True, xalign=0.5)
    hint.set_justify(Gtk.Justification.CENTER)
    box.append(hint)
    return _status_page(
        "applications-system-symbolic",
        "One-click scenes",
        "Pick a mood and the keyboard, fans and power follow.",
        box,
    )


def _shortcuts_page() -> Adw.StatusPage:
    lb = _boxed_list()
    for keys, title, subtitle in SHORTCUTS:
        row = Adw.ActionRow(use_markup=False, title=title)
        if subtitle:
            row.set_subtitle(subtitle)
        row.add_suffix(_keycaps(keys))
        lb.append(row)
    return _status_page(
        "input-keyboard-symbolic",
        "Shortcuts",
        "",
        lb,
    )


# --------------------------------------------------------------------------- #
# Dialog
# --------------------------------------------------------------------------- #
def present_onboarding(parent: Gtk.Window, on_done: Callable[[], None]) -> None:
    _install_keycap_fallback()

    pages = [_welcome_page(), _scenes_page(), _shortcuts_page()]
    last = len(pages) - 1

    carousel = Adw.Carousel(vexpand=True, hexpand=True, interactive=True, allow_scroll_wheel=True)
    for p in pages:
        carousel.append(p)
    dots = Adw.CarouselIndicatorDots(carousel=carousel)

    back = Gtk.Button(label="Back")
    back.add_css_class("flat")
    skip = Gtk.Button(label="Skip")
    skip.add_css_class("flat")
    nxt = Gtk.Button(label="Next")
    nxt.add_css_class("suggested-action")
    nxt.add_css_class("pill")

    left = Gtk.Box(spacing=6, halign=Gtk.Align.START, hexpand=True, homogeneous=False)
    left.append(back)
    left.append(skip)
    buttons = Gtk.Box(spacing=6)
    buttons.set_margin_start(18)
    buttons.set_margin_end(18)
    buttons.set_margin_bottom(18)
    buttons.append(left)
    buttons.append(nxt)

    body = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
    body.append(carousel)
    body.append(dots)
    body.append(buttons)

    header = Adw.HeaderBar(show_title=False)
    header.add_css_class("flat")
    view = Adw.ToolbarView()
    view.add_top_bar(header)
    view.set_content(body)

    dialog = Adw.Dialog(title="Welcome", content_width=560, content_height=660)
    dialog.set_child(view)

    state = {"index": 0, "done": False}

    def sync(index: int) -> None:
        state["index"] = index
        back.set_visible(index > 0)
        skip.set_visible(index < last)
        nxt.set_label("Get started" if index == last else "Next")

    def go(index: int) -> None:
        index = max(0, min(last, index))
        carousel.scroll_to(pages[index], True)
        sync(index)

    def finish() -> None:
        if not state["done"]:
            state["done"] = True
            on_done()

    carousel.connect("page-changed", lambda _c, i: sync(int(i)))
    back.connect("clicked", lambda _b: go(state["index"] - 1))
    nxt.connect("clicked", lambda _b: dialog.close() if state["index"] == last else go(state["index"] + 1))
    skip.connect("clicked", lambda _b: dialog.close())
    dialog.connect("closed", lambda _d: finish())

    sync(0)
    dialog.present(parent)
