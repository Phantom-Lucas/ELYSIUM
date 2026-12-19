import asyncio
import json
from datetime import timedelta

import pytest
from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from pydantic import Field

from app.core import AppError, Settings, now, uid
from app.integrations.agent_grounding import PLAN_CATALOG_RECOMMENDATION
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.guide import GuideAgent
from app.integrations.recommendation import RecommendationAgent
from app.integrations.tool_agent import ToolAgent
from app.main import create_app
from app.personal_claims import reviewed_claims
from app.schemas import AgentResult, PersonalContextResult, PersonalItem, Turn
from app.tasks import OwnedTools

from .conftest import write
from .test_personal_records import add, edit_body, set_policy
from .test_personal_records import context as personal_context
from .test_recommendation import enable_ai, wait_for

QUOTE = "Terraria magic weapons consume mana, while summoning weapons call minions to fight."


@pytest.mark.parametrize("engine", [None, "workflow", "langchain"])
def test_engine_selection(monkeypatch, engine):
    if engine is None:
        monkeypatch.delenv("AGENT_ENGINE", raising=False)
    else:
        monkeypatch.setenv("AGENT_ENGINE", engine)
    settings = Settings(_env_file=None, session_secret=uid() + uid())
    app = create_app(settings)
    try:
        providers = app.state.providers
        if engine == "langchain":
            assert isinstance(providers.recommendation, ToolAgent)
            assert isinstance(providers.guide, ToolAgent)
            assert providers.for_turn("recommendation", "allow_outside") is providers.recommendation
        else:
            assert isinstance(providers.recommendation, RecommendationAgent)
            assert isinstance(providers.guide, GuideAgent)
            assert isinstance(providers.for_turn("recommendation", "allow_outside"), ToolAgent)
        assert providers.for_turn("recommendation", "library_only") is providers.recommendation
        assert providers.for_turn("guide", None) is providers.guide
    finally:
        app.state.db.engine.dispose()


class ScriptedModel(FakeMessagesListChatModel):
    tool_catalogs: list[set[str]] = Field(default_factory=list)
    inputs: list[list] = Field(default_factory=list)

    def bind_tools(self, tools, **kwargs):
        self.tool_catalogs.append({tool.name for tool in tools})
        return self

    def _generate(self, messages, *args, **kwargs):
        self.inputs.append(messages)
        return super()._generate(messages, *args, **kwargs)


def call(name, args, index):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": f"call-{index}"}])


class Library:
    def __init__(self):
        self.refs = [uid(), uid()]

    async def get_game_info(self, game_ref):
        return {"id": uid(), "display_name": "Terraria", "external_id": "105600", "platform": "steam"}

    async def query_personal_context(self, *_):
        return PersonalContextResult(availability="empty")

    async def query_library_analysis(self):
        return {"result": {"preferences": []}}

    async def list_recommendation_candidates(self):
        return [
            {
                "game_ref": ref, "title": title, "public_title": title, "app_id": app_id,
                "minutes": 20, "tags": [], "entry_id": uid(),
            }
            for ref, title, app_id in zip(self.refs, ["Terraria", "Portal 2"], [105600, 620], strict=True)
        ]


class Search:
    available = True

    def __init__(self, *, misses=0):
        self.misses = misses
        self.queries = []

    async def search(self, query):
        self.queries.append(query)
        if len(self.queries) <= self.misses:
            return []
        return [{
            "title": "Terraria guide", "url": "https://steamcommunity.com/app/105600/guides/",
            "content": QUOTE,
        }]


async def run(agent, library, action, message):
    turn = Turn(client_request_id=uid(), action=action, message=message)
    context = ExecutionContext(
        Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=30), asyncio.Event(),
        library, ({"role": "user", "content": message},), {}, library.refs[0],
    )
    events = [event async for event in agent.run(context, turn)]
    return AgentResult.model_validate(events[-1].data), events


async def test_guide_agent_can_retry_search_and_only_accept_returned_quotes():
    agent = ToolAgent(Settings(_env_file=None), "guide")
    agent.search = Search(misses=4)
    agent.model = ScriptedModel(responses=[
        call("search_game_web", {"topic": "magic and summon classes"}, 1),
        call("search_game_web", {"topic": "weapon damage types mana minions"}, 2),
        call("search_game_web", {"topic": "magic mana resource"}, 3),
        call("search_game_web", {"topic": "summoning weapons minion attacks"}, 4),
        call("search_game_web", {"topic": "magic and minion equipment"}, 5),
        call("GuideReply", {"answer_type": "overview", "items": [
            {"text": "魔法武器消耗魔力，召唤武器唤出仆从。", "citations": [{"source": 1, "excerpt": QUOTE}]},
            {"text": "可以在同一区域试试两种打法，再看自己更习惯主动攻击还是调整走位。",
             "basis": "practical_tip", "citations": []},
            {"text": "未查到依据的说法。", "citations": [{"source": 1, "excerpt": "Not the original."}]},
        ]}, 6),
    ])
    result, events = await run(agent, Library(), "ask", "魔法和召唤有什么区别？")
    assert len(agent.search.queries) == 5
    assert "player_profile" not in agent.model.tool_catalogs[0]
    assert "player_notes" not in agent.model.tool_catalogs[0]
    assert agent.model.tool_catalogs[-1] == {"GuideReply"}
    assert any(event.type == "status" and event.data["stage"] == "finalize" for event in events)
    assert any(event.type == "status" and event.data["stage"] == "sources" for event in events)
    assert result.kind == "answer"
    assert result.guide.answer_type == "overview"
    assert result.guide.partial
    assert [step.basis for step in result.guide.steps] == ["source", "practical_tip"]
    assert not result.guide.steps[1].source_ids
    assert result.evidence[0].excerpt == ""


