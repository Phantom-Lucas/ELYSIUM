from __future__ import annotations

import asyncio
import json
import logging
from collections import defaultdict, deque
from datetime import datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError

from .core import AppError, now, uid
from .integrations.contracts import ExecutionContext, Subject
from .integrations.profile_extraction import ProfileExtractor
from .library_analysis import steam_app_id
from .models import (
    ChatMessage,
    ChatSession,
    GameRef,
    LibraryEntry,
    PersonalRecordPolicy,
    QueueItem,
    RecommendationBatch,
    RecommendationItem,
    SuggestedQueue,
    TaskRequest,
    TaskResult,
    User,
)
from .personal_claims import reviewed_claims
from .personal_records import StoredPersonalInfo
from .profile_fields import FREE_NOTE, GAME_CATEGORIES, GLOBAL_CATEGORIES, GUIDE_HELP, profile_categories
from .schemas import AgentEvent, AgentResult, PersonalContextResult, PersonalUpdateNotice, Turn
from .security import utc
from .steam import game_reference

ACTIVE = {"queued", "running"}
logger = logging.getLogger(__name__)
PROFILE_GRACE_SECONDS = 1.0
BUTTON_MESSAGES = {
    ("feedback", "我试过了，仍然无效，请帮我调整"),
    ("replace", "换一批，保留当前条件"),
    ("compare", "比较一下这几款游戏"),
}


def extraction_policy(db, user_id: str, kind: str) -> tuple[bool, bool]:
    policies = dict(db.execute(select(PersonalRecordPolicy.category, PersonalRecordPolicy.mode).where(
        PersonalRecordPolicy.user_id == user_id,
    )).all())
    master = policies.get("*", "manual")
    if master != "per_category":
        enabled = master in {"review", "automatic"}
        return enabled, enabled
    fields = GLOBAL_CATEGORIES if kind == "recommendation" else [*GAME_CATEGORIES, GUIDE_HELP]
    active = {k for k in profile_categories([*fields, FREE_NOTE]) if policies.get(k) in {"review", "automatic"}}
    return bool(active), FREE_NOTE in active


def get_chat(db, subject: Subject, session_id: str, *, lock=False) -> ChatSession:
    statement = select(ChatSession).where(
        ChatSession.id == session_id, ChatSession.user_id == subject.user_id
    )
    if lock:
        statement = statement.with_for_update()
    chat = db.scalar(statement)
    if (
        not chat
        or utc(chat.expires_at) <= now()
        or chat.retention == "session"
        and chat.auth_session_id != subject.auth_session_id
    ):
        raise AppError(404, "NOT_FOUND", "找不到该会话")
    return chat


def get_request(db, subject: Subject, request_id: str, *, lock=False):
    statement = select(TaskRequest).where(TaskRequest.id == request_id)
    if lock:
        statement = statement.with_for_update()
    request = db.scalar(statement)
    if not request:
        raise AppError(404, "NOT_FOUND", "找不到该请求")
    chat = get_chat(db, subject, request.session_id)
    return request, chat


def serialize_message(message):
    return {
        "id": message.id,
        "role": message.role,
        "content": message.content,
        "request_id": message.request_id,
        "created_at": message.created_at.isoformat(),
    }


class Runtime:
    def __init__(self):
        self.messages: dict[str, list[dict]] = defaultdict(list)
        self.states: dict[str, dict] = defaultdict(dict)
        self.chat_titles: dict[str, str] = {}
        self.results: dict[str, dict] = {}
        self.events: dict[str, deque] = defaultdict(lambda: deque(maxlen=100))
        self.sequences: dict[str, int] = defaultdict(int)
        self.signals: dict[str, asyncio.Event] = {}
        self.extractions: dict[str, asyncio.Task] = {}
        self.running: set[asyncio.Task] = set()
        self.loop = None

    def spawn(self, coroutine):
        task = asyncio.create_task(coroutine)
        self.running.add(task)
        task.add_done_callback(self.running.discard)

    def emit(self, request_id: str, event_type: str, data: dict):
        self.sequences[request_id] += 1
        event = {
            "event_id": self.sequences[request_id],
            "request_id": request_id,
            "type": event_type,
            "data": data,
        }
        self.events[request_id].append(event)
        return event

    def cancel(self, request_id: str):
        extraction = self.extractions.get(request_id)
        if extraction:
            extraction.get_loop().call_soon_threadsafe(extraction.cancel)
        signal = self.signals.get(request_id)
        if signal:
            if self.loop:
                self.loop.call_soon_threadsafe(signal.set)
            else:
                signal.set()

    def forget_chat(self, chat_id: str, request_ids: list[str]):
        self.messages.pop(chat_id, None)
        self.states.pop(chat_id, None)
        self.chat_titles.pop(chat_id, None)
        for request_id in request_ids:
            self.cancel(request_id)
            self.results.pop(request_id, None)
            self.events.pop(request_id, None)
            self.sequences.pop(request_id, None)

    async def stop(self):
        for signal in self.signals.values():
            signal.set()
        for task in list(self.running):
            task.cancel()
        await asyncio.gather(*list(self.running), return_exceptions=True)


