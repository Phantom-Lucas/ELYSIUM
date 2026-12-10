"""Stable extension ports. Implementations must never receive a database session."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from ..schemas import (
    AgentEvent, ChangePage, ChangeProposal, PersonalContextResult, PersonalEditResult,
    PersonalPolicies, PersonalPolicy, ProposalOutcome, ProposalPage, ProposalRevision, Turn,
)


@dataclass(frozen=True)
class Subject:
    user_id: str
    auth_session_id: str


class PersonalInfoPort(Protocol):
    available: bool

    async def query_context(
        self, subject: Subject, scope: str, entry_id: str | None, categories: list[str], limit: int = 20
    ) -> PersonalContextResult: ...
    async def edit_items(self, subject: Subject, request: dict) -> PersonalEditResult: ...
    async def propose_update(self, subject: Subject, proposal: ChangeProposal) -> ProposalOutcome: ...
    async def edit_proposal(
        self, subject: Subject, proposal_id: str, request: ProposalRevision
    ) -> ProposalOutcome: ...
    async def review_proposal(
        self, subject: Subject, proposal_id: str, revision: int, decision: str
    ) -> ProposalOutcome: ...
    async def list_proposals(self, subject: Subject, cursor: str | None) -> ProposalPage: ...
    async def get_policy(self, subject: Subject) -> PersonalPolicies: ...
    async def set_policy(self, subject: Subject, request: dict) -> PersonalPolicy: ...
    async def list_changes(self, subject: Subject, cursor: str | None) -> ChangePage: ...
    async def undo_change(self, subject: Subject, change_id: str, request: dict) -> PersonalEditResult: ...
    async def export_user_data(self, subject: Subject, operation_id: str) -> dict: ...
    async def delete_user_data(self, subject: Subject, operation_id: str) -> None: ...
    async def delete_game_record(self, subject: Subject, entry_id: str, operation_id: str) -> None:
        """Permanently remove this entry's personal records/history; idempotent by operation_id."""
        ...
    async def rebind_game_record(
        self, subject: Subject, source_id: str, target_id: str, revision: int
    ) -> None: ...


class ContextTools(Protocol):
    async def query_library(self, query: str = "", limit: int = 20) -> dict: ...
    async def get_game_info(self, game_ref: str) -> dict: ...
    async def list_recommendation_candidates(self) -> list[dict]: ...
    async def steam_candidate(self, app_id: int) -> dict | None: ...
    async def query_library_analysis(self) -> dict: ...
    async def query_personal_context(
        self, scope: str, entry_id: str | None, categories: list[str]
    ) -> PersonalContextResult: ...
    async def propose_personal_update(self, proposal: ChangeProposal) -> ProposalOutcome: ...


@dataclass(frozen=True)
class ExecutionContext:
    subject: Subject
    session_id: str
    request_id: str
    deadline: datetime
    cancelled: asyncio.Event
    tools: ContextTools
    messages: tuple[dict[str, Any], ...]
    task_state: dict[str, Any]
    game_ref: str | None


class RecommendationAgentPort(Protocol):
    available: bool

    def run(self, context: ExecutionContext, request: Turn) -> AsyncIterator[AgentEvent]: ...


class GuideAgentPort(Protocol):
    available: bool

    def run(self, context: ExecutionContext, request: Turn) -> AsyncIterator[AgentEvent]: ...


class EvidenceRetrieverPort(Protocol):
    async def retrieve(
        self, game_ref: str, query: str, restrictions: dict, deadline: datetime
    ) -> list[dict]: ...
