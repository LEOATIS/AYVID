"""Daily alert engine: AYVID comes to the user when a saved name leaves its expected path.

For every instrument a workspace follows — in a saved thesis (its instruments and the
instruments its break conditions watch) or on a watchlist — the engine scores the
latest close against a band drawn from the bars before it. A breach (or a volume
spike) becomes one ``forecast_alerts`` row per workspace / instrument / day / kind,
carrying the band, the realized close, the exposed peers that moved with it, the
linked theses and which of their break conditions the move pushes toward or away from.

Idempotent: the row id is a hash of (workspace, instrument, day, kind) and the insert
is ``INSERT OR IGNORE``, so re-running a day writes nothing new, sends no second
notification and fires no second webhook.

Storage is a new table created with ``CREATE TABLE IF NOT EXISTS`` on first use, so
existing databases upgrade in place and nothing in ``research_store.MIGRATIONS``
changes. Optional webhook: ``ALERT_WEBHOOK_URL`` (https only; off when unset).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import logging
import math
import os
import urllib.request
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Any

from backend.services.forecast.anomaly import (
    OUTSIDE_BAND,
    Anomaly,
    DayCheck,
    check_day,
    propagation,
)
from backend.services.forecast.bands import Backend, select_backend
from backend.services.forecast.data import BarsFn, ExposureFn, default_bars, default_exposures
from backend.services.research_store import Actor, ResearchStore, utcnow

log = logging.getLogger("ayvid.forecast.alerts")

TABLE = "forecast_alerts"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS {TABLE} (
    alert_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, instrument_id TEXT NOT NULL,
    ticker TEXT NOT NULL, day TEXT NOT NULL, kind TEXT NOT NULL, direction TEXT,
    severity REAL NOT NULL, realized REAL, band TEXT NOT NULL, detail TEXT NOT NULL,
    peers TEXT NOT NULL, thesis_ids TEXT NOT NULL, touched_conditions TEXT NOT NULL,
    model TEXT NOT NULL, created_at TEXT NOT NULL,
    UNIQUE (workspace_id, instrument_id, day, kind));
CREATE INDEX IF NOT EXISTS ix_forecast_alerts_ws_day ON {TABLE}(workspace_id, day);
"""
_JSON = ("band", "detail", "peers", "thesis_ids", "touched_conditions", "model")

PRICE_METRICS = {"CLOSE_PRICE", "RETURN_90D_PCT", "REALIZED_VOL_ANN", "MAX_DRAWDOWN_PCT", "HURST_EXPONENT"}
WEBHOOK_ENV = "ALERT_WEBHOOK_URL"
WEBHOOK_SECRET_ENV = "ALERT_WEBHOOK_SECRET"
NOTIFY_MIN_SEVERITY_ENV = "AYVID_ALERT_NOTIFY_MIN_SEVERITY"
MAX_AGE_ENV = "AYVID_ALERT_MAX_AGE_DAYS"
NOTIFICATION_KIND = "FORECAST_ALERT"

Webhook = Callable[[dict[str, Any]], None]


def ensure_schema(store: ResearchStore) -> None:
    with store.connect() as conn:
        conn.executescript(SCHEMA)


def alert_id(workspace_id: str, instrument_id: str, day: str, kind: str) -> str:
    raw = "|".join((workspace_id, instrument_id, day, kind)).encode()
    return "alr_" + hashlib.sha256(raw).hexdigest()[:20]


# ── who follows what ──────────────────────────────────────────────────
@dataclass
class Follow:
    thesis_ids: set[str] = field(default_factory=set)
    watchlist_ids: set[str] = field(default_factory=set)


@dataclass
class Targets:
    # instrument_id -> workspace_id -> Follow
    follows: dict[str, dict[str, Follow]] = field(default_factory=dict)
    # workspace_id -> its theses' break conditions
    conditions: dict[str, list[dict[str, Any]]] = field(default_factory=dict)
    thesis_instruments: dict[str, set[str]] = field(default_factory=dict)

    def add(self, iid: str, ws: str, *, thesis: str | None = None, watchlist: str | None = None) -> None:
        f = self.follows.setdefault(iid, {}).setdefault(ws, Follow())
        if thesis:
            f.thesis_ids.add(thesis)
        if watchlist:
            f.watchlist_ids.add(watchlist)


