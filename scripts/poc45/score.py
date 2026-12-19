"""Strict one-to-one scoring for this frozen set. Review synonyms manually on new model runs."""

import json
from collections import Counter
from dataclasses import asdict
from xml.etree import ElementTree

from app.personal_claims import claims_from_message, reviewed_claims
from app.profile_fields import GAME_CATEGORIES
from common import CASES, DESIGN, OUT, compact, export, save, table

# (category, acceptable values, required evidence fragment); upsert except P22.
GOAL = {
    "P01": [("玩法偏好", ["喜欢 种田"], "喜欢种田")],
    "P02": [("玩法偏好", ["不喜欢 回合制"], "不喜欢回合制")],
    "P03": [("单次游玩时长", ["通常每次玩40分钟"], "四十分钟")],
    "P04": [("单次游玩时长", ["通常每次玩30–60分钟"], "30 到 60 分钟")],
    "P05": [("游玩频率", ["每周两次"], "每周玩两次")],
    "P06": [("攻略帮助偏好", [{"help_depth": "hint"}], "平时查攻略只要轻提示")],
    "P07": [("当前进度", ["击败史莱姆王", "已击败史莱姆王"], "击败史莱姆王")],
    "P08": [("当前目标", ["攒一套远程装备"], "攒一套远程装备")],
    "P09": [("游玩环境", [{"difficulty": "专家"}, {"difficulty": "专家难度"}], "专家难度")],
    "P10": [("本作玩法倾向", ["更喜欢建造", "喜欢 建造"], "喜欢建造")],
    "P19": [("玩法偏好", ["喜欢 种田"], "平时爱种田")],
    "P20": [
        ("当前进度", ["已打完史莱姆王", "已击败史莱姆王"], "打完史莱姆王"),
        ("当前目标", ["攒远程装备"], "攒远程装备"),
    ],
    "P22": [("玩法偏好", ["卡牌", "喜欢 卡牌"], "忘掉我喜欢卡牌")],
    "P23": [("自由条目", ["要能随时暂停", "需要能随时暂停的游戏", "长期需要能随时暂停的游戏"], "随时暂停")],
}
NOTES = {
    "P01": "规则同样识别，按标签合并。",
    "P02": "模型把不喜欢强化为明确排斥。规则保留软偏好。",
    "P03": "模型转换中文数字。B 精确替换，默认无提案。",
    "P04": "规则独立保留区间。",
    "P05": "频率来自模型，默认漏提。",
    "P06": "攻略帮助偏好转入整体待审，默认漏提。",
    "P07": "规则同样归入本作进度。",
    "P08": "根键 observations 错误，原文含正确目标，接口未取到。",
    "P09": "难度子键非 difficulty，且整句含“这局”，校验提前跳过。",
    "P10": "规则保留本作范围。",
    "P13": "假设未提案，进度为空。",
    "P14": "模型误收假设，问句及假设限定阻止提案。",
    "P19": "模型正确截取长期部分，整句含今天被过滤，规则不识别单字爱。",
    "P20": "进度由规则识别，目标仅模型补足。B 同一提案两项操作。",
    "P21": "模型重述单列，规则也识别，存储服务同值去重。",
    "P22": "模型给出撤回意图，B 唯一定位。默认无提案。",
    "P23": "需求正确，值夹带家庭原因，严格计错。B 仍待审。",
    "P24": "模型空数组，两条旧值不变。未触发存储层歧义判断。",
}


def load(name):
    return json.loads((OUT / name).read_text(encoding="utf8"))


def read_models():
    return {
        r["id"][-3:]: r
        for r in map(json.loads, (OUT / "04-模型.jsonl").read_text(encoding="utf8").splitlines())
    }


def candidates(stage, card, data):
    if stage == "A":
        raw = json.loads(data["response"]).get("profile_observations")
        for item in raw if isinstance(raw, list) else []:
            cat = item["category"]
            game = cat in GAME_CATEGORIES or (cat == "自由条目" and card["kind"] == "guide")
            yield (
                "game" if game else "global",
                card["app_id"] if game else None,
                cat,
                item.get("intent", "upsert"),
                item.get("value"),
                [item.get("quote", "")],
                item.get("title"),
            )
    else:
        for p in data["proposals"]:
            for op in p["operations"]:
                value = op["before"] if op["op"] == "remove" else op["after"]
                title = None
                if op["category"] == "自由条目":
                    title, value = value["title"], value["detail"]
                yield p["scope"], p["app_id"], op["category"], op["op"], value, p["quotes"], title


