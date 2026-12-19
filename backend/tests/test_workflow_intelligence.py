"""Offline graph tests. The scripted model fails on any unexpected call."""
import asyncio
from datetime import timedelta
from types import SimpleNamespace

import pytest

from app.core import AppError, Settings, now, uid
from app.integrations.agent_grounding import GUIDE_POINT_POLICY, GUIDE_WRITING, RECOMMENDATION_FOLLOWUP
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.guide import DRAFT, UNDERSTAND, VERIFY, GuideAgent
from app.integrations.recommendation import (
    EXTRACT_EVIDENCE,
    PARSE_INTENT,
    PLAN_SHORTLIST,
    RecommendationAgent,
)
from app.integrations.recommendation_presentation import WORKFLOW_CARDS
from app.schemas import AgentResult, Turn

from .test_tool_agent import QUOTE, Library, Search

PORTAL = "Portal 2 uses portals to solve puzzles with a partner."
DURATION = "A typical session takes 15–20 minutes."
CHECK = {
    "step": 1, "supported": True, "scope_ok": True, "depth_ok": True, "version_ok": True,
    "progress_ok": True, "new_when_needed": True, "quote_safe": True,
}


class Model:
    available = True

    def __init__(self, *replies):
        self.replies = iter(replies)
        self.calls = []

    async def json(self, prompt, data, **_):
        self.calls.append((prompt, data))
        expected, reply = next(self.replies)
        assert prompt == expected
        if isinstance(reply, Exception):
            raise reply
        return reply


class Games(Library):
    async def list_recommendation_candidates(self):
        games = await super().list_recommendation_candidates()
        for game in games:
            game["estimate"] = {}
        games[0]["tags"] = ["探索"]
        return games

    async def query_personal_context(self, scope, *_):
        category, value = ("玩法偏好", "喜欢探索") if scope == "global" else ("当前目标", "练习配合")
        return SimpleNamespace(items=[SimpleNamespace(category=category, value=value)])


class Lookup(Search):
    async def search(self, query):
        if "Portal 2" in query:
            self.queries.append(query)
            return [{"title": "Portal 2", "url": "https://store.steampowered.com/app/620/", "content": PORTAL}]
        if "short sessions" in query:
            self.queries.append(query)
            return [{"title": "Terraria", "url": "https://steamcommunity.com/app/105600/tips/", "content": DURATION}]
        return await super().search(query)


def workflow(kind, *replies):
    agent = kind(Settings(_env_file=None))
    agent.search = Lookup()
    agent.model = Model(*replies)
    if kind == RecommendationAgent:
        agent.presentation_model = agent.model
    return agent


async def run(agent, message, action="recommend", *, state=None, games=None, budget=30, **kwargs):
    games = games or Games()
    turn = Turn(client_request_id=uid(), action=action, message=message, **kwargs)
    context = ExecutionContext(
        Subject(uid(), uid()), uid(), uid(), now() + timedelta(seconds=budget), asyncio.Event(),
        games, (), state or {}, games.refs[0],
    )
    events = [event async for event in agent.run(context, turn)]
    assert [event.type for event in events].count("result") == 1
    return AgentResult.model_validate(events[-1].data)


def fact(game=1, quote=QUOTE, **kwargs):
    return {"game": game, "source": 1, "quote": quote, "gameplay_match": True, **kwargs}


def pick(game=1, **kwargs):
    return {"game": game, "reason": "召唤物能帮你作战。", "fit": "direct", **kwargs}


def plan(**kwargs):
    return PARSE_INTENT, {"shortlist": [{"game": 1, "topic": "summoning"}], **kwargs}


def cards(**kwargs):
    return WORKFLOW_CARDS, {"cards": [{"rank": 1, "match": "从召唤流开始。", **kwargs}]}


K3 = "Campaign progress supports autosave and subsequent continuation on PC."