async def test_guide_can_explain_stable_gameplay_without_searching():
    agent = ToolAgent(Settings(_env_file=None), "guide")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[call("GuideReply", {"answer_type": "overview", "items": [
        {"text": "魔法武器会消耗魔力。持续施放时可以留意魔力条，再安排下一次攻击。",
         "basis": "game_knowledge", "citations": []},
    ]}, 1)])

    class Plan:
        available = True

        async def json(self, _prompt, _data, **_kwargs):
            return {"answer_type": "overview", "topics": ["魔力怎么消耗"], "queries": []}

    agent.grounding = Plan()
    result, _ = await run(agent, Library(), "ask", "魔法武器为什么会消耗魔力？")
    assert result.guide.answer_type == "overview"
    assert result.guide.spoiler_scope == "current_progress"
    assert result.guide.steps[0].basis == "game_knowledge"
    assert not result.guide.partial
    assert not result.guide.steps[0].source_ids
    assert not result.evidence
    assert not agent.search.queries


async def test_recommendations_only_use_evidence_from_the_same_library_game():
    library = Library()
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    citation = [{"source": 1, "excerpt": QUOTE}]
    agent.model = ScriptedModel(responses=[
        call("library_index", {}, 1),
        call("search_game_web", {"topic": "magic weapons", "game": 1}, 2),
        call("RecommendationReply", {"content": "这两款都可以考虑。", "picks": [
            {"game": 2, "reason": "错用其他游戏的资料。", "citations": citation},
            {"game": 1, "reason": "有魔法武器和仆从。", "citations": citation},
        ]}, 3),
    ])
    result, _ = await run(agent, library, "recommend", "我想玩能用魔法的游戏。")
    assert result.kind == "recommendation_batch"
    assert [str(candidate.game_ref) for candidate in result.candidates] == library.refs[:1]
    assert result.candidates[0].evidence[0].excerpt == QUOTE
    assert result.candidates[0].rank == 1
    assert "discover_steam_games" not in agent.model.tool_catalogs[0]


async def test_recommendation_review_preserves_valid_pick_and_checks_numbered_duration_evidence():
    library = Library()
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    gameplay = "Terraria has a mode where players fight in an arena."
    duration = "Each run takes 15 minutes."
    agent.model = ScriptedModel(responses=[
        call("search_game_web", {"topic": "arena session duration", "game": 1}, 1),
        call("RecommendationReply", {"content": "两款候选。", "picks": [
            {"game": game, "reason": "短局战斗。", "citations": [{"source": 1, "excerpt": gameplay}]}
            for game in (1, 2)
        ]}, 2),
    ])

    class ArenaSearch:
        async def search(self, _query):
            return [{"title": "Terraria", "url": "https://store.steampowered.com/app/105600/",
                     "content": f"{gameplay} {duration} The full campaign takes 60 hours."}]

    class Review:
        available = True

        async def json(self, _prompt, data, **_kwargs):
            if "latest_user_message" in data:
                return {"profile_observations": []}
            options = {row["text"]: row["passage"] for row in data["sources"][0]["excerpts"]}
            return {"picks": [
                {"game": 2, "reason": "这一项格式不完整。"},
                {"game": 2, "reason": "这条引用属于别的游戏。", "passages": [options[duration]]},
                {"game": 1, "reason": "单局约 15 分钟。", "session_minutes": 15,
                 "passages": [options[gameplay], options[duration]], "fit": "direct"},
            ]}

    agent.search = ArenaSearch()
    agent.grounding = Review()
    result, _ = await run(agent, library, "recommend", "想玩能打怪的游戏，最多30分钟。")
    assert result.kind == "recommendation_batch"
    assert [str(candidate.game_ref) for candidate in result.candidates] == library.refs[:1]
    assert result.candidates[0].evidence[0].excerpt == duration


