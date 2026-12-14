"""Point-in-time supply-chain graph built from SEC filing disclosures.

Stdlib only, so it imports anywhere (backtests, notebooks, CI without the
heavy app deps). Edges are produced by ``graph_intelligence.pit_extract``
and stored one JSON object per line in ``data_store/supply_edges_pit.jsonl``.

Edge semantics (directional facts, as disclosed by one filing)
---------------------------------------------------------------
* ``relation == "supplier"``:   ``src`` supplies ``dst``  (disclosed by ``dst``,
  e.g. "we rely on TSMC to manufacture our wafers" in NVIDIA's 10-K gives
  TSM -> NVDA).
* ``relation == "customer"``:   ``src`` sells to ``dst``  (disclosed by ``src``,
  e.g. "sales to Apple represented 22% of revenue" in a supplier's 10-K).
  ``weight`` is the disclosed share of ``src``'s revenue, 0..1.
* ``relation == "competitor"``: ``src`` named ``dst`` as a competitor. Treated
  as undirected when traversing.

Point-in-time rule
------------------
``exposed_as_of(center, as_of)`` only sees edges with ``filed_at < as_of``
(strictly before: a 10-K filed on the shock day is not knowable at the open).
For every (src, dst, relation) pair only the latest filing before ``as_of``
counts ("latest filing wins"), so a later 10-K that discloses 15% instead of
25% replaces the older weight, and a later filing with no weight replaces an
older weighted one. A pair whose latest disclosure is older than
``MAX_EDGE_AGE_DAYS`` before ``as_of`` is treated as stale and dropped: a
relationship a company stopped disclosing for three annual cycles is not
evidence of a current link.

Scoring rule
------------
Edge strength ``s(e)``:
  * the disclosed ``weight`` when present (a revenue share 0..1);
  * otherwise a fixed prior for a named-but-unweighted link:
    ``UNWEIGHTED_PRIOR = {"supplier": 0.15, "customer": 0.10, "competitor": 0.05}``.
    Customer disclosures are only mandatory at >=10% of revenue, hence 0.10;
    a named key/sole-source supplier is usually a harder dependency, hence 0.15.

Exposure of ticker T reached over a path of n edges from the center:
  ``score = prod(s(e) for e in path) * HOP_DECAY ** (n - 1)`` with
  ``HOP_DECAY = 0.5``. With several paths the best score wins (ties: fewer
  hops, then ticker order) and ``via`` holds that path's edges in order from
  the center outward.

Direction handling (both directions are exposed):
  * center's suppliers: edges ``X -supplier-> C`` and ``X -customer-> C``
    (X sells to C) -> T's relation is ``"supplier"``.
  * center's customers: edges ``C -supplier-> X`` and ``C -customer-> X``
    -> relation ``"customer"``.
  * competitors: ``C -competitor- X`` in either direction -> ``"competitor"``.

Multi-hop relation: a chain of supplier hops stays ``"supplier"`` (a
supplier's supplier), a chain of customer hops stays ``"customer"``; a path
that mixes supplier and customer hops (e.g. the center's supplier's other
customer) is labelled ``"competitor"``: it competes with the center for the
same supplier or customer. Competitor edges are only followed as a first,
terminal hop; a competitor's competitor or a competitor's supplier is not
treated as exposure.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import date
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_EDGES_PATH = Path("data_store/supply_edges_pit.jsonl")  # resolve relative to repo root

RELATIONS = ("supplier", "customer", "competitor")
UNWEIGHTED_PRIOR: dict[str, float] = {"supplier": 0.15, "customer": 0.10, "competitor": 0.05}
HOP_DECAY = 0.5
MAX_EDGE_AGE_DAYS: int | None = 3 * 365 + 1


@dataclass(frozen=True)
class Edge:
    src: str
    dst: str  # tickers; src supplies dst when relation=="supplier"; src sells to dst when "customer"
    relation: str  # "supplier" | "customer" | "competitor"
    weight: float | None  # disclosed revenue share 0..1 when known, else None
    filed_at: date  # filing date of the disclosure
    source_url: str
    accession: str | None
    excerpt: str
    form: str


@dataclass(frozen=True)
class Exposure:
    ticker: str
    hops: int
    relation: str  # relation of ticker to the shocked center: "supplier"|"customer"|"competitor"
    score: float
    via: tuple[Edge, ...]


def _resolve(path: Path) -> Path:
    path = Path(path)
    return path if path.is_absolute() else REPO_ROOT / path


def edge_from_dict(row: dict) -> Edge:
    weight = row.get("weight")
    return Edge(
        src=str(row["src"]),
        dst=str(row["dst"]),
        relation=str(row["relation"]),
        weight=None if weight is None else float(weight),
        filed_at=date.fromisoformat(str(row["filed_at"])[:10]),
        source_url=str(row.get("source_url") or ""),
        accession=row.get("accession"),
        excerpt=str(row.get("excerpt") or ""),
        form=str(row.get("form") or ""),
    )


def edge_to_dict(edge: Edge) -> dict:
    return {
        "src": edge.src,
        "dst": edge.dst,
        "relation": edge.relation,
        "weight": edge.weight,
        "filed_at": edge.filed_at.isoformat(),
        "source_url": edge.source_url,
        "accession": edge.accession,
        "excerpt": edge.excerpt,
        "form": edge.form,
    }


def load_edges(path: Path = DEFAULT_EDGES_PATH) -> list[Edge]:
    """Read the JSONL edge file. Unknown extra keys in a row are ignored."""
    edges: list[Edge] = []
    with _resolve(path).open(encoding="utf-8") as fh:
        for lineno, line in enumerate(fh, 1):
            line = line.strip()
            if not line:
                continue
            try:
                edge = edge_from_dict(json.loads(line))
            except (KeyError, ValueError, TypeError) as exc:
                raise ValueError(f"{path}:{lineno}: bad edge row: {exc}") from exc
            if edge.relation not in RELATIONS:
                raise ValueError(f"{path}:{lineno}: unknown relation {edge.relation!r}")
            edges.append(edge)
    return edges


_EDGE_CACHE: dict[tuple[str, float], list[Edge]] = {}


def _default_edges() -> list[Edge]:
    path = _resolve(DEFAULT_EDGES_PATH)
    key = (str(path), path.stat().st_mtime)
    if key not in _EDGE_CACHE:
        _EDGE_CACHE.clear()
        _EDGE_CACHE[key] = load_edges(path)
    return _EDGE_CACHE[key]


def strength(edge: Edge) -> float:
    """Edge strength used by the scoring rule (see module docstring)."""
    if edge.weight is not None:
        return max(0.0, min(1.0, float(edge.weight)))
    return UNWEIGHTED_PRIOR.get(edge.relation, 0.0)


def edges_as_of(edges: list[Edge], as_of: date) -> list[Edge]:
    """Point-in-time view: filed strictly before ``as_of``, latest filing per
    (src, dst, relation) pair, stale pairs dropped."""
    latest: dict[tuple[str, str, str], Edge] = {}
    for e in edges:
        if e.filed_at >= as_of:
            continue
        key = (e.src, e.dst, e.relation)
        cur = latest.get(key)
        # Same filing date: prefer a weighted disclosure, then the larger weight,
        # so the result does not depend on file order.
        if (
            cur is None
            or e.filed_at > cur.filed_at
            or (
                e.filed_at == cur.filed_at
                and (e.weight or -1.0, e.accession or "") > (cur.weight or -1.0, cur.accession or "")
            )
        ):
            latest[key] = e
    out = list(latest.values())
    if MAX_EDGE_AGE_DAYS is not None:
        out = [e for e in out if (as_of - e.filed_at).days <= MAX_EDGE_AGE_DAYS]
    return out


def _neighbors(edges: list[Edge]) -> dict[str, list[tuple[str, str, Edge]]]:
    """node -> [(neighbor, relation of neighbor to node, edge)]."""
    adj: dict[str, list[tuple[str, str, Edge]]] = {}

    def add(a: str, b: str, rel: str, e: Edge) -> None:
        if a != b:
            adj.setdefault(a, []).append((b, rel, e))

    for e in edges:
        if e.relation in ("supplier", "customer"):
            # Both relations put src upstream of dst.
            add(e.dst, e.src, "supplier", e)  # src is dst's supplier
            add(e.src, e.dst, "customer", e)  # dst is src's customer
        elif e.relation == "competitor":
            add(e.src, e.dst, "competitor", e)
            add(e.dst, e.src, "competitor", e)
    return adj


def _compose(path_rel: str, hop_rel: str) -> str:
    return path_rel if path_rel == hop_rel else "competitor"


def exposed_as_of(
    center: str | list[str],
    as_of: date,
    edges: list[Edge] | None = None,
    max_hops: int = 2,
    min_score: float = 0.0,
) -> list[Exposure]:
    """Companies exposed to a shock at ``center`` as knowable on ``as_of``.

    Uses only edges with ``filed_at < as_of``. Returns exposures sorted by
    score (desc), then hops, then ticker. Center tickers are never returned.
    """
    centers = [center] if isinstance(center, str) else list(center)
    centers = [c for c in dict.fromkeys(centers) if c]
    if not centers or max_hops < 1:
        return []
    if edges is None:
        edges = _default_edges()
    adj = _neighbors(edges_as_of(edges, as_of))
    center_set = set(centers)

    # best[ticker] = (score, hops, relation, via)
    best: dict[str, tuple[float, int, str, tuple[Edge, ...]]] = {}
    # frontier entries: (node, relation-to-center, score, via, nodes on path)
    frontier: list[tuple[str, str, float, tuple[Edge, ...], frozenset[str]]] = [
        (c, "", 1.0, (), frozenset(center_set)) for c in centers
    ]
    for hop in range(1, max_hops + 1):
        nxt: dict[str, tuple[str, float, tuple[Edge, ...], frozenset[str]]] = {}
        for node, path_rel, score, via, seen in frontier:
            for nb, rel, e in adj.get(node, ()):
                if nb in seen:
                    continue
                if rel == "competitor" and hop > 1:
                    continue
                new_rel = rel if hop == 1 else _compose(path_rel, rel)
                new_score = score * strength(e) * (HOP_DECAY if hop > 1 else 1.0)
                if new_score <= 0.0:
                    continue
                new_via = via + (e,)
                cand = (new_score, hop, new_rel, new_via)
                cur = best.get(nb)
                if cur is None or (cand[0], -cand[1]) > (cur[0], -cur[1]):
                    best[nb] = cand
                # Expand only from the best path into each node at this hop;
                # competitor hops are terminal.
                if rel != "competitor":
                    prev = nxt.get(nb)
                    if prev is None or new_score > prev[1]:
                        nxt[nb] = (new_rel, new_score, new_via, seen | {nb})
        frontier = [(n, r, s, v, seen) for n, (r, s, v, seen) in sorted(nxt.items())]
        if not frontier:
            break

    out = [
        Exposure(ticker=t, hops=h, relation=r, score=round(s, 6), via=v)
        for t, (s, h, r, v) in best.items()
        if t not in center_set and s >= min_score
    ]
    out.sort(key=lambda x: (-x.score, x.hops, x.ticker))
    return out
