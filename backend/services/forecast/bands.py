"""Expected-path quantile bands for a listing's daily close.

``expected_path(ticker, horizon_days=20, as_of=None)`` returns a :class:`Band`: for
each of the next ``horizon_days`` trading days, the 5th / 25th / 50th / 75th / 95th
percentile of the close, built only from bars on or before ``as_of``.

Three backends sit behind one interface (``AYVID_FORECAST_BACKEND`` = ``auto`` |
``timesfm`` | ``bigquery`` | ``baseline``; ``auto`` tries them in that order):

* ``timesfm``  — Google's TimesFM 2.5 (``google/timesfm-2.5-200m-pytorch``,
  Apache-2.0) via the optional ``timesfm`` package (``pip install -e ".[forecast]"``),
  loaded lazily once per process on CPU. TimesFM 3.0 weights are non-commercial and
  are never loaded here.
* ``bigquery`` — BigQuery ``AI.FORECAST`` (the commercial route to newer TimesFM
  models). Needs ``google-cloud-bigquery`` and ``AYVID_FORECAST_BQ_PROJECT``.
* ``baseline`` — dependency-free: zero drift, EWMA (λ=0.94) volatility of daily log
  returns, Gaussian quantiles widening with √h. Always available, and the fallback
  whenever another backend is missing or fails.

Future days are weekdays after the last bar (exchange holidays are not modelled). The
basis is the close as ``research_prices.merged_bars`` serves it.
"""

from __future__ import annotations

import importlib.util
import logging
import math
import os
import re
import threading
from collections import OrderedDict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from statistics import NormalDist
from typing import Any, Protocol

from backend.services.forecast.data import BarsFn, default_bars, open_store, resolve_instrument
from backend.services.research_store import ResearchStore

log = logging.getLogger("ayvid.forecast.bands")

QUANTILES: tuple[float, ...] = (0.05, 0.25, 0.5, 0.75, 0.95)
QKEYS: tuple[str, ...] = ("p05", "p25", "p50", "p75", "p95")
MIN_CONTEXT = 30  # closes needed before any backend will draw a band
DEFAULT_HORIZON = 20
MAX_HORIZON = 120
BACKEND_ENV = "AYVID_FORECAST_BACKEND"
BACKEND_NAMES = ("auto", "timesfm", "bigquery", "baseline")

_N = NormalDist()


# ── result types ──────────────────────────────────────────────────────
@dataclass(frozen=True)
class BandPoint:
    day: str
    step: int  # 1 = next trading day after as_of
    p05: float
    p25: float
    p50: float
    p75: float
    p95: float

    def quantiles(self) -> dict[str, float]:
        return {k: getattr(self, k) for k in QKEYS}

    def log_returns(self, base: float) -> dict[str, float]:
        """Cumulative log return from ``base`` (the last close) to each quantile."""
        return {k: round(math.log(v / base), 6) for k, v in self.quantiles().items() if v > 0 and base > 0}


@dataclass(frozen=True)
class Band:
    ticker: str
    instrument_id: str | None
    as_of: str  # last bar used as context
    last_close: float
    horizon_days: int
    points: tuple[BandPoint, ...]
    backend: str
    model: str
    model_version: str
    context_length: int
    generated_at: str
    basis: str = "close"
    notes: tuple[str, ...] = field(default_factory=tuple)

    def for_day(self, day: str) -> BandPoint | None:
        return next((p for p in self.points if p.day == day), None)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker, "instrument_id": self.instrument_id, "as_of": self.as_of,
            "last_close": self.last_close, "horizon_days": self.horizon_days, "basis": self.basis,
            "quantiles": list(QKEYS),
            "points": [{"day": p.day, "step": p.step, **p.quantiles(),
                        "log_return": p.log_returns(self.last_close)} for p in self.points],
            "model": {"backend": self.backend, "name": self.model, "version": self.model_version,
                      "context_length": self.context_length},
            "generated_at": self.generated_at, "notes": list(self.notes),
        }


@dataclass(frozen=True)
class ModelInfo:
    model: str
    version: str
    context_length: int


Rows = list[dict[float, float]]  # one {quantile: close} per future step


class Backend(Protocol):
    name: str

    def available(self) -> bool: ...

    def forecast(self, closes: Sequence[float], horizon: int) -> tuple[Rows, ModelInfo]: ...


