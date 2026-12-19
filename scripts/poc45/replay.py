"""Run only via isolated.py. Pytest creates an independent schema per test."""

import json
import os
from dataclasses import asdict
from uuid import uuid4

import pytest
from app import tasks
from app.core import now
from app.integrations.agent_grounding import EXTRACT_PROFILE
from app.integrations.guide import UNDERSTAND
from app.integrations.recommendation import EXTRACT_EVIDENCE, PARSE_INTENT
from app.models import LibraryAnalysis
from app.schemas import AgentEvent, AgentResult
from common import CASES, DESIGN, OUT, save
from sqlalchemy.engine import make_url
from tests import conftest
from tests.test_guide import GuideModelFixture, GuideSearchFixture
from tests.test_personal_records import add, context, set_policy
from tests.test_recommendation import ModelFixture, enable_ai, wait_for

app, client, register, write = conftest.app, conftest.client, conftest.register, conftest.write
url = make_url(os.environ["TEST_DATABASE_URL"])
assert url.host == "127.0.0.1" and url.database == "poc45_test" and url.port
models = {
    r["id"][-3:]: r for r in map(json.loads, (OUT / "04-模型.jsonl").read_text(encoding="utf8").splitlines())
}
assert len(models) == 24
phase = os.getenv("POC45_PHASE")


class LocalModel:
    available = True

    def __init__(self, kind):
        self.fixture = GuideModelFixture() if kind == "guide" else ModelFixture()
        self.profile_reads = []
        self.prompts = []

    async def json(self, instructions, data, **kw):
        self.prompts.append(instructions[:26])
        assert instructions != EXTRACT_PROFILE
        if instructions == UNDERSTAND:
            return {"terms": ["exploration"], "version_sensitive": False, "progress_sensitive": False}
        if instructions == PARSE_INTENT:
            self.profile_reads.append(data["confirmed_preferences"])
            return {"shortlist": [{"game": 1, "topic": "exploration"}]}
        if instructions != EXTRACT_EVIDENCE and isinstance(self.fixture, ModelFixture):
            return {}
        return await self.fixture.json(instructions, data, **kw)


class LocalSearch(GuideSearchFixture):
    async def search(self, query):
        if "105600" in query:
            return [
                {
                    "url": "https://store.steampowered.com/app/105600/",
                    "title": "Terraria",
                    "content": "Explore the world of Terraria and collect materials.",
                }
            ]
        return await super().search(query)


class RecordedAnswer:
    available = True

    def __init__(self, observations):
        self.observations = observations

    async def run(self, context, request):
        patch = {"profile_observations": self.observations} if self.observations else {}
        result = AgentResult(kind="answer", content="隔离回放。", state_patch=patch)
        yield AgentEvent(type="result", data=result.model_dump(mode="json"))


def submit(client, entry, card):
    body = {"kind": card["kind"]}
    if card["kind"] == "guide":
        body["game_ref"] = entry["game_ref"]
    chat = write(client, "POST", "/chat-sessions", body).raise_for_status().json()
    task = (
        write(
            client,
            "POST",
            f"/chat-sessions/{chat['id']}/turns",
            {
                "client_request_id": str(uuid4()),
                "action": card["action"],
                "message": card["message"],
                **card["settings"],
            },
        )
        .raise_for_status()
        .json()
    )
    response = wait_for(
        lambda: client.get("/api/v1/requests/" + task["request_id"]),
        lambda r: r["status"] not in {"queued", "running"},
    )
    assert response["status"] in {"succeeded", "awaiting_input"}, response
    return response


def snapshot(client, entry):
    result = {}
    for scope, target in [("global", None), ("game", entry)]:
        data = context(client, target)
        result[scope] = {
            "revision": data["revision"],
            "items": [{k: item[k] for k in ("category", "value", "revision")} for item in data["items"]],
        }
    result["changes"] = len(client.get("/api/v1/personal-info/changes").raise_for_status().json()["items"])
    return result


def pending(client, entry):
    proposals = client.get("/api/v1/personal-info/proposals").raise_for_status().json()["items"]
    for p in proposals:
        assert p["library_entry_id"] == (entry["id"] if p["target"] == "game" else None)
    return [p for p in proposals if p["status"] == "pending_review"]


def describe(p):
    return {
        "scope": p["target"],
        "app_id": 105600 if p["library_entry_id"] else None,
        "revision": p["base_revision"],
        "quotes": [e["excerpt"] for e in p["evidence_refs"]],
        "operations": [{k: op[k] for k in ("op", "category", "before", "after")} for op in p["operations"]],
    }


def review(client, p, decision):
    return (
        write(
            client,
            "POST",
            f"/personal-info/proposals/{p['proposal_id']}/review",
            {
                "proposal_revision": p["proposal_revision"],
                "decision": decision,
            },
        )
        .raise_for_status()
        .json()
    )


