"""Forecast + alert routes over the seeded research DB (no network; baseline backend)."""
# ruff: noqa: F811  (pytest fixtures imported from test_research_workspace)

from __future__ import annotations

import math
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from backend.services.forecast import alerts as al
from backend.services.forecast import bands as bd
from backend.services.research_store import Actor, ResearchStore
from tests.test_research_workspace import NVDA, client, seeded_db, store  # noqa: F401  (fixtures)

OTHER = {"X-Workspace-ID": "ws_partner_fund", "X-User-ID": "user_partner"}


@pytest.fixture(autouse=True)
def _baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(bd.BACKEND_ENV, "baseline")
    monkeypatch.delenv(al.WEBHOOK_ENV, raising=False)
    bd.clear_cache()


def test_forecast_route_returns_quantile_band(client: TestClient, store: ResearchStore) -> None:
    r = client.get(f"/api/v1/research/forecast/{NVDA}", params={"horizon_days": 5})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["instrument_id"] == NVDA and body["horizon_days"] == 5 and len(body["points"]) == 5
    assert body["model"]["backend"] == "baseline"
    assert body["as_of"] == store.get_instrument(NVDA)["last_bar"]
    for p in body["points"]:
        assert p["p05"] < p["p25"] < p["p50"] < p["p75"] < p["p95"]

    by_symbol = client.get("/api/v1/research/forecast/NVDA", params={"horizon_days": 5})
    assert by_symbol.status_code == 200 and by_symbol.json()["instrument_id"] == NVDA


def test_forecast_route_as_of_and_errors(client: TestClient, store: ResearchStore) -> None:
    last = date.fromisoformat(store.get_instrument(NVDA)["last_bar"])
    cut = (last - timedelta(days=60)).isoformat()
    body = client.get(f"/api/v1/research/forecast/{NVDA}", params={"as_of": cut}).json()
    assert body["as_of"] <= cut and len(body["points"]) == 20

    assert client.get("/api/v1/research/forecast/NOPE_NOT_LISTED").status_code == 404
    assert client.get(f"/api/v1/research/forecast/{NVDA}", params={"horizon_days": 0}).status_code == 422
    assert client.get(f"/api/v1/research/forecast/{NVDA}", params={"as_of": "soon"}).status_code == 422


def test_alerts_route_is_workspace_scoped(client: TestClient, store: ResearchStore) -> None:
    store.create_thesis(Actor(), {"title": "NVDA watch", "instrument_ids": [NVDA]})
    day0 = date(2025, 1, 6)
    bars = []
    for i in range(120):
        close = 100 * math.exp(0.002 * math.sin(i)) * (0.8 if i == 119 else 1)
        bars.append({"timestamp": (day0 + timedelta(days=i)).isoformat(), "close": close, "volume": None})
    summary = al.run_alerts(store, as_of=bars[-1]["timestamp"], bars_fn=lambda s, i: bars,
                            exposure_fn=lambda s, i: [], notify=False)
    assert summary.written >= 1

    mine = client.get("/api/v1/research/alerts", params={"since": "2025-01-01"})
    assert mine.status_code == 200, mine.text
    rows = mine.json()
    nvda = [a for a in rows if a["instrument_id"] == NVDA]
    assert nvda and nvda[0]["kind"] == "OUTSIDE_BAND" and nvda[0]["direction"] == "down"
    assert "workspace_id" not in nvda[0]
    assert all(a["day"] == bars[-1]["timestamp"] for a in rows)

    theirs = client.get("/api/v1/research/alerts", params={"since": "2025-01-01"}, headers=OTHER).json()
    assert [a["alert_id"] for a in rows] == [a["alert_id"] for a in al.list_alerts(store, "ws_local", "2025-01-01")]
    assert [a["alert_id"] for a in theirs] == [
        a["alert_id"] for a in al.list_alerts(store, "ws_partner_fund", "2025-01-01")]
    assert not {a["alert_id"] for a in rows} & {a["alert_id"] for a in theirs}
    assert client.get("/api/v1/research/alerts", params={"since": "2099-01-01"}).json() == []
    assert client.get("/api/v1/research/alerts", params={"since": "yesterday-ish"}).status_code == 422
