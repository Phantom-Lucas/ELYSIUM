import json
from uuid import uuid4

import pytest

from app.core import AppError, now
from app.integrations.recommendation import RecommendationAgent
from app.models import LibraryAnalysis
from app.personal_claims import claims_from_message
from app.schemas import AgentEvent

from .conftest import write
from .test_guide import finish_turn, start_guide
from .test_personal_records import add, context, set_policy
from .test_recommendation import ModelFixture, SearchFixture, enable_ai, wait_for


@pytest.mark.parametrize(("kind", "message", "expected"), [
    ("recommendation", "我一直不喜欢回合制，今天也不想玩恐怖。", [("玩法偏好", "不喜欢 回合制")]),
    ("recommendation", "我明确排斥回合制。", [("玩法偏好", "明确排斥 回合制")]),
    ("recommendation", "我平时每次玩半小时。", [("单次游玩时长", "通常每次玩30分钟")]),
    ("recommendation", "我平时每次玩30分钟。", [("单次游玩时长", "通常每次玩30分钟")]),
    ("recommendation", "我平时每次玩30到60分钟。", [("单次游玩时长", "通常每次玩30–60分钟")]),
    ("recommendation", "今晚我能玩30到60分钟。", []),
    ("recommendation", "这次不想玩回合制。", []),
    ("recommendation", "我平时喜欢回合制，别记住，今晚能推荐一款吗？", []),
    ("recommendation", "只玩解谜。", []),
    ("recommendation", "如果以后我不喜欢回合制，再换口味。", []),
    ("recommendation", "我喜欢解谜。我不喜欢解谜。", []),
    ("guide", "我已经击败毁灭者了，接下来怎么准备？", [("当前进度", "已击败毁灭者")]),
    ("guide", "我已经击败毁灭者了吗？", []),
    ("guide", "我已经击败毁灭者，才怪。", []),
    ("guide", "如果我进入困难模式，我已经击败毁灭者了？", []),
    ("guide", "我朋友打过了。我还没有击败毁灭者。", []),
    ("guide", "我另一个存档已通关。", []),
    ("guide", "我已经通关了。", [("游玩状态", "已通关")]),
    ("guide", "这款游戏里我更喜欢潜行。", [("本作玩法倾向", "喜欢 潜行")]),
    ("guide", "我已经打到第三章。", [("当前进度", {"chapter": "第三章"})]),
])
def test_only_supported_explicit_player_statements_are_proposed(kind, message, expected):
    claims = claims_from_message(message, kind)
    assert [(claim.category, claim.value) for claim in claims] == expected
    assert all(claim.quote in message for claim in claims)


def test_guide_uses_grouped_legacy_progress_environment_and_overridable_defaults(client, app, register):
    enable_ai(client)
    agent, entry, chat = start_guide(app, client, "Terraria", 105600)
    add(client, entry, "困难模式", "当前章节")
    add(client, entry, "已击败毁灭者", "当前进度")
    add(client, entry, "1.4.4", "游戏版本")
    add(client, entry, "多人", "游戏模式")
    add(client, entry, {"difficulty": "专家", "mods": "灾厄"}, "游玩环境")
    add(client, value={"help_depth": "detailed", "spoiler_scope": "current_game"}, category="攻略帮助偏好")

    _, initial = finish_turn(client, chat, use_personal_record=True)
    assert initial["status"] == "succeeded"
    assert initial["result"]["guide"]["depth"] == "detailed"
    assert initial["result"]["guide"]["spoiler_scope"] == "current_game"
    data = agent.model.inputs[-1][1]
    assert data["conditions"]["position"] == "困难模式 · 已击败毁灭者"
    assert data["game_environment"] == {"version": "1.4.4", "mode": "多人", "difficulty": "专家", "mods": "灾厄"}

    _, override = finish_turn(client, chat, use_personal_record=True, help_depth="hint", spoiler_scope="current_progress")
    assert override["status"] == "succeeded"
    assert override["result"]["guide"]["depth"] == "hint"
    assert override["result"]["guide"]["spoiler_scope"] == "current_progress"