def load_targets(store: ResearchStore) -> Targets:
    """Every saved thesis (instruments + condition instruments) and watchlist item, all workspaces."""
    t = Targets()
    for th in store.query("SELECT thesis_id, workspace_id, instrument_ids FROM theses"):
        ids = set(th["instrument_ids"] or [])
        t.thesis_instruments[th["thesis_id"]] = ids
        for iid in ids:
            t.add(iid, th["workspace_id"], thesis=th["thesis_id"])
    for c in store.query(
        "SELECT c.*, t.workspace_id FROM thesis_conditions c JOIN theses t ON t.thesis_id = c.thesis_id "
        "ORDER BY c.rowid"
    ):
        t.conditions.setdefault(c["workspace_id"], []).append(c)
        if c["operator"] != "EVENT_OCCURS":
            t.add(c["instrument_id"], c["workspace_id"], thesis=c["thesis_id"])
    for w in store.query(
        "SELECT w.workspace_id, w.watchlist_id, i.instrument_id FROM watchlists w "
        "JOIN watchlist_items i ON i.watchlist_id = w.watchlist_id"
    ):
        t.add(w["instrument_id"], w["workspace_id"], watchlist=w["watchlist_id"])
    return t


def pressure(cond: dict[str, Any], direction: str | None) -> str:
    """Does a move in ``direction`` push this break condition toward or away from triggering?"""
    metric, op = cond["metric_code"], cond["operator"]
    if direction is None or op == "EVENT_OCCURS" or metric not in PRICE_METRICS or metric == "HURST_EXPONENT":
        return "REVIEW"
    if metric == "REALIZED_VOL_ANN":  # any outsized move lifts realized vol
        return "TOWARD_BREAK" if op == ">" else "AWAY_FROM_BREAK"
    if metric == "MAX_DRAWDOWN_PCT":  # a fall deepens drawdown whatever sign convention is stored
        return "TOWARD_BREAK" if direction == "down" else "AWAY_FROM_BREAK"
    if op in ("<", "DROP_PCT"):
        return "TOWARD_BREAK" if direction == "down" else "AWAY_FROM_BREAK"
    if op == ">":
        return "TOWARD_BREAK" if direction == "up" else "AWAY_FROM_BREAK"
    return "REVIEW"


def touched_conditions(conditions: Iterable[dict[str, Any]], moved: dict[str, tuple[str, str | None]]
                       ) -> list[dict[str, Any]]:
    """Break conditions on an instrument that moved. ``moved``: iid -> (via, direction)."""
    out = []
    for c in conditions:
        if c["instrument_id"] not in moved:
            continue
        via, direction = moved[c["instrument_id"]]
        out.append({
            "thesis_id": c["thesis_id"], "condition_id": c["condition_id"], "description": c["description"],
            "instrument_id": c["instrument_id"], "metric_code": c["metric_code"], "operator": c["operator"],
            "threshold_value": c["threshold_value"], "current_status": c["current_status"],
            "via": via, "pressure": pressure(c, direction),
        })
    return out


# ── engine ────────────────────────────────────────────────────────────
@dataclass
class RunSummary:
    day: str | None
    backend: str
    instruments: int = 0
    checked: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    anomalies: int = 0
    written: int = 0
    already_present: int = 0
    notified: int = 0
    webhooks: int = 0
    alerts: list[dict[str, Any]] = field(default_factory=list)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in ("day", "backend", "instruments", "checked", "skipped", "anomalies",
                                              "written", "already_present", "notified", "webhooks")} | {
            "alerts": [{k: a[k] for k in ("alert_id", "workspace_id", "ticker", "day", "kind", "severity")}
                       for a in self.alerts]}


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, default))
    except ValueError:
        return default


