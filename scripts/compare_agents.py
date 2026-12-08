"""Compare the two providers over one public game library and one captured search corpus."""
from __future__ import annotations

import argparse
import asyncio
import json
from datetime import timedelta
from pathlib import Path
from time import perf_counter
from uuid import UUID

import httpx

from app.core import AppError, Settings, now, uid
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.guide import GuideAgent
from app.integrations.recommendation import RecommendationAgent
from app.integrations.recommendation_clients import TavilySearch
from app.integrations.tool_agent import ToolAgent
from app.schemas import AgentResult, PersonalContextResult, Turn

KINGDOM = "Kingdom Two Crowns"
TERRARIA = "Terraria"
GAMES = (
    (1172470, "Apex Legends", ["动作", "射击", "多人"]),
    (646570, "Slay the Spire", ["策略", "卡牌", "肉鸽"]),
    (322330, "Don't Starve Together", ["生存", "冒险", "探索", "资源管理"]),
    (1293830, "Forza Horizon 4", ["竞速", "开放世界"]),
    (1426210, "It Takes Two", ["冒险", "多人", "平台跳跃"]),
    (504230, "Celeste", ["动作", "平台跳跃"]),
    (413150, "Stardew Valley", ["经营", "种田", "角色扮演"]),
    (105600, TERRARIA, ["沙盒", "探索", "生存", "战斗"]),
    (701160, KINGDOM, ["策略", "塔防", "建造"]),
)

QUERIES = {
    KINGDOM: [
        "Kingdom Two Crowns recruit villagers give hammer bow builders archers automatically jobs",
        "Kingdom Two Crowns campaign save continue recruit subjects Steam",
    ],
    TERRARIA: [
        "Terraria Steam explore fight monsters open world save and exit",
        "Terraria sandbox exploration combat save resume single player",
    ],
    "guide": [
        "Terraria class playstyles gameplay how it works examples",
        "Terraria weapon damage types wiki melee ranged magic summon mana ammo",
    ],
}


class SampleLibrary:
    def __init__(self, corpus):
        self.games = []
        for app_id, title, tags in GAMES:
            prefix = f"https://store.steampowered.com/app/{app_id}/"
            steam = next((row for row in corpus.get(title, []) if row["url"].startswith(prefix)), None)
            self.games.append({
                "app_id": app_id, "title": title, "public_title": title,
                "entry_id": str(UUID(int=app_id + 10000000)), "game_ref": str(UUID(int=app_id)),
                "minutes": None, "tags": tags, "estimate": {},
                "store_description": {"source": "steam_store", "value": steam["content"]} if steam else None,
            })

    async def list_recommendation_candidates(self):
        return self.games

    async def get_game_info(self, game_ref):
        game = next(row for row in self.games if row["game_ref"] == game_ref)
        return {
            "id": game["entry_id"], "display_name": game["title"],
            "platform": "steam", "external_id": str(game["app_id"]),
        }

    async def query_library_analysis(self):
        return {"status": "ready", "result": {"total": len(self.games), "preferences": []}}

    async def query_personal_context(self, *_):
        return PersonalContextResult(availability="empty")


class CapturedSearch:
    available = True

    def __init__(self, corpus, case):
        self.corpus = corpus
        self.case = case
        self.calls = 0

    async def search(self, query):
        self.calls += 1
        if self.case == "guide":
            return self.corpus["guide"]
        for _, title, _ in GAMES:
            if title.casefold() in query.casefold():
                return self.corpus.get(title, [])
        return self.corpus[self.case]


async def capture(settings):
    search = TavilySearch(settings.tavily_api_key)

    async def search_with_retry(query):
        for _ in range(2):
            try:
                return await search.search(query)
            except (httpx.HTTPError, ValueError):
                continue
        return []

    async def archive(queries):
        batches = await asyncio.gather(*(search_with_retry(query) for query in queries))
        # Preserve different passages from the same URL for inspection and replay.
        return list({
            (row["url"], row["content"]): row for batch in batches for row in batch
        }.values())

    results = await asyncio.gather(*(archive(queries) for queries in QUERIES.values()))
    corpus = dict(zip(QUERIES, results, strict=True))
    if any(not rows for rows in corpus.values()):
        raise SystemExit("Could not capture search results for every case. Retry or use an existing snapshot.")
    return corpus