def test_guide_profile_review_auto_apply_history_and_scope(client, app, register):
    enable_ai(client)
    agent, entry, chat = start_guide(app, client, "Terraria", 105600, retention="saved_30d")
    set_policy(client, category="*", mode="per_category")
    progress_policy = set_policy(client, category="当前进度", mode="review")
    set_policy(client, category="当前目标", mode="automatic")
    message = "我已经击败毁灭者了，我的目标是准备双子魔眼，接下来怎么做？"
    _, no_record = finish_turn(client, chat, message, game_version="1.4.4", use_personal_record=False)
    assert no_record["status"] == "succeeded"
    assert no_record["result"]["personal_updates"] == []
    assert context(client, entry)["items"] == []

    task, captured = finish_turn(client, chat, message, game_version="1.4.4", use_personal_record=True)
    assert captured["status"] == "succeeded", captured
    updates = captured["result"]["personal_updates"]
    assert [(row["categories"], row["status"]) for row in updates] == [
        (["当前目标"], "applied"), (["当前进度"], "pending_review"),
    ]
    assert set(item["category"] for item in context(client, entry)["items"]) == {"当前目标"}
    events = [json.loads(line[6:]) for line in client.get(task["events_url"]).text.splitlines() if line.startswith("data: ")]
    assert next(event["data"] for event in events if event.get("type") == "result")["personal_updates"] == updates
    messages = client.get(f"/api/v1/chat-sessions/{chat['id']}/messages").raise_for_status().json()["items"]
    latest_user, reply = [row for row in messages if row["request_id"] == task["request_id"]]
    assert reply["personal_updates"] == updates
    assert latest_user["personal_updates"] == []
    proposals = client.get("/api/v1/personal-info/proposals").raise_for_status().json()["items"]
    progress = next(item for item in proposals if item["proposal_id"] == updates[1]["proposal_id"])
    assert progress["library_entry_id"] == entry["id"]
    assert progress["evidence_refs"][0]["source_id"] == latest_user["id"]
    assert progress["evidence_refs"][0]["excerpt"] == "我已经击败毁灭者了"
    assert progress["operations"][0]["before"] is None
    assert progress["operations"][0]["after"] == "已击败毁灭者"
    _, repeated = finish_turn(client, chat, message, use_personal_record=True)
    assert repeated["result"]["personal_updates"] == []
    write(client, "POST", f"/personal-info/proposals/{progress['proposal_id']}/review", {
        "proposal_revision": 1, "decision": "accept",
    }).raise_for_status()

    fresh = write(client, "POST", "/chat-sessions", {
        "kind": "guide", "game_ref": entry["game_ref"],
    }).raise_for_status().json()
    _, baseline = finish_turn(client, fresh, game_version="1.4.4", use_personal_record=False)
    assert baseline["status"] == "awaiting_input"
    assert "到了哪一关" in baseline["result"]["content"]
    _, personalized = finish_turn(client, fresh, game_version="1.4.4", use_personal_record=True)
    assert personalized["status"] == "succeeded"
    assert agent.model.inputs[-1][1]["conditions"]["position"] == "已击败毁灭者"
    assert agent.model.inputs[-1][1]["current_goal"] == "准备双子魔眼"
    assert all("准备双子魔眼" not in query for query in agent.search.queries)
    assert context(client)["items"] == []

    before = context(client, entry)
    progress_item = next(item for item in before["items"] if item["category"] == "当前进度")
    locked = write(client, "PATCH", f"/personal-info/items/{progress_item['item_id']}/lock", {
        "expected_revision": progress_item["revision"], "locked": True,
    }).raise_for_status().json()["item"]
    set_policy(client, category="当前进度", mode="automatic", revision=progress_policy["revision"])
    _, conflicted = finish_turn(client, fresh, "我已经击败双子魔眼，怎么继续？", use_personal_record=True)
    assert conflicted["status"] == "succeeded"
    assert conflicted["result"]["personal_updates"][0]["status"] == "conflict"
    assert context(client, entry)["revision"] == locked["revision"]
    assert agent.model.inputs[-1][1]["conditions"]["position"] == "已击败双子魔眼"

    write(client, "PATCH", f"/personal-info/items/{progress_item['item_id']}/lock", {
        "expected_revision": locked["revision"], "locked": False,
    }).raise_for_status()
    _, advanced = finish_turn(client, fresh, "我已经击败双子魔眼，怎么继续？", use_personal_record=True)
    assert advanced["result"]["personal_updates"][0]["status"] == "applied"
    updated = context(client, entry)
    history = client.get("/api/v1/personal-info/changes").raise_for_status().json()["items"]
    write(client, "POST", f"/personal-info/changes/{history[0]['change_id']}/undo", {
        "operation_id": str(uuid4()), "expected_revision": updated["revision"],
        "scope": "game", "library_entry_id": entry["id"],
    }).raise_for_status()
    restored = {item["category"]: item["value"] for item in context(client, entry)["items"]}
    assert restored["当前进度"] == "已击败毁灭者"


class ProfileRankingModel(ModelFixture):
    async def json(self, instructions, data, **kwargs):
        if "request" in data:
            return {}
        return await super().json(instructions, data, **kwargs)


class ProfileRankingSearch(SearchFixture):
    async def search(self, query):
        result = await super().search(query)
        if result[0]["title"] == "Quiet Explorer 2":
            result[0]["content"] = "A typical run lasts 90 minutes."
        return result