@pytest.mark.parametrize("passage,flag,expected", [
    (K3, True, True),
    ("离开后下次打开仍从上次的王国进度开始。", True, True),
    ("You cannot save campaign progress to continue later.", False, False),
    ("Total playtime of 60 minutes.", False, False),
    ("Only the settings are saved.", True, False),  # fabricated quote
    (K3, "true", False),  # invalid flag
])
async def test_resume_decision_uses_model_meaning_with_verified_quote(passage, flag, expected):
    class Kingdom(Games):
        async def list_recommendation_candidates(self):
            games = await super().list_recommendation_candidates()
            games[0].update(title="Kingdom Two Crowns", public_title="Kingdom Two Crowns", app_id=701160)
            return games

    jobs = "Villagers take them to become builders and will travel to carry out construction orders on their own."

    async def search(query):
        return [{"title": "Kingdom Two Crowns", "url": "https://store.steampowered.com/app/701160/",
                 "content": f"{jobs} {passage}"}]

    quote = K3 if passage.startswith("Only") else passage
    agent = workflow(
        RecommendationAgent, plan(required_gameplay="指挥小人", target_minutes=60, continue_later=True),
        (EXTRACT_EVIDENCE, {
            "facts": [fact(quote=jobs), fact(quote=quote, gameplay_match=False, continuable=flag)],
            "picks": [pick(reason="村民会自己去执行建设任务。")],
        }),
        cards(match="村民会自己去执行建设任务。", caution="不确定存档和时长。"),
    )
    agent.search.search = search
    result = await run(agent, "想指挥小人，最好一小时左右，能分几次玩。时间不确定也请告诉我。", games=Kingdom())
    chosen = result.candidates[0]
    session = agent.model.calls[2][1]["games"][0]["session"]
    assert session == result.state_patch["last_recommendation"][0]["session"]
    assert session["resume_later"] is expected and session["verified_session_minutes"] is None
    assert session["preferred_minutes"] == 60 and session["limit_minutes"] is None
    assert session["stop_anytime"] is None
    assert chosen.card_copy.caution == chosen.limitations[0] == session["caution"]
    if expected:
        assert chosen.fit == "direct" and chosen.limitations == ["单局用时尚未核实"]
        assert "最接近" not in result.content
    else:
        assert chosen.fit == "partial" and "跨次存档" in result.content


async def test_automatic_save_does_not_satisfy_stop_anytime_or_hard_limit():
    agent = workflow(
        RecommendationAgent, plan(must_interrupt=True, continue_later=True, minutes=60),
        (EXTRACT_EVIDENCE, {"facts": [fact(continuable=True)], "picks": [pick()]}), cards(),
    )
    result = await run(agent, "要能分几次玩，还要求随时能中断，每次最多一小时。")
    chosen = result.candidates[0]
    assert chosen.fit == "partial" and "60 分钟" in chosen.card_copy.caution
    assert "随时中断" in chosen.limitations[1] and len(chosen.limitations) == 2


async def test_joint_selection_ranking_and_card_use_only_verified_games():
    games = Games()
    agent = workflow(
        RecommendationAgent,
        plan(experience=["探索"], count=1, shortlist=[
            {"game": 1, "topic": "summoning"}, {"game": 2, "topic": "coop puzzles"}, {"game": 42},
        ]),
        (EXTRACT_EVIDENCE, {
            "facts": [fact(), fact(2, PORTAL), fact(1, PORTAL), fact(42)],
            "picks": [pick(42), pick(2, reason="双人解谜可以练习配合。"), pick()],
            "retry": {"game": 1, "topic": "extra"},
        }),
        cards(match="一起用传送门解谜。"),
    )
    result = await run(agent, "想和朋友探索解谜，挑一个。", games=games)
    assert len(result.candidates) == 1
    chosen = result.candidates[0]
    assert chosen.title == "Portal 2" and chosen.fit == "direct" and not chosen.limitations
    assert chosen.card_copy.match == "一起用传送门解谜。"
    assert [ref.excerpt for ref in chosen.evidence] == [PORTAL]
    assert len(agent.model.calls) == 3 and len(agent.search.queries) == 2
    assert games.refs[0] not in str(agent.model.calls)
    parsed, ranked = (call[1] for call in agent.model.calls[:2])
    assert parsed["confirmed_preferences"][0]["value"] == "喜欢探索"
    assert ranked["games"][1]["record"]["当前目标"] == "练习配合"
    assert all("练习配合" not in q for q in agent.search.queries)


