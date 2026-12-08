from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    BigInteger,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from .core import now, uid

JSON_VALUE = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    pass


class Identified:
    id: Mapped[str] = mapped_column(String(36), primary_key=True, default=uid)


class User(Identified, Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(String(64), unique=True)
    password_hash: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(24), default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    ai_context_consent: Mapped[bool] = mapped_column(Boolean, default=False)
    default_retention: Mapped[str] = mapped_column(String(24), default="session")
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))


class AuthSession(Identified, Base):
    __tablename__ = "auth_sessions"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SteamLink(Base):
    __tablename__ = "steam_links"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    steam_id: Mapped[str] = mapped_column(String(20), unique=True)
    revision: Mapped[str] = mapped_column(String(36), default=uid)
    linked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SteamApiCredential(Base):
    __tablename__ = "steam_api_credentials"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    encrypted_key: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class SteamAttempt(Identified, Base):
    __tablename__ = "steam_link_attempts"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    auth_session_id: Mapped[str] = mapped_column(ForeignKey("auth_sessions.id", ondelete="CASCADE"))
    state_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SteamNonce(Base):
    __tablename__ = "steam_assertion_nonces"
    nonce_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GameRef(Identified, Base):
    __tablename__ = "game_refs"
    __table_args__ = (UniqueConstraint("platform", "external_id"),)
    platform: Mapped[str] = mapped_column(String(24), default="manual")
    external_id: Mapped[str | None] = mapped_column(String(40))
    identity_status: Mapped[str] = mapped_column(String(24), default="unmatched")


class LibraryEntry(Identified, Base):
    __tablename__ = "library_entries"
    __table_args__ = (UniqueConstraint("user_id", "game_ref"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    game_ref: Mapped[str] = mapped_column(ForeignKey("game_refs.id"))
    display_name: Mapped[str] = mapped_column(String(200))
    name_overridden: Mapped[bool] = mapped_column(Boolean, default=False)
    ownership: Mapped[str] = mapped_column(String(24), default="owned")
    hidden: Mapped[bool] = mapped_column(Boolean, default=False)
    archived: Mapped[bool] = mapped_column(Boolean, default=False)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PlatformSnapshot(Base):
    __tablename__ = "platform_snapshots"
    entry_id: Mapped[str] = mapped_column(
        ForeignKey("library_entries.id", ondelete="CASCADE"), primary_key=True
    )
    source_steam_id: Mapped[str] = mapped_column(String(20))
    app_id: Mapped[int] = mapped_column(BigInteger)
    name: Mapped[str] = mapped_column(String(200))
    image_ref: Mapped[str | None] = mapped_column(Text)
    playtime_minutes: Mapped[int] = mapped_column(BigInteger, default=0)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    import_job_id: Mapped[str] = mapped_column(String(36))


class GameFact(Identified, Base):
    __tablename__ = "game_facts"
    entry_id: Mapped[str] = mapped_column(ForeignKey("library_entries.id", ondelete="CASCADE"), index=True)
    fact_type: Mapped[str] = mapped_column(String(64))
    value: Mapped[Any] = mapped_column(JSON_VALUE)
    source_kind: Mapped[str] = mapped_column(String(32))
    source_url: Mapped[str | None] = mapped_column(Text)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    availability: Mapped[str] = mapped_column(String(24), default="available")


class LibraryAnalysis(Base):
    __tablename__ = "library_analyses"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    dirty: Mapped[bool] = mapped_column(Boolean, default=False)
    result: Mapped[dict | None] = mapped_column(JSON_VALUE)
    updated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SteamPlaytimeEstimate(Base):
    __tablename__ = "steam_playtime_estimates"
    app_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    data: Mapped[dict] = mapped_column(JSON_VALUE)
    fetched_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SteamGameMetadata(Base):
    __tablename__ = "steam_game_metadata"
    app_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    status: Mapped[str] = mapped_column(String(24), index=True, default="queued")
    data: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    queued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    fetched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ai_requested_by: Mapped[str | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))


class ImportJob(Identified, Base):
    __tablename__ = "import_jobs"
    __table_args__ = (
        UniqueConstraint("user_id", "idempotency_key"),
        Index(
            "one_active_import",
            "user_id",
            unique=True,
            postgresql_where=text("status in ('queued', 'running')"),
            sqlite_where=text("status in ('queued', 'running')"),
        ),
    )
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    link_revision: Mapped[str] = mapped_column(String(36))
    steam_id: Mapped[str] = mapped_column(String(20))
    idempotency_key: Mapped[str] = mapped_column(String(100))
    selection_digest: Mapped[str | None] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    counts: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SteamImportPreview(Identified, Base):
    __tablename__ = "steam_import_previews"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    steam_id: Mapped[str] = mapped_column(String(20))
    link_revision: Mapped[str] = mapped_column(String(36))
    credential_stamp: Mapped[str] = mapped_column(String(64))
    games: Mapped[list] = mapped_column(JSON_VALUE)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)


