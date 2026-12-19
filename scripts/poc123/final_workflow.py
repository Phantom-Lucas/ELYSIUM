"""Final workflow run. Reuse the original 24 cases, web paths and shared spend cap."""
import asyncio
import shutil
import sys

import workflow3 as original
from workflow3 import meter, run

OUT = meter.DIR / "final-20261218"


async def replay(cases):
    for label, x in cases:
        label = label.replace("E3", "V5-")
        if (OUT / f"{label}.json").exists():
            continue
        q = x["case"]
        ref = (620 if q == "G13" else 105600) if q.startswith("G") else None
        session = run.Session("W", q, ref, x["profile"])
        session.engine = "V5"
        row = await session.send(label, x["message"], x["action"], **x["settings"])
        if not any(c.get("http") == 200 for c in row["calls"]):
            raise SystemExit("Check transport and ledger before resuming.")


def web():
    import live

    live.DIR = OUT
    if not (OUT / "dist").exists():
        shutil.copytree(meter.DIR / "dist", OUT / "dist")
    active = {}
    with live.postgres() as url, live.server(url, active, engine="workflow") as base, live.sync_playwright() as pw:
        live.live(base, active, pw, prefix="V5-")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    batch = list(original.cases())
    if sys.argv[1:] in (["--replay"], ["--web"]):
        original.OUT = OUT
        original.prepare()
        if sys.argv[1:] == ["--replay"]:
            asyncio.run(replay(batch))
        else:
            web()
    else:
        print("Verified", len(batch), "cases. No paid requests.")
