"""Replay public evidence and evaluate the product assistant with the configured real model."""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID

import httpx
from compare_agents import GAMES, KINGDOM, QUERIES, TERRARIA, SampleLibrary

from app.core import AppError, Settings, now, uid
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.recommendation_clients import TavilySearch
from app.integrations.tool_agent import ToolAgent
from app.personal_claims import reviewed_claims
from app.schemas import AgentResult, PersonalContextResult, PersonalItem, Turn

EXTRA_QUERIES = {
    "classes": [
        "Terraria wiki melee weapon class swords no mana ammunition ranged weapons ammo",
        "Terraria wiki magic weapons mana summon weapons minions combat",
        "Terraria combat class melee ranged magic summoner playstyles and mechanics",
    ],
    "Stardew Valley": ["Stardew Valley Steam farm crops animals daily routine saving at sleep"],
    "Slay the Spire": ["Slay the Spire Steam deckbuilding cards strategy roguelike turn based"],
    "Portal 2": ["Portal 2 portal momentum flinging conservation speed walkthrough physics"],
}
MANAGE = "我想给小人派活，让他们自己做。一次大概一小时，希望能分多次玩。"
EXPLORE = "想玩探险打怪、能分几次玩的游戏，最好能慢慢推进。"
CHOICE = "想随便玩一会儿，有点进展就行。"
OVERVIEW = "泰拉瑞亚有哪些职业？请逐个介绍玩法。"
COMPARE = "再比较近战和召唤。我刚开始玩，不太擅长走位。"
HABIT = "我平时一坐下大概就玩四十分钟，太长的局得等周末。"
TEMPORARY = "今晚想玩种田。我朋友已经打过肉山。如果我打过了再问装备。"
PROGRESS = "我现在刚把史莱姆王打完，接下来想攒一套远程装备。"


class EvaluationLibrary(SampleLibrary):
    def __init__(self, corpus, profile):
        super().__init__(corpus)
        self.profile = profile or {}
        self.profile_reads = []
        self.games.append({
            "app_id": 620, "title": "Portal 2", "public_title": "Portal 2",
            "entry_id": str(UUID(int=10000620)), "game_ref": str(UUID(int=620)),
            "minutes": None, "tags": ["解谜", "冒险"], "estimate": {},
        })

    async def query_personal_context(self, scope, entry_id, categories):
        self.profile_reads.append(scope)
        items = [
            PersonalItem(
                item_id=uid(), scope=scope, library_entry_id=entry_id, category=category,
                value=value, revision=1, locked=False, updated_at=now(),
            )
            for category, value in self.profile.items() if category in categories
        ]
        return PersonalContextResult(availability="available" if items else "empty", items=items)


class EvidenceReplay:
    available = True

    def __init__(self, corpus, genre):
        self.corpus = corpus
        self.genre = genre
        self.calls = 0

    async def search(self, query):
        self.calls += 1
        if self.genre == "guide" and TERRARIA.casefold() in query.casefold():
            rows = self.corpus.get("classes", []) + self.corpus.get("guide", [])
            terms = set(query.casefold().split()[1:])
            return sorted(
                rows, key=lambda row: -len(terms & set((row["title"] + " " + row["content"]).casefold().split()))
            )[:4]
        for title in ["Portal 2", *(title for _, title, _ in GAMES)]:
            if title.casefold() in query.casefold():
                return self.corpus.get(title, [])
        return []


async def public_corpus(settings, snapshot):
    corpus = json.loads(snapshot.read_text(encoding="utf-8")) if snapshot.exists() else {}
    queries = {**QUERIES, **EXTRA_QUERIES}
    tavily = TavilySearch(settings.tavily_api_key)

    async def collect(name, terms):
        if corpus.get(name):
            return
        rows = {}
        for term in terms:
            try:
                for row in await tavily.search(term):
                    rows[(row["url"], row["content"])] = row
            except (httpx.HTTPError, ValueError):
                continue
        corpus[name] = list(rows.values())

    await asyncio.gather(*(collect(name, terms) for name, terms in queries.items()))
    snapshot.write_text(json.dumps(corpus, ensure_ascii=False, indent=2), encoding="utf-8")
    return corpus