def grade(stage, card, data):
    key = card["id"]
    remaining = list(GOAL.get(key, []))
    correct = wrong = repeated = 0
    for scope, game, cat, action, value, quotes, title in candidates(stage, card, data):
        if (
            key == "P21"
            and stage == "A"
            and cat == "玩法偏好"
            and action == "upsert"
            and value == "喜欢 卡牌"
            and scope == "global"
            and not repeated
        ):
            repeated += 1
            continue
        expected_action = (
            ("remove" if key == "P22" else "upsert")
            if stage == "A"
            else {"P03": "replace", "P22": "remove"}.get(key, "add")
        )
        for goal in remaining:
            field, values, evidence = goal
            app_id = card["app_id"] if field in GAME_CATEGORIES else None
            if (
                (scope, game, cat, action) == ("game" if app_id else "global", app_id, field, expected_action)
                and value in values
                and (cat != "自由条目" or title)
                and any(evidence in q and q in card["message"] for q in quotes)
            ):
                correct += 1
                remaining.remove(goal)
                break
        else:
            wrong += 1
    return correct, wrong, len(remaining), repeated


def verify_storage(d):
    for t in d.values():
        assert t["initial"] == t["before_review"]
    p = d["B-P03"]
    assert p["after"] == p["after_read"] == p["after_repeat"]
    assert p["repeated"] == "duplicate" and p["same_change"] and p["after"]["changes"] == 2
    assert p["fresh_session"] == [{"category": "单次游玩时长", "value": "通常每次玩40分钟"}]
    assert (
        p["fresh_after_undo"]
        == d["W-P03"]["fresh_session"]
        == [{"category": "单次游玩时长", "value": "通常每次玩20分钟"}]
    )
    assert p["proposals"][0]["operations"][0]["before"] == "通常每次玩20分钟"
    assert d["B-P22"]["fresh_session"] == [] and d["B-P22"]["after"]["global"]["items"] == []
    assert d["B-P22"]["outcome"] == "applied" and d["reject-P22"]["outcome"] == "rejected"
    assert d["reject-P22"]["after"] == d["reject-P22"]["initial"]
    for name in ("B-P21", "W-P21", "W-P22", "reject-P22"):
        assert d[name]["after_read"] == d[name]["initial"]
        assert d[name]["fresh_session"] == [{"category": "玩法偏好", "value": "喜欢 卡牌"}]
    for prefix in ("B-", "W-"):
        for key in ("P13", "P21", "P24"):
            assert not d[prefix + key]["proposals"]
        assert len(d[prefix + "P24"]["initial"]["global"]["items"]) == 2