runs = [(mode, card) for mode in ("B", "W") for card in CASES] + [("reject", CASES[21])]
if phase:
    runs = [(mode, card) for mode in ("fresh", "frozen") for card in CASES] + [("reject", CASES[21])]
    archive = DESIGN / "实验四五-20261218/04-模型.jsonl"
    frozen = {r["id"][-3:]: r for r in map(json.loads, archive.read_text(encoding="utf8").splitlines())}


@pytest.mark.parametrize("mode,card", runs, ids=[m + c["id"] for m, c in runs])
def test_profile(app, client, register, mode, card, monkeypatch):
    key, kind = card["id"], card["kind"]
    enable_ai(client)
    set_policy(client)
    entry = (
        write(
            client, "POST", "/library", {"display_name": "Terraria", "steam_app_id": 105600, "tags": "探索"}
        )
        .raise_for_status()
        .json()
    )
    with app.state.db.session() as db:
        db.add(
            LibraryAnalysis(
                user_id=register["id"],
                status="ready",
                dirty=False,
                updated_at=now(),
                result={"total": 1, "preferences": [], "games": []},
            )
        )
        db.commit()
    if key == "P03":
        add(client, value="通常每次玩20分钟", category="单次游玩时长")
    if key in {"P21", "P22", "P24"}:
        add(client, value="喜欢 卡牌", category="玩法偏好")
    if key == "P24":
        add(client, value="喜欢 种田", category="玩法偏好")
    providers = app.state.providers
    default = getattr(providers, kind)
    default.model, default.search = LocalModel(kind), LocalSearch()
    if kind == "recommendation":
        default.presentation_model = default.model
    if phase:
        class Extraction:
            available = True
            calls = 0

            async def json(self, prompt, data, **kwargs):
                assert prompt == EXTRACT_PROFILE
                assert data == {"kind": kind, "latest_user_message": card["message"]}
                self.calls += 1
                return json.loads((frozen if mode == "frozen" else models)[key]["response"])

        app.state.profile_model = Extraction()
    elif mode != "W":
        setattr(providers, kind, RecordedAnswer(models[key]["observations"]))
    trace = {
        "id": key,
        "mode": mode,
        "provider": type(getattr(providers, kind)).__name__,
        "initial": snapshot(client, entry),
    }
    original = tasks.reviewed_claims

    def observe(message, actual_kind, obs):
        claims = original(message, actual_kind, obs)
        if message == card["message"]:
            trace.update(received=obs, claims=[asdict(c) for c in claims])
        return claims

    monkeypatch.setattr(tasks, "reviewed_claims", observe)
    response = submit(client, entry, card)
    if phase:
        assert app.state.profile_model.calls == 1
        trace["extractions"] = app.state.profile_model.calls
        app.state.profile_model.available = False
    proposals = pending(client, entry)
    trace.update(
        status=response["status"],
        kind=response["result"]["kind"],
        prompts=list(default.model.prompts),
        proposals=[describe(p) for p in proposals],
        notices=[(n["target"], n["status"], n["categories"]) for n in response["result"]["personal_updates"]],
        before_review=snapshot(client, entry),
    )
    assert "received" in trace
    if mode == "W":
        assert trace["received"] is None and trace["prompts"]
    if key in ("P03", "P22") and proposals:
        (p,) = proposals
        decision = "reject" if mode == "reject" else "accept"
        result = review(client, p, decision)
        trace.update(decision=decision, outcome=result["status"], after=snapshot(client, entry))
    if key in ("P03", "P21", "P22"):
        setattr(providers, kind, default)
        submit(client, entry, {**card, "message": "请推荐一款游戏。"})
        trace["fresh_session"] = default.model.profile_reads[-1]
        trace["after_read"] = snapshot(client, entry)
        if key == "P03" and proposals:
            repeated = review(client, p, decision)
            trace.update(
                repeated=repeated["status"],
                same_change=repeated["change_id"] == result["change_id"],
                after_repeat=snapshot(client, entry),
            )
            write(
                client,
                "POST",
                f"/personal-info/changes/{result['change_id']}/undo",
                {
                    "operation_id": str(uuid4()),
                    "expected_revision": trace["after_read"]["global"]["revision"],
                    "scope": "global",
                },
            ).raise_for_status()
            trace["undo"] = snapshot(client, entry)
            submit(client, entry, {**card, "message": "请推荐一款游戏。"})
            trace["fresh_after_undo"] = default.model.profile_reads[-1]
    save(f"{mode}-{key}.json", trace)


