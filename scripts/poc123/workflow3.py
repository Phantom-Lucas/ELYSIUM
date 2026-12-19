"""Experiment 3, batch E. The previous complete pair stays frozen. Paid calls require explicit flags."""
import asyncio
import hashlib
import json
import shutil
import sqlite3
import sys

import meter
import run
from cards import CARDS, V, pool
from retest import fingerprint
from retest_review import digest

BASE = run.docs / "复测-20261217"
OUT = meter.DIR / "workflow3-20261218"
SNAPSHOT = run.docs / "实测-20261217/检索快照.json"


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def cases():
    assert sha(BASE / "原始记录.jsonl") == digest
    old = {x["id"]: x for x in map(json.loads, (BASE / "原始记录.jsonl").read_text("utf8").splitlines())}
    snapshot = json.loads(SNAPSHOT.read_text("utf8"))
    assert snapshot["database"] == CARDS and snapshot["version"] == V
    rows = run.table(3)
    assert len(rows) == 52
    for idx in range(24):
        a, b = rows[idx*2:idx*2+2]
        assert a["题号"] == b["题号"] and {a["引擎"], b["引擎"]} == {"W", "T"}
        q = a["题号"]
        assert pool(q) == snapshot["special"].get(q, list(snapshot["database"].values()))
        pair = [old[r["引擎"] + f"{i:02d}"] for i, r in enumerate((a, b), idx*2+1)]
        x = next(row for row in pair if row["engine"] == "W")
        assert x["case"] == q and x["budget"] == 30 and x["message"] == run.guides.get(q, a["任务"])
        assert all(row[k] == x[k] for row in pair for k in ("message", "case", "profile", "settings", "action"))
        yield f"E3{idx+1:02d}", x


def prepare():
    source = meter.ROOT / "scripts/poc123"
    code = fingerprint() | {p: sha(source / p) for p in ("cards.py", "run.py", "live.py", "meter.py", "workflow3.py")}
    code.update({name: sha(meter.ROOT / name) for name in (
        "backend/app/integrations/recommendation_clients.py", "backend/app/tasks.py",
        "scripts/evaluate_game_assistant.py", "scripts/compare_agents.py")})
    code["snapshot"] = sha(SNAPSHOT)
    code["previous"] = digest
    OUT.mkdir(exist_ok=True)
    lock = OUT / "code.sha256"
    if not lock.exists():
        with lock.open("x", encoding="utf8") as f:
            json.dump(code, f, indent=2)
    assert json.loads(lock.read_text("utf8")) == code
    with sqlite3.connect(meter.DB) as db:
        assert db.execute("select count(*) from info where k='before'").fetchone()[0]
        assert db.execute("select sum(ceiling) from calls").fetchone()[0] < meter.cap
    assert run.Settings().recommendation_model == "deepseek-flash"
    assert run.Settings().recommendation_model_base_url.rstrip("/") == "https://api.deepseek.com"
    meter.initialize()
    run.DIR = OUT


async def replay(batch):
    for label, x in batch:
        if (OUT / (label + ".json")).exists():
            continue
        q = x["case"]
        ref = (620 if q == "G13" else 105600) if q.startswith("G") else None
        session = run.Session("W", q, ref, x["profile"])
        session.engine = "N"
        row = await session.send(label, x["message"], x["action"], **x["settings"])
        if not row["calls"] or not any(c.get("http") == 200 for c in row["calls"]):
            raise SystemExit("Check transport, credentials or engine before resuming.")


def browser():
    import live
    live.DIR = OUT
    if not (OUT / "dist").exists():
        shutil.copytree(meter.DIR / "dist", OUT / "dist")
    active = {}
    with live.postgres() as url, live.server(url, active, engine="workflow") as base, live.sync_playwright() as pw:
        live.live(base, active, pw, prefix="E3")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    batch = list(cases())
    if sys.argv[1:] == ["--replay"]:
        prepare()
        asyncio.run(replay(batch))
    elif sys.argv[1:] == ["--web"]:
        prepare()
        browser()
    else:
        print("Verified", len(batch), "inputs. No calls. Select --replay or --web for paid generation.")