@pytest.mark.parametrize("budget,topic,again", [
    (30, "short sessions", True), (8, "short sessions", False),
    (30, "user@example.org", False), (30, "summoning", False),
])
async def test_only_retry_one_unresolved_fact_if_budget_and_safe(budget, topic, again):
    first = {"facts": [fact()], "picks": [pick()], "retry": {"game": 1, "topic": topic}}
    second = {**first, "facts": [fact(quote=DURATION, session_minutes=20, gameplay_match=False),
                                 fact(source=2)]}
    agent = workflow(
        RecommendationAgent, plan(required_gameplay="召唤物作战", minutes=20), (EXTRACT_EVIDENCE, first),
        *([(EXTRACT_EVIDENCE, second)] if again else []), cards(),
    )
    result = await run(agent, "召唤流，最多20分钟", budget=budget)
    chosen = result.candidates[0]
    assert len(agent.search.queries) == (2 if again else 1)
    assert len(agent.model.calls) == (4 if again else 3)
    if again:
        assert chosen.fit == "direct" and not chosen.limitations
        assert agent.model.calls[2][1]["can_retry"] is False
    else:
        assert chosen.fit == "partial" and "20 分钟" in chosen.card_copy.caution


async def test_duplicate_retry_never_pays_for_another_ranking():
    agent = workflow(
        RecommendationAgent, plan(must_interrupt=True), (EXTRACT_EVIDENCE, {
            "facts": [fact()], "picks": [pick()], "retry": {"game": 1, "topic": "save and quit"},
        }), cards(),
    )
    result = await run(agent, "要能随时中断")
    assert len(agent.search.queries) == 2 and len(agent.model.calls) == 3
    assert result.candidates[0].fit == "partial"


async def test_text_followup_feedback_and_replacement_with_opt_out():
    games = Games()
    previous = {
        "shown_game_refs": [games.refs[1]], "recommendation_intent": {"goal": "双人合作", "minutes": 20},
        "last_recommendation": [{"title": "Portal 2", "reason": "合作解谜", "excerpts": [PORTAL]}],
    }
    agent = workflow(
        RecommendationAgent, (PARSE_INTENT, {"action": "explain"}),
        (RECOMMENDATION_FOLLOWUP, {"content": "可以和朋友一起解谜。"}),
        (RECOMMENDATION_FOLLOWUP, {"content": "换一批时只找能核实的。"}),
        plan(minutes=None, changed_fields=[]), (EXTRACT_EVIDENCE, {"facts": [fact()], "picks": [pick()]}),
        plan(), (EXTRACT_EVIDENCE, {"facts": [fact()], "picks": [pick()]}), cards(),
    )
    answer = await run(agent, "为什么选这个？", state=previous, games=games)
    assert "解谜" in answer.content and not answer.candidates
    assert agent.model.calls[1][1]["confirmed_recommendations"][0]["excerpts"] == [PORTAL]
    feedback = await run(agent, "不要备选", "feedback", state=previous, games=games)
    assert not agent.search.queries
    previous.update(feedback.state_patch)
    strict = await run(agent, "换一批", "replace", state=previous, games=games)
    assert strict.kind == "clarification" and "不列备选" in strict.content
    assert agent.model.calls[3][1]["feedback"] == "不要备选"
    assert agent.model.calls[4][1]["intent"]["minutes"] == 20
    previous.update(strict.state_patch)
    relaxed = await run(agent, "备选也行", "replace", state=previous, games=games)
    assert relaxed.candidates[0].fit == "partial"
    assert all("Portal 2" not in query for query in agent.search.queries)


async def test_large_catalog_uses_bounded_semantic_selection_before_search():
    class Large(Games):
        async def list_recommendation_candidates(self):
            games = await super().list_recommendation_candidates()
            return [*games, *[{**games[1], "game_ref": uid(), "title": f"Other {i}"} for i in range(50)]]

    agent = workflow(
        RecommendationAgent, plan(experience=["探索"]), (PLAN_SHORTLIST, {"shortlist": [{"game": 1}]}),
        (EXTRACT_EVIDENCE, {"facts": [fact()], "picks": [pick()]}), cards(),
    )
    result = await run(agent, "想探索", games=Large())
    assert result.candidates[0].title == "Terraria"
    assert not agent.model.calls[0][1]["index"] and len(agent.model.calls[1][1]["index"]) == 32
    assert len(agent.search.queries) == 1


