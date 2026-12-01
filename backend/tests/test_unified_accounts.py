import time
from pathlib import Path
from uuid import uuid4

import httpx
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.models import LibraryEntry, SteamLink, User
from app.security import password_hasher
from app.steam import RealSteam

from .conftest import write


def register_personal(client):
    result = write(client, "POST", "/auth/register", {"username": "personal", "password": "correct-horse-2026"})
    assert result.status_code == 201
    assert result.json()["mode"] == "real"
    return result.json()


def wait_import(client, job):
    assert job.status_code == 202, job.text
    for _ in range(100):
        result = client.get("/api/v1/integrations/steam/imports/" + job.json()["id"]).json()
        if result["status"] not in {"queued", "running"}:
            return result
        time.sleep(0.01)
    raise AssertionError("Import did not finish")


def test_one_site_offers_both_accounts_with_isolated_library_and_key(app):
    app.state.settings.app_mode = "unified"
    with TestClient(app) as personal:
        assert personal.get("/api/v1/capabilities").json()["demo_available"]
        register_personal(personal)
        assert personal.get("/api/v1/library").json()["total"] == 0
        demo = TestClient(app)
        result = write(demo, "POST", "/auth/demo")
        assert result.status_code == 200 and result.json()["mode"] == "demo"
        sample = demo.get("/api/v1/library").json()["items"][0]
        assert personal.get("/api/v1/library/" + sample["id"]).status_code == 404
        own = write(personal, "POST", "/library", {"display_name": "My own game"}).json()
        assert demo.get("/api/v1/library/" + own["id"]).status_code == 404
        saved = write(personal, "PUT", "/integrations/steam/api-key", {"api_key": "0123456789ABCDEF0123456789ABCDEF"})
        assert saved.status_code == 200
        assert demo.get("/api/v1/integrations/steam").json()["api_key_source"] is None
        assert write(demo, "PUT", "/integrations/steam/api-key", {"api_key": "0123456789ABCDEF0123456789ABCDEF"}).status_code == 400
        assert write(demo, "DELETE", "/me", {"password": "ElysiumDemo2026"}).status_code == 409
        assert write(demo, "POST", "/auth/logout").status_code == 204
        assert personal.get("/api/v1/me").json()["mode"] == "real"


def test_same_import_endpoint_routes_by_account_never_by_user_supplied_scenario(app):
    app.state.settings.app_mode = "unified"
    calls = []

    def handler(request):
        calls.append(request)
        assert request.headers["x-webapi-key"] == "0123456789ABCDEF0123456789ABCDEF"
        return httpx.Response(200, json={"response": {"game_count": 1, "games": [{"appid": 620, "name": "Real upstream fixture", "playtime_forever": 12}]}})

    app.state.steam = RealSteam(app.state.settings, httpx.MockTransport(handler))
    with TestClient(app) as personal:
        user = register_personal(personal)
        demo = TestClient(app)
        write(demo, "POST", "/auth/demo")
        # Use the lifespan-owning client's event loop for the background demo import.
        saved_cookies = httpx.Cookies(personal.cookies)
        personal.cookies = demo.cookies
        result = wait_import(personal, write(personal, "POST", "/integrations/steam/imports?scenario=timeout", headers={"Idempotency-Key": str(uuid4())}))
        personal.cookies = saved_cookies
        assert result["error_code"] == "STEAM_TIMEOUT" and not calls
        real_link = write(personal, "POST", "/integrations/steam/link").json()
        assert real_link["redirect_url"].startswith("https://steamcommunity.com/openid/")
        with app.state.db.session() as db:
            assert db.get(SteamLink, user["id"]) is None
            db.add(SteamLink(user_id=user["id"], steam_id="76561198000000000"))
            db.commit()
        assert write(personal, "POST", "/integrations/steam/imports?scenario=timeout", headers={"Idempotency-Key": str(uuid4())}).status_code == 422
        missing = write(personal, "POST", "/integrations/steam/imports", headers={"Idempotency-Key": str(uuid4())})
        assert missing.json()["error"]["code"] == "STEAM_NOT_CONFIGURED" and not calls
        write(personal, "PUT", "/integrations/steam/api-key", {"api_key": "0123456789ABCDEF0123456789ABCDEF"})
        result = wait_import(personal, write(personal, "POST", "/integrations/steam/imports", headers={"Idempotency-Key": str(uuid4())}))
        assert result["status"] == "succeeded" and len(calls) == 1
        library = personal.get("/api/v1/library").json()
        assert library["total"] == 1 and library["items"][0]["display_name"] == "Real upstream fixture"
        assert demo.get("/api/v1/library").json()["total"] > 1


