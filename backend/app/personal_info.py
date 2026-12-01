from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy.orm import Session

from .core import unavailable
from .schemas import (
    ChangePage, ChangeProposal, LockUpdate, PersonalContextResult, PersonalEdit,
    PersonalEditResult, PersonalPolicies, PersonalPolicy, PolicyUpdate, ProposalOutcome,
    ProposalPage, ProposalRevision, ReviewProposal,
)
from .security import Principal, db_session, owned_entry, principal

router = APIRouter(prefix="/personal-info", tags=["个人记录与画像"])


def provider(request):
    value = request.app.state.providers.personal_info
    if not value.available:
        unavailable("personal_info")
    return value


@router.get("/profile", response_model=PersonalContextResult)
async def profile(request: Request, actor: Principal = Depends(principal)):
    return await provider(request).query_context(actor.subject, "global", None, [], 0)


@router.get("/games/{entry_id}", response_model=PersonalContextResult)
async def game_record(
    entry_id: UUID, request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session)
):
    owned_entry(db, actor.user.id, str(entry_id))
    return await provider(request).query_context(actor.subject, "game", str(entry_id), [], 0)


@router.post("/items", response_model=PersonalEditResult)
async def add_item(
    body: PersonalEdit,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if body.library_entry_id:
        owned_entry(db, actor.user.id, str(body.library_entry_id))
    return await provider(request).edit_items(actor.subject, {"op": "add", **body.model_dump(mode="json")})


@router.patch("/items/{item_id}", response_model=PersonalEditResult)
async def edit_item(
    item_id: UUID,
    body: PersonalEdit,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if body.library_entry_id:
        owned_entry(db, actor.user.id, str(body.library_entry_id))
    return await provider(request).edit_items(
        actor.subject, {"op": "replace", "item_id": str(item_id), **body.model_dump(mode="json")}
    )


@router.delete("/items/{item_id}", response_model=PersonalEditResult)
async def remove_item(
    item_id: UUID, body: PersonalEdit, request: Request, actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if body.library_entry_id:
        owned_entry(db, actor.user.id, str(body.library_entry_id))
    return await provider(request).edit_items(
        actor.subject, {"op": "remove", "item_id": str(item_id), **body.model_dump(mode="json")}
    )


@router.patch("/items/{item_id}/lock", response_model=PersonalEditResult)
async def lock_item(item_id: UUID, body: LockUpdate, request: Request, actor: Principal = Depends(principal)):
    return await provider(request).edit_items(
        actor.subject, {"op": "lock", "item_id": str(item_id), **body.model_dump()}
    )


@router.get("/policies", response_model=PersonalPolicies)
async def policies(request: Request, actor: Principal = Depends(principal)):
    return await provider(request).get_policy(actor.subject)


@router.patch("/policies", response_model=PersonalPolicy)
async def policy(body: PolicyUpdate, request: Request, actor: Principal = Depends(principal)):
    return await provider(request).set_policy(actor.subject, body.model_dump())


@router.get("/proposals", response_model=ProposalPage)
async def proposals(request: Request, actor: Principal = Depends(principal), cursor: str | None = None):
    return await provider(request).list_proposals(actor.subject, cursor)


@router.post("/proposals", response_model=ProposalOutcome)
async def propose(
    body: ChangeProposal,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if body.library_entry_id:
        owned_entry(db, actor.user.id, str(body.library_entry_id))
    return await provider(request).propose_update(actor.subject, body)


@router.patch("/proposals/{proposal_id}", response_model=ProposalOutcome)
async def edit_proposal(
    proposal_id: UUID, body: ProposalRevision, request: Request, actor: Principal = Depends(principal)
):
    return await provider(request).edit_proposal(actor.subject, str(proposal_id), body)


@router.post("/proposals/{proposal_id}/review", response_model=ProposalOutcome)
async def review(
    proposal_id: UUID, body: ReviewProposal, request: Request, actor: Principal = Depends(principal)
):
    return await provider(request).review_proposal(
        actor.subject, str(proposal_id), body.proposal_revision, body.decision
    )


@router.get("/changes", response_model=ChangePage)
async def changes(request: Request, actor: Principal = Depends(principal), cursor: str | None = None):
    return await provider(request).list_changes(actor.subject, cursor)


@router.post("/changes/{change_id}/undo", response_model=PersonalEditResult)
async def undo(
    change_id: UUID, body: PersonalEdit, request: Request, actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if body.library_entry_id:
        owned_entry(db, actor.user.id, str(body.library_entry_id))
    return await provider(request).undo_change(actor.subject, str(change_id), body.model_dump(mode="json"))
