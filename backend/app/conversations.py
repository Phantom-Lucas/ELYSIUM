from __future__ import annotations

import asyncio
import json
import re
from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import case, delete, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .core import AppError, digest, now, unavailable
from .models import (
    AuthSession,
    ChatMessage,
    ChatSession,
    GameRef,
    LibraryEntry,
    QueueItem,
    RecommendationBatch,
    RecommendationItem,
    SuggestedQueue,
    TaskRequest,
    TaskResult,
    User,
)
from .schemas import ChatCreate, ChatUpdate, MessagePage, TaskResponse, TaskStatusResponse, Turn
from .security import Principal, check_revision, db_session, principal
from .tasks import ACTIVE, execute, get_chat, get_request, serialize_message

router = APIRouter()
DEFAULT_TITLES = {"recommendation": "推荐新会话", "guide": "攻略新会话"}


def question_title(question: str | None) -> str | None:
    if not question:
        return None
    text = " ".join(question.replace("\x00", "").split())
    text = re.sub(r"^(?:你好|您好|哈喽|hi|hello)(?:[\s，,。！!]+|$)", "", text, flags=re.IGNORECASE)
    text = re.sub(r"^(?:请(?:问一下|问|帮我|推荐)|帮我)[\s，,：:]*", "", text)
    if not any(char.isalnum() for char in text):
        return None
    if len(text) > 28:
        return text[:27].rstrip(" ，,。！!?？；;、") + "…"
    return text.rstrip(" ，,。！!?？；;、")


def first_question(session_id):
    return (
        select(ChatMessage.content)
        .where(ChatMessage.session_id == session_id, ChatMessage.role == "user")
        .order_by(ChatMessage.created_at, ChatMessage.id)
        .limit(1)
    )


def existing_title(db, chat, runtime):
    if chat.retention == "session":
        return runtime.chat_titles.get(chat.id, chat.title)
    if chat.title == DEFAULT_TITLES[chat.kind]:
        return question_title(db.scalar(first_question(chat.id))) or chat.title
    return chat.title


def chat_payload(chat, runtime, title=None):
    return {
        "id": chat.id,
        "kind": chat.kind,
        "title": title if title is not None else chat.title,
        "game_ref": chat.game_ref,
        "retention": chat.retention,
        "revision": chat.revision,
        "created_at": chat.created_at.isoformat(),
        "expires_at": chat.expires_at.isoformat(),
        "context_available": chat.retention == "saved_30d" or chat.id in runtime.states,
    }


def request_payload(row):
    return {
        "id": row.id,
        "request_id": row.id,
        "session_id": row.session_id,
        "status": row.status,
        "error_code": row.error_code,
        "events_url": f"/api/v1/requests/{row.id}/events",
    }


