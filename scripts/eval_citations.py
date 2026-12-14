"""Citation-accuracy eval: research answers → claim ledgers → independent EDGAR re-check.

Runs the fixed question set in ``document/evals/citation_questions.json`` through the
research orchestrator in deterministic mode (LLM synthesis off, no LLM keys needed),
reads the claim ledger recorded for each run, re-verifies every RPT / CALC entry
against SEC EDGAR XBRL ``companyfacts`` (``backend.services.claim_verify``) and writes
``document/evals/citation_accuracy.json``.

Needs network to data.sec.gov / www.sec.gov. The EDGAR User-Agent comes from the
repo's ``SEC_EDGAR_EMAIL`` setting (default in ``shared/config.py``).

    python -m scripts.eval_citations                # live EDGAR (the real eval)
    python -m scripts.eval_citations --offline      # plumbing smoke test: nothing can verify
    python -m scripts.eval_citations --limit 3 --out /tmp/citation_accuracy.json
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

DEFAULT_QUESTIONS = REPO_ROOT / "document" / "evals" / "citation_questions.json"
DEFAULT_OUT = REPO_ROOT / "document" / "evals" / "citation_accuracy.json"


def _pct(n: int, d: int) -> float:
    return round(100 * n / d, 2) if d else 0.0


def _git_sha() -> str | None:
    if os.environ.get("GITHUB_SHA"):
        return os.environ["GITHUB_SHA"]
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=REPO_ROOT, capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def aggregate(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Roll per-question ledgers + verification results into the report's headline numbers."""
    entries = [(r, e, v) for r in rows for e, v in zip(r["ledger"]["entries"], r["verification"]["entries"])]
    sentences = len(entries)
    claims = [x for x in entries if x[1]["role"] == "claim"]
    checked = [x for x in entries if x[2]["status"] != "not_checked"]
    status = Counter(v["status"] for _, _, v in checked)
    unsupported_sentences = sum(e["support"] == "unsupported" for _, e, _ in entries)
    unsupported_claims = sum(e["support"] == "unsupported" for _, e, _ in claims)
    reasons = Counter(v["reasons"][0] if v["reasons"] else "-" for _, _, v in checked if v["status"] == "unverifiable")
    mismatches = [{
        "question_id": r["id"], "question": r["question"], "run_id": r["run_id"], "ordinal": e["ordinal"],
        "kind": e["kind"], "section": e["section"], "sentence": e["sentence"], "content_hash": e["content_hash"],
        "reasons": v["reasons"],
        "checks": [c for c in v["checks"] if c["status"] == "mismatch"],
    } for r, e, v in checked if v["status"] == "mismatch"]
    return {
        "questions": len(rows),
        "sentences_total": sentences,
        "claims_total": len(claims),
        "by_kind": dict(sorted(Counter(e["kind"] for _, e, _ in entries).items())),
        "claims_by_kind": dict(sorted(Counter(e["kind"] for _, e, _ in claims).items())),
        "checked_rpt_calc": len(checked),
        "verified": status.get("verified", 0),
        "mismatch": status.get("mismatch", 0),
        "unverifiable": status.get("unverifiable", 0),
        "verified_pct": _pct(status.get("verified", 0), len(checked)),
        "mismatch_pct": _pct(status.get("mismatch", 0), len(checked)),
        "unverifiable_pct": _pct(status.get("unverifiable", 0), len(checked)),
        "unsupported_sentences": unsupported_sentences,
        "unsupported_sentences_pct": _pct(unsupported_sentences, sentences),
        "unsupported_claims": unsupported_claims,
        "unsupported_claims_pct": _pct(unsupported_claims, len(claims)),
        "fixture_backed_sentences": sum(e["fixture_backed"] for _, e, _ in entries),
        "unverifiable_reasons": dict(reasons.most_common()),
        "mismatches": mismatches,
    }


