from __future__ import annotations

import time
from datetime import timedelta

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .core import AppError, digest, now, token
from .models import AuthSession, ChatSession, LibraryAnalysis, SuggestedQueue, TaskRequest, User
from .schemas import Credentials, SettingsUpdate, UserResponse
from .security import COOKIE, CSRF_COOKIE, Principal, db_session, password_hasher, principal, verify_password

router = APIRouter()


def user_payload(user):
    return {
        "id": user.id,
        "username": user.username,
        "mode": "demo" if user.is_demo else "real",
        "settings": {
            "ai_context_consent": user.ai_context_consent,
            "default_retention": user.default_retention,
        },
    }


def login_session(request, response, db, user):
    raw = token()
    db.add(
        AuthSession(
            user_id=user.id,
            token_hash=digest(raw),
            expires_at=now() + timedelta(hours=request.app.state.settings.session_hours),
        )
    )
    db.commit()
    response.set_cookie(
        COOKIE,
        raw,
        httponly=True,
        secure=request.app.state.settings.secure_cookies,
        samesite="lax",
        max_age=request.app.state.settings.session_hours * 3600,
    )
    response.delete_cookie(CSRF_COOKIE)
    return user_payload(user)


@router.get("/auth/csrf", tags=["账户"])
def csrf(request: Request, response: Response):
    nonce, timestamp = token(), str(int(time.time()))
    signature = request.app.state.settings.sign(f"{nonce}.{timestamp}.{request.cookies.get(COOKIE, '')}")
    value = f"{nonce}.{timestamp}.{signature}"
    response.set_cookie(
        CSRF_COOKIE,
        value,
        httponly=True,
        secure=request.app.state.settings.secure_cookies,
        samesite="lax",
        max_age=3600,
    )
    response.headers["Cache-Control"] = "no-store"
    return {"csrf_token": value}


@router.post("/auth/register", status_code=201, tags=["账户"], response_model=UserResponse)
def register(body: Credentials, request: Request, response: Response, db: Session = Depends(db_session)):
    request.app.state.limiter.check(f"register:{request.client.host}", 5, 3600)
    user = User(username=body.username.strip().casefold(), password_hash=password_hasher.hash(body.password))
    db.add(user)
    try:
        db.flush()
        db.add(SuggestedQueue(user_id=user.id))
        db.commit()
    except IntegrityError as error:
        raise AppError(409, "USERNAME_TAKEN", "该用户名已被使用") from error
    return login_session(request, response, db, user)


@router.post("/auth/login", tags=["账户"], response_model=UserResponse)
def login(body: Credentials, request: Request, response: Response, db: Session = Depends(db_session)):
    request.app.state.limiter.check(f"login:{request.client.host}", 12)
    user = db.scalar(select(User).where(User.username == body.username.casefold()))
    # Perform a real hash verification even for an unknown username.
    encoded = user.password_hash if user else request.app.state.dummy_password_hash
    if not verify_password(encoded, body.password) or not user or user.status != "active":
        raise AppError(401, "INVALID_CREDENTIALS", "用户名或密码不正确")
    return login_session(request, response, db, user)


@router.post("/auth/demo", tags=["账户"], response_model=UserResponse)
def demo_login(request: Request, response: Response, db: Session = Depends(db_session)):
    if request.app.state.settings.app_mode not in {"unified", "demo"}:
        raise AppError(404, "NOT_FOUND", "找不到该功能")
    request.app.state.limiter.check(f"demo:{request.client.host}", 10)
    user = db.scalar(select(User).where(User.is_demo.is_(True), User.status == "active"))
    if not user:
        raise AppError(503, "DEMO_UNAVAILABLE", "示例账号暂不可用，请稍后重试。")
    return login_session(request, response, db, user)


@router.post("/auth/logout", status_code=204, tags=["账户"])
def logout(
    request: Request,
    response: Response,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    chats = db.scalars(
        select(ChatSession).where(
            ChatSession.auth_session_id == actor.session.id, ChatSession.retention == "session"
        )
    ).all()
    for chat in chats:
        ids = list(db.scalars(select(TaskRequest.id).where(TaskRequest.session_id == chat.id)))
        request.app.state.runtime.forget_chat(chat.id, ids)
        db.delete(chat)
    db.delete(actor.session)
    db.commit()
    response.delete_cookie(COOKIE)
    response.delete_cookie(CSRF_COOKIE)


@router.get("/me", tags=["账户"], response_model=UserResponse)
def me(actor: Principal = Depends(principal)):
    return user_payload(actor.user)


@router.patch("/me/settings", tags=["账户"], response_model=UserResponse)
def settings(
    body: SettingsUpdate,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    db.refresh(actor.user, with_for_update=True)
    for key, value in body.model_dump(exclude_none=True).items():
        setattr(actor.user, key, value)
    if body.ai_context_consent is False:
        db.execute(
            update(LibraryAnalysis)
            .where(LibraryAnalysis.user_id == actor.user.id, LibraryAnalysis.status.in_(("queued", "running")))
            .values(status="failed", dirty=True, finished_at=now())
        )
        active = db.scalars(
            select(TaskRequest)
            .join(ChatSession)
            .where(ChatSession.user_id == actor.user.id, TaskRequest.status.in_(["queued", "running"]))
        ).all()
        for task in active:
            task.status, task.finished_at = "cancelled", now()
            request.app.state.runtime.cancel(task.id)
    db.commit()
    return user_payload(actor.user)