# ── quantile helpers ──────────────────────────────────────────────────
def quantiles_from_levels(levels: Mapping[float, float], targets: Sequence[float] = QUANTILES) -> dict[float, float]:
    """Read ``targets`` off a set of known quantile levels.

    Interpolates linearly in normal-score space (and in log space when every value is
    positive, so price bands stay positive and skewed like prices). Targets outside the
    known range — p05/p95 from TimesFM's 10th…90th deciles — are extrapolated along the
    ray from the median, i.e. assuming the tail keeps the same scale per unit of z.
    Output is forced monotone.
    """
    known = sorted((q, v) for q, v in levels.items() if 0 < q < 1 and math.isfinite(v))
    if not known:
        raise ValueError("no finite quantile levels")
    use_log = all(v > 0 for _, v in known)
    pts = [(_N.inv_cdf(q), math.log(v) if use_log else v) for q, v in known]
    z_mid, v_mid = _median_point(pts)
    out: dict[float, float] = {}
    for q in targets:
        z = _N.inv_cdf(q)
        if pts[0][0] <= z <= pts[-1][0]:
            v = _interp(pts, z)
        else:
            z_edge, v_edge = pts[0] if z < pts[0][0] else pts[-1]
            v = v_mid + (v_edge - v_mid) * ((z - z_mid) / (z_edge - z_mid)) if z_edge != z_mid else v_edge
        out[q] = v
    prev = -math.inf
    for q in targets:  # quantile crossing guard
        out[q] = prev = max(out[q], prev)
    return {q: (math.exp(v) if use_log else v) for q, v in out.items()}


def _interp(pts: list[tuple[float, float]], z: float) -> float:
    for (z0, v0), (z1, v1) in zip(pts, pts[1:], strict=False):
        if z0 <= z <= z1:
            return v0 if z1 == z0 else v0 + (v1 - v0) * (z - z0) / (z1 - z0)
    return pts[-1][1] if z >= pts[-1][0] else pts[0][1]


