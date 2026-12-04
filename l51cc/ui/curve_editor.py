"""Draggable fan-curve editor (GTK4 + cairo).

Points are ``(temp_C, duty_percent)`` pairs.  The two module level helpers
:func:`sanitize_points` and :func:`interpolate` are pure functions that other
modules can import without touching any widget code.
"""

from __future__ import annotations

import math
from typing import Callable, Iterable, Sequence

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Pango", "1.0")
gi.require_version("PangoCairo", "1.0")
from gi.repository import Gtk, Pango  # noqa: E402

from l51cc.ui.widgets import ACCENT, COOL, HOT, WARM, _rounded_rect, _text, heat_color  # noqa: E402

Point = tuple[int, int]

TEMP_MIN, TEMP_MAX = 30, 90
DUTY_MIN, DUTY_MAX = 30, 100
GUARD_TEMP = 85
MAX_POINTS, MIN_POINTS = 8, 2
MIN_TEMP_GAP = 3
DEFAULT_POINTS: list[Point] = [(40, 40), (80, 100)]


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


# --------------------------------------------------------------------------- #
# pure helpers
# --------------------------------------------------------------------------- #

def sanitize_points(points: Iterable[Sequence[float]]) -> list[Point]:
    """Return a valid curve built from `points`.

    Rules: integers; temp in [TEMP_MIN, TEMP_MAX-1]; duty in [DUTY_MIN, DUTY_MAX];
    sorted by temp; neighbours at least MIN_TEMP_GAP degrees apart; duty never
    decreasing from left to right; between MIN_POINTS and MAX_POINTS points.
    """
    pts: list[Point] = []
    for p in points or []:
        try:
            t, d = p
            t, d = int(round(float(t))), int(round(float(d)))
        except (TypeError, ValueError, OverflowError):
            continue
        pts.append((int(_clamp(t, TEMP_MIN, TEMP_MAX - 1)), int(_clamp(d, DUTY_MIN, DUTY_MAX))))
    pts.sort()

    if len(pts) > MAX_POINTS:  # thin out evenly, keeping both ends
        n = len(pts)
        pts = [pts[round(i * (n - 1) / (MAX_POINTS - 1))] for i in range(MAX_POINTS)]
    if not pts:
        pts = list(DEFAULT_POINTS)
    while len(pts) < MIN_POINTS:
        t, d = pts[0]
        pts.append((t + 10, d) if t + 10 <= TEMP_MAX - 1 else (t - 10, d))
        pts.sort()

    temps = [t for t, _ in pts]
    duties = [d for _, d in pts]
    for i in range(1, len(pts)):                       # spacing, pushing right ...
        temps[i] = max(temps[i], temps[i - 1] + MIN_TEMP_GAP)
    temps[-1] = min(temps[-1], TEMP_MAX - 1)
    for i in range(len(pts) - 2, -1, -1):              # ... then pulling back from the edge
        temps[i] = min(temps[i], temps[i + 1] - MIN_TEMP_GAP)
    for i in range(1, len(pts)):                       # duty never decreases
        duties[i] = max(duties[i], duties[i - 1])
    return list(zip(temps, duties))


def interpolate(points: Sequence[Sequence[float]], temp: float) -> float:
    """Linear interpolation of duty at `temp`; flat before the first / after the last point."""
    if not points:
        return float(DUTY_MIN)
    if temp <= points[0][0]:
        return float(points[0][1])
    if temp >= points[-1][0]:
        return float(points[-1][1])
    for (t0, d0), (t1, d1) in zip(points, points[1:]):
        if t0 <= temp <= t1:
            if t1 == t0:
                return float(d1)
            return d0 + (d1 - d0) * (temp - t0) / (t1 - t0)
    return float(points[-1][1])


def _seg_distance(px: float, py: float, ax: float, ay: float, bx: float, by: float) -> float:
    dx, dy = bx - ax, by - ay
    ln = dx * dx + dy * dy
    u = 0.0 if ln == 0 else _clamp(((px - ax) * dx + (py - ay) * dy) / ln, 0.0, 1.0)
    return math.hypot(px - (ax + u * dx), py - (ay + u * dy))


# --------------------------------------------------------------------------- #
# widget
# --------------------------------------------------------------------------- #

