"""Readiness checks that must hold for the API to take traffic.

Kept free of FastAPI imports so the decision logic can be unit-tested
on its own. ``backend.core.observability`` evaluates registered checks
on every ``/ready`` call.

Kill switch
-----------
The C++ watchdog (``execution_engine/watchdog``) is the only thing that
flattens positions independently of Python on a risk breach. When this
process can place orders, a missing or dead watchdog must take the
instance out of rotation instead of leaving ``/ready`` green.

The switch is *required* when either:

* ``EXECUTION_MODE`` is not ``shadow`` (orders route to an IB account), or
* ``AUTO_EXECUTE`` is on (signals are filled without a human).

A shadow, research-only deploy (``EXECUTION_MODE=shadow`` and
``AUTO_EXECUTE=false``) never needs the watchdog and stays ready.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

ReadinessResult = tuple[bool, str | None]


def _mode_value(mode: Any) -> str:
    value = getattr(mode, "value", mode)
    return str(value or "shadow").strip().lower()


def kill_switch_required(execution_mode: Any, auto_execute: Any) -> bool:
    """True when this process may route or auto-fill orders."""
    return _mode_value(execution_mode) != "shadow" or bool(auto_execute)


def evaluate_kill_switch(
    execution_mode: Any,
    auto_execute: Any,
    watchdog_running: bool,
) -> ReadinessResult:
    """Pure decision: (ready, reason-if-not-ready)."""
    if not kill_switch_required(execution_mode, auto_execute):
        return True, None
    if watchdog_running:
        return True, None
    return (
        False,
        "kill switch required (EXECUTION_MODE="
        f"{_mode_value(execution_mode)}, AUTO_EXECUTE={bool(auto_execute)}) "
        "but the C++ watchdog process is not running",
    )


def _watchdog_running_from_orchestrator() -> bool:
    try:
        from backend.services import orchestrator
    except Exception:
        return False
    proc = getattr(orchestrator, "_watchdog_proc", None)
    if proc is None:
        return False
    try:
        return proc.poll() is None
    except Exception:
        return False


def kill_switch_readiness(
    settings_obj: Any = None,
    watchdog_running: Callable[[], bool] | None = None,
) -> ReadinessResult:
    """Readiness check registered with ``/ready``.

    Reads settings at call time so an env change in tests or a hot
    reload is respected, and asks the orchestrator whether the watchdog
    subprocess it spawned is still alive.
    """
    if settings_obj is None:
        from shared.config import settings as settings_obj  # noqa: N811
    mode = getattr(settings_obj, "EXECUTION_MODE", "shadow")
    auto = getattr(settings_obj, "AUTO_EXECUTE", False)
    if not kill_switch_required(mode, auto):
        return True, None
    probe = watchdog_running or _watchdog_running_from_orchestrator
    return evaluate_kill_switch(mode, auto, probe())


__all__ = [
    "ReadinessResult",
    "evaluate_kill_switch",
    "kill_switch_readiness",
    "kill_switch_required",
]