@router.get("/chat-sessions", tags=["会话"])
def list_chats(request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    legacy_question = case(
        (
            (ChatSession.retention == "saved_30d") & ChatSession.title.in_(DEFAULT_TITLES.values()),
            first_question(ChatSession.id).scalar_subquery(),
        )
    )
    rows = db.execute(
        select(ChatSession, legacy_question)
        .where(
            ChatSession.user_id == actor.user.id,
            ChatSession.expires_at > now(),
            or_(ChatSession.retention == "saved_30d", ChatSession.auth_session_id == actor.session.id),
        )
        .order_by(ChatSession.created_at.desc(), ChatSession.id)
        .limit(200)
    )
    runtime = request.app.state.runtime
    return {
        "items": [
            chat_payload(row, runtime, runtime.chat_titles.get(row.id) or question_title(question))
            for row, question in rows
        ],
        "next_cursor": None,
    }


@router.post("/chat-sessions", status_code=201, tags=["会话"])
def create_chat(
    body: ChatCreate,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    if body.game_ref:
        game = db.get(GameRef, str(body.game_ref))
        own = db.scalar(
            select(LibraryEntry).where(
                LibraryEntry.user_id == actor.user.id, LibraryEntry.game_ref == str(body.game_ref)
            )
        )
        if not game or game.platform != "steam" and not own:
            raise AppError(404, "NOT_FOUND", "游戏标识不可用")
    retention = body.retention or actor.user.default_retention
    expires = (
        now() + timedelta(days=request.app.state.settings.chat_retention_days)
        if retention == "saved_30d"
        else actor.session.expires_at
    )
    chat = ChatSession(
        user_id=actor.user.id,
        auth_session_id=actor.session.id,
        kind=body.kind,
        game_ref=str(body.game_ref) if body.game_ref else None,
        retention=retention,
        expires_at=expires,
        title=DEFAULT_TITLES[body.kind],
    )
    db.add(chat)
    db.commit()
    request.app.state.runtime.states[chat.id] = {}
    return chat_payload(chat, request.app.state.runtime)


@router.get("/chat-sessions/{session_id}", tags=["会话"])
def detail(
    session_id: str,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    chat = get_chat(db, actor.subject, session_id)
    runtime = request.app.state.runtime
    return chat_payload(chat, runtime, existing_title(db, chat, runtime))


@router.patch("/chat-sessions/{session_id}", tags=["会话"])
def edit_chat(
    session_id: str,
    body: ChatUpdate,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    chat = get_chat(db, actor.subject, session_id, lock=True)
    check_revision(chat.revision, body.expected_revision)
    runtime = request.app.state.runtime
    active = db.scalar(
        select(TaskRequest).where(TaskRequest.session_id == chat.id, TaskRequest.status.in_(ACTIVE))
    )
    if active:
        raise AppError(409, "REQUEST_ACTIVE", "请先等待当前请求结束或取消")
    title = existing_title(db, chat, runtime)
    if body.retention and body.retention != chat.retention:
        if body.retention == "saved_30d":
            if chat.id not in runtime.states:
                raise AppError(410, "CONTEXT_EXPIRED", "临时上下文已失效")
            chat.title = title
            chat.state_json = dict(runtime.states[chat.id])
            chat.expires_at = now() + timedelta(days=request.app.state.settings.chat_retention_days)
            for message in runtime.messages[chat.id]:
                db.add(
                    ChatMessage(
                        id=message["id"],
                        session_id=chat.id,
                        request_id=message["request_id"],
                        role=message["role"],
                        content=message["content"],
                        expires_at=chat.expires_at,
                    )
                )
            for task in db.scalars(select(TaskRequest).where(TaskRequest.session_id == chat.id)):
                result = runtime.results.get(task.id)
                if result:
                    db.add(
                        TaskResult(
                            request_id=task.id,
                            result_kind=result["kind"],
                            payload=result,
                            expires_at=chat.expires_at,
                        )
                    )
        else:
            runtime.messages[chat.id] = [
                serialize_message(row)
                for row in db.scalars(
                    select(ChatMessage)
                    .where(ChatMessage.session_id == chat.id)
                    .order_by(ChatMessage.created_at, ChatMessage.id)
                )
            ]
            runtime.states[chat.id] = dict(chat.state_json)
            for row in db.scalars(
                select(TaskResult).join(TaskRequest).where(TaskRequest.session_id == chat.id)
            ):
                runtime.results[row.request_id] = row.payload
            task_ids = select(TaskRequest.id).where(TaskRequest.session_id == chat.id)
            db.execute(delete(ChatMessage).where(ChatMessage.session_id == chat.id))
            db.execute(delete(TaskResult).where(TaskResult.request_id.in_(task_ids)))
            chat.state_json, chat.title = {}, DEFAULT_TITLES[chat.kind]
            chat.auth_session_id, chat.expires_at = actor.session.id, actor.session.expires_at
        chat.retention = body.retention
    if body.title is not None:
        if chat.retention == "saved_30d":
            chat.title = title = body.title.strip() or "新会话"
        else:
            raise AppError(422, "SAVE_HISTORY_REQUIRED", "保存会话后才能持久保存自定义标题")
    chat.revision += 1
    db.commit()
    if chat.retention == "saved_30d":
        runtime.chat_titles.pop(chat.id, None)
    elif title != chat.title:
        runtime.chat_titles[chat.id] = title
    return chat_payload(chat, runtime, title)


def remove_chat(app, db, chat):
    ids = list(db.scalars(select(TaskRequest.id).where(TaskRequest.session_id == chat.id)))
    app.state.runtime.forget_chat(chat.id, ids)
    # Queue provenance survives; potentially identifying result details do not.
    batch_ids = select(RecommendationBatch.id).where(RecommendationBatch.session_id == chat.id)
    db.execute(delete(RecommendationItem).where(RecommendationItem.batch_id.in_(batch_ids)))
    db.delete(chat)


@router.delete("/chat-sessions/{session_id}", status_code=204, tags=["会话"])
def delete_chat(
    session_id: str,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    chat = get_chat(db, actor.subject, session_id, lock=True)
    remove_chat(request.app, db, chat)
    db.commit()


@router.get("/chat-sessions/{session_id}/messages", tags=["会话"], response_model=MessagePage)
def messages(
    session_id: str,
    request: Request,
    cursor: int = Query(default=0, ge=0),
    limit: int = Query(default=100, ge=1, le=200),
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    chat = get_chat(db, actor.subject, session_id)
    if chat.retention == "session":
        if chat.id not in request.app.state.runtime.states:
            raise AppError(410, "CONTEXT_EXPIRED", "临时会话已失效，请新建会话")
        rows = request.app.state.runtime.messages[chat.id]
        items = rows[cursor : cursor + limit]
        more = cursor + limit < len(rows)
    else:
        rows = db.execute(
            select(ChatMessage, TaskResult.payload["personal_updates"])
            .outerjoin(TaskResult, (TaskResult.request_id == ChatMessage.request_id) & (ChatMessage.role == "assistant"))
            .where(ChatMessage.session_id == chat.id)
            .order_by(ChatMessage.created_at, ChatMessage.id)
            .offset(cursor)
            .limit(limit + 1)
        ).all()
        items = [{**serialize_message(row), "personal_updates": notices or []} for row, notices in rows[:limit]]
        more = len(rows) > limit
    return {"items": items, "next_cursor": str(cursor + limit) if more else None}


@router.post("/chat-sessions/{session_id}/turns", status_code=202, tags=["会话"], response_model=TaskResponse)
async def turn(
    session_id: str,
    body: Turn,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    chat = get_chat(db, actor.subject, session_id, lock=True)
    fingerprint = digest(body.model_dump_json(exclude={"replace_active"}))
    previous = db.scalar(
        select(TaskRequest).where(
            TaskRequest.session_id == chat.id, TaskRequest.client_request_id == str(body.client_request_id)
        )
    )
    if previous:
        if previous.input_digest != fingerprint:
            raise AppError(409, "IDEMPOTENCY_CONFLICT", "相同请求编号包含不同输入")
        return request_payload(previous)
    runtime = request.app.state.runtime
    state = runtime.states.get(chat.id, {}) if chat.retention == "session" else chat.state_json
    scope = body.conditions.scope if body.conditions else state.get("scope")
    provider = request.app.state.providers.for_turn(chat.kind, scope)
    if not provider.available:
        unavailable("recommendation_agent" if chat.kind == "recommendation" else "guide_agent")
    if not actor.user.ai_context_consent:
        raise AppError(403, "AI_CONSENT_REQUIRED", "请先在设置中同意发送必要的 AI 上下文")
    allowed = (
        {"recommend", "replace", "compare", "explain", "feedback"}
        if chat.kind == "recommendation"
        else {"ask", "deepen", "expand_existing", "feedback"}
    )
    if body.action not in allowed:
        raise AppError(422, "INVALID_ACTION", "操作与会话类型不匹配")
    if chat.retention == "session" and chat.id not in runtime.states:
        raise AppError(410, "CONTEXT_EXPIRED", "临时会话已失效")
    request.app.state.limiter.check(f"generate:{actor.user.id}", 20, 86400)
    active = db.scalar(
        select(TaskRequest).where(TaskRequest.session_id == chat.id, TaskRequest.status.in_(ACTIVE))
    )
    if active:
        if not body.replace_active:
            raise AppError(409, "REQUEST_ACTIVE", "本会话已有请求正在进行")
        active.status, active.finished_at = "superseded", now()
        runtime.cancel(active.id)
        db.flush()
    row = TaskRequest(
        session_id=chat.id, client_request_id=str(body.client_request_id), input_digest=fingerprint
    )
    db.add(row)
    title = None
    if body.action in {"recommend", "ask"} and existing_title(db, chat, runtime) == DEFAULT_TITLES[chat.kind]:
        title = question_title(body.message)
        if title and chat.retention == "saved_30d":
            chat.title = title
            chat.revision += 1
    try:
        db.commit()
    except IntegrityError as error:
        raise AppError(409, "REQUEST_CONFLICT", "请求已提交，请按原编号查询") from error
    if title and chat.retention == "session":
        runtime.chat_titles[chat.id] = title
    runtime.spawn(execute(request.app, actor.subject, row.id, body))
    return request_payload(row)


@router.get("/requests/{request_id}", tags=["任务"], response_model=TaskStatusResponse)
def request_status(
    request_id: str,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    row, chat = get_request(db, actor.subject, request_id)
    result = db.get(TaskResult, row.id)
    payload = result.payload if result else request.app.state.runtime.results.get(row.id)
    return {
        **request_payload(row),
        "result": payload,
        "context_expired": chat.retention == "session" and chat.id not in request.app.state.runtime.states,
    }


@router.post("/requests/{request_id}/cancel", tags=["任务"], response_model=TaskResponse)
def cancel_request(
    request_id: str,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    row, _ = get_request(db, actor.subject, request_id, lock=True)
    if row.status in ACTIVE:
        row.status, row.finished_at = "cancelled", now()
        db.commit()
        request.app.state.runtime.cancel(row.id)
        request.app.state.runtime.emit(row.id, "status", {"status": "cancelled"})
    return request_payload(row)


@router.get(
    "/requests/{request_id}/events", tags=["任务"], response_class=StreamingResponse,
    responses={200: {"description": "SSE 事件流，支持 Last-Event-ID；断线后也可查询任务快照。",
                     "content": {"text/event-stream": {"schema": {"type": "string"}}}}},
)
async def events(
    request_id: str,
    request: Request,
    actor: Principal = Depends(principal),
    db: Session = Depends(db_session),
):
    get_request(db, actor.subject, request_id)
    try:
        after = max(0, int(request.headers.get("Last-Event-ID", "0")))
    except ValueError as error:
        raise AppError(422, "INVALID_EVENT_ID", "事件编号格式错误") from error

    async def stream():
        last = after
        for _ in range(180):
            if await request.is_disconnected():
                return
            with request.app.state.db.session() as current_db:
                try:
                    row, chat = get_request(current_db, actor.subject, request_id)
                except AppError:
                    return
                auth = current_db.get(AuthSession, actor.session.id)
                user = current_db.get(User, actor.user.id)
                from .security import utc

                if not auth or utc(auth.expires_at) <= now() or not user or user.status != "active":
                    return
                status = row.status
                snapshot = current_db.get(TaskResult, row.id)
                result = snapshot.payload if snapshot else request.app.state.runtime.results.get(row.id)
            batch = [
                event
                for event in request.app.state.runtime.events.get(request_id, [])
                if event["event_id"] > last
            ]
            for event in batch:
                last = event["event_id"]
                yield f"id: {last}\nevent: {event['type']}\ndata: {json.dumps(event, ensure_ascii=False)}\n\n"
            if status not in ACTIVE:
                if not batch:
                    data = {"request_id": request_id, "status": status, "result": result}
                    yield f"event: snapshot\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"
                return
            yield ": keepalive\n\n"
            await asyncio.sleep(0.2)

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


@router.get("/suggested-queue", tags=["建议队列"])
def queue(actor: Principal = Depends(principal), db: Session = Depends(db_session)):
    value = db.get(SuggestedQueue, actor.user.id)
    rows = db.scalars(
        select(QueueItem).where(QueueItem.user_id == actor.user.id).order_by(QueueItem.position)
    )
    return {
        "revision": value.revision,
        "items": [
            {"game_ref": row.game_ref, "position": row.position, "last_batch_id": row.last_batch_id}
            for row in rows
        ],
    }


@router.get("/recommendation-batches/{batch_id}", tags=["建议队列"])
def batch(
    batch_id: str, request: Request, actor: Principal = Depends(principal), db: Session = Depends(db_session)
):
    row = db.scalar(
        select(RecommendationBatch).where(
            RecommendationBatch.id == batch_id, RecommendationBatch.user_id == actor.user.id
        )
    )
    if not row:
        raise AppError(404, "NOT_FOUND", "找不到该批次")
    if not row.request_id or not row.session_id:
        raise AppError(410, "RESULT_EXPIRED", "批次正文已清理，队列仍保留排序来源")
    _, chat = get_request(db, actor.subject, row.request_id)
    result = db.get(TaskResult, row.request_id)
    payload = result.payload if result else request.app.state.runtime.results.get(row.request_id)
    if payload is None:
        raise AppError(410, "RESULT_EXPIRED", "该批次结果已过期")
    return {"id": row.id, "result": payload}