@pytest.mark.parametrize("retention", ["session", "saved_30d"])
def test_outside_recommendation_ranks_public_candidates_before_checking_ownership(
    client, app, register, monkeypatch, retention
):
    enable_ai(client)
    owned = write(client, "POST", "/library", {
        "display_name": "LIBRARY_PRIVATE_ALIAS", "steam_app_id": 620,
    }).raise_for_status().json()
    add(client, value="偏爱单人解谜", category="玩法偏好")
    catalog = {
        620: ("Portal 2", "Solve environmental puzzles by placing linked portals."),
        210970: ("The Witness", "Explore an island and solve hundreds of line puzzles."),
        499520: ("The Turing Test", "Solve puzzles by transferring energy between machines."),
    }
    checked = []
    ownership_checks = []
    reviewed = []

    async def no_library_read(*_):
        raise AssertionError("Open-scope ranking must not load the personal library or its analysis")

    original_match = OwnedTools.steam_candidate

    async def match_ownership(self, app_id):
        assert app_id in reviewed
        ownership_checks.append(app_id)
        return await original_match(self, app_id)

    async def store_details(_client, app_id):
        checked.append(app_id)
        if app_id not in catalog:
            return {}  # Steam rejected this search hit as a base game.
        title, description = catalog[app_id]
        return {"name": title, "description": description, "genres": ["Puzzle"]}

    class SearchCatalog:
        available = True

        async def search(self, query, *, include_domains=None):
            assert include_domains == ["store.steampowered.com"]
            apps = [210970, 620, 999] if "island" in query else [210970, 499520]
            return [{
                "url": f"https://store.steampowered.com/app/{app_id}/",
                "title": catalog.get(app_id, ("Downloadable Content", ""))[0],
                "content": catalog.get(app_id, ("", "An unverified search hit."))[1],
            } for app_id in apps] + [{
                "url": "https://store.steampowered.com.example.org/app/1234/",
                "title": "Wrong domain", "content": "Unverified.",
            }]

    def pick(game, source, app_id):
        return {"game": game, "reason": "玩法符合要求。", "citations": [{"source": source, "excerpt": catalog[app_id][1]}]}

    class Review:
        available = True

        async def json(self, _prompt, data, **_kwargs):
            if "latest_user_message" in data:
                return {"profile_observations": []}
            if _prompt == PLAN_CATALOG_RECOMMENDATION:
                return {"play_goal": "解谜", "topics": []}
            assert "library_preferences" not in data["context"]
            assert "偏爱单人解谜" in str(data["context"]["confirmed_global_profile"])
            assert "LIBRARY_PRIVATE_ALIAS" not in str(data)
            app_ids_by_game = {row["game"]: int(row["url"].split("/app/")[1].split("/")[0]) for row in data["sources"]}
            picks = [pick for pick in data["draft"]["picks"] if pick["game"] in app_ids_by_game]
            reviewed.extend(app_ids_by_game[pick["game"]] for pick in picks)
            return {"picks": [{**pick, "fit": "direct"} for pick in picks]}

    monkeypatch.setattr("app.integrations.tool_agent.store_details", store_details)
    monkeypatch.setattr(OwnedTools, "list_recommendation_candidates", no_library_read)
    monkeypatch.setattr(OwnedTools, "query_library_analysis", no_library_read)
    monkeypatch.setattr(OwnedTools, "steam_candidate", match_ownership)
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = SearchCatalog()
    agent.grounding = Review()
    agent.model = ScriptedModel(responses=[
        call("discover_steam_games", {"topic": "island puzzle games"}, 1),
        call("RecommendationReply", {"content": "这些游戏都能解谜。", "picks": [
            pick(1, 1, 210970), pick(2, 2, 620), pick(3, 1, 210970),
        ]}, 2),
        call("discover_steam_games", {"topic": "first person puzzle energy transfer"}, 3),
        call("RecommendationReply", {"content": "另一款解谜游戏。", "picks": [pick(1, 1, 499520)]}, 4),
    ])
    app.state.providers.outside_recommendation = agent
    chat = write(client, "POST", "/chat-sessions", {
        "kind": "recommendation", "retention": retention,
    }).raise_for_status().json()

    def recommend(action):
        task = write(client, "POST", f"/chat-sessions/{chat['id']}/turns", {
            "client_request_id": uid(), "action": action,
            "message": "想玩解谜游戏" if action == "recommend" else "换一批",
            "conditions": {"scope": "allow_outside"} if action == "recommend" else None,
        }).raise_for_status().json()
        completed = wait_for(
            lambda: client.get(f"/api/v1/requests/{task['request_id']}"),
            lambda res: res["status"] not in {"queued", "running"},
        )
        assert completed["status"] == "succeeded", completed
        return completed["result"]

    first = recommend("recommend")
    assert [(row["steam_app_id"], row["ownership"]) for row in first["candidates"]] == [
        (210970, "not_owned"), (620, "owned"),
    ]
    assert first["candidates"][1]["title"] == "Portal 2"
    second = recommend("replace")
    assert [row["steam_app_id"] for row in second["candidates"]] == [499520]
    assert second["state_patch"]["scope"] == "allow_outside"
    assert ownership_checks == [210970, 620, 499520]
    assert checked.count(210970) == 1  # The replacement excludes the AppID before discovery checks it.
    assert 999 in checked and 1234 not in checked
    assert all({"library_index", "library_analysis", "player_profile"}.isdisjoint(tools) for tools in agent.model.tool_catalogs)
    assert all("LIBRARY_PRIVATE_ALIAS" not in str(messages) for messages in agent.model.inputs)
    assert all(not json.loads(messages[1].content)["context"]["previous_recommendations"] for messages in agent.model.inputs)
    assert [row["game_ref"] for row in client.get("/api/v1/library").json()["items"]] == [owned["game_ref"]]
    assert [row["game_ref"] for row in client.get("/api/v1/suggested-queue").json()["items"]] == [owned["game_ref"]]


