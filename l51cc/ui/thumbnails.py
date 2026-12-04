"""Selectable effect tiles with a small live preview of each keyboard animation (GTK4 + cairo).

Every `EffectTile` is a toggle button holding a miniature keyboard strip (3 rows of keys) with the
effect applied, plus a caption. All tiles are driven by one shared `ThumbnailClock` (~30 fps) that
only runs while the Keyboard page is visible, and each tile only repaints when its frame changed
(a static colour never repaints). Frames are a pure function of time, so `set_reduce_motion(True)`
can simply render one representative frame per effect.
"""

from __future__ import annotations

import colorsys
import math
import random
import weakref
from typing import NamedTuple, Optional

import cairo
import gi

gi.require_version("Gtk", "4.0")
from gi.repository import GLib, Gtk  # noqa: E402

COLS = 12
ROWS = 3
FPS_INTERVAL_MS = 33          # ~30 fps
TWO_PI = 2 * math.pi

# Static "representative frame" time for every effect (used with reduced motion, and before the
# clock has ticked for the first time).
STATIC_T = {
    "none": 0.0,
    "breathing": 1.6,
    "rainbow": 0.0,
    "rainbow-breathing": 1.0,
    "blink": 0.2,
    "random": 0.0,
    "music": 0.06,
    "music-pulse": 0.06,
    "reactive": 0.3,
    "reactive-pulse": 0.3,
}
MUSIC_KEYS = ("music", "music-pulse")
REACTIVE_KEYS = ("reactive", "reactive-pulse")

BREATH_S = 3.2
BLINK_S = 1.2
RAINBOW_S = 6.0
RAINBOW_BREATH_S = 8.0       # hue cycle; the brightness breathes 4x per cycle like the real effect
RANDOM_STEP_S = 1.1
RANDOM_FADE_S = 0.2
RANDOM_STATIC_HUE = 0.45
RIPPLE_EVERY_S = 1.2
RIPPLE_LIFE_S = 0.95
BEAT_SLOT_S = 0.25
BEAT_HITS = (1, 0, 1, 0, 1, 0, 0, 1)   # a lazy 4/4-ish groove, one slot = BEAT_SLOT_S
BEAT_DECAY_S = 0.16
EQ_BARS = 7

_HIT_PREFIX = [sum(BEAT_HITS[: i + 1]) for i in range(len(BEAT_HITS))]
_HITS_PER_CYCLE = sum(BEAT_HITS)

# hue -> (r, g, b) lookup so the 30 fps path never calls colorsys
HUE_STEPS = 256
_HUE_F = [colorsys.hsv_to_rgb(i / HUE_STEPS, 1.0, 1.0) for i in range(HUE_STEPS)]
_HUE_I = [tuple(round(c * 255) for c in rgb) for rgb in _HUE_F]
_COL_HUE_OFFSET = [0.9 * c / COLS for c in range(COLS)]

# rows of (first column, column span); the last row has a space bar
_ROW_LAYOUT = [
    [(c, 1) for c in range(COLS)],
    [(c, 1) for c in range(COLS)],
    [(0, 1), (1, 1), (2, 1), (3, 6), (9, 1), (10, 1), (11, 1)],
]

_reduce_motion = False


class _Frame(NamedTuple):
    rgb: Optional[tuple]      # single colour (ints 0..255), or None when `hues` is used
    hues: Optional[tuple]     # per-column hue index (0..HUE_STEPS-1) for travelling rainbows
    lvl: float                # 0..1 lit level of the keys
    bars: Optional[tuple]     # equaliser bar heights 0..1
    ripple: Optional[tuple]   # (key index, age seconds)


def _rounded_rect(cr, x: float, y: float, w: float, h: float, r: float) -> None:
    r = min(r, w / 2, h / 2)
    cr.new_sub_path()
    cr.arc(x + w - r, y + r, r, -math.pi / 2, 0)
    cr.arc(x + w - r, y + h - r, r, 0, math.pi / 2)
    cr.arc(x + r, y + h - r, r, math.pi / 2, math.pi)
    cr.arc(x + r, y + r, r, math.pi, 3 * math.pi / 2)
    cr.close_path()


def _breath(t: float, period: float) -> float:
    return 0.05 + 0.95 * (0.5 - 0.5 * math.cos(TWO_PI * t / period))


def _mix_white(rgb: tuple, k: float) -> tuple:
    return tuple(c + (1.0 - c) * k for c in rgb)


