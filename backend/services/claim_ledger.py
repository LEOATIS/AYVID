"""Claim ledger: every sentence of a research answer mapped to its filing and computation.

The ledger is built from a *finished* research artifact (``ResearchOrchestrator.run``
output) plus the research store, and is persisted next to the run. One entry per
sentence of the answer:

* ``RPT``    — the XBRL fact(s) the sentence reports: concept, value, unit, period,
               form, accession number, filing URL, filed date.
* ``CALC``   — the formula, every input fact (same fields) and the stated result.
* ``MGMT``   — the filing excerpt the sentence quotes and the document it came from.
* ``INTERP`` / ``HYP`` — the facts and sources the sentence rests on (or none, flagged).

Nothing is silently passed: a sentence with no resolvable evidence is marked
``support = "unsupported"`` with a reason. Facts that come from the curated
fixture set (``provider = FIXTURE_FILING``, accession ``None``) carry
``source = "fixture"`` and can never be counted as verified — see
``claim_verify`` for the independent re-check against SEC EDGAR.

This module is stdlib-only on purpose: building or reading a ledger never needs
NumPy, httpx or an LLM.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections import Counter
from decimal import Decimal
from typing import Any

from backend.services.research_store import ResearchStore, utcnow

LEDGER_VERSION = 1

KIND_BY_EPISTEMIC: dict[str, str] = {
    "REPORTED": "RPT",
    "CALCULATED": "CALC",
    "MANAGEMENT": "MGMT",
    "INTERPRETATION": "INTERP",
    "HYPOTHESIS": "HYP",
}
KINDS: tuple[str, ...] = ("RPT", "CALC", "MGMT", "INTERP", "HYP")
VERIFIABLE_KINDS: frozenset[str] = frozenset({"RPT", "CALC"})

# Multiplier from a stored observation value to the unit EDGAR reports in.
SCALE_FACTOR: dict[str, Decimal] = {
    "MILLIONS": Decimal(1_000_000),
    "UNITS": Decimal(1),
    "PERCENT": Decimal(1),
    "RATIO": Decimal(1),
}
MARKET_PROVIDERS: frozenset[str] = frozenset({"LOCAL_OHLCV", "YAHOO_FINANCE_DAILY"})
MARKET_CALC_CODES: frozenset[str] = frozenset({
    "RETURN_90D_PCT", "REALIZED_VOL_ANN", "MAX_DRAWDOWN_PCT", "HURST_EXPONENT",
})
MAX_CALC_DEPTH = 3

CITE_MARK = re.compile(r"\s*\[(?:S|CALC)-?\d+\]")
_SENTENCE_SPLIT = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\[(])")
_MGMT_PREFIX = re.compile(r"^(?:Management disclosure \([^)]*\)|Filing discloses a concentration risk):\s*")
_CIK_IN_URL = re.compile(r"/edgar/data/(\d+)/")

LEDGER_DDL = """
CREATE TABLE IF NOT EXISTS claim_ledgers (
    session_id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, ledger_version INTEGER NOT NULL,
    ledger_hash TEXT NOT NULL, entry_count INTEGER NOT NULL, unsupported_count INTEGER NOT NULL,
    payload TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS ix_claim_ledgers_ws ON claim_ledgers(workspace_id, created_at);
"""


# ── hashing ───────────────────────────────────────────────────────────
def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


def strip_citations(text: str) -> str:
    return CITE_MARK.sub("", text).strip()


def entry_hash(entry: dict[str, Any]) -> str:
    """SHA-256 over what the entry *says* and *rests on*.

    Run-specific identifiers (claim ids, S#/CALC-# labels, ordinals, retrieval
    timestamps) are excluded, so the same sentence backed by the same facts hashes
    identically across runs; any change to the wording, kind or evidence changes it.
    """
    body = {
        "sentence": strip_citations(entry["sentence"]),
        "kind": entry["kind"],
        "section": entry["section"],
        "evidence": entry["evidence"],
    }
    return hashlib.sha256(canonical_json(body).encode()).hexdigest()


def ledger_hash(entries: list[dict[str, Any]]) -> str:
    return hashlib.sha256("\n".join(e["content_hash"] for e in entries).encode()).hexdigest()


# ── evidence lookups ──────────────────────────────────────────────────
class _Lookup:
    """Resolve observations / sources / CIKs from the store, falling back to the artifact."""

    def __init__(self, artifact: dict[str, Any], store: ResearchStore | None) -> None:
        self.store = store
        self.citations: dict[str, dict[str, Any]] = artifact.get("citations") or {}
        self.calcs: dict[str, dict[str, Any]] = artifact.get("calculations") or {}
        self.by_source_id = {c["source_id"]: c for c in self.citations.values() if c.get("source_id")}
        self._obs: dict[str, dict[str, Any] | None] = {}
        self._cik: dict[str, str | None] = {}

    def observation(self, observation_id: str | None) -> dict[str, Any] | None:
        if not observation_id or self.store is None:
            return None
        if observation_id not in self._obs:
            row = self.store.one(
                "SELECT * FROM financial_observations WHERE observation_id = ?", (observation_id,)
            )
            if row is not None and isinstance(row.get("inputs"), str):
                try:
                    row["inputs"] = json.loads(row["inputs"])
                except ValueError:
                    pass
            self._obs[observation_id] = row
        return self._obs[observation_id]

    def source(self, source_id: str | None) -> dict[str, Any] | None:
        if not source_id:
            return None
        if source_id in self.by_source_id:
            return self.by_source_id[source_id]
        return self.store.get_source(source_id) if self.store is not None else None

    def cik(self, instrument_id: str | None, filing_url: str | None) -> str | None:
        if filing_url:
            m = _CIK_IN_URL.search(filing_url)
            if m:
                return m.group(1)
        if not instrument_id or self.store is None:
            return None
        if instrument_id not in self._cik:
            row = self.store.one("SELECT cik FROM instruments WHERE instrument_id = ?", (instrument_id,))
            self._cik[instrument_id] = row["cik"] if row and row.get("cik") else None
        return self._cik[instrument_id]


def _origin(provider: str | None, source: dict[str, Any] | None, inputs: Any) -> str:
    if provider == "FIXTURE_FILING" or (source is not None and bool(source.get("is_fixture"))):
        return "fixture"
    if provider in MARKET_PROVIDERS:
        return "market_data"
    if provider == "SEC_EDGAR" and isinstance(inputs, dict) and inputs.get("xbrl_tag"):
        return "xbrl"
    if source is not None and str(source.get("source_id", "")).startswith("SRC-XBRL-"):
        return "xbrl"
    return "unknown"


def _source_view(src: dict[str, Any] | None, source_id: str | None = None) -> dict[str, Any]:
    """Stable, hashable subset of a source document (no retrieval timestamps)."""
    if src is None:
        return {"source_id": source_id, "resolved": False}
    fixture = bool(src.get("is_fixture"))
    return {
        "source_id": src.get("source_id"),
        "provider": src.get("provider"),
        "title": src.get("title"),
        "doc_type": src.get("doc_type"),
        "accession": None if fixture else src.get("accession_no"),
        "filing_url": src.get("canonical_url"),
        "filed": src.get("published_at"),
        "content_hash": src.get("content_hash"),
        "source": "fixture" if fixture else ("market_data" if src.get("provider") in MARKET_PROVIDERS
                                              else "filing"),
    }


def _calc_operation(metric_code: str | None, formula: str | None) -> str:
    formula = formula or ""
    if metric_code in MARKET_CALC_CODES or any(w in formula for w in ("close", "bars", "log returns")):
        return "market_series"
    if metric_code == "REVENUE_GROWTH_PCT" or (formula.startswith("(") and "÷" in formula):
        return "growth_pct"
    if "÷" in formula:
        return "ratio_pct"
    if "−" in formula or " - " in formula:
        return "difference"
    return "unknown"


def fact_from_observation(obs: dict[str, Any], lookup: _Lookup, depth: int = 0) -> dict[str, Any]:
    """One evidence fact. A DERIVED observation also carries the calculation it came from."""
    inputs = obs.get("inputs") if isinstance(obs.get("inputs"), dict) else {}
    src = lookup.source(obs.get("source_id"))
    origin = _origin(obs.get("provider"), src, inputs)
    if obs.get("status") == "DERIVED" and origin == "xbrl":
        origin = "derived"
    fixture = origin == "fixture"
    filing_url = src.get("canonical_url") if src else None
    fact: dict[str, Any] = {
        "observation_id": obs.get("observation_id"),
        "instrument_id": obs.get("instrument_id"),
        "metric_code": obs.get("metric_code"),
        "metric_label": obs.get("metric_label"),
        "concept": inputs.get("xbrl_tag"),
        "value": str(obs.get("value")),
        "scale": obs.get("scale"),
        "unit": inputs.get("unit") or obs.get("currency"),
        "currency": obs.get("currency"),
        "raw_value": str(inputs["raw_value"]) if inputs.get("raw_value") is not None else None,
        "period": {"fiscal_period": obs.get("fiscal_period"), "start": obs.get("period_start"),
                   "end": obs.get("period_end")},
        "form": inputs.get("form") or (src.get("doc_type") if src else None),
        "fy": inputs.get("fy"),
        "fp": inputs.get("fp"),
        # Fixture facts never carry an accession number, even if one was typed somewhere.
        "accession": None if fixture else (inputs.get("accession") or (src.get("accession_no") if src else None)),
        "filing_url": filing_url,
        "filed": obs.get("published_at") or (src.get("published_at") if src else None),
        "cik": None if fixture else lookup.cik(obs.get("instrument_id"), filing_url),
        "source_id": obs.get("source_id"),
        "provider": obs.get("provider"),
        "status": obs.get("status"),
        "source": origin,
    }
    if obs.get("status") == "DERIVED":
        fact["derived_from"] = calc_from_observation(obs, lookup, depth + 1)
    return fact


def _fact_from_calc_input(item: dict[str, Any], lookup: _Lookup, depth: int) -> dict[str, Any]:
    obs = lookup.observation(item.get("observation_id"))
    if obs is not None:
        return fact_from_observation(obs, lookup, depth)
    # No store row (older artifact, or the observation was superseded): keep what the
    # calculation recorded and say the provenance could not be re-resolved.
    src = lookup.source(item.get("source_id"))
    origin = _origin(None, src, None)
    return {
        "observation_id": item.get("observation_id"),
        "metric_code": item.get("metric_code"),
        "metric_label": item.get("name"),
        "concept": None,
        "value": str(item.get("value")),
        "scale": item.get("scale"),
        "unit": item.get("currency"),
        "currency": item.get("currency"),
        "raw_value": None,
        "period": {"fiscal_period": item.get("fiscal_period"), "start": None, "end": None},
        "form": src.get("doc_type") if src else None,
        "accession": None if origin == "fixture" else (src.get("accession_no") if src else None),
        "filing_url": src.get("canonical_url") if src else None,
        "filed": item.get("as_of"),
        "cik": None,
        "source_id": item.get("source_id"),
        "source": origin,
        "unresolved": True,
    }


def calc_from_observation(obs: dict[str, Any], lookup: _Lookup, depth: int = 0) -> dict[str, Any]:
    raw_inputs = obs.get("inputs")
    operation = _calc_operation(obs.get("metric_code"), obs.get("formula"))
    calc: dict[str, Any] = {
        "observation_id": obs.get("observation_id"),
        "metric_code": obs.get("metric_code"),
        "formula": obs.get("formula"),
        "operation": operation,
        "result": str(obs.get("value")),
        "scale": obs.get("scale"),
        "currency": obs.get("currency"),
        "period": {"fiscal_period": obs.get("fiscal_period"), "start": obs.get("period_start"),
                   "end": obs.get("period_end")},
        "inputs": [],
    }
    if operation == "market_series" or isinstance(raw_inputs, dict):
        calc["series"] = raw_inputs if isinstance(raw_inputs, dict) else None
        calc["source"] = "market_data"
        return calc
    if depth > MAX_CALC_DEPTH:
        calc["truncated"] = True
        return calc
    if isinstance(raw_inputs, str):
        try:
            raw_inputs = json.loads(raw_inputs)
        except ValueError:
            raw_inputs = []
    calc["inputs"] = [_fact_from_calc_input(i, lookup, depth) for i in raw_inputs or [] if isinstance(i, dict)]
    origins = {f["source"] for f in calc["inputs"]}
    calc["source"] = "fixture" if "fixture" in origins else ("xbrl" if origins <= {"xbrl", "derived"} and origins
                                                             else "unknown")
    return calc


def _calc_from_artifact(entry: dict[str, Any], lookup: _Lookup) -> dict[str, Any]:
    """CALC-# entry from the artifact itself (store row unavailable)."""
    obs = {
        "observation_id": entry.get("observation_id"), "metric_code": None,
        "formula": entry.get("formula"), "value": entry.get("result"), "inputs": entry.get("inputs"),
        "scale": "PERCENT" if entry.get("unit") == "%" else str(entry.get("unit", "")).upper(),
        "currency": None, "fiscal_period": None, "period_start": None, "period_end": None,
    }
    calc = calc_from_observation(obs, lookup)
    calc["unresolved"] = True
    return calc


# ── sentence → evidence ───────────────────────────────────────────────
def _split_sentences(text: str | None) -> list[str]:
    if not text:
        return []
    return [s.strip() for s in _SENTENCE_SPLIT.split(text.strip()) if s.strip()]


def _infer_observation_ids(claim: dict[str, Any], artifact: dict[str, Any]) -> list[str]:
    """Older artifacts carry no ``observation_ids`` on claims: match the data-table row
    whose citation label is cited *and* whose displayed value appears in the sentence."""
    out: list[str] = []
    text = claim.get("text", "")
    calcs = artifact.get("calculations") or {}
    for ref in claim.get("refs") or []:
        if ref in calcs and calcs[ref].get("observation_id"):
            out.append(calcs[ref]["observation_id"])
            continue
        for row in artifact.get("data_table") or []:
            if ref in (row.get("ref"), row.get("source_label")) and row.get("display") and row["display"] in text:
                out.append(row["observation_id"])
    return list(dict.fromkeys(out))


def _evidence_for_claim(
    claim: dict[str, Any], kind: str, artifact: dict[str, Any], lookup: _Lookup
) -> tuple[dict[str, Any], list[str]]:
    refs = list(claim.get("refs") or [])
    flags: list[str] = []
    facts: list[dict[str, Any]] = []
    calculations: list[dict[str, Any]] = []
    excerpts: list[dict[str, Any]] = []
    sources: list[dict[str, Any]] = []

    unresolved = [r for r in refs if r not in lookup.citations and r not in lookup.calcs]
    if unresolved:
        flags.append("unresolved_refs:" + ",".join(unresolved))

    obs_ids = claim.get("observation_ids")
    if obs_ids is None:
        obs_ids = _infer_observation_ids(claim, artifact)
        if obs_ids:
            flags.append("observations_inferred")
    seen_obs: set[str] = set()
    for oid in obs_ids:
        obs = lookup.observation(oid)
        if obs is None:
            flags.append(f"observation_missing:{oid}")
            continue
        seen_obs.add(oid)
        if obs.get("status") == "DERIVED":
            calculations.append(calc_from_observation(obs, lookup))
        else:
            facts.append(fact_from_observation(obs, lookup))

    for ref in refs:
        if ref in lookup.calcs:
            calc_entry = lookup.calcs[ref]
            if calc_entry.get("observation_id") in seen_obs:
                continue
            obs = lookup.observation(calc_entry.get("observation_id"))
            calculations.append(calc_from_observation(obs, lookup) if obs is not None
                                else _calc_from_artifact(calc_entry, lookup))
        elif ref in lookup.citations:
            sources.append(_source_view(lookup.citations[ref]))

    if kind == "MGMT":
        quoted = _MGMT_PREFIX.sub("", strip_citations(claim.get("text", ""))).rstrip(".").strip()
        for ref in refs:
            src = lookup.citations.get(ref)
            if src is None:
                continue
            body = re.sub(r"\s+", " ", src.get("excerpt") or "")
            excerpts.append({
                "excerpt": quoted,
                "found_in_source_excerpt": bool(quoted) and re.sub(r"\s+", " ", quoted) in body,
                "source": _source_view(src),
            })

    if kind == "RPT" and calculations and not facts:
        flags.append("labelled_rpt_but_calculated")
    if kind == "CALC" and facts and not calculations:
        flags.append("labelled_calc_but_reported")
    evidence = {"facts": facts, "calculations": calculations, "excerpts": excerpts, "sources": sources}
    return evidence, flags


def _origins(evidence: dict[str, Any], *, numeric_only: bool = False) -> set[str]:
    """Where the evidence comes from; ``numeric_only`` looks at facts and calculations alone."""
    out: set[str] = set()

    def walk_fact(f: dict[str, Any]) -> None:
        out.add(f.get("source") or "unknown")
        if f.get("derived_from"):
            walk_calc(f["derived_from"])

    def walk_calc(c: dict[str, Any]) -> None:
        if c.get("operation") == "market_series":
            out.add("market_data")
        for f in c.get("inputs") or []:
            walk_fact(f)

    for f in evidence.get("facts", []):
        walk_fact(f)
    for c in evidence.get("calculations", []):
        walk_calc(c)
    if numeric_only:
        return out
    for x in evidence.get("excerpts", []):
        out.add(x["source"].get("source") or "unknown")
    for s in evidence.get("sources", []):
        out.add(s.get("source") or "unknown")
    return out


def _support(kind: str, role: str, refs: list[str], evidence: dict[str, Any], flags: list[str]) -> tuple[str, str | None]:
    if role == "framing":
        return "unsupported", "framing sentence: carries no citation"
    if not refs:
        return "unsupported", "no citation on the sentence"
    if any(f.startswith("unresolved_refs") for f in flags):
        return "unsupported", "cites a label that is not in the answer's citation set"
    facts, calcs = evidence["facts"], evidence["calculations"]
    if kind == "RPT" and not (facts or calcs):
        return "unsupported", "no reported fact resolved for the sentence"
    if kind == "CALC" and not calcs:
        return "unsupported", "no calculation resolved for the sentence"
    if kind == "MGMT" and not evidence["excerpts"]:
        return "unsupported", "no filing excerpt resolved for the sentence"
    if kind in ("INTERP", "HYP") and not (facts or calcs or evidence["sources"]):
        return "unsupported", "rests on no facts or sources"
    return "supported", None


def _make_entry(
    sentence: str, kind: str, section: str, role: str, refs: list[str],
    evidence: dict[str, Any], flags: list[str], claim_id: str | None,
) -> dict[str, Any]:
    if kind in ("INTERP", "HYP") and not evidence["facts"] and not evidence["calculations"]:
        flags = [*flags, "no_supporting_facts"]
    support, reason = _support(kind, role, refs, evidence, flags)
    origins = _origins(evidence)
    numeric = _origins(evidence, numeric_only=True)
    entry = {
        "sentence": sentence,
        "kind": kind,
        "section": section,
        "role": role,
        "claim_id": claim_id,
        "refs": refs,
        "evidence": evidence,
        "support": support,
        "unsupported_reason": reason,
        "evidence_origins": sorted(origins),
        "fixture_backed": "fixture" in origins,
        "verifiable": kind in VERIFIABLE_KINDS and support == "supported" and bool(numeric)
        and numeric <= {"xbrl", "derived"},
        "flags": flags,
    }
    entry["content_hash"] = entry_hash(entry)
    return entry


def build_ledger(artifact: dict[str, Any], store: ResearchStore | None = None) -> dict[str, Any]:
    """Ledger for one finished research artifact. ``store`` resolves full fact provenance
    (XBRL concept, accession, raw value); without it the artifact alone is used."""
    lookup = _Lookup(artifact, store)
    entries: list[dict[str, Any]] = []
    summary = artifact.get("summary") or {}

    for sentence in _split_sentences(summary.get("headline")):
        entries.append(_make_entry(sentence, "INTERP", "headline", "framing", [],
                                   {"facts": [], "calculations": [], "excerpts": [], "sources": []}, [], None))

    claims_by_ref: dict[str, list[str]] = {}
    for section, claims in (("summary", summary.get("claims") or []),
                            ("bull", artifact.get("bull") or []),
                            ("bear", artifact.get("bear") or [])):
        for claim in claims:
            kind = KIND_BY_EPISTEMIC.get(claim.get("epistemic", ""), "INTERP")
            evidence, flags = _evidence_for_claim(claim, kind, artifact, lookup)
            if claim.get("epistemic") not in KIND_BY_EPISTEMIC:
                flags.append(f"unknown_epistemic:{claim.get('epistemic')}")
            entries.append(_make_entry(claim.get("text", ""), kind, section, "claim",
                                       list(claim.get("refs") or []), evidence, flags, claim.get("claim_id")))
            for ref in claim.get("refs") or []:
                claims_by_ref.setdefault(ref, []).append(kind)

    # An accepted LLM rewrite re-words the claims; each of its sentences rests on the
    # evidence of the claims whose labels it carries.
    claim_entries = [e for e in entries if e["role"] == "claim"]
    for sentence in _split_sentences(summary.get("llm_rewrite")):
        refs = re.findall(r"\[((?:S|CALC)-?\d+)\]", sentence)
        backing = [e for e in claim_entries if set(e["refs"]) & set(refs)]
        kinds = {e["kind"] for e in backing}
        kind = kinds.pop() if len(kinds) == 1 else "INTERP"
        evidence = {"facts": [], "calculations": [], "excerpts": [], "sources": []}
        for e in backing:
            for key in evidence:
                for item in e["evidence"][key]:
                    if item not in evidence[key]:
                        evidence[key].append(item)
        flags = ["llm_rewrite"] + ([] if backing or not refs else ["unresolved_refs:" + ",".join(refs)])
        entries.append(_make_entry(sentence, kind, "synthesis", "claim", refs, evidence, flags, None))

    for item in artifact.get("uncertainty") or []:
        for sentence in _split_sentences(item.get("text")):
            entries.append(_make_entry(sentence, "INTERP", "uncertainty", "framing", [],
                                       {"facts": [], "calculations": [], "excerpts": [], "sources": []},
                                       [f"uncertainty:{item.get('kind')}"], None))

    for i, e in enumerate(entries, 1):
        e["ordinal"] = i
    return {
        "ledger_version": LEDGER_VERSION,
        "run_id": artifact.get("session_id"),
        "query": artifact.get("query"),
        "status": artifact.get("status"),
        "data_mode": artifact.get("data_mode"),
        "answer_created_at": artifact.get("created_at"),
        "entries": entries,
        "summary": summarise(entries),
        "ledger_hash": ledger_hash(entries),
    }


def summarise(entries: list[dict[str, Any]]) -> dict[str, Any]:
    by_kind = Counter(e["kind"] for e in entries)
    claims = [e for e in entries if e["role"] == "claim"]
    return {
        "sentences": len(entries),
        "claims": len(claims),
        "by_kind": {k: by_kind.get(k, 0) for k in KINDS},
        "unsupported_sentences": sum(e["support"] == "unsupported" for e in entries),
        "unsupported_claims": sum(e["support"] == "unsupported" for e in claims),
        "fixture_backed": sum(e["fixture_backed"] for e in entries),
        "verifiable": sum(e["verifiable"] for e in entries),
    }


# ── persistence ───────────────────────────────────────────────────────
def ensure_schema(store: ResearchStore) -> None:
    """Additive and idempotent: an existing research database gains one table, nothing else.
    Kept out of ``research_store.MIGRATIONS`` so it never collides with a numbered migration."""
    with store.connect() as conn:
        conn.executescript(LEDGER_DDL)


def save_ledger(store: ResearchStore, workspace_id: str, ledger: dict[str, Any]) -> None:
    ensure_schema(store)
    with store.connect() as conn:
        conn.execute(
            "INSERT OR REPLACE INTO claim_ledgers VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (ledger["run_id"], workspace_id, ledger["ledger_version"], ledger["ledger_hash"],
             len(ledger["entries"]), ledger["summary"]["unsupported_sentences"],
             canonical_json(ledger), utcnow()),
        )


def load_ledger(store: ResearchStore, run_id: str) -> dict[str, Any] | None:
    """Stored ledger with its ``workspace_id`` and ``recorded_at``; ``None`` if never recorded."""
    ensure_schema(store)
    row = store.one(
        "SELECT workspace_id, payload, created_at FROM claim_ledgers WHERE session_id = ?", (run_id,)
    )
    if row is None:
        return None
    payload = row["payload"]  # the store's row decoder already parses ``payload`` columns
    ledger = json.loads(payload) if isinstance(payload, str) else payload
    return {**ledger, "workspace_id": row["workspace_id"], "recorded_at": row["created_at"]}


def record_ledger(store: ResearchStore, workspace_id: str, artifact: dict[str, Any]) -> dict[str, Any]:
    """Build the ledger for a just-finished run and persist it alongside the run."""
    ledger = build_ledger(artifact, store)
    save_ledger(store, workspace_id, ledger)
    return ledger
