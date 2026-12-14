"""The confidence floor every live graph traversal applies to SUPPLIES_TO edges.

The README promises that live traversal only follows edges with
``confidence >= 0.6``. Confidence is written by the CausalFusion refinery
(``update_edge_confidence``); LLM-proposed edges enter at 0.2.

An edge with **no** confidence has never been validated. It is treated as
below the floor and excluded, unless it carries a filing source
(``r.source_filing``), i.e. it was read from a company filing rather than
hand-seeded or guessed. A floor of 0 (or less) switches filtering off.
"""

from __future__ import annotations

DEFAULT_MIN_EDGE_CONFIDENCE: float = 0.6


def edge_passes_floor(confidence: float | None, source_filing: str | None, floor: float) -> bool:
    """Python twin of :func:`cypher_edge_floor` (used by tests and callers
    that filter edges already loaded into memory)."""
    if floor <= 0:
        return True
    if confidence is None:
        return bool(source_filing)
    return float(confidence) >= floor


def cypher_edge_floor(rel: str = "rel", param: str = "min_edge_confidence") -> str:
    """Cypher predicate for one relationship variable, parameterised by ``$param``."""
    return (
        f"(${param} <= 0 OR "
        f"({rel}.confidence IS NOT NULL AND {rel}.confidence >= ${param}) OR "
        f"({rel}.confidence IS NULL AND {rel}.source_filing IS NOT NULL AND {rel}.source_filing <> ''))"
    )

__all__ = ["DEFAULT_MIN_EDGE_CONFIDENCE", "cypher_edge_floor", "edge_passes_floor"]
