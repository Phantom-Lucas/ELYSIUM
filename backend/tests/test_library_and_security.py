from fastapi.testclient import TestClient

from .conftest import write


def test_csrf_registration_and_logout(client):
    assert (
        client.post(
            "/api/v1/auth/register", json={"username": "test", "password": "password1234"}
        ).status_code
        == 403
    )
    response = write(client, "POST", "/auth/register", {"username": "test", "password": "password1234"})
    assert response.status_code == 201
    assert "password" not in response.text
    assert client.get("/api/v1/me").status_code == 200
    assert write(client, "POST", "/auth/logout").status_code == 204
    assert client.get("/api/v1/me").status_code == 401


def test_library_versions_search_and_reserved_boundary(client, register):
    added = write(client, "POST", "/library", {"display_name": "A 100% Adventure"}).json()
    assert added["identity_status"] == "unmatched"
    assert client.get("/api/v1/library?q=100%25").json()["total"] == 1
    assert client.get("/api/v1/library?q=unknown").json()["total"] == 0
    saved = write(
        client,
        "PATCH",
        "/library/" + added["id"],
        {"expected_revision": 1, "display_name": "New name", "hidden": True},
    )
    assert saved.status_code == 200 and saved.json()["revision"] == 2
    assert (
        write(
            client, "PATCH", "/library/" + added["id"], {"expected_revision": 1, "archived": True}
        ).status_code
        == 409
    )
    assert client.get("/api/v1/library").json()["total"] == 0
    assert client.get("/api/v1/library?include_hidden=true").json()["total"] == 1
    assert (
        write(
            client, "PATCH", "/library/" + added["id"], {"expected_revision": 2, "progress": "boss"}
        ).status_code
        == 422
    )
    assert client.get("/api/v1/personal-info/profile").json()["availability"] == "empty"
    assert client.get("/api/v1/personal-info/games/" + added["id"]).json()["availability"] == "empty"


def test_cross_user_data_isolation(client, app, register):
    added = write(client, "POST", "/library", {"display_name": "Private game"}).json()
    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).json()
    # A second cookie jar uses the same serving app without running its startup a second time.
    other = TestClient(app)
    assert (
        write(
            other, "POST", "/auth/register", {"username": "another", "password": "correct-horse-2026"}
        ).status_code
        == 201
    )
    assert other.get("/api/v1/library/" + added["id"]).status_code == 404
    assert (
        write(other, "PATCH", "/library/" + added["id"], {"expected_revision": 1, "hidden": True}).status_code
        == 404
    )
    assert other.get("/api/v1/chat-sessions/" + chat["id"]).status_code == 404
    assert other.get("/api/v1/personal-info/games/" + added["id"]).status_code == 404
    assert other.get("/api/v1/library").json()["total"] == 0


def test_unimplemented_agent_has_no_side_effects(client, app, register):
    from uuid import uuid4
    from sqlalchemy import func, select
    from app.models import TaskRequest

    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).json()
    response = write(
        client,
        "POST",
        "/chat-sessions/" + chat["id"] + "/turns",
        {"client_request_id": str(uuid4()), "message": "hi", "action": "recommend"},
    )
    assert response.status_code == 501
    with app.state.db.session() as db:
        assert db.scalar(select(func.count()).select_from(TaskRequest)) == 0
