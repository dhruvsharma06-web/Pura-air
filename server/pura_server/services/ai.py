"""AI adapter: AiEngine protocol, mock engine, pura_ai wrapper and a safe async runner."""

from __future__ import annotations

import asyncio
import logging
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any, Protocol

from pydantic import ValidationError

from pura_server import aqi as aqi_mod
from pura_server.models import AqiOut, CauseOut, ForecastOut
from pura_server.timeutil import iso

log = logging.getLogger("pura.ai")


class AiEngine(Protocol):
    @property
    def version(self) -> dict[str, str]: ...

    def infer(self, history: list[dict[str, Any]], now: datetime, alert_aqi: int = 150) -> dict[str, Any]: ...

    def decide(self, snapshot_parts: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]: ...


class MockAiEngine:
    """Deterministic stand-in. Every output carries model_version "mock"."""

    @property
    def version(self) -> dict[str, str]:
        return {"forecast": "mock", "cause": "mock"}

    def infer(self, history: list[dict[str, Any]], now: datetime, alert_aqi: int = 150) -> dict[str, Any]:
        last = history[-1]
        out: dict[str, Any] = {"aqi": aqi_mod.naqi(last["pm25"], last["pm10"]), "forecast": None, "cause": None}
        if len(history) < 3:
            return out
        base = history[max(0, len(history) - 6)]
        slope = (last["pm25"] - base["pm25"]) / max(1.0, (last["ts"] - base["ts"]).total_seconds() / 60.0)
        trend = "rising" if slope > 0.5 else "falling" if slope < -0.5 else "steady"
        points = []
        for h in (10, 30, 60):
            mid = max(0.0, last["pm25"])  # persistence: the mock never extrapolates
            low, high = mid * 0.8, mid * 1.2
            points.append(
                {
                    "horizon_min": h,
                    "pm25": round(mid, 1),
                    "pm25_low": round(low, 1),
                    "pm25_high": round(high, 1),
                    "aqi": aqi_mod.naqi(mid, last["pm10"])["value"],
                }
            )
        out["forecast"] = {
            "generated_at": iso(now),
            "model_version": "mock",
            "trained_on": "mock persistence, not a trained model",
            "trend": trend,
            "threshold": {
                "aqi": alert_aqi,
                "eta_min": aqi_mod.eta_to_threshold(points, out["aqi"]["value"], alert_aqi),
            },
            "points": points,
        }
        out["cause"] = {
            "label": "normal",
            "confidence": 0.5,
            "uncertain": True,
            "model_version": "mock",
            "probabilities": {"normal": 0.5, "cooking": 0.125, "smoke": 0.125, "dust": 0.125, "outdoor": 0.125},
            "explanation": "Mock model: no real cause analysis",
        }
        return out

    def decide(self, snapshot_parts: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
        aqi = (snapshot_parts.get("aqi") or {}).get("value", 0)
        fc = snapshot_parts.get("forecast")
        rising = bool(fc and fc.get("trend") == "rising")
        fan = aqi > 50 or (aqi > 35 and rising)
        return {"fan": fan, "mist": aqi > 200, "reason": f"Mock rules: AQI {aqi}"}


class PuraAiEngine:
    """Wraps pura_ai.runtime.Engine. The package lives in ../ai and is imported lazily."""

    def __init__(self, models_dir: str) -> None:
        ai_root = Path(__file__).resolve().parents[3] / "ai"
        if str(ai_root) not in sys.path:
            sys.path.insert(0, str(ai_root))
        from pura_ai.runtime import Engine  # type: ignore[import-not-found,unused-ignore]

        self._engine = Engine.load(models_dir)

    @property
    def version(self) -> dict[str, str]:
        v = self._engine.version
        return {"forecast": str(v.get("forecast")), "cause": str(v.get("cause"))}

    def infer(self, history: list[dict[str, Any]], now: datetime, alert_aqi: int = 150) -> dict[str, Any]:
        out: dict[str, Any] = self._engine.infer(history, now, alert_aqi=alert_aqi)
        return out

    def decide(self, snapshot_parts: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any]:
        out: dict[str, Any] = self._engine.decide(snapshot_parts, previous)
        return out


def _plain(obj: Any) -> Any:
    if isinstance(obj, datetime):
        return iso(obj)
    if isinstance(obj, dict):
        return {k: _plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_plain(v) for v in obj]
    return obj


def _validate(model: Any, data: Any) -> dict[str, Any] | None:
    if data is None:
        return None
    try:
        dumped: dict[str, Any] = model.model_validate(_plain(data)).model_dump()
        return dumped
    except ValidationError:
        log.warning("ai output rejected", extra={"model": model.__name__})
        return None


class AiService:
    """Runs the engine in a thread pool with a timeout so the event loop never blocks."""

    def __init__(self, engine: AiEngine | None, timeout_s: float, workers: int = 4) -> None:
        self.engine = engine
        self.timeout_s = timeout_s
        self._pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="ai")
        self._max_inflight = workers * 2
        self._inflight = 0

    def versions(self) -> dict[str, str | None]:
        if self.engine is None:
            return {"forecast": None, "cause": None}
        try:
            v = self.engine.version
            return {"forecast": v.get("forecast"), "cause": v.get("cause")}
        except Exception:
            return {"forecast": None, "cause": None}

    async def _run(self, fn: Any, *args: Any) -> Any:
        if self.engine is None or self._inflight >= self._max_inflight:
            raise RuntimeError("ai unavailable")
        loop = asyncio.get_running_loop()
        self._inflight += 1
        fut = loop.run_in_executor(self._pool, fn, *args)
        fut.add_done_callback(lambda _f: self._dec())
        return await asyncio.wait_for(asyncio.shield(fut), timeout=self.timeout_s)

    def _dec(self) -> None:
        self._inflight -= 1

    async def infer(self, history: list[dict[str, Any]], now: datetime, alert_aqi: int = 150) -> dict[str, Any] | None:
        """Returns {"aqi","forecast","cause"} (each validated or None), or None if the engine failed."""
        if self.engine is None or not history:
            return None
        try:
            raw = await self._run(partial(self.engine.infer, alert_aqi=alert_aqi), history, now)
        except Exception as exc:
            log.warning("ai infer failed", extra={"error": type(exc).__name__})
            return None
        if not isinstance(raw, dict):
            return None
        aqi = _validate(AqiOut, raw.get("aqi"))
        fc = _plain(raw.get("forecast"))
        if isinstance(fc, dict) and "threshold" not in fc and isinstance(fc.get("points"), list):
            try:  # engine did not supply it: derive from the median path
                cur = (aqi or {}).get("value", 0)
                fc["threshold"] = {"aqi": alert_aqi, "eta_min": aqi_mod.eta_to_threshold(fc["points"], cur, alert_aqi)}
            except (KeyError, TypeError):
                pass
        return {
            "aqi": aqi,
            "forecast": _validate(ForecastOut, fc),
            "cause": _validate(CauseOut, raw.get("cause")),
        }

    async def decide(self, parts: dict[str, Any], previous: dict[str, Any]) -> dict[str, Any] | None:
        if self.engine is None:
            return None
        try:
            raw = await self._run(self.engine.decide, _plain(parts), dict(previous))
            fan, mist = raw["fan"], raw["mist"]
            if not isinstance(fan, bool) or not isinstance(mist, bool):
                raise ValueError("bad decision")
            return {"fan": fan, "mist": mist, "reason": str(raw.get("reason") or "")[:120]}
        except Exception as exc:
            log.warning("ai decide failed", extra={"error": type(exc).__name__})
            return None

    def shutdown(self) -> None:
        self._pool.shutdown(wait=False, cancel_futures=True)
