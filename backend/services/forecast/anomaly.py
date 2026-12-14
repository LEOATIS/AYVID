"""Did today's close leave the band drawn from yesterday's data?

* :func:`band_score` / :func:`band_check` — realized close vs a :class:`BandPoint`:
  ``OUTSIDE_BAND`` below p05 or above p95, with a z-like severity in log space
  (distance from the median in units of the band's implied σ, so p05/p95 sit at 1.645).
* :func:`volume_spike` — today's volume vs a robust (median / MAD) baseline of the
  last 20 sessions.
* :func:`check_day` — both checks for one listing on one day, using only bars before it.
* :func:`propagation` — when a centre listing breaches, did its exposed companies breach
  too, and in which direction?
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from statistics import NormalDist, median
from typing import Any

from backend.services.forecast.bands import (
    Backend,
    Band,
    BandPoint,
    band_from_closes,
    series_until,
)

Z_P95 = NormalDist().inv_cdf(0.95)  # 1.645: where p05 / p95 sit in band units

OUTSIDE_BAND = "OUTSIDE_BAND"
VOLUME_SPIKE = "VOLUME_SPIKE"


@dataclass(frozen=True)
class Anomaly:
    kind: str  # OUTSIDE_BAND | VOLUME_SPIKE
    day: str
    severity: float  # |z| for the band, robust z for volume
    direction: str | None  # "up" | "down" for price; None for volume
    realized: float
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"kind": self.kind, "day": self.day, "severity": self.severity,
                "direction": self.direction, "realized": self.realized, "detail": self.detail}


def band_score(point: BandPoint, realized: float) -> dict[str, Any] | None:
    """z of ``realized`` against the band (log space), plus whether it is outside p05…p95."""
    if not (realized and math.isfinite(realized) and realized > 0 and point.p50 > 0 and point.p05 > 0):
        return None
    sigma = (math.log(point.p95) - math.log(point.p05)) / (2 * Z_P95)
    sigma = sigma if sigma > 1e-9 else 1e-9
    z = (math.log(realized) - math.log(point.p50)) / sigma
    outside = realized < point.p05 or realized > point.p95
    return {
        "z": round(z, 3),
        "outside": outside,
        "direction": "up" if realized > point.p50 else "down",
        "pct_from_median": round((realized / point.p50 - 1) * 100, 3),
    }


def band_check(point: BandPoint, realized: float, day: str | None = None) -> Anomaly | None:
    score = band_score(point, realized)
    if score is None or not score["outside"]:
        return None
    return Anomaly(
        kind=OUTSIDE_BAND, day=day or point.day, severity=round(abs(score["z"]), 3),
        direction=score["direction"], realized=realized,
        detail={"z": score["z"], "pct_from_median": score["pct_from_median"], "band": point.quantiles()},
    )


def volume_spike(
    history: Sequence[float | None], today: float | None, day: str, *,
    lookback: int = 20, min_obs: int = 10, min_ratio: float = 3.0, min_z: float = 3.0,
) -> Anomaly | None:
    """Flag ``today`` when it is ≥ ``min_ratio``× the median and ≥ ``min_z`` robust σ above it."""
    hist = [float(v) for v in list(history)[-lookback:] if v is not None and math.isfinite(v) and v > 0]
    if today is None or not math.isfinite(today) or today <= 0 or len(hist) < min_obs:
        return None
    logs = [math.log(v) for v in hist]
    med = median(logs)
    scale = max(1.4826 * median(abs(x - med) for x in logs), 0.05)
    z = (math.log(today) - med) / scale
    ratio = today / math.exp(med)
    if ratio < min_ratio or z < min_z:
        return None
    return Anomaly(kind=VOLUME_SPIKE, day=day, severity=round(z, 3), direction=None, realized=float(today),
                   detail={"volume": float(today), "ratio_to_median": round(ratio, 3), "median_volume": round(math.exp(med), 2),
                           "lookback": len(hist)})


@dataclass(frozen=True)
class DayCheck:
    day: str
    realized: float
    band: Band  # one-step band from bars strictly before ``day``
    score: dict[str, Any] | None
    anomalies: tuple[Anomaly, ...]

    @property
    def breached(self) -> Anomaly | None:
        return next((a for a in self.anomalies if a.kind == OUTSIDE_BAND), None)


def check_day(
    ticker: str, bars: Sequence[Mapping[str, Any]], day: str, *,
    instrument_id: str | None = None, backend: Backend | str | None = None,
) -> DayCheck | None:
    """Score the close on ``day`` against a band drawn only from bars before ``day``.

    Returns None when there is no bar on ``day`` or too little history before it.
    """
    today = next((b for b in bars if str(b["timestamp"])[:10] == day), None)
    if today is None:
        return None
    days, closes, vols = series_until(bars, before=day)
    try:
        band = band_from_closes(ticker, days, closes, 1, instrument_id=instrument_id, backend=backend)
    except ValueError:
        return None
    point = band.points[0]  # next session after the last context bar, whatever the calendar says
    realized = float(today["close"])
    anomalies: list[Anomaly] = []
    hit = band_check(point, realized, day)
    if hit:
        anomalies.append(hit)
    spike = volume_spike(vols, today.get("volume"), day)
    if spike:
        anomalies.append(spike)
    return DayCheck(day=day, realized=realized, band=band, score=band_score(point, realized),
                    anomalies=tuple(anomalies))


PeerCheck = Callable[[dict[str, Any]], DayCheck | None]


def propagation(center: Anomaly, peers: Sequence[dict[str, Any]], check: PeerCheck) -> list[dict[str, Any]]:
    """For each exposed peer: BREACHED / INSIDE / NO_DATA on the centre's day, with its z.

    ``same_direction`` marks peers that broke their band the same way the centre did.
    """
    out: list[dict[str, Any]] = []
    for peer in peers:
        row = {"ticker": peer.get("ticker"), "instrument_id": peer.get("instrument_id"),
               "role": peer.get("role"), "status": "NO_DATA", "z": None, "direction": None,
               "same_direction": False}
        res = check(peer) if peer.get("instrument_id") else None
        if res is not None and res.score is not None:
            row["z"] = res.score["z"]
            row["direction"] = res.score["direction"]
            row["status"] = "BREACHED" if res.score["outside"] else "INSIDE"
            row["same_direction"] = row["status"] == "BREACHED" and row["direction"] == center.direction
        out.append(row)
    return out