async def test_typed_replacement_respects_explicit_change_and_remaps_game_indices():
    games = Games()
    previous = {
        "shown_game_refs": [games.refs[0]], "recommendation_intent": {"goal": "解谜", "minutes": 20},
        "last_recommendation": [{"title": "Terraria", "reason": "探索"}],
    }
    agent = workflow(
        RecommendationAgent,
        plan(action="replace", minutes=45, changed_fields=["minutes"], shortlist=[
            {"game": 1, "topic": "summoning"}, {"game": 2, "topic": "coop puzzles"},
        ]),
        (EXTRACT_EVIDENCE, {"facts": [fact(quote=PORTAL)], "picks": [pick(reason="45分钟肯定能玩完。")]}),
        cards(match="可以两个人解谜。"),
    )
    result = await run(agent, "换一批，这次最多45分钟。", games=games, state=previous)
    assert agent.search.queries == ["Portal 2 coop puzzles"]
    assert result.state_patch["recommendation_intent"]["goal"] == "解谜"
    candidate = result.candidates[0]
    assert candidate.fit == "partial" and "45 分钟" in candidate.card_copy.caution
    assert "肯定" not in candidate.reason


def draft(text="武器会消耗魔力。", **kwargs):
    return {"text": text, "quotes": [{"source": 1, "quote": QUOTE}], **kwargs}


@pytest.mark.parametrize("change,accepted", [
    ({}, True), ({"quotes": []}, False), ({"basis": "game_knowledge", "quotes": []}, False),
    ({"quotes": [{"source": 1, "quote": "not in the source"}]}, False),
    ({"text": "需要10个铁锭。"}, False),
])
async def test_guide_reviewer_can_restore_an_omitted_topic_with_evidence(change, accepted):
    assert GUIDE_WRITING in DRAFT and GUIDE_WRITING in GUIDE_POINT_POLICY
    other = {**draft("召唤武器叫出仆从作战。"), **change}
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"terms": ["classes"], "answer_type": "overview", "topics": ["魔法", "召唤"]}),
        (DRAFT, {"steps": [draft()]}),
        (VERIFY, {"checks": [CHECK, {**CHECK, "step": 2}], "additional_steps": [other],
                  "coverage_complete": True}),
    )
    result = await run(agent, "比较魔法和召唤", "ask")
    assert len(result.guide.steps) == len(result.evidence) == (2 if accepted else 1)
    assert result.guide.partial is not accepted
    assert agent.model.calls[2][1]["passages"][0]["source"] == 1
    assert len(agent.model.calls) == 3


@pytest.mark.parametrize("error,budget,recovers", [
    ("invalid_response", 30, True), ("invalid_shape", 30, True),
    ("invalid_response", 10, False), ("transport", 30, False),
])
async def test_guide_draft_recovers_only_from_format_problems_with_time(error, budget, recovers):
    failure = {} if error == "invalid_shape" else AppError(503, "GUIDE_MODEL_UNAVAILABLE", "", reason=error)
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"terms": ["mana"], "use_saved_goal": False}), (DRAFT, failure),
        (DRAFT, {"steps": [draft()]}), (VERIFY, {"checks": [CHECK]}),
    )
    result = await run(agent, "只讲魔法", "ask", use_personal_record=True, budget=budget)
    assert len(agent.search.queries) == 2
    if recovers:
        assert result.guide and len(agent.model.calls) == 4
        data = agent.model.calls[2][1]
        assert data["compact_retry"] and not data["can_retry"] and data["current_goal"] is None
        assert data["sources"] == agent.model.calls[1][1]["sources"]
    else:
        assert result.kind == "clarification" and len(agent.model.calls) == 2


@pytest.mark.parametrize("depth,needs_source,answer", [
    ("hint", False, True), ("hint", True, True), ("solution", False, False),
])
async def test_only_safe_general_hints_can_skip_progress_question(depth, needs_source, answer):
    agent = workflow(
        GuideAgent,
        (UNDERSTAND, {"progress_sensitive": True, "safe_general_hint": True, "use_game_knowledge": True,
                      "terms": ["mana"] if needs_source else [], "requires_sources": needs_source}),
        (DRAFT, {"steps": [draft() if needs_source else
                            {"text": "先观察落差对速度的影响。", "basis": "practical_tip"}]}),
        (VERIFY, {"checks": [CHECK]}),
    )
    result = await run(agent, "卡在需要速度的房间，只给方向。", "ask",
                       help_depth=depth, spoiler_scope="current_progress")
    assert agent.model.calls[0][1]["help_depth"] == depth
    if answer:
        assert result.guide and bool(agent.search.queries) == needs_source
        assert bool(result.evidence) == needs_source
        assert all(data["general_hint_only"] for _, data in agent.model.calls[1:])
    else:
        assert result.kind == "clarification" and len(agent.model.calls) == 1