class CurveEditor(Gtk.DrawingArea):
    """Fan curve editor: drag points, click the line to add, right/double-click to remove."""

    TEMP_MIN, TEMP_MAX = TEMP_MIN, TEMP_MAX
    DUTY_MIN, DUTY_MAX = DUTY_MIN, DUTY_MAX
    GUARD_TEMP = GUARD_TEMP
    MAX_POINTS, MIN_POINTS = MAX_POINTS, MIN_POINTS

    HIT_RADIUS = 14
    LINE_RADIUS = 18
    CLICK_SLOP = 4          # px of movement still counted as a click
    MARGIN_L, MARGIN_R, MARGIN_T, MARGIN_B = 44, 22, 16, 28

    def __init__(
        self,
        points: list[tuple[int, int]],
        on_change: Callable[[list[tuple[int, int]]], None],
        on_preview: Callable[[list[tuple[int, int]]], None] | None = None,
    ) -> None:
        super().__init__()
        self._points: list[Point] = sanitize_points(points)
        self._on_change = on_change
        self._on_preview = on_preview
        self._editable = True
        self._live: tuple[float | None, int | None] = (None, None)
        self._size = (600, 240)          # updated on every draw; used for hit testing
        self._hover: int | None = None
        self._drag_index: int | None = None
        self._drag_origin = (0.0, 0.0)   # pixel position of the dragged point at drag start
        self._drag_moved = False
        self._drag_start_points: list[Point] = []
        self._press: tuple[float, float] | None = None
        self._added_by_click = False

        self.set_content_height(240)
        self.set_content_width(320)
        self.set_hexpand(True)
        self.set_draw_func(self._draw)

        drag = Gtk.GestureDrag()
        drag.set_button(1)
        drag.connect("drag-begin", self._on_drag_begin)
        drag.connect("drag-update", self._on_drag_update)
        drag.connect("drag-end", self._on_drag_end)
        self.add_controller(drag)

        click = Gtk.GestureClick()
        click.set_button(1)
        click.connect("pressed", self._on_left_pressed)
        self.add_controller(click)

        rclick = Gtk.GestureClick()
        rclick.set_button(3)
        rclick.connect("pressed", self._on_right_pressed)
        self.add_controller(rclick)

        motion = Gtk.EventControllerMotion()
        motion.connect("motion", self._on_motion)
        motion.connect("leave", self._on_leave)
        self.add_controller(motion)

    # ------------------------------------------------------------- public API
    def set_points(self, points) -> None:
        self._points = sanitize_points(points)
        self._cancel_drag()
        self._hover = None
        self._update_cursor()
        self.queue_draw()

    def get_points(self) -> list[tuple[int, int]]:
        return list(self._points)

    def set_live(self, temp: float | None, duty: int | None) -> None:
        self._live = (temp, duty)
        self.queue_draw()

    def set_editable(self, editable: bool) -> None:
        self._editable = bool(editable)
        if not self._editable:
            self._cancel_drag()
            self._hover = None
        self._update_cursor()
        self.queue_draw()

    # --------------------------------------------------------------- geometry
    def _plot(self) -> tuple[float, float, float, float]:
        w, h = self._size
        x0, y0 = self.MARGIN_L, self.MARGIN_T
        return x0, y0, max(10, w - x0 - self.MARGIN_R), max(10, h - y0 - self.MARGIN_B)

    def _tx(self, temp: float) -> float:
        x0, _y0, pw, _ph = self._plot()
        return x0 + (temp - TEMP_MIN) / (TEMP_MAX - TEMP_MIN) * pw

    def _ty(self, duty: float) -> float:
        _x0, y0, _pw, ph = self._plot()
        return y0 + (1 - (duty - DUTY_MIN) / (DUTY_MAX - DUTY_MIN)) * ph

    def _from_px(self, x: float, y: float) -> tuple[float, float]:
        x0, y0, pw, ph = self._plot()
        temp = TEMP_MIN + (x - x0) / pw * (TEMP_MAX - TEMP_MIN)
        duty = DUTY_MIN + (1 - (y - y0) / ph) * (DUTY_MAX - DUTY_MIN)
        return temp, duty

    def _point_px(self, i: int) -> tuple[float, float]:
        t, d = self._points[i]
        return self._tx(t), self._ty(d)

    def _curve_px(self) -> list[tuple[float, float]]:
        """Polyline including the flat extensions to both ends of the axis."""
        pts = self._points
        return (
            [(self._tx(TEMP_MIN), self._ty(pts[0][1]))]
            + [(self._tx(t), self._ty(d)) for t, d in pts]
            + [(self._tx(TEMP_MAX), self._ty(pts[-1][1]))]
        )

    # ---------------------------------------------------------- editing logic
    def _hit_test(self, x: float, y: float) -> int | None:
        """Index of the point nearest to (x, y) within HIT_RADIUS, else None."""
        best, best_d = None, float(self.HIT_RADIUS)
        for i in range(len(self._points)):
            px, py = self._point_px(i)
            dist = math.hypot(px - x, py - y)
            if dist <= best_d:
                best, best_d = i, dist
        return best

    def _near_line(self, x: float, y: float) -> bool:
        c = self._curve_px()
        return any(_seg_distance(x, y, *a, *b) <= self.LINE_RADIUS for a, b in zip(c, c[1:]))

    def _apply_drag(self, index: int, x: float, y: float) -> bool:
        """Move point `index` towards pixel (x, y), respecting neighbours. True if it changed."""
        if not 0 <= index < len(self._points):
            return False
        temp, duty = self._from_px(x, y)
        pts = self._points
        lo_t = pts[index - 1][0] + MIN_TEMP_GAP if index > 0 else TEMP_MIN
        hi_t = pts[index + 1][0] - MIN_TEMP_GAP if index < len(pts) - 1 else TEMP_MAX - 1
        lo_d = pts[index - 1][1] if index > 0 else DUTY_MIN
        hi_d = pts[index + 1][1] if index < len(pts) - 1 else DUTY_MAX
        new = (int(round(_clamp(temp, lo_t, hi_t))), int(round(_clamp(duty, lo_d, hi_d))))
        if new == pts[index]:
            return False
        moved = list(pts)
        moved[index] = new
        self._points = sanitize_points(moved)
        return self._points != pts

    def _add_point_at(self, x: float, y: float) -> int | None:
        """Insert a point at pixel (x, y) if near the line and there is room. Returns its index."""
        if len(self._points) >= MAX_POINTS or not self._near_line(x, y):
            return None
        temp, duty = self._from_px(x, y)
        temp = int(round(_clamp(temp, TEMP_MIN, TEMP_MAX - 1)))
        pts = self._points
        idx = sum(1 for t, _ in pts if t < temp)           # first point with t >= temp is the right neighbour
        lo_t = pts[idx - 1][0] + MIN_TEMP_GAP if idx > 0 else TEMP_MIN
        hi_t = pts[idx][0] - MIN_TEMP_GAP if idx < len(pts) else TEMP_MAX - 1
        if lo_t > hi_t:
            return None
        temp = int(_clamp(temp, lo_t, hi_t))
        lo_d = pts[idx - 1][1] if idx > 0 else DUTY_MIN
        hi_d = pts[idx][1] if idx < len(pts) else DUTY_MAX
        new = (temp, int(round(_clamp(duty, lo_d, hi_d))))
        merged = pts[:idx] + [new] + pts[idx:]
        result = sanitize_points(merged)
        if len(result) != len(pts) + 1:
            return None
        self._points = result
        return result.index(new) if new in result else idx

    def _remove_point(self, index: int) -> bool:
        if len(self._points) <= MIN_POINTS or not 0 <= index < len(self._points):
            return False
        self._points = sanitize_points(self._points[:index] + self._points[index + 1:])
        self._cancel_drag()
        self._hover = None
        return True

    # ------------------------------------------------------------ event glue
    def _fire_change(self) -> None:
        self._on_change(self.get_points())

    def _fire_preview(self) -> None:
        if self._on_preview is not None:
            self._on_preview(self.get_points())

    def _cancel_drag(self) -> None:
        self._drag_index = None
        self._drag_moved = False
        self._press = None

    def _update_cursor(self) -> None:
        if not self._editable:
            name = None
        elif self._drag_index is not None:
            name = "grabbing"
        elif self._hover is not None:
            name = "grab"
        else:
            name = None
        self.set_cursor_from_name(name)

    def _on_motion(self, _ctrl, x: float, y: float) -> None:
        if not self._editable or self._drag_index is not None:
            return
        hover = self._hit_test(x, y)
        if hover != self._hover:
            self._hover = hover
            self._update_cursor()
            self.queue_draw()

    def _on_leave(self, *_args) -> None:
        if self._drag_index is None and self._hover is not None:
            self._hover = None
            self._update_cursor()
            self.queue_draw()

    def _on_drag_begin(self, _gesture, x: float, y: float) -> None:
        if not self._editable:
            return
        self._press = (x, y)
        self._drag_moved = False
        self._drag_index = self._hit_test(x, y)
        if self._drag_index is not None:
            self._drag_origin = self._point_px(self._drag_index)
            self._drag_start_points = list(self._points)
            self._hover = self._drag_index
            self._update_cursor()
            self.queue_draw()

    def _on_drag_update(self, _gesture, dx: float, dy: float) -> None:
        if not self._editable or self._drag_index is None:
            return
        # keep the grab offset: the point follows the pointer by the same delta
        if self._apply_drag(self._drag_index, self._drag_origin[0] + dx, self._drag_origin[1] + dy):
            self._drag_moved = True
            self.queue_draw()
            self._fire_preview()

    def _on_drag_end(self, _gesture, dx: float, dy: float) -> None:
        press, self._press = self._press, None
        if not self._editable:
            return
        if self._drag_index is not None:
            changed = self._drag_moved and self._points != self._drag_start_points
            self._drag_index = None
            self._drag_moved = False
            self._update_cursor()
            self.queue_draw()
            if changed:
                self._fire_change()
        elif press is not None and math.hypot(dx, dy) <= self.CLICK_SLOP:
            idx = self._add_point_at(*press)
            if idx is not None:
                self._added_by_click = True
                self._hover = idx
                self._update_cursor()
                self.queue_draw()
                self._fire_change()

    def _on_left_pressed(self, _gesture, n_press: int, x: float, y: float) -> None:
        if not self._editable:
            return
        if n_press == 1:
            self._added_by_click = False
            return
        if n_press == 2:
            if self._added_by_click:       # second half of a double click that just added a point
                self._added_by_click = False
                return
            idx = self._hit_test(x, y)
            if idx is not None and self._remove_point(idx):
                self._update_cursor()
                self.queue_draw()
                self._fire_change()

    def _on_right_pressed(self, _gesture, _n_press: int, x: float, y: float) -> None:
        if not self._editable:
            return
        idx = self._hit_test(x, y)
        if idx is not None and self._remove_point(idx):
            self._update_cursor()
            self.queue_draw()
            self._fire_change()

    # --------------------------------------------------------------- drawing
    @staticmethod
    def _measure(widget: Gtk.Widget, text: str, font: str) -> tuple[int, int]:
        layout = widget.create_pango_layout(text)
        layout.set_font_description(Pango.FontDescription(font))
        return layout.get_pixel_size()

    def _draw(self, area, cr, w: int, h: int) -> None:
        import cairo

        self._size = (w, h)
        fg = area.get_color()
        fgc = (fg.red, fg.green, fg.blue)
        light_text = (fg.red + fg.green + fg.blue) / 3 > 0.5   # dark theme
        x0, y0, pw, ph = self._plot()
        x1, y1 = x0 + pw, y0 + ph
        pts = self._points

        if not self._editable:
            cr.push_group()

        # panel
        _rounded_rect(cr, 0.5, 0.5, w - 1, h - 1, 12)
        cr.set_source_rgba(0, 0, 0, 0.26 if light_text else 0.05)
        cr.fill_preserve()
        cr.set_source_rgba(*fgc, 0.10)
        cr.set_line_width(1)
        cr.stroke()

        # danger zone
        gx = self._tx(GUARD_TEMP)
        cr.rectangle(gx, y0, x1 - gx, ph)
        cr.set_source_rgba(*HOT, 0.14)
        cr.fill()

        # grid + labels
        wide = pw / ((TEMP_MAX - TEMP_MIN) / 10) >= 60
        cr.set_line_width(1)
        for t in range(TEMP_MIN, TEMP_MAX + 1, 10):
            x = round(self._tx(t)) + 0.5
            cr.set_source_rgba(*fgc, 0.08)
            cr.move_to(x, y0)
            cr.line_to(x, y1)
            cr.stroke()
            _text(area, cr, f"{t} °C" if wide else str(t), "Sans 8", x, y1 + 14, (*fgc, 0.6))
        for d in range(DUTY_MIN, DUTY_MAX + 1, 10):
            y = round(self._ty(d)) + 0.5
            cr.set_source_rgba(*fgc, 0.08)
            cr.move_to(x0, y)
            cr.line_to(x1, y)
            cr.stroke()
            _text(area, cr, f"{d}%", "Sans 8", x0 - 7, y, (*fgc, 0.6), align="right")

        # danger-zone edge + rotated caption (placed away from the flat line when possible)
        cr.save()
        cr.set_source_rgba(*HOT, 0.55)
        cr.set_line_width(1)
        cr.set_dash([4, 3])
        cr.move_to(round(gx) + 0.5, y0)
        cr.line_to(round(gx) + 0.5, y1)
        cr.stroke()
        cr.restore()
        caption = f"Auto takeover at {GUARD_TEMP} °C"
        font = "Sans 8"
        tw, th = self._measure(area, caption, font)
        if tw > ph - 8:
            font = "Sans 7"
            tw, th = self._measure(area, caption, font)
        line_y = self._ty(pts[-1][1])
        top_start, bot_start = y0 + 4 + tw, y1 - 4          # text runs bottom -> top from these y's
        bottom_clear = line_y < bot_start - tw - 6
        top_clear = line_y > top_start + 6
        start_y = bot_start if (bottom_clear or not top_clear) else top_start
        cr.save()
        cr.translate((gx + x1) / 2, start_y)
        cr.rotate(-math.pi / 2)
        _text(area, cr, caption, font, 0, 0, (1.0, 0.62, 0.66, 0.95), align="left")
        cr.restore()

        # curve
        curve = self._curve_px()
        grad_stops = ((0.0, COOL), (0.5, WARM), (1.0, HOT))

        def gradient(alpha: float):
            g = cairo.LinearGradient(x0, 0, x1, 0)
            for pos, col in grad_stops:
                g.add_color_stop_rgba(pos, *col, alpha)
            return g


        cr.move_to(x0, y1)
        for px, py in curve:
            cr.line_to(px, py)
        cr.line_to(x1, y1)
        cr.close_path()
        cr.set_source(gradient(0.30))
        cr.fill()

        cr.set_line_join(cairo.LINE_JOIN_ROUND)
        cr.set_line_cap(cairo.LINE_CAP_ROUND)
        cr.set_line_width(2.5)
        cr.move_to(*curve[0])
        for px, py in curve[1:]:
            cr.line_to(px, py)
        cr.set_source(gradient(1.0))
        cr.stroke()

        # live marker
        live_t, live_d = self._live
        if live_t is not None:
            lx = self._tx(_clamp(live_t, TEMP_MIN, TEMP_MAX))
            cr.save()
            cr.set_source_rgba(*ACCENT, 0.9)
            cr.set_line_width(1.5)
            cr.set_dash([5, 4])
            cr.move_to(lx, y0)
            cr.line_to(lx, y1)
            cr.stroke()
            cr.restore()
            if live_d is not None:
                ly = self._ty(_clamp(live_d, DUTY_MIN, DUTY_MAX))
                cr.arc(lx, ly, 9, 0, 2 * math.pi)
                cr.set_source_rgba(*ACCENT, 0.25)
                cr.fill()
                cr.arc(lx, ly, 5, 0, 2 * math.pi)
                cr.set_source_rgb(*ACCENT)
                cr.fill_preserve()
                cr.set_source_rgba(1, 1, 1, 0.9)
                cr.set_line_width(1.5)
                cr.stroke()

        # handles
        active = self._drag_index if self._drag_index is not None else self._hover
        for i, (t, d) in enumerate(pts):
            px, py = self._tx(t), self._ty(d)
            col = heat_color((t - TEMP_MIN) / (TEMP_MAX - TEMP_MIN))
            if i == active:
                cr.arc(px, py, 11, 0, 2 * math.pi)
                cr.set_source_rgba(*col, 0.28)
                cr.fill_preserve()
                cr.set_source_rgba(*col, 0.9)
                cr.set_line_width(1.5)
                cr.stroke()
            cr.arc(px, py, 7 if i == active else 6, 0, 2 * math.pi)
            cr.set_source_rgb(0.96, 0.96, 0.98)
            cr.fill_preserve()
            cr.set_source_rgb(*col)
            cr.set_line_width(2.5)
            cr.stroke()

        # tooltip for the active point
        if active is not None and self._editable and active < len(pts):
            t, d = pts[active]
            px, py = self._tx(t), self._ty(d)
            label = f"{t} °C -> {d} %"
            font = "Sans Bold 9"
            lw, lh = self._measure(area, label, font)
            bw, bh = lw + 14, lh + 8
            bx = px + 14
            if bx + bw > w - 4:
                bx = px - 14 - bw
            bx = _clamp(bx, 4, max(4, w - bw - 4))
            by = py - 14 - bh
            if by < 4:
                by = py + 14
            _rounded_rect(cr, bx, by, bw, bh, 6)
            cr.set_source_rgba(0.08, 0.08, 0.11, 0.95)
            cr.fill_preserve()
            cr.set_source_rgba(*ACCENT, 0.85)
            cr.set_line_width(1)
            cr.stroke()
            _text(area, cr, label, font, bx + 7, by + bh / 2, (0.96, 0.96, 0.98, 1.0), align="left")

        if not self._editable:
            cr.pop_group_to_source()
            cr.paint_with_alpha(0.45)