def commit_batch(db, user_id: str, request: TaskRequest, result: AgentResult, state: dict) -> str:
    if result.kind != "recommendation_batch":
        return ""
    batch_id = str(result.batch_id)
    previous = db.get(RecommendationBatch, batch_id)
    if previous:
        if previous.user_id == user_id and previous.request_id == request.id:
            return previous.id
        raise AppError(409, "BATCH_ID_CONFLICT", "推荐批次编号已被使用")
    queue = db.scalar(select(SuggestedQueue).where(SuggestedQueue.user_id == user_id).with_for_update())
    if queue is None:
        raise AppError(409, "QUEUE_UNAVAILABLE", "建议队列尚未初始化")
    new_refs = []
    for candidate in result.candidates:
        reference = db.get(GameRef, str(candidate.game_ref))
        if not reference or reference.identity_status != "resolved":
            raise AppError(422, "UNKNOWN_GAME_IDENTITY", "推荐结果包含未确认的游戏标识")
        if candidate.steam_app_id is not None and (
            reference.platform != "steam" or reference.external_id != str(candidate.steam_app_id)
        ):
            raise AppError(422, "UNKNOWN_GAME_IDENTITY", "推荐结果的 Steam AppID 与游戏标识不一致")
        entry = db.scalar(
            select(LibraryEntry).where(LibraryEntry.user_id == user_id, LibraryEntry.game_ref == reference.id)
        )
        actual_owned = bool(entry and entry.ownership == "owned")
        if reference.id in state.get("excluded_game_refs", []):
            raise AppError(422, "CANDIDATE_EXCLUDED", "换一批返回了本会话已经排除的候选")
        if entry and entry.ownership != "unknown" and candidate.ownership != entry.ownership:
            raise AppError(422, "OWNERSHIP_MISMATCH", "推荐结果的拥有状态与游戏库不一致")
        if candidate.ownership == "owned" and not actual_owned:
            raise AppError(422, "OWNERSHIP_MISMATCH", "推荐结果的拥有状态与游戏库不一致")
        hidden = entry and (entry.archived or entry.hidden)
        if state.get("scope", "library_only") == "library_only" and (not actual_owned or hidden):
            raise AppError(422, "OUTSIDE_LIBRARY", "库内推荐包含不符合范围的游戏")
        if hidden:
            raise AppError(422, "CANDIDATE_EXCLUDED", "推荐结果包含已隐藏或归档的游戏")
        if actual_owned:
            new_refs.append(reference.id)
    batch = RecommendationBatch(
        id=batch_id, user_id=user_id, session_id=request.session_id, request_id=request.id
    )
    db.add(batch)
    db.flush()
    for candidate in result.candidates:
        db.add(
            RecommendationItem(
                batch_id=batch.id,
                game_ref=str(candidate.game_ref),
                rank=candidate.rank,
                ownership_at_result=candidate.ownership,
            )
        )
    if not new_refs:
        return batch.id
    old = list(db.scalars(select(QueueItem).where(QueueItem.user_id == user_id).order_by(QueueItem.position)))
    remaining = [(item.game_ref, item.last_batch_id) for item in old if item.game_ref not in new_refs]
    db.execute(delete(QueueItem).where(QueueItem.user_id == user_id))
    db.flush()
    for position, (game_ref, source_batch) in enumerate([(ref, batch.id) for ref in new_refs] + remaining):
        db.add(QueueItem(user_id=user_id, game_ref=game_ref, position=position, last_batch_id=source_batch))
    queue.revision += 1
    queue.updated_at = now()
    return batch.id


