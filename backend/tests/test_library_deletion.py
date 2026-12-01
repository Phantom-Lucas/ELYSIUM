from types import SimpleNamespace
from unittest.mock import AsyncMock

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import AppError
from app.models import GameFact, GameRef, LibraryEntry, PlatformSnapshot, QueueItem, SuggestedQueue
from .conftest import write


def test_permanent_delete_cascades_records_and_isolates_other_user(client, app, register):
    created = write(client, "POST", "/library", {
        "display_name": "Delete this game", "steam_app_id": 105600, "tags": "Test", "note": "Private note",
    }).json()
    guide = write(client, "POST", "/chat-sessions", {"kind": "guide", "game_ref": created["game_ref"]}).json()
    other = TestClient(app)
    write(other, "POST", "/auth/register", {"username": "other", "password": "other-password-2026"})
    other_entry = write(other, "POST", "/library", {
        "display_name": "Keep other user's game", "steam_app_id": 105600, "note": "Keep this",
    }).json()
    url = "/library/" + created["id"] + "?expected_revision=1"
    assert write(other, "DELETE", url).status_code == 404
    with app.state.db.session() as db:
        db.add(PlatformSnapshot(entry_id=created["id"], source_steam_id="test", app_id=105600,
                                name="Delete this game", playtime_minutes=2150, import_job_id="test"))
        db.add(QueueItem(user_id=register["id"], game_ref=created["game_ref"], position=0))
        queue_revision = db.get(SuggestedQueue, register["id"]).revision
        db.commit()
    assert client.delete("/api/v1" + url).status_code == 403
    assert write(client, "DELETE", "/library/" + created["id"]).status_code == 422
    assert write(client, "DELETE", url.replace("=1", "=2")).status_code == 409
    assert write(client, "DELETE", url).status_code == 204
    assert client.get("/api/v1/library/" + created["id"]).status_code == 404
    assert client.get("/api/v1/library").json()["items"] == []
    assert client.get("/api/v1/library?archived=true").json()["items"] == []
    assert client.get("/api/v1/chat-sessions/" + guide["id"]).status_code == 404
    assert guide["id"] not in app.state.runtime.states
    assert write(client, "DELETE", url).status_code == 404
    with app.state.db.session() as db:
        assert db.get(LibraryEntry, created["id"]) is None
        assert db.get(PlatformSnapshot, created["id"]) is None
        assert not db.scalar(select(GameFact).where(GameFact.entry_id == created["id"]))
        assert not db.scalar(select(QueueItem).where(QueueItem.user_id == register["id"]))
        assert db.get(SuggestedQueue, register["id"]).revision == queue_revision + 1
        assert db.get(GameRef, created["game_ref"]) is not None
    assert other.get("/api/v1/library/" + other_entry["id"]).json()["facts"][0]["value"] == "Keep this"
    # A later explicit re-add is a new entry, with no old personal facts restored.
    added_again = write(client, "POST", "/library", {"display_name": "New entry", "steam_app_id": 105600}).json()
    assert added_again["id"] != created["id"] and added_again["facts"] == []


def test_delete_cleans_reserved_provider_data_and_fails_closed(client, app, register):
    created = write(client, "POST", "/library", {"display_name": "Provider game", "note": "Keep until success"}).json()
    delete_record = AsyncMock(side_effect=AppError(503, "PERSONAL_UNAVAILABLE", "画像删除暂不可用"))
    app.state.providers.personal_info = SimpleNamespace(available=True, delete_game_record=delete_record)
    path = "/library/" + created["id"] + "?expected_revision=1"
    assert write(client, "DELETE", path).status_code == 503
    assert client.get("/api/v1/library/" + created["id"]).json()["facts"] == created["facts"]
    delete_record.side_effect = None
    assert write(client, "DELETE", path).status_code == 204
    assert delete_record.await_count == 2
    subject, entry_id, operation_id = delete_record.await_args.args
    assert subject.user_id == register["id"] and entry_id == created["id"]
    assert operation_id == "delete-library-entry:" + entry_id
