"""Experiment 3 F. Only --replay and --web contact providers. Keep all earlier batches immutable."""
import asyncio
import json
import shutil
import sqlite3
import sys
from pathlib import Path

import workflow3 as old
import workflow3_review
from workflow3 import meter, run, sha

OUT = meter.DIR / "workflow4-20261218"
E = run.docs / "三架构对照-20261218"


def inputs():
    assert sha(E / "原始记录.jsonl") == workflow3_review.digest
    rows = {x["id"]: x for x in map(json.loads, (E / "原始记录.jsonl").read_text("utf8").splitlines())}
    for label, row in old.cases():
        assert all(rows[label][k] == row[k] for k in ("message", "case", "action", "settings", "profile", "budget"))
        yield label.replace("E3", "F3"), row


def prepare():
    prior = json.loads((E / "源码指纹.json").read_text("utf8"))
    files = ("cards.py", "run.py", "live.py", "meter.py", "workflow3.py")
    assert all(sha(Path(__file__).with_name(k)) == prior[k] for k in files)
    assert sha(old.SNAPSHOT) == prior["snapshot"]
    assert sha(run.docs / "记录表/03-编排对照.csv") == prior["protocol"]
    old.OUT = OUT
    old.prepare()
    code = json.loads((OUT / "code.sha256").read_text("utf8"))
    assert all(code[k] == prior[k] for k in prior.keys() & code.keys() if k not in {
        "guide.py", "agent_grounding.py", "recommendation.py", "recommendation_presentation.py",
        "backend/app/integrations/recommendation_clients.py",
    })
    lock = OUT / "batch.sha256"
    with sqlite3.connect(meter.DB) as con:
        prior_total = con.execute("SELECT sum(ceiling) FROM calls WHERE label NOT LIKE 'F3%'").fetchone()[0]
    manifest = dict(code, workflow4=sha(Path(__file__)), previous_E=workflow3_review.digest,
                    previous_meter_reserve=round(prior_total, 8), protocol=prior["protocol"])
    if not lock.exists():
        with lock.open("x", encoding="utf8") as f:
            json.dump(manifest, f, indent=2)
    assert manifest == json.loads(lock.read_text("utf8"))


async def replay(batch):
    for label, x in batch:
        if (OUT / (label + ".json")).exists():
            continue
        q = x["case"]
        ref = (620 if q == "G13" else 105600) if q.startswith("G") else None
        session = run.Session("W", q, ref, x["profile"])
        session.engine = "F"
        row = await session.send(label, x["message"], x["action"], **x["settings"])
        if not any(c.get("http") == 200 for c in row["calls"]):
            raise SystemExit("No successful call. Check transport and ledger before resuming.")


def web():
    import live
    live.DIR = OUT
    if not (OUT / "dist").exists():
        shutil.copytree(meter.DIR / "dist", OUT / "dist")
    active = {}
    with live.postgres() as url, live.server(url, active, engine="workflow") as base, live.sync_playwright() as pw:
        live.live(base, active, pw, prefix="F3")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    batch = list(inputs())
    if sys.argv[1:] == ["--replay"]:
        prepare()
        asyncio.run(replay(batch))
    elif sys.argv[1:] == ["--web"]:
        prepare()
        web()
    else:
        print("Verified", len(batch), "matched inputs, no paid requests.")
