"""Clean calibration/trade_outcomes.jsonl and regenerate calibration/priors.json.

Three steps:

1. **Filter the outcomes log.** Drops every row from the fixed-move
   backtest tracks (FX, rates, commodity, ETF, crypto: each booked a
   fixed % move in the predicted direction) and any row with no real
   price source (``backtesting.outcome_filter.drop_reason(strict=True)``),
   and every repeat of a trade that a later rerun appended again.
   Standard library only.
2. **Move hand-written prose out of priors.json.** ``_block_reason``
   strings not produced by code, and ``_note`` strings, go to
   ``calibration/manual_regime_blocks.json``. The block flags stay; each
   manual block is tagged ``_block_source`` (and ``_block_policy:
   sticky`` for the ``Batch-*`` policy blocks that must survive a
   rebuild). Standard library only.
3. **Regenerate priors.json** from the cleaned log with the existing
   builder ``backtesting.trade_outcomes.rebuild_priors_from_outcomes``.
   Needs numpy (installed in CI and the images); skip it with
   ``--filter-only``.

Usage::

    python scripts/rebuild_calibration.py               # all three steps
    python scripts/rebuild_calibration.py --filter-only # steps 1 and 2
    python scripts/rebuild_calibration.py --dry-run     # report only
"""

from __future__ import annotations

import argparse
import json
import os
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from backtesting.outcome_filter import drop_reason, outcome_identity  # noqa: E402

DEFAULT_OUTCOMES = REPO_ROOT / "calibration" / "trade_outcomes.jsonl"
DEFAULT_PRIORS = REPO_ROOT / "calibration" / "priors.json"
DEFAULT_MANUAL = REPO_ROOT / "calibration" / "manual_regime_blocks.json"

# _block_reason strings that code writes (trade_outcomes.rebuild_priors_from_outcomes).
GENERATED_REASON_PREFIXES = ("auto-blocked from outcomes:",)
OUTCOME_STAT_KEYS = ("n", "mean_r", "std_r", "sharpe", "win_rate")


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = path.stat().st_mode & 0o777 if path.exists() else 0o644
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise


def filter_outcomes(src: Path, dst: Path, *, dry_run: bool = False) -> dict[str, Any]:
    kept: list[str] = []
    dropped: Counter[str] = Counter()
    dropped_by_strategy: Counter[str] = Counter()
    malformed = 0
    total = 0
    seen: set[str] = set()
    for line in src.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        total += 1
        try:
            row = json.loads(line)
        except json.JSONDecodeError:
            malformed += 1
            continue
        reason = drop_reason(row, strict=True)
        if not reason:
            key = outcome_identity(row)
            reason = "duplicate_of_earlier_run" if key in seen else None
            seen.add(key)
        if reason:
            dropped[reason] += 1
            dropped_by_strategy[str(row.get("strategy") or "?")] += 1
            continue
        kept.append(line.strip())
    if not dry_run:
        _atomic_write_text(dst, "\n".join(kept) + ("\n" if kept else ""))
    return {
        "rows_before": total,
        "rows_after": len(kept),
        "malformed": malformed,
        "dropped": dict(dropped),
        "dropped_by_strategy": dict(dropped_by_strategy.most_common()),
    }


def _is_generated_reason(reason: str) -> bool:
    return any(reason.startswith(p) for p in GENERATED_REASON_PREFIXES)


