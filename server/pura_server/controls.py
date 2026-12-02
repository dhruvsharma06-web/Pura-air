"""Control modes. Hardware: fan and mist are on/off relays."""

from __future__ import annotations

from typing import Any

from pura_server.timeutil import iso

MODES = ("SMART", "ECO", "POWER", "MANUAL")
_REASONS = {
    "ECO": "Eco mode: fan on, mist off",
    "POWER": "Power mode: fan and mist on",
    "SMART": "Smart mode on",
    "MANUAL": "Set by you",
}


def build_controls(
    mode: str,
    prev: dict[str, Any],
    fan: bool | None,
    mist: bool | None,
    now: Any,
    updated_by: str,
    reason: str | None = None,
) -> dict[str, Any]:
    """ECO = fan only, POWER = both, SMART keeps the current relays until the engine decides,
    MANUAL = the caller's fan and mist (both required)."""
    if mode == "ECO":
        f, m = True, False
    elif mode == "POWER":
        f, m = True, True
    elif mode == "MANUAL":
        if fan is None or mist is None:
            raise ValueError("fan and mist are required for MANUAL")
        f, m = fan, mist
    else:
        f, m = bool(prev.get("fan")), bool(prev.get("mist"))
    return {
        "mode": mode,
        "fan": f,
        "mist": m,
        "reason": reason or _REASONS[mode],
        "updated_at": iso(now),
        "updated_by": updated_by,
    }