async def test_guide_opt_out_excludes_previous_private_assistant_content():
    agent = ToolAgent(Settings(_env_file=None), "guide")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[call("GuideReply", {"content": "收到。"}, 1)])
    title = "刚开始玩，有什么一般建议？"
    library = Library()
    context = ExecutionContext(
        Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=50), asyncio.Event(),
        library, (
            {"role": "user", "content": "请讲一下几个职业"},
            {"role": "assistant", "content": "这是一条只基于公开资料的上轮说明"},
            {"role": "assistant", "content": "之前读取了你私有的存档进度 PLAYER_PRIVATE"},
        ), {"last_guide_reply_without_profile": "这是一条只基于公开资料的上轮说明"}, library.refs[0],
    )
    turn = Turn(client_request_id=uid(), action="ask", message=title, use_personal_record=False)
    assert [event async for event in agent.run(context, turn)]
    sent = [message.content for message in agent.model.inputs[0]]
    assert "这是一条只基于公开资料的上轮说明" in sent
    assert not any("PLAYER_PRIVATE" in content for content in sent)
    assert "player_profile" not in agent.model.tool_catalogs[0]


async def test_replacement_keeps_the_original_request_and_shows_a_partial_match_with_its_gap():
    library = Library()
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    quote = "Portal 2 is a puzzle game based on portals and conserving momentum."
    reply = {"game": 2, "reason": "可以解谜", "citations": [{"source": 1, "excerpt": quote}], "fit": "partial",
             "limitations": ["尚未核实能否随时存档"]}
    agent.model = ScriptedModel(responses=[
        call("search_game_web", {"topic": "puzzle momentum", "game": 2}, 1),
        call("RecommendationReply", {"content": "可以换成一款解谜游戏。", "picks": [reply]}, 2),
    ])

    class PortalSearch:
        async def search(self, query):
            return [{"title": "Portal 2", "url": "https://store.steampowered.com/app/620/", "content": quote}]

    class Review:
        available = True

        async def json(self, prompt, data, **kwargs):
            if "latest_user_message" in data:
                return {"profile_observations": []}
            assert "解谜" in data["request"]
            assert data["context"]["previous_request_for_replacement"] == "想玩能随时存档的解谜游戏"
            return {"picks": [reply]}

    agent.search = PortalSearch()
    agent.grounding = Review()
    context = ExecutionContext(
        Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=50), asyncio.Event(),
        library, (), {"recommendation_request": "想玩能随时存档的解谜游戏",
                      "excluded_game_refs": library.refs[:1]}, None,
    )
    turn = Turn(client_request_id=uid(), action="replace", message="那换一批。")
    events = [event async for event in agent.run(context, turn)]
    result = AgentResult.model_validate(events[-1].data)
    assert result.kind == "recommendation_batch"
    assert "最接近" in result.content
    assert [str(candidate.game_ref) for candidate in result.candidates] == library.refs[1:]
    assert result.candidates[0].fit == "partial"
    assert result.candidates[0].limitations == ["尚未核实能否随时存档"]


async def test_recommendation_with_unverified_hard_duration_is_labeled_as_a_fallback():
    library = Library()
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[
        call("search_game_web", {"topic": "magic weapons", "game": 1}, 1),
        call("RecommendationReply", {"content": "这是一款候选。", "picks": [
            {"game": 1, "reason": "可以在20分钟内玩完。", "fit": "direct", "session_minutes": 20,
             "citations": [{"source": 1, "excerpt": QUOTE}]},
        ]}, 2),
    ])
    result, _ = await run(agent, library, "recommend", "想玩能用魔法的游戏，最多20分钟。")
    candidate = result.candidates[0]
    assert candidate.fit == "partial"
    assert "现有资料无法确认单次游玩可在 20 分钟内结束" in candidate.limitations
    assert "玩完" not in candidate.reason


