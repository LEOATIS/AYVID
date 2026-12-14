"""Claim ledger API — read-only view of how each sentence of a research answer is backed.

``GET /api/v1/research/runs/{run_id}/ledger`` (``run_id`` is the research session id).
Auth and workspace scoping are the research routes' own: the same API-key dependency,
the same ``X-Workspace-ID`` / ``X-User-ID`` actor, and ownership is enforced through
``ResearchStore.get_session`` (403 for another workspace's run, 404 for an unknown one).

Runs recorded before the ledger existed (or whose ledger failed to record) get one
built from the stored answer on read; ``recorded`` says which you are looking at.
"""

from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from backend.api.v1.endpoints.research_routes import _errors, get_actor, get_store
from backend.api.v1.endpoints.research_schemas import ERROR_RESPONSES
from backend.core.security import verify_api_key
from backend.services.claim_ledger import build_ledger, load_ledger
from backend.services.research_store import Actor, ForbiddenError, NotFoundError, ResearchStore

router = APIRouter(dependencies=[Depends(verify_api_key)], responses=ERROR_RESPONSES)


class _Out(BaseModel):
    model_config = ConfigDict(extra="allow")


class LedgerEvidenceOut(_Out):
    facts: list[dict[str, Any]] = Field(description="XBRL / fixture facts: concept, value, unit, period, form, "
                                                    "accession, filing_url, filed, source")
    calculations: list[dict[str, Any]] = Field(description="formula, operation, inputs (facts), result")
    excerpts: list[dict[str, Any]] = Field(description="MGMT: quoted filing excerpt and its source document")
    sources: list[dict[str, Any]] = Field(description="Cited source documents")


class LedgerEntryOut(_Out):
    ordinal: int
    sentence: str
    kind: Literal["RPT", "CALC", "MGMT", "INTERP", "HYP"]
    section: str = Field(description="headline | summary | bull | bear | synthesis | uncertainty")
    role: Literal["claim", "framing"]
    claim_id: str | None = None
    refs: list[str]
    evidence: LedgerEvidenceOut
    support: Literal["supported", "unsupported"]
    unsupported_reason: str | None = None
    evidence_origins: list[str] = Field(description="xbrl | derived | fixture | market_data | filing | unknown")
    fixture_backed: bool
    verifiable: bool = Field(description="RPT/CALC backed only by XBRL facts — eligible for EDGAR re-check")
    flags: list[str]
    content_hash: str = Field(description="SHA-256 of sentence (citation labels removed), kind, section, evidence")


class LedgerSummaryOut(_Out):
    sentences: int
    claims: int
    by_kind: dict[str, int]
    unsupported_sentences: int
    unsupported_claims: int
    fixture_backed: int
    verifiable: int


class LedgerOut(_Out):
    ledger_version: int
    run_id: str
    query: str | None = None
    status: str | None = None
    data_mode: str | None = None
    answer_created_at: str | None = None
    recorded: bool = Field(description="True: recorded with the run. False: rebuilt from the stored answer on read")
    recorded_at: str | None = None
    entries: list[LedgerEntryOut]
    summary: LedgerSummaryOut
    ledger_hash: str


@router.get("/research/runs/{run_id}/ledger", response_model=LedgerOut)
@_errors
def get_run_ledger(
    run_id: str,
    store: ResearchStore = Depends(get_store),
    actor: Actor = Depends(get_actor),
) -> dict[str, Any]:
    session = store.get_session(actor, run_id)  # 404 unknown run, 403 other workspace
    ledger = load_ledger(store, run_id)
    if ledger is not None:
        if ledger.pop("workspace_id") != actor.workspace_id:
            raise ForbiddenError("research run belongs to another workspace")
        return {**ledger, "recorded": True}
    if session.get("artifact") is None:
        raise NotFoundError("research run has no saved answer")
    return {**build_ledger(session["artifact"], store), "recorded": False, "recorded_at": None}
