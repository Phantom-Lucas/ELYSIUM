from __future__ import annotations

import asyncio
import json
from datetime import timedelta
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Header, Request
from fastapi.responses import RedirectResponse
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .core import AppError, digest, now, token
from .models import GameRef, ImportJob, LibraryEntry, SteamApiCredential, SteamAttempt, SteamImportPreview, SteamLink, SteamNonce, User
from .schemas import SteamImportSelection, SteamKeyInput, SteamKeyStatus, SteamPreviewResponse, SteamStatus
from .security import Principal, db_session, principal, utc
from .steam import OP, OPENID_NS, RealSteam, SteamGame, run_import
from .steam_credentials import credential_cipher, effective_steam_key, preview_credential_stamp

router = APIRouter()


def job_payload(job):
    return {
        "id": job.id,
        "status": job.status,
        "counts": job.counts,
        "error_code": job.error_code,
        "created_at": job.created_at.isoformat(),
        "finished_at": job.finished_at.isoformat() if job.finished_at else None,
    }


def key_status(db, settings, user_id):
    credential = db.get(SteamApiCredential, user_id)
    source = "user" if credential else "server" if settings.steam_web_api_key else None
    return {
        "api_key_configured": source is not None,
        "api_key_source": source,
        "api_key_updated_at": credential.updated_at.isoformat() if credential else None,
    }


def cancel_imports_for_key_change(db, user_id):
    db.execute(delete(SteamImportPreview).where(SteamImportPreview.user_id == user_id))
    db.execute(
        update(ImportJob)
        .where(ImportJob.user_id == user_id, ImportJob.status.in_(["queued", "running"]))
        .values(status="cancelled", error_code="STEAM_KEY_CHANGED", finished_at=now())
    )


@router.put("/integrations/steam/api-key", tags=["Steam"], response_model=SteamKeyStatus)
def save_api_key(
    body: SteamKeyInput, request: Request,
    actor: Principal = Depends(principal), db: Session = Depends(db_session),
):
    settings = request.app.state.settings
    if actor.user.is_demo:
        raise AppError(400, "MODE_MISMATCH", "示例账号无需配置 Key，请退出示例后登录自己的账号。")
    request.app.state.limiter.check(f"steam-key:{actor.user.id}", 10)
    db.refresh(actor.user, with_for_update=True)
    encrypted = credential_cipher(settings, actor.user.id).encrypt(body.api_key.get_secret_value().encode()).decode()
    credential = db.get(SteamApiCredential, actor.user.id)
    if credential:
        credential.encrypted_key, credential.updated_at = encrypted, now()
    else:
        db.add(SteamApiCredential(user_id=actor.user.id, encrypted_key=encrypted))
    cancel_imports_for_key_change(db, actor.user.id)
    db.commit()
    return key_status(db, settings, actor.user.id)