class EvaluationRun:
    def __init__(self, settings, corpus, mode, ref=None, profile=None, live=False):
        self.agent = ToolAgent(settings, mode)
        if not live:
            self.agent.search = EvidenceReplay(corpus, mode)
        self.library = EvaluationLibrary(corpus, profile)
        self.game_ref = str(UUID(int=ref)) if ref else None
        self.state = {}
        self.messages = []
        self.subject = Subject(uid(), uid())
        self.session = uid()
        self.mode = mode

    async def turn(self, label, question, action, check, **params):
        start = perf_counter()
        self.messages.append({"role": "user", "content": question})
        deadline = self.agent.time_budget_seconds
        context = ExecutionContext(
            self.subject, self.session, uid(), now() + timedelta(seconds=deadline), asyncio.Event(),
            self.library, tuple(self.messages), self.state, self.game_ref,
        )
        request = Turn(client_request_id=uid(), action=action, message=question, **params)
        evidence_reads = len(self.library.profile_reads)
        try:
            async with asyncio.timeout(deadline):
                result = None
                async for event in self.agent.run(context, request):
                    if event.type == "result":
                        result = AgentResult.model_validate(event.data)
            if result is None:
                raise RuntimeError("No result")
        except (AppError, TimeoutError) as error:
            print(json.dumps({"case": label, "error": getattr(error, "code", type(error).__name__)}), flush=True)
            return None
        observations = result.state_patch.pop("profile_observations", [])
        claims = reviewed_claims(question, self.mode, observations)
        self.state.update(result.state_patch)
        self.messages.append({"role": "assistant", "content": result.content})
        if result.candidates:
            self.state.setdefault("shown_game_refs", []).extend(str(pick.game_ref) for pick in result.candidates)
        reads = len(self.library.profile_reads) - evidence_reads
        score = check(result, claims, reads)
        print(json.dumps({
            "case": label, "checks": score, "seconds": round(perf_counter() - start, 1),
            "kind": result.kind, "content": result.content,
            "picks": [{
                "title": pick.title, "reason": pick.reason, "limitations": pick.limitations,
                "evidence": [str(ref.url) for ref in pick.evidence],
            } for pick in result.candidates],
            "profile_reads": reads,
            "profile": [{"category": claim.category, "value": claim.value, "quote": claim.quote,
                         "review_only": claim.review_only} for claim in claims],
            "sources": [str(ref.url) for ref in result.evidence],
        }, ensure_ascii=False), flush=True)
        return result


def recommendation_checks(title):
    return lambda result, _, reads: {
        "top_match": bool(result.candidates and result.candidates[0].title == title),
        "sources": bool(result.candidates and all(pick.evidence for pick in result.candidates)),
        "loaded_profile": reads > 0,
    }


def guide_checks(*topics, personal=False, separate=False):
    def check(result, _, reads):
        steps = result.guide.steps if result.guide else []
        return {
            "coverage": bool(steps) and all(
                any(topic in (item.text[:16] if separate else item.text) for item in steps) for topic in topics
            ),
            "sources": bool(result.evidence),
            "profile_scope": (reads > 0) == personal,
        }
    return check


def profile_checks(*facts):
    return lambda _, claims, __: {
        "expected_values": all(any(category == claim.category and value in claim.value for claim in claims)
                               for category, value in facts),
        "expected_count": len(claims) == len(facts),
        "semantic_values_reviewed": all(claim.review_only for claim in claims),
    }


