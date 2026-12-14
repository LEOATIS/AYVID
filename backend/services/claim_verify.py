"""Independent re-check of a claim ledger against SEC EDGAR.

For every ``RPT`` and ``CALC`` entry:

* each XBRL fact is re-fetched from ``companyfacts`` (one request per CIK, cached)
  and located by concept, unit, accession number and period; the filer's value must
  equal the ledger's raw value exactly, and the stored (scaled) value × its scale must
  equal it exactly, both as ``Decimal``. Form and filed date must agree too;
* each calculation is recomputed here from its input values — with this module's
  own Decimal arithmetic, not ``research_calc`` — and must equal the stated result;
  derived inputs (e.g. free cash flow inside an FCF margin) are recomputed recursively;
* every unit-bearing number written in the sentence (``$130.5B``, ``74.9%``) must
  round to one of the evidence values at the precision shown.

Per entry: ``verified`` / ``mismatch`` / ``unverifiable`` (with reasons).
Fixture-sourced and market-data evidence is always ``unverifiable``: it has no
filing to check against. ``MGMT`` / ``INTERP`` / ``HYP`` entries are ``not_checked``.

Stdlib only (urllib), so the verifier does not share an HTTP stack with the
pipeline it audits.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from collections.abc import Callable
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from typing import Any

from backend.services.claim_ledger import SCALE_FACTOR, VERIFIABLE_KINDS, strip_citations

COMPANYFACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK{cik}.json"
DEFAULT_SEC_EDGAR_EMAIL = "research@ayvid.ai"  # mirrors shared.config.Settings.SEC_EDGAR_EMAIL
HTTP_TIMEOUT_SEC = 30.0
TWO_DP = Decimal("0.01")
YOY_TOLERANCE_DAYS = 20  # 52/53-week fiscal years
PCT = Decimal(100)

VERIFIED, MISMATCH, UNVERIFIABLE, NOT_CHECKED = "verified", "mismatch", "unverifiable", "not_checked"
_RANK = {VERIFIED: 0, UNVERIFIABLE: 1, MISMATCH: 2}

CURRENCY_PREFIX = {"US$": "USD", "$": "USD", "NT$": "TWD", "€": "EUR", "₹": "INR"}
SUFFIX_MULT = {
    "B": Decimal(10) ** 9, "bn": Decimal(10) ** 9, "billion": Decimal(10) ** 9,
    "M": Decimal(10) ** 6, "million": Decimal(10) ** 6, "K": Decimal(10) ** 3,
}
NUMBER = re.compile(
    r"(?<![\w.])(?P<sign>[-−–])?(?P<cur>US\$|NT\$|\$|€|₹)?"
    r"(?P<num>\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
    r"(?:(?P<pct>%)|\s?(?P<suf>billion|million|bn|B|M|K)\b)?"
)


class VerifyUnavailable(RuntimeError):
    """EDGAR could not be reached; the entry is unverifiable, not wrong."""


# ── EDGAR access ──────────────────────────────────────────────────────
def edgar_user_agent() -> str:
    try:
        from shared.config import settings

        email = settings.SEC_EDGAR_EMAIL
    except Exception:  # verifier must run without the app's settings stack
        email = DEFAULT_SEC_EDGAR_EMAIL
    return f"AYVID citation-verify {email}"


def fetch_companyfacts(cik: str, *, retries: int = 3) -> dict[str, Any]:
    """``companyfacts`` with floats parsed as ``Decimal`` so no value is ever rounded."""
    url = COMPANYFACTS_URL.format(cik=str(cik).zfill(10))
    req = urllib.request.Request(url, headers={"User-Agent": edgar_user_agent(), "Accept": "application/json"})
    last: Exception | None = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT_SEC) as resp:
                return json.loads(resp.read().decode("utf-8"), parse_float=Decimal)
        except urllib.error.HTTPError as exc:
            last = exc
            if exc.code not in (429, 500, 502, 503, 504):
                break
        except (urllib.error.URLError, TimeoutError, ValueError) as exc:
            last = exc
        time.sleep(1.5 * (attempt + 1))
    raise VerifyUnavailable(f"companyfacts CIK{cik}: {type(last).__name__}: {last}")


class CompanyFacts:
    """Per-CIK cache around a fetch function (injectable for hermetic tests)."""

    def __init__(self, fetch: Callable[[str], dict[str, Any]] = fetch_companyfacts) -> None:
        self._fetch = fetch
        self._cache: dict[str, dict[str, Any] | VerifyUnavailable] = {}

    def get(self, cik: str) -> dict[str, Any]:
        key = str(int(cik))
        if key not in self._cache:
            try:
                self._cache[key] = self._fetch(key)
            except VerifyUnavailable as exc:
                self._cache[key] = exc
            except Exception as exc:  # any transport/parse failure → unverifiable, never "verified"
                self._cache[key] = VerifyUnavailable(f"{type(exc).__name__}: {exc}")
        hit = self._cache[key]
        if isinstance(hit, VerifyUnavailable):
            raise hit
        return hit


# ── helpers ───────────────────────────────────────────────────────────
def _dec(value: Any) -> Decimal | None:
    if value is None:
        return None
    try:
        return Decimal(str(value))
    except (InvalidOperation, ValueError):
        return None


def _check(name: str, status: str, reason: str | None = None, **detail: Any) -> dict[str, Any]:
    return {"check": name, "status": status, "reason": reason, **detail}


def _worst(checks: list[dict[str, Any]]) -> str:
    graded = [c["status"] for c in checks if c["status"] in _RANK]
    if not graded:
        return UNVERIFIABLE
    return max(graded, key=lambda s: _RANK[s])


# ── facts ─────────────────────────────────────────────────────────────
def verify_fact(fact: dict[str, Any], facts: CompanyFacts, depth: int = 0) -> list[dict[str, Any]]:
    oid = fact.get("observation_id")
    origin = fact.get("source")
    if fact.get("derived_from"):
        return verify_calc(fact["derived_from"], facts, depth + 1)
    if origin == "fixture":
        return [_check("xbrl_fact", UNVERIFIABLE, "fixture-sourced fact (no accession); cannot count as verified",
                       observation_id=oid)]
    if origin == "market_data":
        return [_check("xbrl_fact", UNVERIFIABLE, "market-data value, not an SEC filing fact", observation_id=oid)]
    period = fact.get("period") or {}
    missing = [k for k, v in (("concept", fact.get("concept")), ("accession", fact.get("accession")),
                              ("cik", fact.get("cik")), ("unit", fact.get("unit")),
                              ("period end", period.get("end"))) if not v]
    if missing:
        return [_check("xbrl_fact", UNVERIFIABLE, "evidence lacks " + ", ".join(missing), observation_id=oid)]
    try:
        payload = facts.get(fact["cik"])
    except VerifyUnavailable as exc:
        return [_check("xbrl_fact", UNVERIFIABLE, f"EDGAR unavailable: {exc}"[:240], observation_id=oid)]

    taxonomy, _, tag = fact["concept"].partition(":")
    node = ((payload.get("facts") or {}).get(taxonomy) or {}).get(tag)
    if not node:
        return [_check("xbrl_fact", MISMATCH, f"concept {fact['concept']} not reported by CIK {fact['cik']}",
                       observation_id=oid)]
    unit_facts = (node.get("units") or {}).get(fact["unit"])
    if unit_facts is None:
        return [_check("xbrl_fact", MISMATCH, f"{fact['concept']} has no facts in unit {fact['unit']}",
                       observation_id=oid)]
    hits = [f for f in unit_facts
            if f.get("accn") == fact["accession"] and f.get("end") == period["end"]
            and (not period.get("start") or f.get("start") == period["start"])]
    if not hits:
        return [_check("xbrl_fact", MISMATCH,
                       f"no {fact['concept']} fact for accession {fact['accession']} period ending {period['end']}",
                       observation_id=oid)]
    edgar_values = sorted({_dec(h.get("val")) for h in hits if _dec(h.get("val")) is not None})
    found = {"values": [str(v) for v in edgar_values], "forms": sorted({str(h.get("form")) for h in hits}),
             "filed": sorted({str(h.get("filed")) for h in hits})}
    problems: list[str] = []
    raw = _dec(fact.get("raw_value"))
    if raw is not None and raw not in edgar_values:
        problems.append(f"raw value {raw} ≠ EDGAR {', '.join(found['values'])}")
    stored, factor = _dec(fact.get("value")), SCALE_FACTOR.get(str(fact.get("scale")))
    if stored is None or factor is None:
        problems.append(f"stored value {fact.get('value')!r} / scale {fact.get('scale')!r} not comparable")
    elif stored * factor not in edgar_values:
        problems.append(f"stored {stored} × {factor} = {stored * factor} ≠ EDGAR {', '.join(found['values'])}")
    if fact.get("form") and fact["form"] not in found["forms"]:
        problems.append(f"form {fact['form']} ≠ EDGAR {', '.join(found['forms'])}")
    if fact.get("filed") and str(fact["filed"])[:10] not in found["filed"]:
        problems.append(f"filed {fact['filed']} ≠ EDGAR {', '.join(found['filed'])}")
    if problems:
        return [_check("xbrl_fact", MISMATCH, "; ".join(problems), observation_id=oid, found=found)]
    return [_check("xbrl_fact", VERIFIED, None, observation_id=oid, found=found)]


# ── calculations ──────────────────────────────────────────────────────
def recompute(operation: str, inputs: list[dict[str, Any]]) -> Decimal:
    """Independent re-implementation of ``research_calc`` ratio / growth / difference."""
    values = [_dec(i.get("value")) for i in inputs]
    if len(values) != 2 or any(v is None for v in values):
        raise ValueError(f"{operation} needs two numeric inputs, got {[i.get('value') for i in inputs]}")
    a, b = values  # type: ignore[misc]
    if operation == "ratio_pct":
        if b == 0:
            raise ValueError("denominator is zero")
        return (a / b * PCT).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    if operation == "growth_pct":
        if b == 0:
            raise ValueError("prior-period value is zero")
        return ((a - b) / b * PCT).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    if operation == "difference":
        return (a - b).quantize(TWO_DP, rounding=ROUND_HALF_UP)
    raise ValueError(f"unknown operation {operation!r}")


def _comparability(operation: str, inputs: list[dict[str, Any]]) -> str | None:
    if len(inputs) != 2:
        return None
    a, b = inputs
    if a.get("currency") != b.get("currency"):
        return f"currency mismatch {a.get('currency')} vs {b.get('currency')}"
    if a.get("scale") != b.get("scale"):
        return f"scale mismatch {a.get('scale')} vs {b.get('scale')}"
    pa, pb = (a.get("period") or {}).get("fiscal_period"), (b.get("period") or {}).get("fiscal_period")
    if operation in ("ratio_pct", "difference") and pa != pb:
        return f"fiscal period mismatch {pa} vs {pb}"
    if operation == "growth_pct":
        if a.get("metric_code") != b.get("metric_code"):
            return "growth across different metrics"
        return _yoy_problem(a.get("period") or {}, b.get("period") or {})
    return None


def _period_kind(label: str | None) -> str:
    p = (label or "").upper()
    return "Q" if p.startswith("Q") else ("FY" if p.startswith("FY") else "")


def _label_year(label: str | None) -> int | None:
    m = re.search(r"(\d{4})", label or "")
    return int(m.group(1)) if m else None


def _yoy_problem(cur: dict[str, Any], prior: dict[str, Any]) -> str | None:
    """Growth inputs must be the same kind of period, the prior one ending one
    year (± YOY_TOLERANCE_DAYS) before the current one."""
    pa, pb = cur.get("fiscal_period"), prior.get("fiscal_period")
    if _period_kind(pa) != _period_kind(pb):
        return f"growth across period types {pa} vs {pb}"
    ea, eb = cur.get("end"), prior.get("end")
    if ea and eb:
        try:
            gap = (dt.date.fromisoformat(str(ea)[:10]) - dt.date.fromisoformat(str(eb)[:10])).days
        except ValueError:
            return f"unparseable period end {ea} / {eb}"
        if abs(gap - 365) > YOY_TOLERANCE_DAYS:
            return f"prior period {pb} (ends {eb}) is not one year before {pa} (ends {ea})"
        return None
    # No period ends recorded: fall back to the labels (FY2024 → FY2025, Q2-FY2025 → Q2-FY2026).
    ya, yb = _label_year(pa), _label_year(pb)
    same_quarter = (pa or "").split("-")[0] == (pb or "").split("-")[0] if _period_kind(pa) == "Q" else True
    if ya is not None and yb is not None and (ya - yb != 1 or not same_quarter):
        return f"prior period {pb} is not one year before {pa}"
    return None


def verify_calc(calc: dict[str, Any], facts: CompanyFacts, depth: int = 0) -> list[dict[str, Any]]:
    oid = calc.get("observation_id")
    op = calc.get("operation")
    if op == "market_series":
        return [_check("recompute", UNVERIFIABLE, "market-data calculation over price bars; not an XBRL computation",
                       observation_id=oid)]
    if depth > 3:
        return [_check("recompute", UNVERIFIABLE, "calculation nesting too deep", observation_id=oid)]
    inputs = calc.get("inputs") or []
    checks: list[dict[str, Any]] = []
    stated = _dec(calc.get("result"))
    problem = _comparability(op or "", inputs)
    if problem:
        checks.append(_check("recompute", MISMATCH, problem, observation_id=oid))
    else:
        try:
            value = recompute(op or "", inputs)
        except ValueError as exc:
            checks.append(_check("recompute", UNVERIFIABLE, str(exc), observation_id=oid))
        else:
            if stated is None or value != stated:
                checks.append(_check("recompute", MISMATCH, f"recomputed {value} ≠ stated {calc.get('result')}",
                                     observation_id=oid, recomputed=str(value)))
            else:
                checks.append(_check("recompute", VERIFIED, None, observation_id=oid, recomputed=str(value)))
    for item in inputs:
        checks.extend(verify_fact(item, facts, depth))
    return checks


# ── numbers in the sentence ───────────────────────────────────────────
def _evidence_values(evidence: dict[str, Any]) -> list[tuple[str, Decimal, str | None]]:
    """(dimension, value in base unit, currency) for every value the sentence may state."""
    out: list[tuple[str, Decimal, str | None]] = []

    def add(value: Any, scale: str | None, currency: str | None) -> None:
        v = _dec(value)
        if v is None:
            return
        if scale == "PERCENT":
            out.append(("percent", v, None))
        elif scale in ("MILLIONS", "UNITS") and currency:
            out.append(("money", v * SCALE_FACTOR[scale], currency))
        else:
            out.append(("plain", v, None))

    def walk_fact(f: dict[str, Any]) -> None:
        add(f.get("value"), f.get("scale"), f.get("currency"))
        if f.get("derived_from"):
            walk_calc(f["derived_from"])

    def walk_calc(c: dict[str, Any]) -> None:
        add(c.get("result"), c.get("scale"), c.get("currency"))
        for f in c.get("inputs") or []:
            walk_fact(f)

    for f in evidence.get("facts", []):
        walk_fact(f)
    for c in evidence.get("calculations", []):
        walk_calc(c)
    return out


def sentence_numbers(sentence: str) -> list[dict[str, Any]]:
    """Unit-bearing numbers in a sentence (bare integers such as years or day counts are skipped)."""
    text = strip_citations(sentence)
    out = []
    for m in NUMBER.finditer(text):
        if not (m.group("cur") or m.group("pct") or m.group("suf")):
            continue
        digits = m.group("num").replace(",", "")
        places = len(digits.split(".")[1]) if "." in digits else 0
        value = Decimal(digits) * (-1 if m.group("sign") else 1)
        out.append({
            "text": m.group(0).strip(), "value": value, "places": places,
            "dimension": "percent" if m.group("pct") else "money",
            "multiplier": SUFFIX_MULT.get(m.group("suf") or "", Decimal(1)),
            "currency": CURRENCY_PREFIX.get(m.group("cur") or ""),
        })
    return out


def _shown_matches(token: dict[str, Any], dimension: str, value: Decimal, currency: str | None) -> bool:
    if dimension != token["dimension"]:
        return False
    if token["currency"] and currency and token["currency"] != currency:
        return False
    half_step = Decimal(5) * Decimal(10) ** -(token["places"] + 1)
    return abs(value / token["multiplier"] - token["value"]) <= half_step


def check_sentence_numbers(sentence: str, evidence: dict[str, Any]) -> list[dict[str, Any]]:
    tokens = sentence_numbers(sentence)
    if not tokens:
        return []
    values = _evidence_values(evidence)
    checks = []
    for tok in tokens:
        ok = any(_shown_matches(tok, dim, v, ccy) for dim, v, ccy in values)
        checks.append(_check(
            "sentence_number", VERIFIED if ok else MISMATCH,
            None if ok else f"'{tok['text']}' in the sentence matches no evidence value at the precision shown",
            text=tok["text"],
        ))
    return checks


# ── entries / ledgers ────────────────────────────────────────────────
def verify_entry(entry: dict[str, Any], facts: CompanyFacts) -> dict[str, Any]:
    base = {"ordinal": entry.get("ordinal"), "content_hash": entry.get("content_hash"), "kind": entry["kind"],
            "section": entry.get("section"), "sentence": entry["sentence"]}
    if entry["kind"] not in VERIFIABLE_KINDS:
        return {**base, "status": NOT_CHECKED, "reasons": [f"{entry['kind']} is not numerically verifiable"],
                "checks": []}
    if entry.get("support") != "supported":
        reason = f"unsupported: {entry.get('unsupported_reason') or 'no evidence'}"
        return {**base, "status": UNVERIFIABLE, "reasons": [reason], "checks": []}
    ev = entry["evidence"]
    checks: list[dict[str, Any]] = []
    for fact in ev.get("facts", []):
        checks.extend(verify_fact(fact, facts))
    for calc in ev.get("calculations", []):
        checks.extend(verify_calc(calc, facts))
    checks.extend(check_sentence_numbers(entry["sentence"], ev))
    status = _worst(checks)
    reasons = list(dict.fromkeys(c["reason"] for c in checks if c["status"] == status and c["reason"]))
    return {**base, "status": status, "reasons": reasons, "checks": checks}


def verify_ledger(ledger: dict[str, Any], facts: CompanyFacts | None = None) -> dict[str, Any]:
    facts = facts or CompanyFacts()
    results = [verify_entry(e, facts) for e in ledger.get("entries", [])]
    return {"run_id": ledger.get("run_id"), "ledger_hash": ledger.get("ledger_hash"),
            "entries": results, "summary": summarise_results(results)}


def summarise_results(results: list[dict[str, Any]]) -> dict[str, Any]:
    checked = [r for r in results if r["status"] != NOT_CHECKED]
    counts = Counter(r["status"] for r in checked)
    n = len(checked)

    def pct(k: str) -> float:
        return round(100 * counts.get(k, 0) / n, 2) if n else 0.0

    return {"checked": n, "verified": counts.get(VERIFIED, 0), "mismatch": counts.get(MISMATCH, 0),
            "unverifiable": counts.get(UNVERIFIABLE, 0), "not_checked": len(results) - n,
            "verified_pct": pct(VERIFIED), "mismatch_pct": pct(MISMATCH), "unverifiable_pct": pct(UNVERIFIABLE)}
