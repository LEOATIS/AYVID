"""Regression tests for the backend / infra review fixes.

Covers: deploy smoke expectation and data_store rsync excludes, the
Cloud Run AUTO_EXECUTE single-definition, rollback SHA handling, async
routes no longer blocking the loop, bounded find_victims depth, the
/pipeline/status auth guard, the single-owner kill-switch mmap lock, the
C++ seqlock reader, and the get_metric MCP annotation.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import inspect
import re
import shutil
import subprocess
import threading
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[1]
WORKFLOWS = REPO / ".github" / "workflows"


# ── workflows / infra ────────────────────────────────────────────────
def _step_run(workflow: str, step_name: str) -> str:
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((WORKFLOWS / workflow).read_text())
    for job in doc["jobs"].values():
        for step in job.get("steps", []):
            if step.get("name") == step_name:
                return step["run"]
    raise AssertionError(f"step {step_name!r} not found in {workflow}")


def _deploy_text() -> str:
    return (WORKFLOWS / "deploy-gcp.yml").read_text()


def test_smoke_test_expects_auto_execute_false():
    text = _deploy_text()
    assert 'if [ "$AUTO" != "False" ]; then' in text
    assert '"$AUTO" != "True"' not in text
    # The deploy step and Terraform both pin the web service to false.
    assert "AUTO_EXECUTE=false" in text


def test_data_store_rsync_excludes_runner_owned_files():
    m = re.search(r'gsutil -m -q rsync -r -x "([^"]+)" \\\s*\n\s*data_store/', _deploy_text())
    assert m, "data_store rsync line not found"
    exclude = re.compile(m.group(1))
    for path in ("signal_book.json", "signal_book.json.bak", "signal_history.jsonl",
                 "ohlcv/AAPL.parquet", "intraday/x.csv"):
        assert exclude.search(path), path
    for path in ("supply_edges_pit.jsonl", "pit_graph/edges.json", "indices/spx.json"):
        assert not exclude.search(path), path


def test_cloud_run_does_not_map_auto_execute_secret_to_env():
    tf = (REPO / "infra" / "cloudrun.tf").read_text()
    assert 'if k != "auto-execute"' in tf
    # Exactly one plain AUTO_EXECUTE env, pinned false.
    assert len(re.findall(r'name\s*=\s*"AUTO_EXECUTE"', tf)) == 1
    assert re.search(r'name\s*=\s*"AUTO_EXECUTE"\s*\n\s*value\s*=\s*"false"', tf)
    # PAPER_TRADING only ever comes from the secret, never a plain env too.
    assert 'name  = "PAPER_TRADING"' not in tf
    # The runner VM still reads the auto-execute secret.
    assert '"auto-execute"' in (REPO / "infra" / "main.tf").read_text()


def test_rollback_never_interpolates_target_sha_into_shell():
    yaml = pytest.importorskip("yaml")
    doc = yaml.safe_load((WORKFLOWS / "rollback.yml").read_text())
    assert doc["env"]["TARGET_SHA"] == "${{ inputs.target_sha }}"
    for job_name, job in doc["jobs"].items():
        runs = [s.get("run", "") for s in job.get("steps", [])]
        assert not any("inputs.target_sha" in r for r in runs), job_name
        if any("$TARGET_SHA" in r for r in runs[:-1]) and job_name != "notify":
            first_use = next(i for i, r in enumerate(runs) if "$TARGET_SHA" in r)
            assert "^[0-9a-f]{7,40}$" in runs[first_use], job_name
    roll = _step_run("rollback.yml", "Roll Cloud Run to the SHA")
    assert '--update-env-vars="BUILD_SHA=$TARGET_SHA"' in roll


# ── async routes don't block the loop ────────────────────────────────
def test_file_and_gcs_routes_are_sync_or_offloaded():
    pytest.importorskip("fastapi")
    from backend.api.v1.endpoints import calibration_routes, live_routes, system_routes

    for fn in (live_routes.signals, live_routes.equity_curve, live_routes.runner_status,
               live_routes.backtests_index, live_routes.get_allocation,
               calibration_routes.priors_file, calibration_routes.priors_cell,
               system_routes.get_pipeline_status, system_routes.snapshot_info,
               system_routes.runner_info):
        assert not inspect.iscoroutinefunction(fn), fn.__name__
    src = inspect.getsource(live_routes.signals_stream)
    assert "to_thread(signals)" in src


def test_allocation_route_no_longer_awaits_a_string(tmp_path, monkeypatch):
    pytest.importorskip("fastapi")
    from backend.api.v1.endpoints import live_routes

    (tmp_path / "positions.json").write_text('{"AAPL": {"entry_price": 10, "shares": 2}}')
    monkeypatch.setattr(live_routes, "LIVE_DIR", tmp_path)
    out = live_routes.get_allocation()
    assert out["total_positions"] == 1


def test_research_query_offloads_rate_limit_write():
    src = (REPO / "backend/api/v1/endpoints/research_routes.py").read_text()
    assert "await asyncio.to_thread(_query_limiter.check, store, actor.workspace_id)" in src


def test_live_case_reads_graph_edges_off_the_event_loop(monkeypatch):
    from backend.services import live_case
    from shared.types import NewsItem

    now = dt.datetime.now(dt.UTC)
    item = NewsItem(timestamp=now - dt.timedelta(hours=1),
                    title="Nvidia reinstates Huang as CEO", source="test", symbols=["NVDA"])
    seen: dict[str, int] = {}

    async def fake_headlines(_watchlist):
        seen["loop"] = threading.get_ident()
        return [item]

    def fake_edges(root):
        seen["edges"] = threading.get_ident()
        return []

    monkeypatch.setattr(live_case, "_fetch_headlines", fake_headlines)
    monkeypatch.setattr(live_case, "_graph_edges", fake_edges)
    config = live_case.load_config()
    config["watchlist"] = sorted(set(config.get("watchlist", [])) | {"NVDA"})
    monkeypatch.setattr(live_case, "load_config", lambda: config)
    monkeypatch.setattr(live_case, "_cache", None)
    asyncio.run(live_case.get_live_case(force=True))
    assert "edges" in seen and seen["edges"] != seen["loop"]



# ── graph routes ─────────────────────────────────────────────────────
def test_find_victims_rejects_unbounded_depth_and_hides_errors(monkeypatch):
    pytest.importorskip("fastapi")
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.v1.endpoints import graph_routes
    from backend.core.security import verify_api_key

    app = FastAPI()
    app.include_router(graph_routes.router, prefix="/graph")
    app.dependency_overrides[verify_api_key] = lambda: None
    client = TestClient(app, raise_server_exceptions=False)

    for depth in (0, 7, 50):
        assert client.post(f"/graph/find-victims/NVDA?max_depth={depth}").status_code == 422

    import graph_intelligence.tools.neo4j_tools as neo

    async def boom(*_a, **_k):
        raise RuntimeError("bolt://secret-host:7687 auth failed for user neo4j")

    monkeypatch.setattr(neo, "find_hidden_victims", boom)
    r = client.post("/graph/find-victims/NVDA?max_depth=6")
    assert r.status_code == 500
    assert "secret-host" not in r.text and "neo4j" not in r.text.lower()


def test_graph_routes_do_not_echo_exception_text():
    src = (REPO / "backend/api/v1/endpoints/graph_routes.py").read_text()
    assert "str(exc)" not in src and "{exc}" not in src
    assert "Query(4, ge=1, le=6)" in src


# ── /pipeline/status auth ────────────────────────────────────────────
def test_pipeline_status_requires_api_key():
    src = (REPO / "backend/core/main.py").read_text()
    assert '@app.get("/pipeline/status", dependencies=[Depends(verify_api_key)])' in src


# ── kill-switch single owner ─────────────────────────────────────────
def test_mmap_bridge_allows_only_one_owner(tmp_path):
    from execution_engine.watchdog.mmap_bridge import (
        KillSwitchOwnedElsewhere,
        RiskMmapBridge,
        kill_switch_owned_elsewhere,
    )

    path = tmp_path / "risk.mmap"
    assert not kill_switch_owned_elsewhere(str(path))
    owner = RiskMmapBridge(path=str(path))
    try:
        owner.update(1.0, 0.1, 0.2, 100.0, 101.0)
        frame = path.read_bytes()
        with pytest.raises(KillSwitchOwnedElsewhere):
            RiskMmapBridge(path=str(path))
        # The refused second writer must not have truncated the owner's frame.
        assert path.read_bytes() == frame
        assert owner.read()["portfolio_equity"] == 100.0
        assert kill_switch_owned_elsewhere(str(path))
    finally:
        owner.close()
    assert not kill_switch_owned_elsewhere(str(path))
    RiskMmapBridge(path=str(path)).close()


def test_mmap_lock_is_released_when_owner_process_exits(tmp_path):
    import sys

    path = tmp_path / "risk.mmap"
    code = (
        "import sys; from execution_engine.watchdog.mmap_bridge import RiskMmapBridge; "
        f"RiskMmapBridge(path={str(path)!r}); sys.exit(0)"
    )
    env = {"PYTHONPATH": ":".join(sys.path)}
    subprocess.run([sys.executable, "-c", code], cwd=REPO, env=env, check=True, timeout=60)
    from execution_engine.watchdog.mmap_bridge import kill_switch_owned_elsewhere

    assert not kill_switch_owned_elsewhere(str(path))


# ── C++ seqlock reader ───────────────────────────────────────────────
CPP = REPO / "execution_engine" / "watchdog" / "kill_switch.cpp"


def test_cpp_reader_rechecks_seq_begin_after_payload_copy():
    src = CPP.read_text()
    body = src[src.index("static bool read_risk_state_seqlock("):]
    body = body[: body.index("\n}\n")]
    memcpy = body.index("std::memcpy(&out, &frame->payload")
    s3 = body.index("uint64_t s3 = __atomic_load_n(&frame->seq_begin")
    assert memcpy < body.index("uint64_t s2 = __atomic_load_n(&frame->seq_end") < s3
    assert "s1 == s3 && s1 == s2 && (s1 & 1ULL) == 0" in body


def test_python_writer_order_matches_reader_contract():
    src = (REPO / "execution_engine/watchdog/mmap_bridge.py").read_text()
    order = [
        src.index("self._mm[0:_SEQ_SIZE] = seq_odd"),
        src.index("self._mm[_SEQ_SIZE:_SEQ_SIZE + _PAYLOAD_SIZE] = payload"),
        src.index("self._mm[_SEQ_SIZE + _PAYLOAD_SIZE:_STRUCT_SIZE] = seq_even"),
        src.index("self._mm[0:_SEQ_SIZE] = seq_even"),
    ]
    assert order == sorted(order)


@pytest.mark.skipif(shutil.which("g++") is None, reason="g++ not installed")
def test_cpp_watchdog_still_compiles():
    r = subprocess.run(["g++", "-std=c++17", "-fsyntax-only", str(CPP)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr


# ── MCP annotations ──────────────────────────────────────────────────
def test_get_metric_is_not_marked_read_only():
    pytest.importorskip("mcp")
    import anyio

    from integrations.mcp_server.server import build_server

    server = build_server(client=object())
    listed = {t.name: t for t in anyio.run(server.list_tools)}

    def ann(name):
        return listed[name].annotations.model_dump(by_alias=True, exclude_none=True)

    assert ann("get_metric")["readOnlyHint"] is False
    assert ann("get_metric")["idempotentHint"] is True
    assert ann("get_metric")["destructiveHint"] is False
    for name in ("trace_exposure", "find_analog_shocks"):
        assert ann(name)["readOnlyHint"] is True