def test_personal_account_cannot_opt_into_demo_by_request_and_demo_callback_is_rejected(app):
    app.state.settings.app_mode = "unified"
    with TestClient(app) as client:
        forged = write(client, "POST", "/auth/register", {"username": "forged", "password": "correct-horse-2026", "is_demo": True})
        assert forged.status_code == 422
        normal = register_personal(client)
        assert write(client, "PATCH", "/me/settings", {"is_demo": True}).status_code == 422
        assert client.get("/api/v1/me").json()["mode"] == "real"
        write(client, "POST", "/auth/demo")
        assert client.get("/api/v1/integrations/steam/callback?state=example").status_code == 400
        with app.state.db.session() as db:
            assert not db.get(User, normal["id"]).is_demo


def test_old_demo_database_upgrade_preserves_registered_accounts_and_archived_records(app, monkeypatch):
    monkeypatch.setenv("DATABASE_URL", app.state.settings.database_url)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(config, "0002")
    demo_id, personal_id = str(uuid4()), str(uuid4())
    entries = [str(uuid4()) for _ in range(4)]
    encoded = password_hasher.hash("correct-horse-2026")
    with app.state.db.engine.begin() as db:
        db.execute(text("INSERT INTO runtime_metadata (key,value) VALUES ('app_mode','demo'),('demo_reference_ui_v2','installed')"))
        for user_id, name in ((demo_id, "demo"), (personal_id, "existing")):
            db.execute(text("INSERT INTO users (id,username,password_hash,status,created_at,ai_context_consent,default_retention) VALUES (:id,:name,:password,'active',now(),false,'session')"), {"id": user_id, "name": name, "password": encoded})
            db.execute(text("INSERT INTO steam_links (user_id,steam_id,revision,linked_at) VALUES (:id,:steam,:revision,now())"), {"id": user_id, "steam": "demo-" + user_id[:12], "revision": str(uuid4())})
        for index, entry_id in enumerate(entries):
            game = str(uuid4())
            db.execute(text("INSERT INTO game_refs (id,platform,identity_status) VALUES (:id,'manual','unmatched')"), {"id": game})
            db.execute(text("INSERT INTO library_entries (id,user_id,game_ref,display_name,name_overridden,ownership,hidden,archived,revision,created_at) VALUES (:id,:user,:game,'Existing record',false,'owned',false,:archived,1,now())"), {"id": entry_id, "user": demo_id if index < 3 else personal_id, "game": game, "archived": index < 3})
    command.upgrade(config, "head")
    app.state.settings.app_mode = "unified"
    with TestClient(app) as client:
        result = write(client, "POST", "/auth/login", {"username": "existing", "password": "correct-horse-2026"})
        assert result.status_code == 200 and result.json()["mode"] == "real"
        assert client.get("/api/v1/library").json()["items"][0]["id"] == entries[-1]
        with app.state.db.session() as db:
            assert db.get(User, demo_id).is_demo
            assert db.get(SteamLink, personal_id) is None
            assert db.get(SteamLink, demo_id) is not None
            assert {entry.id for entry in db.scalars(select(LibraryEntry))} == set(entries)
            assert all(db.get(LibraryEntry, entry_id).archived for entry_id in entries[:3])
