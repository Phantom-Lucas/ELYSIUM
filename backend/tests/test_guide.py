import json
from uuid import uuid4

from sqlalchemy import select

from app.integrations.guide import DRAFT, UNDERSTAND, VERIFY, GuideAgent
from app.models import ChatSession, QueueItem

from .conftest import write
from .test_recommendation import wait_for

TERRARIA_QUOTE = "The current stage permits preparation before tackling the requested encounter."
PORTAL_QUOTE = "Look for a surface that lets you gain momentum while remaining in this chamber."


class GuideModelFixture:
    available = True

    def __init__(self):
        self.inputs = []
        self.reject_spoiler = False
        self.unmatched_quote = False

    async def json(self, instructions, data, **_):
        self.inputs.append((instructions, data))
        terraria = data["game"] == "Terraria"
        if instructions == UNDERSTAND:
            return {
                "terms": ["mechanical bosses preparation"] if terraria else ["test chamber 15 momentum"],
                "version_sensitive": terraria,
                "progress_sensitive": terraria,
            }
        if instructions == DRAFT:
            quote = TERRARIA_QUOTE if terraria else PORTAL_QUOTE
            text = "先观察能改变速度的表面。"
            if terraria:
                text = {
                    "ask": "优先准备补给和移动空间。",
                    "deepen": "先整理补给，再检查可移动的路径。",
                    "feedback": "改用开阔的平面准备一个不同的移动路线。",
                }.get(data["action"], "先检查补给是否足够。")
            if self.reject_spoiler:
                text = "揭晓后续关卡的完整解法。"
            if self.unmatched_quote:
                quote = "An excerpt that the search engine did not return."
            return {"steps": [{"text": text, "quotes": [{"source": 1, "quote": quote}]}]}
        assert instructions == VERIFY
        return {
            "checks": [
                {
                    "step": 1,
                    "supported": True,
                    "scope_ok": not self.reject_spoiler,
                    "depth_ok": not self.reject_spoiler,
                    "version_ok": True,
                    "progress_ok": True,
                    "new_when_needed": True,
                    "quote_safe": False,
                }
            ]
        }


class GuideSearchFixture:
    available = True

    def __init__(self):
        self.queries = []

    async def search(self, query):
        self.queries.append(query)
        game, appid, quote = (
            ("Terraria", 105600, TERRARIA_QUOTE)
            if "Terraria" in query
            else (
                "Portal 2",
                620,
                PORTAL_QUOTE,
            )
        )
        return [
            {
                "url": "https://steamcommunity.com/app/999999/guides/",
                "title": game,
                "content": "Another game.",
            },
            {"url": f"https://steamcommunity.com/app/{appid}/guides/", "title": game, "content": quote},
        ]


def start_guide(app, client, title, appid, *, retention="session"):
    agent = GuideAgent(app.state.settings)
    agent.model, agent.search = GuideModelFixture(), GuideSearchFixture()
    app.state.providers.guide = agent
    entry = (
        write(client, "POST", "/library", {"display_name": title, "steam_app_id": appid})
        .raise_for_status()
        .json()
    )
    chat = (
        write(
            client,
            "POST",
            "/chat-sessions",
            {
                "kind": "guide",
                "game_ref": entry["game_ref"],
                "retention": retention,
            },
        )
        .raise_for_status()
        .json()
    )
    return agent, entry, chat


def finish_turn(client, chat, message="怎么准备机械 Boss？", **params):
    task = (
        write(
            client,
            "POST",
            f"/chat-sessions/{chat['id']}/turns",
            {
                "client_request_id": str(uuid4()),
                "action": "ask",
                "message": message,
                **params,
            },
        )
        .raise_for_status()
        .json()
    )
    finished = wait_for(
        lambda: client.get("/api/v1/requests/" + task["request_id"]),
        lambda value: value["status"] not in {"queued", "running"},
    )
    return task, finished