def move_manual_prose(priors_path: Path, manual_path: Path, *, dry_run: bool = False) -> dict[str, Any]:
    payload = json.loads(priors_path.read_text(encoding="utf-8"))
    priors: dict[str, dict[str, dict[str, Any]]] = payload.get("priors", {})

    manual: dict[str, Any] = {}
    if manual_path.exists():
        manual = json.loads(manual_path.read_text(encoding="utf-8"))
    blocks: dict[str, dict[str, Any]] = manual.setdefault("blocks", {})
    notes: dict[str, dict[str, str]] = manual.setdefault("notes", {})

    moved_reasons = moved_notes = 0
    for strategy, cells in priors.items():
        for regime, cell in cells.items():
            reason = cell.get("_block_reason")
            if isinstance(reason, str) and reason and not _is_generated_reason(reason):
                sticky = reason.startswith("Batch-")
                blocks.setdefault(strategy, {})[regime] = {
                    "blocked_by_regime": bool(cell.get("blocked_by_regime")),
                    "sticky": sticky,
                    "reason": reason,
                }
                del cell["_block_reason"]
                moved_reasons += 1
            note = cell.pop("_note", None)
            if isinstance(note, str) and note:
                notes.setdefault(strategy, {})[regime] = note
                moved_notes += 1

    # Re-apply every manual block as a generated tag so the flag and its
    # provenance stay visible in priors.json without the prose.
    for strategy, regimes in blocks.items():
        for regime, entry in regimes.items():
            cell = priors.setdefault(strategy, {}).setdefault(regime, {})
            if entry.get("blocked_by_regime"):
                cell["blocked_by_regime"] = True
                cell["_block_source"] = manual_path.name
                if entry.get("sticky"):
                    cell["_block_policy"] = "sticky"

    manual["_about"] = (
        "Hand-written regime policy for calibration/priors.json. Edit this file, "
        "not priors.json; scripts/rebuild_calibration.py copies the block flags "
        "into priors.json and tags them with _block_source. 'sticky' blocks are "
        "never lifted by outcome statistics."
    )
    if not dry_run:
        _atomic_write_text(manual_path, json.dumps(manual, indent=2, sort_keys=True) + "\n")
        _atomic_write_text(priors_path, json.dumps(payload, indent=2))
    return {"moved_block_reasons": moved_reasons, "moved_notes": moved_notes}


def reset_outcome_stats(priors_path: Path) -> int:
    """Clear outcome-derived stats so cells whose rows were removed don't
    keep stale numbers; the rebuild re-adds stats for cells that still
    have evidence. Offline-calibrator cells (no ``mean_r``) are untouched."""
    payload = json.loads(priors_path.read_text(encoding="utf-8"))
    cleared = 0
    for cells in payload.get("priors", {}).values():
        for cell in cells.values():
            if "mean_r" in cell:
                for key in OUTCOME_STAT_KEYS:
                    cell.pop(key, None)
                cleared += 1
            reason = cell.get("_block_reason")
            if isinstance(reason, str) and _is_generated_reason(reason):
                del cell["_block_reason"]
                if cell.get("_block_policy") != "sticky":
                    cell["blocked_by_regime"] = False
    _atomic_write_text(priors_path, json.dumps(payload, indent=2))
    return cleared


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--outcomes", type=Path, default=DEFAULT_OUTCOMES)
    ap.add_argument("--priors", type=Path, default=DEFAULT_PRIORS)
    ap.add_argument("--manual", type=Path, default=DEFAULT_MANUAL)
    ap.add_argument("--filter-only", action="store_true", help="skip the numpy priors rebuild")
    ap.add_argument("--dry-run", action="store_true", help="report counts, write nothing")
    args = ap.parse_args(argv)

    report: dict[str, Any] = {"outcomes": filter_outcomes(args.outcomes, args.outcomes, dry_run=args.dry_run)}
    if args.priors.exists():
        report["priors_prose"] = move_manual_prose(args.priors, args.manual, dry_run=args.dry_run)

    if not args.filter_only and not args.dry_run:
        from backtesting.trade_outcomes import rebuild_priors_from_outcomes

        report["outcome_cells_reset"] = reset_outcome_stats(args.priors)
        rebuilt = rebuild_priors_from_outcomes(outcomes_path=args.outcomes, priors_path=args.priors)
        # Re-apply manual blocks the rebuild may not know about (new cells).
        move_manual_prose(args.priors, args.manual)
        report["priors_rebuild"] = {k: v for k, v in rebuilt.items() if k != "priors"}

    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
