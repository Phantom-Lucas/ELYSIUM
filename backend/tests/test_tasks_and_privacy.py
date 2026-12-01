import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from sqlalchemy import select

from app.core import now
from app.models import ChatMessage, LibraryEntry, QueueItem, RecommendationBatch, TaskRequest
from app.schemas import AgentEvent, AgentResult
from app.tasks import commit_batch
from .conftest import write


def wait_request(client, request_id):
    for _ in range(150):
        value = client.get("/api/v1/requests/" + request_id).json()
        if value["status"] not in {"queued", "running"}:
            return value
        time.sleep(0.01)
    raise AssertionError("request did not complete")


class FixtureAgent:
    available = True

    def __init__(self, game_refs=None, gate=None):
        self.game_refs = game_refs or []
        self.gate = gate
        self.contexts = []
        self.started = threading.Event()

    async def run(self, context, request):
        self.contexts.append(context)
        self.started.set()
        if self.gate:
            while not self.gate.is_set():
                await asyncio.sleep(0.01)
        if self.game_refs:
            yield AgentEvent(
                type="result",
                data={
                    "kind": "recommendation_batch",
                    "batch_id": str(uuid4()),
                    "content": "Fixture result",
                    "candidates": [
                        {
                            "game_ref": ref,
                            "rank": index + 1,
                            "title": "Fixture game",
                            "ownership": "owned",
                            "reason": "Contract test",
                            "limitations": [],
                            "evidence": [],
                        }
                        for index, ref in enumerate(self.game_refs)
                    ],
                },
            )
        else:
            yield AgentEvent(
                type="result",
                data={"kind": "answer", "content": "Fixture answer", "state_patch": {"remembered": True}},
            )


def setup_turn(client, app, refs=None, gate=None, retention="session"):
    provider = FixtureAgent(refs, gate)
    app.state.providers.recommendation = provider
    write(client, "PATCH", "/me/settings", {"ai_context_consent": True})
    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation", "retention": retention}).json()
    return provider, chat


def send(client, chat, **values):
    return write(
        client,
        "POST",
        "/chat-sessions/" + chat["id"] + "/turns",
        {"client_request_id": str(uuid4()), "message": "fixture message", "action": "recommend", **values},
    )


def test_batch_queue_and_idempotent_requests(client, app, register):
    refs = [
        write(
            client, "POST", "/library", {"display_name": f"Game {index}", "steam_app_id": index + 1}
        ).json()["game_ref"]
        for index in range(4)
    ]
    provider, chat = setup_turn(client, app, refs[:3])
    key = str(uuid4())
    request = send(client, chat, client_request_id=key).json()
    assert wait_request(client, request["request_id"])["status"] == "succeeded"
    provider.game_refs = refs[2:]
    request2 = send(client, chat).json()
    assert wait_request(client, request2["request_id"])["status"] == "succeeded"
    queue = client.get("/api/v1/suggested-queue").json()
    assert [item["game_ref"] for item in queue["items"]] == [refs[2], refs[3], refs[0], refs[1]]
    assert send(client, chat, client_request_id=key).json()["request_id"] == request["request_id"]
    assert client.get("/api/v1/suggested-queue").json()["revision"] == 2
    assert send(client, chat, client_request_id=key, message="changed").status_code == 409
    with app.state.db.session() as db:
        assert len(list(db.scalars(select(RecommendationBatch)))) == 2
        assert len(list(db.scalars(select(ChatMessage)))) == 0  # Default text never persisted.


def test_cancel_fences_late_result(client, app, register):
    gate = threading.Event()
    provider, chat = setup_turn(client, app, gate=gate)
    request = send(client, chat).json()
    assert provider.started.wait(2)
    cancelled = write(client, "POST", "/requests/" + request["request_id"] + "/cancel")
    assert cancelled.json()["status"] == "cancelled"
    gate.set()
    time.sleep(0.05)
    result = client.get("/api/v1/requests/" + request["request_id"]).json()
    assert result["status"] == "cancelled" and result["result"] is None
    assert client.get("/api/v1/chat-sessions/" + chat["id"] + "/messages").json()["items"] == []


