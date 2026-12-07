import json
import re
from time import monotonic, sleep
from uuid import uuid4

import httpx
import pytest

from app.core import Settings, now
from app.integrations.recommendation import RecommendationAgent, supported_duration
from app.integrations.recommendation_clients import RecommendationModel, TavilySearch
from app.models import GameRef, LibraryAnalysis, LibraryEntry, SteamPlaytimeEstimate

from .conftest import write


def wait_for(read, completed):
    deadline = monotonic() + 8
    while monotonic() < deadline:
        value = read().raise_for_status().json()
        if completed(value):
            return value
        sleep(0.02)
    raise AssertionError("Background operation did not complete")


def enable_ai(client):
    return write(client, "PATCH", "/me/settings", {"ai_context_consent": True}).raise_for_status()


def estimate(minutes=45):
    return {
        "median_forever": minutes,
        "average_forever": minutes * 2,
        "tags": ["Exploration"],
        "url": "https://steamspy.com/api.php?request=appdetails&appid=620",
    }


def test_library_analysis_covers_all_pages_and_refresh_reuses_public_estimates(app, client, register):
    assert write(client, "POST", "/library-analysis/refresh").status_code == 403
    enable_ai(client)
    app.state.library_analysis.fetch_estimate = unexpected_steam_request
    user_id = register["id"]
    with app.state.db.session() as db:
        for index in range(104):
            ref = GameRef(id=str(uuid4()))
            db.add(ref)
            db.add(
                LibraryEntry(
                    user_id=user_id,
                    game_ref=ref.id,
                    display_name=f"Manual {index}",
                    hidden=index == 0,
                    archived=index == 1,
                )
            )
        db.commit()
    entry = (
        write(
            client,
            "POST",
            "/library",
            {
                "display_name": "Short Explorer",
                "steam_app_id": 620,
                "manual_playtime_minutes": 90,
            },
        )
        .raise_for_status()
        .json()
    )
    with app.state.db.session() as db:
        db.add(SteamPlaytimeEstimate(app_id=620, data=estimate(), fetched_at=now()))
        db.commit()

    def read():
        return client.get("/api/v1/library-analysis?include_games=true")

    assert write(client, "POST", "/library-analysis/refresh").status_code == 202
    first = wait_for(read, lambda value: value["status"] in {"ready", "failed"})
    assert first["status"] == "ready"
    assert first["result"]["total"] == 105
    assert first["result"]["with_baseline"] == 1
    assert len(first["result"]["games"]) == 105
    assert {row["title"] for row in first["result"]["games"]} >= {"Manual 0", "Manual 1"}
    assert first["result"]["preferences"][0]["tag"] == "探索"
    assert next(row for row in first["result"]["games"] if row["entry_id"] == entry["id"])["ratio"] == 2
    assert "games" not in client.get("/api/v1/library-analysis").json()["result"]
    assert write(client, "POST", "/library-analysis/refresh").status_code == 202
    second = wait_for(read, lambda value: value["status"] in {"ready", "failed"})
    assert second["status"] == "ready" and second["result"]["total"] == 105
    removed = write(client, "DELETE", f"/library/{entry['id']}?expected_revision={entry['revision']}")
    assert removed.status_code == 204
    assert read().json()["result"] is None


async def unexpected_steam_request(*_):
    raise AssertionError("Expected the persisted Steam estimate to be reused")


class ModelFixture:
    available = True

    async def json(self, _instructions, data, **_):
        if "request" in data:
            return {"minutes": 30, "energy": "low", "experience": ["探索"]}
        return {
            "facts": [
                {
                    "game": game["game"],
                    "source": 1,
                    "quote": game["sources"][0]["excerpt"],
                    "session_minutes": 20 if "20 minutes" in game["sources"][0]["excerpt"] else 90,
                }
                for game in data["games"]
            ]
        }


class SearchFixture:
    available = True

    def __init__(self):
        self.queries = []
        self.timeout = False

    async def search(self, query):
        self.queries.append(query)
        if self.timeout:
            raise httpx.ReadTimeout("fixture")
        app_id = re.search(r"Steam AppID (\d+)", query)[1]
        title = "Long Expedition" if app_id == "6000" else f"Quiet Explorer {int(app_id) - 6000}"
        return [
            {
                "url": f"https://store.steampowered.com/app/{app_id}/",
                "title": title,
                "content": "A typical run lasts 15 to 20 minutes."
                if title != "Long Expedition"
                else "A typical run lasts 90 minutes.",
            }
        ]


