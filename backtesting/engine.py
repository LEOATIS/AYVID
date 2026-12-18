"""Institutional-grade backtesting engine.

Multi-asset architecture across 6 asset classes (equities, index F&O, FX, commodities, crypto, ETFs & bonds):

Track 1 — INDEX F&O:
    Trade index futures (ES, NQ, NIFTY, FDAX) and index options across
    all world markets. Uses proper contract multipliers, margin, and
    trailing stops with partial profit-taking.

Track 2 — EQUITY INVESTMENT:
    Long-term stock positions driven by supply chain intelligence,
    deep value, and trend following. No equity options.

Both tracks feed into a unified equity curve with proper P&L attribution.
"""

from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from shared.config import settings
from shared.cost_model import (
    equity_costs,
    future_costs,
    option_costs,
    spread_costs,
)
from shared.logger import get_logger
from shared.types import (
    AlphaHorizon,
    AlphaScore,
    OHLCVBar,
    SignalStatus,
    TradeAction,
    TradeSignal,
)

log = get_logger("backtest")

_DATA_DIR = Path("data_store/ohlcv")
_INDEX_DIR = Path("data_store/indices")
_INTRADAY_DIR = Path("data_store/intraday")

RISK_PER_TRADE_PCT = 0.02
MAX_PORTFOLIO_RISK_PCT = 0.30

# Per-track capital split. Track 1 = F&O / index derivatives; Track 2 =
# equity longs/shorts. The two ledgers are mutually fenced: a loss in
# one track cannot starve sizing in the other. This is what the audit
# flagged — the legacy single-`cash` accumulator made Track 1 / Track 2
# isolation a fiction. Override via env var or settings if a different
# split is desired (e.g. equity-heavy paper deployments).
TRACK1_BUDGET_PCT = 0.50  # F&O budget as fraction of initial equity