@pytest.mark.parametrize("review_failed", [False, True])
async def test_only_a_technical_review_failure_can_use_a_cited_draft_fallback(review_failed):
    library = Library()
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[
        call("search_game_web", {"topic": "magic weapons", "game": 1}, 1),
        call("RecommendationReply", {"content": "还有待核实。", "picks": [
            {"game": 1, "reason": "可使用魔法武器。", "citations": [{"source": 1, "excerpt": QUOTE}]},
        ]}, 2),
    ])

    class Review:
        available = True

        async def json(self, _prompt, data, **_kwargs):
            if "latest_user_message" in data:
                return {"profile_observations": []}
            if review_failed:
                raise AppError(503, "REVIEW_UNAVAILABLE", "Fixture review failure")
            return {"picks": []}

    agent.grounding = Review()
    result, _ = await run(agent, library, "recommend", "想玩可以暂停的游戏。")
    if not review_failed:
        assert result.kind == "clarification"
        assert not result.candidates
        return
    assert result.kind == "recommendation_batch"
    assert [str(candidate.game_ref) for candidate in result.candidates] == library.refs[:1]
    assert result.candidates[0].fit == "partial"
    assert result.candidates[0].evidence[0].excerpt == QUOTE
    assert "有待确认" in result.candidates[0].limitations[0]


@pytest.mark.parametrize("presentation_fails", [False, True])
async def test_catalog_plans_for_the_play_goal_and_reranks_a_distracting_draft(monkeypatch, presentation_fails):
    catalog = {
        10: ("Desktop Timer", "A focus timer and background music that sit on your desktop while you work."),
        20: ("Village Builder", "Build a village with new projects each day and save progress between sessions."),
    }
    searches = []

    async def store_details(_client, app_id):
        title, description = catalog[app_id]
        return {"name": title, "description": description, "genres": []}

    class CatalogSearch:
        async def search(self, query, *, include_domains):
            assert include_domains == ["store.steampowered.com"]
            searches.append(query)
            return [{"url": f"https://store.steampowered.com/app/{app_id}/", "title": title, "content": description}
                    for app_id, (title, description) in catalog.items()]

    class Tools:
        async def query_personal_context(self, *_):
            return PersonalContextResult(availability="empty")

        async def steam_candidate(self, app_id):
            assert app_id == 20
            return {"game_ref": uid(), "ownership": "not_owned"}

    class Review:
        available = True

        async def json(self, prompt, data, **_kwargs):
            if "latest_user_message" in data:
                return {"profile_observations": []}
            if prompt == PLAN_CATALOG_RECOMMENDATION:
                return {"play_goal": "可持续推进的玩法，有自然的收尾点", "topics": ["cozy persistent village building save between sessions"]}
            assert data["context"]["primary_play_goal"] == "可持续推进的玩法，有自然的收尾点"
            assert "initial_catalog_candidates" not in data["context"]
            builder = next(row for row in data["sources"] if row["game"] == 2)
            return {"picks": [{"game": 2, "reason": "可以持续建造村庄并在多次游玩之间保存。",
                              "passages": [builder["excerpts"][0]["passage"]], "fit": "direct",
                              "requirement_gaps": ["尚未核实能否在任意时点退出"]}]}

    class Presentation:
        available = True

        async def json(self, _prompt, data, **_kwargs):
            assert [row["title"] for row in data["games"]] == ["Village Builder"]
            assert data["games"][0]["most_important_limitation"] == "尚未核实能否在任意时点退出"
            if presentation_fails:
                raise AppError(503, "PRESENTATION_UNAVAILABLE", "Fixture presentation failure")
            return {"cards": [{"rank": 1, "gameplay": "每天做新的村庄建造项目。",
                               "match": "村庄进度可以分几次慢慢推进。", "caution": "能否随时退出仍待确认。"}]}

    monkeypatch.setattr("app.integrations.tool_agent.store_details", store_details)
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = CatalogSearch()
    agent.grounding = Review()
    agent.presentation_model = Presentation()
    agent.model = ScriptedModel(responses=[call("RecommendationReply", {"content": "挑了一款。", "picks": [
        {"game": 1, "reason": "工作时可以用来放松。", "fit": "direct",
         "citations": [{"source": 1, "excerpt": catalog[10][1]}]},
    ]}, 1)])
    context = ExecutionContext(Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=50), asyncio.Event(),
                               Tools(), (), {}, None)
    turn = Turn(client_request_id=uid(), action="recommend", message="想找能长期玩、每次容易收尾的游戏，放松一下再工作。",
                conditions={"scope": "allow_outside"})
    events = [event async for event in agent.run(context, turn)]
    result = AgentResult.model_validate(events[-1].data)
    assert [game.title for game in result.candidates] == ["Village Builder"]
    assert result.candidates[0].fit == "partial"
    assert result.candidates[0].limitations == ["尚未核实能否在任意时点退出"]
    assert result.candidates[0].reason == "可以持续建造村庄并在多次游玩之间保存。"
    assert result.state_patch["last_recommendation"][0]["reason"] == result.candidates[0].reason
    copy = result.candidates[0].card_copy
    if presentation_fails:
        assert copy is None
    else:
        assert copy.gameplay == "每天做新的村庄建造项目。"
        assert copy.match == "村庄进度可以分几次慢慢推进。"
        assert copy.caution == "能否随时退出仍待确认。"
    assert searches == ["cozy persistent village building save between sessions PC game Steam"]