def _unit_glow() -> cairo.Pattern:
    """Radial alpha falloff of radius 1 (only used while baking a tile's glow mask)."""
    p = cairo.RadialGradient(0, 0, 0, 0, 0, 1)
    p.add_color_stop_rgba(0.0, 0, 0, 0, 1.0)
    p.add_color_stop_rgba(0.55, 0, 0, 0, 0.45)
    p.add_color_stop_rgba(1.0, 0, 0, 0, 0.0)
    return p


def _hue_gradient(hues: tuple, g: "_Geometry", alpha: float) -> cairo.LinearGradient:
    """Horizontal gradient through the per-column hues (travelling rainbow)."""
    grad = cairo.LinearGradient(0, 0, g.w, 0)
    for c in range(0, COLS, 2):
        hr, hg, hb = _HUE_F[hues[c]]
        grad.add_color_stop_rgba(g.col_x[c] / g.w, hr, hg, hb, alpha)
    hr, hg, hb = _HUE_F[hues[COLS - 1]]
    grad.add_color_stop_rgba(g.col_x[COLS - 1] / g.w, hr, hg, hb, alpha)
    return grad


class _Geometry:
    """Everything that only depends on the widget size, built once per size."""

    def __init__(self, w: int, h: int, badge: bool) -> None:
        self.w, self.h = w, h
        self.scale = 0
        self.base = self.lit = None
        scratch = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))

        def grab(builder) -> cairo.Path:
            scratch.new_path()
            builder()
            path = scratch.copy_path()
            scratch.new_path()
            return path

        self.outline = grab(lambda: _rounded_rect(scratch, 0, 0, w, h, 12))
        self.border = grab(lambda: _rounded_rect(scratch, 0.5, 0.5, w - 1, h - 1, 11.5))

        padx, pady, gap = 7.0, 8.0, 2.5
        kw = (w - 2 * padx - gap * (COLS - 1)) / COLS
        kh = (h - 2 * pady - gap * (ROWS - 1)) / ROWS
        self.rects: list[tuple[float, float, float, float]] = []

        for ri, row in enumerate(_ROW_LAYOUT):
            y = pady + ri * (kh + gap)
            for start, span in row:
                x = padx + start * (kw + gap)
                self.rects.append((x, y, span * kw + (span - 1) * gap, kh))

        self.centers = [(x + kw_ / 2, y + kh_ / 2) for x, y, kw_, kh_ in self.rects]
        self.col_x = [padx + (c + 0.5) * (kw + gap) - gap / 2 for c in range(COLS)]

        def keys() -> None:
            for x, y, kw_, kh_ in self.rects:
                _rounded_rect(scratch, x, y, kw_, kh_, 2.6)

        self.keys = grab(keys)

        inset = 0.8

        def rims() -> None:
            for x, y, kw_, kh_ in self.rects:
                _rounded_rect(scratch, x + inset, y + inset, kw_ - 2 * inset, kh_ - 2 * inset, 2.0)

        self.rims = grab(rims)

        # equaliser bars live along the bottom edge
        self.bar_slot = (w - 2 * padx) / EQ_BARS
        self.bar_x0 = padx
        self.bar_floor = h - pady + 1
        self.bar_max = (h - 2 * pady) * 0.8

        # glow ellipse
        self.glow = (w / 2, h / 2, w * 0.62, h * 0.95)

        self.badge = (
            grab(lambda: _rounded_rect(scratch, w - 4 - 20, 4, 20, 16, 8)) if badge else None
        )
        self.ripple_speed = w * 0.6

    def bake(self, scale: int) -> None:
        """Pre-render everything that never changes, so a frame is two blits plus the extras.

        base: dark rounded chassis, dark key caps and a faint border (ARGB)
        lit:  alpha mask holding the soft glow and the lit key rims/tint; painted with the effect
              colour at an alpha that follows the effect's brightness
        """
        self.scale = scale
        pw, ph = self.w * scale, self.h * scale

        def surface(fmt) -> tuple:
            surf = cairo.ImageSurface(fmt, pw, ph)
            surf.set_device_scale(scale, scale)
            return surf, cairo.Context(surf)

        self.base, ctx = surface(cairo.FORMAT_ARGB32)
        ctx.append_path(self.outline)
        ctx.set_source_rgb(0.055, 0.055, 0.085)
        ctx.fill()
        ctx.append_path(self.keys)
        ctx.set_source_rgb(0.14, 0.14, 0.18)
        ctx.fill()
        ctx.append_path(self.border)
        ctx.set_source_rgba(1, 1, 1, 0.13)
        ctx.set_line_width(1)
        ctx.stroke()

        self.lit, ctx = surface(cairo.FORMAT_A8)
        ctx.save()
        ctx.append_path(self.outline)
        ctx.clip()
        ctx.set_source_rgba(0, 0, 0, 0.45)
        gcx, gcy, gsx, gsy = self.glow
        ctx.translate(gcx, gcy)
        ctx.scale(gsx, gsy)
        ctx.mask(_unit_glow())
        ctx.restore()
        ctx.append_path(self.rims)
        ctx.set_source_rgba(0, 0, 0, 0.4)
        ctx.fill_preserve()
        ctx.set_source_rgba(0, 0, 0, 1)
        ctx.set_line_width(1.3)
        ctx.stroke()


