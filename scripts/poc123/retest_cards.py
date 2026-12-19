"""One extra, explicitly selected pass after the card-copy regression fix."""
import asyncio
import sys

import groups
import meter
import retest
import run

# All C/D/T recommendation failures in either full batch, plus the three
# policy probes. No live search. Keep these out of the 24 engine pairs.
PROFILE_IDS = ("U01C", "U02C", "U02D", "U04D", "U04C")
AGENT_IDS = ("T11", "T18", "T19", "T25", "T33", "T36", "T41")


async def run_cards():
    retest.OUT = meter.DIR / "retest_cards"
    retest.prepare()
    for row in run.table(1):
        key = row["题号"] + row["方案"]
        if key in PROFILE_IDS and not (retest.OUT / f"{key}.json").exists():
            session, text, args = groups.player(row)
            await session.send(key, text, **args)
    for key in AGENT_IDS:
        seq = int(key[1:])
        await run.compare(seq, seq)
    await retest.alternatives()


if __name__ == "__main__" and sys.argv[1:] == ["--cards"]:
    asyncio.run(run_cards())
