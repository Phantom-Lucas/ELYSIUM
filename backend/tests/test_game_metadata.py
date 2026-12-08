import asyncio
from threading import Event
from uuid import uuid4

import httpx
from fastapi.testclient import TestClient

from app.game_metadata import fetch_steam_metadata, field
from app.library_analysis import read_library_games
from app.models import SteamLink
from app.steam import RealSteam

from .conftest import write
from .test_recommendation import enable_ai, wait_for

APP_ID = 294100
STORE = f"https://store.steampowered.com/app/{APP_ID}/"


async def test_public_store_fetch_reads_description_and_real_community_tags(monkeypatch):
    original_client = httpx.AsyncClient

    def reply(request):
        assert request.url.params["l"] == "schinese" and not request.headers.get("Authorization")
        if request.url.path == "/api/appdetails":
            return httpx.Response(200, json={str(APP_ID): {"success": True, "data": {
                "type": "game", "steam_appid": APP_ID, "name": "公开商店名称",
                "short_description": "<p>经营一座殖民地</p>", "genres": [{"description": "模拟"}],
            }}})
        assert request.url.path == f"/app/{APP_ID}/"
        return httpx.Response(200, text='<a class="app_tag">殖民模拟</a><a class="app_tag">管理</a>')

    monkeypatch.setattr(httpx, "AsyncClient", lambda **kwargs: original_client(
        transport=httpx.MockTransport(reply), **kwargs,
    ))
    result = await fetch_steam_metadata(APP_ID)
    assert result["description"]["value"] == "经营一座殖民地"
    assert result["genres"] == ["模拟"]
    assert result["tags"]["value"] == ["殖民模拟", "管理"]
    assert result["tags"]["source"] == "steam_store"


def test_import_succeeds_before_metadata_and_cached_tags_reach_recommendation(app, client, register):
    pending, release = Event(), Event()
    calls = []

    async def fetch(app_id):
        calls.append(app_id)
        pending.set()
        while not release.is_set():
            await asyncio.sleep(0.01)
        return {
            "name": "公开商店名称", "genres": ["模拟"],
            "tags": field(["殖民模拟"], "steam_store", STORE),
            "description": field("经营一座殖民地", "steam_store", STORE),
        }

    def steam_response(_request):
        return httpx.Response(200, json={"response": {"game_count": 1, "games": [
            {"appid": APP_ID, "name": "平台游戏名称", "playtime_forever": 120},
        ]}})

    app.state.settings.steam_web_api_key = "fixture-key"
    app.state.steam = RealSteam(app.state.settings, httpx.MockTransport(steam_response))
    app.state.game_metadata.fetch = fetch
    with app.state.db.session() as db:
        db.add(SteamLink(user_id=register["id"], steam_id="76561198000000000"))
        db.commit()
    task = write(client, "POST", "/integrations/steam/imports", headers={"Idempotency-Key": str(uuid4())})
    task.raise_for_status()
    try:
        import_job = wait_for(
            lambda: client.get(f"/api/v1/integrations/steam/imports/{task.json()['id']}"),
            lambda job: job["status"] == "succeeded",
        )
        assert import_job["counts"]["added"] == 1
        assert pending.wait(3)
        assert client.get("/api/v1/library-metadata").json()["running"] == 1
        entry = client.get("/api/v1/library").json()["items"][0]
        assert entry["store_metadata"] is None
        write(client, "PATCH", f"/library/{entry['id']}", {
            "expected_revision": entry["revision"], "tags": "自己的标签", "note": "原创笔记",
        }).raise_for_status()
    finally:
        release.set()
    wait_for(lambda: client.get("/api/v1/library-metadata"), lambda data: data["ready"] == 1)
    result = client.get("/api/v1/library").json()["items"][0]
    assert result["display_name"] == "平台游戏名称"
    assert result["platform_data"]["playtime_minutes"] == 120
    assert result["store_metadata"]["description"]["value"] == "经营一座殖民地"
    assert {fact["type"]: fact["value"] for fact in result["facts"]}["user_note"] == "原创笔记"
    with app.state.db.session() as db:
        [candidate] = read_library_games(db, register["id"], candidates_only=True)
        assert set(candidate.tags) == {"殖民模拟", "模拟", "自己的标签"}

    second = TestClient(app)
    write(second, "POST", "/auth/register", {
        "username": "other-player", "password": "another-test-password",
    }).raise_for_status()
    assert second.get("/api/v1/library-metadata").json()["total"] == 0
    write(second, "POST", "/library", {"display_name": "第二个账号的游戏", "steam_app_id": APP_ID}).raise_for_status()
    assert write(second, "POST", "/library-metadata/refresh").raise_for_status().json()["ready"] == 1
    assert second.get("/api/v1/library").json()["items"][0]["facts"] == []
    assert calls == [APP_ID]


def test_backfill_can_use_ai_for_missing_fields_only_after_consent(app, client, register):
    excerpt = "Players manage a colony and decide which jobs the settlers do."
    seen = []

    class Search:
        available = True

        async def search(self, query):
            assert "商店名称" in query and "我的私有名字" not in query
            seen.append("search")
            return [{"url": STORE, "title": "商店名称", "content": excerpt}]

    class Model:
        available = True

        async def json(self, _prompt, data):
            assert data["missing"] == ["tags"]
            return {"source": 1, "quote": excerpt, "tags": ["殖民模拟"], "summary": "AI 文案"}

    async def fetch(_app_id):
        return {"name": "商店名称", "description": field("原版简介", "steam_store", STORE)}

    app.state.game_metadata.fetch = fetch
    app.state.game_metadata.model = Model()
    app.state.game_metadata.search = Search()
    write(client, "POST", "/library", {"display_name": "我的私有名字", "steam_app_id": APP_ID}).raise_for_status()
    assert write(client, "POST", "/library-metadata/refresh").json()["ai_fallback_available"] is False
    wait_for(lambda: client.get("/api/v1/library-metadata"), lambda data: data["partial"] == 1)
    assert seen == []

    enable_ai(client)
    assert write(client, "POST", "/library-metadata/refresh").json()["ai_fallback_available"] is True
    wait_for(lambda: client.get("/api/v1/library-metadata"), lambda data: data["ready"] == 1)
    info = client.get("/api/v1/library").json()["items"][0]["store_metadata"]
    assert info["tags"]["source"] == "inference" and info["tags"]["quote"] == excerpt
    assert info["description"]["value"] == "原版简介"