class EffectTile(Gtk.ToggleButton):
    """Toggle tile: animated preview of one keyboard effect above its caption."""

    def __init__(self, key: str, label: str) -> None:
        super().__init__()
        self.key = key
        self.add_css_class("effect-tile")
        self._user = (124, 92, 255)
        self._bscale = 1.0
        self._geom: Optional[_Geometry] = None
        self._geom_size = (0, 0)
        self._animated = False
        self._t = STATIC_T.get(key, 0.0)
        self._badge = key in MUSIC_KEYS or key in REACTIVE_KEYS
        # per-effect memo for the "random" and "reactive" effects
        self._rnd_step = -1
        self._rnd_prev = self._rnd_cur = int(RANDOM_STATIC_HUE * HUE_STEPS)
        self._press_n = -1
        self._press_key = 0
        self._press_hue = 0

        self._preview = Gtk.DrawingArea()
        self._preview.set_content_width(150)
        self._preview.set_content_height(70)
        self._preview.set_hexpand(True)
        # weak reference: a bound method would form a C-side cycle that keeps the tile alive forever
        me = weakref.ref(self)
        self._preview.set_draw_func(lambda area, cr, w, h: me() and me()._draw(area, cr, w, h))

        overlay = Gtk.Overlay()
        overlay.set_child(self._preview)
        if self._badge:
            name = "l51-music-symbolic" if key in MUSIC_KEYS else "l51-keys-symbolic"
            icon = Gtk.Image.new_from_icon_name(name)
            icon.set_pixel_size(12)
            icon.set_halign(Gtk.Align.END)
            icon.set_valign(Gtk.Align.START)
            icon.set_margin_top(6)
            icon.set_margin_end(8)
            icon.set_opacity(0.9)
            icon.set_can_target(False)
            icon.add_css_class("effect-tile-badge")
            overlay.add_overlay(icon)

        caption = Gtk.Label(label=label)
        caption.add_css_class("effect-tile-label")
        caption.set_ellipsize(3)  # Pango.EllipsizeMode.END
        caption.set_tooltip_text(label)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.append(overlay)
        box.append(caption)
        self.set_child(box)

        self._frame = self._compute(self._t, True)
        ThumbnailClock.register(self)

    # ---- public API ------------------------------------------------------------------------

    def set_color(self, rgb: tuple[int, int, int]) -> None:
        user = tuple(max(0, min(255, int(c))) for c in rgb)
        if user != self._user:
            self._user = user
            self._refresh()

    def set_brightness(self, frac: float) -> None:
        # keep a floor so a dim keyboard still gives a legible preview
        scale = 0.15 + 0.85 * max(0.0, min(1.0, float(frac)))
        if abs(scale - self._bscale) > 1e-6:
            self._bscale = scale
            self._refresh()

    # ---- frame computation -----------------------------------------------------------------

    def _refresh(self) -> None:
        """Recompute with the last used time after a colour/brightness change."""
        self._set_frame(self._compute(self._t, not self._animated))

    def _show_static(self) -> None:
        self._animated = False
        self._t = STATIC_T.get(self.key, 0.0)
        self._set_frame(self._compute(self._t, True))

    def _tick(self, t: float) -> None:
        self._animated = True
        self._t = t
        self._set_frame(self._compute(t, False))

    def _set_frame(self, frame: _Frame) -> None:
        if frame != self._frame:
            self._frame = frame
            self._preview.queue_draw()

    def _compute(self, t: float, static: bool) -> _Frame:
        key = self.key
        rgb: Optional[tuple] = self._user
        hues = bars = ripple = None
        lvl = 1.0

        if key == "breathing":
            lvl = _breath(t, BREATH_S)
        elif key == "rainbow" or key == "rainbow-breathing":
            period = RAINBOW_S if key == "rainbow" else RAINBOW_BREATH_S
            ph = t / period
            hues = tuple(int(((off - ph) % 1.0) * HUE_STEPS) & (HUE_STEPS - 2) for off in _COL_HUE_OFFSET)
            rgb = None
            if key == "rainbow-breathing":
                lvl = _breath(t, RAINBOW_BREATH_S / 4)
        elif key == "blink":
            lvl = 1.0 if (t % BLINK_S) < BLINK_S / 2 else 0.0
        elif key == "random":
            rgb = self._random_color(t, static)
        elif key in MUSIC_KEYS:
            env, hue = self._beat(t)
            lvl = 0.10 + 0.90 * env
            if key == "music":
                rgb = _HUE_I[int(hue * HUE_STEPS) & (HUE_STEPS - 1)]
            bars = tuple(
                round(
                    min(1.0, 0.10 + 0.9 * min(1.0, 0.25 * n + env * (0.55 + 0.45 * n))) * 20
                ) / 20
                for n in (0.5 + 0.5 * math.sin(t * (4.0 + 1.3 * i) + i * 1.7) for i in range(EQ_BARS))
            )
        elif key in REACTIVE_KEYS:
            lvl, rgb, ripple = self._reactive(t, static)

        lvl = round(lvl * self._bscale * 32) / 32
        return _Frame(rgb, hues, lvl, bars, ripple)

    def _random_color(self, t: float, static: bool) -> tuple:
        if static:
            return _HUE_I[int(RANDOM_STATIC_HUE * HUE_STEPS)]
        step = int(t / RANDOM_STEP_S)
        if step != self._rnd_step:
            self._rnd_step = step
            self._rnd_prev = self._rnd_cur
            while True:   # new hue, visibly different from the last one
                cand = random.randrange(HUE_STEPS)
                d = abs(cand - self._rnd_prev)
                if min(d, HUE_STEPS - d) > HUE_STEPS // 6:
                    break
            self._rnd_cur = cand
        k = min(1.0, (t - step * RANDOM_STEP_S) / RANDOM_FADE_S)
        k = k * k * (3 - 2 * k)
        a, b = _HUE_I[self._rnd_prev], _HUE_I[self._rnd_cur]
        return (round(a[0] + (b[0] - a[0]) * k), round(a[1] + (b[1] - a[1]) * k), round(a[2] + (b[2] - a[2]) * k))

    @staticmethod
    def _beat(t: float) -> tuple[float, float]:
        """(flash envelope 0..1, hue 0..1) of a looping beat pattern, as a pure function of t."""
        slot = int(t / BEAT_SLOT_S)
        last = slot
        while not BEAT_HITS[last % len(BEAT_HITS)]:
            last -= 1
        env = math.exp(-(t - last * BEAT_SLOT_S) / BEAT_DECAY_S)
        cyc, pos = divmod(last, len(BEAT_HITS))
        count = cyc * _HITS_PER_CYCLE + _HIT_PREFIX[pos]
        return env, (0.05 + count * 0.137) % 1.0

    def _reactive(self, t: float, static: bool) -> tuple[float, tuple, tuple]:
        geom = self._geometry_or_default()
        n = int(t / RIPPLE_EVERY_S)
        if static:
            idx = 8   # a key in the top row, right of centre
            hue = int(0.85 * (geom.centers[idx][0] / geom.w) * HUE_STEPS)
        else:
            if n != self._press_n:
                self._press_n = n
                self._press_key = random.randrange(len(geom.rects))
                self._press_hue = int(0.85 * (geom.centers[self._press_key][0] / geom.w) * HUE_STEPS)
            idx, hue = self._press_key, self._press_hue
        age = t - n * RIPPLE_EVERY_S
        env = math.exp(-age / 0.28)
        rgb = self._user if self.key == "reactive-pulse" else _HUE_I[hue & (HUE_STEPS - 1)]
        ripple = (idx, round(age, 2)) if age < RIPPLE_LIFE_S else None
        return 0.08 + 0.92 * env, rgb, ripple

    def _geometry_or_default(self) -> _Geometry:
        if self._geom is None:
            self._geom_size = (150, 70)
            self._geom = _Geometry(150, 70, self._badge)
        return self._geom

    # ---- drawing ---------------------------------------------------------------------------

    def _draw(self, area, cr, w: int, h: int) -> None:
        scale = max(1, area.get_scale_factor())
        if self._geom is None or self._geom_size != (w, h):
            self._geom = _Geometry(w, h, self._badge)
            self._geom_size = (w, h)
        g = self._geom
        if g.scale != scale:
            g.bake(scale)
        f = self._frame

        # one opaque blit for chassis + caps + border, one coloured mask for glow + lit rims
        cr.set_source_surface(g.base, 0, 0)
        cr.paint()
        alpha = 0.15 + 0.85 * f.lvl
        if f.hues is None:
            r, gr, b = (c / 255 for c in f.rgb)
            cr.set_source_rgba(r, gr, b, alpha)
        else:
            r = gr = b = 1.0
            cr.set_source(_hue_gradient(f.hues, g, alpha))
        cr.mask_surface(g.lit, 0, 0)

        if f.bars is not None or f.ripple is not None or g.badge is not None:
            cr.rectangle(3, 3, w - 6, h - 6)   # a rect clip is far cheaper than the rounded outline
            cr.clip()
            if f.bars is not None:
                self._draw_bars(cr, g, f, r, gr, b)
            if f.ripple is not None:
                self._draw_ripple(cr, g, f, r, gr, b)
            if g.badge is not None:
                cr.append_path(g.badge)
                cr.set_source_rgba(0.03, 0.03, 0.05, 0.8)
                cr.fill()
            cr.reset_clip()


    @staticmethod
    def _draw_bars(cr, g: _Geometry, f: _Frame, r: float, gr: float, b: float) -> None:
        mr, mg, mb = _mix_white((r, gr, b), 0.35)
        bw = g.bar_slot * 0.62
        off = (g.bar_slot - bw) / 2
        for i, v in enumerate(f.bars):
            bh = max(2.0, v * g.bar_max)
            cr.rectangle(g.bar_x0 + i * g.bar_slot + off, g.bar_floor - bh, bw, bh)
        cr.set_source_rgba(mr, mg, mb, 0.55)
        cr.fill()

    @staticmethod
    def _draw_ripple(cr, g: _Geometry, f: _Frame, r: float, gr: float, b: float) -> None:
        idx, age = f.ripple
        fade = max(0.0, 1.0 - age / RIPPLE_LIFE_S)
        if fade <= 0:
            return
        cx, cy = g.centers[idx]
        mr, mg, mb = _mix_white((r, gr, b), 0.4)
        # the pressed key flashes
        x, y, kw, kh = g.rects[idx]
        _rounded_rect(cr, x, y, kw, kh, 2.6)
        cr.set_source_rgba(mr, mg, mb, 0.85 * math.exp(-age / 0.2))
        cr.fill()
        radius = 4 + age * g.ripple_speed
        cr.arc(cx, cy, radius, 0, TWO_PI)
        cr.set_source_rgba(r, gr, b, 0.22 * fade)
        cr.fill_preserve()
        cr.set_source_rgba(mr, mg, mb, 0.95 * fade)
        cr.set_line_width(2.5)
        cr.stroke()


