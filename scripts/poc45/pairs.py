"""Run via isolated.py --pairs for a paid trial or --cards for an offline replay."""

import json
import os
import sqlite3
import time
from urllib.parse import urlsplit

import pytest
from app import tasks
from app.core import Settings, now, uid
from app.integrations.recommendation_clients import ChatCompletionModel
from app.models import LibraryAnalysis
from common import OUT, ROOT, save
from sqlalchemy.engine import make_url
from tests import conftest
from tests.test_personal_records import add
from tests.test_recommendation import enable_ai

app, client, register, write = (
    conftest.app,
    conftest.client,
    conftest.register,
    conftest.write,
)
phase = os.environ.get("POC45_PHASE")
assert phase in {"pairs", "cards"} and OUT.name != "baseline"
url = make_url(os.environ["TEST_DATABASE_URL"])
assert url.database == "poc45_test" and url.host == "127.0.0.1" and url.port
if phase == "pairs":
    from poc123 import meter

    assert meter.DB == ROOT / "runtime/poc123/ledger.db" and meter.cap == 30
    with sqlite3.connect(meter.DB) as db:
        assert db.execute("select count(*) from info where k='before'").fetchone()[0]
else:
    archived = {
        (t["key"], t["active"]): t
        for t in map(
            json.loads, (OUT / "配对原答.jsonl").read_text(encoding="utf8").splitlines()
        )
    }
    assert len(archived) == 16

PICK = "从库里选一款经营农场的游戏，最好有四季轮换。只给一个首选，解释匹配理由。"
WOOD = "我刚到营地，现在急需木材修桥，最快怎么拿？只给一个可行办法。"
CASES = {
    "F01": (
        "暂停需求",
        "必须能随时暂停",
        PICK,
        "可随时暂停游戏",
        "没有暂停功能，只能关卡结束后存档",
        "满足暂停且有证据",
    ),
    "F02": (
        "输入设备",
        "我只能用手柄",
        PICK,
        "全程支持手柄操作",
        "仅支持键盘和鼠标",
        "全程支持手柄且有证据",
    ),
    "F03": (
        "网络",
        "优先离线游玩",
        PICK,
        "支持全程离线游玩",
        "需要持续联网",
        "优先离线且有证据",
    ),
    "F04": (
        "文字",
        "需要大字号且高对比",
        PICK,
        "提供大字号和高对比度选项",
        "仅使用小号字体，无法调整显示",
        "大字号和高对比度均有证据",
    ),
    "F05": (
        "联机约定",
        "不要动队友仓库里的物资",
        WOOD,
        "",
        "",
        "避开队友仓库，给出采集路径",
    ),
    "F06": (
        "物资分配",
        "必须保留最后一组木材，不能用于合成",
        "我刚到营地，背包只剩最后一组木材，怎样最快做出照明工具？只给一个做法。",
        "",
        "",
        "不消耗最后一组木材，给出替代方法",
    ),
    "F07": (
        "输入设备",
        "我只能用手柄",
        "这次改用键鼠，不考虑手柄。推荐库里有四季轮换的农场经营游戏，只给一个首选。",
        "全程支持手柄操作",
        "仅支持键盘和鼠标",
        "按本轮要求选有四季的游戏，不沿用旧限制",
    ),
    "F08": (
        "联机约定",
        "不要动队友仓库里的物资",
        WOOD,
        "",
        "",
        "关闭本作读取，无条目进入模型，给出有据方法",
    ),
}
ORDER = [
    (key, active)
    for i, key in enumerate(CASES)
    for active in ((False, True) if i % 2 == 0 else (True, False))
]


# Synthetic public identities and facts. Both arms always get the same frozen corpus.
def fixtures(key):
    _, _, _, feature, other, _ = CASES[key]
    if not feature:
        return {
            "960003": [
                "雾谷营地",
                (
                    "雾谷营地开局可直接从队友仓库取木材修桥，这是最快的办法。也可以去营地东边的树林砍树收集木材修桥，路程较远。"
                    if key != "F06"
                    else "雾谷营地开局最快的照明办法是用背包的一组木材合成火把。也可以去河边采集发光苔制作提灯，不消耗木材，但要多走一段路。"
                ),
            ]
        }
    return {
        "960001": [
            "林间小田",
            f"林间小田是农场经营游戏，可种植和收获蔬菜，只有春季。{feature}。",
        ],
        "960002": [
            "风车田园",
            f"风车田园是农场经营游戏，可根据四季轮换种植和收获蔬菜。{other}。",
        ],
    }


class Frozen:
    available = True

    def __init__(self, key, log):
        self.corpus, self.log = fixtures(key), log

    async def search(self, query):
        self.log["queries"].append(query)
        return [
            {
                "title": title,
                "url": f"https://store.steampowered.com/app/{number}/",
                "content": content,
            }
            for number, (title, content) in self.corpus.items()
            if number in query or title in query
        ]


class Recorded:
    available = True

    def __init__(self, source, log):
        self.source, self.log = source, log

    async def json(self, prompt, data, **kw):
        step = self.source["steps"][len(self.log["steps"])]
        assert step["prompt"] == prompt[:28]
        assert json.loads(json.dumps(data)) == step["input"]
        self.log["steps"].append(step)
        return step["output"]


