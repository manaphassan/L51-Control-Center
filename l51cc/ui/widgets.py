"""Custom drawn widgets: gauges, sparklines and a live keyboard preview (GTK4 + cairo)."""

from __future__ import annotations

import math
from typing import Callable, Sequence

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Pango, PangoCairo  # noqa: E402

import cairo

ACCENT = (0.486, 0.361, 1.0)   # violet, matches the app icon
COOL = (0.20, 0.82, 0.55)
WARM = (1.0, 0.74, 0.20)
HOT = (1.0, 0.31, 0.38)


def heat_color(frac: float) -> tuple[float, float, float]:
    """green -> amber -> red as `frac` goes 0..1."""
    frac = max(0.0, min(1.0, frac))
    if frac < 0.5:
        a, b, t = COOL, WARM, frac / 0.5
    else:
        a, b, t = WARM, HOT, (frac - 0.5) / 0.5
    return tuple(a[i] + (b[i] - a[i]) * t for i in range(3))


def _rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _text(widget: Gtk.Widget, cr, text: str, font: str, x: float, y: float, rgba, align: str = "center") -> None:
    layout = widget.create_pango_layout(text)
    layout.set_font_description(Pango.FontDescription(font))
    _w, _h = layout.get_pixel_size()
    if align == "center":
        x -= _w / 2
    elif align == "right":
        x -= _w
    cr.set_source_rgba(*rgba)
    cr.move_to(x, y - _h / 2)
    PangoCairo.show_layout(cr, layout)


class Sparkline(Gtk.DrawingArea):
    """Small filled line chart with optional threshold indicator lines.

    Thresholds are drawn as coloured horizontal dashed lines with a small
    right-aligned label, making it easy to spot when a value crosses into
    warning or critical territory.
    """

    # Threshold colours
    CLR_GOOD = (0.30, 0.85, 0.55)    # green
    CLR_WARN = (1.00, 0.74, 0.20)    # amber
    CLR_BAD  = (1.00, 0.31, 0.38)    # red

    def __init__(
        self,
        color=ACCENT,
        lo: float | None = None,
        hi: float | None = None,
        height: int = 36,
        thresholds: list[tuple[float, tuple[float, float, float], str]] | None = None,
    ) -> None:
        super().__init__()
        self.color = color
        self.lo, self.hi = lo, hi
        self.values: Sequence[float] = []
        self.thresholds = thresholds or []
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_vexpand(True)
        self.set_draw_func(self._draw)

    def set_data(self, values: Sequence[float], color=None) -> None:
        self.values = list(values)
        if color is not None:
            self.color = color
        self.queue_draw()

    def _draw(self, _area, cr, w: int, h: int) -> None:
        vals = self.values
        if len(vals) < 2:
            return
        lo = self.lo if self.lo is not None else min(vals)
        hi = self.hi if self.hi is not None else max(vals)
        if hi - lo < 4:   # avoid exaggerating tiny changes
            mid = (hi + lo) / 2
            lo, hi = mid - 2, mid + 2
        pad = 3
        r, g, b = self.color

        # Threshold indicator lines (drawn behind the data)
        for tv, tc, tlabel in self.thresholds:
            if lo <= tv <= hi:
                ty = pad + (h - 2 * pad) * (1 - (tv - lo) / (hi - lo))
                cr.set_source_rgba(*tc, 0.35)
                cr.set_line_width(1)
                cr.set_dash([4, 3])
                cr.move_to(pad, ty)
                cr.line_to(w - pad, ty)
                cr.stroke()
                cr.set_dash([])
                # Small right-aligned label
                _text(self, cr, tlabel, "Sans 7",
                      w - pad - 2, ty - 1, (*tc, 0.5), align="right")

        # Metro: subtle horizontal reference gridlines for quick-glance context
        for frac in (0.25, 0.5, 0.75):
            y_ref = pad + (h - 2 * pad) * (1 - frac)
            cr.set_source_rgba(r, g, b, 0.07)
            cr.set_line_width(0.5)
            cr.move_to(pad, y_ref)
            cr.line_to(w - pad, y_ref)
            cr.stroke()

        step = (w - 2 * pad) / (len(vals) - 1)
        pts = [
            (pad + i * step, pad + (h - 2 * pad) * (1 - (min(max(v, lo), hi) - lo) / (hi - lo)))
            for i, v in enumerate(vals)
        ]

        # Metro: flat fill (no gradient)
        cr.move_to(pts[0][0], h)
        for x, y in pts:
            cr.line_to(x, y)
        cr.line_to(pts[-1][0], h)
        cr.close_path()
        cr.set_source_rgba(r, g, b, 0.10)
        cr.fill()

        # Data line
        cr.move_to(*pts[0])
        for x, y in pts[1:]:
            cr.line_to(x, y)
        cr.set_source_rgba(r, g, b, 1)
        cr.set_line_width(2.5)
        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.stroke()

        # Current value marker — larger for quick-glance
        cr.arc(pts[-1][0], pts[-1][1], 4, 0, 2 * math.pi)
        cr.fill()

        # Compact dashboard charts already show a large reading above the plot.
        if h >= 36 and pts[-1][1] >= 20:
            _text(self, cr, f"{vals[-1]:.0f}",
                  "Sans Bold 9", pts[-1][0] - 6, pts[-1][1] - 12,
                  (r, g, b, 0.85), align="right")


