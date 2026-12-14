"""Forecast bands, anomaly checks and the daily alert engine (hermetic: no network, no TimesFM)."""

from __future__ import annotations

import math
import random
from datetime import date, timedelta
from pathlib import Path
from statistics import NormalDist

import pytest

from backend.services.forecast import alerts as al
from backend.services.forecast import bands as bd
from backend.services.forecast.anomaly import (
    OUTSIDE_BAND,
    VOLUME_SPIKE,
    band_check,
    check_day,
    propagation,
    volume_spike,
)
from backend.services.research_store import Actor, ResearchStore

N = NormalDist()
CENTER, PEER_HIT, PEER_FLAT, OTHER_WS_ONLY = "US:NASDAQ:AAA", "US:NYSE:BBB", "US:NYSE:CCC", "US:NYSE:DDD"


@pytest.fixture(autouse=True)
def _baseline_only(monkeypatch: pytest.MonkeyPatch) -> None:
    """No optional forecast backends in these tests, whatever is installed."""
    monkeypatch.setattr(bd, "_has_module", lambda name: False)
    monkeypatch.delenv(bd.BACKEND_ENV, raising=False)
    monkeypatch.delenv(al.WEBHOOK_ENV, raising=False)
    bd.clear_cache()


def weekdays(n: int, start: date = date(2025, 1, 6)) -> list[str]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d.isoformat())
        d += timedelta(days=1)
    return out


def series(n: int = 300, *, seed: int = 7, sigma: float = 0.01, last_move: float = 0.0,
           last_volume: float | None = None) -> list[dict]:
    """Random walk with a chosen final-day log move and volume."""
    rng = random.Random(seed)
    price, bars = 100.0, []
    for i, day in enumerate(weekdays(n)):
        if i:
            price *= math.exp(last_move if i == n - 1 else rng.gauss(0, sigma))
        vol = 1_000_000 * math.exp(rng.gauss(0, 0.2))
        if i == n - 1 and last_volume is not None:
            vol = last_volume
        bars.append({"timestamp": day, "close": round(price, 4), "volume": vol})
    return bars


# ── bands ─────────────────────────────────────────────────────────────
def test_baseline_band_shape_monotone_and_widening() -> None:
    bars = series()
    days, closes = [b["timestamp"] for b in bars], [b["close"] for b in bars]
    band = bd.band_from_closes("AAA", days, closes, 20, backend="baseline")

    assert band.backend == "baseline" and len(band.points) == 20 and band.horizon_days == 20
    assert band.as_of == days[-1] and band.last_close == closes[-1]
    assert [p.step for p in band.points] == list(range(1, 21))
    assert all(date.fromisoformat(p.day).weekday() < 5 for p in band.points)
    assert band.points[0].day > days[-1]
    widths = []
    for p in band.points:
        q = [p.p05, p.p25, p.p50, p.p75, p.p95]
        assert q == sorted(q) and len(set(q)) == 5
        assert p.p50 == pytest.approx(closes[-1], rel=1e-6)  # zero drift
        widths.append(p.p95 - p.p05)
    assert widths == sorted(widths)
    d = band.to_dict()
    assert d["quantiles"] == ["p05", "p25", "p50", "p75", "p95"]
    assert d["model"]["backend"] == "baseline" and d["model"]["context_length"] > 0
    assert d["points"][0]["log_return"]["p50"] == pytest.approx(0, abs=1e-6)


def test_band_needs_minimum_history_and_valid_horizon() -> None:
    bars = series(bd.MIN_CONTEXT - 1)
    with pytest.raises(ValueError):
        bd.band_from_closes("AAA", [b["timestamp"] for b in bars], [b["close"] for b in bars], 5)
    bars = series()
    with pytest.raises(ValueError):
        bd.band_from_closes("AAA", [b["timestamp"] for b in bars], [b["close"] for b in bars], 0)


