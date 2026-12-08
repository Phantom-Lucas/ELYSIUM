from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import case, delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .core import AppError, now
from .library_analysis import mark_library_changed, steam_app_id
from .conversations import remove_chat
from .models import ChatSession, GameFact, GameRef, LibraryEntry, PlatformSnapshot, QueueItem, SteamGameMetadata, SuggestedQueue, User
from .schemas import LibraryCreate, LibraryUpdate, ResolveGame
from .security import Principal, check_revision, db_session, owned_entry, principal
from .steam import game_reference

router = APIRouter()


def entry_payload(db, entry: LibraryEntry, metadata_by_app: dict[int, SteamGameMetadata] | None = None) -> dict:
    reference = db.get(GameRef, entry.game_ref)
    snapshot = db.get(PlatformSnapshot, entry.id)
    app_id = steam_app_id(reference)
    metadata = None
    if app_id:
        metadata = db.get(SteamGameMetadata, app_id) if metadata_by_app is None else metadata_by_app.get(app_id)
    return {
        "id": entry.id,
        "game_ref": entry.game_ref,
        "display_name": entry.display_name,
        "platform": reference.platform,
        "external_id": reference.external_id,
        "identity_status": reference.identity_status,
        "ownership": entry.ownership,
        "hidden": entry.hidden,
        "archived": entry.archived,
        "revision": entry.revision,
        "created_at": entry.created_at.isoformat(),
        "platform_data": None
        if not snapshot
        else {
            "name": snapshot.name,
            "app_id": snapshot.app_id,
            "image_ref": snapshot.image_ref,
            "playtime_minutes": snapshot.playtime_minutes,
            "fetched_at": snapshot.fetched_at.isoformat(),
            "source_kind": "platform",
        },
        "personal_info": {"availability": "available" if db.info.get("personal_info_available") else "not_implemented"},
        "store_metadata": {
            **metadata.data,
            "url": f"https://store.steampowered.com/app/{app_id}/?l=schinese",
            "fetched_at": metadata.fetched_at.isoformat() if metadata.fetched_at else None,
        } if metadata and metadata.data else None,
        "facts": [
            {
                "id": fact.id,
                "type": fact.fact_type,
                "value": fact.value,
                "source_kind": fact.source_kind,
                "source_url": fact.source_url,
                "fetched_at": fact.fetched_at.isoformat(),
                "availability": fact.availability,
            }
            for fact in db.scalars(select(GameFact).where(GameFact.entry_id == entry.id))
        ],
    }


def save_user_facts(db, entry: LibraryEntry, values: dict) -> None:
    """User supplied game facts never overwrite the platform snapshot or profile."""
    for field, kind in {
        "tags": "user_tags",
        "note": "user_note",
        "manual_playtime_minutes": "user_playtime_minutes",
        "background_image": "user_background_image",
    }.items():
        if field not in values or values[field] is None:
            continue
        fact = db.scalar(select(GameFact).where(GameFact.entry_id == entry.id, GameFact.fact_type == kind))
        if field == "background_image" and values[field] == "":
            if fact is not None:
                db.delete(fact)
            continue
        if fact is None:
            fact = GameFact(entry_id=entry.id, fact_type=kind, source_kind="user")
            db.add(fact)
        fact.value = values[field]
        fact.fetched_at = now()