def _median_point(pts: list[tuple[float, float]]) -> tuple[float, float]:
    if pts[0][0] <= 0 <= pts[-1][0]:
        return 0.0, _interp(pts, 0.0)
    return pts[len(pts) // 2]


def log_returns(closes: Sequence[float]) -> list[float]:
    return [math.log(b / a) for a, b in zip(closes, closes[1:], strict=False) if a > 0 and b > 0]


def ewma_sigma(returns: Sequence[float], lam: float = 0.94, seed_n: int = 20) -> float:
    """RiskMetrics EWMA daily volatility (zero mean), seeded with the first ``seed_n`` returns."""
    if not returns:
        return 0.0
    seed = returns[: min(seed_n, len(returns))]
    var = sum(r * r for r in seed) / len(seed)
    for r in returns[len(seed):]:
        var = lam * var + (1 - lam) * r * r
    return math.sqrt(var)


# ── backends ──────────────────────────────────────────────────────────
class BaselineBackend:
    """Zero-drift Gaussian on log returns with EWMA volatility. Pure Python."""

    name = "baseline"

    def __init__(self, lookback: int = 250, lam: float = 0.94,
                 min_sigma: float = 0.002, max_sigma: float = 0.25) -> None:
        self.lookback, self.lam = lookback, lam
        self.min_sigma, self.max_sigma = min_sigma, max_sigma

    def available(self) -> bool:
        return True

    def forecast(self, closes: Sequence[float], horizon: int) -> tuple[Rows, ModelInfo]:
        ctx = list(closes)[-(self.lookback + 1):]
        rets = log_returns(ctx)
        if not rets:
            raise ValueError("no positive closes to estimate volatility from")
        sigma = min(max(ewma_sigma(rets, self.lam), self.min_sigma), self.max_sigma)
        last = ctx[-1]
        rows = [{q: last * math.exp(_N.inv_cdf(q) * sigma * math.sqrt(h)) for q in QUANTILES}
                for h in range(1, horizon + 1)]
        info = ModelInfo(model="ewma-gaussian", version=f"lambda={self.lam},sigma_d={sigma:.5f}",
                         context_length=len(ctx))
        return rows, info


TIMESFM_REPO = "google/timesfm-2.5-200m-pytorch"


def _has_module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


class TimesFMBackend:
    """TimesFM 2.5 (200M, PyTorch, Apache-2.0). Loaded once per process, on first use."""

    name = "timesfm"

    def __init__(self) -> None:
        self.max_context = int(os.environ.get("AYVID_TIMESFM_MAX_CONTEXT", "1024"))
        self.max_horizon = int(os.environ.get("AYVID_TIMESFM_MAX_HORIZON", "256"))
        self.torch_compile = os.environ.get("AYVID_TIMESFM_TORCH_COMPILE", "").lower() in ("1", "true", "yes")
        self._model: Any = None
        self._version = ""
        self._lock = threading.Lock()
        self.failed: str | None = None  # set once loading fails so we stop retrying

    def available(self) -> bool:
        return self.failed is None and all(_has_module(m) for m in ("timesfm", "torch", "numpy"))

    def _load(self) -> Any:
        with self._lock:
            if self._model is not None:
                return self._model
            try:
                import timesfm  # optional extra: pip install -e ".[forecast]"

                cls = getattr(timesfm, "TimesFM_2p5_200M_torch", None)
                if cls is None:
                    raise RuntimeError("installed timesfm package has no TimesFM_2p5_200M_torch (needs the 2.5 API)")
                model = cls.from_pretrained(TIMESFM_REPO, torch_compile=self.torch_compile)
                model.compile(timesfm.ForecastConfig(
                    max_context=self.max_context,
                    max_horizon=self.max_horizon,
                    normalize_inputs=True,
                    use_continuous_quantile_head=True,
                    force_flip_invariance=True,
                    infer_is_positive=True,
                    fix_quantile_crossing=True,
                ))
            except Exception as exc:
                self.failed = f"{type(exc).__name__}: {exc}"
                raise
            try:
                from importlib.metadata import version

                self._version = f"timesfm=={version('timesfm')}"
            except Exception:
                self._version = "timesfm"
            self._model = model
            log.info("TimesFM 2.5 loaded (%s, max_context=%d)", self._version, self.max_context)
            return model

    def forecast(self, closes: Sequence[float], horizon: int) -> tuple[Rows, ModelInfo]:
        import numpy as np

        if horizon > self.max_horizon:
            raise ValueError(f"horizon {horizon} exceeds TimesFM max_horizon {self.max_horizon}")
        model = self._load()
        ctx = [float(c) for c in closes][-self.max_context:]
        _point, quant = model.forecast(horizon=horizon, inputs=[np.asarray(ctx, dtype=np.float32)])
        quant = np.asarray(quant)
        # quantile head layout: [mean, q10, q20, ..., q90]
        rows = [quantiles_from_levels({k / 10: float(quant[0, step, k]) for k in range(1, 10)})
                for step in range(horizon)]
        return rows, ModelInfo(model=TIMESFM_REPO, version=self._version, context_length=len(ctx))


_BQ_MODEL_RE = re.compile(r"^TimesFM [0-9]+(\.[0-9]+)?$")


class BigQueryBackend:
    """BigQuery ``AI.FORECAST`` — 90% and 50% prediction intervals give p05/p95 and p25/p75.

    Trading days are re-indexed onto consecutive calendar days so the series is regular;
    results map back by step. ``AYVID_FORECAST_BQ_MODEL`` (e.g. ``TimesFM 2.5``) picks
    the model; unset uses BigQuery's default.
    """

    name = "bigquery"

    def __init__(self) -> None:
        self.project = os.environ.get("AYVID_FORECAST_BQ_PROJECT", "").strip()
        self.location = os.environ.get("AYVID_FORECAST_BQ_LOCATION", "").strip() or None
        self.model_name = os.environ.get("AYVID_FORECAST_BQ_MODEL", "").strip()
        self.max_context = int(os.environ.get("AYVID_FORECAST_BQ_MAX_CONTEXT", "1024"))
        self._client: Any = None

    def available(self) -> bool:
        return bool(self.project) and _has_module("google.cloud.bigquery")

    def sql(self, horizon: int) -> str:
        if self.model_name and not _BQ_MODEL_RE.match(self.model_name):
            raise ValueError("AYVID_FORECAST_BQ_MODEL must look like 'TimesFM 2.5'")
        model = f", model => '{self.model_name}'" if self.model_name else ""
        series = ("(SELECT TIMESTAMP_ADD(TIMESTAMP '2000-01-01', INTERVAL i DAY) AS ts, v "
                  "FROM UNNEST(@closes) AS v WITH OFFSET AS i)")
        part = ("SELECT {level} AS level, forecast_timestamp, forecast_value, "
                "prediction_interval_lower_bound AS lo, prediction_interval_upper_bound AS hi "
                "FROM AI.FORECAST(" + series + ", data_col => 'v', timestamp_col => 'ts', "
                "horizon => " + str(int(horizon)) + ", confidence_level => {level}" + model + ")")
        return part.format(level="0.9") + " UNION ALL " + part.format(level="0.5") + " ORDER BY forecast_timestamp"

    def forecast(self, closes: Sequence[float], horizon: int) -> tuple[Rows, ModelInfo]:
        from google.cloud import bigquery

        if self._client is None:
            self._client = bigquery.Client(project=self.project, location=self.location)
        ctx = [float(c) for c in closes][-self.max_context:]
        cfg = bigquery.QueryJobConfig(query_parameters=[bigquery.ArrayQueryParameter("closes", "FLOAT64", ctx)])
        result = self._client.query(self.sql(horizon), job_config=cfg).result(timeout=120)
        steps: dict[datetime, dict[float, float]] = {}
        for r in result:
            row = steps.setdefault(r["forecast_timestamp"], {})
            row[0.5] = float(r["forecast_value"])
            lo_q, hi_q = (0.05, 0.95) if float(r["level"]) > 0.7 else (0.25, 0.75)
            row[lo_q], row[hi_q] = float(r["lo"]), float(r["hi"])
        rows = [quantiles_from_levels(steps[t]) for t in sorted(steps)][:horizon]
        if len(rows) < horizon:
            raise RuntimeError(f"AI.FORECAST returned {len(rows)} of {horizon} steps")
        name = f"bigquery:AI.FORECAST:{self.model_name or 'default'}"
        return rows, ModelInfo(model=name, version="bigquery", context_length=len(ctx))


_registry: dict[str, Backend] = {}
_registry_lock = threading.Lock()


def get_backend(name: str) -> Backend:
    with _registry_lock:
        if name not in _registry:
            factories = {"timesfm": TimesFMBackend, "bigquery": BigQueryBackend, "baseline": BaselineBackend}
            if name not in factories:
                raise ValueError(f"unknown forecast backend {name!r}; use one of {', '.join(BACKEND_NAMES)}")
            _registry[name] = factories[name]()
        return _registry[name]


def select_backend(preferred: str | None = None) -> Backend:
    """The backend to use now. Missing optional dependencies fall back to the baseline."""
    pref = (preferred or os.environ.get(BACKEND_ENV) or "auto").strip().lower()
    if pref not in BACKEND_NAMES:
        raise ValueError(f"unknown forecast backend {pref!r}; use one of {', '.join(BACKEND_NAMES)}")
    if pref == "baseline":
        return get_backend("baseline")
    for name in ([pref] if pref != "auto" else ["timesfm", "bigquery"]):
        backend = get_backend(name)
        if backend.available():
            return backend
        if pref != "auto":
            log.warning("forecast backend %s unavailable; using baseline", name)
    return get_backend("baseline")


# ── calendar ──────────────────────────────────────────────────────────
def next_trading_days(last_day: str, n: int) -> list[str]:
    """The ``n`` weekdays after ``last_day`` (holidays not modelled)."""
    d, out = date.fromisoformat(last_day[:10]), []
    while len(out) < n:
        d += timedelta(days=1)
        if d.weekday() < 5:
            out.append(d.isoformat())
    return out


# ── public API ────────────────────────────────────────────────────────
_cache: OrderedDict[tuple[Any, ...], Band] = OrderedDict()
_cache_lock = threading.Lock()
CACHE_SIZE = 256


def band_from_closes(
    ticker: str,
    days: Sequence[str],
    closes: Sequence[float],
    horizon_days: int = DEFAULT_HORIZON,
    *,
    instrument_id: str | None = None,
    backend: Backend | str | None = None,
) -> Band:
    """Band for the ``horizon_days`` trading days after ``days[-1]``, from these closes only."""
    if not 1 <= horizon_days <= MAX_HORIZON:
        raise ValueError(f"horizon_days must be between 1 and {MAX_HORIZON}")
    pairs = [(d[:10], float(c)) for d, c in zip(days, closes, strict=True)
             if c is not None and math.isfinite(float(c)) and float(c) > 0]
    if len(pairs) < MIN_CONTEXT:
        raise ValueError(f"{ticker}: need at least {MIN_CONTEXT} daily closes, have {len(pairs)}")
    ctx_days, ctx = [d for d, _ in pairs], [c for _, c in pairs]
    chosen = backend if backend is not None and not isinstance(backend, str) else select_backend(backend)

    key = (instrument_id or ticker, ctx_days[-1], round(ctx[-1], 8), len(ctx), horizon_days, chosen.name)
    with _cache_lock:
        if key in _cache:
            _cache.move_to_end(key)
            return _cache[key]

    notes: list[str] = []
    try:
        rows, info = chosen.forecast(ctx, horizon_days)
        used = chosen.name
    except Exception as exc:
        if chosen.name == "baseline":
            raise
        log.warning("forecast backend %s failed for %s (%s); using baseline", chosen.name, ticker, exc)
        notes.append(f"{chosen.name} backend failed ({type(exc).__name__}); baseline used instead")
        rows, info = get_backend("baseline").forecast(ctx, horizon_days)
        used = "baseline"

    future = next_trading_days(ctx_days[-1], horizon_days)
    points = tuple(
        BandPoint(day=day, step=i + 1, **{k: round(row[q], 6) for k, q in zip(QKEYS, QUANTILES, strict=True)})
        for i, (day, row) in enumerate(zip(future, rows, strict=True))
    )
    band = Band(
        ticker=ticker, instrument_id=instrument_id, as_of=ctx_days[-1], last_close=ctx[-1],
        horizon_days=horizon_days, points=points, backend=used, model=info.model,
        model_version=info.version, context_length=info.context_length,
        generated_at=datetime.now(UTC).replace(microsecond=0).isoformat(), notes=tuple(notes),
    )
    if used == chosen.name:  # don't pin a fallback in the cache
        with _cache_lock:
            _cache[key] = band
            while len(_cache) > CACHE_SIZE:
                _cache.popitem(last=False)
    return band


def series_until(bars: Sequence[Mapping[str, Any]], as_of: str | None = None,
                 *, before: str | None = None) -> tuple[list[str], list[float], list[float | None]]:
    """(days, closes, volumes) for bars on or before ``as_of`` / strictly before ``before``."""
    days: list[str] = []
    closes: list[float] = []
    vols: list[float | None] = []
    for b in bars:
        day = str(b["timestamp"])[:10]
        if (as_of and day > as_of) or (before and day >= before):
            continue
        days.append(day)
        closes.append(float(b["close"]))
        vols.append(b.get("volume"))
    return days, closes, vols


def expected_path(
    ticker: str,
    horizon_days: int = DEFAULT_HORIZON,
    as_of: str | date | None = None,
    *,
    store: ResearchStore | None = None,
    backend: Backend | str | None = None,
    bars_fn: BarsFn | None = None,
) -> Band:
    """Quantile bands (p05…p95) of the close for each of the next ``horizon_days`` trading days.

    ``ticker`` is an instrument id or an unambiguous symbol. ``as_of`` (a date) caps the
    context: only bars on or before it are used, so a band can be replayed for any past
    day. Raises ``NotFoundError`` for an unknown listing and ``ValueError`` for too
    little history or a bad horizon.
    """
    store = store or open_store()
    inst = resolve_instrument(store, ticker)
    cap = as_of.isoformat() if isinstance(as_of, date) else (as_of[:10] if as_of else None)
    if cap:
        date.fromisoformat(cap)  # ValueError on garbage
    days, closes, _ = series_until((bars_fn or default_bars)(store, inst), cap)
    sym = inst.get("local_symbol") or inst["symbol"]
    return band_from_closes(sym, days, closes, horizon_days, instrument_id=inst["instrument_id"], backend=backend)


def clear_cache() -> None:
    with _cache_lock:
        _cache.clear()
