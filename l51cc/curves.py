"""Fan curves: pure helpers (no GTK, no hardware) shared by the guard process, tray, CLI and UI."""

from __future__ import annotations

TEMP_MIN, TEMP_MAX = 30, 90
DUTY_MIN, DUTY_MAX = 30, 100
MIN_GAP = 3
MIN_POINTS, MAX_POINTS = 2, 8

PRESETS: dict[str, list[tuple[int, int]]] = {
    "quiet": [(40, 30), (60, 38), (72, 55), (80, 80)],
    "balanced": [(40, 35), (55, 45), (68, 65), (78, 100)],
    "gaming": [(40, 45), (55, 60), (65, 80), (72, 100)],
}
DEFAULT_CURVE = "balanced"


def sanitize(points) -> list[tuple[int, int]]:
    """Return a valid curve: sorted, clamped, >= MIN_GAP degrees apart, duty never decreasing."""
    clean: list[tuple[int, int]] = []
    for p in points or []:
        try:
            clean.append((int(round(float(p[0]))), int(round(float(p[1])))))
        except (TypeError, ValueError, IndexError):
            continue
    clean.sort()
    if len(clean) > MAX_POINTS:
        step = (len(clean) - 1) / (MAX_POINTS - 1)
        clean = [clean[round(i * step)] for i in range(MAX_POINTS)]
    while len(clean) < MIN_POINTS:
        clean.append((clean[-1][0] + 20, DUTY_MAX) if clean else (40 + 40 * len(clean), 40 + 60 * len(clean)))
    out: list[tuple[int, int]] = []
    for t, d in clean:
        t = max(TEMP_MIN, min(TEMP_MAX - 1, t))
        d = max(DUTY_MIN, min(DUTY_MAX, d))
        if out:
            t = max(t, out[-1][0] + MIN_GAP)
            d = max(d, out[-1][1])
        out.append((t, d))
    # spacing may have pushed points past the end of the axis: pull them back
    for i in range(len(out) - 1, -1, -1):
        limit = TEMP_MAX - 1 - (len(out) - 1 - i) * MIN_GAP
        if out[i][0] > limit:
            out[i] = (limit, out[i][1])
    return out


def interpolate(points, temp: float) -> float:
    """Duty percent for a temperature: linear between points, flat outside."""
    pts = sanitize(points)
    if temp <= pts[0][0]:
        return float(pts[0][1])
    if temp >= pts[-1][0]:
        return float(pts[-1][1])
    for (t0, d0), (t1, d1) in zip(pts, pts[1:]):
        if t0 <= temp <= t1:
            return d0 + (d1 - d0) * (temp - t0) / (t1 - t0)
    return float(pts[-1][1])


def duty_for(points, temp: float, guard: float = 85.0) -> int:
    """Target duty for a temperature: the curve, but never anything below 100 % at or above `guard`."""
    if temp >= guard:
        return DUTY_MAX
    return round(interpolate(points, temp))


def next_duty(points, temp: float, applied: int | None, guard: float = 85.0) -> int | None:
    """Smoothed target: rise at once, fall slowly. Returns None when nothing should change."""
    target = duty_for(points, temp, guard)
    if applied is None:
        return target
    if target > applied:
        return target if target - applied >= 2 or target == DUTY_MAX else None
    if target < applied - 4:
        return max(target, applied - 5)    # step down gently, never faster than 5 % per tick
    return None