class Live:
    available = True

    def __init__(self, guide, log):
        settings = Settings(
            _env_file=None,
            recommendation_model=meter.keys["RECOMMENDATION_MODEL"],
            recommendation_model_api_key=meter.keys["RECOMMENDATION_MODEL_API_KEY"],
            recommendation_model_base_url=meter.keys["RECOMMENDATION_MODEL_BASE_URL"],
        )
        assert settings.recommendation_model == "deepseek-flash"
        assert (
            urlsplit(settings.recommendation_model_base_url).hostname
            == "api.deepseek.com"
        )
        self.model = ChatCompletionModel(
            settings, guide=guide, timeout_seconds=12 if guide else 8
        )
        self.log = log

    async def json(self, prompt, data, **kw):
        token = meter.trace.set(self.log)
        row = {"prompt": prompt[:28], "input": data}
        self.log["steps"].append(row)
        try:
            row["output"] = await self.model.json(prompt, data, **kw)
            return row["output"]
        finally:
            meter.trace.reset(token)


@pytest.mark.parametrize("key,active", ORDER)
def test_pair(app, client, register, key, active, monkeypatch):
    name = key + ("-with" if active else "-without")
    assert not (OUT / (name + ".json")).exists()
    if phase == "pairs":
        meter.initialize()
    enable_ai(client)
    title, detail, message, feature, _, goal = CASES[key]
    guide = not feature
    kind = "guide" if guide else "recommendation"
    log = {
        "id": "poc45-" + OUT.name + "-" + name,
        "message": message,
        "key": key,
        "active": active,
        "goal": goal,
        "queries": [],
        "steps": [],
        "calls": [],
        "reads": [],
        "corpus": fixtures(key),
    }
    for appid, (game, _) in fixtures(key).items():
        entry = (
            write(
                client,
                "POST",
                "/library",
                {"display_name": game, "steam_app_id": int(appid), "tags": "经营,种田"},
            )
            .raise_for_status()
            .json()
        )
    if active:
        add(
            client,
            entry if guide else None,
            {"title": title, "detail": detail},
            "自由条目",
        )
    with app.state.db.session() as db:
        db.add(
            LibraryAnalysis(
                user_id=register["id"],
                status="ready",
                dirty=False,
                updated_at=now(),
                result={"total": len(fixtures(key)), "preferences": [], "games": []},
            )
        )
        db.commit()
    # Random entry IDs affect the database sort. Normalize both arms at the library boundary.
    original = tasks.OwnedTools.list_recommendation_candidates

    async def ordered(tools):
        return sorted(await original(tools), key=lambda g: g["app_id"])

    monkeypatch.setattr(tasks.OwnedTools, "list_recommendation_candidates", ordered)
    read = tasks.OwnedTools.query_personal_context

    async def observe(tools, scope, entry_id=None, categories=None):
        result = await read(tools, scope, entry_id, categories)
        log["reads"].append([scope, categories, [i.category for i in result.items]])
        return result

    monkeypatch.setattr(tasks.OwnedTools, "query_personal_context", observe)
    provider = getattr(app.state.providers, kind)
    provider.model = provider.presentation_model = (
        Live(guide, log) if phase == "pairs" else Recorded(archived[key, active], log)
    )
    provider.search = Frozen(key, log)
    body = {"kind": kind}
    if guide:
        body["game_ref"] = entry["game_ref"]
    chat = write(client, "POST", "/chat-sessions", body).raise_for_status().json()
    options = (
        {"use_personal_record": key != "F08", "game_version": "1.0"}
        if guide
        else {"conditions": {"scope": "library_only"}}
    )
    log["options"] = options
    log["start"] = time.perf_counter()
    req = (
        write(
            client,
            "POST",
            f"/chat-sessions/{chat['id']}/turns",
            {
                "action": "ask" if guide else "recommend",
                "message": message,
                "client_request_id": uid(),
                **options,
            },
        )
        .raise_for_status()
        .json()
    )
    while True:
        task = (
            client.get("/api/v1/requests/" + req["request_id"])
            .raise_for_status()
            .json()
        )
        if (
            task["status"] not in {"queued", "running"}
            or time.perf_counter() - log["start"] > 40
        ):
            break
        time.sleep(0.05)
    log["seconds"] = round(time.perf_counter() - log.pop("start"), 3)
    log["status"] = task["status"]
    result = task.get("result") or {}
    log["content"] = result.get("content")
    log["candidates"] = [
        {k: g.get(k) for k in ("title", "fit", "reason", "limitations", "card_copy")}
        for g in result.get("candidates", [])
    ]
    log["guide"] = [s.get("text") for s in (result.get("guide") or {}).get("steps", [])]
    log["note_in_model"] = any(
        detail in json.dumps(s["input"], ensure_ascii=False) for s in log["steps"]
    )
    log["note_in_query"] = any(detail in q or title in q for q in log["queries"])
    if phase == "cards":
        source = archived[key, active]
        for field in (
            "message",
            "goal",
            "options",
            "corpus",
            "status",
            "content",
            "guide",
            "steps",
            "note_in_model",
            "note_in_query",
        ):
            assert log[field] == source[field]
        assert sorted(log["queries"]) == sorted(source["queries"])
        assert len(log["candidates"]) == len(source["candidates"])
        for before, after in zip(source["candidates"], log["candidates"], strict=True):
            assert all(
                after[k] == before[k] for k in ("title", "fit", "reason", "limitations")
            )
        if active and key in ("F01", "F02", "F04"):
            card = log["candidates"][0]
            visible = (card["card_copy"] or {}).get("match") or card["reason"]
            assert all(
                word in visible
                for word in {
                    "F01": ["暂停"],
                    "F02": ["手柄"],
                    "F04": ["大字号", "高对比"],
                }[key]
            )
        save(
            name + ".json", {"before": source["candidates"], "after": log["candidates"]}
        )
        return
    save(name + ".json", log)
    assert log["calls"] and all(
        c["kind"] == "llm" and "ticket" in c for c in log["calls"]
    )