def webhook_from_env() -> Webhook | None:
    """POST each new alert as JSON to ``ALERT_WEBHOOK_URL`` (https only). Off when unset."""
    url = os.environ.get(WEBHOOK_ENV, "").strip()
    if not url:
        return None
    if not url.lower().startswith("https://"):
        log.warning("%s ignored: only https:// URLs are allowed", WEBHOOK_ENV)
        return None
    secret = os.environ.get(WEBHOOK_SECRET_ENV, "").encode()

    def send(alert: dict[str, Any]) -> None:
        body = json.dumps({"type": "ayvid.forecast_alert", "alert": alert}, default=str).encode()
        headers = {"Content-Type": "application/json", "User-Agent": "ayvid-forecast-alerts"}
        if secret:
            headers["X-AYVID-Signature"] = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
        req = urllib.request.Request(url, data=body, headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 (https enforced above)
            resp.read(0)

    return send


def run_alerts(
    store: ResearchStore,
    *,
    as_of: str | date | None = None,
    backend: Backend | str | None = None,
    bars_fn: BarsFn | None = None,
    exposure_fn: ExposureFn | None = None,
    webhook: Webhook | None = None,
    notify: bool = True,
    today: date | None = None,
) -> RunSummary:
    """Check every followed instrument once and write any new alerts.

    The day checked per instrument is its latest bar on or before ``as_of`` (default:
    its latest bar). Without ``as_of``, a latest bar older than
    ``AYVID_ALERT_MAX_AGE_DAYS`` (default 5) is skipped as stale so a frozen snapshot
    never raises "today" alerts.
    """
    ensure_schema(store)
    bars_fn = bars_fn or default_bars
    exposure_fn = exposure_fn or default_exposures
    chosen = backend if backend is not None and not isinstance(backend, str) else select_backend(backend)
    cap = as_of.isoformat() if isinstance(as_of, date) else (as_of[:10] if as_of else None)
    max_age = int(_env_float(MAX_AGE_ENV, 5))
    oldest = ((today or datetime.now(UTC).date()) - timedelta(days=max_age)).isoformat()
    notify_min = _env_float(NOTIFY_MIN_SEVERITY_ENV, 2.0)

    targets = load_targets(store)
    summary = RunSummary(day=cap, backend=chosen.name, instruments=len(targets.follows))
    bars_cache: dict[str, list[dict[str, Any]]] = {}
    inst_cache: dict[str, dict[str, Any] | None] = {}

    def inst_of(iid: str) -> dict[str, Any] | None:
        if iid not in inst_cache:
            rows = store.query("SELECT * FROM instruments WHERE instrument_id = ?", (iid,))
            inst_cache[iid] = rows[0] if rows else None
        return inst_cache[iid]

    def bars_of(inst: dict[str, Any]) -> list[dict[str, Any]]:
        iid = inst["instrument_id"]
        if iid not in bars_cache:
            try:
                bars_cache[iid] = bars_fn(store, inst)
            except Exception as exc:  # one listing's bad file must not stop the run
                log.warning("bars unavailable for %s: %s", iid, exc)
                bars_cache[iid] = []
        return bars_cache[iid]

    def check(inst: dict[str, Any], day: str) -> DayCheck | None:
        sym = inst.get("local_symbol") or inst["symbol"]
        return check_day(sym, bars_of(inst), day, instrument_id=inst["instrument_id"], backend=chosen)

    for iid in sorted(targets.follows):
        inst = inst_of(iid)
        if inst is None:
            summary.skip("unknown_instrument")
            continue
        bars = bars_of(inst)
        days = [str(b["timestamp"])[:10] for b in bars if not cap or str(b["timestamp"])[:10] <= cap]
        if not days:
            summary.skip("no_bars")
            continue
        day = days[-1]
        if not cap and day < oldest:
            summary.skip("stale")
            continue
        result = check(inst, day)
        if result is None:
            summary.skip("insufficient_history")
            continue
        summary.checked += 1
        if not result.anomalies:
            continue
        summary.anomalies += len(result.anomalies)

        peers: list[dict[str, Any]] = []
        breach = result.breached
        if breach is not None:
            try:
                exposed = [p for p in exposure_fn(store, inst) if p.get("instrument_id") != iid]
            except Exception as exc:
                log.warning("exposure lookup failed for %s: %s", iid, exc)
                exposed = []

            def peer_check(peer: dict[str, Any], _day: str = day) -> DayCheck | None:
                peer_inst = inst_of(peer["instrument_id"])
                return check(peer_inst, _day) if peer_inst else None

            peers = propagation(breach, exposed, peer_check)

        for anomaly in result.anomalies:
            moved = {iid: ("SELF", anomaly.direction)}
            if anomaly.kind == OUTSIDE_BAND:
                moved |= {p["instrument_id"]: ("PEER", p["direction"]) for p in peers if p["status"] == "BREACHED"}
            for ws, follow in sorted(targets.follows[iid].items()):
                touched = touched_conditions(targets.conditions.get(ws, []), moved)
                thesis_ids = sorted(follow.thesis_ids | {c["thesis_id"] for c in touched})
                row = _alert_row(ws, inst, result, anomaly, peers if anomaly.kind == OUTSIDE_BAND else [],
                                 thesis_ids, touched, sorted(follow.watchlist_ids))
                if not _insert(store, row):
                    summary.already_present += 1
                    continue
                summary.written += 1
                summary.alerts.append(row)
                if anomaly.severity >= notify_min:
                    if notify:
                        _notify(store, row)
                        summary.notified += 1
                    if webhook is not None:
                        try:
                            webhook(row)
                            summary.webhooks += 1
                        except Exception as exc:  # delivery is best-effort; the alert is already stored
                            log.warning("alert webhook failed for %s: %s", row["alert_id"], exc)
    log.info("forecast alerts: %s", {k: v for k, v in summary.to_dict().items() if k != "alerts"})
    return summary


def _alert_row(ws: str, inst: dict[str, Any], result: DayCheck, anomaly: Anomaly, peers: list[dict[str, Any]],
               thesis_ids: list[str], touched: list[dict[str, Any]], watchlist_ids: list[str]) -> dict[str, Any]:
    band = result.band
    return {
        "alert_id": alert_id(ws, inst["instrument_id"], result.day, anomaly.kind),
        "workspace_id": ws, "instrument_id": inst["instrument_id"],
        "ticker": inst.get("local_symbol") or inst["symbol"], "day": result.day, "kind": anomaly.kind,
        "direction": anomaly.direction, "severity": anomaly.severity,
        "realized": result.realized,
        "band": {"as_of": band.as_of, "last_close": band.last_close, **band.points[0].quantiles()},
        "detail": {**anomaly.detail, "watchlist_ids": watchlist_ids,
                   "realized_close": result.realized, "score": result.score},
        "peers": peers, "thesis_ids": thesis_ids, "touched_conditions": touched,
        "model": {"backend": band.backend, "name": band.model, "version": band.model_version,
                  "context_length": band.context_length},
        "created_at": utcnow(),
    }


def _insert(store: ResearchStore, row: dict[str, Any]) -> bool:
    enc = {k: (json.dumps(v, default=_json_default) if k in _JSON else v) for k, v in row.items()}
    cols = ", ".join(enc)
    marks = ", ".join("?" for _ in enc)
    with store.connect() as conn:
        cur = conn.execute(f"INSERT OR IGNORE INTO {TABLE} ({cols}) VALUES ({marks})", tuple(enc.values()))
        return cur.rowcount == 1


def _json_default(v: Any) -> Any:
    if isinstance(v, float) and not math.isfinite(v):
        return None
    return str(v)


def _notify(store: ResearchStore, row: dict[str, Any]) -> None:
    move = {"up": "above", "down": "below"}.get(row["direction"] or "", "outside")
    if row["kind"] == OUTSIDE_BAND:
        title = f"{row['ticker']} closed {move} its expected range on {row['day']}"
        body = (f"Close {row['realized']:.2f} vs expected {row['band']['p05']:.2f}–{row['band']['p95']:.2f} "
                f"(severity {row['severity']:.1f}).")
        moved_peers = [p["ticker"] for p in row["peers"] if p["status"] == "BREACHED"]
        if moved_peers:
            body += f" Also outside their range: {', '.join(moved_peers)}."
    else:
        title = f"{row['ticker']} volume spike on {row['day']}"
        body = f"Volume {row['detail'].get('ratio_to_median', 0):.1f}× its 20-day median."
    toward = [c["description"] for c in row["touched_conditions"] if c["pressure"] == "TOWARD_BREAK"]
    if toward:
        body += f" Moves toward break condition: {'; '.join(toward[:3])}."
    store.notify(Actor(workspace_id=row["workspace_id"]), NOTIFICATION_KIND, title, body, "ALERT", row["alert_id"])


def _decode(row: dict[str, Any]) -> dict[str, Any]:
    return {k: (json.loads(v) if k in _JSON and isinstance(v, str) else v) for k, v in row.items()}


def list_alerts(store: ResearchStore, workspace_id: str, since: str | None = None,
                limit: int = 200) -> list[dict[str, Any]]:
    """A workspace's alerts on or after ``since`` (a date), newest day first."""
    ensure_schema(store)
    if since:
        since = date.fromisoformat(since[:10]).isoformat()  # ValueError on garbage
    with store.connect() as conn:
        rows = conn.execute(
            f"SELECT * FROM {TABLE} WHERE workspace_id = ? AND day >= ? "
            "ORDER BY day DESC, severity DESC, alert_id LIMIT ?",
            (workspace_id, since or "", limit),
        ).fetchall()
    return [_decode(dict(r)) for r in rows]