def test_semantic_observations_preserve_progress_and_reject_temporary_or_hypothetical_claims():
    progress = "我现在刚把史莱姆王打完，接下来想攒一套远程装备。"
    facts = reviewed_claims(progress, "guide", [
        {"category": "游玩状态", "value": "已击败史莱姆王", "quote": "我现在刚把史莱姆王打完"},
        {"category": "当前目标", "value": "攒一套远程装备", "quote": "接下来想攒一套远程装备"},
    ])
    assert {fact.category for fact in facts if fact.review_only} == {"当前进度", "当前目标"}
    ambiguous = "今晚想玩种田。我朋友已经打过肉山。如果我打过了再问装备。"
    assert reviewed_claims(ambiguous, "recommendation", [
        {"category": "玩法偏好", "value": "喜欢 种田", "quote": "今晚想玩种田"},
    ]) == []
    assert reviewed_claims(ambiguous, "guide", [
        {"category": "当前进度", "value": "已击败肉山", "quote": "已经打过肉山"},
        {"category": "当前进度", "value": "已击败肉山", "quote": "如果我打过了"},
        {"category": "当前进度", "value": "已击败肉山", "quote": "我已经打过肉山"},
    ]) == []


@pytest.mark.parametrize("suffix", [
    "，今晚能推荐一款吗？",
    "，今晚只有半小时，能推荐一款吗？",
])
def test_semantic_preference_survives_a_temporary_request_in_the_same_sentence(suffix):
    quote = "我一向喜欢能自己规划生产链的经营玩法"
    claims = reviewed_claims(quote + suffix, "recommendation", [
        {"category": "玩法偏好", "value": "喜欢 经营", "quote": quote},
    ])
    assert [(claim.value, claim.quote, claim.review_only) for claim in claims] == [("喜欢 经营", quote, True)]


@pytest.mark.parametrize(("prefix", "suffix"), [
    ("如果", "，今晚能推荐一款吗？"),
    ("我朋友说，", "，今晚能推荐一款吗？"),
    ("今晚我才觉得，", "，能推荐一款吗？"),
    ("「", "」，今晚能推荐一款吗？"),
    ("", "，真的喜欢吗？"),
    ("", "，还是你推荐给我的那一种？"),
    ("", "，只是举例，今晚能推荐一款吗？"),
    ("", "，今晚别记录，能推荐一款吗？"),
])
def test_followup_request_does_not_turn_an_unconfirmed_preference_into_a_claim(prefix, suffix):
    quote = "我一向喜欢能自己规划生产链的经营玩法"
    assert reviewed_claims(prefix + quote + suffix, "recommendation", [
        {"category": "玩法偏好", "value": "喜欢 经营", "quote": quote},
    ]) == []


def test_semantic_progress_survives_a_guide_followup_in_the_same_sentence():
    quote = "我刚把史莱姆王打完"
    claims = reviewed_claims(quote + "，接下来应该怎么准备？", "guide", [
        {"category": "当前进度", "value": "已击败史莱姆王", "quote": quote},
    ])
    assert [(claim.category, claim.value, claim.quote) for claim in claims] == [("当前进度", "已击败史莱姆王", quote)]


def test_semantic_profile_is_only_read_by_next_recommendation_after_review(client, app, register):
    enable_ai(client)
    set_policy(client, mode="automatic")
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    quote = "我平时一坐下大概就玩四十分钟"
    agent.model = ScriptedModel(responses=[
        call("RecommendationReply", {"content": "收到。", "profile_observations": [
            {"category": "游玩习惯", "value": "通常每次玩40分钟", "quote": quote},
        ]}, 1),
        call("RecommendationReply", {"content": "收到。"}, 2),
        call("RecommendationReply", {"content": "收到。"}, 3),
    ])
    app.state.providers.recommendation = agent

    def recommend(message):
        chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).raise_for_status().json()
        task = write(client, "POST", f"/chat-sessions/{chat['id']}/turns", {
            "client_request_id": uid(), "action": "recommend", "message": message,
        }).raise_for_status().json()
        return wait_for(
            lambda: client.get(f"/api/v1/requests/{task['request_id']}"),
            lambda res: res["status"] not in {"queued", "running"},
        )["result"]

    captured = recommend(quote + "，今晚能推荐一款不太长的游戏吗？")
    notice = captured["personal_updates"][0]
    assert notice["status"] == "pending_review"
    assert "profile_observations" not in captured["state_patch"]
    assert personal_context(client)["items"] == []
    proposals = client.get("/api/v1/personal-info/proposals").json()["items"]
    assert proposals[0]["evidence_refs"][0]["excerpt"] == quote
    accepted = write(client, "POST", f"/personal-info/proposals/{notice['proposal_id']}/review", {
        "proposal_revision": 1, "decision": "accept",
    }).raise_for_status().json()
    assert accepted["status"] == "applied"
    recommend("想找个轻松一点的游戏。")
    context = json.loads(agent.model.inputs[-1][-1].content)["context"]
    assert context["habitual_minutes_as_preference"] == 40
    assert context["available_minutes"] is None
    change = client.get("/api/v1/personal-info/changes").json()["items"][0]
    write(client, "POST", f"/personal-info/changes/{change['change_id']}/undo",
          edit_body(revision=personal_context(client)["revision"])).raise_for_status()
    recommend("还想找个轻松一点的游戏。")
    context = json.loads(agent.model.inputs[-1][-1].content)["context"]
    assert context["habitual_minutes_as_preference"] is None
    assert context["confirmed_global_profile"] == []


