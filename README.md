<p align="center">
  <img src="frontend/public/brand/wordmark-horizontal-light.svg" alt="AYVID" height="72">
</p>

# AYVID

**Evidence-first AI financial research.** [ayvid.ai](https://www.ayvid.ai)

*AYVID stands for Asymmetric Yield via Intelligent Decision.*

When a shock hits the market, general AI tools summarise the headline and guess
at the arithmetic. AYVID traces who is exposed one, two and three steps away
along the supply chain, computes every figure from SEC filings in code, and links
every sentence to the filing or calculation it came from. Save a thesis with the
conditions that would break it, and AYVID keeps checking them as new data lands.

AYVID is a research tool. It places no orders and makes no return promises.

## What's in this repository

| Part | What it is | Where |
|---|---|---|
| **Research workspace** | Ask about a company, an event or a comparison. Answers carry citations to filings (with accession numbers) and to deterministic calculations. Theses, screener, watchlists. | `frontend/` (workspace routes), `backend/` |
| **Shock Lab** | The engine underneath: detects market shocks, propagates them through a supply-chain graph, and replays them historically. **Paper only.** | `graph_intelligence/`, `backtesting/`, `execution_engine/` |
| **Website** | The public site at ayvid.ai. | `frontend/` (marketing routes) |

The research workspace has no import path to the execution engine; CI enforces it.

### How an answer is built

1. **Ask.** Tickers are resolved per exchange; ambiguity is surfaced, not guessed.
2. **Retrieve.** Statements live from SEC EDGAR, daily prices, and the supply-chain graph.
3. **Verify.** Margins, growth, volatility and drawdown are computed in Python. Period, currency and scale mismatches are refused.
4. **Analyse.** Shocks propagate through supplier, customer and competitor links, ranked by dependence.
5. **Inspect.** Every citation opens the filing, or the formula and inputs behind a number.
6. **Monitor.** "What changed?" re-checks a saved thesis; missing data reads unknown, never zero.

Every statement is labelled as a reported fact, a deterministic calculation, a
management statement, a model interpretation or an unverified hypothesis.

### Historical replay (Shock Lab)

The Shock Lab replays 20 named historical shocks, 2018 to 2025, on paper.

The first published run (+33.43% graph-filtered vs −99.98% naive) has been
withdrawn. About half of its P&L came from FX, commodity, crypto, ETF and rates
trades that booked a fixed move in the predicted direction instead of market
prices, and the exposed companies in each scenario were chosen in hindsight.
Those simulated tracks are now off by default (`AYVID_BT_SIMULATED_TRACKS`).

The point-in-time rerun ([`document/backtests/pit_rerun.json`](document/backtests/pit_rerun.json))
reads exposure only from links filed with the SEC before each shock date
([`data_store/supply_edges_pit.jsonl`](data_store/supply_edges_pit.jsonl): 2,325
supplier, customer and competitor links from 10-K and 20-F filings, each with
its filing date and accession number), prices every trade from adjusted market
data and takes costs out of the equity curve.

| | All 20 shocks | Without the best two |
|---|---|---|
| Paper trades | 101 | 81 |
| Total P&L on $1M per shock | −$5,609 | −$12,513 |
| Mean / median per shock | −0.03% / 0.00% | −0.07% / 0.00% |
| Shocks that ended up | 6 of 20 | 4 of 18 |
| Costs paid | $2,555 | $2,044 |

Six shocks had filing links to trade. The macro shocks traded only their
center and the index, and SVB, Didi and RSX had no price history. Options are
still priced with Black-Scholes on realized volatility. The result is a small
loss, which is the point: the Shock Lab tests whether the graph finds the
right companies, not whether it makes money.

These figures come from the December 14 rerun, after a code review fixed
option time to expiry (calendar days over 365, not 252), the futures exit
price (it now keeps the cost-of-carry basis), the volatility regime (it was
stuck on normal), and a strategy blocklist that had been tuned on the same
2018 to 2025 years and is now only applied after them. Before those fixes
the same rerun showed +$7,444.

#### Rules V2 (December 18)

A second review found four problems in how the rerun trades, not in the
graph: the equity strategy only ever bought, so for the 16 shocks that were
bad news it never traded the graph's main call (short the victims); orders
were decided and filled at the same close; a shock that had already
reversed still drove full-size signals; and new trades could open up to 91
days after the shock. Rule set V2 fixes all four
([`backtesting/point_in_time.py`](backtesting/point_in_time.py), `PitRules`)
and was committed before it was ever run. Shorts pay a 1% a year borrow fee.

| | All 20 shocks | Without the best two |
|---|---|---|
| Paper trades | 53 | 50 |
| Total P&L on $1M per shock | +$5,557 | +$807 |
| Mean / median per shock | +0.03% / 0.00% | +0.00% / 0.00% |
| Shocks that ended up | 7 of 20 | 5 of 18 |
| Costs paid | $1,487 | $1,388 |
| 95% interval for the mean (bootstrap) | −0.02% to +0.08% | −0.04% to +0.05% |

The 29 victim shorts made +$11,358 (62% won); the 24 longs lost $5,801. The
interval for the mean still includes zero, so this is not evidence of an
edge yet, and the dollar figures are small because the strategy puts little
of the $1M to work. [`pit_rerun_v2.json`](document/backtests/pit_rerun_v2.json)
has every trade. [`pit_ablation.json`](document/backtests/pit_ablation.json)
runs V1, each V2 rule alone and V2 on the same prices: no single rule turns
the result positive, and same-day fills were flattering V1 (next-open fills
alone take V1 from −$3,781 to −$13,726 in that run). Yahoo's prices moved
slightly between fetches, so V1 came to −$3,781 there against −$5,609 on
December 14.

**Does the graph call the direction?** [`graph_skill.json`](document/backtests/graph_skill.json)
answers this with no trading rules: each exposed company's return against
the S&P 500, signed by the direction the graph gave it. Across 92 companies
in the six shocks with filing links, the graph's call was right on average:
+1.1% after five sessions and +3.0% after 63, when 60% of the companies had
moved the way the graph said. The scenario-level bootstrap interval is above
zero at 5 and 63 sessions, but the sign-flip p value is about 0.07 to 0.09. Much of the early move
happens on day 0. From the day-0 close onward, which is what a trader can
still capture, the drift is positive but not significant (+0.9% at 21
sessions, p = 0.28). Six shocks is a small sample; more shocks with filing
links are what would settle it.

The outputs of the first, withdrawn Shock Lab run stay in
[`document/backtests/`](document/backtests/) for reference only.

### Citation accuracy

[`document/evals/citation_accuracy.json`](document/evals/citation_accuracy.json)
runs 25 questions on 10 large caps with no language model, builds a claim
ledger for every answer and re-checks each reported or calculated sentence
against SEC EDGAR. Of 175 checked sentences, 115 matched the filing exactly, 0
disagreed and 60 were price-bar calculations with no filing to check.

---

## Quickstart

You need Python ≥ 3.12 and (optionally, for the full stack) Docker.

```bash
# 1. Install.
make install                                     # editable install of all deps

# 2. Configure. Copy the template and fill in the secrets.
cp .env.example .env                             # OPENAI_API_KEY + NEO4J + IBKR…

# 3. Run a backtest.
ayvid data shock-walkforward --start 2018-01-01 --end 2025-12-31

# 4. (optional) Full pipeline: fresh OHLCV + calibrate + walkforward +
#    auto-rebuild priors from outcomes. Single command.
ayvid data shock-walkforward --ingest --precalibrate --recalibrate \
                             --reset-outcomes

# 5. Start the API + console.
docker compose up -d                             # Neo4j, QuestDB, Qdrant, API, frontend

# 6. Paper replay in shadow mode (no broker connection).
ayvid trade paper-start --shadow --equity 1_000_000
```

Every CLI command has `--help`. Deep operator workflows live in
`calibration/README.md` (priors feedback loop) and
[`document/AYVID_Codebase_Architecture_Analysis.md`](document/AYVID_Codebase_Architecture_Analysis.md).

---

## Shock Lab architecture

The rest of this README documents the Shock Lab engine for contributors.

```
 ┌─────────────────────────────────────────────────────────────────────┐
 │                              AYVID                                  │
 │                                                                     │
 │  ┌─────────────────────────────────────────────────────────────┐   │
 │  │  Graph Intelligence (LangGraph DAG)                         │   │
 │  │    Strategist → Mapper → Researchers → Analyst swarm →      │   │
 │  │    Auditor → Supervisor → Signal                            │   │
 │  │    Bull/Bear debate · JSD epistemic filter · PatternAgent   │   │
 │  └─────────────────────────────────────────────────────────────┘   │
 │                                                                     │
 │  ┌───────────────────────┐     ┌────────────────────────────────┐   │
 │  │ Data Primitives       │     │ Execution Engine               │   │
 │  │   OpenBB / Finnhub    │     │   Kelly + conviction scaling   │   │
 │  │   NER (GPT-4o)        │     │   Black-Scholes, Greeks, EV    │   │
 │  │   Adversarial sanit.  │     │   IB bracket orders + recovery │   │
 │  │   SEC filing analyzer │     │   Pyramid trailing stops       │   │
 │  │   Reddit / StockTwits │     │   C++ kill switch (10 Hz seqlock mmap) │
 │  └───────────────────────┘     └────────────────────────────────┘   │
 │                                                                     │
 │  ┌─────────────────────────────────────────────────────────────┐   │
 │  │  Storage                                                    │   │
 │  │    Neo4j (supply graph) · Qdrant (vectors) ·                │   │
 │  │    QuestDB (ticks)      · Hopsworks (features)              │   │
 │  │    JSONL (local OHLCV, outcomes log)                        │   │
 │  └─────────────────────────────────────────────────────────────┘   │
 │                                                                     │
 │  ┌────────────┐ ┌──────────────┐ ┌─────────────┐ ┌──────────────┐  │
 │  │ CLI (Typer)│ │  FastAPI API │ │ Backtesting │ │ Next.js 15    │  │
 │  │ + REPL     │ │  REST + SSE  │ │ engine      │ │ console + site│  │
 │  └────────────┘ └──────────────┘ └─────────────┘ └──────────────┘  │
 └─────────────────────────────────────────────────────────────────────┘
```

### Three tiers of latency

| Tier | Path | Latency | What runs |
|---|---|---|---|
| 1 | Offline pre-compute | 15 min cadence | LangGraph DAG writes `SignalBook` cache |
| 2 | Fast path | < 100 ms | `fast_execute()` reads cache, routes to IB |
| 3 | Shock override | ~30 s | News invalidates cache, fresh news-aware signal is emitted |

The fast path is pure cache lookup + routing — no LLM calls at trade
time. The graph runs in the background; shocks are detected by the
continuous ingestion worker and trigger thesis-invalidation closes on
any open position whose pinned causal signature no longer holds. See
[`execution_engine/signal_book.py`](execution_engine/signal_book.py)
and
[`data_primitives/pipeline/continuous_worker.py`](data_primitives/pipeline/continuous_worker.py).

### Gate topology (post-Option-C refactor)

Every gate lives in exactly one place:

```
[Orchestrator]  ──  EV gate (4× cost) · priors blocklist · grind-up gate
       │
       ▼  (EXECUTE | SKIP)
[Backtest Engine — dumb simulator]
   capital caps · physics (lots, premium, DTE) · thesis-invalidation ·
   pyramid trailing · hold-time gating
       │
       ▼  (closed trade)
[calibration/trade_outcomes.jsonl]  append-only, backtest + live
       │
       ▼
[rebuild_priors_from_outcomes]  auto-block, auto-unblock, preserve Batch-*
       │
       ▼
[calibration/priors.json]  ◄── supervisor reads on next decision
```

The engine is NOT a second line of defence against bad signals. That is
the orchestrator's job. The engine enforces capital, physics, and
lifecycle only.

---

## Repository layout

```
AYVID/
├── shared/                     Config, types, exceptions, sequence validator
├── data_primitives/            Ingestion, NER, sanitisation, sentiment
├── graph_intelligence/         LangGraph agents + supply-chain tooling
│   ├── agents/                  strategist · mapper · researchers ·
│   │                            analyst · pattern · auditor · supervisor
│   ├── causal_falsification/    Off-hot-path DAG refinery
│   ├── compression/             Chronological + divergence decoding
│   └── tools/                   neo4j, qdrant, dynamic universe
├── execution_engine/           Shock Lab simulation and sizing (paper only)
│   ├── math/                    Kelly, BSM, regime, risk, costs
│   ├── broker/                  IB connection, orders, recovery
│   ├── signal_book.py           Pre-computed signal cache + thesis pins
│   └── watchdog/                C++ kill switch (seqlock mmap, 10 Hz)
├── backtesting/                Historical replay + feedback loop
│   ├── engine.py                Multi-asset simulator (6 asset classes)
│   ├── walkforward.py           Rolling-window aggregator
│   ├── calibrate.py             Offline grid-sweep calibrator
│   └── trade_outcomes.py        Outcomes logger + priors rebuilder
├── backend/                    FastAPI REST + SSE
│   └── core/observability.py    Request IDs, JSON logs, /ready probe
├── cli/                        Typer CLI (46 commands) + REPL + dashboard
│   └── exit_codes.py            Canonical exit codes (CI-parseable)
├── frontend/                   Next.js 15 — marketing site + operations console
├── calibration/                priors.json + trade_outcomes.jsonl (runbook in README)
├── data_store/                 Local OHLCV / features (JSONL)
├── tests/                      pytest — 352 tests, chaos suite, backtest validators
├── infra/                      Terraform (Cloud Run, Compute Engine, Secret Manager)
└── document/
    ├── backtests/               Published post-cost reports
    └── AYVID_Codebase_Architecture_Analysis.md
```

One file, one responsibility. The engine does not validate signals; the
orchestrator does not execute orders; the backend does not mutate
priors. These lines are test-guarded.

---

## Asset classes the Shock Lab simulates

| Asset class | Instruments | Sizing | Hold window |
|---|---|---|---|
| **Equities** | Stocks across a dynamically-screened universe | Kelly-equity (notional basis) | 1–42 days |
| **Index F&O** | Futures, options, spreads on 20 global indices (ES, NQ, NIFTY, FDAX, FTSE, N225, HSI …) | Kelly-futures + options (risk-capital basis) | Intraday / BTST |
| **FX** | Major & minor currency pairs (EUR/USD, GBP/JPY, AUD/NZD …) | Kelly-FX (pip-risk basis) | 1–5 days |
| **Commodities** | Crude oil, gold, natural gas, copper, wheat … | Kelly-futures (contract multiplier basis) | 1–10 days |
| **Crypto** | BTC, ETH, SOL and majors via regulated venues | Kelly-crypto (volatility-adjusted) | 1–7 days |
| **ETFs & Bonds** | Sector ETFs, rate-futures (ZB, ZN, ZF), credit ETFs | Kelly-fixed-income | 1–21 days |

Every strategy name is a canonical key in
[`graph_intelligence/agents/strategist/schema.py::CANONICAL_STRATEGIES`](graph_intelligence/agents/strategist/schema.py).

---

## Operating the system

### CLI entry points (all have `--help`)

```bash
ayvid data   backtest | walkforward | shock-walkforward | calibrate | bulk-ingest
ayvid graph  init | seed | analyze | propose | refine
ayvid trade  paper-start | execute | portfolio | signals | queued | risk
ayvid system status | serve | killswitch | latency
ayvid dashboard         # full-screen Rich terminal monitor
ayvid                   # drops into persistent REPL
```

### Backend API

```bash
ayvid system serve                                # starts FastAPI on :8001
curl http://localhost:8001/health                 # liveness
curl http://localhost:8001/ready                  # readiness (per-component)
curl -H 'X-API-Key: ...' http://localhost:8001/api/v1/trade/portfolio
```

Request IDs are stamped on every response (`X-Request-ID`) and threaded
through logs via a `ContextVar`. Set `AYVID_LOG_FORMAT=json` for
structured JSON logs (Cloud Logging / Datadog / Loki friendly). See
[`backend/core/observability.py`](backend/core/observability.py).

### Feedback loop (priors auto-update from outcomes)

```bash
# Run, log outcomes, rebuild priors from outcomes, restart clean:
ayvid data shock-walkforward --recalibrate --reset-outcomes
```

The rebuilder is idempotent, preserves operator-authored `Batch-*`
policy blocks, and auto-blocks any cell with `n ≥ 5` and `sharpe ≤
−0.5`. Operator runbook in [`calibration/README.md`](calibration/README.md).

---

## Development

### Running the test suite

```bash
make test                                         # all 352 tests, ~15 s
pytest tests/chaos                                # chaos / resilience
pytest tests/test_batch2_lifecycle.py -v          # specific module
```

The chaos suite simulates LLM outages, IB disconnects, OpenBB
timeouts, Neo4j downtime, and total outages. Tests MUST pass before
any change to the decision layer is merged.

### Local environment

```bash
# Bring up the supporting services only (Neo4j / QuestDB / Qdrant).
docker compose up -d neo4j questdb qdrant

# Run the backend locally against those services.
AYVID_BACKEND_URL=http://localhost:8001 ayvid system serve
```

### Debugging a backtest scenario

```bash
ayvid data shock-walkforward --only covid_crash_2020 --name debug_covid
python -c "import asyncio; \
  from backtesting.engine import run_scenario_backtest; \
  r = asyncio.run(run_scenario_backtest('covid_crash_2020', 1e6, min_conviction=0.55)); \
  print(r.total_return_pct)"
```

---

## Deployment

### Docker (local, single-host)

```bash
docker compose up -d              # full stack: services + API + execution + frontend
```

API image runs as non-root (`USER ayvid`), has a healthcheck on
`/health`, and ships tini as the init. The execution image has its
own healthcheck (stale-equity-curve detection) + cpus/mem limits. See
[`Dockerfile`](Dockerfile), [`Dockerfile.execution`](Dockerfile.execution),
[`docker-compose.yml`](docker-compose.yml).

### GCP (production)

Terraform modules under [`infra/`](infra) provision:

- **Cloud Run** for the FastAPI backend. `AYVID_REQUIRE_AUTH=true` is
  injected as env so `verify_api_key` never degrades to dev-mode.
  IAM posture is driven by `backend_public_invoker` (default false)
  and `backend_invoker_members`.
- **Compute Engine VM** for the IBKR Gateway + paper runner + C++
  watchdog. SSH ingress is empty by default
  (`ssh_source_ranges = []`) — operators tunnel via IAP.
- **Artifact Registry** for container images.
- **Secret Manager** for every credential.

```bash
terraform -chdir=infra init -backend-config="bucket=$AYVID_TFSTATE_BUCKET"
terraform -chdir=infra plan  -var "project_id=$GCP_PROJECT"
terraform -chdir=infra apply -var "project_id=$GCP_PROJECT"
```

---

## Design principles

These are not aspirations. They are code-enforced invariants.

1. **One gate per concern.** Signal-quality gating is the orchestrator's
   job. The engine is a simulator. The priors file is the evidence
   ledger. See
   [`tests/test_option_c_pipeline.py::TestOptionCEngineTrustsOrchestrator`](tests/test_option_c_pipeline.py).

2. **Evidence is reversible; policy is not.** Auto-blocks are evidence-
   driven and get auto-unblocked when stats recover. Operator-authored
   `Batch-*` blocks are immortal. See
   [`calibration/README.md`](calibration/README.md).

3. **The watchdog is an independent process.** The Python runner writes
   an 88-byte seqlock frame at 10 Hz; the C++ watchdog reads it with
   acquire-ordered atomic loads, and on breach it sends SIGKILL to
   Python AND flattens the IB book via the Client Portal REST API in
   parallel. Compile-time `static_assert`s enforce frame layout.
   See [`execution_engine/watchdog/kill_switch.cpp`](execution_engine/watchdog/kill_switch.cpp).

4. **Every trade is post-cost.** The backtest engine and the live
   runner use the identical IBKR-Tiered cost model
   ([`shared/cost_model.py`](shared/cost_model.py)) at every
   entry and exit. No cost-free edge ever makes it into a report.

5. **Production surfaces are instrumented.** Every HTTP response
   carries a request-id. Every CLI exit has a canonical code in
   [`cli/exit_codes.py`](cli/exit_codes.py). Every closed trade
   lands in `calibration/trade_outcomes.jsonl`. There is nowhere
   the system "silently succeeds" — if something doesn't show up in
   the logs / the outcomes file / the priors diff, it didn't happen.

6. **The causal graph is empirically falsified.** Supply-chain edges
   proposed by the LLM edge-proposer enter Neo4j at confidence 0.20;
   the weekly refinery runs conditional-independence tests on
   observational returns and updates `r.confidence` only on cells
   that survive. Live traversal filters at `min_edge_confidence=0.6`
   — the LLM cannot smuggle a bad edge into the hot path.

---

## Anthropic Financial Services integration

AYVID adapts skills from Anthropic's open-source
[Claude for Financial Services](https://github.com/anthropics/financial-services)
repository. The integration brings three things into the repo:

1. **A Claude Skills layer** at `.claude/skills/`. 15 skill bundles
   (8 equity-research adapted from upstream, 2 financial-analysis
   adapted from upstream, 5 AYVID-native — including the
   bull/bear/facilitator debate, shock-thesis, causal validation,
   Kelly sizing, and post-mortem). Each skill is a `SKILL.md`
   manifest + sibling `.md` prompt files — Anthropic's file-based
   convention, no build step.

2. **An MCP connector registry** at `.mcp.json` (root) plus runtime
   wrappers at `data_primitives/mcp/`. Five buy-side-relevant MCP
   servers: MT Newswires (real-time news), Aiera (earnings calls),
   FactSet (fundamentals), Moody's (credit), S&P Global (sector tear
   sheets). Each is opt-in via `MCP_*_URL` env vars; when unset, AYVID
   falls back to its existing extractor paths.

3. **A skills loader bridge** at [`shared/skills_loader.py`](shared/skills_loader.py).
   The researcher agent's prompts (`graph_intelligence/agents/researchers/prompts.py`)
   now load their bull/bear/facilitator system + user templates from
   the markdown skills, so the skill files are the single source of
   truth and the Python module is a shim.

See [`document/yc/anthropic_integration.md`](document/yc/anthropic_integration.md)
for the full integration map (what's adapted, what's AYVID-native, the
opt-in matrix, the runtime topology, and the migration recipe for
moving the remaining agents through the loader).

---

## Further reading

Order of usefulness for a new contributor:

1. [`document/AYVID_Codebase_Architecture_Analysis.md`](document/AYVID_Codebase_Architecture_Analysis.md)
   — canonical walk-through of every subsystem with inline design
   rationale.
2. [`calibration/README.md`](calibration/README.md) — the feedback-loop
   operator runbook (priors, outcomes, auto-block semantics).
3. [`document/backtests/SHOCK_VS_NAIVE_COMPARISON.md`](document/backtests/SHOCK_VS_NAIVE_COMPARISON.md)
   — headline naive-vs-shock comparison methodology.
4. [`document/backtests/shock_driven_option_c_full.md`](document/backtests/shock_driven_option_c_full.md)
   — the full 20-scenario walkforward the numbers at the top of this
   README come from.

---

## License

See [`LICENSE`](LICENSE).
