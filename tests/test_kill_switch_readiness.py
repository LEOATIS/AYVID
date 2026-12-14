"""Readiness must fail when orders can be placed without an armed kill switch."""

from __future__ import annotations

import stat
from types import SimpleNamespace

import pytest

from backend.core.readiness_checks import (
    evaluate_kill_switch,
    kill_switch_readiness,
    kill_switch_required,
)


class _Mode:
    def __init__(self, value: str) -> None:
        self.value = value


@pytest.mark.parametrize(
    ("mode", "auto", "required"),
    [
        ("shadow", False, False),
        (_Mode("shadow"), False, False),
        ("shadow", True, True),
        ("ib_paper", False, True),
        (_Mode("ib_paper"), True, True),
        ("ib_live", False, True),
        (None, False, False),
    ],
)
def test_kill_switch_required(mode, auto, required):
    assert kill_switch_required(mode, auto) is required


def test_shadow_research_deploy_stays_ready_without_watchdog():
    ok, reason = evaluate_kill_switch("shadow", False, watchdog_running=False)
    assert ok and reason is None


def test_ib_paper_without_watchdog_is_not_ready():
    ok, reason = evaluate_kill_switch("ib_paper", True, watchdog_running=False)
    assert not ok
    assert "watchdog" in reason
    assert "ib_paper" in reason


def test_auto_execute_in_shadow_without_watchdog_is_not_ready():
    ok, _ = evaluate_kill_switch("shadow", True, watchdog_running=False)
    assert not ok


def test_ib_paper_with_running_watchdog_is_ready():
    ok, reason = evaluate_kill_switch("ib_paper", True, watchdog_running=True)
    assert ok and reason is None


def test_check_does_not_probe_watchdog_when_not_required():
    def _boom() -> bool:
        raise AssertionError("probe must not run for a shadow deploy")

    settings_obj = SimpleNamespace(EXECUTION_MODE="shadow", AUTO_EXECUTE=False)
    assert kill_switch_readiness(settings_obj, _boom) == (True, None)


def test_check_uses_probe_when_required():
    settings_obj = SimpleNamespace(EXECUTION_MODE="ib_paper", AUTO_EXECUTE=True)
    assert kill_switch_readiness(settings_obj, lambda: True) == (True, None)
    ok, _ = kill_switch_readiness(settings_obj, lambda: False)
    assert not ok


def test_resolve_watchdog_binary_prefers_prebuilt(tmp_path, monkeypatch):
    from execution_engine.watchdog import mmap_bridge

    fake = tmp_path / "ayvid-kill-switch"
    fake.write_text("#!/bin/sh\nexit 0\n")
    fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv(mmap_bridge.KILL_SWITCH_BINARY_ENV, str(fake))

    def _no_compile():
        raise AssertionError("must not compile when a prebuilt binary exists")

    monkeypatch.setattr(mmap_bridge, "_compile_if_needed", _no_compile)
    assert mmap_bridge.resolve_watchdog_binary() == fake


def test_resolve_watchdog_binary_falls_back_to_compile(tmp_path, monkeypatch):
    from execution_engine.watchdog import mmap_bridge

    monkeypatch.setenv(mmap_bridge.KILL_SWITCH_BINARY_ENV, str(tmp_path / "missing"))
    monkeypatch.setattr(mmap_bridge, "_PREBUILT_DEFAULT", tmp_path / "also-missing")
    sentinel = tmp_path / "compiled"
    monkeypatch.setattr(mmap_bridge, "_compile_if_needed", lambda: sentinel)
    assert mmap_bridge.resolve_watchdog_binary() == sentinel


class TestReadyEndpoint:
    """End-to-end through the FastAPI /ready route."""

    @pytest.fixture
    def client(self):
        pytest.importorskip("fastapi")
        from fastapi import FastAPI
        from fastapi.testclient import TestClient

        from backend.core import observability

        app = FastAPI()
        app.include_router(observability._readiness_router())
        previous = observability._readiness_checks.get("kill_switch")
        observability.mark_ready(components={"kill_switch": False})
        yield TestClient(app)
        observability.unregister_readiness_check("kill_switch")
        if previous is not None:
            observability.register_readiness_check("kill_switch", previous)
        observability.mark_ready(components={})

    def test_503_when_required_and_watchdog_missing(self, client):
        from backend.core import observability

        settings_obj = SimpleNamespace(EXECUTION_MODE="ib_paper", AUTO_EXECUTE=True)
        observability.register_readiness_check(
            "kill_switch", lambda: kill_switch_readiness(settings_obj, lambda: False)
        )
        r = client.get("/ready")
        assert r.status_code == 503
        body = r.json()
        assert body["stage"] == "ready"
        assert body["checks"]["kill_switch"]["ok"] is False
        assert "watchdog" in body["reason"]

    def test_200_for_shadow_research_deploy(self, client):
        from backend.core import observability

        settings_obj = SimpleNamespace(EXECUTION_MODE="shadow", AUTO_EXECUTE=False)
        observability.register_readiness_check(
            "kill_switch", lambda: kill_switch_readiness(settings_obj, lambda: False)
        )
        r = client.get("/ready")
        assert r.status_code == 200
        assert r.json()["checks"]["kill_switch"]["ok"] is True

    def test_crashing_check_fails_closed(self, client):
        from backend.core import observability

        def _raise():
            raise RuntimeError("boom")

        observability.register_readiness_check("kill_switch", _raise)
        r = client.get("/ready")
        assert r.status_code == 503