def test_recommendation_uses_reviewed_preferences_and_respects_this_turn(client, app, register):
    enable_ai(client)
    agent = RecommendationAgent(app.state.settings)
    agent.model, agent.search = ProfileRankingModel(), ProfileRankingSearch()
    app.state.providers.recommendation = agent
    for index, tags in [(1, "回合制"), (2, "解谜")]:
        write(client, "POST", "/library", {
            "display_name": f"Quiet Explorer {index}", "steam_app_id": 6000 + index, "tags": tags,
        }).raise_for_status()
    with app.state.db.session() as db:
        db.add(LibraryAnalysis(
            user_id=register["id"], status="ready", dirty=False, updated_at=now(),
            result={"total": 2, "preferences": [], "games": []},
        ))
        db.commit()
    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).raise_for_status().json()

    def recommend(message, **conditions):
        request = write(client, "POST", f"/chat-sessions/{chat['id']}/turns", {
            "client_request_id": str(uuid4()), "action": "recommend", "message": message, "conditions": conditions,
        }).raise_for_status().json()
        final = wait_for(
            lambda: client.get("/api/v1/requests/" + request["request_id"]),
            lambda value: value["status"] not in {"queued", "running"},
        )
        assert final["status"] == "succeeded", final
        return final["result"]

    baseline = recommend("推荐一款游戏。")
    assert baseline["candidates"][0]["title"] == "Quiet Explorer 1"
    manual = recommend("我一直不喜欢回合制。")
    assert manual["personal_updates"] == []
    assert context(client)["items"] == []
    set_policy(client, category="*", mode="review")
    temporary = recommend("我今天不喜欢回合制。")
    assert temporary["personal_updates"] == []
    captured = recommend("我一直不喜欢回合制，也给我推荐一款游戏。")
    assert captured["candidates"][0]["title"] == "Quiet Explorer 1"
    notice = captured["personal_updates"][0]
    assert notice["status"] == "pending_review"
    write(client, "POST", f"/personal-info/proposals/{notice['proposal_id']}/review", {
        "proposal_revision": 1, "decision": "accept",
    }).raise_for_status()
    personalized = recommend("推荐一款游戏。")
    assert personalized["candidates"][0]["title"] == "Quiet Explorer 2"
    assert "平时不偏好" in " ".join(personalized["candidates"][1]["limitations"])
    assert "符合你的整体偏好" not in personalized["candidates"][1]["reason"]
    this_turn = recommend("推荐一款游戏。", experience=["turn-based combat"])
    assert this_turn["candidates"][0]["title"] == "Quiet Explorer 1"
    assert "符合本轮玩法偏好" in this_turn["candidates"][0]["reason"]

    set_policy(client, category="*", mode="automatic", revision=1)
    captured_habit = recommend("我平时每次玩半小时。")
    assert captured_habit["personal_updates"][0]["status"] == "applied"
    soft_habit = recommend("推荐一款游戏。")
    assert len(soft_habit["candidates"]) == 2
    assert "约 30 分钟的习惯" in soft_habit["candidates"][1]["reason"]
    time_limit = recommend("推荐一款游戏。", available_minutes=30)
    assert [item["title"] for item in time_limit["candidates"]] == ["Quiet Explorer 1"]
    assert "习惯" not in time_limit["candidates"][0]["reason"]
    recommend("我明确排斥回合制。")
    excluded = recommend("推荐一款游戏。")
    assert [item["title"] for item in excluded["candidates"]] == ["Quiet Explorer 2"]
    forced_this_turn = recommend("这轮想玩回合制。", experience=["turn-based combat"])
    assert forced_this_turn["candidates"][0]["title"] == "Quiet Explorer 1"


def test_cancelled_turn_cannot_save_a_late_profile_update(client, app, register):
    class SlowGuide:
        available = True

        async def run(self, execution, _turn):
            await execution.cancelled.wait()
            yield AgentEvent(type="result", data={"kind": "answer", "content": "迟到的攻略"})

    enable_ai(client)
    _, entry, chat = start_guide(app, client, "Terraria", 105600)
    set_policy(client, mode="automatic")
    app.state.providers.guide = SlowGuide()
    task = write(client, "POST", f"/chat-sessions/{chat['id']}/turns", {
        "client_request_id": str(uuid4()), "action": "ask", "message": "我已经击败毁灭者。",
        "use_personal_record": True,
    }).raise_for_status().json()
    path = "/requests/" + task["request_id"]
    wait_for(lambda: client.get("/api/v1" + path), lambda value: value["status"] == "running")
    assert write(client, "POST", path + "/cancel").raise_for_status().json()["status"] == "cancelled"
    assert client.get("/api/v1" + path).json()["result"] is None
    assert context(client, entry)["items"] == []
    assert client.get("/api/v1/personal-info/proposals").json()["items"] == []


def test_profile_failure_leaves_the_guide_result_available(client, app, register, monkeypatch):
    enable_ai(client)
    _, entry, chat = start_guide(app, client, "Terraria", 105600)
    set_policy(client, mode="automatic")
    storage = app.state.providers.personal_info
    capture = storage.capture_turn

    def fail_after_write(*args):
        capture(*args)
        raise AppError(409, "TEST_FAILURE", "test")

    monkeypatch.setattr(storage, "capture_turn", fail_after_write)
    _, task = finish_turn(client, chat, "我已经击败毁灭者，接下来怎么准备？", game_version="1.4.4",
                          use_personal_record=True)
    assert task["status"] == "succeeded"
    assert task["result"]["personal_updates"][0]["status"] == "unavailable"
    assert task["result"]["guide"]["steps"]
    assert context(client, entry)["items"] == []
    assert client.get("/api/v1/personal-info/changes").json()["items"] == []