class Gauge(Gtk.DrawingArea):
    """270 degree arc gauge with a big centre value."""

    def __init__(self, size: int = 150) -> None:
        super().__init__()
        self.frac = 0.0
        self.color = ACCENT
        self.big = "-"
        self.small = ""
        self.set_content_width(size)
        self.set_content_height(size)
        self.set_halign(Gtk.Align.CENTER)
        self.set_draw_func(self._draw)

    def update(self, frac: float, big: str, small: str = "", color=None) -> None:
        self.frac = max(0.0, min(1.0, frac))
        self.big, self.small = big, small
        self.update_property([Gtk.AccessibleProperty.DESCRIPTION], [f"{big} {small}".strip()])
        if color is not None:
            self.color = color
        self.queue_draw()

    def _draw(self, area, cr, w: int, h: int) -> None:
        fg = area.get_color()
        cx, cy = w / 2, h / 2
        radius = min(w, h) / 2 - 10
        start, span = math.radians(135), math.radians(270)
        # Metro: thicker arc, flat style
        cr.set_line_width(14)
        cr.set_line_cap(1)  # round
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.08)
        cr.arc(cx, cy, radius, start, start + span)
        cr.stroke()
        if self.frac > 0.005:
            r, g, b = self.color
            cr.set_source_rgba(r, g, b, 0.9)
            cr.arc(cx, cy, radius, start, start + span * self.frac)
            cr.stroke()
        # Metro: lighter weight for display numbers
        _text(area, cr, self.big, "Sans 28", cx, cy - 4, (fg.red, fg.green, fg.blue, 1))
        _text(area, cr, self.small, "Sans 10", cx, cy + 24, (fg.red, fg.green, fg.blue, 0.78))


