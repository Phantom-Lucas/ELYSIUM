from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel

from .security import Principal, principal

router = APIRouter(prefix="/library-analysis", tags=["游戏库分析"])


class LibraryAnalysisResponse(BaseModel):
    status: Literal["empty", "queued", "running", "ready", "failed"]
    stale: bool
    updated_at: datetime | None
    result: dict | None


@router.get("", response_model=LibraryAnalysisResponse)
def library_analysis(
    request: Request, actor: Annotated[Principal, Depends(principal)], include_games: bool = False
):
    payload = request.app.state.library_analysis.view(actor.user.id)
    if not include_games and payload["result"] is not None:
        payload["result"] = {key: value for key, value in payload["result"].items() if key != "games"}
    return payload


@router.post("/refresh", status_code=202, response_model=LibraryAnalysisResponse)
async def refresh_library_analysis(request: Request, actor: Annotated[Principal, Depends(principal)]):
    return request.app.state.library_analysis.request(actor.user.id, force=True, summary=True)