class OwnedTools:
    def __init__(self, app, subject: Subject, request_id: str):
        self.app, self.subject, self.request_id = app, subject, request_id
        self.calls = 0

    def check(self):
        self.calls += 1
        if self.calls > 20:
            raise AppError(429, "TOOL_BUDGET_EXCEEDED", "本轮资料查询次数达到上限")
        with self.app.state.db.session() as db:
            request, _ = get_request(db, self.subject, self.request_id)
            user = db.get(User, self.subject.user_id)
            if request.status not in ACTIVE or not user or user.status != "active":
                raise AppError(409, "REQUEST_INACTIVE", "请求已结束")

    async def query_library(self, query="", limit=20):
        self.check()
        from .library import entry_payload

        with self.app.state.db.session() as db:
            db.info["personal_info_available"] = self.app.state.providers.personal_info.available
            entries = db.scalars(
                select(LibraryEntry)
                .where(
                    LibraryEntry.user_id == self.subject.user_id,
                    LibraryEntry.archived.is_(False),
                    LibraryEntry.hidden.is_(False),
                    LibraryEntry.display_name.icontains(query, autoescape=True),
                )
                .limit(max(1, min(limit, 20)))
            )
            return {"items": [entry_payload(db, entry) for entry in entries]}

    async def get_game_info(self, game_ref: str):
        self.check()
        from .library import entry_payload

        with self.app.state.db.session() as db:
            db.info["personal_info_available"] = self.app.state.providers.personal_info.available
            entry = db.scalar(
                select(LibraryEntry).where(
                    LibraryEntry.user_id == self.subject.user_id, LibraryEntry.game_ref == game_ref
                )
            )
            if not entry:
                return {"availability": "empty", "game_ref": game_ref}
            return entry_payload(db, entry)

    async def list_recommendation_candidates(self):
        from dataclasses import asdict

        from .library_analysis import read_library_games

        self.check()
        with self.app.state.db.session() as db:
            return [asdict(game) for game in read_library_games(db, self.subject.user_id, candidates_only=True)]

    async def steam_candidate(self, app_id: int) -> dict | None:
        self.check()
        with self.app.state.db.session() as db:
            reference = game_reference(db, app_id)
            entry = db.scalar(select(LibraryEntry).where(
                LibraryEntry.user_id == self.subject.user_id, LibraryEntry.game_ref == reference.id,
            ))
            if entry and (entry.hidden or entry.archived):
                return None
            candidate = {
                "game_ref": reference.id, "entry_id": entry.id if entry else None,
                "ownership": entry.ownership if entry else "not_owned",
            }
            db.commit()
            return candidate

    async def query_library_analysis(self):
        self.check()
        return self.app.state.library_analysis.request(self.subject.user_id, summary=True)

    async def query_personal_context(self, scope, entry_id=None, categories=None):
        self.check()
        if entry_id:
            from .security import owned_entry

            with self.app.state.db.session() as db:
                owned_entry(db, self.subject.user_id, entry_id)
        provider = self.app.state.providers.personal_info
        if not provider.available:
            return PersonalContextResult(availability="not_implemented", reason="MODULE_NOT_IMPLEMENTED")
        return await provider.query_context(self.subject, scope, entry_id, categories or [], 20)

    async def propose_personal_update(self, proposal):
        self.check()
        if proposal.library_entry_id:
            from .security import owned_entry

            with self.app.state.db.session() as db:
                owned_entry(db, self.subject.user_id, str(proposal.library_entry_id))
        return await self.app.state.providers.personal_info.propose_update(self.subject, proposal)


