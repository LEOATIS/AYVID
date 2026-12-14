"""Graph traversal enforces the documented 0.6 edge-confidence floor."""

from __future__ import annotations

import asyncio
import inspect

import pytest

from graph_intelligence.tools.edge_confidence import (
    DEFAULT_MIN_EDGE_CONFIDENCE,
    cypher_edge_floor,
    edge_passes_floor,
)


def test_default_floor_is_point_six():
    assert DEFAULT_MIN_EDGE_CONFIDENCE == 0.6


@pytest.mark.parametrize(
    ("confidence", "source_filing", "passes"),
    [
        (0.9, None, True),
        (0.6, None, True),
        (0.59, None, False),
        (0.2, "https://www.sec.gov/Archives/x.htm", False),  # LLM proposal: explicit low score wins
        (None, None, False),  # never validated, no filing: excluded
        (None, "", False),
        (None, "https://www.sec.gov/Archives/x.htm", True),  # read from a filing
    ],
)
def test_edge_passes_floor(confidence, source_filing, passes):
    assert edge_passes_floor(confidence, source_filing, DEFAULT_MIN_EDGE_CONFIDENCE) is passes


def test_zero_floor_disables_filter():
    assert edge_passes_floor(None, None, 0.0)
    assert edge_passes_floor(0.0, None, 0.0)


def test_cypher_predicate_never_defaults_missing_confidence_to_one():
    pred = cypher_edge_floor()
    assert "COALESCE" not in pred
    assert "rel.confidence IS NULL AND rel.source_filing IS NOT NULL" in pred
    assert "$min_edge_confidence" in pred


class _FakeResult:
    def __aiter__(self):
        return self

    async def __anext__(self):
        raise StopAsyncIteration


class _FakeSession:
    def __init__(self, calls):
        self.calls = calls

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def run(self, query, **params):
        self.calls.append((query, params))
        return _FakeResult()


class _FakeDriver:
    def __init__(self, calls):
        self.calls = calls

    def session(self, **_kw):
        return _FakeSession(self.calls)


def test_find_hidden_victims_defaults_to_the_floor(monkeypatch):
    pytest.importorskip("neo4j")
    from graph_intelligence.tools import neo4j_tools
    from shared.exceptions import CausalPathNotFoundError

    default = inspect.signature(neo4j_tools.find_hidden_victims).parameters["min_edge_confidence"].default
    assert default == 0.6

    calls: list = []

    async def fake_driver():
        return _FakeDriver(calls)

    async def fake_threshold(_session, _pct):
        return 1.0

    monkeypatch.setattr(neo4j_tools, "get_driver", fake_driver)
    monkeypatch.setattr(neo4j_tools, "_resolve_pr_threshold", fake_threshold)

    with pytest.raises(CausalPathNotFoundError):
        asyncio.run(neo4j_tools.find_hidden_victims("TSM"))

    query, params = calls[-1]
    assert params["min_edge_confidence"] == 0.6
    assert "COALESCE(rel.confidence, 1.0)" not in query
    assert cypher_edge_floor("rel", "min_edge_confidence") in query


def test_degree_centrality_applies_the_floor():
    from graph_intelligence.tools import find_critical_nodes as fcn

    seen = {}

    class _Client:
        async def run(self, query, **params):
            seen["query"], seen["params"] = query, params
            return []

    finder = fcn.CriticalNodeFinder.__new__(fcn.CriticalNodeFinder)
    asyncio.run(finder._run_degree_centrality(_Client(), DEFAULT_MIN_EDGE_CONFIDENCE, 10))
    assert "r.confidence IS NULL OR" not in seen["query"]
    assert cypher_edge_floor("r", "min_confidence") in seen["query"]
    assert seen["params"]["min_confidence"] == 0.6
