"""Calibration data: fabricated fixed-move rows never reach the priors."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

from backtesting.outcome_filter import (
    FABRICATED_STRATEGIES,
    dedupe_outcomes,
    drop_reason,
    is_real_outcome,
)

REPO = Path(__file__).resolve().parents[1]


def _load_script():
    spec = importlib.util.spec_from_file_location("rebuild_calibration", REPO / "scripts" / "rebuild_calibration.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _row(**kw):
    base = {
        "source": "backtest",
        "scenario_id": "sc",
        "timestamp": "2026-01-01T00:00:00+00:00",
        "strategy": "shock_directed_put_es",
        "regime_key": "CHOPPY__NORMAL",
        "direction": "LONG",
        "instrument": "INDEX_PUT",
        "realized_r": 1.0,
        "exit_reason": "profit_target",
        "entry_date": "2024-01-02",
        "exit_date": "2024-01-03",
        "underlying": "^GSPC",
    }
    base.update(kw)
    return base


@pytest.mark.parametrize("strategy", sorted(FABRICATED_STRATEGIES))
def test_fabricated_strategies_are_dropped(strategy):
    assert drop_reason(_row(strategy=strategy)) == "fabricated_track"


@pytest.mark.parametrize("instrument", ["FX", "RATE_FUTURE", "COMMODITY_FUTURE", "ETF", "CRYPTO"])
def test_fabricated_instruments_are_dropped(instrument):
    assert drop_reason(_row(instrument=instrument)) == "fabricated_track"


def test_real_rows_are_kept_even_without_exit_reason():
    assert is_real_outcome(_row(), strict=True)
    # equity trades closed at scenario end carry no exit_reason but were priced
    assert is_real_outcome(_row(instrument="EQUITY", underlying="TSM", exit_reason=""), strict=True)


def test_strict_mode_requires_a_price_source():
    assert drop_reason(_row(underlying=""), strict=True) == "no_price_source"
    assert drop_reason(_row(exit_date=""), strict=True) == "no_price_source"
    assert drop_reason(_row(price_source="placeholder")) == "no_price_source"
    # the rebuilder's non-strict mode tolerates minimal rows
    assert is_real_outcome({"strategy": "s", "regime_key": "R", "realized_r": 1.0})


def test_script_filters_log_and_moves_prose(tmp_path):
    mod = _load_script()
    outcomes = tmp_path / "trade_outcomes.jsonl"
    rows = [_row(), _row(strategy="fx_macro_trend", instrument="FX", underlying="EURUSD", exit_reason=""), _row(entry_date="2024-01-04", exit_date="2024-01-05")]
    outcomes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    report = mod.filter_outcomes(outcomes, outcomes)
    assert report["rows_before"] == 3 and report["rows_after"] == 2
    assert report["dropped"] == {"fabricated_track": 1}
    kept = [json.loads(line) for line in outcomes.read_text().splitlines()]
    assert all(r["strategy"] != "fx_macro_trend" for r in kept)

    priors = tmp_path / "priors.json"
    priors.write_text(json.dumps({"_schema_version": 1, "priors": {
        "idx_bear_spread": {"UP__LOW": {"blocked_by_regime": True, "n": 0, "_block_reason": "Batch-1/A: policy prose"}},
        "premium_iron_condor": {"TREND__HIGH": {"blocked_by_regime": True, "n": 0, "_block_reason": "trend bleeds condors"},
                                "CHOPPY__NORMAL": {"blocked_by_regime": False, "n": 0, "_note": "new"}},
        "supply_chain_beneficiary": {"CHOPPY__NORMAL": {"blocked_by_regime": True, "n": 125,
                                     "_block_reason": "auto-blocked from outcomes: n=125 sharpe=-1.67 (threshold -0.50)"}},
    }}))
    manual = tmp_path / "manual_regime_blocks.json"
    moved = mod.move_manual_prose(priors, manual)
    assert moved == {"moved_block_reasons": 2, "moved_notes": 1}

    p = json.loads(priors.read_text())["priors"]
    sticky = p["idx_bear_spread"]["UP__LOW"]
    assert "_block_reason" not in sticky and sticky["_block_policy"] == "sticky" and sticky["blocked_by_regime"]
    plain = p["premium_iron_condor"]["TREND__HIGH"]
    assert "_block_reason" not in plain and "_block_policy" not in plain and plain["blocked_by_regime"]
    assert "_note" not in p["premium_iron_condor"]["CHOPPY__NORMAL"]
    # code-generated reasons stay
    assert p["supply_chain_beneficiary"]["CHOPPY__NORMAL"]["_block_reason"].startswith("auto-blocked")

    m = json.loads(manual.read_text())
    assert m["blocks"]["idx_bear_spread"]["UP__LOW"] == {
        "blocked_by_regime": True, "sticky": True, "reason": "Batch-1/A: policy prose"}
    assert m["notes"]["premium_iron_condor"]["CHOPPY__NORMAL"] == "new"

    # idempotent: a second pass moves nothing and loses nothing
    assert mod.move_manual_prose(priors, manual) == {"moved_block_reasons": 0, "moved_notes": 0}
    assert json.loads(manual.read_text())["blocks"] == m["blocks"]


def test_rebuilder_ignores_fabricated_rows_and_keeps_sticky_blocks(tmp_path):
    pytest.importorskip("numpy")
    from backtesting.trade_outcomes import rebuild_priors_from_outcomes

    outcomes = tmp_path / "o.jsonl"
    rows = [_row(strategy="fx_macro_trend", regime_key="X__Y", realized_r=2.0) for _ in range(10)]
    rows += [_row(strategy="idx_bear_spread", regime_key="UP__LOW", realized_r=1.0 + 0.01 * i) for i in range(10)]
    outcomes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    priors = tmp_path / "priors.json"
    priors.write_text(json.dumps({"_schema_version": 1, "priors": {"idx_bear_spread": {"UP__LOW": {
        "blocked_by_regime": True, "n": 0, "_block_source": "manual_regime_blocks.json", "_block_policy": "sticky"}}}}))

    payload = rebuild_priors_from_outcomes(outcomes_path=outcomes, priors_path=priors)
    assert "fx_macro_trend" not in payload["priors"]
    assert payload["_rebuild_rows"] == 10
    cell = payload["priors"]["idx_bear_spread"]["UP__LOW"]
    assert cell["n"] == 10 and cell["sharpe"] > 0
    assert cell["blocked_by_regime"] is True  # positive stats never lift a sticky manual block


def test_script_full_run(tmp_path):
    pytest.importorskip("numpy")
    mod = _load_script()
    outcomes = tmp_path / "o.jsonl"
    rows = [_row(strategy="crypto_momentum", instrument="CRYPTO", underlying="BTC", exit_reason="")] * 7
    rows += [_row(regime_key="DOWN__CRISIS", realized_r=-0.9 - 0.01 * i) for i in range(6)]
    outcomes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    priors = tmp_path / "priors.json"
    priors.write_text(json.dumps({"_schema_version": 1, "priors": {
        "crypto_momentum": {"STRONG__HIGH": {"blocked_by_regime": False, "n": 0, "_note": "ideal crypto momentum"}},
    }}))
    manual = tmp_path / "manual.json"
    assert mod.main(["--outcomes", str(outcomes), "--priors", str(priors), "--manual", str(manual)]) == 0

    payload = json.loads(priors.read_text())
    cell = payload["priors"]["shock_directed_put_es"]["DOWN__CRISIS"]
    assert cell["n"] == 6 and cell["blocked_by_regime"] is True
    assert cell["_block_reason"].startswith("auto-blocked from outcomes")
    assert payload["_rebuild_rows"] == 6
    assert "_note" not in payload["priors"]["crypto_momentum"]["STRONG__HIGH"]


def test_committed_calibration_data_is_clean():
    lines = (REPO / "calibration" / "trade_outcomes.jsonl").read_text().splitlines()
    rows = [json.loads(line) for line in lines if line.strip()]
    assert rows, "outcomes log should not be empty"
    assert all(is_real_outcome(r, strict=True) for r in rows)

    priors = json.loads((REPO / "calibration" / "priors.json").read_text())["priors"]
    for strategy, cells in priors.items():
        for regime, cell in cells.items():
            reason = cell.get("_block_reason")
            assert reason is None or reason.startswith("auto-blocked from outcomes"), (strategy, regime)
            assert "_note" not in cell, (strategy, regime)


def test_reruns_count_each_trade_once(tmp_path):
    first = _row()
    rerun = _row(timestamp="2026-02-01T00:00:00+00:00")  # same trade, later run
    other = _row(entry_date="2024-01-04", exit_date="2024-01-05")
    assert dedupe_outcomes([first, rerun, other]) == [first, other]

    mod = _load_script()
    outcomes = tmp_path / "o.jsonl"
    outcomes.write_text("\n".join(json.dumps(r) for r in [first, rerun, other]) + "\n")
    report = mod.filter_outcomes(outcomes, outcomes)
    assert report["rows_after"] == 2
    assert report["dropped"] == {"duplicate_of_earlier_run": 1}


def test_rebuilder_counts_rerun_copies_once(tmp_path):
    pytest.importorskip("numpy")
    from backtesting.trade_outcomes import rebuild_priors_from_outcomes

    rows = []
    for run in range(5):  # five reruns of the same six trades
        for i in range(6):
            rows.append(_row(timestamp=f"2026-0{run + 1}-01T00:00:00+00:00",
                             entry_date=f"2024-02-0{i + 1}", realized_r=0.5 + 0.1 * i))
    outcomes = tmp_path / "o.jsonl"
    outcomes.write_text("\n".join(json.dumps(r) for r in rows) + "\n")
    priors = tmp_path / "priors.json"
    payload = rebuild_priors_from_outcomes(outcomes_path=outcomes, priors_path=priors)
    assert payload["priors"]["shock_directed_put_es"]["CHOPPY__NORMAL"]["n"] == 6