def summarize():
    rows = table("04-画像提取.csv")
    models = read_models()
    traces = {p.stem: load(p.name) for p in sorted(OUT.glob("*-P??.json"))}
    if not traces:
        traces = load("04-任务与存储.json")
    archive = DESIGN / "实验四五-20261218/04-模型.jsonl"
    if archive.exists() and archive.read_text(encoding="utf8") != (OUT / archive.name).read_text(
        encoding="utf8"
    ):
        raise SystemExit(
            "New live sample: review acceptable values and case notes before applying baseline labels."
        )
    assert len(models) == len(rows) == 24 and len(traces) == 49
    verify_storage(traces)
    totals = {s: Counter() for s in "ABW"}
    reviews = {
        "P03": "B 审前20，接受后新会话40，撤销后新会话20。默认仍20。",
        "P13": "两路均无提案，本作空。",
        "P21": "两路新会话均唯一，版本未增。",
        "P22": "B 拒绝后新会话仍有卡牌，独立接受后新会话为空。默认仍有卡牌。",
        "P24": "两路均保留卡牌、种田。",
    }
    for card, row in zip(CASES, rows, strict=True):
        key = card["id"]
        assert row["题号"] == key and int(row["应变更数"]) == len(GOAL.get(key, []))
        model, b, w = models[key], traces["B-" + key], traces["W-" + key]
        assert b["initial"] == w["initial"] and b["received"] == (model["observations"] or None)
        assert w["received"] is None
        row.update(
            A原始输出=model["response"],
            B程序提案=compact(b["proposals"]),
            被规则拦截或补回=NOTES.get(key, "模型和规则均未提取。"),
            人工确认次数=0,
            审核前后与新会话读值=reviews.get(key, "审前未变，未操作" if b["proposals"] else "未变"),
            错误写入次数=0,
            撤销与重复接受="duplicate，版本2不变，撤销后版本3" if key == "P03" else "不适用",
            证据文件或运行编号=model["id"],
            A格式=model["status"],
            提取接口返回=compact(model["observations"]),
            B校验后=compact(b["claims"]),
            W默认提案=compact(w["proposals"]),
            W规则=compact(w["claims"]),
            W引擎=w["provider"],
            W终态=w["kind"],
            模拟审核决定数={"P03": 1, "P22": 2}.get(key, 0),
        )
        labels = []
        for stage, data in [("A", model), ("B", b), ("W", w)]:
            tp, fp, fn, duplicate = grade(stage, card, data)
            totals[stage].update(
                tp=tp, fp=fp, fn=fn, repeated=duplicate, proposals=len(data.get("proposals", []))
            )
            for name, count in zip(("正确", "误提", "漏提", "同值重述"), (tp, fp, fn, duplicate)):
                row[stage + name] = count
            labels.append(stage + ("吻合" if not (fp or fn) else f"误{fp}漏{fn}"))
        row["结论或未验证原因"] = "，".join(labels) + (
            "。默认无提案，审核阻塞" if key in ("P03", "P22") else ""
        )
    for t in totals.values():
        assert t["tp"] + t["fn"] == 15
        t["precision"] = t["tp"] / (t["tp"] + t["fp"]) if t["tp"] + t["fp"] else None
        t["recall"] = t["tp"] / 15
    calls = [call for r in models.values() for call in r["calls"]]
    assert len(calls) == 24 and all(c["http"] == 200 for c in calls)
    totals["usage"] = {k: round(sum(c[k] for c in calls), 8) for k in ["input", "hit", "output", "peak"]}
    totals["default"] = Counter(v["kind"] for v in traces.values() if v["mode"] == "W")
    if (OUT / "初跑.json").exists():
        first = load("初跑.json")
        totals["repeat"] = {
            k: sum(first[n][k] == t[k] for n, t in traces.items())
            for k in ["received", "claims", "proposals", "before_review"]
        }
    export("04-画像提取.csv", rows)
    save("04-汇总.json", totals)
    save("04-任务与存储.json", traces)
    print(compact(totals))


def diagnose():
    models = read_models()
    diag = {}
    for i in (8, 9, 19):
        c = CASES[i - 1]
        m = models[c["id"]]
        obs, text = m["observations"], c["message"]
        if i == 8:
            obs = json.loads(m["response"])["observations"]
        elif i == 9:
            obs = [{**obs[0], "value": {"difficulty": "专家难度"}}]
        else:
            text = text.split("，")[0]
        diag[c["id"]] = {
            "message": text,
            "observations": obs,
            "rule": [asdict(x) for x in claims_from_message(text, c["kind"])],
            "checked": [asdict(x) for x in reviewed_claims(text, c["kind"], obs)],
        }
    save("04-校验诊断.json", diag)
    if not (OUT / "tests.xml").exists():
        return
    suite = ElementTree.parse(OUT / "tests.xml").find("testsuite")
    save(
        "回归.json",
        {
            "counts": {k: suite.get(k) for k in ("tests", "failures", "errors", "skipped", "time")},
            "failures": [
                {"test": t.get("name"), "error": t.find("failure").get("message")}
                for t in suite.findall("testcase")
                if t.find("failure") is not None
            ],
        },
    )


if __name__ == "__main__":
    summarize()
    diagnose()
