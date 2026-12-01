from __future__ import annotations

import hmac
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import Depends, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from .core import AppError, digest, now
from .integrations.contracts import Subject
from .models import AuthSession, LibraryEntry, User

password_hasher = PasswordHasher()
COOKIE = "elysium_session"
CSRF_COOKIE = "elysium_csrf"


def utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value


def verify_password(encoded: str, password: str) -> bool:
    try:
        return password_hasher.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def db_session(request: Request):
    with request.app.state.db.session() as session:
        session.info["personal_info_available"] = request.app.state.providers.personal_info.available
        try:
            yield session
        except BaseException:
            session.rollback()
            raise


@dataclass
class Principal:
    user: User
    session: AuthSession

    @property
    def subject(self) -> Subject:
        return Subject(self.user.id, self.session.id)


def principal(request: Request, db: Session = Depends(db_session)) -> Principal:
    raw = request.cookies.get(COOKIE, "")
    auth = db.scalar(select(AuthSession).where(AuthSession.token_hash == digest(raw))) if raw else None
    if auth is None or utc(auth.expires_at) <= now():
        raise AppError(401, "UNAUTHENTICATED", "请先登录")
    user = db.get(User, auth.user_id)
    if user is None or user.status != "active":
        raise AppError(401, "ACCOUNT_UNAVAILABLE", "账户不可用")
    return Principal(user, auth)


def owned_entry(db: Session, user_id: str, entry_id: str, *, lock=False) -> LibraryEntry:
    statement = select(LibraryEntry).where(LibraryEntry.id == entry_id, LibraryEntry.user_id == user_id)
    if lock:
        statement = statement.with_for_update()
    entry = db.scalar(statement)
    if entry is None:
        raise AppError(404, "NOT_FOUND", "找不到该游戏")
    return entry


class RateLimiter:
    def __init__(self):
        self.entries: dict[str, deque] = defaultdict(deque)
        self.lock = Lock()

    def check(self, key: str, limit: int, window: int = 60) -> None:
        moment = time.monotonic()
        with self.lock:
            for stale in [
                k for k, values in self.entries.items() if not values or values[-1] < moment - 3600
            ]:
                self.entries.pop(stale, None)
            values = self.entries[key]
            while values and values[0] < moment - window:
                values.popleft()
            if len(values) >= limit:
                raise AppError(429, "RATE_LIMITED", "操作较频繁，请稍后再试", retryable=True)
            values.append(moment)


def check_revision(actual: int, expected: int) -> None:
    if actual != expected:
        raise AppError(409, "REVISION_CONFLICT", "记录已更新，请刷新后比较", revision=actual)


def validate_csrf(request: Request) -> None:
    settings = request.app.state.settings
    value = request.headers.get("X-CSRF-Token", "")
    if not value or not hmac.compare_digest(value, request.cookies.get(CSRF_COOKIE, "")):
        raise AppError(403, "CSRF_FAILED", "请求校验失败，请刷新页面")
    try:
        nonce, timestamp, signature = value.split(".")
        expected = settings.sign(f"{nonce}.{timestamp}.{request.cookies.get(COOKIE, '')}")
        valid_time = 0 <= time.time() - int(timestamp) <= 3600
    except (ValueError, TypeError):
        valid_time, signature, expected = False, "", "-"
    if not valid_time or not hmac.compare_digest(signature, expected):
        raise AppError(403, "CSRF_FAILED", "请求校验已过期，请刷新页面")
    origin = request.headers.get("origin")
    if origin and origin.rstrip("/") != settings.public_base_url.rstrip("/"):
        raise AppError(403, "ORIGIN_REJECTED", "请求来源无效")
