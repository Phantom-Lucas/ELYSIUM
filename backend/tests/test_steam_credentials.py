import asyncio
import threading
import time
from uuid import uuid4

import httpx
import pytest
from cryptography.fernet import InvalidToken
from fastapi.testclient import TestClient

from app.core import AppError
from app.models import ImportJob, SteamApiCredential, SteamLink
from app.steam import RealSteam, SteamGame, merge_import
from app.steam_credentials import credential_cipher, effective_steam_key

from .conftest import write

KEY = "0123456789ABCDEF0123456789ABCDEF"
NEXT_KEY = "FEDCBA9876543210FEDCBA9876543210"
KEY_PATH = "/integrations/steam/api-key"


def test_key_requires_session_csrf_and_valid_input(client, app, register):
    assert client.put("/api/v1" + KEY_PATH, json={"api_key": KEY}).status_code == 403
    anonymous = TestClient(app)
    assert write(anonymous, "PUT", KEY_PATH, {"api_key": KEY}).status_code == 401
    for invalid in ("short", "中文" * 16, "sensitive value with spaces", KEY + "\n"):
        result = write(client, "PUT", KEY_PATH, {"api_key": invalid})
        assert result.status_code == 422
        assert invalid not in result.text
        assert "input" not in result.json()["error"]["details"]["fields"][0]
    with app.state.db.session() as db:
        assert db.get(SteamApiCredential, register["id"]) is None


def test_encrypted_key_is_user_scoped_and_server_fallback_is_preserved(client, app, register):
    app.state.settings.steam_web_api_key = "server-key-fixture"
    saved = write(client, "PUT", KEY_PATH, {"api_key": KEY})
    assert saved.status_code == 200
    assert saved.json()["api_key_source"] == "user"
    assert KEY not in saved.text
    assert set(saved.json()) == {"api_key_configured", "api_key_source", "api_key_updated_at"}
    with app.state.db.session() as db:
        row = db.get(SteamApiCredential, register["id"])
        ciphertext = row.encrypted_key
        assert KEY not in ciphertext
        assert effective_steam_key(db, app.state.settings, register["id"]) == KEY
        with pytest.raises(InvalidToken):
            credential_cipher(app.state.settings, "another-user").decrypt(ciphertext.encode())
    second = TestClient(app)
    other = write(second, "POST", "/auth/register", {"username": "other-player", "password": "correct-horse-2026"})
    assert other.status_code == 201
    assert second.get("/api/v1/integrations/steam").json()["api_key_source"] == "server"
    assert write(second, "DELETE", KEY_PATH).status_code == 204
    assert client.get("/api/v1/integrations/steam").json()["api_key_source"] == "user"
    assert write(client, "DELETE", KEY_PATH).status_code == 204
    assert client.get("/api/v1/integrations/steam").json()["api_key_source"] == "server"
    assert app.state.settings.steam_web_api_key == "server-key-fixture"


def test_saved_key_drives_real_adapter_without_server_key_and_update_fences_import(client, app, register):
    seen = threading.Event()
    release = threading.Event()
    headers_seen = []

    async def handler(request):
        headers_seen.append(request.headers["x-webapi-key"])
        assert "key" not in request.url.params
        seen.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return httpx.Response(200, json={"response": {"game_count": 0}})

    app.state.steam = RealSteam(app.state.settings, httpx.MockTransport(handler))
    assert not app.state.settings.steam_web_api_key
    assert write(client, "PUT", KEY_PATH, {"api_key": KEY}).status_code == 200
    with app.state.db.session() as db:
        db.add(SteamLink(user_id=register["id"], steam_id="76561198000000000"))
        db.commit()
    result = write(client, "POST", "/integrations/steam/imports", headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 202, result.text
    job_id = result.json()["id"]
    try:
        assert seen.wait(3), "Real adapter was not called"
        assert headers_seen == [KEY]
        assert write(client, "PUT", KEY_PATH, {"api_key": NEXT_KEY}).status_code == 200
        with app.state.db.session() as db:
            assert db.get(ImportJob, job_id).error_code == "STEAM_KEY_CHANGED"
            assert merge_import(db, job_id, [SteamGame(appid=620, name="Late response", playtime_forever=0)]) == {}
            assert effective_steam_key(db, app.state.settings, register["id"]) == NEXT_KEY
    finally:
        release.set()
    assert client.get("/api/v1/library").json()["total"] == 0
    # The next actual adapter call uses the replacement immediately, without a restart.
    result = write(client, "POST", "/integrations/steam/imports", headers={"Idempotency-Key": str(uuid4())})
    assert result.status_code == 202
    for _ in range(100):
        status = client.get("/api/v1/integrations/steam/imports/" + result.json()["id"]).json()["status"]
        if status == "succeeded":
            break
        time.sleep(0.01)
    assert status == "succeeded"
    assert headers_seen[-1] == NEXT_KEY


def test_clear_cancels_import_and_secret_rotation_allows_replacement(client, app, register):
    write(client, "PUT", KEY_PATH, {"api_key": KEY})
    with app.state.db.session() as db:
        job = ImportJob(user_id=register["id"], steam_id="76561198000000000", link_revision="unused", idempotency_key=str(uuid4()))
        db.add(job)
        db.commit()
        job_id = job.id
        app.state.settings.session_secret = "rotated-session-secret-long-enough-for-this-test"
        with pytest.raises(AppError) as caught:
            effective_steam_key(db, app.state.settings, register["id"])
        assert caught.value.code == "STEAM_KEY_UNREADABLE"
    # New CSRF token is signed with the new secret; existing auth remains database-backed.
    assert write(client, "PUT", KEY_PATH, {"api_key": NEXT_KEY}).status_code == 200
    with app.state.db.session() as db:
        assert effective_steam_key(db, app.state.settings, register["id"]) == NEXT_KEY
        assert db.get(ImportJob, job_id).status == "cancelled"
        db.add(ImportJob(user_id=register["id"], steam_id="76561198000000000", link_revision="unused", idempotency_key=str(uuid4())))
        db.commit()
    assert write(client, "DELETE", KEY_PATH).status_code == 204
    state = client.get("/api/v1/integrations/steam").json()
    assert not state["api_key_configured"] and state["api_key_source"] is None
    assert state["latest_import"]["status"] == "cancelled"
    with app.state.db.session() as db:
        assert effective_steam_key(db, app.state.settings, register["id"]) == ""


def test_secret_is_not_exported_or_logged_and_account_deletion_removes_it(client, app, register):
    write(client, "PUT", KEY_PATH, {"api_key": KEY})
    export = write(client, "POST", "/me/exports").json()
    for _ in range(100):
        status = client.get("/api/v1/me/exports/" + export["id"]).json()
        if status["status"] == "succeeded":
            break
        time.sleep(0.01)
    exported = client.get(status["download_url"]).text
    assert KEY not in exported and "encrypted_key" not in exported
    assert "steam_api_credentials" not in exported
    assert KEY not in (app.state.settings.runtime_dir / "logs/events.jsonl").read_text(encoding="utf-8")
    deletion = write(client, "DELETE", "/me", {"password": "correct-horse-2026"}).json()
    for _ in range(100):
        status = client.get("/api/v1/me/deletion-status", params={"job_id": deletion["id"]}, headers={"Authorization": "Bearer " + deletion["status_token"]}).json()
        if status["status"] == "completed":
            break
        time.sleep(0.01)
    assert status["status"] == "completed"
    with app.state.db.session() as db:
        assert db.get(SteamApiCredential, register["id"]) is None