async def test_guide_review_repairs_in_place_and_respects_spoiler_and_basis():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"terms": ["mana", "user@example.org"], "answer_type": "overview",
                                 "use_saved_goal": False, "topics": ["魔法"]}),
        (DRAFT, {"steps": [draft(), {"text": "可以先看魔力条再试着施法。", "basis": "practical_tip"}, draft()]}),
        (VERIFY, {"checks": [{**CHECK, "revised_text": "魔法武器会消耗魔力。"},
                             {**CHECK, "step": 2}, {**CHECK, "step": 3, "scope_ok": False}]}),
    )
    result = await run(agent, "介绍魔法玩法", "ask", use_personal_record=True)
    assert result.guide.partial and result.guide.steps[0].text == "魔法武器会消耗魔力。"
    assert result.guide.steps[1].basis == "practical_tip" and not result.guide.steps[1].source_ids
    assert len(result.evidence) == 1 and not result.evidence[0].excerpt
    assert agent.model.calls[1][1]["current_goal"] is None
    assert agent.model.calls[2][1]["topics"] == ["魔法"]
    assert all("@" not in query for query in agent.search.queries)


async def test_basic_advice_skips_search_and_drops_disabled_record():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"use_game_knowledge": True, "answer_type": "overview"}),
        (DRAFT, {"steps": [{"text": "魔法武器会消耗魔力。", "basis": "game_knowledge"}]}),
        (VERIFY, {"checks": [CHECK]}),
    )
    result = await run(agent, "魔法是怎么玩的？", "ask", use_personal_record=False,
                       state={"guide_previous": {"use_record": True, "steps": ["私有进度"]}})
    assert result.guide.steps[0].basis == "game_knowledge" and not result.evidence
    assert not agent.search.queries and "私有进度" not in str(agent.model.calls)
    assert "练习配合" not in str(agent.model.calls)


@pytest.mark.parametrize("basis,revision", [
    ("game_knowledge", None), ("practical_tip", None), ("source", "制作需要10个铁锭。"),
])
async def test_uncited_precision_and_unsupported_revisions_are_blocked(basis, revision):
    step = draft() if basis == "source" else {"text": "可以用铁锭制作。", "basis": basis}
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"terms": ["workbench"], "requires_sources": False}),
        (DRAFT, {"steps": [step]}), (VERIFY, {"checks": [{**CHECK, "revised_text": revision}]}),
    )
    result = await run(agent, "工作台的配方是什么？", "ask")
    assert result.kind == "clarification" and not result.guide and not result.evidence
    assert "铁锭" not in result.content and agent.model.calls[1][1]["requires_sources"]


async def test_guide_conflict_does_not_publish_or_repeat_retrieval():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"terms": ["mana"]}), (DRAFT, {"steps": [draft()]}),
        (VERIFY, {"checks": [CHECK], "gap": "conflict", "retry_topic": "new term"}),
    )
    result = await run(agent, "魔法武器怎么用？", "ask")
    assert result.kind == "clarification" and "不一致" in result.content and not result.evidence
    assert len(agent.search.queries) == 2


async def test_targeted_guide_lookup_only_repeats_draft_with_new_evidence():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"terms": ["sessions"], "requires_sources": True}),
        (DRAFT, {"steps": [], "gap": "evidence", "retry_topic": "short sessions"}),
        (DRAFT, {"steps": [draft("单次约15到20分钟。", quotes=[{"source": 1, "quote": DURATION}])]}),
        (VERIFY, {"checks": [CHECK]}),
    )
    result = await run(agent, "一局多长时间？", "ask")
    assert len(agent.search.queries) == 3 and result.guide.steps[0].text == "单次约15到20分钟。"
    assert agent.model.calls[2][1]["can_retry"] is False