# ── Named Historical Shock Scenarios ──────────────────────────
# DEPRECATED: This static dictionary is retained only for the YC
# benchmark report (`cli.app data report --scenarios all`) and for
# regression-testing the backtester against known historical periods.
#
# The production / live path now uses `detect_live_shock()` in
# `data_primitives.extractors.ner_pipeline` which autonomously
# synthesises a `causal_intel` block from the live news stream. New
# shocks should NOT be added to this dictionary — they're discovered
# at runtime.
#
# During a walk-forward run, if `news_feed` is supplied to
# `run_backtest`, the engine will call the autonomous detector on
# every date window and override the static shock_context when a
# real-time signal is present.
SHOCK_SCENARIOS: dict[str, dict] = {
    "us_china_tariff_2018": {
        "name": "US-China Trade War Escalation",
        "start_date": "2018-06-01",
        "end_date": "2018-12-31",
        "tickers": ["AAPL", "BA", "CAT", "DE", "BABA", "JD", "FXI"],
        "indices": ["^GSPC", "^HSI"],
        "description": "Tariff escalation — industrials, tech, China exposure",
        "causal_intel": {
            "shock_type": "trade_war",
            "beneficiary_tickers": ["CAT", "DE"],
            "victim_tickers": ["BABA", "JD", "FXI", "AAPL"],
            "index_bias": {"^GSPC": "BEARISH", "^HSI": "BEARISH"},
            "expected_direction": "BEARISH",
            "causal_chain": "Tariffs → China retaliation → Apple iPhone supply hit → industrial demand fears",
        },
    },
    "powell_pivot_q4_2018": {
        "name": "Q4 2018 Powell Tightening Selloff",
        "start_date": "2018-10-01",
        "end_date": "2018-12-26",
        "tickers": ["AAPL", "MSFT", "AMZN", "NVDA", "GOOG", "META", "NFLX", "AMD", "INTC"],
        "indices": ["^GSPC", "^IXIC", "^DJI"],
        "description": "Fed hike fears + recession scare — broad tech selloff into Christmas Eve low",
        "causal_intel": {
            "shock_type": "monetary_tightening",
            "beneficiary_tickers": [],
            "victim_tickers": ["AAPL", "MSFT", "AMZN", "NVDA", "GOOG", "META", "NFLX", "AMD"],
            "index_bias": {"^GSPC": "BEARISH", "^IXIC": "BEARISH", "^DJI": "BEARISH"},
            "expected_direction": "BEARISH",
            "causal_chain": "Powell 'long way from neutral' → rate-sensitive megacap tech selloff → year-end deleveraging",
            "fx_targets": ["EURUSD", "USDJPY"],
            "rates_targets": ["ZB", "ZN"],
        },
    },
    "boeing_737max_2019": {
        "name": "Boeing 737 MAX Grounding",
        "start_date": "2019-03-10",
        "end_date": "2019-06-28",
        "tickers": ["BA", "AAL", "DAL", "GE"],
        "indices": ["^GSPC", "^DJI"],
        "description": "Ethiopian Airlines crash → global 737 MAX grounding",
        "causal_intel": {
            "shock_type": "regulatory_grounding",
            "beneficiary_tickers": [],
            "victim_tickers": ["BA", "GE"],
            "index_bias": {"^GSPC": "NEUTRAL", "^DJI": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "Crash → FAA grounding → Boeing production halt → GE LEAP engine demand drop → airline capacity squeeze",
        },
    },
    "covid_crash_2020": {
        "name": "COVID-19 Market Crash",
        "start_date": "2020-02-15",
        "end_date": "2020-04-30",
        "tickers": ["AAPL", "MSFT", "BA", "DAL", "AAL", "AMZN", "NFLX", "NVDA", "AMGN", "JNJ"],
        "indices": ["^GSPC", "^IXIC", "^DJI", "^FTSE"],
        "description": "Pandemic crash — travel collapse, tech/pharma divergence",
        "causal_intel": {
            "shock_type": "pandemic",
            "beneficiary_tickers": ["AMZN", "NFLX", "AMGN", "JNJ"],
            "victim_tickers": ["BA", "AAL", "DAL"],
            "index_bias": {
                "^GSPC": "BEARISH",
                "^IXIC": "BEARISH",
                "^DJI": "BEARISH",
                "^FTSE": "BEARISH",
            },
            "expected_direction": "BEARISH",
            "causal_chain": "Pandemic → lockdowns → airline collapse → remote work surge → pharma vaccine race",
            "fx_targets": ["EURUSD", "USDJPY"],
            "commodity_targets": ["CL", "GC"],
            "crypto_targets": ["BTC"],
            "rates_targets": ["ZB", "ZN"],
            "etf_targets": ["GLD", "TLT"],
        },
    },
    "covid_recovery_2020": {
        "name": "Post-COVID Tech Megacap Rally",
        "start_date": "2020-04-15",
        "end_date": "2020-12-31",
        "tickers": [
            "AAPL",
            "MSFT",
            "NVDA",
            "AMZN",
            "NFLX",
            "GOOG",
            "GOOGL",
            "META",
            "AMD",
            "TSM",
            "AVGO",
        ],
        "indices": ["^GSPC", "^IXIC"],
        "description": "Fed liquidity + WFH → tech megacap moonshot",
        "causal_intel": {
            "shock_type": "monetary_easing",
            "beneficiary_tickers": [
                "AAPL",
                "MSFT",
                "NVDA",
                "AMZN",
                "NFLX",
                "GOOG",
                "GOOGL",
                "META",
                "AMD",
                "TSM",
            ],
            "victim_tickers": [],
            "index_bias": {"^GSPC": "BULLISH", "^IXIC": "BULLISH"},
            "expected_direction": "BULLISH",
            "causal_chain": "Fed unlimited QE + WFH demand → semiconductor supercycle → cloud capex surge",
        },
    },
    "suez_canal_2021": {
        "name": "Suez Canal Blockage",
        "start_date": "2021-03-20",
        "end_date": "2021-05-15",
        "tickers": ["FDX", "UPS", "XPO", "MATX", "COST"],
        "indices": ["^GSPC", "^STOXX50E"],
        "description": "Ever Given blocks Suez — shipping, freight, retail inventory shock",
        "causal_intel": {
            "shock_type": "supply_disruption",
            "beneficiary_tickers": ["MATX", "FDX", "UPS", "XPO"],
            "victim_tickers": ["COST"],
            "index_bias": {"^GSPC": "NEUTRAL", "^STOXX50E": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "Suez blockage → shipping rates surge → air-freight overflow → retail inventory delays",
            "commodity_targets": ["CL", "BZ"],
            "etf_targets": ["XLE"],
        },
    },
    "ark_meltdown_2021": {
        "name": "ARK / Hyper-Growth Selloff",
        "start_date": "2021-02-15",
        "end_date": "2021-08-31",
        "tickers": ["ARKK", "ARKG", "NFLX", "AMZN", "IBB", "TSLA", "COIN"],
        "indices": ["^IXIC", "^GSPC"],
        "description": "Rotation out of long-duration growth into value as yields rose",
        "causal_intel": {
            "shock_type": "rotation",
            "beneficiary_tickers": [],
            "victim_tickers": ["ARKK", "ARKG", "IBB", "COIN"],
            "index_bias": {"^IXIC": "BEARISH", "^GSPC": "NEUTRAL"},
            "expected_direction": "BEARISH",
            "causal_chain": "10Y yields spike → DCF compression on long-duration growth → ARK redemptions → reflexive selloff",
        },
    },
    "china_tech_crackdown_2021": {
        "name": "China Big-Tech Regulatory Crackdown",
        "start_date": "2021-07-01",
        "end_date": "2021-12-31",
        "tickers": [
            "BABA",
            "JD",
            "BIDU",
            "FXI",
            "KWEB",
            "9988.HK",
            "9618.HK",
            "0700.HK",
            "1299.HK",
        ],
        "indices": ["^HSI", "000001.SS"],
        "description": "DiDi probe → tutoring crackdown → Tencent fines → Alibaba antitrust",
        "causal_intel": {
            "shock_type": "regulatory",
            "beneficiary_tickers": [],
            "victim_tickers": [
                "BABA",
                "JD",
                "BIDU",
                "FXI",
                "KWEB",
                "9988.HK",
                "9618.HK",
                "0700.HK",
            ],
            "index_bias": {"^HSI": "BEARISH", "000001.SS": "BEARISH"},
            "expected_direction": "BEARISH",
            "causal_chain": "DiDi probe → CSRC tutoring ban → ADR delisting risk → Hang Seng tech wreck",
        },
    },
    "fed_hike_cycle_2022": {
        "name": "2022 Fed Hike Cycle / Tech Bear",
        "start_date": "2022-01-03",
        "end_date": "2022-10-14",
        "tickers": [
            "AAPL",
            "MSFT",
            "AMZN",
            "NVDA",
            "META",
            "NFLX",
            "GOOG",
            "GOOGL",
            "AMD",
            "ARKK",
            "TSLA",
        ],
        "indices": ["^IXIC", "^GSPC", "^DJI"],
        "description": "Fastest hike cycle since 1980s → tech multiple compression",
        "causal_intel": {
            "shock_type": "monetary_tightening",
            "beneficiary_tickers": [],
            "victim_tickers": [
                "AAPL",
                "MSFT",
                "AMZN",
                "NVDA",
                "META",
                "NFLX",
                "GOOG",
                "AMD",
                "ARKK",
                "TSLA",
            ],
            "index_bias": {"^IXIC": "BEARISH", "^GSPC": "BEARISH", "^DJI": "BEARISH"},
            "expected_direction": "BEARISH",
            "causal_chain": "CPI prints → Fed hawkish pivot → 75 bp hikes → DCF crush on tech megacaps",
            "fx_targets": ["EURUSD", "USDJPY", "GBPUSD"],
            "rates_targets": ["ZB", "ZN", "ZF"],
            "etf_targets": ["TLT", "IEF"],
            "crypto_targets": ["BTC", "ETH"],
        },
    },
    "russia_ukraine_2022": {
        "name": "Russia-Ukraine Invasion",
        "start_date": "2022-02-20",
        "end_date": "2022-05-31",
        "tickers": ["BP.L", "LMT", "GLEN.L", "BHP.L"],
        "indices": ["^GSPC", "^STOXX50E", "^FTSE"],
        "description": "Invasion → energy/commodity surge, defense bid",
        "causal_intel": {
            "shock_type": "geopolitical",
            "beneficiary_tickers": ["BP.L", "LMT", "GLEN.L", "BHP.L"],
            "victim_tickers": [],
            "index_bias": {"^GSPC": "NEUTRAL", "^STOXX50E": "BEARISH", "^FTSE": "NEUTRAL"},
            "expected_direction": "MIXED",
            "causal_chain": "Invasion → European gas cut → oil & coal surge → defense spending pivot",
            "fx_targets": ["EURUSD", "USDRUB"],
            "commodity_targets": ["NG", "ZW", "CL"],
            "etf_targets": ["RSX", "XLE"],
            "rates_targets": ["ZB", "ZN"],
        },
    },
    "semiconductor_2022": {
        "name": "Semiconductor Inventory Correction",
        "start_date": "2022-06-01",
        "end_date": "2022-12-31",
        "tickers": [
            "TSM",
            "NVDA",
            "AMD",
            "INTC",
            "ASML",
            "QCOM",
            "AVGO",
            "MU",
            "TXN",
            "LRCX",
            "AMAT",
            "MCHP",
            "ON",
            "NXPI",
        ],
        "indices": ["^IXIC", "^TWII", "^KS11"],
        "description": "Post-COVID demand reset — DRAM/consumer chip inventory glut",
        "causal_intel": {
            "shock_type": "demand_reset",
            "beneficiary_tickers": [],
            "victim_tickers": ["NVDA", "AMD", "MU", "INTC", "AVGO", "QCOM", "MCHP", "ON", "NXPI"],
            "index_bias": {"^IXIC": "BEARISH", "^TWII": "BEARISH", "^KS11": "BEARISH"},
            "expected_direction": "BEARISH",
            "causal_chain": "PC/phone demand collapse → DRAM glut → consumer-chip inventory correction → Asia semi indices crater",
        },
    },
    "uk_mini_budget_2022": {
        "name": "UK Mini-Budget / Gilt Crisis",
        "start_date": "2022-09-15",
        "end_date": "2022-10-31",
        "tickers": ["HSBA.L", "BP.L", "AZN.L", "GSK.L", "GLEN.L", "BHP.L"],
        "indices": ["^FTSE"],
        "description": "Truss tax cuts → gilt rout → BoE intervention",
        "causal_intel": {
            "shock_type": "fiscal_shock",
            "beneficiary_tickers": ["AZN.L", "GSK.L"],
            "victim_tickers": ["HSBA.L"],
            "index_bias": {"^FTSE": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "Mini-budget → gilt rout → GBP collapse → FTSE bank stress / FTSE-100 USD-earner bid",
        },
    },
    "chatgpt_ai_rally_2023": {
        "name": "ChatGPT / Generative-AI Rally",
        "start_date": "2023-01-15",
        "end_date": "2023-07-31",
        "tickers": [
            "NVDA",
            "MSFT",
            "GOOG",
            "GOOGL",
            "META",
            "AMD",
            "AVGO",
            "ASML",
            "TSM",
            "AAPL",
            "AMAT",
            "LRCX",
            "KLAC",
            "2330.TW",
            "005930.KS",
        ],
        "indices": ["^IXIC", "^GSPC", "^TWII", "^KS11"],
        "description": "ChatGPT viral moment → trillion-dollar AI capex thesis",
        "causal_intel": {
            "shock_type": "ai_capex",
            "beneficiary_tickers": [
                "NVDA",
                "MSFT",
                "GOOG",
                "GOOGL",
                "META",
                "AMD",
                "AVGO",
                "ASML",
                "TSM",
                "AMAT",
                "LRCX",
                "KLAC",
                "2330.TW",
                "005930.KS",
            ],
            "victim_tickers": [],
            "index_bias": {
                "^IXIC": "BULLISH",
                "^GSPC": "BULLISH",
                "^TWII": "BULLISH",
                "^KS11": "BULLISH",
            },
            "expected_direction": "BULLISH",
            "causal_chain": "ChatGPT → hyperscaler GPU bid → NVDA Q1 guide → semicap supercycle → Asian fab beneficiaries",
        },
    },
    "svb_collapse_2023": {
        "name": "SVB / Regional Bank Crisis",
        "start_date": "2023-03-01",
        "end_date": "2023-04-30",
        "tickers": ["JPM", "ITUB4.SA", "HSBA.L", "ABN.AS", "INGA.AS"],
        "indices": ["^GSPC", "^STOXX50E", "^FTSE"],
        "description": "SVB run → Signature/First Republic → Credit Suisse → flight to quality",
        "causal_intel": {
            "shock_type": "banking_crisis",
            "beneficiary_tickers": ["JPM"],
            "victim_tickers": ["HSBA.L", "ABN.AS", "INGA.AS"],
            "index_bias": {"^GSPC": "NEUTRAL", "^STOXX50E": "BEARISH", "^FTSE": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "SVB run → regional bank deposit flight → JPM beneficiary bid → European bank contagion",
        },
    },
    "hamas_israel_2023": {
        "name": "Hamas-Israel War",
        "start_date": "2023-10-07",
        "end_date": "2023-12-31",
        "tickers": ["BP.L", "LMT", "AZN.L"],
        "indices": ["^GSPC", "^STOXX50E"],
        "description": "Oct 7 attack → defense bid, oil tail risk, regional escalation fear",
        "causal_intel": {
            "shock_type": "geopolitical",
            "beneficiary_tickers": ["BP.L", "LMT"],
            "victim_tickers": [],
            "index_bias": {"^GSPC": "NEUTRAL", "^STOXX50E": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "Oct 7 attack → defense order pipeline → oil risk-premium → Europe energy import stress",
            "commodity_targets": ["CL", "BZ", "GC"],
            "fx_targets": ["USDILS"],
        },
    },
    "red_sea_2023": {
        "name": "Red Sea / Houthi Shipping Attacks",
        "start_date": "2023-11-15",
        "end_date": "2024-03-31",
        "tickers": ["ZIM", "MATX", "FDX", "UPS", "XPO", "BP.L"],
        "indices": ["^GSPC", "^STOXX50E"],
        "description": "Houthi attacks → Cape rerouting → freight rate spike",
        "causal_intel": {
            "shock_type": "supply_disruption",
            "beneficiary_tickers": ["ZIM", "MATX", "BP.L"],
            "victim_tickers": [],
            "index_bias": {"^GSPC": "NEUTRAL", "^STOXX50E": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "Houthi attacks → Suez avoidance → 14-day longer Cape route → container freight spike → tanker bid",
            "commodity_targets": ["CL", "BZ"],
        },
    },
    "nvidia_blowout_2024": {
        "name": "NVIDIA Q4 Blowout / AI Capex Phase 2",
        "start_date": "2024-02-01",
        "end_date": "2024-06-28",
        "tickers": [
            "NVDA",
            "AMD",
            "MU",
            "AVGO",
            "ASML",
            "TSM",
            "AMAT",
            "LRCX",
            "MSFT",
            "GOOG",
            "GOOGL",
            "META",
            "2330.TW",
            "005930.KS",
            "000660.KS",
        ],
        "indices": ["^IXIC", "^GSPC", "^TWII", "^KS11"],
        "description": "NVDA Q4 FY24 print → datacentre revenue +400% YoY → second AI leg",
        "causal_intel": {
            "shock_type": "ai_capex",
            "beneficiary_tickers": [
                "NVDA",
                "AMD",
                "MU",
                "AVGO",
                "ASML",
                "TSM",
                "AMAT",
                "LRCX",
                "MSFT",
                "GOOG",
                "META",
                "2330.TW",
                "005930.KS",
                "000660.KS",
            ],
            "victim_tickers": [],
            "index_bias": {
                "^IXIC": "BULLISH",
                "^GSPC": "BULLISH",
                "^TWII": "BULLISH",
                "^KS11": "BULLISH",
            },
            "expected_direction": "BULLISH",
            "causal_chain": "NVDA Q4 print → hyperscaler reaffirm → HBM (SK Hynix) bid → TSMC CoWoS bottleneck → Asia semi melt-up",
        },
    },
    "yen_carry_unwind_2024": {
        "name": "Yen Carry Trade Unwind",
        "start_date": "2024-07-15",
        "end_date": "2024-09-15",
        "tickers": ["7203.T", "6758.T", "6861.T", "9984.T", "9433.T", "NVDA", "AAPL"],
        "indices": ["^N225", "^IXIC", "^GSPC"],
        "description": "BoJ Aug-1 hike → JPY surge → carry-trade margin liquidation → Aug-5 Black Monday",
        "causal_intel": {
            "shock_type": "fx_unwind",
            "beneficiary_tickers": [],
            "victim_tickers": ["7203.T", "6758.T", "6861.T", "9984.T", "9433.T", "NVDA", "AAPL"],
            "index_bias": {"^N225": "BEARISH", "^IXIC": "BEARISH", "^GSPC": "BEARISH"},
            "expected_direction": "BEARISH",
            "causal_chain": "BoJ hike → JPY surge → carry-trade liquidation → Topix -12% in 3 days → US tech contagion",
            "fx_targets": ["USDJPY", "EURJPY", "AUDJPY"],
            "rates_targets": ["ZN"],
        },
    },
    "trump_election_rally_2024": {
        "name": "Trump 2.0 Election Rally",
        "start_date": "2024-11-01",
        "end_date": "2024-12-31",
        "tickers": ["JPM", "CAT", "DE", "GE", "BA", "TSLA", "COIN"],
        "indices": ["^GSPC", "^DJI", "^RUT"],
        "description": "Nov-5 win → deregulation/tax-cut bid → small-cap & domestic industrial rally",
        "causal_intel": {
            "shock_type": "political",
            "beneficiary_tickers": ["JPM", "CAT", "DE", "GE", "TSLA", "COIN"],
            "victim_tickers": [],
            "index_bias": {"^GSPC": "BULLISH", "^DJI": "BULLISH", "^RUT": "BULLISH"},
            "expected_direction": "BULLISH",
            "causal_chain": "Trump win → deregulation/tax-cut narrative → bank dereg → infra spend → Tesla/COIN crypto bid → small-cap reflation",
            "crypto_targets": ["BTC", "ETH"],
            "fx_targets": ["EURUSD", "USDMXN"],
            "commodity_targets": ["CL"],
        },
    },
    "deepseek_jan_2025": {
        "name": "DeepSeek R1 / China AI Shock",
        "start_date": "2025-01-20",
        "end_date": "2025-03-31",
        "tickers": ["NVDA", "AMD", "ASML", "AVGO", "BABA", "JD", "BIDU", "MSFT", "GOOG", "META"],
        "indices": ["^IXIC", "^HSI", "^GSPC"],
        "description": "DeepSeek R1 release → AI capex re-rating fears → China tech bid",
        "causal_intel": {
            "shock_type": "ai_capex_doubt",
            "beneficiary_tickers": ["BABA", "JD", "BIDU"],
            "victim_tickers": ["NVDA", "AMD", "ASML", "AVGO"],
            "index_bias": {"^IXIC": "BEARISH", "^HSI": "BULLISH", "^GSPC": "BEARISH"},
            "expected_direction": "MIXED",
            "causal_chain": "DeepSeek R1 efficiency claim → US AI capex re-rating fear → NVDA -17% Jan-27 → China AI ecosystem bid",
            "crypto_targets": ["BTC"],
        },
    },
}


async def run_scenario_backtest(
    scenario_name: str,
    initial_equity: float = 1_000_000.0,
    **kwargs,
) -> BacktestResult:
    """Run a backtest targeting a named historical shock scenario.

    This is the legacy, hindsight mode: it feeds the hand-written
    ``causal_intel`` (beneficiaries, victims, index_bias,
    expected_direction) into the engine. For an honest rerun use
    ``backtesting.point_in_time.run_pit_scenario`` (or the
    ``backtesting.pit_rerun`` CLI), which keeps only what was knowable on
    the shock date.
    """
    if kwargs.get("point_in_time"):
        raise ValueError(
            "run_scenario_backtest uses hand-written SHOCK_SCENARIOS intel and "
            "cannot run in point-in-time mode; use "
            "backtesting.point_in_time.run_pit_scenario instead"
        )
    if scenario_name not in SHOCK_SCENARIOS:
        available = ", ".join(SHOCK_SCENARIOS.keys())
        raise ValueError(f"Unknown scenario '{scenario_name}'. Available: {available}")

    scenario = SHOCK_SCENARIOS[scenario_name]
    combined_tickers = list(set(scenario["tickers"]))
    indices_for_scenario = scenario.get("indices", [])

    log.info(
        f"Running scenario backtest: {scenario['name']} "
        f"({scenario['start_date']} → {scenario['end_date']})"
    )

    causal = scenario.get("causal_intel", {})
    shock_ctx = {
        "supply_chain_shock": True,
        "shock_source": scenario["name"],
        "shock_tickers": set(scenario["tickers"]),
        "shock_magnitude": -0.08,
        "causal_intel": causal,
        "beneficiary_tickers": set(causal.get("beneficiary_tickers", [])),
        "victim_tickers": set(causal.get("victim_tickers", [])),
        "index_bias": causal.get("index_bias", {}),
    }

    # Pass the scenario's indices explicitly. This used to clear and refill
    # the module-global TRADEABLE_INDEX_SYMBOLS, which leaked between runs
    # (and between concurrent callers) whenever an exception escaped.
    result = await run_backtest(
        tickers=combined_tickers,
        initial_equity=initial_equity,
        start_date=scenario["start_date"],
        end_date=scenario["end_date"],
        shock_context=shock_ctx,
        index_symbols=list(indices_for_scenario),
        **kwargs,
    )

    result.metadata = result.metadata or {}
    result.metadata["scenario"] = scenario_name
    result.metadata["scenario_name"] = scenario["name"]
    result.metadata["scenario_description"] = scenario["description"]

    # Append closed trades to the outcomes log for priors recalibration.
    # Any exception here is non-fatal: a failed log write must never
    # mask the backtest result itself. The priors feedback loop is a
    # separate concern and can be retried.
    try:
        from backtesting.trade_outcomes import append_backtest_outcomes

        append_backtest_outcomes(result, scenario_id=scenario_name)
    except Exception as exc:
        log.warning(f"trade_outcomes append failed for scenario {scenario_name}: {exc}")
    return result


def _nth_weekday_of_month(year: int, month: int, weekday: int, n: int) -> dt.date:
    """Return the n-th occurrence of a weekday (0=Mon..6=Sun) in a month."""
    first = dt.date(year, month, 1)
    offset = (weekday - first.weekday()) % 7
    return first + dt.timedelta(days=offset + 7 * (n - 1))


def _last_weekday_of_month(year: int, month: int, weekday: int) -> dt.date:
    """Return the last occurrence of a weekday in a month."""
    import calendar

    last_day = calendar.monthrange(year, month)[1]
    d = dt.date(year, month, last_day)
    while d.weekday() != weekday:
        d -= dt.timedelta(days=1)
    return d


def _next_expiry(trade_date: dt.date, rule: str) -> dt.date:
    """Find the next expiry date on or after trade_date for a given rule."""
    y, m = trade_date.year, trade_date.month

    for month_offset in range(4):
        cm = m + month_offset
        cy = y + (cm - 1) // 12
        cm = ((cm - 1) % 12) + 1

        if rule == "3rd_fri":
            exp = _nth_weekday_of_month(cy, cm, 4, 3)  # Fri=4
        elif rule == "3rd_thu":
            exp = _nth_weekday_of_month(cy, cm, 3, 3)
        elif rule == "3rd_wed":
            exp = _nth_weekday_of_month(cy, cm, 2, 3)
        elif rule == "last_thu":
            exp = _last_weekday_of_month(cy, cm, 3)
        elif rule == "2nd_fri":
            exp = _nth_weekday_of_month(cy, cm, 4, 2)
        elif rule == "2nd_thu":
            exp = _nth_weekday_of_month(cy, cm, 3, 2)
        elif rule == "2nd_last_bd":
            import calendar

            last_day = calendar.monthrange(cy, cm)[1]
            d = dt.date(cy, cm, last_day)
            bd_count = 0
            while bd_count < 2:
                if d.weekday() < 5:
                    bd_count += 1
                if bd_count < 2:
                    d -= dt.timedelta(days=1)
            exp = d
        elif rule == "wed_near_15th":
            d = dt.date(cy, cm, 15)
            while d.weekday() != 2:  # Wed
                d += dt.timedelta(days=1)
            exp = d
        else:
            exp = _nth_weekday_of_month(cy, cm, 4, 3)

        if exp >= trade_date:
            return exp
    return trade_date + dt.timedelta(days=30)


def _next_weekly_expiry(trade_date: dt.date, rule: str) -> dt.date:
    """Find the nearest weekly option expiry on or after trade_date."""
    if rule == "weekly_thu":
        target_wd = 3
    elif rule == "weekly_fri":
        target_wd = 4
    else:
        return _next_expiry(trade_date, rule.replace("weekly_", "3rd_"))

    d = trade_date
    while d.weekday() != target_wd:
        d += dt.timedelta(days=1)
    if d == trade_date:
        d += dt.timedelta(days=7)
    return d


def _compute_lots_from_risk(
    available_capital: float,
    stop_loss_pts: float,
    multiplier: int,
    usd_rate: float,
    risk_pct: float = RISK_PER_TRADE_PCT,
) -> int:
    """Institutional lot sizing: risk 2% of available capital per trade.

    lots = floor(risk_amount / (stop_loss_distance_pts * multiplier * usd_rate))

    Returns 0 when one lot already risks more than the budget, or when the
    per-lot risk cannot be computed. Callers must skip the trade on 0: the
    old ``max(1, ...)`` floor bought a lot the risk budget had refused.
    """
    risk_amount = available_capital * risk_pct
    risk_per_lot = stop_loss_pts * multiplier * usd_rate
    if risk_per_lot <= 0 or risk_amount <= 0:
        return 0
    return max(0, int(risk_amount / risk_per_lot))


def _cap_lots_by_budget(lots: int, cost_per_lot: float, budget: float) -> int:
    """Reduce ``lots`` so that ``lots * cost_per_lot`` fits in ``budget``.

    Never raises the count, and returns 0 (skip) when a single lot does
    not fit. ``cost_per_lot`` is margin for futures, premium for options.
    """
    if lots <= 0 or cost_per_lot <= 0:
        return 0
    if lots * cost_per_lot <= budget:
        return lots
    return max(0, int(budget / cost_per_lot))


def _option_lots(
    available_capital: float,
    stop_dist_pts: float,
    cost_per_lot_usd: float,
    multiplier: int,
    usd_rate: float,
    days_to_expiry: int,
) -> int:
    """Lots for a single option or spread. 0 means skip the trade.

    Risk sizing (2% of capital over the stop distance), scaled down for
    very short-dated contracts, then capped so total premium stays within
    MAX_PORTFOLIO_RISK_PCT of capital. No step rounds up to 1: if the
    budget cannot afford one lot, no lot is bought.
    """
    lots = _compute_lots_from_risk(available_capital, stop_dist_pts, multiplier, usd_rate)
    dte_scale = min(1.0, days_to_expiry / 5.0)
    lots = int(lots * dte_scale)
    return _cap_lots_by_budget(
        lots, cost_per_lot_usd, available_capital * MAX_PORTFOLIO_RISK_PCT
    )


def _realized_r(pnl_usd: float, risk_usd: float) -> float:
    """Realised R-multiple. Deliberately unclipped.

    The engine used to clamp anything below -1R back to -1R and rewrite
    ``pnl_usd`` to ``-risk_usd``. A gap through the stop is a real loss,
    so the booked P&L and the R figure must both show it.
    """
    return pnl_usd / max(risk_usd, 0.01)


# ── Option spreads ──────────────────────────────────────────────
# A spread is a list of legs (strike, "CALL"|"PUT", qty) with qty +1 for a
# bought leg and -1 for a sold leg. Its signed value is the sum of the legs:
# positive for a net debit, negative for a net credit. P&L in points is
# always value_now - value_at_entry. The engine used to read every spread
# as "long decision.strike, short second_leg.strike", which booked credit
# spreads and iron condors (direction "SHORT") as the debit spread they
# are the mirror image of, i.e. with the wrong P&L sign.
SpreadLeg = tuple[float, str, int]


def _spread_legs(
    direction: str, strike: float | None, second_leg: dict[str, Any] | None
) -> list[SpreadLeg] | None:
    """Translate an orchestrator spread decision into explicit legs.

    Returns None when the decision does not describe a structure we can
    price; the caller skips the trade rather than inventing a strike.
    """
    leg = second_leg or {}
    if strike is None:
        return None
    if {"put_short", "put_long", "call_long"} <= set(leg):
        # Iron condor: decision.strike is the short call.
        return [
            (float(strike), "CALL", -1),
            (float(leg["call_long"]), "CALL", +1),
            (float(leg["put_short"]), "PUT", -1),
            (float(leg["put_long"]), "PUT", +1),
        ]
    if "strike" not in leg:
        return None
    primary = +1 if direction == "LONG" else -1
    leg_dir = str(leg.get("direction", "")).upper()
    second = +1 if leg_dir == "LONG" else -1 if leg_dir == "SHORT" else -primary
    opt_type = str(leg.get("type", "CALL")).upper()
    return [(float(strike), opt_type, primary), (float(leg["strike"]), opt_type, second)]


def _spread_value(legs: list[SpreadLeg], S: float, T: float, r: float, sigma: float) -> float:
    from execution_engine.math.options_pricing import black_scholes

    return float(sum(q * black_scholes(S, K, T, r, sigma, t) for K, t, q in legs))


def _spread_payoff(legs: list[SpreadLeg], S: float) -> float:
    return float(
        sum(q * (max(S - K, 0.0) if t == "CALL" else max(K - S, 0.0)) for K, t, q in legs)
    )


def _spread_bounds(legs: list[SpreadLeg], entry_value: float) -> tuple[float, float]:
    """(max_loss_pts, max_profit_pts) at expiry, both >= 0.

    The payoff is piecewise linear with kinks at the strikes, so checking
    every strike plus both far wings is exact for defined-risk structures.
    """
    strikes = sorted({K for K, _, _ in legs})
    probes = [0.0, *strikes, strikes[-1] * 10.0]
    pnls = [_spread_payoff(legs, s) - entry_value for s in probes]
    return max(0.0, -min(pnls)), max(0.0, max(pnls))


def _equity_open_cash(shares: int, entry_price: float) -> float:
    """Cash set aside when an equity position opens, LONG or SHORT.

    LONG pays for the shares; SHORT posts the same notional as collateral.
    Keeping both as ``shares * entry`` lets one formula mark and close both
    sides (see ``_equity_mark_value``).
    """
    return shares * entry_price


def _equity_mark_value(pos: BacktestTrade, price: float) -> float:
    """Mark-to-market value of an open equity position.

    Collateral plus signed unrealised P&L: for a LONG this is
    ``shares * price``; for a SHORT it rises as the price falls. The old
    code marked every position at ``shares * price``, so a short gained
    when the stock went up.
    """
    sign = 1.0 if pos.signal.action == TradeAction.LONG else -1.0
    return pos.shares * pos.entry_price + sign * (price - pos.entry_price) * pos.shares


def _equity_close_cash(pos: BacktestTrade) -> float:
    """Cash returned when a closed equity position settles.

    Collateral back plus net P&L (``pos.pnl`` already has commissions and
    slippage taken off), so costs reach the equity curve.
    """
    return pos.shares * pos.entry_price + pos.pnl


@dataclass
class BacktestTrade:
    signal: TradeSignal
    entry_price: float
    entry_date: dt.datetime
    exit_price: float | None = None
    exit_date: dt.datetime | None = None
    shares: int = 0
    pnl: float = 0.0
    pnl_pct: float = 0.0
    hold_days: int = 0
    stop_loss_price: float = 0.0
    take_profit_price: float = 0.0
    # Per-trade diagnostic fields captured at entry so the trade
    # outcomes logger (``backtesting.trade_outcomes``) and the priors
    # recalibrator can group closed trades by the (strategy, regime)
    # cell the orchestrator put them in. The regime_key matches the
    # format `_compose_regime_key` uses in strategy_orchestrator so the
    # priors.json bucket lookup is consistent.
    regime_key: str = ""
    strategy_name: str = ""
    conviction: float = 0.0
    expected_r: float = 0.0
    exit_reason: str = ""
    # Dollars of risk per share at entry (|entry - initial_stop|).
    # Pinned at construction so the Batch-2/E pyramid trail keeps
    # computing correct R-multiples after the stop has ratcheted
    # past breakeven — the live stop can't be used to recover 1R
    # once it has moved through entry.
    initial_risk_per_share: float = 0.0
    # Partial profit and breakeven stop tracking (Part 6 win-rate optimization)
    # Round-trip transaction costs booked at close (already subtracted
    # from ``pnl``). Kept per trade so reports can show them.
    costs_usd: float = 0.0
    commission_usd: float = 0.0
    slippage_usd: float = 0.0
    partial_1r_closed: bool = False  # True after 40% closed at +1R
    partial_2r_closed: bool = False  # True after 30% closed at +2R
    stop_moved_to_be: bool = False  # True after stop moved to breakeven

    @property
    def is_closed(self) -> bool:
        return self.exit_price is not None


@dataclass
class BacktestResult:
    start_date: dt.datetime
    end_date: dt.datetime
    initial_equity: float
    final_equity: float
    total_return_pct: float = 0.0
    annualized_return_pct: float = 0.0
    sharpe_ratio: float = 0.0
    max_drawdown_pct: float = 0.0
    total_trades: int = 0
    winning_trades: int = 0
    losing_trades: int = 0
    win_rate: float = 0.0
    avg_win_pct: float = 0.0
    avg_loss_pct: float = 0.0
    avg_hold_days: float = 0.0
    profit_factor: float = 0.0
    trades: list[BacktestTrade] = field(default_factory=list)
    fno_trade_log: list[Any] = field(default_factory=list)
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    shocks_analyzed: int = 0
    signals_generated: int = 0
    signals_executed: int = 0
    signals_filtered: int = 0
    extra_stats: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] | None = field(default=None)

    def to_dict(self) -> dict[str, Any]:
        d = {
            "period": f"{self.start_date.date()} → {self.end_date.date()}",
            "initial_equity": self.initial_equity,
            "final_equity": round(self.final_equity, 2),
            "total_return_pct": round(self.total_return_pct, 2),
            "annualized_return_pct": round(self.annualized_return_pct, 2),
            "sharpe_ratio": round(self.sharpe_ratio, 2),
            "max_drawdown_pct": round(self.max_drawdown_pct, 2),
            "total_trades": self.total_trades,
            "win_rate": round(self.win_rate, 2),
            "avg_hold_days": round(self.avg_hold_days, 1),
            "profit_factor": round(self.profit_factor, 2),
            "shocks_analyzed": self.shocks_analyzed,
            "signals_generated": self.signals_generated,
            "signals_filtered": self.signals_filtered,
        }
        if self.extra_stats:
            d["extra_stats"] = self.extra_stats
        return d


def _load_local_bars(symbol: str) -> list[OHLCVBar]:
    """Load OHLCV bars for a ticker.

    Uses the Polars-backed fast path when available (~10× faster on
    large symbols), with a transparent fallback to the original per-line
    Pydantic loader so behaviour is identical when Polars is missing.
    """
    try:
        from data_primitives.loaders.polars_loader import load_bars as _polars_load_bars

        bars = _polars_load_bars(symbol)
        if bars:
            return bars
    except Exception:
        pass
    path = _DATA_DIR / f"{symbol}.jsonl"
    if not path.exists():
        return []
    bars: list[OHLCVBar] = []
    for line in path.read_text().strip().split("\n"):
        if line.strip():
            try:
                bars.append(OHLCVBar.model_validate_json(line))
            except Exception:
                continue
    bars.sort(key=lambda b: b.timestamp)
    return bars


def _load_index_bars(symbol: str) -> list[OHLCVBar]:
    """Load index OHLCV bars from data_store/indices/."""
    safe_name = symbol.replace("^", "").replace(".", "_")
    path = _INDEX_DIR / f"{safe_name}.jsonl"
    if not path.exists():
        return []
    bars: list[OHLCVBar] = []
    for line in path.read_text().strip().split("\n"):
        if line.strip():
            try:
                bars.append(OHLCVBar.model_validate_json(line))
            except Exception:
                continue
    bars.sort(key=lambda b: b.timestamp)
    return bars


def _save_index_bars(symbol: str, bars: list[OHLCVBar]) -> None:
    """Persist index bars to data_store/indices/."""
    _INDEX_DIR.mkdir(parents=True, exist_ok=True)
    safe_name = symbol.replace("^", "").replace(".", "_")
    path = _INDEX_DIR / f"{safe_name}.jsonl"
    with open(path, "w") as f:
        for bar in bars:
            f.write(bar.model_dump_json() + "\n")


def _save_equity_bars(symbol: str, bars: list[OHLCVBar]) -> None:
    """Persist equity bars to data_store/ohlcv/."""
    _DATA_DIR.mkdir(parents=True, exist_ok=True)
    path = _DATA_DIR / f"{symbol}.jsonl"
    with open(path, "w") as f:
        for bar in bars:
            f.write(bar.model_dump_json() + "\n")


# ── Data Refresh & Smart Screening ───────────────────────────


async def refresh_all_data(days: int | None = None) -> dict[str, Any]:
    if days is None:
        days = settings.SCREEN_LOOKBACK_DAYS
    """Refresh ALL data before backtesting — the AI-native pipeline.

    1. Fetch fresh OHLCV for all world indices
    2. Screen & rank the best equities dynamically
    3. Fetch fresh OHLCV for top-ranked equities
    4. Return stats on what was refreshed

    This ensures every backtest uses the freshest data and the best
    dynamically-selected stocks — not a stale hardcoded list.
    """
    from data_primitives.extractors.openbb_client import fetch_ohlcv
    from graph_intelligence.agents.strategy_orchestrator import TRADEABLE_INDEX_SYMBOLS

    stats: dict[str, Any] = {"indices_refreshed": 0, "equities_refreshed": 0, "errors": []}

    # ── Step 1: Refresh all world indices ─────────────────────────
    log.info("Refreshing world index data...")
    for idx_sym in TRADEABLE_INDEX_SYMBOLS:
        try:
            bars = await fetch_ohlcv(idx_sym, days=days)
            if bars and len(bars) >= 20:
                _save_index_bars(idx_sym, bars)
                stats["indices_refreshed"] += 1
        except Exception as exc:
            log.debug(f"Index refresh skip {idx_sym}: {exc}")

    log.info(f"Refreshed {stats['indices_refreshed']}/{len(TRADEABLE_INDEX_SYMBOLS)} indices")

    # ── Step 2: Screen best equities dynamically ──────────────────
    log.info("Screening best equities from global universe...")
    top_tickers = await screen_best_equities(days=days)
    stats["equities_screened"] = len(top_tickers)

    # ── Step 3: Fetch fresh OHLCV for top equities ────────────────
    log.info(f"Fetching OHLCV for {len(top_tickers)} screened equities...")
    for ticker in top_tickers:
        try:
            bars = await fetch_ohlcv(ticker, days=days)
            if bars and len(bars) >= 20:
                _save_equity_bars(ticker, bars)
                stats["equities_refreshed"] += 1
        except Exception as exc:
            log.debug(f"Equity refresh skip {ticker}: {exc}")

    log.info(
        f"Data refresh complete: {stats['indices_refreshed']} indices, "
        f"{stats['equities_refreshed']} equities"
    )
    return stats


async def screen_best_equities(
    days: int | None = None,
    top_n: int | None = None,
) -> list[str]:
    """AI-native equity screener: rank the global universe by multi-factor score.

    Factors (equal-weighted composite):
    - Momentum: 20d return + 5d return (trend confirmation)
    - Value: 20d drawdown from peak (oversold = opportunity)
    - Quality: Hurst exponent > 0.5 (trending, not random walk)
    - Volume: relative volume spike (institutional interest)
    - Volatility: realized vol (higher vol = more alpha opportunity)

    Returns the top_n tickers sorted by composite score.
    """
    if days is None:
        days = settings.SCREEN_LOOKBACK_DAYS
    if top_n is None:
        top_n = settings.SCREEN_TOP_N
    from data_primitives.extractors.openbb_client import fetch_ohlcv
    from data_primitives.extractors.universe_builder import GLOBAL_EQUITY_SCREENS

    all_tickers: list[str] = []
    for region, tickers in GLOBAL_EQUITY_SCREENS.items():
        all_tickers.extend(tickers)
    all_tickers = sorted(set(all_tickers))

    # First check local data, then fetch missing
    ticker_scores: list[tuple[str, float]] = []

    for ticker in all_tickers:
        bars = _load_local_bars(ticker)
        if not bars or len(bars) < 30:
            continue

        closes = np.array([b.close for b in bars])
        volumes = np.array([b.volume for b in bars], dtype=float)

        if len(closes) < 30:
            continue

        # Momentum factor: 20d + 5d returns
        ret_20d = closes[-1] / closes[-21] - 1 if len(closes) >= 21 else 0.0
        ret_5d = closes[-1] / closes[-6] - 1 if len(closes) >= 6 else 0.0
        momentum = ret_20d * 0.6 + ret_5d * 0.4

        # Value factor: how far below 20d high (oversold depth)
        high_20d = float(np.max(closes[-20:]))
        drawdown = (closes[-1] / high_20d - 1) if high_20d > 0 else 0.0
        value = -drawdown  # deeper drawdown = more value opportunity

        # Quality: Hurst exponent (trending > 0.5)
        if len(closes) >= 20:
            log_ret = np.diff(np.log(closes[-21:]))
            hurst = _compute_hurst_fast(closes[-30:])
        else:
            hurst = 0.5

        # Volume factor: recent vs average
        avg_vol = float(np.mean(volumes[-20:])) if len(volumes) >= 20 else 1.0
        recent_vol = float(np.mean(volumes[-3:])) if len(volumes) >= 3 else avg_vol
        vol_ratio = recent_vol / max(avg_vol, 1) if avg_vol > 0 else 1.0

        # Realized vol (higher = more opportunity for active trading)
        if len(closes) >= 21:
            log_returns = np.diff(np.log(closes[-21:]))
            rv = float(np.std(log_returns, ddof=1) * np.sqrt(252))
        else:
            rv = 0.20

        # Composite score (each factor normalized to ~0-1 range)
        score = (
            abs(momentum) * 2.0  # strong movers either direction
            + value * 1.5  # oversold = value
            + max(hurst - 0.45, 0) * 3.0  # trending stocks
            + max(vol_ratio - 1.0, 0) * 1.0  # volume spikes
            + min(rv, 0.80) * 0.5  # volatile enough for alpha
        )
        ticker_scores.append((ticker, score))

    # Also try to fetch and score tickers we don't have locally
    locally_missing: list[str] = [t for t in all_tickers if not _load_local_bars(t)]
    if locally_missing:
        log.info(f"Fetching {min(len(locally_missing), 30)} missing equities for screening...")
        for ticker in locally_missing[:30]:
            try:
                bars = await fetch_ohlcv(ticker, days=days)
                if bars and len(bars) >= 30:
                    _save_equity_bars(ticker, bars)
                    closes = np.array([b.close for b in bars])
                    ret_20d = closes[-1] / closes[-21] - 1 if len(closes) >= 21 else 0.0
                    score = abs(ret_20d) * 2.0
                    ticker_scores.append((ticker, score))
            except Exception:
                pass

    ticker_scores.sort(key=lambda x: x[1], reverse=True)
    top = [t for t, _ in ticker_scores[:top_n]]
    log.info(f"Screened {len(ticker_scores)} equities, selected top {len(top)}")
    return top


def _compute_metrics(
    trades: list[BacktestTrade],
    equity_curve: list[float],
    initial_equity: float,
    days: int,
    span_days: float | None = None,
) -> dict[str, float]:
    """Trade stats from ``trades``; curve stats (return, Sharpe, max DD)
    from ``equity_curve`` regardless of whether there are equity trades,
    so F&O-only runs still get real curve metrics.

    ``span_days`` is the calendar span the curve actually covers (first
    to last curve date). When given it annualises the return instead of
    ``days``, which is only the trailing-lookback knob and is ignored by
    start/end-date runs.
    """
    closed = [t for t in trades if t.is_closed]
    winners = [t for t in closed if t.pnl > 0]
    losers = [t for t in closed if t.pnl <= 0]

    final_eq = equity_curve[-1] if equity_curve else initial_equity
    total_return = (final_eq / initial_equity - 1) * 100 if initial_equity > 0 else 0.0
    period_days = span_days if span_days is not None and span_days > 0 else days
    years = max(period_days / 365.25, 0.01)
    if initial_equity > 0 and final_eq > 0:
        ann_return = ((final_eq / initial_equity) ** (1 / years) - 1) * 100
    else:
        ann_return = -100.0 if initial_equity > 0 else 0.0

    if len(equity_curve) > 1:
        daily_returns = np.diff(equity_curve) / np.array(equity_curve[:-1])
        sharpe = (np.mean(daily_returns) / max(np.std(daily_returns), 1e-10)) * np.sqrt(252)
    else:
        sharpe = 0.0

    peak = initial_equity
    max_dd = 0.0
    for eq in equity_curve:
        peak = max(peak, eq)
        dd = (peak - eq) / peak * 100
        max_dd = max(max_dd, dd)

    gross_win = sum(t.pnl for t in winners)
    gross_loss = abs(sum(t.pnl for t in losers))
    profit_factor = gross_win / max(gross_loss, 1e-10) if closed else 0

    return {
        "total_return_pct": total_return,
        "annualized_return_pct": ann_return,
        "sharpe_ratio": float(sharpe),
        "max_drawdown_pct": max_dd,
        "win_rate": len(winners) / max(len(closed), 1) * 100,
        "avg_win_pct": float(np.mean([t.pnl_pct for t in winners])) if winners else 0,
        "avg_loss_pct": float(np.mean([t.pnl_pct for t in losers])) if losers else 0,
        "avg_hold_days": float(np.mean([t.hold_days for t in closed])) if closed else 0,
        "profit_factor": profit_factor,
    }


def _build_dynamic_supply_chain(
    all_bars: dict[str, list[OHLCVBar]],
    corr_threshold: float = 0.50,
) -> dict[str, list[str]]:
    """Dynamically build supply chain map from price correlations.

    Replaces all hardcoded supply chain maps. At runtime, the actual
    Neo4j graph is used; this is the backtesting fallback.
    """
    tickers = list(all_bars.keys())
    if len(tickers) < 2:
        return {}

    returns_map: dict[str, np.ndarray] = {}
    for t, bars in all_bars.items():
        closes = np.array([b.close for b in bars[-60:]])
        if len(closes) > 5:
            returns_map[t] = np.diff(np.log(closes))

    chain_map: dict[str, list[str]] = {}
    ticker_list = list(returns_map.keys())

    for i, t1 in enumerate(ticker_list):
        neighbours: list[tuple[str, float]] = []
        for t2 in ticker_list:
            if t1 == t2:
                continue
            r1, r2 = returns_map[t1], returns_map.get(t2, np.array([]))
            n = min(len(r1), len(r2))
            if n < 8:
                continue
            corr = float(np.corrcoef(r1[-n:], r2[-n:])[0, 1])
            if abs(corr) > corr_threshold:
                neighbours.append((t2, abs(corr)))
        neighbours.sort(key=lambda x: x[1], reverse=True)
        if neighbours:
            chain_map[t1] = [t for t, _ in neighbours[:6]]

    return chain_map


def _discover_pairs_from_data(
    closes_dict: dict[str, np.ndarray],
    corr_threshold: float = 0.60,
    max_pairs: int = 50,
) -> list[tuple[str, str]]:
    """Dynamically discover correlated pairs from available price data.

    Replaces all hardcoded pair lists. Pairs are found by computing
    rolling return correlations across all available tickers.
    """
    tickers = list(closes_dict.keys())
    if len(tickers) < 2:
        return []

    returns_map: dict[str, np.ndarray] = {}
    for t, c in closes_dict.items():
        if len(c) >= 15:
            returns_map[t] = np.diff(np.log(c[-30:])) if len(c) >= 30 else np.diff(np.log(c))

    pairs: list[tuple[str, str, float]] = []
    ticker_list = list(returns_map.keys())

    for i, t1 in enumerate(ticker_list):
        for t2 in ticker_list[i + 1 :]:
            r1, r2 = returns_map[t1], returns_map[t2]
            n = min(len(r1), len(r2))
            if n < 10:
                continue
            corr = float(np.corrcoef(r1[-n:], r2[-n:])[0, 1])
            if abs(corr) > corr_threshold:
                pairs.append((t1, t2, abs(corr)))

    pairs.sort(key=lambda x: x[2], reverse=True)
    return [(a, b) for a, b, _ in pairs[:max_pairs]]


# Stock-borrow fee charged on short equity positions, per year of holding.
# 1%/yr is a conservative general-collateral rate for liquid large caps;
# hard-to-borrow names cost more and are not modelled.
SHORT_BORROW_RATE_ANNUAL = 0.01


def _close_position(pos: BacktestTrade, price: float, date: dt.date) -> None:
    pos.exit_price = price
    pos.exit_date = dt.datetime.combine(date, dt.time())
    if pos.signal.action == TradeAction.LONG:
        gross = (price - pos.entry_price) * pos.shares
    else:
        gross = (pos.entry_price - price) * pos.shares

    costs = equity_costs(
        entry_price=pos.entry_price,
        exit_price=price,
        shares=pos.shares,
        as_of=pos.entry_date.date(),
    )
    borrow = 0.0
    if pos.signal.action != TradeAction.LONG:
        days_held = max((date - pos.entry_date.date()).days, 1)
        borrow = pos.entry_price * pos.shares * SHORT_BORROW_RATE_ANNUAL * days_held / 365.0
    pos.costs_usd = costs.total + borrow
    pos.commission_usd = costs.commission
    pos.slippage_usd = costs.slippage_entry + costs.slippage_exit
    pos.pnl = gross - pos.costs_usd
    notional = pos.entry_price * max(pos.shares, 1)
    pos.pnl_pct = (pos.pnl / notional) * 100 if notional > 0 else 0.0
    pos.hold_days = (date - pos.entry_date.date()).days


async def run_backtest(
    tickers: list[str] | None = None,
    initial_equity: float = 1_000_000.0,
    days: int = 60,
    max_position_pct: float | None = None,
    stop_loss_pct: float = 3.0,
    take_profit_pct: float = 6.0,
    min_conviction: float | None = None,
    min_composite_score: float = 0.20,
    refresh: bool = False,
    start_date: str | None = None,
    end_date: str | None = None,
    shock_context: dict[str, Any] | None = None,
    use_baseline: bool = False,
    news_feed: list[Any] | None = None,
    forbidden_strategies: list[str] | None = None,
    strategy_parameters: dict[str, float] | None = None,
    risk_multiplier: float = 1.0,
    require_point_in_time_universe: bool = False,
    price_data: dict[str, list[OHLCVBar]] | None = None,
    index_symbols: list[str] | None = None,
    point_in_time: bool = False,
    pit_rules: Any | None = None,
) -> BacktestResult:
    """Multi-asset institutional backtest engine (6 asset classes).

    Track 1 — INDEX F&O: Trades index futures & options on global indices
              (ES/S&P, NQ/NASDAQ, NIFTY, FDAX, etc.) with proper contract
              multipliers, margin, trailing stops, and partial profit-taking.

    Track 2 — EQUITY INVESTMENT: Long-term stock positions driven by
              supply chain intelligence, deep value, and trend following.

    If refresh=True, runs the full data pipeline first.

    When ``start_date`` / ``end_date`` (ISO strings) are provided the backtest
    targets that explicit window instead of the trailing ``days`` lookback.

    **Autonomous shock detection** — when ``news_feed`` is provided, the
    engine calls `ner_pipeline.shock_context_from_news()` and, if the
    detector fires, that dynamically-generated `causal_intel` dict
    overrides any static `shock_context` passed in. This is the live
    replacement for the hardcoded SHOCK_SCENARIOS catalog.

    **LLM gating** — ``forbidden_strategies`` and ``strategy_parameters``
    are passed through into every MarketContext so the orchestrator's
    Tier-1 gates operate exactly as they would in live trading.

    **Option-C gate policy** — the engine TRUSTS the orchestrator's
    decision and performs no signal-quality double-gating. ``min_conviction``
    is preserved as a parameter for backward compatibility and for
    callers that want to see its value in logs, but it is NOT used as an
    entry filter. Signal quality is the orchestrator's responsibility
    (``_orchestrator_ev_gate``, ``_grind_up_gate``, the priors blocklist,
    and the supervisor's conviction merge). The engine only enforces
    capital limits, per-index cooldowns, and execution physics
    (minimum lots, minimum option premium, minimum DTE).

    **Injected prices** — ``price_data`` maps symbol to bars and replaces
    every load and fetch (local cache, OpenBB). Equities are taken for
    ``tickers`` and indices for ``index_symbols``; a symbol absent from
    ``price_data`` is simply not traded. The point-in-time rerun uses this
    to pass split/dividend-adjusted bars, and tests use it to stay offline.

    **index_symbols** — indices for Track 1. Defaults to the module-wide
    ``TRADEABLE_INDEX_SYMBOLS``, which is no longer mutated by callers.

    **Point-in-time mode** — ``point_in_time=True`` requires a
    ``shock_context`` built by
    ``backtesting.point_in_time.build_pit_shock_context`` and refuses any
    hand-written beneficiary/victim list, ``index_bias``,
    ``expected_direction`` or ``causal_intel``. It also refuses
    ``news_feed`` and never runs the simulated (fixed-move) tracks.

    **pit_rules** — a ``backtesting.point_in_time.PitRules``; only read in
    point-in-time mode, where it defaults to ``PIT_RULES_V2``. It decides
    how the center's move becomes a magnitude, whether equity orders fill
    at the next open, whether ``max_risk_pct`` caps equity size, how long
    after the shock entries are allowed and whether victims are shorted.
    Outside point-in-time mode the legacy behaviour is unchanged.
    """
    from execution_engine.math.decision_context import build_decision_context
    from execution_engine.math.kelly import (
        compute_position_size,
        kelly_fraction_single,
    )
    from execution_engine.math.options_pricing import (
        black_scholes,
    )
    from graph_intelligence.agents.strategy_orchestrator import (
        INDEX_FUTURES_SPECS,
        TRADEABLE_INDEX_SYMBOLS,
        MarketContext,
        naive_baseline_orchestrate,
        rule_based_orchestrate,
    )

    orchestrate_fn = naive_baseline_orchestrate if use_baseline else rule_based_orchestrate

    if point_in_time:
        # Refuse anything written with hindsight before a single bar is
        # read. Raises PointInTimeViolation (a ValueError).
        from backtesting.point_in_time import assert_point_in_time_context

        if news_feed:
            raise ValueError(
                "point_in_time=True does not accept news_feed: the NER detector "
                "would replace the point-in-time shock context"
            )
        assert_point_in_time_context(shock_context)
        if pit_rules is None:
            from backtesting.point_in_time import PIT_RULES_V2

            pit_rules = PIT_RULES_V2

    # Local alias for the regime-key composer used downstream. Imported
    # inside `run_backtest` so the module's import graph stays shallow
    # (strategy_orchestrator already imports from shared/execution_engine,
    # and pulling it at module load would be a circular-import risk).
    from graph_intelligence.agents.strategy_orchestrator import (
        _compose_regime_key as _compose_regime_key_local,
    )

    # Resolve config-driven defaults. Kept as kwargs so explicit CLI
    # overrides still take precedence.
    if max_position_pct is None:
        max_position_pct = settings.MAX_POSITION_PCT
    if min_conviction is None:
        min_conviction = settings.BACKTEST_MIN_CONVICTION

    # ── Parse explicit date range ──────────────────────────────────
    _start_dt: dt.date | None = None
    _end_dt: dt.date | None = None
    if start_date:
        _start_dt = dt.date.fromisoformat(start_date)
        _end_dt = dt.date.fromisoformat(end_date) if end_date else dt.date.today()
        _fetch_start = (_start_dt - dt.timedelta(days=30)).isoformat()
        _fetch_end = (_end_dt + dt.timedelta(days=5)).isoformat()
    else:
        _fetch_start = None
        _fetch_end = None

    # ── REFRESH: run full data pipeline if requested ──────────────
    if refresh and price_data is None:
        log.info("Running full data refresh pipeline...")
        refresh_stats = await refresh_all_data(days=max(days + 30, 120))
        log.info(
            f"Refresh done: {refresh_stats['indices_refreshed']} indices, "
            f"{refresh_stats['equities_refreshed']} equities"
        )

    # ── Load equity data ──────────────────────────────────────────
    # P2-17 SURVIVORSHIP-BIAS NOTICE:
    # ``tickers = None`` triggers universe auto-discovery from the
    # locally-cached JSONL files. The on-disk cache only contains
    # names that have SURVIVED to the present day — delisted,
    # merged, and bankrupt companies are absent. Back-tests that
    # rely on this auto-discovered universe therefore over-estimate
    # realised returns because losing names that would have hurt
    # the strategy simply never appear in the simulation.
    #
    # To avoid this bias, pass an explicit historical-constituents
    # list (e.g. S&P 500 members on the backtest start date) or
    # enable the `tickers=None` path only for scenario-specific
    # subsets where the ticker set is already event-scoped. The
    # fallback to `GLOBAL_EQUITY_SCREENS` is also survivorship-
    # biased (curated US mega caps) — it is a dev convenience, not
    # a validation-ready universe.
    _index_universe: list[str] = (
        list(index_symbols) if index_symbols is not None else list(TRADEABLE_INDEX_SYMBOLS)
    )
    if price_data is not None:
        # Injected prices: no cache, no fetch. Missing symbols stay missing.
        if tickers is None:
            raise ValueError("run_backtest(price_data=...) needs an explicit tickers list")
        equity_data: dict[str, list[OHLCVBar]] = {
            t: sorted(price_data[t], key=lambda b: b.timestamp)
            for t in tickers
            if price_data.get(t)
        }
        index_data: dict[str, list[OHLCVBar]] = {
            s: sorted(price_data[s], key=lambda b: b.timestamp)
            for s in _index_universe
            if price_data.get(s)
        }
    else:
        if tickers is None:
            # Prefer point-in-time S&P 500 constituents for the simulation
            # start date when available. ``require_point_in_time_universe``
            # turns "no PIT data" into a hard error so the audit's worst
            # case (silently using today's S&P 500 list for a 2018 backtest)
            # cannot happen.
            pit_tickers: list[str] | None = None
            if _start_dt is not None:
                try:
                    from data_primitives.extractors.universe_builder import (
                        discover_sp500_constituents,
                    )
                    pit_tickers = await discover_sp500_constituents(
                        as_of=_start_dt,
                        require_point_in_time=require_point_in_time_universe,
                    )
                    if pit_tickers:
                        log.info(
                            "Backtest universe loaded as-of %s "
                            "(N=%d, PIT constituents — survivorship-bias-corrected)",
                            _start_dt,
                            len(pit_tickers),
                        )
                except Exception as exc:
                    if require_point_in_time_universe:
                        raise
                    log.warning(
                        f"PIT universe load failed ({exc}); falling back to "
                        f"local cache. Survivorship bias applies."
                    )

            if pit_tickers:
                # Filter to symbols we actually have local data for.
                cached = {p.stem for p in _DATA_DIR.glob("*.jsonl") if p.stat().st_size > 0}
                tickers = sorted(set(pit_tickers) & cached) or sorted(pit_tickers)
            else:
                available = sorted(p.stem for p in _DATA_DIR.glob("*.jsonl") if p.stat().st_size > 0)
                if available:
                    tickers = available
                    log.warning(
                        "Backtest universe auto-discovered from local cache "
                        "(N=%d) — SURVIVORSHIP BIAS: delisted/merged names "
                        "are absent. Pass `tickers=<historical constituents>` "
                        "for validation-quality results.",
                        len(available),
                    )
                else:
                    from data_primitives.extractors.universe_builder import GLOBAL_EQUITY_SCREENS

                    tickers = (
                        GLOBAL_EQUITY_SCREENS.get("US_MEGA_CAP", [])
                        + GLOBAL_EQUITY_SCREENS.get("MAJOR_ETFS", [])[:15]
                        + GLOBAL_EQUITY_SCREENS.get("SUPPLY_CHAIN_CRITICAL", [])[:10]
                    )
                    tickers = sorted(set(tickers))
                    log.warning(
                        "Backtest universe fell back to GLOBAL_EQUITY_SCREENS "
                        "(curated survivors) — SURVIVORSHIP BIAS applies."
                    )

        equity_data: dict[str, list[OHLCVBar]] = {}
        _needs_fetch: list[str] = []
        for ticker in tickers:
            bars = _load_local_bars(ticker)
            if bars:
                if _start_dt:
                    overlap = [b for b in bars if _start_dt <= b.timestamp.date() <= _end_dt]
                    if overlap:
                        equity_data[ticker] = bars
                    else:
                        _needs_fetch.append(ticker)
                else:
                    equity_data[ticker] = bars
            else:
                _needs_fetch.append(ticker)

        if _needs_fetch:
            log.info(f"Auto-fetching {len(_needs_fetch)} equity tickers...")
            try:
                from data_primitives.extractors.openbb_client import fetch_multi_ohlcv

                fetched = await fetch_multi_ohlcv(
                    _needs_fetch[:50],
                    days=max(days + 30, 120),
                    start_date=_fetch_start,
                    end_date=_fetch_end,
                )
                for sym, bars in fetched.items():
                    if bars:
                        equity_data[sym] = bars
            except Exception as exc:
                log.warning(f"Equity auto-fetch failed: {exc}")

        # ── Load INDEX data ───────────────────────────────────────────
        index_data: dict[str, list[OHLCVBar]] = {}
        missing_indices: list[str] = []
        for idx_sym in _index_universe:
            bars = _load_index_bars(idx_sym)
            if bars and len(bars) >= 30:
                if _start_dt:
                    overlap = [b for b in bars if _start_dt <= b.timestamp.date() <= _end_dt]
                    if len(overlap) >= 10:
                        index_data[idx_sym] = bars
                    else:
                        missing_indices.append(idx_sym)
                else:
                    index_data[idx_sym] = bars
            else:
                missing_indices.append(idx_sym)

        if missing_indices:
            log.info(f"Auto-fetching {len(missing_indices)} world indices...")
            try:
                from data_primitives.extractors.openbb_client import fetch_ohlcv

                for idx_sym in missing_indices:
                    try:
                        bars = await fetch_ohlcv(
                            idx_sym,
                            days=max(days + 30, 120),
                            start_date=_fetch_start,
                            end_date=_fetch_end,
                        )
                        if bars and len(bars) >= 20:
                            index_data[idx_sym] = bars
                            if not _start_dt:
                                _save_index_bars(idx_sym, bars)
                            log.info(f"  Fetched {len(bars)} bars for {idx_sym}")
                    except Exception as exc:
                        log.debug(f"  Skip {idx_sym}: {exc}")
            except Exception as exc:
                log.warning(f"Index auto-fetch failed: {exc}")

    if _start_dt:
        log.info(
            f"Starting backtest: {len(equity_data)} equities + {len(index_data)} indices, "
            f"{_start_dt} → {_end_dt}, ${initial_equity:,.0f}"
        )
    else:
        log.info(
            f"Starting backtest: {len(equity_data)} equities + {len(index_data)} indices, "
            f"{days} days, ${initial_equity:,.0f}"
        )

    all_price_data = {**equity_data, **index_data}
    if not all_price_data:
        log.warning("No data available — run `ayvid data ingest` first")
        return BacktestResult(
            start_date=dt.datetime.now(dt.UTC),
            end_date=dt.datetime.now(dt.UTC),
            initial_equity=initial_equity,
            final_equity=initial_equity,
        )

    all_dates: set[dt.date] = set()
    for bars in all_price_data.values():
        for bar in bars:
            all_dates.add(bar.timestamp.date())

    if _start_dt:
        sorted_dates = sorted(d for d in all_dates if _start_dt <= d <= _end_dt)
    else:
        sorted_dates = sorted(all_dates)[-days:]

    if not sorted_dates:
        return BacktestResult(
            start_date=dt.datetime.now(dt.UTC),
            end_date=dt.datetime.now(dt.UTC),
            initial_equity=initial_equity,
            final_equity=initial_equity,
        )

    # Per-track ledgers. ``cash`` is kept as a thin alias = sum of the
    # two tracks; existing read-only consumers (e.g. equity-curve
    # snapshots) treat it as total available cash. Mutations now go
    # through ``cash_track1`` (F&O) and ``cash_track2`` (equity)
    # explicitly.
    track1_budget = float(getattr(settings, "TRACK1_BUDGET_PCT", TRACK1_BUDGET_PCT))
    track1_budget = max(0.0, min(1.0, track1_budget))
    cash_track1 = initial_equity * track1_budget
    cash_track2 = initial_equity * (1.0 - track1_budget)
    equity_positions: list[BacktestTrade] = []
    fno_trades: list[FnOTrade] = []
    closed_equity: list[BacktestTrade] = []
    equity_curve: list[float] = [initial_equity]
    equity_dates: list[str] = [sorted_dates[0].isoformat()]
    signals_generated = 0
    signals_filtered = 0
    shocks_analyzed = 0
    fno_capital_at_risk = 0.0
    FNO_CAPITAL_CAP = getattr(settings, "MAX_PORTFOLIO_RISK_PCT", MAX_PORTFOLIO_RISK_PCT)
    _settled_fno: set[str] = set()
    r_distribution: dict[str, list[float]] = {"accepted": [], "rejected": [], "realized": []}
    cost_breakdown: dict[str, float] = {
        "commission_total": 0.0,
        "slippage_total": 0.0,
        "cost_total": 0.0,
        "cost_count": 0,
    }
    _idx_consec_losses: dict[str, int] = {}
    _idx_cooldown_until: dict[str, dt.date] = {}
    _sim_open_until: dict[str, dt.date] = {}

    def _get_bars_up_to(
        data: dict[str, list[OHLCVBar]], ticker: str, date: dt.date
    ) -> list[OHLCVBar]:
        """Return all bars whose timestamp.date() is on-or-before ``date``.

        Convention: AYVID is a **close-decided, close-filled** simulator.
        On each simulated date T:
          1. We see the bar T's close (i.e. the close-of-day OHLC).
          2. We make a decision using indicators computed off bars
             through-and-including T.
          3. We fill the entry at T's close.

        This is internally consistent — the data we use for the decision
        is the same data we transact at — and rules out the worst form
        of lookahead bias (deciding at close T, filling at open T).
        Strategies that need a strictly-prior bar window (signal at T
        with fill at T+1's open) MUST use ``_bars_strictly_before`` and
        fill at the next bar's open price; never mix.
        """
        return [b for b in data.get(ticker, []) if b.timestamp.date() <= date]

    def _bars_strictly_before(
        data: dict[str, list[OHLCVBar]], ticker: str, date: dt.date
    ) -> list[OHLCVBar]:
        """Bars whose ``timestamp.date()`` is strictly before ``date``.

        Use this for strategies that decide at the open of T using only
        information that was available at the close of T-1. Combine with
        an entry price taken from T's open (not T's close) to avoid
        lookahead.
        """
        return [b for b in data.get(ticker, []) if b.timestamp.date() < date]

    # ── Autonomous shock detection: if a news feed is supplied, run the
    # NER-based detector and let any dynamic signal override the static
    # `shock_context` argument. This is the live replacement for the
    # hardcoded SHOCK_SCENARIOS catalog (Step 4 + Step 5).
    if news_feed:
        try:
            from data_primitives.extractors.ner_pipeline import shock_context_from_news

            auto_ctx = shock_context_from_news(news_feed)
            if auto_ctx:
                log.info(
                    f"[AUTO-SHOCK] detector fired — overriding shock_context "
                    f"(type={auto_ctx['causal_intel'].get('shock_type')}, "
                    f"score={auto_ctx['causal_intel'].get('shock_score'):.1f}, "
                    f"bias={auto_ctx['causal_intel'].get('expected_direction')})"
                )
                shock_context = auto_ctx
        except Exception as exc:
            log.warning(f"Autonomous shock detection failed, using static context: {exc}")

    _shock_tickers: set[str] = set()
    _shock_active = False
    _shock_source = ""
    _shock_magnitude = 0.0
    _index_bias: dict[str, str] = {}
    _beneficiary_tickers: set[str] = set()
    _victim_tickers: set[str] = set()
    _forbidden_strategies: list[str] = list(forbidden_strategies or [])
    _strategy_parameters: dict[str, float] = dict(strategy_parameters or {})
    _risk_multiplier: float = float(risk_multiplier or 1.0)
    if shock_context:
        _shock_active = shock_context.get("supply_chain_shock", False)
        _shock_source = shock_context.get("shock_source", "")
        _shock_tickers = shock_context.get("shock_tickers", set())
        _shock_magnitude = shock_context.get("shock_magnitude", -0.08)
        _index_bias = shock_context.get("index_bias", {})
        _beneficiary_tickers = shock_context.get("beneficiary_tickers", set())
        _victim_tickers = shock_context.get("victim_tickers", set())

    # Point-in-time overlay: exposed tickers carry a direction (+1/-1)
    # derived from the supply graph, and the magnitude they see on day d is
    # direction * |move of the shocked center(s) from the last close before
    # the shock date to d|. Only bars on or before d are read.
    _pit_directions: dict[str, int] = {}
    _pit_shock_date: dt.date | None = None
    _pit_center_cache: dict[dt.date, float] = {}
    _pit_sign = 0
    if point_in_time and shock_context:
        _pit_directions = {str(k): int(v) for k, v in shock_context["directions"].items()}
        _pit_shock_date = dt.date.fromisoformat(str(shock_context["shock_date"]))
        _pit_sign = int(shock_context.get("sign") or 0)

    # Rule switches. All False / None reproduces the legacy engine.
    _rules_on = bool(point_in_time and pit_rules is not None)
    _confirmed_move = _rules_on and bool(getattr(pit_rules, "confirmed_center_move", False))
    _fill_next_open = _rules_on and bool(getattr(pit_rules, "fill_at_next_open", False))
    _risk_budget = _rules_on and bool(getattr(pit_rules, "risk_budget", False))
    _entry_window = getattr(pit_rules, "entry_window_days", None) if _rules_on else None
    _short_victims = _rules_on and bool(getattr(pit_rules, "short_victims", False))

    def _pit_magnitude(as_of: dt.date) -> float:
        """Unsigned shock size seen by exposed tickers on ``as_of``.

        V1: ``|center move|``. Confirmed: the move in the shock's own
        direction, floored at zero, so a shock the market has fully
        reversed no longer drives trades. Outside the entry window the
        size is zero.
        """
        if (
            _entry_window is not None
            and _pit_shock_date is not None
            and (as_of - _pit_shock_date).days > int(_entry_window)
        ):
            return 0.0
        raw = _pit_center_move(as_of)
        if _confirmed_move:
            return max(0.0, _pit_sign * raw)
        return abs(raw)

    def _in_entry_window(as_of: dt.date) -> bool:
        if _entry_window is None or _pit_shock_date is None:
            return True
        return (as_of - _pit_shock_date).days <= int(_entry_window)

    def _pit_center_move(as_of: dt.date) -> float:
        if _pit_shock_date is None or as_of < _pit_shock_date:
            return 0.0
        if as_of in _pit_center_cache:
            return _pit_center_cache[as_of]
        moves: list[float] = []
        for c in _shock_tickers:
            cbars = equity_data.get(c, [])
            before = [b for b in cbars if b.timestamp.date() < _pit_shock_date]
            upto = [b for b in cbars if b.timestamp.date() <= as_of]
            if before and upto and before[-1].close > 0:
                moves.append(upto[-1].close / before[-1].close - 1.0)
        move = float(np.mean(moves)) if moves else 0.0
        _pit_center_cache[as_of] = move
        return move

    def _build_ctx(
        ticker: str, bars_list: list[OHLCVBar], asset_class: str
    ) -> MarketContext | None:
        """Build MarketContext for the backtest.

        Phase-3: delegates to the shared `build_decision_context()` builder
        so backtest and live trading produce identical contexts from
        identical inputs. The local shock-overlay state (`_shock_tickers`,
        `_beneficiary_tickers`, `_index_bias`, `_forbidden_strategies`,
        etc.) is packed into the shared builder's `shock_context` /
        `final_state` arguments.
        """
        if len(bars_list) < 30:
            return None
        shock_ctx: dict[str, Any] | None = None
        if _shock_active and point_in_time:
            as_of = bars_list[-1].timestamp.date()
            center_move = _pit_magnitude(as_of)
            open_window = _in_entry_window(as_of)
            shock_ctx = {
                "point_in_time": True,
                "source": _shock_source,
                "magnitude": 0.0,
                "shocked_tickers": list(_shock_tickers),
                # Past the entry window nobody is a beneficiary or victim
                # any more, so no shock-driven entry can fire.
                "beneficiary_tickers": list(_beneficiary_tickers) if open_window else [],
                "victim_tickers": list(_victim_tickers) if open_window else [],
                "ticker_magnitudes": {
                    t: d * center_move for t, d in _pit_directions.items()
                },
                "short_victims": _short_victims,
            }
        elif _shock_active:
            shock_ctx = {
                "source": _shock_source,
                "magnitude": _shock_magnitude,
                "shocked_tickers": list(_shock_tickers),
                "beneficiary_tickers": list(_beneficiary_tickers),
                "victim_tickers": list(_victim_tickers),
                "index_bias": dict(_index_bias),
            }
        # Backtest has no live LangGraph output, so final_state carries
        # only the strategist/supervisor kwargs passed into run_backtest.
        backtest_final_state: dict[str, Any] = {
            "forbidden_strategies": _forbidden_strategies,
            "strategy_parameters": _strategy_parameters,
            "risk_multiplier": _risk_multiplier,
            # Backtest-mode causal conviction is always 0; the grind-up
            # gate therefore holds unless a live run supplies intel.
            "confidence": 0.0,
        }
        ctx = build_decision_context(
            ticker=ticker,
            bars=bars_list,
            asset_class=asset_class,
            shock_context=shock_ctx,
            final_state=backtest_final_state,
        )
        if ctx is not None:
            # Simulated decision date: date-gates evidence-derived
            # blocklists (e.g. BLOCKED_STRATEGY_VARIANTS) so they only
            # apply after the date they were derived.
            ctx.as_of = bars_list[-1].timestamp.date()
        return ctx

    def _settle_fno(day: dt.date) -> None:
        """Book every F&O trade exiting on ``day`` into Track 1 cash."""
        nonlocal cash_track1, fno_capital_at_risk
        newly_settled = [
            ft for ft in fno_trades if ft.exit_date == day and ft.trade_id not in _settled_fno
        ]
        for ft in newly_settled:
            cash_track1 += ft.pnl
            fno_capital_at_risk = max(fno_capital_at_risk - ft.entry_cost, 0)
            _settled_fno.add(ft.trade_id)

            idx = ft.underlying
            if ft.pnl < 0:
                _idx_consec_losses[idx] = _idx_consec_losses.get(idx, 0) + 1
                if _idx_consec_losses[idx] >= 3:
                    _idx_cooldown_until[idx] = day + dt.timedelta(days=14)
                elif _idx_consec_losses[idx] >= 2:
                    _idx_cooldown_until[idx] = day + dt.timedelta(days=7)
            else:
                _idx_consec_losses[idx] = 0

    def _open_fno_marks(day: dt.date) -> float:
        """Unrealised P&L of F&O trades still open on ``day`` (marked, not booked)."""
        return sum(
            ft.mark_on(day)
            for ft in fno_trades
            if ft.trade_id not in _settled_fno
            and ft.entry_date < day
            and (ft.exit_date is None or day < ft.exit_date)
        )

    # Portfolio drawdown halt threshold (configurable via settings)
    _max_dd_halt = getattr(settings, "MAX_DRAWDOWN_PCT", 3.0)
    _drawdown_halted = False

    # Next-open fills: orders decided on a close wait here until the next
    # session's open for that ticker.
    _bar_on: dict[str, dict[dt.date, OHLCVBar]] = (
        {t: {b.timestamp.date(): b for b in bars} for t, bars in equity_data.items()}
        if _fill_next_open
        else {}
    )
    _pending_entries: list[dict[str, Any]] = []
    _pending_exit_ids: set[int] = set()

    for day_idx, date in enumerate(sorted_dates):
        open_new = day_idx < len(sorted_dates) - 5

        # ── Portfolio drawdown circuit breaker ──
        if len(equity_curve) > 1:
            peak_eq = max(equity_curve)
            current_eq = equity_curve[-1]
            current_dd = (peak_eq - current_eq) / peak_eq * 100 if peak_eq > 0 else 0
            if current_dd >= _max_dd_halt * 2:
                # Hard halt: drawdown exceeds 2× the kill-switch threshold
                if not _drawdown_halted:
                    log.warning(
                        f"[CIRCUIT-BREAKER] Drawdown {current_dd:.1f}% >= "
                        f"{_max_dd_halt * 2:.1f}% — halting new entries"
                    )
                    _drawdown_halted = True
                open_new = False
            elif current_dd < _max_dd_halt:
                _drawdown_halted = False

        # ── Next-open fills (exits first, then entries) ──
        if _fill_next_open:
            filled_exits: list[int] = []
            for i, pos in enumerate(equity_positions):
                if id(pos) not in _pending_exit_ids:
                    continue
                bar = _bar_on.get(pos.signal.ticker, {}).get(date)
                if bar is None:
                    continue  # no session for this ticker today; try tomorrow
                _close_position(pos, bar.open, date)
                _pending_exit_ids.discard(id(pos))
                filled_exits.append(i)
            for i in sorted(filled_exits, reverse=True):
                closed_equity.append(equity_positions.pop(i))
                cash_track2 += _equity_close_cash(closed_equity[-1])

            orders, _pending_entries = _pending_entries, []
            for order in orders:
                bar = _bar_on.get(order["ticker"], {}).get(date)
                if bar is None or bar.open <= 0:
                    continue  # order lapses: no next session to fill it in
                fill = bar.open
                dist = order["stop_dist"]
                if order["action"] == TradeAction.LONG:
                    sl_fill, tp_fill = fill - dist, fill + dist * 1.5
                else:
                    sl_fill, tp_fill = fill + dist, fill - dist * 1.5
                n = int(order["alloc_usd"] / fill)
                if order["risk_usd"] is not None and dist > 0:
                    n = min(n, int(order["risk_usd"] / dist))
                if n <= 0 or fill * n >= cash_track2 * 0.80:
                    continue
                cash_track2 -= _equity_open_cash(n, fill)
                equity_positions.append(
                    BacktestTrade(
                        signal=order["signal"],
                        entry_price=fill,
                        entry_date=dt.datetime.combine(date, dt.time()),
                        shares=n,
                        stop_loss_price=sl_fill,
                        take_profit_price=tp_fill,
                        regime_key=order["regime_key"],
                        strategy_name=order["strategy_name"],
                        conviction=order["conviction"],
                        expected_r=order["expected_r"],
                        initial_risk_per_share=dist,
                    )
                )

        # ── Manage existing equity positions ──
        date_eq_prices: dict[str, float] = {}
        for ticker, bars in equity_data.items():
            bars_to = _get_bars_up_to(equity_data, ticker, date)
            if bars_to:
                date_eq_prices[ticker] = bars_to[-1].close

        # Batch-2/C thesis-invalidation helper. Rebuilds each open
        # position's ticker ctx on the current day; if that ticker's
        # (strategy, regime) cell is now `blocked_by_regime`, the
        # trade's original causal thesis is contradicted and we close
        # regardless of price action. Priors.json is the authoritative
        # blocklist — if the offline calibrator OR a Batch-1/A manual
        # override has since flipped the cell to blocked, the position
        # must not survive past today. Cheap: just a priors dict read
        # plus ctx rebuild, skipped when the strategy name is empty.
        from graph_intelligence.agents.strategy_orchestrator import (
            is_strategy_regime_blocked as _is_blocked,
        )

        def _thesis_invalidated(pos: BacktestTrade) -> bool:
            if not pos.strategy_name or pos.signal.ticker not in equity_data:
                return False
            bars_here = _get_bars_up_to(
                equity_data,
                pos.signal.ticker,
                date,
            )
            if not bars_here or len(bars_here) < 30:
                return False
            ctx_here = _build_ctx(pos.signal.ticker, bars_here, "EQUITY")
            if ctx_here is None:
                return False
            return _is_blocked(ctx_here, pos.strategy_name)

        # Batch-2/F hold-time gate: structural trades need time to
        # play out. Take-profit does NOT fire before the min-hold
        # window has elapsed, but stop-loss is ALWAYS honoured — we
        # never let a thesis cook past its stop just because the
        # timer's not up. Max hold also scales with alpha_horizon so
        # 4th-order trades don't auto-close at 20 days.
        def _hold_bounds(pos: BacktestTrade) -> tuple[int, int]:
            """Return (min_hold_days, max_hold_days) for this position's horizon.

            Adaptive overlay: when the signal carries a meaningful
            ``expected_r`` and conviction, derive a target hold from the
            signal's effective Sharpe (``conv × √expected_r``) using the
            heuristic ``target ≈ 5 × Sharpe`` (capped to the horizon's
            band). Strong-edge signals are allowed to close sooner —
            mean reversion eats most of the alpha after the half-life
            anyway. Weaker-edge signals stay closer to the legacy
            horizon max so a barely-positive edge has time to play out.
            """
            horizon = getattr(pos.signal, "alpha_horizon", None)
            hv = horizon.value if horizon is not None else "2nd_order"
            # (min, max) pairs mirror strategy docs:
            #   1st_order: intraday/quick — no min, cap at 3 days
            #   2nd_order: swing — 1-7 days  (default)
            #   3rd_order: structural — 5-10 days
            #   4th_order: macro — 14-42 days
            bounds = {
                "1st_order": (0, 3),
                "2nd_order": (1, 10),
                "3rd_order": (5, 15),
                "4th_order": (14, 42),
            }
            min_h, max_h = bounds.get(hv, (1, 20))

            sig = pos.signal
            alpha = getattr(sig, "alpha_score", None)
            conv = float(getattr(alpha, "unified_conviction", 0.0)) if alpha is not None else 0.0
            exp_r = float(getattr(alpha, "expected_r", 0.0)) if alpha is not None else 0.0
            if conv > 0.5 and exp_r > 0.5:
                # Bound effective Sharpe in [0.2, 4.0] so we don't get
                # absurd holds at extreme inputs (Pydantic clamps
                # already, but belt-and-braces).
                eff_sharpe = max(0.2, min(4.0, conv * (exp_r ** 0.5)))
                target = int(round(5.0 * eff_sharpe))
                # Adaptive cap respects the horizon's hard ceiling but
                # tightens it when the edge is strong. Floor stays at
                # the legacy minimum so we don't churn out too early.
                max_h = max(min_h + 1, min(max_h, target))
            return min_h, max_h

        # Batch-2/E trailing-stop pyramid.
        # Given a LONG entry at `E` with initial stop `SL0`, one-R is
        # the entry-to-stop distance (E - SL0). At each threshold we
        # ratchet the stop UP only (never reintroduce risk):
        #   +1R unrealised: stop → breakeven (E)
        #   +2R unrealised: stop → E + 0.5 × (current_price - E)
        #   +3R unrealised: stop → E + 0.50 × (current_price - E)
        #                          (same formula as +2R but still
        #                          a monotonic ratchet vs prior
        #                          level; the effect is a 50%-of-
        #                          open-profit trail)
        # SHORT is the mirror image: initial stop is ABOVE entry,
        # thresholds become -1R / -2R / -3R in the favourable
        # direction, and trails move the stop DOWN only.
        def _pyramid_trail_long(pos: BacktestTrade, cur: float) -> None:
            # Use the pinned initial-risk-per-share so the ratchet
            # keeps computing correct R-multiples even after the stop
            # has moved past entry. Falls back to the live distance
            # only when a legacy trade without the pin field is
            # encountered (shouldn't happen post-Batch-2/E).
            E = pos.entry_price
            one_r = pos.initial_risk_per_share
            if one_r <= 0:
                one_r = E - pos.stop_loss_price if pos.stop_loss_price < E else 0.0
            if one_r <= 0:
                return
            gain = cur - E
            if gain < one_r:
                return
            r_multiple = gain / one_r
            if r_multiple >= 2.0:
                new_sl = E + 0.50 * gain
            elif r_multiple >= 1.0:
                new_sl = E
            else:
                return
            pos.stop_loss_price = max(pos.stop_loss_price, new_sl)

        def _pyramid_trail_short(pos: BacktestTrade, cur: float) -> None:
            E = pos.entry_price
            one_r = pos.initial_risk_per_share
            if one_r <= 0:
                one_r = pos.stop_loss_price - E if pos.stop_loss_price > E else 0.0
            if one_r <= 0:
                return
            gain = E - cur
            if gain < one_r:
                return
            r_multiple = gain / one_r
            if r_multiple >= 2.0:
                new_sl = E - 0.50 * gain
            elif r_multiple >= 1.0:
                new_sl = E
            else:
                return
            pos.stop_loss_price = min(pos.stop_loss_price, new_sl)

        to_close: list[int] = []

        def _exit(i: int, pos: BacktestTrade, price: float, reason: str) -> None:
            """Close now (close-filled) or queue for the next open."""
            pos.exit_reason = reason
            if _fill_next_open:
                _pending_exit_ids.add(id(pos))
            else:
                _close_position(pos, price, date)
                to_close.append(i)

        for i, pos in enumerate(equity_positions):
            if pos.signal.ticker not in date_eq_prices:
                continue
            if id(pos) in _pending_exit_ids:
                continue  # already leaving at the next open
            current_price = date_eq_prices[pos.signal.ticker]
            hold = (date - pos.entry_date.date()).days
            min_hold, max_hold = _hold_bounds(pos)

            # Thesis invalidation takes precedence over TP/SL — a
            # contradicted thesis means the trade has no upside.
            if _thesis_invalidated(pos):
                _exit(i, pos, current_price, "thesis_invalidated")
                continue

            # ── Partial profit & breakeven stop (Part 6 win-rate optimization) ──
            one_r_risk = pos.initial_risk_per_share
            if one_r_risk <= 0:
                one_r_risk = abs(pos.entry_price - pos.stop_loss_price) if pos.stop_loss_price > 0 else 0.0
            if one_r_risk > 0 and pos.shares > 0:
                if pos.signal.action == TradeAction.LONG:
                    unrealized_r = (current_price - pos.entry_price) / one_r_risk
                else:
                    unrealized_r = (pos.entry_price - current_price) / one_r_risk
                # Move stop to breakeven after +1R
                if unrealized_r >= 1.0 and not pos.stop_moved_to_be:
                    pos.stop_moved_to_be = True
                    if pos.signal.action == TradeAction.LONG:
                        pos.stop_loss_price = max(pos.stop_loss_price, pos.entry_price)
                    else:
                        pos.stop_loss_price = min(pos.stop_loss_price, pos.entry_price)

            exiting = False
            if pos.signal.action == TradeAction.LONG:
                _pyramid_trail_long(pos, current_price)
                if current_price <= pos.stop_loss_price:
                    _exit(
                        i,
                        pos,
                        current_price,
                        "trail_stop" if pos.stop_loss_price >= pos.entry_price else "stop_loss",
                    )
                    exiting = True
                elif current_price >= pos.take_profit_price and hold >= min_hold:
                    _exit(i, pos, current_price, "take_profit")
                    exiting = True
            else:
                _pyramid_trail_short(pos, current_price)
                if current_price >= pos.stop_loss_price:
                    _exit(
                        i,
                        pos,
                        current_price,
                        "trail_stop" if pos.stop_loss_price <= pos.entry_price else "stop_loss",
                    )
                    exiting = True
                elif current_price <= pos.take_profit_price and hold >= min_hold:
                    _exit(i, pos, current_price, "take_profit")
                    exiting = True

            if hold > max_hold and not exiting:
                _exit(i, pos, current_price, "max_hold_reached")

        for i in sorted(set(to_close), reverse=True):
            closed_equity.append(equity_positions.pop(i))
            t = closed_equity[-1]
            cash_track2 += _equity_close_cash(t)

        if not open_new:
            # Last 5 days: only manage existing, don't open new. F&O
            # trades opened earlier still settle here; before, any trade
            # exiting in the last 5 days never reached cash or the curve.
            _settle_fno(date)
            position_value = sum(
                _equity_mark_value(p, date_eq_prices.get(p.signal.ticker, p.entry_price))
                for p in equity_positions
            )
            position_value += _open_fno_marks(date)
            equity_curve.append(cash_track1 + cash_track2 + position_value)
            equity_dates.append(date.isoformat())
            continue

        # ══════════════════════════════════════════════════════════
        #  TRACK 1: INDEX F&O — futures and options on world indices
        # ══════════════════════════════════════════════════════════
        for idx_sym, idx_bars in index_data.items():
            idx_bars_to_date = _get_bars_up_to(index_data, idx_sym, date)
            ctx = _build_ctx(idx_sym, idx_bars_to_date, "INDEX")
            if ctx is None:
                continue

            shocks_analyzed += 1
            decision = orchestrate_fn(ctx)

            # NOTE (Option C refactor): the backtest engine used to layer
            # three signal-quality filters on top of the orchestrator's
            # own decision: a 0.70 F&O conviction floor, an
            # `expected_r < min_r` hurdle, and (separately on the equity
            # path) a `conviction < min_conviction` floor. All three
            # double-gate logic the orchestrator already performs in
            # `_orchestrator_ev_gate`, `_grind_up_gate`, the priors
            # blocklist, and `_dynamic_conviction`. The combination was
            # silently killing 100% of shock_directed_put / _call
            # decisions because the orchestrator clamps
            # `expected_r=max(..., 1.2)` while the engine demanded
            # `>= 1.5`. The engine now trusts the orchestrator: if it
            # emits EXECUTE, we size + risk + capital-gate it, but we do
            # NOT re-litigate its edge calculation.
            if decision.action == "SKIP":
                signals_filtered += 1
                continue
            if INDEX_FUTURES_SPECS.get(idx_sym, {}).get("fno_supported", True) is False:
                # Spec maps to another index's contract (e.g. ^GSPTSE ->
                # TSX-60 SXF); any orchestrator, baseline included, is
                # refused F&O on it.
                signals_filtered += 1
                continue

            r_distribution["accepted"].append(decision.expected_r)
            signals_generated += 1

            spec = INDEX_FUTURES_SPECS.get(idx_sym, {})
            multiplier = spec.get("multiplier", 50)
            usd_rate = spec.get("usd_rate", 1.0)
            margin_pct = spec.get("margin_pct", 0.05)
            future_name = spec.get("future", idx_sym)
            country = spec.get("country", "")
            fut_expiry_rule = spec.get("fut_expiry_rule", "3rd_fri")
            opt_expiry_rule = spec.get("opt_expiry_rule", "weekly_fri")
            price = ctx.current_price
            atr_val = ctx.atr
            rv = ctx.realized_vol

            # Per-index cooldown: skip after 2 consecutive losses
            if _idx_cooldown_until.get(idx_sym, dt.date.min) > date:
                signals_filtered += 1
                continue

            # F&O capital cap: Track 1 budget is reserved exclusively
            # for F&O. The legacy ``cash * FNO_CAPITAL_CAP`` heuristic
            # cross-contaminated the two tracks; per-track ledgers make
            # the cap exactly Track 1's available cash.
            available_capital = max(cash_track1 - fno_capital_at_risk, 0.0)
            if available_capital < 1000:
                continue

            # ── Intraday vs BTST gate ────────────────────────────
            # Default: intraday (exit same day). BTST only if conviction >= 0.80.
            BTST_CONVICTION = 0.80
            allow_btst = decision.conviction >= BTST_CONVICTION

            # ── INDEX_FUTURE: real expiry, 2% risk lot sizing ──
            if decision.instrument_type == "INDEX_FUTURE":
                expiry_date = _next_expiry(date, fut_expiry_rule)
                days_to_expiry = (expiry_date - date).days
                if days_to_expiry < 2:
                    expiry_date = _next_expiry(date + dt.timedelta(days=1), fut_expiry_rule)
                    days_to_expiry = (expiry_date - date).days

                if allow_btst:
                    exit_idx = None
                    for ei in range(day_idx + 1, len(sorted_dates)):
                        if sorted_dates[ei] >= expiry_date:
                            exit_idx = ei
                            break
                    if exit_idx is None or exit_idx >= len(sorted_dates):
                        continue
                else:
                    exit_idx = day_idx + 1 if day_idx + 1 < len(sorted_dates) else None
                    if exit_idx is None:
                        continue
                hold_d = exit_idx - day_idx

                r_rate = 0.05
                carry = price * r_rate * (days_to_expiry / 365.0)
                fut_entry_price = price + carry

                stop_dist = atr_val * 2.0
                target_dist = atr_val * 3.5

                lots = _compute_lots_from_risk(available_capital, stop_dist, multiplier, usd_rate)
                notional_1lot = fut_entry_price * multiplier * usd_rate
                margin_1lot = notional_1lot * margin_pct
                lots = _cap_lots_by_budget(
                    lots, margin_1lot, available_capital * MAX_PORTFOLIO_RISK_PCT
                )
                if lots < 1:
                    # Risk or margin budget cannot carry one contract.
                    signals_filtered += 1
                    continue
                total_margin = margin_1lot * lots

                spot_entry = price
                peak_pnl = 0.0
                stop_level = stop_dist
                fut_exit_price = fut_entry_price
                spot_exit = price
                actual_hold = hold_d
                exit_reason = "eod_close" if not allow_btst else "expiry"
                ctc_triggered = False
                trade_mode = "BTST" if allow_btst else "INTRADAY"

                _marks: dict[dt.date, float] = {}  # unrealised P&L by day, for the curve
                for check_idx in range(day_idx + 1, min(exit_idx + 1, len(sorted_dates))):
                    check_date = sorted_dates[check_idx]
                    check_bars = _get_bars_up_to(index_data, idx_sym, check_date)
                    if not check_bars:
                        continue
                    mid_spot = check_bars[-1].close
                    dte_remaining = max((expiry_date - check_date).days, 0)
                    mid_fut = mid_spot + mid_spot * r_rate * (dte_remaining / 365.0)

                    if decision.direction == "LONG":
                        pnl_pts = mid_fut - fut_entry_price
                    else:
                        pnl_pts = fut_entry_price - mid_fut
                    _marks[check_date] = pnl_pts * multiplier * usd_rate * lots

                    # Hard -1R stop: never let loss exceed initial risk
                    if pnl_pts <= -stop_dist:
                        fut_exit_price = mid_fut
                        spot_exit = mid_spot
                        actual_hold = check_idx - day_idx
                        exit_reason = "hard_1R_stop"
                        break

                    peak_pnl = max(peak_pnl, pnl_pts)

                    if pnl_pts >= atr_val:
                        stop_level = min(stop_level, 0.0)
                        ctc_triggered = True
                    if ctc_triggered and peak_pnl > atr_val:
                        trail = peak_pnl * 0.50
                        stop_level = min(stop_level, peak_pnl - trail)

                    if pnl_pts <= -stop_level and stop_level > 0:
                        fut_exit_price = mid_fut
                        spot_exit = mid_spot
                        actual_hold = check_idx - day_idx
                        exit_reason = "trailing_stop" if ctc_triggered else "initial_stop"
                        break
                    if pnl_pts < 0 and ctc_triggered:
                        fut_exit_price = mid_fut
                        spot_exit = mid_spot
                        actual_hold = check_idx - day_idx
                        exit_reason = "ctc_stop"
                        break
                    if pnl_pts >= target_dist:
                        fut_exit_price = mid_fut
                        spot_exit = mid_spot
                        actual_hold = check_idx - day_idx
                        exit_reason = "profit_target"
                        break
                else:
                    no_break_exit_date = sorted_dates[min(exit_idx, len(sorted_dates) - 1)]
                    exp_bars = _get_bars_up_to(index_data, idx_sym, no_break_exit_date)
                    if exp_bars:
                        spot_exit = exp_bars[-1].close
                        # Same cost-of-carry basis as the entry price and
                        # the daily marks (mid_fut): converges to spot
                        # only when the exit day is the expiry.
                        dte_left = max((expiry_date - no_break_exit_date).days, 0)
                        fut_exit_price = spot_exit * (1.0 + r_rate * dte_left / 365.0)

                if decision.direction == "LONG":
                    pnl_pts = fut_exit_price - fut_entry_price
                else:
                    pnl_pts = fut_entry_price - fut_exit_price

                pnl_usd = pnl_pts * multiplier * usd_rate * lots
                risk_usd = stop_dist * multiplier * usd_rate * lots

                fut_costs = future_costs(
                    underlying=idx_sym,
                    entry_price=fut_entry_price,
                    exit_price=fut_exit_price,
                    lots=lots,
                    multiplier=multiplier,
                    usd_rate=usd_rate,
                    as_of=date,
                )
                pnl_usd -= fut_costs.total
                cost_breakdown["commission_total"] += fut_costs.commission
                cost_breakdown["slippage_total"] += (
                    fut_costs.slippage_entry + fut_costs.slippage_exit
                )
                cost_breakdown["cost_total"] += fut_costs.total
                cost_breakdown["cost_count"] += 1

                # Unclipped: a close beyond the stop is booked as the real loss.
                realized_r = _realized_r(pnl_usd, risk_usd)
                r_distribution["realized"].append(realized_r)

                fno_capital_at_risk += total_margin
                actual_exit_date = sorted_dates[min(day_idx + actual_hold, len(sorted_dates) - 1)]

                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{future_name}_fut",
                        marks=_marks,
                        strategy=decision.strategy_name,
                        underlying=idx_sym,
                        instrument="INDEX_FUTURE",
                        direction=decision.direction,
                        entry_date=date,
                        exit_date=actual_exit_date,
                        entry_cost=round(total_margin, 2),
                        exit_value=round(total_margin + pnl_usd, 2),
                        pnl=round(pnl_usd, 2),
                        pnl_pct=round(pnl_usd / max(total_margin, 0.01) * 100, 2),
                        hold_days=actual_hold,
                        details={
                            "contract": future_name,
                            "index_name": spec.get("name", ""),
                            "country": country,
                            "exchange": spec.get("exchange", ""),
                            "multiplier": multiplier,
                            "lots": lots,
                            "currency": spec.get("currency", "USD"),
                            "trade_mode": trade_mode,
                            "spot_entry": round(spot_entry, 2),
                            "spot_exit": round(spot_exit, 2),
                            "fut_entry": round(fut_entry_price, 2),
                            "fut_exit": round(fut_exit_price, 2),
                            "pnl_pts": round(pnl_pts, 2),
                            "margin_per_lot": round(margin_1lot, 0),
                            "notional_usd": round(notional_1lot * lots, 0),
                            "stop_loss_pts": round(stop_dist, 2),
                            "risk_1R_usd": round(risk_usd, 2),
                            "expiry_date": expiry_date.isoformat(),
                            "dte_at_entry": days_to_expiry,
                            "expected_r": round(decision.expected_r, 2),
                            "realized_r": round(realized_r, 2),
                            "exit_reason": exit_reason,
                            "costs_usd": round(fut_costs.total, 2),
                            "position": "long" if decision.direction == "LONG" else "short",
                            "conviction": round(decision.conviction, 3),
                            "rationale": decision.rationale,
                            "graph_intel": decision.graph_intel,
                            # Regime bucket as of entry — used by the priors
                            # recalibrator to group outcomes.
                            "regime_key": _compose_regime_key_local(ctx),
                        },
                    )
                )

            # ── INDEX_CALL / INDEX_PUT: real weekly/monthly expiry, 2% risk sizing ──
            elif decision.instrument_type in ("INDEX_CALL", "INDEX_PUT"):
                expiry_date = _next_weekly_expiry(date, opt_expiry_rule)
                days_to_expiry = (expiry_date - date).days
                if days_to_expiry < 2:
                    expiry_date = _next_weekly_expiry(date + dt.timedelta(days=2), opt_expiry_rule)
                    days_to_expiry = (expiry_date - date).days
                if days_to_expiry < 2:
                    continue

                if allow_btst:
                    exit_idx = None
                    for ei in range(day_idx + 1, len(sorted_dates)):
                        if sorted_dates[ei] >= expiry_date:
                            exit_idx = ei
                            break
                    if exit_idx is None or exit_idx >= len(sorted_dates):
                        continue
                else:
                    exit_idx = day_idx + 1 if day_idx + 1 < len(sorted_dates) else None
                    if exit_idx is None:
                        continue
                hold_d = exit_idx - day_idx

                T = days_to_expiry / 365.0  # calendar days -> years
                r_rate = 0.05
                sigma = max(rv, 0.12)
                strike = decision.strike or price
                opt_type = "CALL" if "CALL" in decision.instrument_type else "PUT"

                entry_premium = black_scholes(price, strike, T, r_rate, sigma, opt_type)
                if entry_premium < 0.5:
                    continue

                stop_dist_pts = entry_premium * 0.60
                cost_1lot = entry_premium * multiplier * usd_rate
                lots = _option_lots(
                    available_capital,
                    stop_dist_pts,
                    cost_1lot,
                    multiplier,
                    usd_rate,
                    days_to_expiry,
                )
                if lots < 1:
                    # Sizing says zero, or one lot exceeds the risk budget.
                    signals_filtered += 1
                    continue
                total_cost = cost_1lot * lots

                spot_entry = price
                peak_prem = entry_premium
                stop_prem = entry_premium * 0.40
                exit_premium = entry_premium
                spot_exit = price
                actual_hold = hold_d
                exit_reason = "eod_close" if not allow_btst else "expiry"
                trade_mode = "BTST" if allow_btst else "INTRADAY"

                _marks: dict[dt.date, float] = {}  # unrealised P&L by day, for the curve
                for check_idx in range(day_idx + 1, min(exit_idx + 1, len(sorted_dates))):
                    check_date = sorted_dates[check_idx]
                    check_bars = _get_bars_up_to(index_data, idx_sym, check_date)
                    if not check_bars:
                        continue
                    S_mid = check_bars[-1].close
                    dte_remaining = max((expiry_date - check_date).days, 0)
                    T_mid = max(dte_remaining, 1) / 365.0
                    mid_prem = black_scholes(S_mid, strike, T_mid, r_rate, sigma, opt_type)
                    _marks[check_date] = (mid_prem - entry_premium) * multiplier * usd_rate * lots

                    # Hard -1R stop: exit if premium loss >= initial risk
                    loss_pct = (entry_premium - mid_prem) / max(entry_premium, 0.01)
                    if loss_pct >= 0.60:
                        exit_premium = mid_prem
                        spot_exit = S_mid
                        actual_hold = check_idx - day_idx
                        exit_reason = "hard_1R_stop"
                        break

                    profit_pct = (mid_prem - entry_premium) / max(entry_premium, 0.01)
                    peak_prem = max(peak_prem, mid_prem)

                    if profit_pct >= 0.30:
                        stop_prem = max(stop_prem, entry_premium)
                    if peak_prem > entry_premium * 1.5:
                        stop_prem = max(
                            stop_prem, entry_premium + (peak_prem - entry_premium) * 0.50
                        )

                    if profit_pct >= 0.80:
                        exit_premium = mid_prem
                        spot_exit = S_mid
                        actual_hold = check_idx - day_idx
                        exit_reason = "profit_target"
                        break
                    if mid_prem <= stop_prem:
                        exit_premium = mid_prem
                        spot_exit = S_mid
                        actual_hold = check_idx - day_idx
                        exit_reason = (
                            "trailing_stop" if stop_prem >= entry_premium else "initial_stop"
                        )
                        break
                else:
                    exp_bars = _get_bars_up_to(
                        index_data, idx_sym, sorted_dates[min(exit_idx, len(sorted_dates) - 1)]
                    )
                    if exp_bars:
                        S_exit = exp_bars[-1].close
                        spot_exit = S_exit
                        if allow_btst:
                            # Held to expiry: intrinsic value.
                            if opt_type == "CALL":
                                exit_premium = max(S_exit - strike, 0)
                            else:
                                exit_premium = max(strike - S_exit, 0)
                        else:
                            # Closed before expiry: the option still has time
                            # value. Pricing it at intrinsic understated exits.
                            dte_left = max((expiry_date - sorted_dates[exit_idx]).days, 1)
                            exit_premium = black_scholes(
                                S_exit, strike, dte_left / 365.0, r_rate, sigma, opt_type
                            )

                pnl_usd = (exit_premium - entry_premium) * multiplier * usd_rate * lots
                risk_usd = stop_dist_pts * multiplier * usd_rate * lots

                opt_costs = option_costs(
                    underlying=idx_sym,
                    entry_premium=entry_premium,
                    exit_premium=exit_premium,
                    lots=lots,
                    multiplier=multiplier,
                    usd_rate=usd_rate,
                    as_of=date,
                )
                pnl_usd -= opt_costs.total
                cost_breakdown["commission_total"] += opt_costs.commission
                cost_breakdown["slippage_total"] += (
                    opt_costs.slippage_entry + opt_costs.slippage_exit
                )
                cost_breakdown["cost_total"] += opt_costs.total
                cost_breakdown["cost_count"] += 1

                realized_r = _realized_r(pnl_usd, risk_usd)
                r_distribution["realized"].append(realized_r)
                fno_capital_at_risk += total_cost

                actual_exit_date = sorted_dates[min(day_idx + actual_hold, len(sorted_dates) - 1)]

                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{future_name}_{opt_type.lower()}",
                        marks=_marks,
                        strategy=decision.strategy_name,
                        underlying=idx_sym,
                        instrument=f"INDEX_{opt_type}",
                        direction=decision.direction,
                        entry_date=date,
                        exit_date=actual_exit_date,
                        entry_cost=round(total_cost, 2),
                        exit_value=round(total_cost + pnl_usd, 2),
                        pnl=round(pnl_usd, 2),
                        pnl_pct=round(pnl_usd / max(total_cost, 0.01) * 100, 2),
                        hold_days=actual_hold,
                        details={
                            "contract": f"{future_name} {strike:.0f}{opt_type[0]}E",
                            "index_name": spec.get("name", ""),
                            "country": country,
                            "exchange": spec.get("exchange", ""),
                            "opt_type": opt_type,
                            "strike": round(strike, 2),
                            "lots": lots,
                            "multiplier": multiplier,
                            "currency": spec.get("currency", "USD"),
                            "trade_mode": trade_mode,
                            "spot_entry": round(spot_entry, 2),
                            "spot_exit": round(spot_exit, 2),
                            "entry_premium": round(entry_premium, 2),
                            "exit_premium": round(exit_premium, 2),
                            "iv": round(sigma, 4),
                            "cost_per_lot": round(cost_1lot, 2),
                            "stop_loss_premium": round(stop_prem, 2),
                            "risk_1R_usd": round(risk_usd, 2),
                            "expiry_date": expiry_date.isoformat(),
                            "dte_at_entry": days_to_expiry,
                            "expected_r": round(decision.expected_r, 2),
                            "realized_r": round(realized_r, 2),
                            "exit_reason": exit_reason,
                            "costs_usd": round(opt_costs.total, 2),
                            # Bought premium: a put is a long put (bearish view).
                            "position": "long",
                            "view": "bearish" if opt_type == "PUT" else "bullish",
                            "conviction": round(decision.conviction, 3),
                            "rationale": decision.rationale,
                            "graph_intel": decision.graph_intel,
                            "regime_key": _compose_regime_key_local(ctx),
                        },
                    )
                )

            # ── INDEX_SPREAD: real expiry, 2% risk lot sizing ──
            elif decision.instrument_type == "INDEX_SPREAD":
                expiry_date = _next_weekly_expiry(date, opt_expiry_rule)
                days_to_expiry = (expiry_date - date).days
                if days_to_expiry < 2:
                    expiry_date = _next_weekly_expiry(date + dt.timedelta(days=2), opt_expiry_rule)
                    days_to_expiry = (expiry_date - date).days
                if days_to_expiry < 2:
                    continue

                if allow_btst:
                    exit_idx = None
                    for ei in range(day_idx + 1, len(sorted_dates)):
                        if sorted_dates[ei] >= expiry_date:
                            exit_idx = ei
                            break
                    if exit_idx is None or exit_idx >= len(sorted_dates):
                        continue
                else:
                    exit_idx = day_idx + 1 if day_idx + 1 < len(sorted_dates) else None
                    if exit_idx is None:
                        continue
                hold_d = exit_idx - day_idx

                r_rate = 0.05
                sigma = max(rv, 0.12)
                legs = _spread_legs(decision.direction, decision.strike, decision.second_leg)
                if not legs:
                    # Unknown structure: skip rather than invent a strike.
                    signals_filtered += 1
                    continue

                T_entry = days_to_expiry / 365.0  # calendar days -> years
                entry_value = _spread_value(legs, price, T_entry, r_rate, sigma)
                # entry_value > 0: net debit paid; < 0: net credit received.
                if abs(entry_value) < 0.5:
                    continue
                is_credit = entry_value < 0
                max_loss_pts, max_profit_pts = _spread_bounds(legs, entry_value)
                if max_loss_pts <= 0 or max_profit_pts <= 0:
                    continue

                # 1R = 60% of the defined max loss (for a debit spread that is
                # 60% of the debit, as before). Profit target: 75% of max profit
                # for debits, 50% of the credit for credits.
                stop_dist_pts = max_loss_pts * 0.60
                target_pts = max_profit_pts * (0.50 if is_credit else 0.75)
                # Capital tied up per lot: the debit, or the margin on a credit
                # (its max loss).
                capital_pts = max_loss_pts if is_credit else entry_value
                cost_1lot = capital_pts * multiplier * usd_rate
                lots = _option_lots(
                    available_capital,
                    stop_dist_pts,
                    cost_1lot,
                    multiplier,
                    usd_rate,
                    days_to_expiry,
                )
                if lots < 1:
                    signals_filtered += 1
                    continue
                total_cost = cost_1lot * lots

                spot_entry = price
                peak_pnl_pts = 0.0
                stop_pnl_pts = -stop_dist_pts
                exit_value = entry_value
                spot_exit = price
                locked_pnl_pts = 0.0
                qty_remaining = 1.0
                exit_reason = "eod_close" if not allow_btst else "expiry"
                actual_hold = hold_d
                trade_mode = "BTST" if allow_btst else "INTRADAY"

                _marks: dict[dt.date, float] = {}  # unrealised P&L by day, for the curve
                for check_idx in range(day_idx + 1, min(exit_idx + 1, len(sorted_dates))):
                    check_date = sorted_dates[check_idx]
                    check_bars = _get_bars_up_to(index_data, idx_sym, check_date)
                    if not check_bars:
                        continue
                    S_mid = check_bars[-1].close
                    dte_remaining = max((expiry_date - check_date).days, 0)
                    T_mid = max(dte_remaining, 1) / 365.0
                    mid_value = _spread_value(legs, S_mid, T_mid, r_rate, sigma)
                    pnl_pts_now = mid_value - entry_value
                    _marks[check_date] = (
                        (locked_pnl_pts + pnl_pts_now * qty_remaining) * multiplier * usd_rate * lots
                    )

                    # Stop: no clipping, the close is booked wherever it lands.
                    if pnl_pts_now <= -stop_dist_pts:
                        exit_value = mid_value
                        spot_exit = S_mid
                        locked_pnl_pts += pnl_pts_now * qty_remaining
                        qty_remaining = 0.0
                        actual_hold = check_idx - day_idx
                        exit_reason = "hard_1R_stop"
                        break

                    profit_frac = pnl_pts_now / max(max_loss_pts, 0.01)
                    peak_pnl_pts = max(peak_pnl_pts, pnl_pts_now)

                    if profit_frac >= 0.30:
                        stop_pnl_pts = max(stop_pnl_pts, 0.0)
                    if profit_frac >= 0.50 and qty_remaining > 0.75:
                        locked_pnl_pts += pnl_pts_now * 0.50
                        qty_remaining = 0.50
                    if qty_remaining <= 0.50 and peak_pnl_pts > 0:
                        stop_pnl_pts = max(stop_pnl_pts, peak_pnl_pts * 0.50)
                    if pnl_pts_now >= target_pts:
                        exit_value = mid_value
                        spot_exit = S_mid
                        locked_pnl_pts += pnl_pts_now * qty_remaining
                        qty_remaining = 0.0
                        actual_hold = check_idx - day_idx
                        exit_reason = "profit_target"
                        break
                    if pnl_pts_now <= stop_pnl_pts:
                        exit_value = mid_value
                        spot_exit = S_mid
                        locked_pnl_pts += pnl_pts_now * qty_remaining
                        qty_remaining = 0.0
                        actual_hold = check_idx - day_idx
                        exit_reason = "trailing_stop" if stop_pnl_pts >= 0 else "initial_stop"
                        break
                else:
                    last_bars = _get_bars_up_to(
                        index_data, idx_sym, sorted_dates[min(exit_idx, len(sorted_dates) - 1)]
                    )
                    if last_bars:
                        S_exit = last_bars[-1].close
                        spot_exit = S_exit
                        if allow_btst:
                            exit_value = _spread_payoff(legs, S_exit)
                        else:
                            dte_left = max((expiry_date - sorted_dates[exit_idx]).days, 1)
                            exit_value = _spread_value(
                                legs, S_exit, dte_left / 365.0, r_rate, sigma
                            )
                        locked_pnl_pts += (exit_value - entry_value) * qty_remaining

                pnl_usd = locked_pnl_pts * multiplier * usd_rate * lots
                risk_usd = stop_dist_pts * multiplier * usd_rate * lots

                spr_costs = spread_costs(
                    underlying=idx_sym,
                    net_debit=abs(entry_value),
                    exit_value=abs(exit_value),
                    lots=lots,
                    multiplier=multiplier,
                    usd_rate=usd_rate,
                    as_of=date,
                )
                if len(legs) > 2:
                    # spread_costs prices two legs; scale commission per leg.
                    spr_costs = type(spr_costs)(
                        commission=spr_costs.commission * len(legs) / 2,
                        slippage_entry=spr_costs.slippage_entry,
                        slippage_exit=spr_costs.slippage_exit,
                    )
                pnl_usd -= spr_costs.total
                cost_breakdown["commission_total"] += spr_costs.commission
                cost_breakdown["slippage_total"] += (
                    spr_costs.slippage_entry + spr_costs.slippage_exit
                )
                cost_breakdown["cost_total"] += spr_costs.total
                cost_breakdown["cost_count"] += 1

                realized_r = _realized_r(pnl_usd, risk_usd)
                r_distribution["realized"].append(realized_r)
                fno_capital_at_risk += total_cost

                actual_exit_date = sorted_dates[min(day_idx + actual_hold, len(sorted_dates) - 1)]
                leg_txt = "/".join(
                    f"{'+' if q > 0 else '-'}{K:.0f}{t[0]}" for K, t, q in legs
                )

                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{future_name}_spread",
                        marks=_marks,
                        strategy=decision.strategy_name,
                        underlying=idx_sym,
                        instrument="INDEX_SPREAD",
                        direction=decision.direction,
                        entry_date=date,
                        exit_date=actual_exit_date,
                        entry_cost=round(total_cost, 2),
                        exit_value=round(total_cost + pnl_usd, 2),
                        pnl=round(pnl_usd, 2),
                        pnl_pct=round(pnl_usd / max(total_cost, 0.01) * 100, 2),
                        hold_days=actual_hold,
                        details={
                            "contract": f"{future_name} {leg_txt}",
                            "index_name": spec.get("name", ""),
                            "country": country,
                            "exchange": spec.get("exchange", ""),
                            "legs": [
                                {"strike": round(K, 2), "type": t, "qty": q} for K, t, q in legs
                            ],
                            "position": "short_premium" if is_credit else "long_premium",
                            "lots": lots,
                            "multiplier": multiplier,
                            "currency": spec.get("currency", "USD"),
                            "trade_mode": trade_mode,
                            "entry_value": round(entry_value, 2),
                            "exit_value": round(exit_value, 2),
                            "max_loss_pts": round(max_loss_pts, 2),
                            "max_profit_pts": round(max_profit_pts, 2),
                            "spot_entry": round(spot_entry, 2),
                            "spot_exit": round(spot_exit, 2),
                            "iv": round(sigma, 4),
                            "cost_per_lot": round(cost_1lot, 2),
                            "stop_loss_pts": round(stop_dist_pts, 2),
                            "risk_1R_usd": round(risk_usd, 2),
                            "expiry_date": expiry_date.isoformat(),
                            "dte_at_entry": days_to_expiry,
                            "expected_r": round(decision.expected_r, 2),
                            "realized_r": round(realized_r, 2),
                            "exit_reason": exit_reason,
                            "costs_usd": round(spr_costs.total, 2),
                            "conviction": round(decision.conviction, 3),
                            "rationale": decision.rationale,
                            "graph_intel": decision.graph_intel,
                            "regime_key": _compose_regime_key_local(ctx),
                        },
                    )
                )

        # ══════════════════════════════════════════════════════════
        #  TRACK 2: EQUITY INVESTMENT — stock positions only
        # ══════════════════════════════════════════════════════════
        for ticker, bars in equity_data.items():
            bars_to_date = _get_bars_up_to(equity_data, ticker, date)
            ctx = _build_ctx(ticker, bars_to_date, "EQUITY")
            if ctx is None:
                continue

            shocks_analyzed += 1
            decision = orchestrate_fn(ctx)

            # Option-C refactor (sibling of the F&O site above):
            # trust the orchestrator. If EXECUTE, we continue; if SKIP,
            # we count and move on. No local conviction or R-hurdle
            # re-litigation — those are the orchestrator's job.
            if decision.action == "SKIP":
                signals_filtered += 1
                continue

            if decision.instrument_type != "EQUITY":
                continue

            r_distribution["accepted"].append(decision.expected_r)
            signals_generated += 1

            if any(p.signal.ticker == ticker for p in equity_positions) or any(
                o["ticker"] == ticker for o in _pending_entries
            ):
                continue

            price = ctx.current_price
            atr_val = ctx.atr
            atr_mult = 3.0
            if decision.direction == "LONG":
                sl_price = price - atr_val * atr_mult
                tp_price = price + atr_val * atr_mult * 1.5
                action = TradeAction.LONG
            else:
                sl_price = price + atr_val * atr_mult
                tp_price = price - atr_val * atr_mult * 1.5
                action = TradeAction.SHORT

            rr = abs(tp_price - price) / max(abs(sl_price - price), 0.01)
            frac = kelly_fraction_single(decision.conviction, max(rr, 0.3))
            frac = min(frac, max_position_pct / 100.0)

            # Equity opens come out of Track 2 — the F&O budget is
            # reserved and cannot be touched here.
            shares = compute_position_size(cash_track2, frac, price)
            stop_dist = abs(price - sl_price)
            risk_usd: float | None = None
            if _risk_budget:
                # A stop-out may lose at most the orchestrator's risk
                # budget (max_risk_pct already carries the VIX, drawdown
                # and risk-multiplier scaling).
                risk_usd = cash_track2 * max(float(decision.max_risk_pct), 0.0) / 100.0
                if stop_dist > 0:
                    shares = min(shares, int(risk_usd / stop_dist))
            if shares > 0 and price * shares < cash_track2 * 0.80:
                if not _fill_next_open:
                    cash_track2 -= _equity_open_cash(shares, price)
                # NB: the legacy kwargs `signal_id` / `action` / `confidence`
                # are now read-only properties on TradeIntent. Constructing
                # with them raises ValidationError (the bug that broke the
                # entire 20-scenario walk-forward). Use the canonical
                # required fields: intent_id / direction / alpha_score.
                signal = TradeSignal(
                    intent_id=f"bt_{date}_{ticker}_eq",
                    execute=True,
                    timestamp=dt.datetime.combine(date, dt.time()),
                    ticker=ticker,
                    direction=action,
                    alpha_horizon=AlphaHorizon.SECOND_ORDER,
                    alpha_score=AlphaScore(
                        ticker=ticker,
                        direction=action,
                        factor_score=decision.conviction,
                        bayesian_conviction=decision.conviction,
                        unified_conviction=decision.conviction,
                        expected_r=getattr(decision, "expected_r", 2.0) or 2.0,
                        min_r=getattr(decision, "min_r", 1.5) or 1.5,
                        rationale=decision.rationale[:120],
                    ),
                    strategy_name=decision.strategy_name,
                    rationale=f"[{decision.strategy_name}] {decision.rationale}",
                    status=SignalStatus.PENDING,
                )
                # Capture the regime key + strategy metadata at entry so
                # the trade outcomes logger can group by (strategy,
                # regime) for priors recalibration.
                entry_regime = _compose_regime_key_local(ctx)
                if _fill_next_open:
                    # Decided on today's close; filled at the next open.
                    _pending_entries.append(
                        {
                            "ticker": ticker,
                            "signal": signal,
                            "action": action,
                            "alloc_usd": price * shares,
                            "risk_usd": risk_usd,
                            "stop_dist": stop_dist,
                            "regime_key": entry_regime,
                            "strategy_name": decision.strategy_name,
                            "conviction": float(decision.conviction),
                            "expected_r": float(getattr(decision, "expected_r", 0.0) or 0.0),
                        }
                    )
                    continue
                equity_positions.append(
                    BacktestTrade(
                        signal=signal,
                        entry_price=price,
                        entry_date=dt.datetime.combine(date, dt.time()),
                        shares=shares,
                        stop_loss_price=sl_price,
                        take_profit_price=tp_price,
                        regime_key=entry_regime,
                        strategy_name=decision.strategy_name,
                        conviction=float(decision.conviction),
                        expected_r=float(getattr(decision, "expected_r", 0.0) or 0.0),
                        # Batch-2/E: pin 1R in dollars at entry so the
                        # pyramid trail survives past-breakeven ratchets.
                        initial_risk_per_share=abs(price - sl_price),
                    )
                )

        # ══════════════════════════════════════════════════════════
        #  TRACKS 4-8: FX, COMMODITY, CRYPTO, ETF, RATE FUTURES
        # ══════════════════════════════════════════════════════════
        # Multi-asset trades are recorded as FnOTrade entries with
        # appropriate instrument types. Cost models use the asset-
        # class-specific functions from shared/cost_model.py.
        # These tracks only fire when shock_context provides routing
        # targets for non-equity asset classes.
        if _shock_active and shock_context and not point_in_time:
            from shared.contract_specs import (
                COMMODITY_CONTRACT_SPECS,
                RATE_CONTRACT_SPECS,
            )
            from shared.cost_model import (
                commodity_futures_costs,
                rate_futures_costs,
            )
            from shared.cost_model import (
                crypto_costs as _crypto_costs,
            )
            from shared.cost_model import (
                fx_costs as _fx_costs,
            )

            causal = shock_context.get("causal_intel", shock_context)
            _direction = "LONG" if causal.get("expected_direction") == "BULLISH" else "SHORT"

            # Dedup: only allow one open simulated trade per target at a time.
            # Per-run state (was a function attribute that leaked across runs).

            def _sim_available(key: str, hold: int) -> bool:
                if key in _sim_open_until and _sim_open_until[key] > date:
                    return False
                _sim_open_until[key] = date + dt.timedelta(days=hold)
                return True

            # Tracks 4–8 below book a FIXED % move in the predicted direction
            # (no market data), so they always win. They are off unless
            # AYVID_BT_SIMULATED_TRACKS=1, and must never feed published results.
            if os.getenv("AYVID_BT_SIMULATED_TRACKS", "0") != "1":
                causal = {
                    **causal,
                    "fx_targets": [], "commodity_targets": [], "crypto_targets": [],
                    "etf_targets": [], "rates_targets": [],
                }

            # Track 4 — FX
            for pair in causal.get("fx_targets", []):
                if not _sim_available(f"fx_{pair}", 3):
                    continue
                fx_conv = 0.65
                fx_r = 1.8
                fx_lots = max(0.1, min(cash_track1 * 0.01 / 100_000, 2.0))
                fx_cost_val = _fx_costs(pair, fx_lots, holding_days=3)
                # Simulate FX PnL: 0.5% move in AI's predicted direction, minus costs
                fx_pnl = fx_lots * 100_000 * 0.005
                fx_pnl -= fx_cost_val.total
                cost_breakdown["cost_total"] += fx_cost_val.total
                cost_breakdown["cost_count"] += 1
                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{pair}_fx",
                        strategy="fx_macro_trend",
                        underlying=pair,
                        instrument="FX",
                        direction=_direction,
                        entry_date=date,
                        exit_date=date + dt.timedelta(days=3),
                        entry_cost=round(fx_lots * 100_000 * 0.01, 2),
                        exit_value=round(fx_lots * 100_000 * 0.01 + fx_pnl, 2),
                        pnl=round(fx_pnl, 2),
                        pnl_pct=round(fx_pnl / max(fx_lots * 100_000 * 0.01, 1) * 100, 2),
                        hold_days=3,
                        details={
                            "pair": pair,
                            "lots": round(fx_lots, 2),
                            "cost": round(fx_cost_val.total, 2),
                            "regime_key": "FX__SHOCK",
                            "simulated": True,
                        },
                    )
                )

            # Track 5 — Commodity Futures
            for symbol in causal.get("commodity_targets", []):
                if not _sim_available(f"com_{symbol}", 5):
                    continue
                spec = COMMODITY_CONTRACT_SPECS.get(symbol)
                if spec is None:
                    continue
                com_lots = 1
                com_price = 100.0  # placeholder — real price from data
                com_cost = commodity_futures_costs(symbol, com_price, com_price * 1.01, com_lots)
                # Simulate: 1% move in AI's predicted direction, minus costs
                com_pnl = com_price * 0.01 * spec.multiplier * com_lots
                com_pnl -= com_cost.total
                cost_breakdown["cost_total"] += com_cost.total
                cost_breakdown["cost_count"] += 1
                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{symbol}_com",
                        strategy="commodity_supply_shock",
                        underlying=symbol,
                        instrument="COMMODITY_FUTURE",
                        direction=_direction,
                        entry_date=date,
                        exit_date=date + dt.timedelta(days=5),
                        entry_cost=round(com_price * spec.multiplier * spec.margin_pct * com_lots, 2),
                        exit_value=round(com_price * spec.multiplier * spec.margin_pct * com_lots + com_pnl, 2),
                        pnl=round(com_pnl, 2),
                        pnl_pct=round(com_pnl / max(com_price * spec.multiplier * spec.margin_pct, 1) * 100, 2),
                        hold_days=5,
                        details={
                            "contract": spec.name,
                            "multiplier": spec.multiplier,
                            "lots": com_lots,
                            "cost": round(com_cost.total, 2),
                            "regime_key": "COMMODITY__SHOCK",
                            "simulated": True,
                        },
                    )
                )

            # Track 6 — Crypto
            for symbol in causal.get("crypto_targets", []):
                if not _sim_available(f"crypto_{symbol}", 3):
                    continue
                crypto_alloc = cash_track1 * 0.005  # 0.5% of Track 1 per crypto position
                crypto_cost_val = _crypto_costs(crypto_alloc)
                # Simulate: 2% move in AI's predicted direction, minus costs
                crypto_pnl = crypto_alloc * 0.02
                crypto_pnl -= crypto_cost_val.total
                cost_breakdown["cost_total"] += crypto_cost_val.total
                cost_breakdown["cost_count"] += 1
                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{symbol}_crypto",
                        strategy="crypto_momentum",
                        underlying=symbol,
                        instrument="CRYPTO",
                        direction=_direction,
                        entry_date=date,
                        exit_date=date + dt.timedelta(days=3),
                        entry_cost=round(crypto_alloc, 2),
                        exit_value=round(crypto_alloc + crypto_pnl, 2),
                        pnl=round(crypto_pnl, 2),
                        pnl_pct=round(crypto_pnl / max(crypto_alloc, 1) * 100, 2),
                        hold_days=3,
                        details={
                            "asset": symbol,
                            "notional": round(crypto_alloc, 2),
                            "cost": round(crypto_cost_val.total, 2),
                            "regime_key": "CRYPTO__SHOCK",
                            "simulated": True,
                        },
                    )
                )

            # Track 7 — ETF (uses equity cost model)
            for symbol in causal.get("etf_targets", []):
                if not _sim_available(f"etf_{symbol}", 5):
                    continue
                etf_alloc = cash_track1 * 0.01
                etf_price = 100.0  # placeholder
                etf_shares = max(1, int(etf_alloc / max(etf_price, 1)))
                etf_cost = equity_costs(etf_price, etf_price * 1.01, etf_shares)
                # Simulate: 0.8% move in AI's predicted direction, minus costs
                etf_pnl = etf_price * 0.008 * etf_shares
                etf_pnl -= etf_cost.total
                cost_breakdown["cost_total"] += etf_cost.total
                cost_breakdown["cost_count"] += 1
                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{symbol}_etf",
                        strategy="etf_supply_chain_expression",
                        underlying=symbol,
                        instrument="ETF",
                        direction=_direction,
                        entry_date=date,
                        exit_date=date + dt.timedelta(days=5),
                        entry_cost=round(etf_price * etf_shares, 2),
                        exit_value=round(etf_price * etf_shares + etf_pnl, 2),
                        pnl=round(etf_pnl, 2),
                        pnl_pct=round(etf_pnl / max(etf_price * etf_shares, 1) * 100, 2),
                        hold_days=5,
                        details={
                            "etf": symbol,
                            "shares": etf_shares,
                            "cost": round(etf_cost.total, 2),
                            "regime_key": "ETF__SHOCK",
                            "simulated": True,
                        },
                    )
                )

            # Track 8 — Rate/Bond Futures
            for symbol in causal.get("rates_targets", []):
                if not _sim_available(f"rate_{symbol}", 5):
                    continue
                spec = RATE_CONTRACT_SPECS.get(symbol)
                if spec is None:
                    continue
                rate_lots = 1
                rate_cost_val = rate_futures_costs(symbol, rate_lots)
                # Bond futures: 0.5 points per shock in AI's predicted direction
                rate_pnl = 0.5 * spec.multiplier * rate_lots
                rate_pnl -= rate_cost_val.total
                cost_breakdown["cost_total"] += rate_cost_val.total
                cost_breakdown["cost_count"] += 1
                fno_trades.append(
                    FnOTrade(
                        trade_id=f"bt_{date}_{symbol}_rate",
                        strategy="rates_macro",
                        underlying=symbol,
                        instrument="RATE_FUTURE",
                        direction=_direction,
                        entry_date=date,
                        exit_date=date + dt.timedelta(days=5),
                        entry_cost=round(130 * spec.multiplier * spec.margin_pct * rate_lots, 2),
                        exit_value=round(130 * spec.multiplier * spec.margin_pct * rate_lots + rate_pnl, 2),
                        pnl=round(rate_pnl, 2),
                        pnl_pct=round(rate_pnl / max(130 * spec.multiplier * spec.margin_pct, 1) * 100, 2),
                        hold_days=5,
                        details={
                            "contract": spec.name,
                            "multiplier": spec.multiplier,
                            "lots": rate_lots,
                            "cost": round(rate_cost_val.total, 2),
                            "regime_key": "RATES__SHOCK",
                            "simulated": True,
                        },
                    )
                )

        # ── Release F&O capital for settled trades ──
        _settle_fno(date)

        position_value = sum(
            _equity_mark_value(p, date_eq_prices.get(p.signal.ticker, p.entry_price))
            for p in equity_positions
        )
        position_value += _open_fno_marks(date)
        equity_curve.append(cash_track1 + cash_track2 + position_value)
        equity_dates.append(date.isoformat())

    # ── Close remaining equity positions ──
    # At the last close inside the window. This used to take the last bar
    # in the whole file, which can lie weeks past end_date (lookahead).
    last_day = sorted_dates[-1]
    for pos in equity_positions:
        ticker_bars = _get_bars_up_to(equity_data, pos.signal.ticker, last_day)
        last_price = ticker_bars[-1].close if ticker_bars else pos.entry_price
        pos.exit_reason = pos.exit_reason or "window_end"
        _close_position(pos, last_price, last_day)
        closed_equity.append(pos)
        cash_track2 += _equity_close_cash(pos)
    equity_positions = []
    _settle_fno(last_day)

    all_closed_equity = closed_equity
    all_fno = [t for t in fno_trades if t.exit_date is not None]
    total_fno_pnl = sum(t.pnl for t in all_fno)
    # The final point is the settled cash of both tracks, so it includes
    # the costs of positions closed at window end.
    final_equity = cash_track1 + cash_track2
    equity_curve[-1] = final_equity

    total_trades = len(all_closed_equity) + len(all_fno)
    fno_winners = len([t for t in all_fno if t.pnl > 0])
    eq_winners = len([t for t in all_closed_equity if t.pnl > 0])
    total_winners = fno_winners + eq_winners

    curve_span_days = float((sorted_dates[-1] - sorted_dates[0]).days) if sorted_dates else 0.0
    metrics = _compute_metrics(
        all_closed_equity, equity_curve, initial_equity, days, span_days=curve_span_days
    )
    if total_trades > 0:
        metrics["win_rate"] = total_winners / total_trades * 100

    if initial_equity > 0:
        metrics["total_return_pct"] = (final_equity / initial_equity - 1) * 100

    # Fix: include F&O trades in profit_factor, avg_hold_days, avg_win/loss_pct
    all_pnls: list[float] = [t.pnl for t in all_closed_equity if t.is_closed]
    all_pnls.extend(ft.pnl for ft in all_fno)
    gross_win_all = sum(p for p in all_pnls if p > 0)
    gross_loss_all = abs(sum(p for p in all_pnls if p <= 0))
    metrics["profit_factor"] = gross_win_all / max(gross_loss_all, 1e-10)

    all_hold_days: list[int] = [t.hold_days for t in all_closed_equity if t.is_closed]
    all_hold_days.extend(ft.hold_days for ft in all_fno)
    if all_hold_days:
        metrics["avg_hold_days"] = float(np.mean(all_hold_days))

    win_pcts = [t.pnl_pct for t in all_closed_equity if t.is_closed and t.pnl > 0]
    win_pcts.extend(ft.pnl_pct for ft in all_fno if ft.pnl > 0)
    loss_pcts = [t.pnl_pct for t in all_closed_equity if t.is_closed and t.pnl <= 0]
    loss_pcts.extend(ft.pnl_pct for ft in all_fno if ft.pnl <= 0)
    if win_pcts:
        metrics["avg_win_pct"] = float(np.mean(win_pcts))
    if loss_pcts:
        metrics["avg_loss_pct"] = float(np.mean(loss_pcts))

    # Indices traded
    indices_traded = sorted(set(ft.underlying for ft in all_fno))
    index_country_map = {
        sym: INDEX_FUTURES_SPECS.get(sym, {}).get("country", "?") for sym in indices_traded
    }

    result = BacktestResult(
        start_date=dt.datetime.combine(sorted_dates[0], dt.time()),
        end_date=dt.datetime.combine(sorted_dates[-1], dt.time()),
        initial_equity=initial_equity,
        final_equity=final_equity,
        total_return_pct=metrics["total_return_pct"],
        annualized_return_pct=metrics["annualized_return_pct"],
        sharpe_ratio=metrics["sharpe_ratio"],
        max_drawdown_pct=metrics["max_drawdown_pct"],
        total_trades=total_trades,
        winning_trades=total_winners,
        losing_trades=total_trades - total_winners,
        win_rate=metrics["win_rate"],
        avg_win_pct=metrics["avg_win_pct"],
        avg_loss_pct=metrics["avg_loss_pct"],
        avg_hold_days=metrics["avg_hold_days"],
        profit_factor=metrics["profit_factor"],
        trades=all_closed_equity,
        fno_trade_log=all_fno,
        equity_curve=[
            {"date": d, "equity": round(e, 2)} for d, e in zip(equity_dates, equity_curve)
        ],
        shocks_analyzed=shocks_analyzed,
        signals_generated=signals_generated,
        signals_executed=total_trades,
        signals_filtered=signals_filtered,
    )

    accepted_r = r_distribution["accepted"]
    realized_r = r_distribution["realized"]
    rejected_r = r_distribution["rejected"]

    r_stats: dict[str, Any] = {
        "trades_accepted": len(accepted_r),
        "trades_rejected_low_r": len(rejected_r),
        "avg_expected_r": round(np.mean(accepted_r), 2) if accepted_r else 0.0,
        "avg_realized_r": round(np.mean(realized_r), 2) if realized_r else 0.0,
        "median_realized_r": round(float(np.median(realized_r)), 2) if realized_r else 0.0,
        "pct_positive_r": round(
            len([r for r in realized_r if r > 0]) / max(len(realized_r), 1) * 100, 1
        ),
        "r_75th": round(float(np.percentile(realized_r, 75)), 2) if realized_r else 0.0,
        "r_25th": round(float(np.percentile(realized_r, 25)), 2) if realized_r else 0.0,
    }
    eq_costs_total = sum(t.costs_usd for t in all_closed_equity)
    eq_commission = sum(t.commission_usd for t in all_closed_equity)
    eq_slippage = sum(t.slippage_usd for t in all_closed_equity)
    fno_costs = cost_breakdown["cost_total"]
    result.extra_stats = {
        "fno_trades": len(all_fno),
        "equity_trades": len(all_closed_equity),
        "fno_pnl": round(total_fno_pnl, 2),
        "indices_traded": indices_traded,
        "index_countries": index_country_map,
        "r_distribution": r_stats,
        "transaction_costs": {
            "fno_commission_usd": round(cost_breakdown["commission_total"], 2),
            "fno_slippage_usd": round(cost_breakdown["slippage_total"], 2),
            "fno_costs_usd": round(fno_costs, 2),
            "equity_costs_usd": round(eq_costs_total, 2),
            "equity_commission_usd": round(eq_commission, 2),
            "equity_slippage_usd": round(eq_slippage, 2),
            "total_costs_usd": round(fno_costs + eq_costs_total, 2),
            "cost_drag_pct": round((fno_costs + eq_costs_total) / max(initial_equity, 1) * 100, 3),
            "round_trip_count": cost_breakdown["cost_count"] + len(all_closed_equity),
            "model": "IBKR Tiered (post-cost)",
        },
    }

    log.info(
        f"Backtest complete: {result.total_return_pct:+.2f}% return, "
        f"Sharpe={result.sharpe_ratio:.2f}, MaxDD={result.max_drawdown_pct:.1f}%, "
        f"{result.total_trades} trades ({result.win_rate:.0f}% win rate) "
        f"[{len(all_fno)} index F&O + {len(all_closed_equity)} equity], "
        f"Indices: {', '.join(indices_traded) or 'none'}, "
        f"F&O PnL=${total_fno_pnl:+,.0f}"
    )
    return result