def test_terraria_guide_clarifies_reads_opted_in_record_and_deepens_within_scope(client, app, register):
    agent, entry, chat = start_guide(app, client, "Terraria", 105600, retention="saved_30d")
    denied = write(
        client,
        "POST",
        f"/chat-sessions/{chat['id']}/turns",
        {
            "client_request_id": str(uuid4()),
            "action": "ask",
            "message": "怎么准备？",
        },
    )
    assert denied.status_code == 403
    write(client, "PATCH", "/me/settings", {"ai_context_consent": True}).raise_for_status()
    write(
        client,
        "POST",
        "/personal-info/items",
        {
            "operation_id": str(uuid4()),
            "scope": "game",
            "library_entry_id": entry["id"],
            "expected_revision": 0,
            "category": "当前进度",
            "value": "已进入困难模式",
        },
    ).raise_for_status()

    _, no_version = finish_turn(client, chat, use_personal_record=False)
    assert no_version["status"] == "awaiting_input"
    assert "游戏版本是什么" in no_version["result"]["content"]
    _, unknown = finish_turn(client, chat, game_version="1.4.4", use_personal_record=False)
    assert unknown["status"] == "awaiting_input", unknown
    assert "到了哪一关" in unknown["result"]["content"]
    assert agent.model.inputs[-1][1]["record_summary"] == {}
    assert agent.search.queries == []

    task, hint = finish_turn(
        client,
        chat,
        "使用已记录的进度",
        use_personal_record=True,
        help_depth="hint",
        spoiler_scope="current_progress",
    )
    answer = hint["result"]
    assert hint["status"] == "succeeded", hint
    assert answer["guide"]["game_version"] == "1.4.4"
    assert answer["guide"]["depth"] == "hint"
    assert answer["guide"]["steps"][0]["source_ids"] == [answer["evidence"][0]["source_id"]]
    assert answer["evidence"][0]["url"] == "https://steamcommunity.com/app/105600/guides/"
    assert answer["evidence"][0]["excerpt"] == ""
    assert answer["state_patch"] == {}
    assert all("已进入困难模式" not in query for query in agent.search.queries)

    response = client.get(task["events_url"]).raise_for_status()
    events = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: ")]
    assert {"guide_records", "guide_search", "guide_verify", "guide_checked"} <= {
        row["data"].get("stage") for row in events if row.get("type") == "status"
    }
    assert TERRARIA_QUOTE not in response.text

    searched = len(agent.search.queries)
    _, detailed = finish_turn(client, chat, "再具体一点", action="deepen")
    assert detailed["status"] == "succeeded", detailed
    assert detailed["result"]["guide"]["depth"] == "detailed"
    assert detailed["result"]["guide"]["spoiler_scope"] == "current_progress"
    assert len(agent.search.queries) == searched
    assert detailed["result"]["guide"]["steps"] != answer["guide"]["steps"]

    _, alternate = finish_turn(client, chat, "这个位置试过了，还是不行。", action="feedback")
    assert alternate["status"] == "succeeded", alternate
    assert alternate["result"]["guide"]["steps"] != detailed["result"]["guide"]["steps"]
    assert len(agent.search.queries) > searched
    with app.state.db.session() as db:
        assert db.get(ChatSession, chat["id"]).state_json["guide_previous"]["sources"]
        assert db.scalars(select(QueueItem)).all() == []
    assert agent.model.inputs[-1][1]["conditions"]["position"] == "已进入困难模式"

    _, renewed = finish_turn(client, chat, "再详细一点", action="deepen", use_personal_record=False)
    assert renewed["status"] == "awaiting_input", renewed
    assert agent.model.inputs[-1][1]["record_summary"] == {}


def test_portal_guide_rejects_spoilers_and_unmatched_evidence(client, app, register):
    agent, _, chat = start_guide(app, client, "Portal 2", 620)
    write(client, "PATCH", "/me/settings", {"ai_context_consent": True}).raise_for_status()
    agent.model.reject_spoiler = True
    _, blocked = finish_turn(client, chat, "只给第 15 号测试室一点提示", help_depth="hint")
    assert blocked["status"] == "awaiting_input"
    assert blocked["result"]["guide"] is None and blocked["result"]["evidence"] == []
    assert "完整解法" not in blocked["result"]["content"]

    agent.model.reject_spoiler = False
    agent.model.unmatched_quote = True
    _, unmatched = finish_turn(client, chat, "只给一条方向提示", help_depth="hint")
    assert unmatched["status"] == "awaiting_input"
    assert unmatched["result"]["evidence"] == []
    agent.model.unmatched_quote = False
    _, grounded = finish_turn(client, chat, "还是只想要提示", help_depth="hint")
    assert grounded["status"] == "succeeded", grounded
    assert grounded["result"]["guide"]["steps"][0]["text"] == "先观察能改变速度的表面。"
    assert grounded["result"]["evidence"][0]["url"] == "https://steamcommunity.com/app/620/guides/"
