"""The home page's live case: headline scoring, picking and the curated fallback."""

from __future__ import annotations

import datetime as dt

from backend.services.live_case import (
    curated_case,
    detected_case,
    exposure_for,
    load_config,
    newest,
    pick_impulse,
    score_headline,
)
from shared.types import NewsItem

NOW = dt.datetime(2026, 11, 23, 18, 0, tzinfo=dt.UTC)


def _item(title: str, sym: str, hours_ago: float) -> NewsItem:
    return NewsItem(
        timestamp=NOW - dt.timedelta(hours=hours_ago), title=title, source="test", symbols=[sym]
    )


def test_score_headline_kinds():
    s, kind = score_headline("Nvidia board reinstates Jensen Huang as CEO")
    assert s >= 3 and kind == "Leadership shock"
    s, kind = score_headline("Microsoft Azure outage hits thousands of customers")
    assert s >= 3 and kind == "Outage"
    assert score_headline("Apple unveils new colour options")[0] == 0


def test_pick_prefers_newer_on_tie_and_ignores_stale_or_unwatched():
    items = [
        _item("Nvidia CEO Huang resigns", "NVDA", 240),  # too old
        _item("Nvidia CEO Huang steps down", "NVDA", 30),
        _item("Nvidia reinstates Huang as CEO", "NVDA", 2),
        _item("Small-cap recalls a product and halts output", "ZZZZ", 1),  # not watched
        _item("Nvidia ships a driver update", "NVDA", 1),  # no impulse
    ]
    imp = pick_impulse(items, ["NVDA", "MSFT"], now=NOW)
    assert imp is not None
    assert imp.root == "NVDA" and "reinstates" in imp.item.title


def test_pick_returns_none_without_a_clear_shock():
    assert pick_impulse([_item("Microsoft updates Teams", "MSFT", 1)], ["MSFT"], now=NOW) is None


def test_exposure_uses_graph_edges_then_curated_map():
    config = load_config()
    edges = [{"src_symbol": "NVDA", "dst_symbol": "TSM", "relationship_type": "foundry_supplier"}]
    out = exposure_for("NVDA", config, edges)
    assert out[0] == {"ticker": "TSM", "role": "Foundry supplier"}
    assert len(out) == 5 and len({x["ticker"] for x in out}) == 5


def test_curated_case_is_the_newest_entry_and_has_sources():
    case = curated_case(load_config())
    assert case["root"] == "NVDA" and case["mode"] == "curated"
    assert case["sources"] and all(s["url"].startswith("https://") for s in case["sources"])


def test_newer_detected_case_wins_and_curated_wins_ties():
    config = load_config()
    imp = pick_impulse(
        [_item("Microsoft Azure outage spreads", "MSFT", 1)],
        ["MSFT"],
        now=NOW + dt.timedelta(days=30),
    )
    assert imp is None  # older than the window relative to that "now"
    imp = pick_impulse(
        [
            NewsItem(
                timestamp=dt.datetime(2026, 12, 14, tzinfo=dt.UTC),
                title="Microsoft Azure outage spreads",
                source="t",
                symbols=["MSFT"],
            )
        ],
        ["MSFT"],
        now=dt.datetime(2026, 12, 14, 6, tzinfo=dt.UTC),
    )
    assert imp is not None
    auto = detected_case(imp, config)
    curated = curated_case(config)
    assert newest(curated, auto)["mode"] == "detected"
    assert newest(curated, {**auto, "event_date": curated["event_date"]})["mode"] == "curated"