def test_quantiles_from_deciles_extrapolates_tails_lognormally() -> None:
    deciles = {k / 10: 100 * math.exp(0.1 * N.inv_cdf(k / 10)) for k in range(1, 10)}
    out = bd.quantiles_from_levels(deciles)
    for q in bd.QUANTILES:
        assert out[q] == pytest.approx(100 * math.exp(0.1 * N.inv_cdf(q)), rel=1e-9)
    crossed = bd.quantiles_from_levels({0.1: 90, 0.5: 100, 0.9: 95})
    assert [crossed[q] for q in bd.QUANTILES] == sorted(crossed[q] for q in bd.QUANTILES)


def test_backend_selection_falls_back_to_baseline_without_timesfm(monkeypatch: pytest.MonkeyPatch) -> None:
    assert bd.select_backend().name == "baseline"
    assert bd.select_backend("timesfm").name == "baseline"
    monkeypatch.setenv(bd.BACKEND_ENV, "bigquery")
    assert bd.select_backend().name == "baseline"
    with pytest.raises(ValueError):
        bd.select_backend("prophet")


def test_timesfm_available_only_with_its_dependencies(monkeypatch: pytest.MonkeyPatch) -> None:
    tfm = bd.TimesFMBackend()
    assert not tfm.available()
    monkeypatch.setattr(bd, "_has_module", lambda name: True)
    assert tfm.available()
    tfm.failed = "RuntimeError: no 2.5 class"
    assert not tfm.available()  # a failed load is not retried every call


def test_failing_backend_falls_back_with_a_note() -> None:
    class Broken:
        name = "timesfm"

        def available(self) -> bool:
            return True

        def forecast(self, closes, horizon):
            raise RuntimeError("weights missing")

    bars = series()
    band = bd.band_from_closes("AAA", [b["timestamp"] for b in bars], [b["close"] for b in bars], 5,
                               backend=Broken())
    assert band.backend == "baseline" and band.notes and "timesfm" in band.notes[0]


