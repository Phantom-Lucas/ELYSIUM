from collections import Counter
from typing import Annotated

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .game_metadata import queue_metadata
from .library_analysis import steam_app_id
from .models import GameRef, LibraryEntry, SteamGameMetadata
from .security import Principal, db_session, principal

router = APIRouter(prefix="/library-metadata", tags=["游戏资料完善"])


class MetadataStatus(BaseModel):
    total: int
    missing: int
    queued: int
    running: int
    ready: int
    partial: int
    failed: int
    ai_fallback_available: bool


def app_ids_for_user(db, user) -> list[int]:
    if user.is_demo:
        return []
    games = db.scalars(
        select(GameRef).join(LibraryEntry, LibraryEntry.game_ref == GameRef.id).where(
            LibraryEntry.user_id == user.id, LibraryEntry.archived.is_(False), LibraryEntry.ownership == "owned",
            GameRef.platform == "steam", GameRef.identity_status == "resolved",
        )
    )
    return [app_id for game in games if (app_id := steam_app_id(game))]


def status(db, ids, ai_available):
    counts = Counter(db.scalars(select(SteamGameMetadata.status).where(SteamGameMetadata.app_id.in_(ids))))
    return MetadataStatus(
        total=len(ids), missing=len(ids) - sum(counts.values()),
        ai_fallback_available=ai_available,
        **{key: counts[key] for key in ("queued", "running", "ready", "partial", "failed")},
    )


@router.get("", response_model=MetadataStatus)
def get_metadata_status(
    request: Request, actor: Annotated[Principal, Depends(principal)], db: Annotated[Session, Depends(db_session)],
):
    service = request.app.state.game_metadata
    return status(db, app_ids_for_user(db, actor.user), service.ai_available and actor.user.ai_context_consent)


@router.post("/refresh", response_model=MetadataStatus, status_code=202)
async def refresh_metadata(
    request: Request, actor: Annotated[Principal, Depends(principal)], db: Annotated[Session, Depends(db_session)],
):
    service = request.app.state.game_metadata
    ids = app_ids_for_user(db, actor.user)
    ai_available = service.ai_available and actor.user.ai_context_consent
    queue_metadata(db, ids, retry=True, ai_requested_by=actor.user.id if ai_available else None)
    db.commit()
    service.wake.set()
    return status(db, ids, ai_available)
