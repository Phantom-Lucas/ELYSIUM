from __future__ import annotations

import asyncio
import hmac
import json
import os
from datetime import timedelta

from fastapi import APIRouter, Depends, Header, Request
from fastapi.encoders import jsonable_encoder
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .conversations import remove_chat
from .core import AppError, digest, now, token
from .integrations.contracts import Subject
from .models import (
    AuthSession,
    ChatMessage,
    ChatSession,
    DeletionJob,
    DeletionMarker,
    ExportJob,
    GameFact,
    ImportJob,
    LibraryAnalysis,
    LibraryEntry,
    PlatformSnapshot,
    QueueItem,
    RecommendationBatch,
    RecommendationItem,
    SteamAttempt,
    SteamImportPreview,
    SteamLink,
    SteamNonce,
    TaskRequest,
    TaskResult,
    User,
)
from .schemas import DeleteAccount
from .security import COOKIE, CSRF_COOKIE, Principal, db_session, principal, utc, verify_password

router = APIRouter()


def append_deletion_journal(app, user_id: str, job_id: str):
    directory = app.state.settings.runtime_dir
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = directory / "deletions.jsonl"
    item = {
        "user_id": user_id,
        "job_id": job_id,
        "requested_at": now().isoformat(),
        "expires_at": (now() + timedelta(days=app.state.settings.backup_retention_days)).isoformat(),
    }
    descriptor = os.open(path, os.O_CREAT | os.O_WRONLY | os.O_APPEND, 0o600)
    with os.fdopen(descriptor, "a", encoding="utf-8") as output:
        output.write(json.dumps(item) + "\n")
        output.flush()
        os.fsync(output.fileno())


