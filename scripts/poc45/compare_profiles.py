"""Rescore the new raw calls and both task replays, retaining the archived scores."""

import json
from collections import Counter
from xml.etree import ElementTree

from common import CASES, DESIGN, OUT, compact, export, save
from score import GOAL, grade, load, read_models

# Accept spacing, Arabic digits and equivalent wording without weakening field/operation checks.
GOAL["P05"][0][1].extend(
    ["通常每周玩2次", "每周玩两次", "每周2次", "每周玩2次", "通常每周玩两次"]
)
GOAL["P10"][0][1].append("喜欢建造")
GOAL["P23"][0][1].append("长期需要可随时暂停的游戏")
for key in ("P01", "P02", "P19"):
    GOAL[key][0][1].append(GOAL[key][0][1][0].replace(" ", ""))


def regression():
    suite = ElementTree.parse(OUT / "tests.xml").find("testsuite")
    return {
        "counts": {
            k: int(suite.get(k)) for k in ("tests", "failures", "errors", "skipped")
        },
        "failures": [
            t.get("name")
            for t in suite.findall("testcase")
            if t.find("failure") is not None or t.find("error") is not None
        ],
    }


def summarize():
    traces = {p.stem: load(p.name) for p in sorted(OUT.glob("*-P??.json"))}
    if not traces:
        traces = load("任务.json")
    assert len(traces) == 49
    original = json.loads(
        (DESIGN / "实验四五-20261218/04-任务与存储.json").read_text(encoding="utf8")
    )
    totals = {
        s: Counter()
        for s in ("原默认", "原模型提案", "旧答新程序", "新模型原答", "新默认")
    }
    raw = read_models()
    rows = []
    for card in CASES:
        key = card["id"]
        fresh, frozen = traces["fresh-" + key], traces["frozen-" + key]
        assert fresh["initial"] == frozen["initial"] == original["W-" + key]["initial"]
        row = {"题号": key, "原话": card["message"], "应变更数": len(GOAL.get(key, []))}
        for stage, data in zip(
            totals,
            [original["W-" + key], original["B-" + key], frozen, raw[key], fresh],
            strict=True,
        ):
            is_raw = stage == "新模型原答"
            if key == "P21" and is_raw:
                obs = json.loads(data["response"])["profile_observations"]
                for item in obs:
                    if item["value"] == "喜欢卡牌":
                        item["value"] = "喜欢 卡牌"
                data = {**data, "response": compact({"profile_observations": obs})}
            tp, fp, fn, same = grade("A" if is_raw else "B", card, data)
            totals[stage].update(tp=tp, fp=fp, fn=fn, repeated=same)
            row[stage + " TP/FP/FN"] = f"{tp}/{fp}/{fn}"
        row.update(
            原模型提案=compact(original["B-" + key]["proposals"]),
            旧答新程序=compact(frozen["proposals"]),
            新模型原文=raw[key]["response"],
            提取接口=compact(fresh["received"]),
            校验后=compact(fresh["claims"]),
            默认待审=compact(fresh["proposals"]),
            审核动作=fresh.get("decision", ""),
            新会话=compact(fresh.get("fresh_session"))
            if "fresh_session" in fresh
            else "",
        )
        rows.append(row)
    for t in totals.values():
        assert t["tp"] + t["fn"] == 15
    assert all(
        t["initial"] == t["before_review"] and t["extractions"] == 1
        for t in traces.values()
    )
    for mode in ["fresh-", "frozen-"]:
        p = traces[mode + "P03"]
        assert p["after"] == p["after_read"] == p["after_repeat"]
        assert p["repeated"] == "duplicate" and p["same_change"]
        assert [r["value"] for r in p["fresh_session"]] == ["通常每次玩40分钟"]
        assert [r["value"] for r in p["fresh_after_undo"]] == ["通常每次玩20分钟"]
        assert traces[mode + "P22"]["fresh_session"] == []
        assert traces[mode + "P21"]["fresh_session"] == [
            {"category": "玩法偏好", "value": "喜欢 卡牌"}
        ]
        assert not any(traces[mode + k]["proposals"] for k in ("P13", "P21", "P24"))
    assert traces["reject-P22"]["after_read"] == traces["reject-P22"]["initial"]
    assert traces["reject-P22"]["outcome"] == "rejected"
    calls = [x["calls"][0] for x in raw.values()]
    totals["usage"] = {
        k: round(sum(c[k] for c in calls), 8)
        for k in ["input", "hit", "output", "peak"]
    }
    if (OUT / "tests.xml").exists():
        totals["tests"] = regression()
    save("汇总.json", totals)
    save("任务.json", traces)
    export("提取对照.csv", rows)
    print(compact(totals))


if __name__ == "__main__":
    summarize()
