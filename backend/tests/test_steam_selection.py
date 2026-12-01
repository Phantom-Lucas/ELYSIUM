import time
from datetime import timedelta
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.core import now
from app.models import ImportJob, SteamImportPreview, SteamLink
from app.steam import RealSteam

from .conftest import write

PATH = "/integrations/steam"
GAMES = [
    {"appid": 620, "name": "Portal 2", "playtime_forever": 90},
    {"appid": 105600, "name": "泰拉瑞亚", "playtime_forever": 120},
    {"appid": 570, "name": "Dota 2", "playtime_forever": 10},
]


@pytest.fixture
def linked(client, app, register):
    calls = []
    app.state.settings.steam_web_api_key = "test-selection-server-key"

    def handler(request):
        assert request.url.host == "api.steampowered.com"
        assert "key" not in request.url.params
        calls.append(request)
        return httpx.Response(200, json={"response": {"game_count": len(GAMES), "games": GAMES}})

    app.state.steam = RealSteam(app.state.settings, httpx.MockTransport(handler))
    with app.state.db.session() as db:
        db.add(SteamLink(user_id=register["id"], steam_id="76561198000000000"))
        db.commit()
    return calls


def preview(client):
    response = write(client, "POST", PATH + "/previews")
    assert response.status_code == 200, response.text
    return response.json()


def commit(client, value, ids, key=None):
    return write(client, "POST", PATH + "/imports", {"preview_id": value["id"], "app_ids": ids}, headers={"Idempotency-Key": key or str(uuid4())})


def finish(client, response):
    assert response.status_code == 202, response.text
    for _ in range(100):
        job = client.get("/api/v1" + PATH + "/imports/" + response.json()["id"]).json()
        if job["status"] not in {"queued", "running"}:
            assert job["status"] == "succeeded", job
            return job
        time.sleep(0.01)
    raise AssertionError("Import did not finish")


def test_preview_does_not_write_library_and_commit_imports_only_selection(client, app, register, linked):
    value = preview(client)
    assert len(value["items"]) == 3 and all(not game["already_imported"] for game in value["items"])
    assert client.get("/api/v1/library").json()["total"] == 0
    with app.state.db.session() as db:
        assert not list(db.scalars(select(ImportJob)))
    key = str(uuid4())
    job = finish(client, commit(client, value, [105600], key))
    assert job["counts"]["received"] == 1 and job["counts"]["added"] == 1
    library = client.get("/api/v1/library").json()
    assert library["total"] == 1 and library["items"][0]["external_id"] == "105600"
    assert len(linked) == 1  # Confirm uses the validated list, not a second fetch of the entire library.
    assert commit(client, value, [105600], key).json()["id"] == job["id"]
    assert commit(client, value, [620], key).status_code == 409
    another = preview(client)
    assert {game["app_id"] for game in another["items"] if game["already_imported"]} == {105600}
    assert commit(client, value, [620]).status_code == 410


def test_selection_is_owned_nonempty_unique_and_cannot_supply_game_data(client, app, register, linked):
    value = preview(client)
    assert client.post("/api/v1" + PATH + "/previews").status_code == 403
    assert commit(client, value, []).status_code == 422
    assert commit(client, value, [620, 620]).status_code == 422
    assert commit(client, value, [999]).status_code == 422
    forged = write(client, "POST", PATH + "/imports", {"preview_id": value["id"], "app_ids": [620], "games": GAMES}, headers={"Idempotency-Key": str(uuid4())})
    assert forged.status_code == 422
    other = TestClient(app)
    write(other, "POST", "/auth/register", {"username": "other-select", "password": "correct-horse-2026"})
    with app.state.db.session() as db:
        other_user = other.get("/api/v1/me").json()["id"]
        db.add(SteamLink(user_id=other_user, steam_id="76561198000000001"))
        db.commit()
    assert commit(other, value, [620]).status_code == 410
    assert client.get("/api/v1/library").json()["total"] == 0


def test_expiry_key_and_link_changes_invalidate_selection(client, app, register, linked):
    value = preview(client)
    with app.state.db.session() as db:
        db.get(SteamImportPreview, value["id"]).expires_at = now() - timedelta(seconds=1)
        db.commit()
    assert commit(client, value, [620]).status_code == 410
    value = preview(client)
    app.state.settings.steam_web_api_key = "changed-server-key"
    assert commit(client, value, [620]).json()["error"]["code"] == "STEAM_KEY_CHANGED"
    value = preview(client)
    write(client, "PUT", PATH + "/api-key", {"api_key": "0123456789ABCDEF0123456789ABCDEF"})
    assert commit(client, value, [620]).status_code == 410
    value = preview(client)
    write(client, "DELETE", PATH + "/link")
    with app.state.db.session() as db:
        assert db.get(SteamImportPreview, value["id"]) is None
    assert commit(client, value, [620]).status_code == 409
    assert client.get("/api/v1/library").json()["total"] == 0


def test_failed_or_empty_preview_does_not_change_existing_library(client, app, register, linked):
    finish(client, commit(client, preview(client), [620]))
    before = client.get("/api/v1/library").json()["items"]
    app.state.steam = RealSteam(app.state.settings, httpx.MockTransport(lambda request: httpx.Response(200, json={"response": {"game_count": 0}})))
    assert preview(client)["items"] == []
    app.state.steam = RealSteam(app.state.settings, httpx.MockTransport(lambda request: httpx.Response(200, json={"response": {"game_count": 3, "games": GAMES[:1]}})))
    failure = write(client, "POST", PATH + "/previews")
    assert failure.status_code == 503 and failure.json()["error"]["code"] == "STEAM_PARTIAL_RESPONSE"
    assert client.get("/api/v1/library").json()["items"] == before
