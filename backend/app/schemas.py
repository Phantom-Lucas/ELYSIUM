from __future__ import annotations

import base64
import binascii
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, SecretStr, field_validator, model_validator


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ErrorDetail(Input):
    code: str
    message: str
    retryable: bool = False
    details: dict[str, Any] = Field(default_factory=dict)


class ErrorResponse(Input):
    error: ErrorDetail
    trace_id: str


class Credentials(Input):
    username: str = Field(min_length=3, max_length=64, pattern=r"^[\w.-]+$")
    password: str = Field(min_length=10, max_length=128)


class AccountSettings(Input):
    ai_context_consent: bool
    default_retention: Literal["session", "saved_30d"]


class UserResponse(Input):
    id: str
    username: str
    mode: Literal["demo", "real"] = Field(description="由服务端账号身份决定，客户端不能修改。")
    settings: AccountSettings


class SettingsUpdate(Input):
    ai_context_consent: bool | None = None
    default_retention: Literal["session", "saved_30d"] | None = None


class SteamKeyInput(Input):
    api_key: SecretStr = Field(
        min_length=16, max_length=128,
        description="本人 Steam Web API Key；仅写入，不返回原文。保存即生效。",
    )

    @field_validator("api_key")
    @classmethod
    def valid_api_key(cls, value):
        raw = value.get_secret_value()
        if not raw.isascii() or not raw.isalnum():
            raise ValueError("Key 只能包含英文字母和数字，请从 Steam 官方页面完整复制。")
        return value


class SteamKeyStatus(Input):
    api_key_configured: bool
    api_key_source: Literal["user", "server"] | None
    api_key_updated_at: datetime | None


class SteamStatus(SteamKeyStatus):
    linked: bool
    steam_id: str | None
    last_success_at: datetime | None
    latest_import: dict[str, Any] | None


class SteamPreviewGame(Input):
    app_id: int
    name: str
    playtime_minutes: int
    already_imported: bool


class SteamPreviewResponse(Input):
    id: str
    steam_id: str
    expires_at: datetime
    items: list[SteamPreviewGame]


class SteamImportSelection(Input):
    preview_id: UUID
    app_ids: list[int] = Field(min_length=1, max_length=20000, description="仅导入这些游戏；必须来自本人的未过期待选列表。")

    @field_validator("app_ids")
    @classmethod
    def valid_app_ids(cls, values):
        if len(set(values)) != len(values) or any(value <= 0 or value > 4294967295 for value in values):
            raise ValueError("请选择有效且不重复的 Steam AppID。")
        return values


class GameImageInput(Input):
    background_image: str | None = Field(
        default=None, max_length=6990540,
        description="PNG/JPEG/WebP data URI，文件最多 5 MiB；空字符串清除自定义图片，null 或省略不修改。用作封面与详情背景。",
    )

    @field_validator("background_image")
    @classmethod
    def valid_background_image(cls, value):
        if not value:
            return value
        header, separator, encoded = value.partition(",")
        if not separator or header not in {
            "data:image/png;base64", "data:image/jpeg;base64", "data:image/webp;base64"
        }:
            raise ValueError("请选择 PNG、JPEG 或 WebP 图片")
        try:
            image = base64.b64decode(encoded, validate=True)
        except (binascii.Error, ValueError) as error:
            raise ValueError("图片编码无效") from error
        if len(image) > 5242880:
            raise ValueError("图片不能超过 5 MiB")
        valid = (
            header == "data:image/png;base64" and image.startswith(b"\x89PNG\r\n\x1a\n")
            or header == "data:image/jpeg;base64" and image.startswith(b"\xff\xd8\xff")
            or header == "data:image/webp;base64" and image.startswith(b"RIFF") and image[8:12] == b"WEBP"
        )
        if not valid:
            raise ValueError("图片格式与文件内容不匹配")
        return value