def test_in_library_recommendation_streams_verified_results_and_replaces(app, client, register):
    enable_ai(client)
    agent = RecommendationAgent(app.state.settings)
    agent.model, agent.search = ModelFixture(), SearchFixture()
    app.state.providers.recommendation = agent
    app.state.library_analysis.fetch_estimate = unexpected_steam_request
    with app.state.db.session() as db:
        # Attach the existing analysis to the final library version below.
        db.add(
            LibraryAnalysis(
                user_id=register["id"],
                status="ready",
                updated_at=now(),
                result={"total": 8, "preferences": [{"tag": "探索", "weight": 2}], "games": []},
            )
        )
        db.commit()
    for index, title in enumerate(["Long Expedition", *(f"Quiet Explorer {i}" for i in range(1, 8))]):
        write(
            client,
            "POST",
            "/library",
            {
                "display_name": title,
                "steam_app_id": 6000 + index,
                "tags": "探索 / 放松",
            },
        ).raise_for_status()
    hidden = (
        write(
            client,
            "POST",
            "/library",
            {
                "display_name": "Hidden Explorer",
                "steam_app_id": 7000,
                "tags": "探索",
            },
        )
        .raise_for_status()
        .json()
    )
    write(
        client,
        "PATCH",
        f"/library/{hidden['id']}",
        {
            "expected_revision": hidden["revision"],
            "hidden": True,
        },
    ).raise_for_status()
    with app.state.db.session() as db:
        db.get(LibraryAnalysis, register["id"]).dirty = False
        db.commit()
    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).raise_for_status().json()

    def turn(action):
        task = (
            write(
                client,
                "POST",
                f"/chat-sessions/{chat['id']}/turns",
                {
                    "client_request_id": str(uuid4()),
                    "message": "想轻松探索，只有半小时",
                    "action": action,
                },
            )
            .raise_for_status()
            .json()
        )
        read = lambda: client.get(f"/api/v1/requests/{task['request_id']}")
        value = wait_for(read, lambda row: row["status"] not in {"queued", "running"})
        return task, value

    task, first = turn("recommend")
    assert first["status"] == "succeeded", first
    candidates = first["result"]["candidates"]
    assert len(candidates) == 3
    assert all(row["title"].startswith("Quiet Explorer") and row["evidence"] for row in candidates)
    response = client.get(task["events_url"])
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert {"conditions", "library", "search", "evidence", "personal", "selection"} <= {
        row["data"].get("stage") for row in events if row.get("type") == "status"
    }
    assert sum(row.get("type") == "result" for row in events) == 1
    _, second = turn("replace")
    assert second["status"] == "succeeded", second
    new_refs = [row["game_ref"] for row in second["result"]["candidates"]]
    assert set(new_refs).isdisjoint(row["game_ref"] for row in candidates)
    queue = client.get("/api/v1/suggested-queue").json()
    assert [row["game_ref"] for row in queue["items"]][: len(new_refs)] == new_refs
    assert all("Steam AppID 7000" not in query for query in agent.search.queries)

    agent.search.timeout = True
    _, scarce = turn("recommend")
    assert scarce["status"] == "awaiting_input"
    assert scarce["result"]["kind"] == "clarification"
    assert client.get("/api/v1/suggested-queue").json() == queue
    assert client.get("/api/v1/library-analysis").json()["status"] == "ready"


def test_duration_requires_a_single_session_and_uses_the_upper_bound():
    assert supported_duration("A typical run takes 15–25 minutes.", 25) == 25
    assert supported_duration("A typical run takes 15–25 minutes.", 15) is None
    assert supported_duration("You need 25 minutes to beat the game.", 25) is None
    assert supported_duration("Each round takes at least 25 minutes.", 25) is None


@pytest.mark.parametrize(
    "host, model", [("qwen.example", "qwen-plus"), ("deepseek.example", "deepseek-chat")]
)
async def test_model_configuration_and_tavily_use_their_respective_http_contracts(monkeypatch, host, model):
    async_client = httpx.AsyncClient
    calls = []

    def upstream(request):
        calls.append((request.url.host, request.url.path))
        payload = json.loads(request.content)
        if request.url.host == host:
            assert request.headers["Authorization"] == "Bearer model-fixture"
            assert payload["model"] == model and payload["response_format"] == {"type": "json_object"}
            return httpx.Response(200, json={"choices": [{"message": {"content": '{"minutes":25}'}}]})
        assert request.headers["Authorization"] == "Bearer search-fixture"
        assert payload["query"] == "Steam AppID 620 单局时长"
        return httpx.Response(
            200,
            json={
                "results": [
                    {
                        "url": "https://store.steampowered.com/app/620/",
                        "title": "Portal 2",
                        "content": "Gameplay",
                    },
                ]
            },
        )

    monkeypatch.setattr(
        httpx, "AsyncClient", lambda **kwargs: async_client(transport=httpx.MockTransport(upstream), **kwargs)
    )
    service = RecommendationModel(
        Settings(
            recommendation_model_base_url=f"https://{host}/v1",
            recommendation_model_api_key="model-fixture",
            recommendation_model=model,
        )
    )
    assert await service.json("Answer in JSON", {"request": "only 25 minutes"}) == {"minutes": 25}
    assert (await TavilySearch("search-fixture").search("Steam AppID 620 单局时长"))[0]["title"] == "Portal 2"
    assert calls == [(host, "/v1/chat/completions"), ("api.tavily.com", "/search")]