async def test_guide_typed_followup_can_only_reuse_compatible_sources():
    games = Games()
    question = (UNDERSTAND, {"terms": ["mana"], "answer_type": "overview", "reuse_sources": True})
    first = (DRAFT, {"steps": [draft()]})
    compare = (DRAFT, {"steps": [draft("魔法武器消耗魔力，召唤武器叫出仆从作战。")]})
    check = (VERIFY, {"checks": [CHECK]})
    agent = workflow(GuideAgent, question, first, check, question, compare, check, question, compare, check)
    previous = await run(agent, "介绍一下魔法武器", "ask", games=games)
    assert len(agent.search.queries) == 2
    result = await run(agent, "再跟召唤对比一下", "ask", games=games, state=previous.state_patch)
    assert "召唤" in result.content and len(agent.search.queries) == 2
    await run(agent, "换个版本呢？", "ask", games=games, state=result.state_patch, game_version="1.4.4")
    assert len(agent.search.queries) == 4 and "1.4.4" in agent.search.queries[-1]


@pytest.mark.parametrize("first_pass", [True, False])
async def test_direction_is_a_boundary_even_when_planned_as_overview(first_pass):
    agent = workflow(
        GuideAgent,
        (UNDERSTAND, {"terms": ["mana"], "style": "overview", "direction_only": first_pass}),
        (DRAFT, {"steps": [draft("看看魔力条的变化。"), draft("在这里按下机关。"), draft("再去下一关。")]}),
        (VERIFY, {"direction_only": True, "coverage_complete": True,
                  "checks": [CHECK, {**CHECK, "step": 2, "depth_ok": False}, {**CHECK, "step": 3}],
                  "additional_steps": [draft("再去下一关。")]}),
    )
    result = await run(agent, "只提醒我观察什么，别给解法。", "ask", help_depth="hint")
    assert result.guide.answer_type == "steps" and len(result.guide.steps) == 1
    assert result.state_patch["guide_previous"]["style"] == "hint"
    assert "魔力条" in result.content and "机关" not in result.content
    if first_pass:
        assert agent.model.calls[1][1]["max_points"] == 2
        assert agent.model.calls[2][1]["extra_slots"] == 0


async def test_public_rule_can_be_checked_without_player_stage():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"style": "fact", "terms": ["mana"], "progress_sensitive": True}),
        (DRAFT, {"steps": [draft("魔法武器消耗魔力。"), draft("补充一段无关信息。")]}),
        (VERIFY, {"checks": [CHECK]}),
    )
    result = await run(agent, "魔法武器消耗什么资源？", "ask", spoiler_scope="current_progress")
    assert agent.search.queries and agent.model.calls[1][1]["requires_sources"]
    assert len(result.guide.steps) == 1 and not result.guide.partial


async def test_basic_fact_without_search_terms_does_not_ask_for_a_level():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"style": "fact", "use_game_knowledge": True}),
        (DRAFT, {"steps": [{"text": "魔法攻击会消耗魔力。", "basis": "game_knowledge"}]}),
        (VERIFY, {"checks": [CHECK]}),
    )
    result = await run(agent, "蓝条有什么用？", "ask")
    assert result.guide and not agent.search.queries


async def test_deepen_advances_one_level_even_when_original_request_was_a_nudge():
    replies = []
    for text in ("先看看魔力条。", "试着施放一次，观察魔力条的变化。", "施法消耗魔力，等恢复后再试。"):
        replies.extend([(UNDERSTAND, {"terms": ["mana"], "style": "hint", "safe_general_hint": True,
                                       "progress_sensitive": True, "direction_only": True}),
                        (DRAFT, {"steps": [draft(text)]}),
                        (VERIFY, {"checks": [CHECK], "direction_only": True})])
    agent = workflow(GuideAgent, *replies)
    games = Games()
    first = await run(agent, "魔力有什么用，先给方向", "ask", games=games)
    state = first.state_patch
    for level in ("detailed", "solution"):
        result = await run(agent, "再多透露一点", "deepen", games=games, state=state)
        assert result.guide.depth == level and result.guide.spoiler_scope == "current_progress"
        assert agent.model.calls[-2][1]["conditions"]["depth"] == level
        assert ("controlled experiment" if level == "detailed" else "conditional action") in (
            agent.model.calls[-2][1]["writing_goal"]
        )
        state = result.state_patch


