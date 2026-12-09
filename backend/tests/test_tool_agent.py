import asyncio
import json
from datetime import timedelta

from langchain_core.language_models.fake_chat_models import FakeMessagesListChatModel
from langchain_core.messages import AIMessage
from pydantic import Field

from app.core import Settings, now, uid
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.tool_agent import ToolAgent
from app.personal_claims import reviewed_claims
from app.schemas import AgentResult, PersonalContextResult, PersonalItem, Turn

from .conftest import write
from .test_personal_records import add, edit_body, set_policy
from .test_personal_records import context as personal_context
from .test_recommendation import enable_ai, wait_for

QUOTE = "Terraria magic weapons consume mana, while summoning weapons call minions to fight."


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
    assert len(result.guide.steps) == 1
    assert result.evidence[0].excerpt == ""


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


async def test_replacement_keeps_original_gameplay_request_and_drops_partial_matches():
    library = Library()
    agent = ToolAgent(Settings(_env_file=None), "recommendation")
    quote = "Portal 2 is a puzzle game based on portals and conserving momentum."
    reply = {"game": 2, "reason": "可以解谜", "citations": [{"source": 1, "excerpt": quote}], "fit": "partial"}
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
            assert "探险打怪" in data["request"]
            assert data["context"]["previous_request_for_replacement"] == "想玩探险打怪的游戏"
            return {"picks": [reply]}

    agent.search = PortalSearch()
    agent.grounding = Review()
    context = ExecutionContext(
        Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=50), asyncio.Event(),
        library, (), {"recommendation_request": "想玩探险打怪的游戏",
                      "excluded_game_refs": library.refs[:1]}, None,
    )
    turn = Turn(client_request_id=uid(), action="replace", message="那换一批。")
    events = [event async for event in agent.run(context, turn)]
    result = AgentResult.model_validate(events[-1].data)
    assert result.kind == "clarification"
    assert result.candidates == []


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

    captured = recommend(quote + "，太长的局得等周末。")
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