def test_revoking_ai_consent_stops_pending_generation(client, app, register):
    gate = threading.Event()
    provider, chat = setup_turn(client, app, gate=gate)
    request = send(client, chat).json()
    assert provider.started.wait(2)
    assert write(client, "PATCH", "/me/settings", {"ai_context_consent": False}).status_code == 200
    gate.set()
    time.sleep(0.05)
    result = client.get("/api/v1/requests/" + request["request_id"]).json()
    assert result["status"] == "cancelled" and result["result"] is None


def test_saved_messages_window_and_cleanup(client, app, register):
    provider, chat = setup_turn(client, app, retention="saved_30d")
    for index in range(6):
        response = send(client, chat, message=f"Round {index}", conditions={"available_minutes": 30})
        assert response.status_code == 202
        assert wait_request(client, response.json()["request_id"])["status"] == "succeeded"
    assert len(provider.contexts[-1].messages) == 10
    assert provider.contexts[-1].task_state["remembered"] is True
    assert provider.contexts[-1].task_state["available_minutes"] == 30
    with app.state.db.session() as db:
        assert len(list(db.scalars(select(ChatMessage)))) == 12
    assert write(client, "DELETE", "/chat-sessions/" + chat["id"]).status_code == 204
    with app.state.db.session() as db:
        assert not list(db.scalars(select(ChatMessage)))


def test_invalid_batch_rolls_back_entire_submission(client, app, register):
    not_owned = write(
        client,
        "POST",
        "/library",
        {"display_name": "Not owned", "steam_app_id": 12, "ownership": "not_owned"},
    ).json()
    _, chat = setup_turn(client, app, [not_owned["game_ref"]])
    response = send(client, chat).json()
    assert wait_request(client, response["request_id"])["status"] == "failed"
    with app.state.db.session() as db:
        assert not list(db.scalars(select(QueueItem)))
        assert not list(db.scalars(select(RecommendationBatch)))


def test_parallel_queue_commits_keep_both_batches(client, app, register):
    refs = [
        write(
            client, "POST", "/library", {"display_name": f"Parallel {index}", "steam_app_id": index + 100}
        ).json()["game_ref"]
        for index in range(2)
    ]
    chats = [write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).json() for _ in range(2)]
    ids = []
    with app.state.db.session() as db:
        for chat in chats:
            row = TaskRequest(
                session_id=chat["id"], client_request_id=str(uuid4()), input_digest="test", status="running"
            )
            db.add(row)
            db.flush()
            ids.append(row.id)
        db.commit()
    barrier = threading.Barrier(2)

    def worker(index):
        with app.state.db.session() as db:
            request = db.get(TaskRequest, ids[index])
            result = AgentResult(
                kind="recommendation_batch",
                batch_id=uuid4(),
                content="fixture",
                candidates=[
                    {
                        "game_ref": refs[index],
                        "rank": 1,
                        "title": "fixture",
                        "ownership": "owned",
                        "reason": "fixture",
                    }
                ],
            )
            barrier.wait()
            commit_batch(db, register["id"], request, result, {"scope": "library_only"})
            request.status, request.finished_at = "succeeded", now()
            db.commit()

    with ThreadPoolExecutor(max_workers=2) as executor:
        list(executor.map(worker, [0, 1]))
    queue = client.get("/api/v1/suggested-queue").json()
    assert queue["revision"] == 2
    assert {item["game_ref"] for item in queue["items"]} == set(refs)
    assert [item["position"] for item in queue["items"]] == [0, 1]


def test_export_and_account_deletion(client, app, register):
    write(client, "POST", "/library", {"display_name": "Private export"})
    job = write(client, "POST", "/me/exports").json()
    for _ in range(100):
        result = client.get("/api/v1/me/exports/" + job["id"]).json()
        if result["status"] == "succeeded":
            break
        time.sleep(0.01)
    assert result["status"] == "succeeded"
    exported = client.get(result["download_url"]).json()
    assert exported["library"][0]["display_name"] == "Private export"
    assert "password_hash" not in exported["user"]
    assert exported["personal_info"]["availability"] == "available"
    deletion = write(client, "DELETE", "/me", {"password": "correct-horse-2026"}).json()
    assert client.get("/api/v1/me").status_code == 401
    for _ in range(100):
        status = client.get(
            "/api/v1/me/deletion-status",
            params={"job_id": deletion["id"]},
            headers={"Authorization": "Bearer " + deletion["status_token"]},
        ).json()
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert status["status"] == "completed"
    with app.state.db.session() as db:
        assert not list(db.scalars(select(LibraryEntry)))