def test_chat_can_propose_removing_one_profile_record_and_undo(client, app, register):
    enable_ai(client)
    set_policy(client, mode="automatic")
    add(client, value="喜欢 卡牌", category="玩法偏好")
    add(client, value="喜欢 探索", category="玩法偏好")
    quote = "请忘掉我喜欢卡牌这条记录"
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[
        call("RecommendationReply", {"content": "已提交画像建议。", "profile_observations": [{
            "intent": "remove", "category": "玩法偏好", "value": "卡牌", "quote": quote,
        }]}, 1),
    ])
    app.state.providers.recommendation = agent
    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).raise_for_status().json()
    task = write(client, "POST", f"/chat-sessions/{chat['id']}/turns", {
        "client_request_id": uid(), "action": "recommend", "message": quote,
    }).raise_for_status().json()
    result = wait_for(
        lambda: client.get(f"/api/v1/requests/{task['request_id']}"),
        lambda res: res["status"] not in {"queued", "running"},
    )["result"]
    notice = result["personal_updates"][0]
    assert notice["status"] == "pending_review"
    before = personal_context(client)
    assert {item["value"] for item in before["items"]} == {"喜欢 卡牌", "喜欢 探索"}
    proposal = client.get("/api/v1/personal-info/proposals").json()["items"][0]
    assert [(op["op"], op["before"], op["after"]) for op in proposal["operations"]] == [
        ("remove", "喜欢 卡牌", None),
    ]
    assert proposal["evidence_refs"][0]["excerpt"] == quote
    outcome = write(client, "POST", f"/personal-info/proposals/{notice['proposal_id']}/review", {
        "proposal_revision": 1, "decision": "accept",
    }).raise_for_status().json()
    assert outcome["status"] == "applied"
    assert [item["value"] for item in personal_context(client)["items"]] == ["喜欢 探索"]
    change = client.get("/api/v1/personal-info/changes").json()["items"][0]
    write(client, "POST", f"/personal-info/changes/{change['change_id']}/undo",
          edit_body(revision=personal_context(client)["revision"])).raise_for_status()
    assert {item["value"] for item in personal_context(client)["items"]} == {"喜欢 卡牌", "喜欢 探索"}


def test_removal_observation_requires_an_explicit_request_and_target():
    for quote in ("我现在不喜欢卡牌", "如果我说请删掉卡牌", "他写了「请删掉卡牌」这个例子"):
        facts = reviewed_claims(quote, "recommendation", [
            {"intent": "remove", "category": "玩法偏好", "value": "卡牌", "quote": quote},
        ])
        assert not any(fact.remove for fact in facts)
    facts = reviewed_claims("请删掉「喜欢卡牌」这条记录", "recommendation", [
        {"intent": "remove", "category": "玩法偏好", "value": "卡牌", "quote": "请删掉「喜欢卡牌」这条记录"},
    ])
    assert len(facts) == 1 and facts[0].remove and facts[0].tag == "卡牌"
    assert reviewed_claims("请忘掉我喜欢卡牌这条记录", "recommendation", [
        {"intent": "upsert", "category": "玩法偏好", "value": "喜欢 卡牌", "quote": "我喜欢卡牌"},
    ]) == []


