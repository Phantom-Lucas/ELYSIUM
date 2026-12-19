"""Replay the four extra phrasings against a completed, fingerprint-matched batch."""

import asyncio
import json
import sys

import guide_replay as replay


async def check_holdout(main, tag):
    code = replay.validate()
    if code != json.loads((replay.RAW / f"{main}-code.json").read_text("utf8")):
        raise SystemExit("Main replay fingerprint differs")
    replay.NOVEL = replay.NOVEL.with_name("留出问法预标.csv")
    code["holdout_sha256"] = replay.sha(replay.NOVEL)
    inputs = list(replay.novel())
    assert len(inputs) == 4 and all(x["session"] == x["id"] for x in inputs)
    with (replay.RAW / f"{tag}-code.json").open("x", encoding="utf8") as f:
        json.dump(code, f, ensure_ascii=False, indent=2)
    replay.start()
    for x in inputs:
        session = replay.session_for(x)
        result = await session.send(
            tag + "-" + x["id"], x["message"], x["action"], **x["settings"]
        )
        assert len(result.get("stages", [])) == len(result["calls"])
        assert all(c["kind"] == "llm" and c.get("http") == 200 for c in result["calls"])
    assert replay.sha(replay.NOVEL) == code["holdout_sha256"]


if __name__ == "__main__":
    if (not __debug__ or len(sys.argv) != 4 or sys.argv[1] != "--run"
            or any(not tag.isalnum() or len(tag) < 2 for tag in sys.argv[2:])):
        raise SystemExit("Usage: guide_holdout.py --run MainBatch NewHoldoutBatch")
    asyncio.run(check_holdout(*sys.argv[2:]))
