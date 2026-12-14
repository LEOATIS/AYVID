"""/api/v1/connector routes over the seeded research DB (offline; needs the web stack)."""

from __future__ import annotations

from pathlib import Path

import pytest

pytest.importorskip("fastapi")

from fastapi.testclient import TestClient  # noqa: E402

from backend.api.v1.endpoints import research_routes  # noqa: E402
from backend.services.research_seed import seed_research_db  # noqa: E402
from backend.services.research_store import ResearchStore  # noqa: E402
from shared.config import settings  # noqa: E402


@pytest.fixture(scope="module")
def seeded(tmp_path_factory: pytest.TempPathFactory) -> Path:
    path = tmp_path_factory.mktemp("connector") / "seed.db"
    seed_research_db(ResearchStore(path), force=True)
    return path


@pytest.fixture
def client(seeded: Path, monkeypatch: pytest.MonkeyPatch) -> TestClient:
    from backend.core.main import app

    monkeypatch.setattr(settings, "RESEARCH_LIVE_EDGAR", False)
    monkeypatch.setattr(settings, "RESEARCH_LIVE_PRICES", False)
    store = ResearchStore(seeded)
    app.dependency_overrides[research_routes.get_store] = lambda: store
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_exposure_route_returns_ranked_cited_companies(client: TestClient):
    r = client.get("/api/v1/connector/exposure", params={"ticker": "TSM", "max_hops": 2})
    assert r.status_code == 200, r.text
    body = r.json()
    scores = [c["score"] for c in body["companies"]]
    assert body["companies"] and scores == sorted(scores, reverse=True)
    assert {"NVDA", "AAPL"} <= {c["ticker"] for c in body["companies"]}
    for company in body["companies"]:
        assert all(link["source"] for link in company["links"])


def test_metric_route_cites_its_source(client: TestClient):
    r = client.get("/api/v1/connector/metric", params={"ticker": "NVDA", "metric": "revenue", "period": "FY2025"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["metric"] == "REVENUE" and body["period"] == "FY2025" and body["source"]
    assert body["inputs"] and body["fundamentals"] is None  # live EDGAR off in tests


def test_routes_map_errors(client: TestClient):
    assert client.get("/api/v1/connector/metric", params={"ticker": "NVDA", "metric": "ebitda"}).status_code == 404
    assert client.get("/api/v1/connector/exposure", params={"ticker": "TSM", "max_hops": 9}).status_code == 422
    assert client.get("/api/v1/connector/analogs", params={"q": "x"}).status_code == 422


def test_analogs_route_has_no_outcome_fields(client: TestClient):
    r = client.get("/api/v1/connector/analogs", params={"q": "export ban on chips", "limit": 3})
    assert r.status_code == 200, r.text
    for analog in r.json()["analogs"]:
        assert set(analog) == {"id", "title", "date", "center", "type", "source", "similarity", "matched_terms"}


def test_connector_routes_are_get_only():
    from backend.api.v1.endpoints.connector_routes import router

    assert {m for route in router.routes for m in route.methods} <= {"GET", "HEAD"}
