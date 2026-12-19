"""Repeat the original protocol against the two fixes without overwriting the first run."""
import asyncio
import hashlib
import json
import shutil
import sys

import groups
import meter
import run

OUT = meter.DIR / "retest"
PAIRS = [
    "我最多只能玩20分钟，想找一款探索战斗游戏。",
    "我最多只能玩20分钟，想找一款探索战斗游戏。没法确认就不要给其他推荐。",
    "我最多只能玩20分钟，想找一款探索战斗游戏。不满足也可以给备选，请说明差距。",
]


def fingerprint():
    root = meter.ROOT / "backend/app/integrations"
    return {p: hashlib.sha256((root / p).read_bytes()).hexdigest()
            for p in ("tool_agent.py", "agent_grounding.py", "agent_policy.py",
                      "guide.py", "recommendation.py", "recommendation_presentation.py")}


def prepare():
    OUT.mkdir(exist_ok=True)
    lock = OUT / "code.sha256"
    digest = json.dumps(fingerprint(), indent=2)
    if not lock.exists():
        with lock.open("x") as file:
            file.write(digest)
    if lock.read_text() != digest:
        raise SystemExit("Source changed. Keep these results separate.")
    run.DIR = groups.DIR = OUT
    meter.initialize()


async def alternatives():
    for i, text in enumerate(PAIRS, 1):
        label = f"X{i:02d}"
        if not (OUT / f"{label}.json").exists():
            await run.Session("T", "R05").send(label, text)


async def repeat(mode):
    if mode == "--paired":
        await run.compare(1, 48)
        await alternatives()
    elif mode == "--guides":
        await groups.guides()
    elif mode == "--profiles":
        await groups.cost()
    elif mode == "--follow":
        import supplements
        from retest_replies import replies
        supplements.replies = replies
        await groups.cost(True)


def browser():
    sys.path.append(str(meter.DIR / "browser"))
    import live
    live.DIR = OUT
    if not (OUT / "dist").exists():
        shutil.copytree(meter.DIR / "dist", OUT / "dist")
    active = {}
    with live.postgres() as url, live.server(url, active) as base, live.sync_playwright() as pw:
        live.live(base, active, pw)


if __name__ == "__main__":
    if len(sys.argv) != 2 or sys.argv[1] not in {"--paired", "--guides", "--profiles", "--follow", "--live"}:
        raise SystemExit("No calls. Select --paired, --guides, --profiles, --follow or --live.")
    prepare()
    if sys.argv[1] == "--live":
        browser()
    else:
        asyncio.run(repeat(sys.argv[1]))