# --------------------------------------------------------------------------- #
# self-test + demo
# --------------------------------------------------------------------------- #

def _test_pure() -> None:
    # sorting
    assert sanitize_points([(70, 80), (40, 40), (55, 60)]) == [(40, 40), (55, 60), (70, 80)]
    # clamping
    assert sanitize_points([(0, 0), (200, 500)]) == [(30, 30), (89, 100)]
    # rounding / int output
    out = sanitize_points([(40.4, 50.6), (60.5, 70.2)])
    assert all(isinstance(v, int) for p in out for v in p) and out[0] == (40, 51), out
    # duty monotonic
    assert sanitize_points([(40, 80), (60, 50), (80, 90)]) == [(40, 80), (60, 80), (80, 90)]
    # spacing enforced
    assert sanitize_points([(50, 50), (51, 60)]) == [(50, 50), (53, 60)]
    assert sanitize_points([(88, 50), (89, 60)]) == [(86, 50), (89, 60)]
    assert sanitize_points([(50, 50), (50, 50), (50, 50)]) == [(50, 50), (53, 50), (56, 50)]
    # 1 point padded to 2, 0 points to defaults
    assert sanitize_points([(50, 60)]) == [(50, 60), (60, 60)]
    assert sanitize_points([(85, 60)]) == [(75, 60), (85, 60)]
    assert sanitize_points([]) == DEFAULT_POINTS
    # too many points trimmed to 8, keeping the ends
    many = [(30 + 3 * i, 30 + 5 * i) for i in range(12)]
    out = sanitize_points(many)
    assert len(out) == MAX_POINTS and out[0] == many[0] and out[-1] == many[-1]
    # junk input is ignored
    assert sanitize_points([(40, 40), ("x", 1), None, (70, 70)]) == [(40, 40), (70, 70)]
    # invariants on random-ish input
    import random
    rng = random.Random(51)
    for _ in range(500):
        raw = [(rng.uniform(-20, 140), rng.uniform(-20, 140)) for _ in range(rng.randint(0, 14))]
        res = sanitize_points(raw)
        assert MIN_POINTS <= len(res) <= MAX_POINTS
        assert res == sanitize_points(res)                      # idempotent
        for (t0, d0), (t1, d1) in zip(res, res[1:]):
            assert t1 - t0 >= MIN_TEMP_GAP and d1 >= d0
        assert all(TEMP_MIN <= t <= TEMP_MAX - 1 and DUTY_MIN <= d <= DUTY_MAX for t, d in res)
    # interpolate
    pts = [(40, 40), (60, 60), (80, 100)]
    assert interpolate(pts, 20) == 40 and interpolate(pts, 90) == 100
    assert interpolate(pts, 50) == 50 and interpolate(pts, 70) == 80
    assert interpolate(pts, 40) == 40 and interpolate(pts, 80) == 100
    print("pure functions OK")