@pytest.mark.parametrize("order", [("施法消耗魔力。", "仆从会独立战斗。"), ("仆从会独立战斗。", "施法消耗魔力。")])
async def test_feedback_anchors_to_actual_selected_step(order):
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["resources"]}),
                     (DRAFT, {"steps": [draft(t) for t in order]}),
                     (VERIFY, {"checks": [CHECK, {**CHECK, "step": 2}]}),
                     (UNDERSTAND, {"terms": ["resources"], "attempted_step": 2}),
                     (DRAFT, {"steps": [draft("换条思路，留意其他资源。")]}),
                     (VERIFY, {"checks": [CHECK]}))
    games = Games()
    first = await run(agent, "给我两条建议", "ask", games=games)
    result = await run(agent, "后面那条已经做了，没改善。", "feedback", games=games, state=first.state_patch)
    assert result.guide
    assert all(data["attempted"] == [order[1]] for _, data in agent.model.calls[-2:])


@pytest.mark.parametrize("plan", [{}, {"tried": "魔力是满的，仍然不行。", "attempted_step": 1}])
async def test_partial_attempt_does_not_discard_the_entire_previous_step(plan):
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["resources"]}),
                     (DRAFT, {"steps": [draft("检查魔力和体力。")]}), (VERIFY, {"checks": [CHECK]}),
                     (UNDERSTAND, {"terms": ["resources"], **plan}),
                     (DRAFT, {"steps": [draft("试着单独观察体力。")]}), (VERIFY, {"checks": [CHECK]}))
    games = Games()
    first = await run(agent, "攻击没反应", "ask", games=games)
    await run(agent, "魔力是满的，仍然不行。", "feedback", games=games, state=first.state_patch)
    assert agent.model.calls[-2][1]["attempted"] == ["魔力是满的，仍然不行。"]


async def test_mismatch_found_by_draft_after_mode_was_missed():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["rules"]}),
                     (DRAFT, {"steps": [], "applicability": "mode"}))
    result = await run(agent, "竞技场模式，强化怎么生效？", "ask")
    assert "模式限制" in result.content and "哪个模式" not in result.content


async def test_scope_diagnosis_with_known_mode_can_be_refined_without_exposing_steps():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["rules"], "mode_text": "竞技场"}),
                     (DRAFT, {"steps": [], "gap": "scope"}), (VERIFY, {"gap": "mode"}))
    result = await run(agent, "竞技场怎么配合？", "ask")
    assert "其他模式" in result.content and not result.guide


async def test_missing_detail_and_target_are_both_explained():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["rules"], "mode_text": "竞技场"}),
                     (DRAFT, {"steps": [], "gap": "evidence"}), (VERIFY, {"gap": "target"}))
    result = await run(agent, "竞技场这个强化有什么用？", "ask")
    assert "没有提供" in result.content and "名称" in result.content


async def test_translated_mode_requires_a_literal_witness_and_keeps_known_mode():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["rules"], "mode": "competitive",
                     "mode_text": "竞技场模式", "mode_sensitive": True}),
                     (DRAFT, {"steps": [], "gap": "mode"}))
    result = await run(agent, "我在竞技场模式，强化怎么生效？", "ask")
    assert agent.model.calls[1][1]["conditions"]["mode"] == "竞技场模式"
    assert "竞技场模式" in result.content and "哪个模式" not in result.content


async def test_duplicate_check_cannot_assign_a_revision_to_another_point():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["mana"]}),
                     (DRAFT, {"steps": [draft(), draft("检查魔力值的变化。")]}),
                     (VERIFY, {"checks": [CHECK, {**CHECK, "step": 2}, {**CHECK, "step": 1,
                              "revised_text": "重复检查的内容。"}], "coverage_complete": True}))
    result = await run(agent, "介绍魔法", "ask")
    assert result.guide.partial and len(result.guide.steps) == 1
    assert result.guide.steps[0].text == "检查魔力值的变化。"
    assert result.guide.partial_reason


async def test_verify_transport_failure_never_asks_player_for_missing_facts():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["mana"]}), (DRAFT, {"steps": [draft()]}),
                     (VERIFY, AppError(503, "GUIDE_MODEL_UNAVAILABLE", "", reason="transport")))
    result = await run(agent, "魔力有什么用", "ask")
    assert "重试" in result.content and "资料不足" not in result.content and not result.guide


