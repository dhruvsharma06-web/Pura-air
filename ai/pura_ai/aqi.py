"""India CPCB National AQI bands, applied to an instant reading."""
from __future__ import annotations

import math

_INDEX = [(0, 50), (50, 100), (100, 200), (200, 300), (300, 400), (400, 500)]
_PM25 = [0, 30, 60, 90, 120, 250, 380]
_PM10 = [0, 50, 100, 250, 350, 430, 510]
_NAMES = [(50, "Good"), (100, "Satisfactory"), (200, "Moderate"),
          (300, "Poor"), (400, "Very Poor"), (500, "Severe")]


def _sub(value: float, edges: list[int]) -> float:
    value = max(0.0, value)
    for i, (lo, hi) in enumerate(_INDEX):
        if value <= edges[i + 1]:
            return lo + (hi - lo) * (value - edges[i]) / (edges[i + 1] - edges[i])
    return 500.0


def category(value: int) -> str:
    return next(name for top, name in _NAMES if value <= top)


def naqi(pm25: float, pm10: float | None = None) -> dict:
    """The higher sub-index wins. Edges are shared, so no value falls in a gap."""
    if not math.isfinite(pm25):
        raise ValueError("pm25 must be finite")
    a = _sub(pm25, _PM25)
    b = _sub(pm10, _PM10) if pm10 is not None and math.isfinite(pm10) else -1.0
    value = int(math.floor(max(a, b) + 0.5))
    return {"value": value, "category": category(value),
            "dominant": "pm25" if a >= b else "pm10"}