@router.get("/library", tags=["游戏库"])
def list_library(
    q: str = Query(default="", max_length=200),
    ownership: Literal["all", "owned", "not_owned", "unknown"] = "all",
    archived: bool = False,
    include_hidden: bool = False,
    sort: Literal["suggested", "name", "playtime", "recent"] = "suggested",
    cursor: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    filters = [LibraryEntry.user_id == actor.user.id, LibraryEntry.archived == archived]
    if not include_hidden:
        filters.append(LibraryEntry.hidden.is_(False))
    if q:
        filters.append(LibraryEntry.display_name.icontains(q, autoescape=True))
    if ownership != "all":
        filters.append(LibraryEntry.ownership == ownership)
    total = db.scalar(select(func.count()).select_from(LibraryEntry).where(*filters))
    statement = (select(LibraryEntry, GameRef).join(GameRef, GameRef.id == LibraryEntry.game_ref)
                 .outerjoin(PlatformSnapshot, PlatformSnapshot.entry_id == LibraryEntry.id))
    statement = statement.outerjoin(
        QueueItem, (QueueItem.game_ref == LibraryEntry.game_ref) & (QueueItem.user_id == actor.user.id)
    )
    alphabetical = (func.lower(LibraryEntry.display_name), LibraryEntry.id)
    if sort == "playtime":
        order = (func.coalesce(PlatformSnapshot.playtime_minutes, 0).desc(), *alphabetical)
    elif sort == "recent":
        order = (LibraryEntry.created_at.desc(), LibraryEntry.id)
    elif sort == "name":
        order = alphabetical
    else:
        suggested = (QueueItem.position.is_not(None)) & (LibraryEntry.ownership == "owned")
        order = (
            case((suggested, 0), else_=1),
            case((suggested, QueueItem.position), else_=2147483647),
            *alphabetical,
        )
    entries = db.execute(statement.where(*filters).order_by(*order).offset(cursor).limit(limit)).all()
    app_ids = [app_id for _, reference in entries if (app_id := steam_app_id(reference))]
    metadata_by_app = {
        row.app_id: row for row in db.scalars(select(SteamGameMetadata).where(SteamGameMetadata.app_id.in_(app_ids)))
    } if app_ids else {}
    all_count = db.scalar(
        select(func.count())
        .select_from(LibraryEntry)
        .where(LibraryEntry.user_id == actor.user.id, LibraryEntry.archived.is_(False))
    )
    hours = db.scalar(
        select(func.coalesce(func.sum(PlatformSnapshot.playtime_minutes), 0))
        .join(LibraryEntry, LibraryEntry.id == PlatformSnapshot.entry_id)
        .where(LibraryEntry.user_id == actor.user.id, LibraryEntry.archived.is_(False))
    )
    return {
        "items": [entry_payload(db, entry, metadata_by_app) for entry, _ in entries],
        "total": total,
        "next_cursor": str(cursor + limit) if cursor + limit < total else None,
        "stats": {"games": all_count, "playtime_minutes": hours},
    }


@router.post("/library", status_code=201, tags=["游戏库"])
def create_entry(
    body: LibraryCreate, actor: Principal = Depends(principal), db: Session = Depends(db_session)
):
    display_name = body.display_name.strip()
    if not display_name:
        raise AppError(422, "INVALID_NAME", "请输入游戏名称")
    if body.steam_app_id:
        game = game_reference(db, body.steam_app_id)
    else:
        game = GameRef()
        db.add(game)
        db.flush()
    entry = LibraryEntry(
        user_id=actor.user.id,
        game_ref=game.id,
        display_name=display_name,
        name_overridden=True,
        ownership=body.ownership,
    )
    db.add(entry)
    try:
        db.flush()
        save_user_facts(db, entry, body.model_dump(exclude_unset=True))
        mark_library_changed(db, actor.user.id)
        db.commit()
    except IntegrityError as error:
        raise AppError(409, "GAME_ALREADY_IN_LIBRARY", "这款游戏已在游戏库中") from error
    return entry_payload(db, entry)


@router.get("/library/{entry_id}", tags=["游戏库"])
def detail(entry_id: str, actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    entry = owned_entry(db, actor.user.id, entry_id)
    result = entry_payload(db, entry)
    facts = db.scalars(select(GameFact).where(GameFact.entry_id == entry.id))
    result["facts"] = [
        {
            "id": fact.id,
            "type": fact.fact_type,
            "value": fact.value,
            "source_kind": fact.source_kind,
            "source_url": fact.source_url,
            "fetched_at": fact.fetched_at.isoformat(),
            "availability": fact.availability,
        }
        for fact in facts
    ]
    return result


@router.patch("/library/{entry_id}", tags=["游戏库"])
def edit(
    entry_id: str,
    body: LibraryUpdate,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    entry = owned_entry(db, actor.user.id, entry_id, lock=True)
    check_revision(entry.revision, body.expected_revision)
    for key, value in body.model_dump(exclude_unset=True).items():
        if key in {"expected_revision", "tags", "note", "manual_playtime_minutes", "background_image"} or value is None:
            continue
        if key == "display_name":
            value = value.strip()
            if not value:
                raise AppError(422, "INVALID_NAME", "请输入游戏名称")
            entry.name_overridden = True
        setattr(entry, key, value)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    save_user_facts(db, entry, changes)
    if changes.keys() & {"tags", "manual_playtime_minutes", "display_name", "ownership"}:
        mark_library_changed(db, actor.user.id)
    entry.revision += 1
    db.commit()
    return entry_payload(db, entry)


@router.delete("/library/{entry_id}", status_code=204, tags=["游戏库"], summary="游戏出库（永久删除）")
async def delete_entry(
    entry_id: str,
    request: Request,
    expected_revision: int = Query(gt=0),
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    # Serialize with Steam import and Agent commits for the same user.
    db.scalar(select(User).where(User.id == actor.user.id).with_for_update())
    entry = owned_entry(db, actor.user.id, entry_id, lock=True)
    check_revision(entry.revision, expected_revision)
    provider = request.app.state.providers.personal_info
    from .personal_records import StoredPersonalInfo
    if provider.available and not isinstance(provider, StoredPersonalInfo):
        await provider.delete_game_record(actor.subject, entry.id, "delete-library-entry:" + entry.id)
    queue = db.scalar(select(SuggestedQueue).where(SuggestedQueue.user_id == actor.user.id).with_for_update())
    removed = db.execute(delete(QueueItem).where(
        QueueItem.user_id == actor.user.id, QueueItem.game_ref == entry.game_ref
    ))
    if queue and removed.rowcount:
        queue.revision += 1
        queue.updated_at = now()
    for chat in db.scalars(select(ChatSession).where(
        ChatSession.user_id == actor.user.id, ChatSession.game_ref == entry.game_ref,
        ChatSession.kind == "guide",
    ).with_for_update()).all():
        remove_chat(request.app, db, chat)
    # FK cascades delete the entry's platform snapshot, facts and custom image.
    # Shared Steam identities and other users' data remain independent.
    db.delete(entry)
    mark_library_changed(db, actor.user.id, removed_game=True)
    db.commit()


@router.post("/library/{entry_id}/resolve", tags=["游戏库"])
def resolve(
    entry_id: str, body: ResolveGame, actor: Principal = Depends(principal), db: Session = Depends(db_session)
):
    entry = owned_entry(db, actor.user.id, entry_id, lock=True)
    check_revision(entry.revision, body.expected_revision)
    reference = game_reference(db, body.steam_app_id)
    existing = db.scalar(
        select(LibraryEntry).where(
            LibraryEntry.user_id == actor.user.id,
            LibraryEntry.game_ref == reference.id,
            LibraryEntry.id != entry.id,
        )
    )
    if existing:
        raise AppError(
            409,
            "IDENTITY_MERGE_REQUIRES_REVIEW",
            "已存在对应 Steam 条目，请先核对两条记录",
            target_entry_id=existing.id,
        )
    # Keep the library entry id stable, so future personal records retain their owner and target.
    entry.game_ref, entry.revision = reference.id, entry.revision + 1
    mark_library_changed(db, actor.user.id)
    db.commit()
    return entry_payload(db, entry)
