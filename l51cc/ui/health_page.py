"""Health page: a status banner plus one row per system check, with one-click fixes."""

from __future__ import annotations

import threading
from typing import Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
from gi.repository import Adw, GLib, Gtk  # noqa: E402

from .helpers import _label  # noqa: E402
from .. import health  # noqa: E402

REFRESH_SECONDS = 5
FIX_COOLDOWN_SECONDS = 3

STATE_WORDS = {
    "ok": "OK",
    "warn": "Needs attention",
    "bad": "Problem",
    "info": "For your information",
}


def status_dot(state: str, size: int = 10) -> Gtk.Box:
    """A round status indicator styled by `.status-dot` (+ `.warn` / `.bad` in style.css)."""
    dot = Gtk.Box(halign=Gtk.Align.CENTER, valign=Gtk.Align.CENTER)
    dot.add_css_class("status-dot")
    dot.set_size_request(size, size)
    set_dot_state(dot, state)
    return dot


def set_dot_state(dot: Gtk.Widget, state: str) -> None:
    for name in ("warn", "bad"):
        if name == state:
            dot.add_css_class(name)
        else:
            dot.remove_css_class(name)
    # "info" is the ok (green) dot faded to a neutral grey-ish tone
    dot.set_opacity(0.45 if state == "info" else 1.0)
    dot.set_tooltip_text(STATE_WORDS.get(state, ""))




class _Row:
    """One check row; updated in place on every refresh."""

    def __init__(self, check: health.Check, on_fix: Callable[["_Row"], None]) -> None:
        self.id = check.id
        self.check = check
        self.cooling = False
        self.row = Adw.ActionRow(use_markup=False)
        self.row.set_title(check.title)
        self.dot = status_dot(check.state)
        self.row.add_prefix(self.dot)
        self.button = Gtk.Button(label="Fix", valign=Gtk.Align.CENTER)
        self.button.add_css_class("suggested-action")
        self.button.add_css_class("pill")
        self.button.connect("clicked", lambda _b: on_fix(self))
        self.row.add_suffix(self.button)
        self.update(check)

    def update(self, check: health.Check) -> None:
        self.check = check
        if self.row.get_title() != check.title:
            self.row.set_title(check.title)
        detail = f"{STATE_WORDS[check.state]} · {check.detail}"
        if self.row.get_subtitle() != detail:
            self.row.set_subtitle(detail)
            self.button.update_property([Gtk.AccessibleProperty.LABEL], [f"Fix {check.title}"])
        set_dot_state(self.dot, check.state)
        show = bool(check.fix) and check.state != "ok"
        self.button.set_visible(show)
        self.button.set_sensitive(not self.cooling)


class HealthPage(Gtk.Box):
    def __init__(self, toast: Callable[[str], None]) -> None:
        super().__init__(orientation=Gtk.Orientation.VERTICAL, spacing=16)
        self._toast = toast
        self._rows: dict[str, _Row] = {}
        self._timer = 0
        self._followup = 0
        self._busy = False
        self._again = False

        # --- overall banner -------------------------------------------------
        self._banner_dot = status_dot("ok", 22)
        self._banner_title = _label("Checking…", "hero-title", wrap=True)
        self._banner_sub = _label("", ["sub"], wrap=True)
        texts = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2, valign=Gtk.Align.CENTER, hexpand=True)
        texts.append(self._banner_title)
        texts.append(self._banner_sub)
        banner = Gtk.Box(spacing=16)
        banner.add_css_class("card")
        banner.add_css_class("stat-card")
        banner.append(self._banner_dot)
        banner.append(texts)
        self.append(banner)

        # --- per-check rows -------------------------------------------------
        self._group = Adw.PreferencesGroup(title="System checks")
        self.append(self._group)

        self.connect("map", self._on_map)
        self.connect("unmap", self._on_unmap)


    # -- refreshing ----------------------------------------------------------- #
    def refresh(self) -> None:
        """Re-run the checks (off the main thread, in case systemctl is slow) and update rows."""
        if self._busy:
            self._again = True
            return
        self._busy = True

        def work() -> None:
            try:
                checks = health.run_checks()
            except Exception:
                checks = None
            GLib.idle_add(self._done, checks)

        threading.Thread(target=work, daemon=True).start()

    def _done(self, checks: list[health.Check] | None) -> bool:
        self._busy = False
        if checks is not None:
            self._apply(checks)
        else:
            set_dot_state(self._banner_dot, "warn")
            self._banner_title.set_text("Checks unavailable")
            self._banner_sub.set_text("Retrying automatically…")
        if self._again:
            self._again = False
            self.refresh()
        return GLib.SOURCE_REMOVE

    def _apply(self, checks: list[health.Check]) -> None:
        if [c.id for c in checks] != list(self._rows):
            self._rebuild(checks)
        else:
            for c in checks:
                self._rows[c.id].update(c)

        state, text = health.summary(checks)
        set_dot_state(self._banner_dot, state)
        self._banner_title.set_label(text)
        passed = sum(1 for c in checks if c.state in ("ok", "info"))
        if state == "ok":
            self._banner_sub.set_label(f"All {len(checks)} checks passed. Drivers, permissions and services look healthy.")
        else:
            self._banner_sub.set_label(f"{passed} of {len(checks)} checks are fine. Use Fix on the highlighted items.")

    def _rebuild(self, checks: list[health.Check]) -> None:
        for r in self._rows.values():
            self._group.remove(r.row)
        self._rows = {}
        for c in checks:
            r = _Row(c, self._fix_clicked)
            self._rows[c.id] = r
            self._group.add(r.row)

    # -- fixes ------------------------------------------------------------------ #
    def _fix_clicked(self, row: _Row) -> None:
        fix = row.check.fix
        if not fix or row.cooling:
            return
        row.cooling = True
        row.button.set_sensitive(False)

        def release() -> bool:
            row.cooling = False
            row.button.set_sensitive(True)
            return GLib.SOURCE_REMOVE

        GLib.timeout_add_seconds(FIX_COOLDOWN_SECONDS, release)
        self._toast(health.run_fix(fix))
        # show the result of the fix (service started, ...) without waiting for the next tick
        if self._followup:
            GLib.source_remove(self._followup)
        self._followup = GLib.timeout_add_seconds(2, self._followup_refresh)

    def _followup_refresh(self) -> bool:
        self._followup = 0
        self.refresh()
        return GLib.SOURCE_REMOVE

    # -- auto refresh while visible ----------------------------------------------- #
    def _on_map(self, *_a) -> None:
        self.refresh()
        if not self._timer:
            self._timer = GLib.timeout_add_seconds(REFRESH_SECONDS, self._tick)

    def _on_unmap(self, *_a) -> None:
        if self._timer:
            GLib.source_remove(self._timer)
            self._timer = 0
        if self._followup:
            GLib.source_remove(self._followup)
            self._followup = 0

    def _tick(self) -> bool:
        self.refresh()
        return GLib.SOURCE_CONTINUE