def _test_editing() -> None:
    changes: list = []
    previews: list = []
    ed = CurveEditor([(40, 40), (60, 60), (80, 90)], changes.append, previews.append)
    ed._size = (600, 240)
    assert ed.get_points() == [(40, 40), (60, 60), (80, 90)]

    # hit testing
    px, py = ed._point_px(1)
    assert ed._hit_test(px, py) == 1
    assert ed._hit_test(px + 10, py + 9) == 1          # inside 14px
    assert ed._hit_test(px + 15, py + 15) is None
    assert ed._hit_test(2, 2) is None

    # drag clamps against neighbours

    ed.set_points([(40, 40), (60, 60), (80, 90)])
    ed._apply_drag(1, ed._tx(10), ed._ty(10))           # far left / down
    assert ed.get_points()[1] == (43, 40), ed.get_points()
    ed._apply_drag(1, ed._tx(200), ed._ty(200))         # far right / up
    assert ed.get_points()[1] == (77, 90), ed.get_points()
    ed._apply_drag(1, ed._tx(62.4), ed._ty(55.2))
    assert ed.get_points()[1] == (62, 55), ed.get_points()
    ed._apply_drag(2, ed._tx(500), ed._ty(500))          # last point to the corner
    assert ed.get_points()[2] == (89, 100)
    ed._apply_drag(0, ed._tx(-50), ed._ty(-50))
    assert ed.get_points()[0] == (30, 30)
    assert ed._apply_drag(0, ed._tx(30), ed._ty(30)) is False
    assert ed._apply_drag(9, 0, 0) is False

    # add point
    ed.set_points([(40, 40), (80, 90)])
    mx, my = ed._tx(60), ed._ty(interpolate(ed.get_points(), 60))
    assert ed._add_point_at(mx, my + 10) is not None
    assert [t for t, _ in ed.get_points()] == [40, 60, 80], ed.get_points()
    ed.set_points([(40, 40), (60, 60), (80, 90)])
    assert ed._add_point_at(ed._tx(61), ed._ty(62)) is not None      # nudged to keep 3 deg spacing
    assert [t for t, _ in ed.get_points()] == [40, 60, 63, 80], ed.get_points()
    ed.set_points([(40, 40), (43, 50), (80, 90)])
    assert ed._add_point_at(ed._tx(41), ed._ty(45)) is None          # no room between 40 and 43
    assert ed.get_points() == [(40, 40), (43, 50), (80, 90)]
    ed.set_points([(40, 40), (80, 90)])
    assert ed._add_point_at(ed._tx(50), ed._ty(100)) is None        # far from the line
    ed.set_points([(40, 40), (80, 90)])
    idx = ed._add_point_at(ed._tx(35), ed._ty(40))                  # on the flat floor before the first point
    assert idx == 0 and ed.get_points()[0][0] == 35
    ed.set_points([(40, 40), (80, 50)])
    idx = ed._add_point_at(ed._tx(60), ed._ty(51))                  # duty clamped by the right neighbour
    assert idx == 1 and ed.get_points()[1] == (60, 50), ed.get_points()
    ed.set_points([(30 + 8 * i, 40 + 5 * i) for i in range(8)])
    n = len(ed.get_points())
    assert n == MAX_POINTS and ed._add_point_at(ed._tx(45), ed._ty(interpolate(ed.get_points(), 45))) is None

    # remove point
    ed.set_points([(40, 40), (60, 60), (80, 90)])
    assert ed._remove_point(1) and ed.get_points() == [(40, 40), (80, 90)]
    assert not ed._remove_point(0) and len(ed.get_points()) == 2

    # set_points sanitises and does not fire callbacks
    changes.clear()
    previews.clear()
    ed.set_points([(70, 90), (50, 40)])
    assert ed.get_points() == [(50, 40), (70, 90)] and not changes and not previews

    # full gesture flow through the handlers
    ed.set_points([(40, 40), (60, 60), (80, 90)])
    sx, sy = ed._point_px(1)
    ed._on_drag_begin(None, sx + 3, sy - 2)
    ed._on_drag_update(None, 30.0, -20.0)
    assert previews and not changes
    ed._on_drag_update(None, 40.0, -20.0)
    ed._on_drag_end(None, 40.0, -20.0)
    assert len(changes) == 1 and changes[0] == ed.get_points() and ed.get_points()[1] != (60, 60)
    # plain click on a point: nothing fires
    n_changes = len(changes)
    sx, sy = ed._point_px(0)
    ed._on_drag_begin(None, sx, sy)
    ed._on_drag_end(None, 0.0, 0.0)
    assert len(changes) == n_changes
    # click on the line adds a point and calls on_change
    ed.set_points([(40, 40), (80, 90)])
    cx, cy = ed._tx(60), ed._ty(65)
    ed._on_drag_begin(None, cx, cy)
    ed._on_drag_end(None, 1.0, 1.0)
    assert len(ed.get_points()) == 3 and len(changes) == n_changes + 1
    # second press of that double click must not remove the new point
    ed._on_left_pressed(None, 2, cx, cy)
    assert len(ed.get_points()) == 3
    # real double click on a point removes it
    ed._on_left_pressed(None, 1, cx, cy)
    ed._on_left_pressed(None, 2, cx, cy)
    assert len(ed.get_points()) == 2 and len(changes) == n_changes + 2
    # right click removal respects MIN_POINTS
    ed._on_right_pressed(None, 1, *ed._point_px(0))
    assert len(ed.get_points()) == 2
    ed.set_points([(40, 40), (60, 60), (80, 90)])
    ed._on_right_pressed(None, 1, *ed._point_px(1))
    assert len(ed.get_points()) == 2
    # non-editable ignores everything
    ed.set_points([(40, 40), (60, 60), (80, 90)])
    ed.set_editable(False)
    before, n_changes = ed.get_points(), len(changes)
    sx, sy = ed._point_px(1)
    ed._on_drag_begin(None, sx, sy)
    ed._on_drag_update(None, 30.0, 0.0)
    ed._on_drag_end(None, 30.0, 0.0)
    ed._on_right_pressed(None, 1, sx, sy)
    ed._on_left_pressed(None, 2, sx, sy)
    assert ed.get_points() == before and len(changes) == n_changes
    ed.set_editable(True)
    ed.set_live(55.5, 60)
    ed.set_live(None, None)
    print("editing logic OK")