class ChatSession(Identified, Base):
    __tablename__ = "chat_sessions"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    auth_session_id: Mapped[str | None] = mapped_column(ForeignKey("auth_sessions.id", ondelete="SET NULL"))
    kind: Mapped[str] = mapped_column(String(24))
    game_ref: Mapped[str | None] = mapped_column(ForeignKey("game_refs.id"))
    title: Mapped[str] = mapped_column(String(100), default="新会话")
    state_json: Mapped[dict] = mapped_column(JSON_VALUE, default=dict)
    retention: Mapped[str] = mapped_column(String(24), default="session")
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TaskRequest(Identified, Base):
    __tablename__ = "task_requests"
    __table_args__ = (
        UniqueConstraint("session_id", "client_request_id"),
        Index(
            "one_active_chat_request",
            "session_id",
            unique=True,
            postgresql_where=text("status in ('queued', 'running')"),
            sqlite_where=text("status in ('queued', 'running')"),
        ),
    )
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    client_request_id: Mapped[str] = mapped_column(String(36))
    input_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    last_event_seq: Mapped[int] = mapped_column(Integer, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ChatMessage(Identified, Base):
    __tablename__ = "chat_messages"
    session_id: Mapped[str] = mapped_column(ForeignKey("chat_sessions.id", ondelete="CASCADE"), index=True)
    request_id: Mapped[str] = mapped_column(ForeignKey("task_requests.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))
    content: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TaskResult(Base):
    __tablename__ = "task_results"
    request_id: Mapped[str] = mapped_column(
        ForeignKey("task_requests.id", ondelete="CASCADE"), primary_key=True
    )
    result_kind: Mapped[str] = mapped_column(String(32))
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RecommendationBatch(Identified, Base):
    __tablename__ = "recommendation_batches"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    session_id: Mapped[str | None] = mapped_column(ForeignKey("chat_sessions.id", ondelete="SET NULL"))
    request_id: Mapped[str | None] = mapped_column(
        ForeignKey("task_requests.id", ondelete="SET NULL"), unique=True
    )
    committed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RecommendationItem(Identified, Base):
    __tablename__ = "recommendation_items"
    __table_args__ = (UniqueConstraint("batch_id", "game_ref"), UniqueConstraint("batch_id", "rank"))
    batch_id: Mapped[str] = mapped_column(ForeignKey("recommendation_batches.id", ondelete="CASCADE"))
    game_ref: Mapped[str] = mapped_column(ForeignKey("game_refs.id"))
    rank: Mapped[int] = mapped_column(Integer)
    ownership_at_result: Mapped[str] = mapped_column(String(24))


class SuggestedQueue(Base):
    __tablename__ = "suggested_queues"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    revision: Mapped[int] = mapped_column(Integer, default=0)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class QueueItem(Identified, Base):
    __tablename__ = "suggested_queue_items"
    __table_args__ = (UniqueConstraint("user_id", "game_ref"), UniqueConstraint("user_id", "position"))
    user_id: Mapped[str] = mapped_column(ForeignKey("suggested_queues.user_id", ondelete="CASCADE"))
    game_ref: Mapped[str] = mapped_column(ForeignKey("game_refs.id"))
    position: Mapped[int] = mapped_column(Integer)
    last_batch_id: Mapped[str | None] = mapped_column(
        ForeignKey("recommendation_batches.id", ondelete="SET NULL")
    )


class ExportJob(Identified, Base):
    __tablename__ = "data_export_jobs"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    included_domains: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    payload: Mapped[dict | None] = mapped_column(JSON_VALUE)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class DeletionJob(Identified, Base):
    __tablename__ = "data_deletion_jobs"
    user_id: Mapped[str] = mapped_column(String(36))
    status: Mapped[str] = mapped_column(String(24), default="queued")
    token_hash: Mapped[str] = mapped_column(String(64))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DeletionMarker(Base):
    __tablename__ = "deletion_markers"
    subject_id: Mapped[str] = mapped_column(String(36), primary_key=True)
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RuntimeMetadata(Base):
    __tablename__ = "runtime_metadata"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(String(200))


class PersonalRecordSet(Identified, Base):
    __tablename__ = "personal_record_sets"
    __table_args__ = (UniqueConstraint("user_id", "scope_key"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    scope_key: Mapped[str] = mapped_column(String(36))  # global, or the library entry UUID
    library_entry_id: Mapped[str | None] = mapped_column(ForeignKey("library_entries.id", ondelete="CASCADE"))
    revision: Mapped[int] = mapped_column(Integer, default=0)


class PersonalRecordItem(Identified, Base):
    __tablename__ = "personal_record_items"
    record_set_id: Mapped[str] = mapped_column(ForeignKey("personal_record_sets.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(64))
    value: Mapped[Any] = mapped_column(JSON_VALUE)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    sources: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PersonalRecordChange(Identified, Base):
    __tablename__ = "personal_record_changes"
    record_set_id: Mapped[str] = mapped_column(ForeignKey("personal_record_sets.id", ondelete="CASCADE"), index=True)
    label: Mapped[str] = mapped_column(String(1000))
    before: Mapped[list] = mapped_column(JSON_VALUE)
    after: Mapped[list] = mapped_column(JSON_VALUE)
    undone: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PersonalRecordOperation(Identified, Base):
    __tablename__ = "personal_record_operations"
    __table_args__ = (UniqueConstraint("user_id", "operation_id"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    record_set_id: Mapped[str] = mapped_column(ForeignKey("personal_record_sets.id", ondelete="CASCADE"), index=True)
    operation_id: Mapped[str] = mapped_column(String(36))
    input_digest: Mapped[str] = mapped_column(String(64))
    result: Mapped[dict] = mapped_column(JSON_VALUE)


class PersonalRecordPolicy(Identified, Base):
    __tablename__ = "personal_record_policies"
    __table_args__ = (UniqueConstraint("user_id", "category"),)
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    category: Mapped[str] = mapped_column(String(64))
    mode: Mapped[str] = mapped_column(String(24))
    revision: Mapped[int] = mapped_column(Integer, default=1)


class PersonalRecordProposal(Identified, Base):
    __tablename__ = "personal_record_proposals"
    user_id: Mapped[str] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    record_set_id: Mapped[str] = mapped_column(ForeignKey("personal_record_sets.id", ondelete="CASCADE"), index=True)
    payload: Mapped[dict] = mapped_column(JSON_VALUE)
    input_digest: Mapped[str] = mapped_column(String(64))
    status: Mapped[str] = mapped_column(String(24))
    revision: Mapped[int] = mapped_column(Integer, default=1)
    change_id: Mapped[str | None] = mapped_column(ForeignKey("personal_record_changes.id", ondelete="SET NULL"))
    conflicts: Mapped[list] = mapped_column(JSON_VALUE, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