async def test_unidentified_location_is_not_a_general_mechanic():
    agent = workflow(GuideAgent, (UNDERSTAND, {"style": "hint", "scene": "unknown",
                                             "progress_sensitive": True, "safe_general_hint": True}))
    result = await run(agent, "这里要怎么过去？", "ask")
    assert "看到" in result.content and not agent.search.queries


async def test_known_version_mismatch_does_not_ask_for_version_again():
    agent = workflow(GuideAgent, (UNDERSTAND, {"style": "fact", "terms": ["mana"], "version_sensitive": True}),
                     (DRAFT, {"steps": [], "gap": "version"}))
    result = await run(agent, "我这版强化要用多少材料？", "ask", game_version="Console 2.5")
    assert "Console 2.5" in result.content and "确认版本" not in result.content


async def test_invalid_excerpt_id_rejected_even_when_model_approves():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["mana"], "requires_sources": True}),
                     (DRAFT, {"steps": [{"text": "不可信的内容。", "citation_ids": [999]},
                                       {"text": "魔法消耗魔力。", "citation_ids": [1]}]}),
                     (VERIFY, {"checks": [CHECK], "coverage_complete": False}))
    result = await run(agent, "讲讲施法", "ask")
    assert "不可信" not in result.content and result.guide.partial and len(result.evidence) == 1


async def test_current_focus_and_named_effect_survive_contradictory_plan():
    agent = workflow(GuideAgent, (UNDERSTAND, {"style": "hint", "scene": "unknown", "terms": ["mana"],
                     "mechanic_text": "魔力消耗", "use_saved_goal": True, "focus_text": "施法"}),
                     (DRAFT, {"steps": [draft()]}), (VERIFY, {"checks": [CHECK]}))
    answer = await run(agent, "想学施法，魔力消耗怎么看？", "ask", use_personal_record=True)
    assert answer.guide
    for _, data in agent.model.calls[1:]:
        assert data["current_goal"] == "施法" and data["visible"] == ["魔力消耗"]


async def test_review_identifies_specific_mismatch_before_generic_evidence_retry():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["mana"], "mode_text": "竞技场"}),
                     (DRAFT, {"steps": [], "gap": "evidence", "retry_topic": "alternative"}),
                     (VERIFY, {"gap": "mode"}))
    result = await run(agent, "竞技场里这个效果怎么触发？", "ask")
    assert "其他模式" in result.content and len(agent.search.queries) == 2


async def test_multiple_adjacent_spans_preserve_verbatim_support():
    agent = workflow(GuideAgent, (UNDERSTAND, {"terms": ["mana"]}),
                     (DRAFT, {"steps": [{"text": "使用法术会消耗魔力。", "citation_ids": [1, 2, 3, 4]}]}),
                     (VERIFY, {"checks": [CHECK]}))
    text = "Terraria spells use mana. Mana recovers. Watch the gauge. Try casting."

    async def lookup(query):
        return [{"title": "Terraria", "url": "https://example.org/game", "content": text}]

    agent.search.search = lookup
    result = await run(agent, "解释施法", "ask", help_depth="detailed", spoiler_scope="current_game")
    assert result.guide and result.evidence[0].excerpt == text


async def test_review_omits_semantic_repetition_without_partial_warning():
    agent = workflow(
        GuideAgent, (UNDERSTAND, {"style": "advice", "terms": ["mana"]}),
        (DRAFT, {"steps": [draft("魔法武器需要魔力。"), draft("使用法术会消耗魔力。")]}),
        (VERIFY, {"coverage_complete": True, "checks": [CHECK, {**CHECK, "step": 2, "redundant": True}]}),
    )
    result = await run(agent, "施法前留意什么？", "ask")
    assert len(result.guide.steps) == len(result.evidence) == 1 and not result.guide.partial
    assert agent.model.calls[2][1]["writing_goal"] == agent.model.calls[1][1]["writing_goal"]


async def test_narrow_recommendation_keeps_one_copy_of_repeated_text():
    agent = workflow(
        RecommendationAgent, plan(), (EXTRACT_EVIDENCE, {"facts": [fact()], "picks": [pick()]}),
        cards(gameplay="召唤物可以帮你打怪。", match="召唤物可以帮你打怪。"),
    )
    result = await run(agent, "想玩召唤物帮我打怪的游戏")
    card = result.candidates[0].card_copy
    assert card.match == "召唤物可以帮你打怪。" and card.gameplay is None
