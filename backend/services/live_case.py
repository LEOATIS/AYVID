"""The home page's live case: the newest market shock and who it reaches first.

Two inputs, newest wins:

* **Curated cases** in ``live_cases.json``, hand-checked, each with sources.
* **Detected cases**: recent company headlines for a watchlist (Finnhub),
  scored for impulse words such as "resigns", "outage" or "export ban".
  A headline needs a clear score and a watchlist ticker to count.

Exposure for a detected case comes from the research graph's
supply-chain edges when it has them, and from the curated exposure map
otherwise. Results are cached for ``CACHE_TTL_SECONDS`` so the public
endpoint never fans out to the news provider on every page view.
"""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from shared.logger import get_logger
from shared.types import NewsItem

log = get_logger("services.live_case")

CASES_PATH = Path(__file__).with_name("live_cases.json")
CACHE_TTL_SECONDS = 300.0
MAX_HEADLINE_AGE_HOURS = 72.0
MIN_IMPULSE_SCORE = 3.0
MAX_EXPOSURE = 5

# (pattern, weight, kind). Word stems so "resigns", "resigned" and
# "resignation" all match. Weights favour events that move a whole
# supply chain over company-only news.
IMPULSE_TERMS: list[tuple[str, float, str]] = [
    (r"\b(fired|ousted|ousts|removed as|steps? down|resign\w*)\b", 3.0, "Leadership shock"),
    (r"\b(reinstat\w*|returns? as ceo|brought back)\b", 3.0, "Leadership shock"),
    (r"\b(outage|went down|service disruption)\b", 3.0, "Outage"),
    (
        r"\b(export (ban|control|curb)s?|sanction\w*|blacklist\w*|entity list)\b",
        3.0,
        "Policy shock",
    ),
    (r"\b(tariff\w*)\b", 2.0, "Policy shock"),
    (r"\b(recall\w*|grounded|halt\w*|shut(s|ting)? down)\b", 2.5, "Operations shock"),
    (r"\b(bankrupt\w*|chapter 11|default\w*|insolven\w*)\b", 3.5, "Credit shock"),
    (r"\b(cuts? (guidance|forecast|outlook)|profit warning|misses?)\b", 2.0, "Earnings shock"),
    (r"\b(probe|investigat\w*|subpoena\w*|lawsuit|antitrust)\b", 1.5, "Legal shock"),
    (r"\b(hack\w*|breach\w*|cyberattack\w*|ransomware)\b", 2.5, "Security incident"),
    (r"\b(fire|explosion|earthquake|flood\w*|strike)\b", 1.5, "Supply disruption"),
    (r"\b(acquir\w*|merger|takeover|buyout)\b", 1.5, "Deal"),
    (r"\b(plunge\w*|plummet\w*|soar\w*|surge\w*|tumble\w*|crash\w*)\b", 1.0, ""),
]
_COMPILED = [(re.compile(p, re.IGNORECASE), w, k) for p, w, k in IMPULSE_TERMS]


@dataclass(frozen=True)
class Impulse:
    item: NewsItem
    root: str
    score: float
    kind: str


def score_headline(title: str) -> tuple[float, str]:
    """Impulse score and kind for one headline. Kind comes from the strongest match."""
    score = 0.0
    best_w = 0.0
    kind = ""
    for rx, w, k in _COMPILED:
        if rx.search(title or ""):
            score += w
            if k and w > best_w:
                best_w, kind = w, k
    return score, kind or "Market shock"


def pick_impulse(
    items: list[NewsItem],
    watchlist: list[str],
    now: dt.datetime | None = None,
    max_age_hours: float = MAX_HEADLINE_AGE_HOURS,
    min_score: float = MIN_IMPULSE_SCORE,
) -> Impulse | None:
    """The strongest recent headline about a watchlist ticker, or None.

    Ties go to the newer headline, so a reversal ("reinstated") beats the
    original event ("removed") once it lands.
    """
    now = now or dt.datetime.now(dt.UTC)
    watch = {t.upper() for t in watchlist}
    best: Impulse | None = None
    for item in items:
        ts = item.timestamp if item.timestamp.tzinfo else item.timestamp.replace(tzinfo=dt.UTC)
        age_h = (now - ts).total_seconds() / 3600
        if age_h < 0 or age_h > max_age_hours:
            continue
        roots = [s.upper() for s in item.symbols if s.upper() in watch]
        if not roots:
            continue
        score, kind = score_headline(item.title)
        if score < min_score:
            continue
        cand = Impulse(item=item, root=roots[0], score=score, kind=kind)
        if best is None or (cand.score, cand.item.timestamp) > (best.score, best.item.timestamp):
            best = cand
    return best