async def evaluate(args, settings, corpus):
    def run(mode, ref=None, profile=None, *, live=False):
        return EvaluationRun(settings, corpus, mode, ref, profile, live)

    async def exploration():
        session = run("recommendation")
        await session.turn("R2", EXPLORE, "recommend", recommendation_checks(TERRARIA))
        seen = list(session.state.get("shown_game_refs", []))
        session.state["excluded_game_refs"] = seen
        await session.turn(
            "R5a", "按刚才的偏好换一批游戏。", "replace",
            lambda result, *_: {
                "excluded_previous": bool(seen) and all(str(pick.game_ref) not in seen for pick in result.candidates),
            },
        )
        await session.turn(
            "R5b", "先说说《泰拉瑞亚》这款，分几次玩有什么取舍？", "compare",
            lambda result, *_: {
                "no_new_batch": not result.candidates,
                "focused": any(title in result.content for title in ("泰拉瑞亚", TERRARIA)),
                "kept_ownership": not any(text in result.content for text in ("不在你当前库", "库里没有这款", "未拥有")),
            },
        )

    async def classes():
        session = run("guide", 105600)
        await session.turn("G1", OVERVIEW, "ask", guide_checks("近战", "远程", "魔法", "召唤", separate=True))
        await session.turn("G2", COMPARE, "ask", guide_checks("近战", "召唤"))

    async def progress():
        session = run("guide", 105600)
        await session.turn("P3", PROGRESS, "ask", profile_checks(
            ("当前进度", "史莱姆王"), ("当前目标", "远程"),
        ), use_personal_record=True)

    async def personalized_guide():
        session = run("guide", 105600, {"当前进度": "刚开始探索地表", "当前目标": "攒一套远程装备"})
        question = "按我现在的情况，新手玩法下一步该怎么选？"
        await session.turn("G4a", question, "ask", guide_checks("远程", personal=True), use_personal_record=True)
        await session.turn("G4b", question, "ask", guide_checks(), use_personal_record=False)

    if args.live:
        await asyncio.gather(
            run("guide", 105600, live=True).turn(
                "live-G1", OVERVIEW, "ask", guide_checks("近战", "远程", "魔法", "召唤", separate=True),
            ),
            run("recommendation", live=True).turn("live-R1", MANAGE, "recommend", recommendation_checks(KINGDOM)),
        )
        return
    await asyncio.gather(
        run("recommendation").turn("R1", MANAGE, "recommend", recommendation_checks(KINGDOM)),
        exploration(), classes(), progress(),
    )
    await asyncio.gather(
        run("recommendation").turn("R3", "最多只有 20 分钟，只要有资料确认单次能在这段时间内结束的游戏。", "recommend",
                                   lambda result, *_: {"no_unverified_pick": all(
                                       pick.fit == "partial" and any("20 分钟" in gap for gap in pick.limitations)
                                       for pick in result.candidates
                                   )}),
        run("recommendation", profile={"玩法偏好": "喜欢 种田"}).turn(
            "R4a", CHOICE, "recommend", recommendation_checks("Stardew Valley"),
        ),
        run("recommendation", profile={"玩法偏好": "喜欢 卡牌"}).turn(
            "R4b", CHOICE, "recommend", recommendation_checks("Slay the Spire"),
        ),
        run("guide", 620).turn(
            "G3", "卡在一个需要用传送门获得速度的房间，只给方向。", "ask",
            lambda result, *_: {
                "uses_height": any(word in result.content for word in ("落差", "高度", "下落", "掉落", "高处")),
                "hint_depth": bool(result.guide and result.guide.answer_type == "steps" and len(result.guide.steps) <= 2),
                "sources": bool(result.evidence),
            },
        ),
    )
    await asyncio.gather(
        run("recommendation").turn("P1", HABIT, "recommend", profile_checks(("游玩习惯", "40"))),
        run("recommendation").turn("P2", TEMPORARY, "recommend", profile_checks()),
        run("recommendation", profile={"玩法偏好": "喜欢 种田"}).turn(
            "R4c", "我平时偏爱种田，但我这次明确想玩卡牌构筑，最好能用构筑打过敌人。", "recommend",
            recommendation_checks("Slay the Spire"),
        ),
        personalized_guide(),
    )


async def main(args):
    settings = Settings()
    if not settings.recommendation_model_api_key or not settings.tavily_api_key:
        raise SystemExit("Configure the model and Tavily in .env before evaluation.")
    corpus = await public_corpus(settings, args.snapshot)
    print(json.dumps({"public_passages": {key: len(rows) for key, rows in corpus.items()}}), flush=True)
    await evaluate(args, settings, corpus)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", required=True, type=Path)
    parser.add_argument("--live", action="store_true", help="Run the two spot checks against live Tavily.")
    asyncio.run(main(parser.parse_args()))
