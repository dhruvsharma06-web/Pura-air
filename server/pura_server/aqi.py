"""India CPCB AQI (NAQI) from PM2.5 and PM10 with continuous interpolation.

CPCB defines the index on 24 h means; we apply the bands to the latest value
and label the result basis "instant". Breakpoints are the band edges, so the
index is continuous (no gaps). The top of the Severe band is capped at 500.
"""

from __future__ import annotations

from typing import Any

# (concentration, index) knots
_PM25 = [(0.0, 0), (30.0, 50), (60.0, 100), (90.0, 200), (120.0, 300), (250.0, 400), (380.0, 500)]
_PM10 = [(0.0, 0), (50.0, 50), (100.0, 100), (250.0, 200), (350.0, 300), (430.0, 400), (510.0, 500)]

CATEGORIES = [
    (50, "Good"),
    (100, "Satisfactory"),
    (200, "Moderate"),
    (300, "Poor"),
    (400, "Very Poor"),
    (500, "Severe"),
]


def _sub_index(conc: float, knots: list[tuple[float, int]]) -> float:
    if conc <= 0:
        return 0.0
    if conc >= knots[-1][0]:
        return float(knots[-1][1])
    for (c_lo, i_lo), (c_hi, i_hi) in zip(knots, knots[1:], strict=False):
        if conc <= c_hi:
            return i_lo + (conc - c_lo) * (i_hi - i_lo) / (c_hi - c_lo)
    return float(knots[-1][1])  # pragma: no cover


def category(value: int) -> str:
    for upper, name in CATEGORIES:
        if value <= upper:
            return name
    return "Severe"


def eta_to_threshold(points: list[dict[str, Any]], current_aqi: int, alert_aqi: int) -> int | None:
    """Minutes until the median forecast path first reaches alert_aqi (linear between horizons).
    0 when already at/above it; None when not expected within the last horizon."""
    if current_aqi >= alert_aqi:
        return 0
    prev_t, prev_v = 0.0, float(current_aqi)
    for p in sorted(points, key=lambda x: x["horizon_min"]):
        t, v = float(p["horizon_min"]), float(p["aqi"])
        if v >= alert_aqi:
            return int(round(prev_t + (alert_aqi - prev_v) * (t - prev_t) / (v - prev_v)))
        prev_t, prev_v = t, v
    return None


def naqi(pm25: float, pm10: float) -> dict[str, Any]:
    s25 = _sub_index(pm25, _PM25)
    s10 = _sub_index(pm10, _PM10)
    dominant = "pm25" if s25 >= s10 else "pm10"
    value = int(max(0, min(500, int(max(s25, s10) + 0.5))))
    return {
        "value": value,
        "category": category(value),
        "dominant": dominant,
        "scale": "IN-NAQI",
        "basis": "instant",
    }