async def evaluate(settings, engine, case, corpus):
    guide = case == "guide"
    if engine == "workflow":
        provider = GuideAgent(settings) if guide else RecommendationAgent(settings)
    else:
        provider = ToolAgent(settings, "guide" if guide else "recommendation")
    provider.search = search = CapturedSearch(corpus, case)
    tools = SampleLibrary(corpus)
    game_ref = str(UUID(int=105600)) if guide else None
    history = []
    state = {}
    session = uid()
    subject = Subject(uid(), uid())

    async def run(message, action):
        start = perf_counter()
        before = search.calls
        budget = getattr(provider, "time_budget_seconds", 30)
        history.append({"role": "user", "content": message})
        context = ExecutionContext(
            subject, session, uid(), now() + timedelta(seconds=budget), asyncio.Event(),
            tools, tuple(history), state, game_ref,
        )
        turn = Turn(client_request_id=uid(), action=action, message=message)
        record = {"engine": engine, "model": settings.recommendation_model, "case": case, "action": action}
        try:
            async with asyncio.timeout(budget):
                async for event in provider.run(context, turn):
                    if event.type != "result":
                        continue
                    result = AgentResult.model_validate(event.data)
                    state.update(result.state_patch)
                    history.append({"role": "assistant", "content": result.content})
                    record.update({
                        "result": result.kind, "content": result.content,
                        "guide_items": len(result.guide.steps) if result.guide else 0,
                        "games": [{
                            "title": pick.title, "reason": pick.reason, "limitations": pick.limitations,
                            "urls": [str(ref.url) for ref in pick.evidence],
                        } for pick in result.candidates],
                        "sources": list(dict.fromkeys(str(ref.url) for ref in result.evidence)),
                    })
        except (AppError, TimeoutError) as error:
            record["result"] = getattr(error, "code", type(error).__name__)
        record["seconds"] = round(perf_counter() - start, 2)
        record["searches"] = search.calls - before
        print(json.dumps(record, ensure_ascii=False), flush=True)
        return record.get("result")

    if case == KINGDOM:
        await run("我想玩经营类游戏，可以给小人分派任务，让他们自己去做，我主要负责指挥。一次大概玩一小时，希望能分几次继续玩。", "recommend")
    elif case == TERRARIA:
        await run("我想玩探险打怪的游戏，最好可以玩的时间长一点，不要求一次性玩完。", "recommend")
    else:
        await run("我听说有几个职业，我需要你给我介绍一下各个职业", "ask")
        await run("能再比较一下近战和召唤吗？我刚开始玩，有什么主要区别？", "ask")


async def main(args):
    settings = Settings()
    if not settings.recommendation_model_api_key or not settings.recommendation_model:
        raise SystemExit("Configure the model in .env before running this comparison.")
    if args.snapshot and args.snapshot.exists():
        corpus = json.loads(args.snapshot.read_text(encoding="utf-8"))
    else:
        corpus = await capture(settings)
        if args.snapshot:
            args.snapshot.write_text(json.dumps(corpus, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"captured_sources": {key: len(rows) for key, rows in corpus.items()}}), flush=True)
    variants = [("workflow", settings), ("langchain", settings)]
    if args.compare_model:
        variants.append(("langchain", settings.model_copy(update={"recommendation_model": args.compare_model})))
    for engine, configuration in variants:
        await asyncio.gather(*(evaluate(configuration, engine, case, corpus) for case in QUERIES))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--snapshot", type=Path, help="Reuse or write a snapshot of the public search excerpts.")
    parser.add_argument("--compare-model", help="Run the LangChain provider with another model at the same endpoint.")
    asyncio.run(main(parser.parse_args()))
