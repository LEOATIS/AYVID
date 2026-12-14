"""Public, read-only endpoints for the marketing site. No API key.

Only aggregate, already-public information belongs here: nothing that
reads a workspace, a thesis or a position.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Response

from backend.services.live_case import CACHE_TTL_SECONDS, get_live_case

router = APIRouter()


@router.get("/live-case")
async def live_case(response: Response) -> dict[str, Any]:
    """The newest market shock and the companies it reaches first."""
    response.headers["Cache-Control"] = f"public, max-age=60, s-maxage={int(CACHE_TTL_SECONDS)}"
    return await get_live_case()