def replay_deletion_journal(app, db):
    """The independent runtime volume must accompany a restored database before startup."""
    path = app.state.settings.runtime_dir / "deletions.jsonl"
    if not path.exists():
        return
    current_lines = []
    all_lines = path.read_text(encoding="utf-8").splitlines()
    for line in all_lines:
        if not line.strip():
            continue
        item = json.loads(line)
        from datetime import datetime

        if datetime.fromisoformat(item["expires_at"]) <= now():
            continue
        current_lines.append(line)
        user = db.get(User, item["user_id"])
        if not user:
            continue
        user.status = "deleting"
        db.execute(delete(AuthSession).where(AuthSession.user_id == user.id))
        job = db.get(DeletionJob, item["job_id"])
        if job is None:
            db.add(DeletionJob(id=item["job_id"], user_id=user.id, token_hash=digest(token())))
        elif job.status == "completed":
            job.status = "queued"
    if len(current_lines) != len(all_lines):
        temporary = path.with_suffix(".tmp")
        descriptor = os.open(temporary, os.O_CREAT | os.O_WRONLY | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            output.write("".join(line + "\n" for line in current_lines))
            output.flush()
            os.fsync(output.fileno())
        os.replace(temporary, path)


def record(row, exclude=()):
    return jsonable_encoder(
        {
            column.name: getattr(row, column.name)
            for column in row.__table__.columns
            if column.name not in exclude
        }
    )


async def create_export(app, subject: Subject, job_id: str):
    try:
        provider = app.state.providers.personal_info
        personal = await provider.export_user_data(subject, job_id) if provider.available else None
        with app.state.db.session() as db:
            job = db.get(ExportJob, job_id)
            user = db.scalar(select(User).where(User.id == subject.user_id).with_for_update())
            if not job or not user or user.status != "active":
                return
            entries = db.scalars(select(LibraryEntry).where(LibraryEntry.user_id == user.id)).all()
            entry_ids = [entry.id for entry in entries]
            chats = db.scalars(
                select(ChatSession).where(
                    ChatSession.user_id == user.id,
                    ChatSession.retention == "saved_30d",
                    ChatSession.expires_at > now(),
                )
            ).all()
            chat_ids = [chat.id for chat in chats]
            analysis = db.get(LibraryAnalysis, user.id)
            payload = {
                "exported_at": now().isoformat(),
                "user": record(user, ("password_hash",)),
                "library": [record(entry) for entry in entries],
                "library_analysis": analysis.result if analysis else None,
                "platform_data": [
                    record(row)
                    for row in db.scalars(
                        select(PlatformSnapshot).where(PlatformSnapshot.entry_id.in_(entry_ids))
                    )
                ],
                "saved_chats": [record(row) for row in chats],
                "messages": [
                    record(row)
                    for row in db.scalars(select(ChatMessage).where(ChatMessage.session_id.in_(chat_ids)))
                ],
                "queue": [
                    record(row) for row in db.scalars(select(QueueItem).where(QueueItem.user_id == user.id))
                ],
                "personal_info": {
                    "availability": "available" if provider.available else "not_implemented",
                    "data": personal,
                },
            }
            link = db.get(SteamLink, user.id)
            payload["steam_link"] = record(link) if link else None
            payload["imports"] = [
                record(row) for row in db.scalars(select(ImportJob).where(ImportJob.user_id == user.id))
            ]
            payload["game_facts"] = [
                record(row) for row in db.scalars(select(GameFact).where(GameFact.entry_id.in_(entry_ids)))
            ]
            payload["results"] = [
                record(row)
                for row in db.scalars(
                    select(TaskResult).join(TaskRequest).where(TaskRequest.session_id.in_(chat_ids))
                )
            ]
            payload["recommendation_batches"] = [
                record(row)
                for row in db.scalars(
                    select(RecommendationBatch).where(RecommendationBatch.user_id == user.id)
                )
            ]
            payload["recommendation_items"] = [
                record(row)
                for row in db.scalars(
                    select(RecommendationItem)
                    .join(RecommendationBatch)
                    .where(RecommendationBatch.user_id == user.id)
                )
            ]
            job.payload, job.status = payload, "succeeded"
            job.included_domains = [
                "account",
                "library",
                "platform_data",
                "saved_chats",
                "messages",
                "queue",
                "steam_link",
                "imports",
                "game_facts",
                "results",
                "recommendation_batches",
                "recommendation_items",
            ]
            if provider.available:
                job.included_domains = job.included_domains + ["personal_info"]
            db.commit()
    except Exception:
        with app.state.db.session() as db:
            job = db.get(ExportJob, job_id)
            if job:
                job.status = "failed"
                db.commit()


async def delete_account_data(app, job_id: str):
    with app.state.db.session() as db:
        job = db.get(DeletionJob, job_id)
        if not job or job.status == "completed":
            return
        user_id = job.user_id
    try:
        if app.state.providers.personal_info.available:
            await app.state.providers.personal_info.delete_user_data(
                Subject(user_id, "account-deletion"), job_id
            )
        with app.state.db.session() as db:
            job = db.scalar(select(DeletionJob).where(DeletionJob.id == job_id).with_for_update())
            user = db.get(User, user_id)
            if user:
                for chat in db.scalars(select(ChatSession).where(ChatSession.user_id == user_id)).all():
                    ids = list(db.scalars(select(TaskRequest.id).where(TaskRequest.session_id == chat.id)))
                    app.state.runtime.forget_chat(chat.id, ids)
                db.delete(user)
            if not db.get(DeletionMarker, user_id):
                db.add(
                    DeletionMarker(
                        subject_id=user_id,
                        expires_at=now() + timedelta(days=app.state.settings.backup_retention_days),
                    )
                )
            job.status, job.completed_at = "completed", now()
            db.commit()
    except Exception:
        with app.state.db.session() as db:
            job = db.get(DeletionJob, job_id)
            if job:
                job.status = "retrying"
                db.commit()


@router.post("/me/exports", status_code=202, tags=["隐私"])
async def export(request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    request.app.state.limiter.check(f"export:{actor.user.id}", 5, 3600)
    job = ExportJob(user_id=actor.user.id, expires_at=now() + timedelta(hours=1))
    db.add(job)
    db.commit()
    request.app.state.runtime.spawn(create_export(request.app, actor.subject, job.id))
    return {"id": job.id, "status": job.status}


@router.get("/me/exports/{export_id}", tags=["隐私"])
def export_status(
    export_id: str,
    download: bool = False,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    job = db.scalar(
        select(ExportJob).where(
            ExportJob.id == export_id, ExportJob.user_id == actor.user.id, ExportJob.expires_at > now()
        )
    )
    if not job:
        raise AppError(404, "NOT_FOUND", "导出不存在或已过期")
    if download:
        if job.status != "succeeded":
            raise AppError(409, "EXPORT_NOT_READY", "导出尚未完成")
        return JSONResponse(
            job.payload,
            headers={
                "Content-Disposition": 'attachment; filename="elysium-export.json"',
                "Cache-Control": "no-store",
            },
        )
    return {
        "id": job.id,
        "status": job.status,
        "included_domains": job.included_domains,
        "expires_at": job.expires_at.isoformat(),
        "download_url": f"/api/v1/me/exports/{job.id}?download=true" if job.status == "succeeded" else None,
    }


@router.delete("/me", status_code=202, tags=["隐私"])
async def delete_account(
    body: DeleteAccount,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if actor.user.is_demo:
        raise AppError(409, "DEMO_ACCOUNT_PROTECTED", "共享示例账户不可删除；可注册独立测试账户验证删除流程")
    if not verify_password(actor.user.password_hash, body.password):
        raise AppError(401, "INVALID_CREDENTIALS", "密码不正确")
    db.refresh(actor.user, with_for_update=True)
    actor.user.status = "deleting"
    raw = token()
    job = DeletionJob(user_id=actor.user.id, token_hash=digest(raw))
    db.add(job)
    db.flush()
    # Fail the request rather than acknowledge a deletion without its independent recovery record.
    append_deletion_journal(request.app, actor.user.id, job.id)
    ids = select(ChatSession.id).where(ChatSession.user_id == actor.user.id)
    db.execute(
        update(TaskRequest)
        .where(TaskRequest.session_id.in_(ids), TaskRequest.status.in_(["queued", "running"]))
        .values(status="cancelled", finished_at=now())
    )
    db.execute(
        update(ImportJob)
        .where(ImportJob.user_id == actor.user.id, ImportJob.status.in_(["queued", "running"]))
        .values(status="cancelled", finished_at=now())
    )
    db.execute(delete(AuthSession).where(AuthSession.user_id == actor.user.id))
    db.commit()
    request.app.state.runtime.spawn(delete_account_data(request.app, job.id))
    response = JSONResponse({"id": job.id, "status": "queued", "status_token": raw}, status_code=202)
    response.delete_cookie(COOKIE)
    response.delete_cookie(CSRF_COOKIE)
    return response


@router.get("/me/deletion-status", tags=["隐私"])
def deletion_status(job_id: str, authorization: str = Header(default=""), db: Session = Depends(db_session)):
    job = db.get(DeletionJob, job_id)
    raw = authorization.removeprefix("Bearer ")
    if (
        not job
        or not hmac.compare_digest(job.token_hash, digest(raw))
        or utc(job.requested_at) < now() - timedelta(days=7)
    ):
        raise AppError(404, "NOT_FOUND", "找不到该删除任务")
    return {
        "id": job.id,
        "status": job.status,
        "completed_at": job.completed_at.isoformat() if job.completed_at else None,
    }


async def maintenance(app):
    from .observability import prune_old_logs

    prune_old_logs(app.state.settings)
    with app.state.db.session() as db:
        replay_deletion_journal(app, db)
        # A restored profile provider must also receive its idempotent cleanup operation.
        for marker in db.scalars(select(DeletionMarker).where(DeletionMarker.expires_at > now())):
            user = db.get(User, marker.subject_id)
            if user:
                user.status = "deleting"
                if not db.scalar(
                    select(DeletionJob).where(
                        DeletionJob.user_id == user.id, DeletionJob.status.in_(["queued", "retrying"])
                    )
                ):
                    db.add(DeletionJob(user_id=user.id, token_hash=digest(token())))
        for chat in db.scalars(select(ChatSession).where(ChatSession.expires_at <= now())).all():
            remove_chat(app, db, chat)
        expired_auth = list(db.scalars(select(AuthSession.id).where(AuthSession.expires_at <= now())))
        for chat in db.scalars(
            select(ChatSession).where(ChatSession.retention == "session", or_auth_expired(expired_auth))
        ).all():
            remove_chat(app, db, chat)
        db.execute(delete(AuthSession).where(AuthSession.id.in_(expired_auth)))
        db.execute(delete(ExportJob).where(ExportJob.expires_at <= now()))
        db.execute(delete(SteamAttempt).where(SteamAttempt.expires_at <= now()))
        db.execute(delete(SteamNonce).where(SteamNonce.expires_at <= now()))
        db.execute(delete(SteamImportPreview).where(SteamImportPreview.expires_at <= now()))
        referenced_batches = select(QueueItem.last_batch_id).where(QueueItem.last_batch_id.is_not(None))
        db.execute(
            delete(RecommendationBatch).where(
                RecommendationBatch.session_id.is_(None), RecommendationBatch.id.not_in(referenced_batches)
            )
        )
        db.execute(delete(DeletionMarker).where(DeletionMarker.expires_at <= now()))
        db.execute(
            delete(DeletionJob).where(
                DeletionJob.requested_at < now() - timedelta(days=30), DeletionJob.status == "completed"
            )
        )
        db.commit()
        pending = list(
            db.scalars(select(DeletionJob.id).where(DeletionJob.status.in_(["queued", "retrying"])))
        )
    for job_id in pending:
        await delete_account_data(app, job_id)


def or_auth_expired(expired_auth):
    from sqlalchemy import or_

    return or_(ChatSession.auth_session_id.is_(None), ChatSession.auth_session_id.in_(expired_auth))


async def maintenance_loop(app):
    while True:
        await asyncio.sleep(app.state.settings.maintenance_interval_seconds)
        try:
            await maintenance(app)
        except Exception:
            app.state.event_logger.error("maintenance_failed")