def _demo() -> None:
    gi.require_version("Adw", "1")
    from gi.repository import Adw, GLib

    def activate(app) -> None:
        win = Adw.ApplicationWindow(application=app, title="Curve editor demo")
        win.set_default_size(640, 420)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(12)
        box.set_margin_end(12)
        info = Gtk.Label(xalign=0, wrap=True)

        def show(prefix: str):
            def cb(pts) -> None:
                info.set_text(f"{prefix}: {pts}")
            return cb

        editor = CurveEditor([(40, 35), (55, 50), (70, 75), (80, 100)], show("changed"), show("preview"))
        editor.set_vexpand(True)
        toggle = Gtk.CheckButton(label="Editable", active=True)
        toggle.connect("toggled", lambda b: editor.set_editable(b.get_active()))
        reset = Gtk.Button(label="Reset to defaults")
        reset.connect("clicked", lambda _b: editor.set_points([(40, 35), (55, 50), (70, 75), (80, 100)]))
        row = Gtk.Box(spacing=12)
        row.append(toggle)
        row.append(reset)
        hint = Gtk.Label(
            label="Drag points · click the line to add · right/double-click a point to remove",
            xalign=0,
        )
        hint.add_css_class("dim-label")
        for child in (hint, editor, row, info):
            box.append(child)
        header = Adw.HeaderBar()
        view = Adw.ToolbarView()
        view.add_top_bar(header)
        view.set_content(box)
        win.set_content(view)

        state = {"t": 40.0, "dir": 1.0}

        def tick() -> bool:
            state["t"] += state["dir"] * 0.5
            if state["t"] > 88 or state["t"] < 38:
                state["dir"] *= -1
            editor.set_live(state["t"], round(interpolate(editor.get_points(), state["t"])))
            return True

        tick()
        GLib.timeout_add(100, tick)
        win.present()

    app = Adw.Application(application_id="org.level51.CurveEditorDemo")
    app.connect("activate", activate)
    app.run(None)


if __name__ == "__main__":
    _test_pure()
    _test_editing()
    _demo()