def test_free_note_at_capacity_merges_or_replaces_on_review_and_keeps_unrelated_notes(client, app, register):
    enable_ai(client)
    set_policy(client, mode="automatic")
    initial = add(client, value={"title": "语音条件", "detail": "平时开不了麦"}, category="自由条目")["item"]
    for title in ["字体", "光效", "触控", "录屏"]:
        add(client, value={"title": title, "detail": title + "的长期限制"}, category="自由条目")
    merge_quote = "我平时只能打字沟通，记住我也一直需要队友用文字回复"
    other_quote = "记住我平时只能用独立声卡"
    replace_quote = "我已经不再录屏，记住我以后一直只用手柄"
    question = "这次想玩什么好？"
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    agent.search = Search()
    agent.model = ScriptedModel(responses=[
        call("RecommendationReply", {"content": "收到。"}, index) for index in range(1, 5)
    ])

    class Grounding:
        available = True
        resolve_count = 0

        async def json(self, prompt, data, **kwargs):
            if "latest_user_message" in data:
                quote = data["latest_user_message"]
                note = {
                    merge_quote: ("联机沟通", "队友用文字回复"),
                    other_quote: ("声卡条件", "只能用独立声卡"),
                    replace_quote: ("输入设备", "只用手柄"),
                }.get(quote)
                if not note:
                    return {"profile_observations": []}
                return {"profile_observations": [{
                    "category": "自由条目", "quote": quote, "title": note[0], "value": note[1],
                }]}
            self.resolve_count += 1
            assert data["at_capacity"]
            quote = data["new_notes"][0]["quote"]
            if quote == other_quote:
                return {"matches": []}
            target = "语音条件" if quote == merge_quote else "录屏"
            return {"matches": [{
                "note": 1, "action": "merge" if quote == merge_quote else "replace_at_capacity",
                "detail": "不开麦，仅用文字双向沟通" if quote == merge_quote else "",
                "candidate": next(row["candidate"] for row in data["existing"] if row["title"] == target),
            }]}

    agent.grounding = Grounding()
    app.state.providers.recommendation = agent
    chat = write(client, "POST", "/chat-sessions", {"kind": "recommendation"}).raise_for_status().json()

    def send(message):
        task = write(client, "POST", f"/chat-sessions/{chat['id']}/turns", {
            "client_request_id": uid(), "action": "recommend", "message": message,
        }).raise_for_status().json()
        return wait_for(
            lambda: client.get(f"/api/v1/requests/{task['request_id']}"),
            lambda res: res["status"] not in {"queued", "running"},
        )["result"]

    assert not send(question).get("personal_updates")
    assert agent.grounding.resolve_count == 0
    notice = send(merge_quote)["personal_updates"][0]
    assert notice["status"] == "pending_review"
    assert send(other_quote)["personal_updates"][0]["status"] == "conflict"
    assert agent.grounding.resolve_count == 2
    proposal = client.get("/api/v1/personal-info/proposals").json()["items"][0]["operations"][0]
    assert proposal["item_id"] == initial["item_id"]
    assert proposal["before"] == initial["value"]
    assert proposal["after"] == {"title": "语音条件", "detail": "不开麦，仅用文字双向沟通"}
    write(client, "POST", f"/personal-info/proposals/{notice['proposal_id']}/review", {
        "proposal_revision": 1, "decision": "accept",
    }).raise_for_status()
    items = personal_context(client)["items"]
    assert len(items) == 5 and any(item["value"] == proposal["after"] for item in items)
    notice = send(replace_quote)["personal_updates"][0]
    assert notice["status"] == "pending_review"
    assert personal_context(client)["items"] == items
    applied = write(client, "POST", f"/personal-info/proposals/{notice['proposal_id']}/review", {
        "proposal_revision": 1, "decision": "accept",
    }).raise_for_status().json()
    updated = personal_context(client)
    assert len(updated["items"]) == 5
    assert {item["value"]["title"] for item in updated["items"]} == {"语音条件", "字体", "光效", "触控", "输入设备"}
    write(client, "POST", f"/personal-info/changes/{applied['change_id']}/undo",
          edit_body(revision=updated["revision"])).raise_for_status()
    assert {item["value"]["title"] for item in personal_context(client)["items"]} == {
        "语音条件", "字体", "光效", "触控", "录屏",
    }


async def test_recommendation_and_authorized_guide_load_only_relevant_free_notes():
    class NotesLibrary(Library):
        async def query_personal_context(self, scope, entry_id, categories):
            if categories != ["自由条目"]:
                return PersonalContextResult(availability="empty")
            assert (scope == "game") == bool(entry_id)
            return PersonalContextResult(availability="available", items=[
                PersonalItem(
                    item_id=uid(), scope=scope, library_entry_id=entry_id, category="自由条目",
                    value={"title": title, "detail": detail}, revision=1, locked=False, updated_at=now(),
                )
                for title, detail in [("操作限制", "平时只能用单手"), ("无关标题", "只和队友文字聊天")]
            ])

    for kind, action, response_tool in [
        ("recommendation", "recommend", "RecommendationReply"), ("guide", "ask", "GuideReply"),
    ]:
        library = NotesLibrary()
        agent = ToolAgent(Settings(_env_file=None), kind)
        agent.search = Search()
        agent.model = ScriptedModel(responses=[
            call("player_notes", {"terms": ["单手", "无匹配词"]}, 1),
            call(response_tool, {"content": "收到。"}, 2),
        ])
        context = ExecutionContext(
            Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=45), asyncio.Event(),
            library, (), {}, library.refs[0],
        )
        turn = Turn(client_request_id=uid(), action=action, message="单手操作有什么建议？", use_personal_record=True)
        assert [event async for event in agent.run(context, turn)]
        assert not any("只能用单手" in str(message.content) for message in agent.model.inputs[0])
        payload = json.loads(next(message.content for message in agent.model.inputs[1] if message.type == "tool"))
        assert payload["items"] == [{"title": "操作限制", "detail": "平时只能用单手"}]
