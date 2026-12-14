"""Tool handlers for the AYVID MCP server, independent of the MCP SDK.

Each handler validates its arguments, makes one GET to the AYVID backend and
returns the backend's JSON with a short ``notice``. None of them writes
anything anywhere.
"""

from __future__ import annotations

import re
from typing import Any

from integrations.mcp_server.client import AyvidClient

TICKER_RE = re.compile(r"^[A-Za-z0-9.\-^=]{1,15}$")
PERIOD_RE = re.compile(r"^[A-Za-z0-9\-]{1,32}$")
MAX_HOPS = 3
NOTICE = (
    "Research data, not investment advice and not a trade recommendation. "
    "Every figure and link carries its source; cite it when you repeat it."
)

TRACE_EXPOSURE_DESC = (
    "Trace which companies a shock at one company reaches through AYVID's "
    "supplier/customer/competitor graph. Returns exposed companies ranked by a "
    "propagated score (revenue dependency x criticality per hop), the relation and "
    "path for each, and for every link its source document (filing URL and accession "
    "number where the edge was extracted from a filing, or the curated source and its "
    "evidence status where it was not). Also lists the companies the root depends on. "
    "The optional shock text is echoed back and does not change scores."
)
GET_METRIC_DESC = (
    "Get one financial figure for a company from AYVID, computed in code from SEC "
    "EDGAR XBRL data: value, unit, fiscal period, the formula (for derived ratios), "
    "and each input XBRL fact with its concept, value, period, accession number and "
    "filing URL. Metric accepts a code or name such as REVENUE, NET_INCOME, "
    "GROSS_MARGIN_PCT, 'operating margin', FREE_CASH_FLOW or EPS. Period accepts a "
    "fiscal period such as FY2025 or Q2-FY2026; omit it for the latest."
)
FIND_ANALOGS_DESC = (
    "Find past market shocks that resemble a description, from AYVID's catalog of "
    "historical shock scenarios and its hand-checked recent cases, using deterministic "
    "word-overlap similarity. Returns for each only what was knowable when it happened: "
    "date, center company (when recorded), shock type and source. No returns or outcomes."
)


class ToolInputError(ValueError):
    """Argument problem the caller can fix."""


def _ticker(ticker: str) -> str:
    t = (ticker or "").strip().upper()
    if not TICKER_RE.match(t):
        raise ToolInputError("ticker must be a symbol such as NVDA or TSM (1-15 characters)")
    return t


def _with_notice(data: dict[str, Any]) -> dict[str, Any]:
    return {"notice": NOTICE, **data}


def trace_exposure(
    client: AyvidClient, ticker: str, shock: str | None = None, max_hops: int = 2
) -> dict[str, Any]:
    if not isinstance(max_hops, int) or not 1 <= max_hops <= MAX_HOPS:
        raise ToolInputError(f"max_hops must be an integer from 1 to {MAX_HOPS}")
    shock = (shock or "").strip() or None
    if shock and len(shock) > 500:
        raise ToolInputError("shock must be at most 500 characters")
    return _with_notice(
        client.get("exposure", {"ticker": _ticker(ticker), "shock": shock, "max_hops": max_hops})
    )


def get_metric(
    client: AyvidClient, ticker: str, metric: str, period: str | None = None
) -> dict[str, Any]:
    metric = (metric or "").strip()
    if not metric or len(metric) > 64:
        raise ToolInputError("metric must be a metric code or name of at most 64 characters")
    period = (period or "").strip() or None
    if period and not PERIOD_RE.match(period):
        raise ToolInputError("period must look like FY2025 or Q2-FY2026, or be omitted for the latest")
    return _with_notice(
        client.get("metric", {"ticker": _ticker(ticker), "metric": metric, "period": period})
    )


def find_analog_shocks(client: AyvidClient, description: str, limit: int = 5) -> dict[str, Any]:
    description = (description or "").strip()
    if not 3 <= len(description) <= 2000:
        raise ToolInputError("description must be 3 to 2000 characters")
    if not isinstance(limit, int) or not 1 <= limit <= 20:
        raise ToolInputError("limit must be an integer from 1 to 20")
    return _with_notice(client.get("analogs", {"q": description, "limit": limit}))