class LibraryCreate(GameImageInput):
    display_name: str = Field(min_length=1, max_length=200)
    ownership: Literal["owned", "not_owned", "unknown"] = "owned"
    steam_app_id: int | None = Field(default=None, gt=0, le=4294967295)
    tags: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=8000)
    manual_playtime_minutes: int | None = Field(default=None, ge=0, le=525600000)


class LibraryUpdate(GameImageInput):
    expected_revision: int = Field(gt=0)
    display_name: str | None = Field(default=None, min_length=1, max_length=200)
    ownership: Literal["owned", "not_owned", "unknown"] | None = None
    hidden: bool | None = None
    archived: bool | None = None
    tags: str | None = Field(default=None, max_length=2000)
    note: str | None = Field(default=None, max_length=8000)
    manual_playtime_minutes: int | None = Field(default=None, ge=0, le=525600000)


class ResolveGame(Input):
    expected_revision: int = Field(gt=0)
    steam_app_id: int = Field(gt=0, le=4294967295)


class ChatCreate(Input):
    kind: Literal["recommendation", "guide"]
    game_ref: UUID | None = None
    retention: Literal["session", "saved_30d"] | None = None

    @model_validator(mode="after")
    def guide_requires_game(self):
        if self.kind == "guide" and self.game_ref is None:
            raise ValueError("攻略会话必须选择游戏")
        return self


class ChatUpdate(Input):
    expected_revision: int = Field(gt=0)
    title: str | None = Field(default=None, min_length=1, max_length=100)
    retention: Literal["session", "saved_30d"] | None = None


class RecommendationConditions(Input):
    scope: Literal["library_only", "allow_outside"] = "library_only"
    available_minutes: int | None = Field(default=None, gt=0, le=10080)
    energy: Literal["low", "medium", "high"] | None = None
    experience: list[str] = Field(default_factory=list, max_length=10)


class Turn(Input):
    client_request_id: UUID
    message: str = Field(min_length=1, max_length=8000)
    action: Literal[
        "recommend", "replace", "compare", "explain", "feedback", "ask", "deepen", "expand_existing"
    ]
    conditions: RecommendationConditions | None = None
    help_depth: Literal["hint", "detailed", "solution"] | None = None
    spoiler_scope: Literal["current_progress", "current_game", "unrestricted"] | None = None
    game_version: str | None = Field(default=None, max_length=120)
    background: str | None = Field(default=None, max_length=2000)
    use_personal_record: bool | None = None
    feedback: dict[str, Any] | None = None
    replace_active: bool = False


class EvidenceRef(Input):
    source_id: str
    kind: Literal["platform", "user", "web", "inference"]
    url: HttpUrl | None = None
    excerpt: str = Field(default="", max_length=4000)
    retrieved_at: datetime
    applicability: str = ""


class RecommendationCardCopy(Input):
    gameplay: str | None = Field(default=None, min_length=1, max_length=300)
    match: str = Field(min_length=1, max_length=240)
    caution: str | None = Field(default=None, min_length=1, max_length=60)


class Candidate(Input):
    game_ref: UUID
    rank: int = Field(ge=1, le=3)
    ownership: Literal["owned", "not_owned", "unknown"]
    title: str = Field(min_length=1, max_length=200)
    steam_app_id: int | None = Field(default=None, gt=0, le=4294967295)
    fit: Literal["direct", "partial"] | None = None
    reason: str = Field(min_length=1, max_length=4000)
    limitations: list[str] = Field(default_factory=list)
    evidence: list[EvidenceRef] = Field(default_factory=list)
    card_copy: RecommendationCardCopy | None = None


GuideBasis = Literal["source", "game_knowledge", "practical_tip"]


class GuideStep(Input):
    text: str = Field(min_length=1, max_length=1200)
    source_ids: list[str] = Field(max_length=3)
    basis: GuideBasis = "source"

    @model_validator(mode="after")
    def check_basis(self):
        if bool(self.source_ids) != (self.basis == "source"):
            raise ValueError("标为查证的攻略步骤须关联来源，游戏常识和玩法建议须单独标记")
        return self