def load_config(path: Path = CASES_PATH) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def exposure_for(
    root: str, config: dict[str, Any], edges: list[dict[str, Any]] | None = None
) -> list[dict[str, str]]:
    """Up to MAX_EXPOSURE counterparties of *root*: graph edges first, then the curated map."""
    out: list[dict[str, str]] = []
    seen = {root}
    for e in edges or []:
        other = e["dst_symbol"] if e.get("src_symbol") == root else e.get("src_symbol")
        if not other or other in seen:
            continue
        role = str(e.get("relationship_type") or "Linked").replace("_", " ").capitalize()
        out.append({"ticker": other, "role": role})
        seen.add(other)
        if len(out) == MAX_EXPOSURE:
            return out
    for ticker, role in config.get("exposure_map", {}).get(root, []):
        if ticker not in seen:
            out.append({"ticker": ticker, "role": role})
            seen.add(ticker)
        if len(out) == MAX_EXPOSURE:
            break
    return out


def curated_case(config: dict[str, Any]) -> dict[str, Any]:
    case = dict(config["cases"][0])
    case["mode"] = "curated"
    return case


def detected_case(
    imp: Impulse, config: dict[str, Any], edges: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    exposure = exposure_for(imp.root, config, edges)
    tickers = ", ".join([imp.root] + [x["ticker"] for x in exposure])
    title = imp.item.title.strip()
    return {
        "id": f"auto-{imp.root.lower()}-{int(imp.item.timestamp.timestamp())}",
        "kind": imp.kind,
        "title": title,
        "short": f"the {imp.root} news",
        "root": imp.root,
        "event_date": imp.item.timestamp.date().isoformat(),
        "summary": (imp.item.text or "").strip()[:280],
        "exposure": exposure,
        "moves": [],
        "query": f'How does "{title}" propagate from {imp.root} across its suppliers, customers and rivals ({tickers})?',
        "sources": [{"name": imp.item.source, "url": imp.item.url}] if imp.item.url else [],
        "mode": "detected",
    }


def newest(a: dict[str, Any], b: dict[str, Any]) -> dict[str, Any]:
    """The case whose event date is later; the curated one wins ties and missing dates."""
    da, db = a.get("event_date") or "", b.get("event_date") or ""
    return b if db > da else a


async def _fetch_headlines(watchlist: list[str]) -> list[NewsItem]:
    from data_primitives.extractors.finnhub_client import fetch_finnhub_news
    from shared.config import settings

    if not settings.FINNHUB_API_KEY:
        return []
    results = await asyncio.gather(
        *(fetch_finnhub_news(t, days_back=3) for t in watchlist), return_exceptions=True
    )
    items: list[NewsItem] = []
    for r in results:
        if isinstance(r, list):
            items.extend(r)
    return items


def _graph_edges(root: str) -> list[dict[str, Any]]:
    try:
        from backend.api.v1.endpoints.research_routes import get_store

        return get_store().edges_touching([root])
    except Exception as exc:  # the graph is optional for this view
        log.debug(f"live case: no graph edges for {root}: {exc}")
        return []


_cache: tuple[float, dict[str, Any]] | None = None
_lock = asyncio.Lock()


async def get_live_case(force: bool = False) -> dict[str, Any]:
    """The case the home page should show now (cached)."""
    global _cache
    async with _lock:
        if not force and _cache and time.monotonic() - _cache[0] < CACHE_TTL_SECONDS:
            return _cache[1]
        config = load_config()
        case = curated_case(config)
        try:
            items = await _fetch_headlines(config.get("watchlist", []))
            imp = pick_impulse(items, config.get("watchlist", []))
            if imp is not None:
                # get_store() may seed SQLite under a threading.Lock — off the loop.
                edges = await asyncio.to_thread(_graph_edges, imp.root)
                case = newest(case, detected_case(imp, config, edges))
        except Exception as exc:  # never let the news feed break the home page
            log.warning(f"live case detection failed, showing curated case: {exc}")
        case["generated_at"] = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
        _cache = (time.monotonic(), case)
        return case
