from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker


def now() -> datetime:
    return datetime.now(timezone.utc)


def uid() -> str:
    return str(uuid4())


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_mode: str = "unified"
    database_url: str = "postgresql+psycopg://elysium:elysium@localhost:5432/elysium"
    public_base_url: str = "http://localhost:5173"
    session_secret: str = ""
    session_hours: int = 24
    secure_cookies: bool = False
    steam_web_api_key: str = ""
    steam_http_timeout_seconds: int = 15
    steam_import_deadline_seconds: int = 60
    recommendation_model_base_url: str = ""
    recommendation_model_api_key: str = ""
    recommendation_model: str = ""
    tavily_api_key: str = ""
    agent_engine: Literal["workflow", "langchain"] = "langchain"
    library_analysis_refresh_days: int = 7
    chat_retention_days: int = 30
    log_retention_days: int = 30
    backup_retention_days: int = 30
    allow_sqlite_for_tests: bool = False
    auto_create_schema: bool = False
    serve_frontend: bool = False
    maintenance_interval_seconds: int = 60
    runtime_dir: Path = Path("runtime")

    def check(self) -> None:
        if self.app_mode not in {"unified", "real", "demo"}:
            raise ValueError("APP_MODE must be unified, real or demo")
        if self.database_url.startswith("sqlite") and not self.allow_sqlite_for_tests:
            raise ValueError("SQLite is only permitted for explicitly isolated tests")
        if not self.session_secret:
            raise ValueError("Set SESSION_SECRET to a random secret of at least 32 characters")
        if len(self.session_secret) < 32:
            raise ValueError("SESSION_SECRET must contain at least 32 characters")
        if self.session_secret.startswith("replace-"):
            raise ValueError("Replace the example SESSION_SECRET before starting")

    def sign(self, value: str) -> str:
        return hmac.new(self.session_secret.encode(), value.encode(), hashlib.sha256).hexdigest()


class AppError(Exception):
    def __init__(self, status: int, code: str, message: str, *, retryable: bool = False, **details: Any):
        self.status, self.code, self.message = status, code, message
        self.retryable, self.details = retryable, details


def unavailable(module: str) -> None:
    raise AppError(501, "MODULE_NOT_IMPLEMENTED", "该模块尚未接入", module=module)


class Database:
    def __init__(self, settings: Settings):
        options: dict[str, Any] = {"pool_pre_ping": True}
        if settings.database_url.startswith("sqlite"):
            options["connect_args"] = {"check_same_thread": False}
        self.engine = create_engine(settings.database_url, **options)
        if settings.database_url.startswith("sqlite"):
            from sqlalchemy import event

            @event.listens_for(self.engine, "connect")
            def enable_foreign_keys(connection, _):
                connection.execute("PRAGMA foreign_keys=ON")

        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def session(self) -> Session:
        return self.sessions()


def token() -> str:
    return secrets.token_urlsafe(32)
