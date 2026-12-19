"""One production extraction per synthetic case. Only the shared ledger handles reservation/settlement."""

import asyncio
import json
import sqlite3
import sys
from time import perf_counter
from types import SimpleNamespace
from urllib.parse import urlsplit

from app.core import Settings
from app.integrations.agent_grounding import EXTRACT_PROFILE
from app.integrations.tool_agent import ToolAgent
from common import CASES, OUT, ROOT, compact, table


class EmptyNotes:
    # No card has pre-existing free notes. No calls to live personal data or game tools.
    async def get_game_info(self, ref):
        return {"id": "synthetic-entry"}

    async def query_personal_context(self, scope, entry_id, categories):
        assert categories == ["自由条目"]
        return SimpleNamespace(items=[])


async def run():
    if sys.argv[1:] != ["--live"] or not (ROOT / "runtime/poc123/ledger.db").is_file():
        raise SystemExit("Requires --live and existing shared ledger")
    from poc123 import meter

    with sqlite3.connect(meter.DB) as db:
        assert meter.cap == 30 and db.execute("select count(*) from info where k='before'").fetchone()[0]
        print("Ledger before", db.execute("select sum(ceiling) from calls").fetchone()[0])
    settings = Settings()
    assert settings.agent_engine == "workflow" and settings.recommendation_model == "deepseek-flash"
    assert urlsplit(settings.recommendation_model_base_url).hostname == "api.deepseek.com"
    assert settings.recommendation_model_api_key
    plans = table("04-画像提取.csv")
    assert len(CASES) == len(plans) == 24 and sum(int(p["应变更数"]) for p in plans) == 15
    assert all((c["id"], c["message"]) == (p["题号"], p["原话"]) for c, p in zip(CASES, plans))
    agents = {k: ToolAgent(settings, k) for k in ("recommendation", "guide")}
    meter.initialize()

    async def capture(client, request, **kwargs):
        body = json.loads(request.content)
        assert request.url.host == "api.deepseek.com" and request.method == "POST"
        assert body["messages"][0]["content"] == EXTRACT_PROFILE and not row["calls"]
        assert json.loads(body["messages"][1]["content"]) == {
            "kind": c["kind"],
            "latest_user_message": c["message"],
        }
        res = await meter.watch(client, request, **kwargs)
        if res.is_success:
            row["response"] = res.json()["choices"][0]["message"]["content"]
        return res

    meter.httpx.AsyncClient.send = capture
    with (OUT / "04-模型.jsonl").open("x", encoding="utf8") as f:
        for c in CASES:
            row = {"id": "poc45-" + OUT.name + "-" + c["id"], "calls": [], "start": perf_counter()}
            meter.trace.set(row)
            ctx = SimpleNamespace(tools=EmptyNotes(), game_ref="synthetic-game" if c["app_id"] else None)
            row["observations"] = await agents[c["kind"]].extract_profile(ctx, c["message"])
            del row["start"]
            try:
                raw = json.loads(row["response"]).get("profile_observations")
                row["status"] = ("有意图" if raw else "空数组") if isinstance(raw, list) else "格式错误"
            except (ValueError, AttributeError, TypeError):
                row["status"] = "格式错误"
            except KeyError:
                row["status"] = "传输失败"
            print(c["id"], row["status"], row.get("response", ""), flush=True)
            f.write(compact(row) + "\n")
            f.flush()
            if row["status"] == "传输失败":
                raise SystemExit("Check transport before proceeding")


if __name__ == "__main__":
    asyncio.run(run())