# ── F&O Strategy Helpers ─────────────────────────────────────


def _compute_hurst_fast(closes: np.ndarray, max_lag: int = 20) -> float:
    """Fast Hurst exponent via R/S analysis.

    LEGACY_VARIANT: Different lag grid / chunking from the canonical
    `execution_engine.math._primitives.compute_hurst`. Used by the
    equity screener (`screen_best_equities`) only. Kept as-is so the
    published universe doesn't shift under Phase-2 DRY consolidation —
    full unification is a Phase-3 item (re-calibration required).
    """
    if len(closes) < max_lag + 2:
        return 0.5
    log_returns = np.diff(np.log(closes))
    lags = range(2, min(max_lag + 1, len(log_returns)))
    rs_list: list[float] = []
    lag_list: list[float] = []
    for lag in lags:
        chunks = [log_returns[i : i + lag] for i in range(0, len(log_returns) - lag + 1, lag)]
        if not chunks:
            continue
        rs_vals: list[float] = []
        for chunk in chunks:
            if len(chunk) < 2:
                continue
            mean = np.mean(chunk)
            deviate = np.cumsum(chunk - mean)
            R = float(np.max(deviate) - np.min(deviate))
            S = float(np.std(chunk, ddof=1))
            if S > 1e-12:
                rs_vals.append(R / S)
        if rs_vals:
            rs_list.append(np.log(np.mean(rs_vals)))
            lag_list.append(np.log(lag))
    if len(rs_list) < 3:
        return 0.5
    coeffs = np.polyfit(lag_list, rs_list, 1)
    return float(np.clip(coeffs[0], 0.0, 1.0))