async def execute(app, subject: Subject, request_id: str, turn: Turn):
    runtime = app.state.runtime
    signal = asyncio.Event()
    runtime.signals[request_id] = signal
    extraction = None
    try:
        with app.state.db.session() as db:
            request, chat = get_request(db, subject, request_id, lock=True)
            if request.status != "queued":
                return
            request.status = "running"
            saved = chat.retention == "saved_30d"
            if saved:
                history = list(
                    db.scalars(
                        select(ChatMessage)
                        .where(ChatMessage.session_id == chat.id)
                        .order_by(ChatMessage.created_at.desc(), ChatMessage.id.desc())
                        .limit(9)
                    )
                )
                messages = [serialize_message(message) for message in reversed(history)]
                state = dict(chat.state_json)
            else:
                if chat.id not in runtime.states:
                    raise AppError(410, "CONTEXT_EXPIRED", "临时会话已失效，请新建会话")
                messages = list(runtime.messages[chat.id][-9:])
                state = dict(runtime.states[chat.id])
            if turn.conditions:
                state.update(turn.conditions.model_dump(mode="json"))
            if chat.kind == "guide" and turn.use_personal_record is False and state.get("use_personal_record"):
                previous = state.pop("guide_previous", None)
                if previous and previous.get("issue"):
                    state["guide_previous"] = {"issue": previous["issue"]}
            for key in ("help_depth", "spoiler_scope", "game_version", "background", "use_personal_record"):
                value = getattr(turn, key)
                if value is not None:
                    state[key] = value
            if turn.action == "replace":
                state["excluded_game_refs"] = list(state.get("shown_game_refs", []))
                if state.get("scope") == "allow_outside" and state["excluded_game_refs"]:
                    references = db.scalars(select(GameRef).where(GameRef.id.in_(state["excluded_game_refs"])))
                    state["excluded_steam_app_ids"] = [
                        app_id for reference in references if (app_id := steam_app_id(reference)) is not None
                    ]
            elif turn.action == "recommend":
                state.pop("excluded_game_refs", None)
                state.pop("excluded_steam_app_ids", None)
            if turn.feedback:
                state["last_feedback"] = turn.feedback
            current = {
                "id": uid(),
                "role": "user",
                "content": turn.message,
                "request_id": request_id,
                "created_at": now().isoformat(),
            }
            messages.append(current)
            provider = app.state.providers.for_turn(chat.kind, state.get("scope"))
            can_maintain = chat.kind == "recommendation" or state.get("use_personal_record")
            model = getattr(provider, "profile_model", app.state.profile_model)
            extract = (
                can_maintain and model.available and isinstance(app.state.providers.personal_info, StoredPersonalInfo)
                and turn.action not in {"deepen", "expand_existing"}
                and (turn.action, turn.message.strip()) not in BUTTON_MESSAGES
                and db.scalar(select(User.ai_context_consent).where(User.id == subject.user_id))
            )
            extract, match_notes = extraction_policy(db, subject.user_id, chat.kind) if extract else (False, False)
            time_budget = getattr(provider, "time_budget_seconds", 30)
            context = ExecutionContext(
                subject,
                chat.id,
                request_id,
                now() + timedelta(seconds=time_budget),
                signal,
                OwnedTools(app, subject, request_id),
                tuple(messages),
                state,
                chat.game_ref,
            )
            db.commit()
        runtime.emit(request_id, "status", {"status": "running"})
        if extract and not signal.is_set():
            extractor = ProfileExtractor(model, chat.kind, match_notes=match_notes)
            extraction = asyncio.create_task(extractor.run(context, turn.message))
            runtime.extractions[request_id] = extraction
        final = None
        async with asyncio.timeout(time_budget):
            async for raw_event in provider.run(context, turn):
                event = AgentEvent.model_validate(raw_event)
                if signal.is_set():
                    return
                if event.type == "result":
                    if final is not None:
                        raise AppError(422, "DUPLICATE_AGENT_RESULT", "Agent 返回了多个最终结果")
                    final = AgentResult.model_validate(event.data)
                elif event.type == "error":
                    raise AppError(503, "AGENT_FAILED", "Agent 执行失败，请稍后重试", retryable=True)
                else:
                    if len(json.dumps(event.data, ensure_ascii=False)) > 10000:
                        raise AppError(422, "AGENT_EVENT_TOO_LARGE", "Agent 事件过大")
                    runtime.emit(request_id, event.type, event.data)
        if final is None:
            raise AppError(503, "AGENT_NO_RESULT", "Agent 未返回最终结果")
        if chat.kind == "guide" and final.kind == "recommendation_batch":
            raise AppError(422, "INVALID_GUIDE_RESULT", "攻略不能更新推荐队列")
        if final.guide and chat.kind != "guide":
            raise AppError(422, "INVALID_GUIDE_RESULT", "攻略答案须提交至攻略会话")
        if turn.action not in {"recommend", "replace"} and final.kind == "recommendation_batch":
            raise AppError(422, "INVALID_BATCH_ACTION", "本操作不能提交新的推荐批次")
        observations = final.state_patch.pop("profile_observations", None)
        if extraction is not None:
            remaining = (context.deadline - now()).total_seconds()
            done, _ = await asyncio.wait([extraction], timeout=max(0, min(PROFILE_GRACE_SECONDS, remaining)))
            if signal.is_set():
                return
            if not done:
                logger.info("Profile extraction exceeded answer grace period")
                extraction.cancel()
            observations = extraction.result() if done and not extraction.cancelled() else []
        result_payload = final.model_dump(mode="json", exclude={"personal_updates"})
        result_payload["state_patch"].pop("recommendation_request", None)
        claims = reviewed_claims(turn.message, chat.kind, observations) if can_maintain and (
            observations or turn.action in {"recommend", "ask"}
        ) else []
        if chat.kind == "guide" or "workflow_alternatives" in final.state_patch:
            # Keep cached evidence, private feedback and inferred intent on the server.
            result_payload["state_patch"] = {}
        with app.state.db.session() as db:
            user = db.scalar(select(User).where(User.id == subject.user_id).with_for_update())
            if not user or user.status != "active":
                return
            get_chat(db, subject, context.session_id, lock=True)
            request, chat = get_request(db, subject, request_id, lock=True)
            if request.status not in ACTIVE or signal.is_set():
                return
            effective_state = {**state, **final.state_patch}
            # The model may not silently relax an explicit recommendation scope or spoiler boundary.
            for field in ("scope", "available_minutes", "spoiler_scope"):
                if field in state and effective_state.get(field) != state[field]:
                    raise AppError(422, "CONSTRAINT_RELAXED", "Agent 试图修改已确认的限制条件")
            if final.kind == "recommendation_batch":
                commit_batch(db, user.id, request, final, effective_state)
                shown = list(
                    dict.fromkeys(
                        state.get("shown_game_refs", [])
                        + [str(candidate.game_ref) for candidate in final.candidates]
                    )
                )
                effective_state["shown_game_refs"] = shown
            notices = []
            personal = app.state.providers.personal_info
            if claims and user.ai_context_consent and isinstance(personal, StoredPersonalInfo):
                entry_id = db.scalar(select(LibraryEntry.id).where(
                    LibraryEntry.user_id == user.id, LibraryEntry.game_ref == chat.game_ref,
                )) if chat.kind == "guide" else None
                if entry_id or chat.kind == "recommendation":
                    try:
                        # Keep the result and its profile side effects atomic, while a profile
                        # failure must not discard a valid answer.
                        with db.begin_nested():
                            overall = [claim for claim in claims if claim.category == GUIDE_HELP] if entry_id else []
                            recorded_at = datetime.fromisoformat(current["created_at"])
                            notices = personal.capture_turn(
                                db, subject, entry_id, [claim for claim in claims if claim not in overall],
                                current["id"], recorded_at,
                            )
                            if overall:
                                notices.extend(personal.capture_turn(
                                    db, subject, None, overall, current["id"], recorded_at,
                                ))
                    except (AppError, SQLAlchemyError) as error:
                        logger.warning("Profile update failed for request %s (%s)", request_id, type(error).__name__)
                        notices = [PersonalUpdateNotice(
                            target="game" if entry_id else "global", status="unavailable",
                            categories=list(dict.fromkeys(claim.category for claim in claims)),
                        )]
            result_payload["personal_updates"] = [notice.model_dump(mode="json") for notice in notices]
            assistant = {
                "id": uid(),
                "role": "assistant",
                "content": final.content,
                "request_id": request_id,
                "created_at": now().isoformat(),
            }
            if notices:
                assistant["personal_updates"] = result_payload["personal_updates"]
            if chat.retention == "saved_30d":
                db.add(
                    TaskResult(
                        request_id=request_id,
                        result_kind=final.kind,
                        payload=result_payload,
                        expires_at=chat.expires_at,
                    )
                )
                for message in (current, assistant):
                    db.add(
                        ChatMessage(
                            id=message["id"],
                            session_id=chat.id,
                            request_id=request_id,
                            role=message["role"],
                            content=message["content"],
                            expires_at=chat.expires_at,
                        )
                    )
                chat.state_json = effective_state
            request.status = "awaiting_input" if final.kind == "clarification" else "succeeded"
            request.finished_at, request.last_event_seq = now(), runtime.sequences[request_id] + 1
            db.commit()
        # Never resurrect a temporary context after logout/deletion raced with commit.
        if not saved and chat.id in runtime.states:
            runtime.messages[chat.id].extend([current, assistant])
            runtime.states[chat.id] = effective_state
            runtime.results[request_id] = result_payload
        runtime.emit(request_id, "result", result_payload)
    except asyncio.CancelledError:
        raise
    except Exception as error:  # noqa: BLE001 - translate task failures to public error codes
        code = (
            error.code
            if isinstance(error, AppError)
            else "AGENT_TIMEOUT"
            if isinstance(error, TimeoutError)
            else "AGENT_INVALID_OUTPUT"
        )
        with app.state.db.session() as db:
            request = db.scalar(select(TaskRequest).where(TaskRequest.id == request_id).with_for_update())
            if request and request.status in ACTIVE:
                request.status, request.error_code, request.finished_at = "failed", code, now()
                db.commit()
                runtime.emit(request_id, "error", {"code": code, "message": "本轮未完成，已保留此前记录"})
    finally:
        runtime.signals.pop(request_id, None)
        if extraction is not None:
            runtime.extractions.pop(request_id, None)
            extraction.cancel()
            await asyncio.gather(extraction, return_exceptions=True)