class KeyboardPreview(Gtk.DrawingArea):
    """Stylised keyboard that mirrors the real backlight colour and brightness."""

    ROWS = [14, 14, 13, 12, 9]

    def __init__(
        self,
        source: Callable[[], tuple[tuple[int, int, int], float]],
        height: int = 150,
        ripples: Callable[[], list[tuple[float, float, float]]] | None = None,
    ) -> None:
        super().__init__()
        self.source = source
        self.ripple_source = ripples
        self.ripples: list[tuple[float, float, float]] = []
        self.rgb = (255, 255, 255)
        self.level = 1.0
        self.set_content_height(height)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

    def refresh(self) -> None:
        rgb, level = self.source()
        ripples = self.ripple_source() if self.ripple_source else []
        if (rgb, level) != (self.rgb, self.level) or ripples or self.ripples:
            self.rgb, self.level, self.ripples = rgb, level, ripples
            self.queue_draw()

    def _draw(self, area, cr, w: int, h: int) -> None:
        fg = area.get_color()
        r, g, b = (c / 255 for c in self.rgb)
        lvl = self.level
        pad = 14
        body_w, body_h = w - 2 * pad, h - 2 * pad
        # soft glow under the keys
        cr.save()
        cr.translate(w / 2, h / 2)
        cr.scale(w / h, 1)          # elliptical glow that fades out before the widget edges
        glow = cairo.RadialGradient(0, 0, 0, 0, 0, h / 2)
        glow.add_color_stop_rgba(0, r, g, b, 0.30 * lvl)
        glow.add_color_stop_rgba(1, r, g, b, 0.0)
        cr.set_source(glow)
        cr.arc(0, 0, h / 2, 0, 2 * math.pi)
        cr.fill()
        cr.restore()
        # chassis
        _rounded_rect(cr, pad, pad, body_w, body_h, 14)
        cr.set_source_rgba(0.07, 0.07, 0.1, 0.92)
        cr.fill_preserve()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.14)
        cr.set_line_width(1)
        cr.stroke()

        self._draw_keys(cr, w, h, pad, body_w, body_h, r, g, b, lvl)
        self._draw_ripples(cr, pad, body_w, body_h, r, g, b)

    def _draw_ripples(self, cr, pad, body_w, body_h, r, g, b) -> None:
        """Radial rings expanding from each recent key press, clipped to the keyboard body."""
        if not self.ripples:
            return

        inner = 12
        cr.save()
        _rounded_rect(cr, pad, pad, body_w, body_h, 14)
        cr.clip()
        for x, y, age in self.ripples:
            fade = max(0.0, 1.0 - age / 1.4)
            if fade <= 0:
                continue
            cx = pad + inner + x * (body_w - 2 * inner)
            cy = pad + inner + y * (body_h - 2 * inner)
            radius = 14 + age * 300
            ring = cairo.RadialGradient(cx, cy, max(0.0, radius - 34), cx, cy, radius + 6)
            ring.add_color_stop_rgba(0.0, r, g, b, 0.0)
            ring.add_color_stop_rgba(0.75, r, g, b, 0.55 * fade)
            ring.add_color_stop_rgba(1.0, r, g, b, 0.0)
            cr.set_source(ring)
            cr.paint()
            core = cairo.RadialGradient(cx, cy, 0, cx, cy, radius)
            core.add_color_stop_rgba(0.0, r, g, b, 0.38 * fade)
            core.add_color_stop_rgba(1.0, r, g, b, 0.0)
            cr.set_source(core)
            cr.paint()
        cr.restore()

    def _draw_keys(self, cr, w, h, pad, body_w, body_h, r, g, b, lvl) -> None:
        inner = 12
        gap = 4
        rows = len(self.ROWS)
        key_h = (body_h - 2 * inner - gap * (rows - 1)) / rows
        for ri, count in enumerate(self.ROWS):
            key_w = (body_w - 2 * inner - gap * (self.ROWS[0] - 1)) / self.ROWS[0]
            row_w = count * key_w + (count - 1) * gap
            if ri == rows - 1:       # space bar row
                spans = [(1.4, 0), (1.4, 0), (5.2, 1), (1.4, 0), (1.4, 0)]
                total = sum(s for s, _ in spans)
                unit = (body_w - 2 * inner - gap * (len(spans) - 1)) / total
                x = pad + inner
                y = pad + inner + ri * (key_h + gap)
                for span, _ in spans:
                    self._key(cr, x, y, span * unit, key_h, r, g, b, lvl)
                    x += span * unit + gap
                continue
            x = pad + (body_w - row_w) / 2
            y = pad + inner + ri * (key_h + gap)
            for ci in range(count):
                self._key(cr, x + ci * (key_w + gap), y, key_w, key_h, r, g, b, lvl)

    @staticmethod
    def _key(cr, x, y, w, h, r, g, b, lvl) -> None:
        _rounded_rect(cr, x, y, w, h, 4)
        cr.set_source_rgba(0.14, 0.14, 0.18, 1)
        cr.fill()
        # lit rim: colour scales with brightness
        _rounded_rect(cr, x + 1, y + 1, w - 2, h - 2, 3.5)
        cr.set_source_rgba(r, g, b, 0.15 + 0.85 * lvl)
        cr.set_line_width(1.4)
        cr.stroke()
        # centre sheen
        _rounded_rect(cr, x + w * 0.25, y + h * 0.35, w * 0.5, h * 0.3, 2)
        cr.set_source_rgba(r, g, b, 0.10 + 0.45 * lvl)
        cr.fill()


class Swatch(Gtk.Button):
    """Round colour button."""

    def __init__(self, rgb: tuple[int, int, int], size: int = 30) -> None:
        super().__init__()
        self.rgb = rgb
        self.add_css_class("flat")
        self.add_css_class("circular")
        area = Gtk.DrawingArea()
        area.set_content_width(size)
        area.set_content_height(size)
        area.set_draw_func(self._draw)
        self.set_child(area)

    def _draw(self, area, cr, w: int, h: int) -> None:
        fg = area.get_color()
        r, g, b = (c / 255 for c in self.rgb)
        cr.arc(w / 2, h / 2, min(w, h) / 2 - 2, 0, 2 * math.pi)
        cr.set_source_rgb(r, g, b)
        cr.fill_preserve()
        cr.set_source_rgba(fg.red, fg.green, fg.blue, 0.28)
        cr.set_line_width(1.5)
        cr.stroke()