class ThumbnailClock:
    """One shared ~30 fps timer for every registered tile (weak references only)."""

    _refs: list = []
    _running = False
    _source = 0
    _t0 = 0.0

    @staticmethod
    def register(tile: EffectTile) -> None:
        ThumbnailClock._refs.append(weakref.ref(tile))
        ThumbnailClock._sync()

    @staticmethod
    def set_running(running: bool) -> None:
        ThumbnailClock._running = bool(running)
        ThumbnailClock._sync()

    @staticmethod
    def _tiles() -> list:
        alive = []
        refs = []
        for ref in ThumbnailClock._refs:
            tile = ref()
            if tile is not None:
                alive.append(tile)
                refs.append(ref)
        ThumbnailClock._refs = refs
        return alive

    @staticmethod
    def _now() -> float:
        return GLib.get_monotonic_time() / 1e6

    @staticmethod
    def _sync() -> None:
        want = ThumbnailClock._running and not _reduce_motion and bool(ThumbnailClock._tiles())
        if want and not ThumbnailClock._source:
            ThumbnailClock._t0 = ThumbnailClock._now()
            ThumbnailClock._source = GLib.timeout_add(FPS_INTERVAL_MS, ThumbnailClock._on_tick)
        elif not want and ThumbnailClock._source:
            GLib.source_remove(ThumbnailClock._source)
            ThumbnailClock._source = 0

    @staticmethod
    def _on_tick() -> bool:
        tiles = ThumbnailClock._tiles()
        if not tiles or not ThumbnailClock._running or _reduce_motion:
            ThumbnailClock._source = 0
            return False
        t = ThumbnailClock._now() - ThumbnailClock._t0
        for tile in tiles:
            if tile.get_mapped():
                tile._tick(t)
        return True


def set_reduce_motion(enabled: bool) -> None:
    """When enabled every tile shows one static representative frame and the clock stops."""
    global _reduce_motion
    _reduce_motion = bool(enabled)
    if _reduce_motion:
        for tile in ThumbnailClock._tiles():
            tile._show_static()
    ThumbnailClock._sync()