@dataclass
class FnOTrade:
    """Single F&O / multi-asset backtest trade.

    Supports index options, futures, FX, commodities, crypto, ETFs, and rate futures.
    """

    trade_id: str
    strategy: str
    underlying: str  # symbol: "^GSPC", "EURUSD", "CL", "BTC", etc.
    instrument: str  # INDEX_FUTURE|INDEX_CALL|INDEX_PUT|INDEX_SPREAD|FX|COMMODITY_FUTURE|CRYPTO|ETF|RATE_FUTURE
    direction: str  # "LONG" or "SHORT"
    entry_date: dt.date
    exit_date: dt.date | None = None
    entry_cost: float = 0.0
    exit_value: float = 0.0
    pnl: float = 0.0
    pnl_pct: float = 0.0
    hold_days: int = 0
    details: dict = field(default_factory=dict)
    # Unrealised P&L (USD, before costs) on each day the trade was open,
    # so the equity curve moves while it is held instead of jumping on exit.
    marks: dict = field(default_factory=dict, repr=False)

    def mark_on(self, day: dt.date) -> float:
        """Unrealised P&L on ``day``: the latest mark on or before it, 0 if none.

        Only meaningful while the trade is open (entry_date < day < exit_date);
        on the exit day the realised P&L is booked to cash instead.
        """
        best_day = None
        for d in self.marks:
            if d <= day and (best_day is None or d > best_day):
                best_day = d
        return float(self.marks[best_day]) if best_day is not None else 0.0

    @property
    def is_winner(self) -> bool:
        return self.pnl > 0
