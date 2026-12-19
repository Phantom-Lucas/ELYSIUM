import asyncio
import json
from datetime import timedelta

import pytest

from app.core import AppError, Settings, now, uid
from app.integrations.agent_policy import allow_alternatives, public_topic, quantities_supported
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.tool_agent import ToolAgent, TurnTools
from app.schemas import AgentResult, Turn

from .test_tool_agent import QUOTE, Library, ScriptedModel, Search, call, run


@pytest.mark.parametrize("topic", [
    "1.4.4.9 bow", "PC v1.2 recipe", "版本1.4.4.9工作台", "召唤武器", "co-op puzzle",
])
def test_public_game_versions(topic):
    assert public_topic(topic)


@pytest.mark.parametrize("topic", [
    "https://site.invalid", "site.invalid", "1.2.site", "user@example.org", "1.2.3.4.5",
    "127.0.0.1", "10.0.0.1", "76561198000000000", "910fa5fd-22dd-412a-808f-3777da2c7a55", "a" * 161,
])
async def test_rejected_query_returns_empty_sources_without_external_call(topic):
    search = Search()
    tools = TurnTools(None, search)
    result = await tools.lookup(topic)
    assert result["status"] == "invalid_topic" and result["sources"] == []
    assert topic not in result["message"]
    assert not search.queries and tools.searches == 0


async def test_unknown_game_also_has_sources():
    tools = TurnTools(None, Search(), allow_outside=True)
    response = await tools.lookup("summon weapons", 99)
    assert response["status"] == "invalid_game" and response["sources"] == []
    assert tools.searches == 0


async def test_invalid_and_valid_planned_searches_can_coexist():
    agent = ToolAgent(Settings(_env_file=None), "guide")
    agent.search = Search()
    items = [{"text": "魔法消耗魔力。", "citations": [{"source": 1, "excerpt": QUOTE}]}]
    agent.model = ScriptedModel(responses=[call("GuideReply", {"items": items}, 1)])

    class Plan:
        available = True

        async def json(self, _prompt, data, **_kwargs):
            if "draft" in data:
                return {"items": items}
            return {"queries": ["blocked.invalid", "1.4.4.9 mana", "1.4.4.9 mana"]}

    agent.grounding = Plan()
    result, _ = await run(agent, Library(), "ask", "魔法消耗什么？")
    assert result.kind == "answer" and len(result.evidence) == 1
    assert agent.search.queries == ["Terraria 1.4.4.9 mana"]
    payload = json.loads(agent.model.inputs[0][-1].content)["context"]
    assert payload["lookup_issues"][0]["status"] == "invalid_topic"
    assert len(payload["initial_public_sources"]) == 1


@pytest.mark.parametrize("query, draft", [
    ("材料各要多少？", {"items": [{"text": "需要10个木材和1个铁锭。", "basis": "game_knowledge"}]}),
    ("配方是什么？", {"content": "木头和铁锭。"}),
    ("能给一点建议吗？", {"items": [{"text": "掉率是20%。", "basis": "practical_tip"}]}),
    ("解锁这个必须先做任务吗？", {"items": [{"text": "是，必须。", "basis": "game_knowledge"}]}),
])
async def test_uncited_precise_guide_cannot_bypass_review(query, draft):
    agent = ToolAgent(Settings(_env_file=None), "guide")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[call("GuideReply", draft, 1)])
    result, _ = await run(agent, Library(), "ask", query)
    assert result.kind == "clarification" and not result.guide
    assert "铁锭" not in result.content and "20%" not in result.content


def test_excerpt_must_support_the_actual_quantity():
    quotes = ["Desktop 1.4.4.9, standard Work Bench: craft by hand with 10 Wood."]
    assert quantities_supported("10个木材，可徒手制作。", quotes)
    assert not quantities_supported("10个木材和1个铁锭。", quotes)
    assert not quantities_supported("10% 概率掉落。", quotes)


@pytest.mark.parametrize("message, expected", [
    ("只从库里挑一款，最多20分钟。", True),
    ("我只有20分钟。", True),
    ("想要能在20分钟内结束的。", True),
    ("只要有资料确认单次能在20分钟内结束的游戏。", False),
    ("别推荐其他的游戏。", False),
    ("如果不满足就不要推荐。", False),
    ("给一款，不要备选。", False),
    ("其他推荐就不用了。", False),
    ("如果不符合也可以给备选。", True),
    ("没有符合的就不要推荐。", False),
    ("没有合适的，就算了。", False),
    ("不要其他的了。", False),
    ("不可以给备选。", False),
    ("只要能满足部分条件即可。", True),
    ("可以给备选。改一下，不要其他推荐。", False),
    ("原来不要备选，现在可以给备选。", True),
    ("No alternatives please.", False),
])
def test_only_explicit_refusal_rules_out_an_alternative(message, expected):
    assert allow_alternatives(message) is expected


@pytest.mark.parametrize("review_fails", [False, True])
@pytest.mark.parametrize("replacement, expected", [("换一批。", False), ("换一批，备选也可以。", True)])
async def test_refusal_and_later_opt_in_cover_review_and_draft_fallback(review_fails, replacement, expected):
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    pick = {"game": 1, "reason": "魔法消耗魔力。", "fit": "direct", "session_minutes": 20,
            "citations": [{"source": 1, "excerpt": QUOTE}]}
    agent.model = ScriptedModel(responses=[
        call("search_game_web", {"game": 1, "topic": "magic"}, 1),
        call("RecommendationReply", {"content": "可以试试。", "picks": [pick]}, 2),
    ])

    class Review:
        available = True

        async def json(self, _prompt, data, **_kwargs):
            if "latest_user_message" in data:
                return {"profile_observations": []}
            assert data["context"]["allow_alternatives"] is expected
            if review_fails:
                raise AppError(503, "REVIEW_UNAVAILABLE", "Review failure")
            return {"picks": [pick]}

    agent.grounding = Review()
    library = Library()
    ctx = ExecutionContext(
        Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=40), asyncio.Event(),
        library, (), {"agent_time_limit": 20, "agent_allow_alternatives": False,
                      "recommendation_request": "最多20分钟，想玩魔法，不要备选。"}, None,
    )
    turn = Turn(client_request_id=uid(), action="replace", message=replacement)
    events = [event async for event in agent.run(ctx, turn)]
    result = AgentResult.model_validate(events[-1].data)
    assert result.state_patch["agent_allow_alternatives"] is expected
    if expected:
        assert result.candidates[0].fit == "partial"
        assert "20 分钟" in " ".join(result.candidates[0].limitations)
        assert "20 分钟" in result.content
    else:
        assert result.kind == "clarification" and not result.candidates
        assert "20 分钟" in result.content