def test_bigquery_sql_reads_both_intervals_and_validates_model(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AYVID_FORECAST_BQ_MODEL", "TimesFM 2.5")
    sql = bd.BigQueryBackend().sql(20)
    assert "confidence_level => 0.9" in sql and "confidence_level => 0.5" in sql
    assert "horizon => 20" in sql and "model => 'TimesFM 2.5'" in sql and "@closes" in sql
    monkeypatch.setenv("AYVID_FORECAST_BQ_MODEL", "x'); DROP TABLE t; --")
    with pytest.raises(ValueError):
        bd.BigQueryBackend().sql(20)


def test_expected_path_respects_as_of(tmp_path: Path) -> None:
    store = _store(tmp_path)
    bars = {CENTER: series()}
    cut = bars[CENTER][200]["timestamp"]
    band = bd.expected_path("AAA", 10, cut, store=store, bars_fn=lambda s, i: bars[i["instrument_id"]])
    assert band.as_of == cut and band.instrument_id == CENTER and band.horizon_days == 10
    with pytest.raises(ValueError):
        bd.expected_path("AAA", 10, "not-a-date", store=store, bars_fn=lambda s, i: bars[i["instrument_id"]])


# ── anomaly ───────────────────────────────────────────────────────────
def test_shock_day_is_outside_band_and_calm_day_is_not() -> None:
    shock = series(last_move=-0.12)
    day = shock[-1]["timestamp"]
    res = check_day("AAA", shock, day, backend="baseline")
    assert res is not None and res.band.as_of == shock[-2]["timestamp"]  # band from t-1 data only
    hit = res.breached
    assert hit is not None and hit.kind == OUTSIDE_BAND and hit.direction == "down"
    assert hit.severity > 5 and hit.realized < hit.detail["band"]["p05"]

    calm = series(last_move=0.001)
    assert check_day("AAA", calm, calm[-1]["timestamp"], backend="baseline").breached is None
    assert check_day("AAA", calm, "2099-01-01", backend="baseline") is None


def test_band_check_severity_is_z_like() -> None:
    p = bd.BandPoint(day="2025-01-02", step=1, p05=100 * math.exp(-1.645 * 0.02), p25=99, p50=100,
                     p75=101, p95=100 * math.exp(1.645 * 0.02))
    assert band_check(p, 101.0) is None
    up = band_check(p, 100 * math.exp(0.06))
    assert up.direction == "up" and up.severity == pytest.approx(3.0, abs=0.01)


def test_volume_spike() -> None:
    hist = [1e6 * (1 + 0.05 * (i % 5)) for i in range(20)]
    spike = volume_spike(hist, 6e6, "2025-03-03")
    assert spike is not None and spike.kind == VOLUME_SPIKE and spike.detail["ratio_to_median"] > 5
    assert volume_spike(hist, 1.3e6, "2025-03-03") is None
    assert volume_spike(hist[:5], 6e6, "2025-03-03") is None  # too little history
    assert volume_spike(hist, None, "2025-03-03") is None


def test_propagation_marks_peers_that_breached_with_the_centre() -> None:
    center = check_day("AAA", series(last_move=-0.12), series()[-1]["timestamp"], backend="baseline").breached
    peer_bars = {"B": series(seed=11, last_move=-0.10), "C": series(seed=12, last_move=0.0)}
    peers = [{"ticker": "B", "instrument_id": "B", "role": "Supplier"},
             {"ticker": "C", "instrument_id": "C", "role": "Customer"},
             {"ticker": "Z", "instrument_id": None, "role": "Rival"}]
    rows = propagation(center, peers, lambda p: check_day(p["ticker"], peer_bars[p["instrument_id"]],
                                                          center.day, backend="baseline"))
    by = {r["ticker"]: r for r in rows}
    assert by["B"]["status"] == "BREACHED" and by["B"]["same_direction"]
    assert by["C"]["status"] == "INSIDE" and not by["C"]["same_direction"]
    assert by["Z"]["status"] == "NO_DATA"


# ── alert engine ──────────────────────────────────────────────────────
def _store(tmp_path: Path) -> ResearchStore:
    store = ResearchStore(tmp_path / "research.db")
    for iid in (CENTER, PEER_HIT, PEER_FLAT, OTHER_WS_ONLY):
        sym = iid.rsplit(":", 1)[1]
        store.insert("instruments", {
            "instrument_id": iid, "symbol": sym, "local_symbol": sym, "name": sym, "exchange": iid.split(":")[1],
            "currency": "USD", "country": "US", "data_tier": "FULL"})
    return store


def _bars() -> dict[str, list[dict]]:
    return {
        CENTER: series(seed=1, last_move=-0.12, last_volume=8e6),
        PEER_HIT: series(seed=2, last_move=-0.09),
        PEER_FLAT: series(seed=3, last_move=0.0),
        OTHER_WS_ONLY: series(seed=4, last_move=0.0),
    }


def _exposures(store: ResearchStore, inst: dict) -> list[dict]:
    if inst["instrument_id"] != CENTER:
        return []
    return [{"ticker": "BBB", "role": "Supplier", "instrument_id": PEER_HIT},
            {"ticker": "CCC", "role": "Customer", "instrument_id": PEER_FLAT}]


def _setup_followers(store: ResearchStore) -> tuple[str, str]:
    me, other = Actor(), Actor(workspace_id="ws_other", user_id="u2")
    thesis = store.create_thesis(me, {
        "title": "AAA keeps its supplier", "instrument_ids": [CENTER],
        "conditions": [
            {"metric_code": "CLOSE_PRICE", "instrument_id": CENTER, "operator": "<", "threshold_value": 80,
             "description": "AAA closes below 80"},
            {"metric_code": "CLOSE_PRICE", "instrument_id": PEER_HIT, "operator": ">", "threshold_value": 150,
             "description": "BBB closes above 150"},
            {"metric_code": "REVENUE", "instrument_id": PEER_FLAT, "operator": "<", "threshold_value": 1,
             "description": "CCC revenue collapses"},
        ],
    })
    store.create_watchlist(other, "Other fund", [OTHER_WS_ONLY])
    return thesis["thesis_id"], other.workspace_id


def test_alert_engine_writes_linked_alerts_and_is_idempotent(tmp_path: Path) -> None:
    store = _store(tmp_path)
    thesis_id, other_ws = _setup_followers(store)
    bars = _bars()
    today = date.fromisoformat(bars[CENTER][-1]["timestamp"])
    sent: list[dict] = []
    kwargs = dict(backend="baseline", bars_fn=lambda s, i: bars[i["instrument_id"]], exposure_fn=_exposures,
                  webhook=sent.append, today=today)

    first = al.run_alerts(store, **kwargs)
    # followed: AAA (thesis), BBB + CCC (condition instruments), DDD (other workspace's watchlist)
    assert first.instruments == 4 and first.checked == 4
    mine = al.list_alerts(store, "ws_local")
    kinds = {(a["ticker"], a["kind"]) for a in mine}
    assert ("AAA", OUTSIDE_BAND) in kinds and ("AAA", VOLUME_SPIKE) in kinds

    aaa = next(a for a in mine if a["ticker"] == "AAA" and a["kind"] == OUTSIDE_BAND)
    assert aaa["day"] == today.isoformat() and aaa["direction"] == "down"
    assert aaa["realized"] < aaa["band"]["p05"] and aaa["band"]["as_of"] < aaa["day"]
    assert aaa["thesis_ids"] == [thesis_id] and aaa["model"]["backend"] == "baseline"
    peers = {p["ticker"]: p["status"] for p in aaa["peers"]}
    assert peers == {"BBB": "BREACHED", "CCC": "INSIDE"}
    touched = {c["description"]: (c["via"], c["pressure"]) for c in aaa["touched_conditions"]}
    assert touched == {"AAA closes below 80": ("SELF", "TOWARD_BREAK"),
                       "BBB closes above 150": ("PEER", "AWAY_FROM_BREAK")}

    assert al.list_alerts(store, other_ws) == []  # DDD was calm; no cross-workspace leakage
    assert al.list_alerts(store, "ws_local", since="2099-01-01") == []
    n_notes = len(store.list_notifications(Actor()))
    assert first.written == len(mine) and n_notes == first.notified >= 1 and len(sent) == first.webhooks >= 1

    second = al.run_alerts(store, **kwargs)
    assert second.written == 0 and second.already_present == first.written
    assert len(al.list_alerts(store, "ws_local")) == len(mine)
    assert len(store.list_notifications(Actor())) == n_notes and len(sent) == first.webhooks


def test_alert_engine_skips_stale_snapshots_and_replays_as_of(tmp_path: Path) -> None:
    store = _store(tmp_path)
    _setup_followers(store)
    bars = _bars()
    kwargs = dict(backend="baseline", bars_fn=lambda s, i: bars[i["instrument_id"]], exposure_fn=_exposures,
                  notify=False)
    stale = al.run_alerts(store, today=date(2099, 1, 1), **kwargs)
    assert stale.checked == 0 and stale.skipped == {"stale": 4} and stale.written == 0

    replay = al.run_alerts(store, as_of=bars[CENTER][-1]["timestamp"], today=date(2099, 1, 1), **kwargs)
    assert replay.checked == 4 and replay.written >= 1
    assert store.list_notifications(Actor()) == []


def test_alert_id_is_stable_and_scoped() -> None:
    a = al.alert_id("ws", CENTER, "2025-01-02", OUTSIDE_BAND)
    assert a == al.alert_id("ws", CENTER, "2025-01-02", OUTSIDE_BAND)
    assert a != al.alert_id("ws2", CENTER, "2025-01-02", OUTSIDE_BAND)


def test_webhook_requires_https(monkeypatch: pytest.MonkeyPatch) -> None:
    assert al.webhook_from_env() is None
    monkeypatch.setenv(al.WEBHOOK_ENV, "http://example.invalid/hook")
    assert al.webhook_from_env() is None
    monkeypatch.setenv(al.WEBHOOK_ENV, "https://example.invalid/hook")
    assert callable(al.webhook_from_env())


def test_run_daily_entry_point_prints_summary(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    import json

    from backend.services.forecast import run_daily

    db = tmp_path / "research.db"
    _store(tmp_path)
    assert run_daily.main(["--db", str(db), "--no-refresh", "--backend", "baseline", "--no-webhook"]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["backend"] == "baseline" and out["written"] == 0 and out["instruments"] == 0