class GuideAnswer(Input):
    steps: list[GuideStep] = Field(min_length=1, max_length=6)
    answer_type: Literal["steps", "overview"] = "steps"
    depth: Literal["hint", "detailed", "solution"]
    spoiler_scope: Literal["current_progress", "current_game", "unrestricted"]
    game_version: str | None
    mode: str | None
    partial: bool = False
    partial_reason: str | None = Field(default=None, max_length=650)


class PersonalUpdateNotice(Input):
    target: Literal["global", "game"]
    categories: list[str] = Field(min_length=1, max_length=8)
    status: Literal["pending_review", "applied", "conflict", "unavailable"]
    proposal_id: UUID | None = None


class AgentResult(Input):
    kind: Literal["clarification", "answer", "recommendation_batch"]
    content: str = Field(min_length=1, max_length=50000)
    batch_id: UUID | None = None
    candidates: list[Candidate] = Field(default_factory=list, max_length=3)
    evidence: list[EvidenceRef] = Field(default_factory=list)
    guide: GuideAnswer | None = None
    personal_updates: list[PersonalUpdateNotice] = Field(default_factory=list, max_length=3)
    state_patch: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def check_batch(self):
        if self.kind == "recommendation_batch":
            if not self.batch_id or not self.candidates:
                raise ValueError("新批次必须具有批次编号和候选")
            if len({c.game_ref for c in self.candidates}) != len(self.candidates):
                raise ValueError("候选不可重复")
            if [c.rank for c in self.candidates] != list(range(1, len(self.candidates) + 1)):
                raise ValueError("候选顺序必须连续")
        elif self.candidates or self.batch_id:
            raise ValueError("只有新推荐批次可附带候选")
        if self.guide:
            sources = {source.source_id for source in self.evidence if source.kind == "web" and source.url}
            if self.kind != "answer" or any(
                not set(step.source_ids).issubset(sources) for step in self.guide.steps
            ):
                raise ValueError("攻略步骤须关联本轮已核对的网页来源")
        return self


class AgentEvent(Input):
    type: Literal["status", "result", "personal_update_status", "error"]
    data: dict[str, Any]


class TaskResponse(Input):
    id: UUID
    request_id: UUID
    session_id: UUID
    status: Literal["queued", "running", "awaiting_input", "succeeded", "failed", "cancelled", "superseded", "interrupted"]
    error_code: str | None
    events_url: str


class TaskStatusResponse(TaskResponse):
    result: AgentResult | None
    context_expired: bool


class ConversationMessage(Input):
    id: UUID
    role: Literal["user", "assistant"]
    content: str
    request_id: UUID
    created_at: datetime
    personal_updates: list[PersonalUpdateNotice] = Field(default_factory=list)


class MessagePage(Input):
    items: list[ConversationMessage]
    next_cursor: str | None


class PersonalItem(Input):
    item_id: UUID
    scope: Literal["global", "game"]
    category: str = Field(min_length=1, max_length=64)
    value: Any
    revision: int = Field(ge=1)
    locked: bool
    library_entry_id: UUID | None = None
    sources: list[EvidenceRef] = Field(default_factory=list)
    updated_at: datetime

    @model_validator(mode="after")
    def game_has_target(self):
        if self.scope == "game" and self.library_entry_id is None:
            raise ValueError("游戏条目必须指定 library_entry_id")
        return self


class PersonalContextResult(Input):
    availability: Literal["available", "empty", "unavailable", "not_implemented"]
    items: list[PersonalItem] = Field(default_factory=list)
    revision: int | None = None
    reason: str | None = None