@router.delete("/integrations/steam/api-key", status_code=204, tags=["Steam"])
def clear_api_key(actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    db.refresh(actor.user, with_for_update=True)
    credential = db.get(SteamApiCredential, actor.user.id)
    if credential:
        cancel_imports_for_key_change(db, actor.user.id)
        db.delete(credential)
        db.commit()


@router.get("/integrations/steam", tags=["Steam"], response_model=SteamStatus)
def status(request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    link = db.get(SteamLink, actor.user.id)
    latest = db.scalar(
        select(ImportJob)
        .where(ImportJob.user_id == actor.user.id)
        .order_by(ImportJob.created_at.desc())
        .limit(1)
    )
    return {
        "linked": link is not None,
        "steam_id": link.steam_id if link else None,
        "last_success_at": link.last_success_at.isoformat() if link and link.last_success_at else None,
        "latest_import": job_payload(latest) if latest else None,
        **(key_status(db, request.app.state.settings, actor.user.id) if not actor.user.is_demo else {
            "api_key_configured": False, "api_key_source": None, "api_key_updated_at": None,
        }),
    }


@router.post("/integrations/steam/link", tags=["Steam"])
def link_steam(request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    settings = request.app.state.settings
    request.app.state.limiter.check(f"steam-link:{actor.user.id}", 10)
    db.refresh(actor.user, with_for_update=True)
    if db.get(SteamLink, actor.user.id):
        raise AppError(409, "STEAM_ALREADY_LINKED", "已关联 Steam，切换账户前请先解除关联")
    if actor.user.is_demo:
        db.add(SteamLink(user_id=actor.user.id, steam_id=f"demo-{actor.user.id[:12]}"))
        db.commit()
        return {"linked": True, "redirect_url": None, "mode": "demo"}
    state = token()
    db.add(
        SteamAttempt(
            user_id=actor.user.id,
            auth_session_id=actor.session.id,
            state_hash=digest(state),
            expires_at=now() + timedelta(minutes=10),
        )
    )
    db.commit()
    return_to = (
        settings.public_base_url.rstrip("/")
        + "/api/v1/integrations/steam/callback?"
        + urlencode({"state": state})
    )
    params = {
        "openid.ns": OPENID_NS,
        "openid.mode": "checkid_setup",
        "openid.return_to": return_to,
        "openid.realm": settings.public_base_url.rstrip("/") + "/",
        "openid.identity": OPENID_NS + "/identifier_select",
        "openid.claimed_id": OPENID_NS + "/identifier_select",
    }
    return {"redirect_url": OP + "?" + urlencode(params), "expires_in": 600}


@router.get("/integrations/steam/callback", tags=["Steam"], status_code=303, response_class=RedirectResponse)
async def callback(
    request: Request, state: str, actor: Principal = Depends(principal), db: Session = Depends(db_session)
):
    if actor.user.is_demo:
        raise AppError(400, "MODE_MISMATCH", "示例模式不接受真实 Steam 回调")
    attempt = db.scalar(
        select(SteamAttempt).where(
            SteamAttempt.state_hash == digest(state),
            SteamAttempt.user_id == actor.user.id,
            SteamAttempt.auth_session_id == actor.session.id,
        )
    )
    if not attempt or attempt.consumed_at or utc(attempt.expires_at) <= now():
        raise AppError(400, "STEAM_LINK_EXPIRED", "关联请求已过期或已使用，请重新关联")
    return_to = (
        request.app.state.settings.public_base_url.rstrip("/")
        + "/api/v1/integrations/steam/callback?"
        + urlencode({"state": state})
    )
    steam_id, nonce = await request.app.state.steam.verify_assertion(
        list(request.query_params.multi_items()), return_to
    )
    # Re-check one-use state after the network call, inside the commit transaction.
    db.refresh(actor.user, with_for_update=True)
    db.refresh(attempt, with_for_update=True)
    if attempt.consumed_at or utc(attempt.expires_at) <= now() or actor.user.status != "active":
        raise AppError(400, "STEAM_LINK_EXPIRED", "关联请求已过期或已使用")
    if db.get(SteamLink, actor.user.id):
        raise AppError(409, "STEAM_ALREADY_LINKED", "已有 Steam 关联，请刷新页面")
    db.add(SteamNonce(nonce_hash=digest(nonce), expires_at=now() + timedelta(minutes=10)))
    db.add(SteamLink(user_id=actor.user.id, steam_id=steam_id))
    attempt.consumed_at = now()
    try:
        db.commit()
    except IntegrityError as error:
        raise AppError(409, "STEAM_LINK_CONFLICT", "该 Steam 身份已关联或回调已被使用") from error
    return RedirectResponse(
        request.app.state.settings.public_base_url.rstrip("/") + "/?page=import&steam=linked", 303
    )


@router.delete("/integrations/steam/link", status_code=204, tags=["Steam"])
def unlink(actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    db.refresh(actor.user, with_for_update=True)
    link = db.get(SteamLink, actor.user.id)
    if link:
        db.execute(delete(SteamImportPreview).where(SteamImportPreview.user_id == actor.user.id))
        db.execute(
            update(ImportJob)
            .where(ImportJob.user_id == actor.user.id, ImportJob.status.in_(["queued", "running"]))
            .values(status="cancelled", error_code="STEAM_LINK_CHANGED", finished_at=now())
        )
        db.delete(link)
        db.commit()


@router.post("/integrations/steam/previews", tags=["Steam"], response_model=SteamPreviewResponse)
async def preview_import(
    request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session),
):
    request.app.state.limiter.check(f"steam-preview:{actor.user.id}", 6)
    settings = request.app.state.settings
    db.refresh(actor.user, with_for_update=True)
    link = db.get(SteamLink, actor.user.id)
    if not link:
        raise AppError(409, "STEAM_NOT_LINKED", "请先关联 Steam。")
    steam_id, revision = link.steam_id, link.revision
    key = "demo" if actor.user.is_demo else effective_steam_key(db, settings, actor.user.id)
    if not key:
        raise AppError(503, "STEAM_NOT_CONFIGURED", "请先填写并保存 Steam Web API Key。")
    stamp = preview_credential_stamp(settings, actor.user.id, key)
    adapter = request.app.state.demo_steam if actor.user.is_demo else request.app.state.steam
    db.commit()  # Do not hold a user lock while waiting for Steam.
    try:
        games = await asyncio.wait_for(
            adapter.fetch_games(steam_id, api_key=key) if isinstance(adapter, RealSteam) else adapter.fetch_games(steam_id),
            timeout=settings.steam_import_deadline_seconds,
        )
    except TimeoutError as error:
        raise AppError(503, "STEAM_TIMEOUT", "读取 Steam 游戏列表超时，请重试。", retryable=True) from error
    if len(games) > 20000:
        raise AppError(503, "STEAM_LIST_TOO_LARGE", "Steam 游戏列表过大，暂时无法读取。")
    current_user = db.scalar(select(User).where(User.id == actor.user.id).with_for_update().execution_options(populate_existing=True))
    if not current_user or current_user.status != "active":
        raise AppError(401, "ACCOUNT_UNAVAILABLE", "账户不可用。")
    db.expire_all()
    link = db.get(SteamLink, actor.user.id)
    if actor.user.status != "active" or not link or link.steam_id != steam_id or link.revision != revision:
        raise AppError(409, "STEAM_LINK_CHANGED", "Steam 关联已变化，请重新读取列表。")
    current_key = "demo" if actor.user.is_demo else effective_steam_key(db, settings, actor.user.id)
    if preview_credential_stamp(settings, actor.user.id, current_key) != stamp:
        raise AppError(409, "STEAM_KEY_CHANGED", "Key 已变化，请重新读取列表。")
    existing = set(db.scalars(select(GameRef.external_id).join(LibraryEntry, LibraryEntry.game_ref == GameRef.id).where(LibraryEntry.user_id == actor.user.id, GameRef.platform == "steam")))
    preview = SteamImportPreview(user_id=actor.user.id, steam_id=steam_id, link_revision=revision,
                                 credential_stamp=stamp, games=[game.model_dump() for game in games],
                                 expires_at=now() + timedelta(minutes=10))
    db.execute(delete(SteamImportPreview).where(SteamImportPreview.user_id == actor.user.id))
    db.add(preview)
    db.commit()
    return {"id": preview.id, "steam_id": steam_id, "expires_at": preview.expires_at,
            "items": [{"app_id": game.appid, "name": game.name, "playtime_minutes": game.playtime_forever,
                       "already_imported": str(game.appid) in existing} for game in games]}


@router.post("/integrations/steam/imports", status_code=202, tags=["Steam"])
async def start_import(
    request: Request,
    scenario: Literal["public", "empty", "private", "partial", "timeout"] = "public",
    idempotency_key: str = Header(alias="Idempotency-Key", min_length=8, max_length=100),
    body: SteamImportSelection | None = None,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    selection_digest = digest(json.dumps({"preview_id": str(body.preview_id), "app_ids": sorted(body.app_ids)})) if body else None
    existing = db.scalar(
        select(ImportJob).where(
            ImportJob.user_id == actor.user.id, ImportJob.idempotency_key == idempotency_key
        )
    )
    if existing:
        if existing.selection_digest != selection_digest:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "此请求编号已用于另一组游戏，请重新确认。")
        return job_payload(existing)
    request.app.state.limiter.check(f"import:{actor.user.id}", 6)
    db.refresh(actor.user, with_for_update=True)
    link = db.get(SteamLink, actor.user.id)
    if not link:
        raise AppError(409, "STEAM_NOT_LINKED", "请先关联 Steam")
    if not actor.user.is_demo:
        if scenario != "public":
            raise AppError(422, "DEMO_ONLY_SCENARIO", "真实模式不接受示例场景")
        if not effective_steam_key(db, request.app.state.settings, actor.user.id):
            raise AppError(503, "STEAM_NOT_CONFIGURED", "请先在导入页填写并保存 Steam Web API Key。")
    selected_games = None
    if body:
        if scenario != "public":
            raise AppError(422, "STEAM_SELECTION_INVALID", "勾选导入不能同时使用模拟失败场景。")
        preview = db.scalar(select(SteamImportPreview).where(SteamImportPreview.id == str(body.preview_id), SteamImportPreview.user_id == actor.user.id))
        if not preview or utc(preview.expires_at) <= now():
            raise AppError(410, "STEAM_PREVIEW_EXPIRED", "游戏列表已失效，请重新读取后选择。")
        if preview.link_revision != link.revision or preview.steam_id != link.steam_id:
            raise AppError(409, "STEAM_LINK_CHANGED", "Steam 关联已变化，请重新读取列表。")
        key = "demo" if actor.user.is_demo else effective_steam_key(db, request.app.state.settings, actor.user.id)
        if preview.credential_stamp != preview_credential_stamp(request.app.state.settings, actor.user.id, key):
            raise AppError(409, "STEAM_KEY_CHANGED", "Key 已变化，请重新读取列表。")
        available = {game["appid"]: game for game in preview.games}
        if not set(body.app_ids).issubset(available):
            raise AppError(422, "STEAM_SELECTION_INVALID", "勾选的游戏不在本次 Steam 列表中。")
        selected_games = [SteamGame.model_validate(available[app_id]) for app_id in body.app_ids]
    job = ImportJob(
        user_id=actor.user.id,
        link_revision=link.revision,
        steam_id=link.steam_id,
        idempotency_key=idempotency_key,
        selection_digest=selection_digest,
    )
    db.add(job)
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        existing = db.scalar(
            select(ImportJob).where(
                ImportJob.user_id == actor.user.id, ImportJob.idempotency_key == idempotency_key
            )
        )
        if existing:
            if existing.selection_digest != selection_digest:
                raise AppError(409, "IDEMPOTENCY_CONFLICT", "此请求编号已用于另一组游戏，请重新确认。")
            return job_payload(existing)
        raise AppError(409, "IMPORT_ALREADY_RUNNING", "已有导入任务正在进行") from error
    request.app.state.runtime.spawn(run_import(request.app, job.id, scenario, selected_games))
    return job_payload(job)


@router.get("/integrations/steam/imports/{job_id}", tags=["Steam"])
def import_status(job_id: str, actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    job = db.scalar(select(ImportJob).where(ImportJob.id == job_id, ImportJob.user_id == actor.user.id))
    if not job:
        raise AppError(404, "NOT_FOUND", "找不到导入任务")
    return job_payload(job)
