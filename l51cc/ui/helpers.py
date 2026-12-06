"""Shared tiny widget builders used across UI pages."""

from __future__ import annotations

import gi

gi.require_version("Gtk", "4.0")
from gi.repository import Gtk  # noqa: E402


def _label(text: str = "", css: str | list[str] = (), xalign: float = 0.0, wrap: bool = False) -> Gtk.Label:
    lbl = Gtk.Label(label=text, xalign=xalign)
    lbl.set_wrap(wrap)
    for c in [css] if isinstance(css, str) else css:
        lbl.add_css_class(c)
    return lbl