class ChangeOperation(Input):
    operation_id: UUID
    op: Literal["add", "replace", "remove"]
    item_id: UUID | None = None
    temporary_id: str | None = None
    category: str | None = Field(default=None, min_length=1, max_length=64)
    before: Any = None
    after: Any = None

    @model_validator(mode="after")
    def has_identity(self):
        if self.op in {"replace", "remove"} and self.item_id is None:
            raise ValueError("修改和删除必须指定 item_id")
        if self.op == "add" and self.item_id is None and not self.temporary_id:
            raise ValueError("新条目必须指定条目标识或临时标识")
        return self


class ChangeProposal(Input):
    proposal_id: UUID
    target: Literal["global", "game"]
    library_entry_id: UUID | None = None
    base_revision: int = Field(ge=0)
    proposal_revision: int = Field(ge=1)
    operations: list[ChangeOperation] = Field(min_length=1, max_length=50)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)

    @model_validator(mode="after")
    def valid_operations(self):
        if self.target == "game" and self.library_entry_id is None:
            raise ValueError("游戏提案必须指定 library_entry_id")
        if len({operation.operation_id for operation in self.operations}) != len(self.operations):
            raise ValueError("操作编号不可重复")
        return self


class ReviewProposal(Input):
    proposal_revision: int = Field(ge=1)
    decision: Literal["accept", "reject"]


class ProposalRevision(Input):
    proposal_revision: int = Field(ge=1)
    operations: list[ChangeOperation] = Field(min_length=1, max_length=50)

    @model_validator(mode="after")
    def unique_operations(self):
        if len({operation.operation_id for operation in self.operations}) != len(self.operations):
            raise ValueError("操作编号不可重复")
        return self


class ProposalOutcome(Input):
    proposal_id: UUID
    status: Literal[
        "pending_review", "applied", "rejected", "conflict", "manual_required", "duplicate", "not_implemented"
    ]
    proposal_revision: int
    change_id: UUID | None = None
    conflicts: list[dict[str, Any]] = Field(default_factory=list)


class PersonalEdit(Input):
    operation_id: UUID
    scope: Literal["global", "game"] = "global"
    library_entry_id: UUID | None = None
    expected_revision: int = Field(ge=0)
    category: str | None = Field(default=None, min_length=1, max_length=64)
    value: Any = None

    @model_validator(mode="after")
    def game_has_target(self):
        if self.scope == "game" and self.library_entry_id is None:
            raise ValueError("游戏记录必须指定 library_entry_id")
        return self


class PersonalEditResult(Input):
    status: Literal["applied", "duplicate"] = "applied"
    revision: int = Field(ge=0)
    item: PersonalItem | None = None
    change_id: UUID | None = None


class PersonalPolicy(Input):
    category: str = Field(min_length=1, max_length=64)
    mode: Literal["manual", "review", "automatic", "per_category"]
    revision: int = Field(ge=0)


class PersonalPolicies(Input):
    items: list[PersonalPolicy] = Field(default_factory=list)


class PersonalProposal(ChangeProposal):
    status: Literal["pending_review", "applied", "rejected", "conflict", "manual_required"]


class ProposalPage(Input):
    items: list[PersonalProposal] = Field(default_factory=list)
    next_cursor: str | None = None


class PersonalChange(Input):
    change_id: UUID
    target: Literal["global", "game"]
    library_entry_id: UUID | None = None
    revision: int = Field(ge=1)
    label: str = Field(min_length=1, max_length=1000)
    undone: bool = False
    created_at: datetime


class ChangePage(Input):
    items: list[PersonalChange] = Field(default_factory=list)
    next_cursor: str | None = None


class LockUpdate(Input):
    expected_revision: int = Field(ge=1)
    locked: bool


class PolicyUpdate(Input):
    category: str = Field(min_length=1, max_length=64)
    mode: Literal["manual", "review", "automatic", "per_category"]
    expected_revision: int = Field(ge=0)

    @model_validator(mode="after")
    def category_mode(self):
        if self.mode == "per_category" and self.category != "*":
            raise ValueError("per_category 仅用于整体管理模式，category 必须为 *")
        return self


class DeleteAccount(Input):
    password: str = Field(min_length=1, max_length=128)