def test_product_probe(app, client, register):
    """Confirmed inputs supplied directly, no additional extraction samples."""
    from tests.test_personal_records import edit_body

    enable_ai(client)
    set_policy(client)
    entry = write(client, "POST", "/library", {"display_name": "Terraria", "steam_app_id": 105600}).json()
    with app.state.db.session() as db:
        db.add(
            LibraryAnalysis(
                user_id=register["id"],
                status="ready",
                dirty=False,
                updated_at=now(),
                result={"total": 1, "preferences": [], "games": []},
            )
        )
        db.commit()
    add(client, entry, {"chapter": "开局", "milestone": "击败史莱姆王"}, "当前进度")
    add(client, entry, {"difficulty": "专家"}, "游玩环境")
    log = {"before": snapshot(client, entry)}
    for step, category, value, quote in [
        ("M08", "当前进度", {"milestone": "击败克苏鲁之眼"}, "我已成功击败克苏鲁之眼"),
        ("M12", "游玩环境", {"mode": "单人"}, "我在玩单人模式"),
    ]:
        app.state.providers.guide = RecordedAnswer([{"category": category, "value": value, "quote": quote}])
        submit(client, entry, {**CASES[6], "message": quote})
        (p,) = pending(client, entry)
        result = review(client, p, "accept")
        log[step] = {"proposal": describe(p), "status": result["status"], "state": snapshot(client, entry)}
    for target, notes, extra, step in [
        (
            None,
            [
                ("暂停", "要能随时暂停"),
                ("文字", "需要大字号"),
                ("输入设备", "只用手柄"),
                ("网络", "优先离线"),
                ("音频", "需静音可玩"),
            ],
            ("设备空间", "可用空间不足 15 GB"),
            "M19",
        ),
        (
            entry,
            [("存档", "家用电脑"), ("建筑", "保留出生点"), ("联机约定", "不动队友仓库")],
            ("物资分配", "保留最后一组木材"),
            "M20",
        ),
    ]:
        for title, detail in notes:
            add(client, target, {"title": title, "detail": detail}, "自由条目")
        if not target:
            data = context(client)
            item = next(i for i in data["items"] if i["value"]["title"] == "文字")
            write(
                client,
                "PATCH",
                f"/personal-info/items/{item['item_id']}",
                edit_body(
                    None,
                    item["revision"],
                    {"title": "文字", "detail": "要大字号且高对比"},
                    "自由条目",
                ),
            ).raise_for_status()
            log["M18"] = snapshot(client, entry)
        before = snapshot(client, entry)
        response = write(
            client,
            "POST",
            "/personal-info/items",
            edit_body(
                target,
                context(client, target)["revision"],
                {"title": extra[0], "detail": extra[1]},
                "自由条目",
            ),
        )
        log[step] = {
            "http": response.status_code,
            "limit": "FREE_NOTE_LIMIT" in response.text,
            "unchanged": before == snapshot(client, entry),
        }
    log["final"] = snapshot(client, entry)
    # Observe what the default workflow actually requests from the store, independent of the simulation.
    reads = []
    original = tasks.OwnedTools.query_personal_context

    async def observed(tools, scope, entry_id=None, categories=None):
        result = await original(tools, scope, entry_id, categories)
        reads.append(
            {"scope": scope, "requested": categories, "returned": [i.category for i in result.items]}
        )
        return result

    from unittest.mock import patch

    from app.integrations.guide import GuideAgent

    app.state.providers.guide = GuideAgent(app.state.settings)
    with patch.object(tasks.OwnedTools, "query_personal_context", observed):
        for card, message in [(CASES[0], "现在对文字有什么要求？"), (CASES[6], "这款游戏最近完成了什么？")]:
            agent = getattr(app.state.providers, card["kind"])
            agent.model, agent.search = LocalModel(card["kind"]), LocalSearch()
            agent.presentation_model = agent.model
            reads.clear()
            submit(client, entry, {**card, "message": message})
            log[card["kind"]] = list(reads)
    save("05-产品抽查.json", log)


def test_goal_probe(app, client, register):
    """Exercise the intent gate independently of the unchanged failing legacy test."""
    from tests.test_guide import finish_turn, start_guide

    enable_ai(client)
    agent, entry, _ = start_guide(app, client, "Terraria", 105600)
    add(client, entry, "准备双子魔眼", "当前目标")
    add(client, entry, "已击败毁灭者", "当前进度")
    fixture = agent.model.json
    log = []
    for use in (False, True):

        async def gated(instructions, data, use=use, **kwargs):
            result = await fixture(instructions, data, **kwargs)
            if instructions == UNDERSTAND:
                result["use_saved_goal"] = use
            return result

        agent.model.json = gated
        chat = (
            write(client, "POST", "/chat-sessions", {"kind": "guide", "game_ref": entry["game_ref"]})
            .raise_for_status()
            .json()
        )
        _, response = finish_turn(client, chat, game_version="1.4.4", use_personal_record=True)
        assert response["status"] == "succeeded"
        log.append(
            {
                "use_saved_goal": use,
                "stored": snapshot(client, entry)["game"],
                "current_goal": agent.model.inputs[-1][1]["current_goal"],
            }
        )
    save("04-攻略目标抽查.json", log)