async def _run_all(questions: list[dict[str, Any]], store: Any, facts: Any) -> list[dict[str, Any]]:
    from backend.services.claim_ledger import build_ledger, load_ledger
    from backend.services.claim_verify import verify_ledger
    from backend.services.research_orchestrator import ResearchOrchestrator
    from backend.services.research_store import Actor

    orchestrator = ResearchOrchestrator(store)
    rows = []
    for q in questions:
        t0 = time.perf_counter()
        try:
            art = await orchestrator.run(Actor(), q["question"])
            ledger = load_ledger(store, art["session_id"])
            recorded = ledger is not None
            if ledger is None:  # the hook logs and moves on; rebuild so the eval still sees the answer
                ledger = build_ledger(art, store)
            verification = await asyncio.to_thread(verify_ledger, ledger, facts)
        except Exception as exc:  # one bad question must not hide the rest
            rows.append({"id": q["id"], "question": q["question"], "error": f"{type(exc).__name__}: {exc}"[:300]})
            print(f"  {q['id']:24s} ERROR {type(exc).__name__}: {exc}", file=sys.stderr)
            continue
        s = verification["summary"]
        print(f"  {q['id']:24s} {art['status']:9s} {art['data_mode']:7s} sentences={len(ledger['entries']):3d} "
              f"verified={s['verified']} mismatch={s['mismatch']} unverifiable={s['unverifiable']} "
              f"({time.perf_counter() - t0:.1f}s)", file=sys.stderr)
        rows.append({
            "id": q["id"], "question": q["question"], "category": q.get("category"),
            "tickers": q.get("tickers"), "run_id": art["session_id"], "status": art["status"],
            "data_mode": art["data_mode"], "resolved": [i["symbol"] for i in art["resolution"]["resolved"]],
            "degraded_providers": (art.get("telemetry", {}).get("retrieval") or {}).get("degraded_providers", []),
            "ledger_recorded_with_run": recorded, "ledger_hash": ledger["ledger_hash"],
            "ledger": ledger, "verification": verification,
        })
    return rows


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--questions", type=Path, default=DEFAULT_QUESTIONS)
    ap.add_argument("--out", type=Path, default=DEFAULT_OUT)
    ap.add_argument("--db", type=Path, default=None, help="research DB path (default: fresh temp DB)")
    ap.add_argument("--limit", type=int, default=None)
    ap.add_argument("--offline", action="store_true",
                    help="no EDGAR at all: fixture data, every check unverifiable (plumbing smoke test)")
    ap.add_argument("--fail-on-mismatch", action="store_true", help="exit 1 if any entry is a mismatch")
    args = ap.parse_args(argv)

    from shared.config import settings

    # Deterministic: no LLM rewrite, no live price top-up; live XBRL unless --offline.
    settings.RESEARCH_LLM_SYNTHESIS = False
    settings.RESEARCH_LIVE_PRICES = False
    settings.RESEARCH_LIVE_EDGAR = not args.offline

    from backend.services.claim_verify import CompanyFacts, VerifyUnavailable, edgar_user_agent
    from backend.services.research_seed import seed_research_db
    from backend.services.research_store import ResearchStore

    spec = json.loads(args.questions.read_text())
    questions = spec["questions"][: args.limit] if args.limit else spec["questions"]
    tmp = None
    if args.db is None:
        tmp = tempfile.TemporaryDirectory(prefix="ayvid-citation-eval-")
        args.db = Path(tmp.name) / "research.db"
    store = ResearchStore(args.db)
    seed_research_db(store, force=True)

    def offline(cik: str) -> dict[str, Any]:
        raise VerifyUnavailable("offline run: EDGAR not contacted")

    facts = CompanyFacts(fetch=offline) if args.offline else CompanyFacts()
    print(f"citation eval: {len(questions)} questions, mode={'offline' if args.offline else 'live-edgar'}",
          file=sys.stderr)
    rows = asyncio.run(_run_all(questions, store, facts))
    ok = [r for r in rows if "error" not in r]
    report = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "git_sha": _git_sha(),
        "mode": "offline" if args.offline else "live-edgar",
        "llm": "deterministic (RESEARCH_LLM_SYNTHESIS=False)",
        "edgar_user_agent": edgar_user_agent(),
        "questions_file": str(args.questions.relative_to(REPO_ROOT)) if args.questions.is_relative_to(REPO_ROOT)
        else str(args.questions),
        "questions_sha256": hashlib.sha256(args.questions.read_bytes()).hexdigest(),
        "definitions": {
            "verified_pct / mismatch_pct / unverifiable_pct": "share of RPT + CALC sentences (the kinds the "
            "verifier re-checks); MGMT / INTERP / HYP are not_checked",
            "unsupported_sentences_pct": "share of all answer sentences (incl. headline / uncertainty framing) "
            "with no resolvable evidence",
            "unsupported_claims_pct": "same, over claim sentences only",
            "unverifiable": "fixture-sourced or market-data evidence, EDGAR unreachable, or missing provenance",
        },
        "summary": aggregate(ok),
        "errors": [r for r in rows if "error" in r],
        "per_question": [{k: v for k, v in r.items() if k not in ("ledger", "verification")}
                         | {"ledger_summary": r["ledger"]["summary"],
                            "verification_summary": r["verification"]["summary"]} for r in ok],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, indent=2, ensure_ascii=False, default=str) + "\n")
    s = report["summary"]
    print(f"claims={s['claims_total']} checked={s['checked_rpt_calc']} verified={s['verified_pct']}% "
          f"mismatch={s['mismatch_pct']}% unverifiable={s['unverifiable_pct']}% "
          f"unsupported_sentences={s['unsupported_sentences_pct']}% errors={len(report['errors'])} → {args.out}",
          file=sys.stderr)
    if tmp is not None:
        tmp.cleanup()
    if args.fail_on_mismatch and s["mismatch"]:
        return 1
    return 0 if ok else 2


if __name__ == "__main__":
    raise SystemExit(main())
