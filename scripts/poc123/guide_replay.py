"""Experiment 2. Use from the repo root. Only --run makes metered model calls."""

import asyncio
import copy
import csv
import hashlib
import json
import platform
import sqlite3
import sys
from importlib.metadata import version
from pathlib import Path

ROOT = Path.cwd()
sys.path[:0] = [str(ROOT / p) for p in ("backend", "scripts", "scripts/poc123")]
import cards
import cases
import meter
import run
from app.integrations import guide

RAW = meter.DIR / "guide-20261218"
NOVEL = run.docs / "实验二复验-20261218/新问法预标.csv"
IN = run.docs / "对话交接/02-攻略回放输入.jsonl"
SNAP = run.docs / "实测-20261217/检索快照.json"
HIST = run.docs / "复测-20261217/原始记录.jsonl"
DATA = json.loads(SNAP.read_text("utf8"))
rows = list(map(json.loads, IN.read_text("utf8").splitlines()))


def sha(f):
    return hashlib.sha256(f.read_bytes()).hexdigest()


def validate():
    assert __debug__ and meter.cap == 30 and meter.DB.is_file()
    with sqlite3.connect(meter.DB.as_uri() + "?mode=ro", uri=True) as db:
        assert (
            db.execute("select count(*) from info where k='before'").fetchone()[0] == 1
        )
        used = db.execute("select sum(ceiling) from calls").fetchone()[0]
        print("Shared occupancy CNY", round(used, 8), "of", meter.cap, flush=True)
        assert used < meter.cap
    old = {x["id"]: x for x in map(json.loads, HIST.read_text("utf8").splitlines())}
    assert DATA["version"] == cards.V and DATA["database"] == cards.CARDS
    assert len(rows) == 32 and len({x["session"] for x in rows}) == 25
    for n, x in enumerate(rows, 1):
        i = min(n, 30)
        case = f"G{i:02}"
        assert x["id"] == case + {31: "b", 32: "c"}.get(n, "") and x["case"] == case
        assert all(
            old[x["id"]][k] == x[k]
            for k in ("message", "action", "case", "settings", "profile")
        )
        assert x["message"] == (cases.inputs[i - 1] if n <= 30 else cases.MORE)
        assert x["session"] == {
            2: "G01",
            10: "G09",
            11: "G09",
            14: "G13",
            15: "G13",
        }.get(i, case)
        assert x["settings"] == (cases.settings(i) if x["id"] == x["session"] else {})
        assert x["app_id"] == (620 if cases.portal(i) else 105600)
        assert cards.pool(case) == DATA["special"].get(
            case, list(DATA["database"].values())
        )
    assert DATA["database"] == cards.CARDS
    s = run.Settings()
    assert s.agent_engine == "workflow" and s.recommendation_model == "deepseek-flash"
    assert s.recommendation_model_base_url.rstrip("/") == "https://api.deepseek.com"
    print(
        "OK",
        s.recommendation_model,
        "GuideAgent",
        len(rows),
        "operations, 25 sessions",
        flush=True,
    )
    files = [
        *sorted((ROOT / "backend/app").rglob("*.py")),
        IN,
        SNAP,
        HIST,
        NOVEL,
        ROOT / "frontend/src/reference/guide-ui.ts",
        *(
            ROOT / "scripts" / f
            for f in [
                "evaluate_game_assistant.py",
                "compare_agents.py",
                "poc123/run.py",
                "poc123/meter.py",
                "poc123/cards.py",
                "poc123/cases.py",
            ]
        ),
    ]
    return {
        "files": {p.relative_to(ROOT).as_posix(): sha(p) for p in files},
        "replay_sha256": sha(Path(__file__)),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "arch": platform.machine(),
        "packages": {
            k: version(k)
            for k in ["langgraph", "pydantic", "httpx", "httpx2", "langchain"]
        },
        "model": s.recommendation_model,
        "thinking": "disabled",
        "budget_seconds": 30,
    }


def observe(session):
    call = session.agent.model.json

    async def record(instructions, data, **kwargs):
        stage = {
            guide.UNDERSTAND: "interpret",
            guide.DRAFT: "draft",
            guide.VERIFY: "verify",
        }.get(instructions, "other")
        obj = {"stage": stage, "input": copy.deepcopy(data)}
        meter.trace.get().setdefault("stages", []).append(obj)
        try:
            result = await call(instructions, data, **kwargs)
            obj["output"] = copy.deepcopy(result)
            return result
        except Exception as exc:
            obj["error"] = type(exc).__name__
            raise

    session.agent.model.json = record


def start():
    meter.initialize()

    async def only_model(client, request, **kwargs):
        if (
            request.url.host != "api.deepseek.com"
            or request.method != "POST"
            or request.url.path != "/chat/completions"
        ):
            raise SystemExit("Out-of-scope HTTP request")
        return await meter.watch(client, request, **kwargs)

    meter.httpx.AsyncClient.send = meter.httpx2.AsyncClient.send = only_model
    run.DIR = RAW


def session_for(x):
    session = run.Session("W", x["case"], x["app_id"], x["profile"])
    assert (
        type(session.agent) is guide.GuideAgent
        and type(session.agent.search) is run.Replay
    )
    assert session.agent.search.passages == cards.pool(x["case"])
    session.state.update(x["settings"])
    observe(session)
    return session


def novel():
    with NOVEL.open(encoding="utf-8-sig", newline="") as f:
        for item in csv.DictReader(f):
            case = item["资料池"]
            base = next(x for x in rows if x["id"] == case)
            assert cards.pool(case) == DATA["special"].get(
                case, list(DATA["database"].values())
            )
            yield {
                "id": item["编号"],
                "session": item["会话"],
                "case": case,
                "message": item["发送内容"],
                "action": item["操作"],
                "app_id": base["app_id"],
                "profile": base["profile"],
                "settings": base["settings"] if item["编号"] == item["会话"] else {},
            }


async def run_batch(code, tag):
    RAW.mkdir(parents=True, exist_ok=True)
    with (RAW / f"{tag}-code.json").open("x", encoding="utf8") as f:
        json.dump(code, f, ensure_ascii=False, indent=2)
    start()
    for part, group in [("main", rows), ("novel", list(novel()))]:
        for x in group:
            if x["id"] == x["session"]:
                session = session_for(x)
            session.case = x["case"]
            assert session.agent.search.passages == cards.pool(x["case"])
            d = await session.send(
                tag + "-" + x["id"], x["message"], x["action"], **x["settings"]
            )
            assert len(d.get("stages", [])) == len(d["calls"]) and all(
                c["kind"] == "llm" for c in d["calls"]
            )
            if any(c.get("http") in (401, 402, 403, 429) for c in d["calls"]):
                raise SystemExit("Check service and ledger")
        print(part, "done", flush=True)
    end = validate()
    for name, value in code["files"].items():
        if end["files"].get(name) != value:
            print("Changed during run:", name)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    code = validate()
    assert len(list(novel())) == 10
    print("Verified 10 additional actions.", flush=True)
    if len(sys.argv) == 3 and sys.argv[1] == "--run":
        label = sys.argv[2]
        if not label.isalnum() or len(label) < 2:
            raise SystemExit("Use a new alphanumeric batch label")
        asyncio.run(run_batch(code, label))
