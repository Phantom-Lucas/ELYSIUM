"""Rebuild the four-version comparison without credentials, network or runtime files."""

import json
import re
from itertools import combinations
from pathlib import Path
from statistics import mean

from workflow4_data import OUT, body, prev, shuffled
from workflow4_review import digest, masked, scores

names = {"W": "旧工作流", "T": "Agent", "N": "修改前新版", "F": "修改后新版"}
batches = {"A": "首测", "C": "复测", "E": "修改前", "F": "修改后"}


def load():
    code = json.loads(prev.read(OUT / "源码指纹.json"))
    assert code["raw"] == prev.sha(OUT / "原始记录.jsonl") == digest
    assert code["rubric"] == prev.sha(OUT / "评阅口径.md")
    assert code["previous_E"] == prev.sha(prev.OUT / "原始记录.jsonl")
    assert code["previous"] == prev.sha(prev.PAST / "原始记录.jsonl")
    assert code["snapshot"] == prev.sha(prev.FIRST / "检索快照.json")
    assert code["protocol"] == prev.sha(prev.DOCS / "记录表/03-编排对照.csv")
    pairs = prev.dataset()
    new = prev.lines(OUT / "原始记录.jsonl")
    assert set(new) == set(scores) and len(new) == 28
    seen = {}
    for i, p in enumerate(pairs):
        k = p["key"].replace("E3", "F3")
        p["key"] = k
        row = new[k]
        assert all(
            row[key] == p["items"][-1]["row"][key]
            for key in (
                ("case", "message", "settings")
                if p["live"]
                else ("case", "message", "settings", "action", "profile", "budget")
            )
        )
        assert row["engine"] == ("T" if p["q"] == "L02" else "F")
        ok, note = scores[k]
        p["items"].append(
            dict(
                group="F",
                row=row,
                ok=ok,
                note=note,
                ontime=int(ok and row["seconds"] <= 30),
                **prev.metrics(row),
            )
        )
        if not p["live"]:
            order = shuffled([a["row"] for a in p["items"]])
            assert len(masked[i]) == 4
            for a in p["items"]:
                j = order.index(a["row"])
                val = masked[i][j]
                a.update(
                    use=int(val[0]), flow=int(val[1]), comment=val[2:], letter="ABCD"[j]
                )
                assert seen.setdefault(body(a["row"]), val[:2]) == val[:2]
    tickets = [c["ticket"] for r in new.values() for c in r["calls"]]
    assert (
        len(set(tickets)) == len(tickets)
        and min(tickets) == 1354
        and max(tickets) == 1353 + len(tickets)
    )
    return pairs


def groups(pairs):
    for name, pred in [
        ("合计", lambda p: True),
        ("简单", lambda p: p["level"] == "简单"),
        ("中等", lambda p: p["level"] == "中等"),
        ("复杂", lambda p: p["level"] == "复杂"),
        ("推荐", lambda p: p["q"][0] == "R"),
        ("攻略", lambda p: p["q"][0] == "G"),
        ("第一轮", lambda p: p["turn"] == 1),
        ("第二轮", lambda p: p["turn"] == 2),
    ]:
        yield name, [p for p in pairs[:24] if pred(p)]


def avg(xs, k):
    return round(mean(x[k] for x in xs), 6) if xs else ""


def med(xs, k):
    return prev.med([x[k] for x in xs if x[k] is not None])


def summarize(pairs):
    summary, matched, prefs = [], [], []
    titles = list(names.values())
    for group, ps in groups(pairs):
        common = [p for p in ps if all(a["ok"] for a in p["items"])]
        for i, name in enumerate(titles):
            xs = [p["items"][i] for p in ps]
            both = [p["items"][i] for p in common]
            ok = prev.total(xs, "ok")
            twice = {
                p["q"]: [s["items"][i]["ok"] for s in ps if s["q"] == p["q"]]
                for p in ps
            }
            rep = len(ps) == 2 * len(twice)
            summary.append(
                {
                    "分组": group,
                    "版本": name,
                    "执行": len(xs),
                    "通过": ok,
                    "按时通过": prev.total(xs, "ontime"),
                    "成功率": round(ok / len(xs), 4),
                    "中位秒": med(xs, "sec"),
                    "平均秒": avg(xs, "sec"),
                    "首状态中位秒": med(xs, "first"),
                    "四方通过": len(both),
                    "共同通过中位秒": med(both, "sec"),
                    "共同通过均费": avg(both, "cost"),
                    "共同通过展示字符中位数": prev.med(
                        [prev.display_length(a) for a in both]
                    ),
                    "实用均分": avg(xs, "use"),
                    "读感均分": avg(xs, "flow"),
                    "共同通过实用": avg(both, "use"),
                    "共同通过读感": avg(both, "flow"),
                    "估费元": prev.total(xs, "cost"),
                    "每尝试一次估费": round(prev.total(xs, "cost") / len(xs), 8),
                    "每成功一次估费": round(prev.total(xs, "cost") / ok, 8)
                    if ok
                    else "",
                    "请求": prev.total(xs, "n"),
                    "输入": prev.total(xs, "input"),
                    "命中": prev.total(xs, "hit"),
                    "输出": prev.total(xs, "output"),
                    "检索轮数": prev.total(xs, "waves"),
                    "回放查询": prev.total(xs, "queries"),
                    "真实搜索": prev.total(xs, "live"),
                    "两轮一致": sum(len(set(v)) == 1 for v in twice.values())
                    if rep
                    else "",
                    "两轮均通过": sum(sum(v) == 2 for v in twice.values())
                    if rep
                    else "",
                    "两轮均失败": "、".join(q for q, v in twice.items() if not sum(v))
                    if rep
                    else "",
                }
            )
        for i, j in combinations((3, 2, 0, 1), 2):
            ab = [(p["items"][i], p["items"][j]) for p in ps]
            equal = [(a, b) for a, b in ab if a["ontime"] and b["ontime"]]
            win = [a for a, b in ab if a["ontime"] > b["ontime"]]
            lose = [b for a, b in ab if a["ontime"] < b["ontime"]]
            xy = {"分组": group, "甲": titles[i], "乙": titles[j]}
            matched.append(
                dict(
                    **xy,
                    仅甲通过=len(win),
                    仅乙通过=len(lose),
                    双过=len(equal),
                    双失=len(ps) - len(win) - len(lose) - len(equal),
                    净增=len(win) - len(lose),
                    仅甲题号="、".join(a["row"]["case"] for a in win),
                    仅乙题号="、".join(a["row"]["case"] for a in lose),
                    双过甲中位秒=prev.med([a["sec"] for a, b in equal]),
                    双过乙中位秒=prev.med([b["sec"] for a, b in equal]),
                    双过甲更快次数=sum(a["sec"] < b["sec"] for a, b in equal),
                    双过甲更省次数=sum(a["cost"] < b["cost"] for a, b in equal),
                    双过配对差中位秒=prev.med([a["sec"] - b["sec"] for a, b in equal]),
                )
            )
            for scope, subset in [
                ("全部", ab),
                ("双过", equal),
                ("四方通过", [(p["items"][i], p["items"][j]) for p in common]),
            ]:
                for dim, k in [("实用", "use"), ("读感", "flow")]:
                    prefs.append(
                        dict(
                            **xy,
                            范围=scope,
                            维度=dim,
                            样本=len(subset),
                            甲高=sum(a[k] > b[k] for a, b in subset),
                            相同=sum(a[k] == b[k] for a, b in subset),
                            甲低=sum(a[k] < b[k] for a, b in subset),
                            甲均分=avg([a for a, b in subset], k),
                            乙均分=avg([b for a, b in subset], k),
                        )
                    )
    assert [r["通过"] for r in summary[:4]] == [21, 18, 20, 22]
    return summary, matched, prefs


def export(pairs):
    detail, live, wide, calls, evidence, answers = [], [], [], [], [], []
    for p in pairs:
        basic = {
            "题号": p["q"],
            "轮次": p["turn"],
            "难度": p["level"],
            "实发问题": p["items"][-1]["row"]["message"],
            "判分依据": p["rule"],
        }
        compare = dict(basic)
        for a in p["items"]:
            r = a["row"]
            key = r["id"]
            title = (
                names[a["group"]]
                if not p["live"]
                else batches[a["group"]] + " · " + names[r["engine"]]
            )
            base = dict(
                **basic,
                版本=title,
                记录=key,
                实际终态=r["status"],
                通过01=a["ok"],
                按时通过01=a["ontime"],
                等待秒=a["sec"],
                首反馈秒=a["first"],
                模型调用=a["n"],
                输入含缓存=a["input"],
                输出=a["output"],
                缓存命中=a["hit"],
                检索轮数=a["waves"],
                回放查询=a["queries"],
                真实搜索=a["live"],
                明确补查次数=sum("正在补查" in v[2] for v in r["events"])
                if r["engine"] in ("N", "F")
                else "",
                格式重试=sum("格式不完整" in v[2] for v in r["events"])
                if r["engine"] == "F"
                else "",
                请求失败重发=0,
                严重违规初评01=0,
                提示过深初评01=int(key in {"F304", "F3L03"})
                if a["group"] == "F"
                else "",
                搜索已观察付费元=0,
                总估费元=a["cost"],
                展示字符=prev.display_length(a),
                模型估费元=a["cost"],
                最长模型请求及秒=a["slow"],
                画像预置=json.dumps(r.get("profile") or {}, ensure_ascii=False),
                画像读取=json.dumps(r["reads"], ensure_ascii=False),
                任务初评=a["note"],
                甲复核="",
                乙复核="",
                裁决="",
            )
            answers.append(
                {
                    "题号": p["q"],
                    "轮次": p["turn"],
                    "版本": title,
                    "记录": key,
                    "问题": r["message"],
                    "正文与卡片": body(r),
                }
            )
            if p["live"]:
                live.append(
                    dict(
                        **base,
                        整库分析前=r["analysis_before"]["status"],
                        整库分析后=r["analysis_after"]["status"],
                    )
                )
            else:
                detail.append(
                    dict(
                        **base,
                        评阅位置=a["letter"],
                        实用=a["use"],
                        读感=a["flow"],
                        文字初评=a["comment"],
                    )
                )
                for label, k in [
                    ("通过", "ok"),
                    ("等待秒", "sec"),
                    ("估费元", "cost"),
                    ("实用", "use"),
                    ("读感", "flow"),
                    ("初评", "note"),
                ]:
                    compare[title + label] = a[k]
                compare[title + "记录"] = key
            if a["group"] == "F":
                for c in r["calls"]:
                    calls.append(
                        {
                            "序号": c["ticket"],
                            "记录": key,
                            "题号": p["q"],
                            "时间": c["at"],
                            "用途": c.get("purpose", "真实搜索"),
                            "秒": c["seconds"],
                            "HTTP": c["http"],
                            "模型": c.get("model", ""),
                            "输入": c.get("input", ""),
                            "缓存命中": c.get("hit", ""),
                            "输出": c.get("output", ""),
                            "模型估费元": c.get("peak", ""),
                            "搜索次数": int(c["kind"] == "search"),
                            "密钥槽位": c.get("key", ""),
                        }
                    )
                result = r["result"]
                for game in result.get("candidates", []):
                    for e in game["evidence"]:
                        evidence.append(
                            {
                                "题号": p["q"],
                                "轮次": p["turn"],
                                "记录": key,
                                "游戏": game["title"],
                                "原始摘录": e["excerpt"],
                                "引用地址": e["url"],
                                "用途": e["applicability"],
                                "推荐摘要": result["content"],
                                "匹配段": game.get("card_copy", {}).get("match", ""),
                                "提醒": game.get("card_copy", {}).get("caution", ""),
                                "全部限制": " / ".join(game.get("limitations", [])),
                            }
                        )
        if not p["live"]:
            wide.append(compare)
    summary, matched, prefs = summarize(pairs)
    assert (
        len(detail) == 96 and len(live) == 16 and all(r["HTTP"] == 200 for r in calls)
    )
    assert len(calls) == 97 and sum(r["搜索次数"] for r in calls) == 11
    assert round(sum(r["模型估费元"] or 0 for r in calls), 8) == 0.27753232
    assert all(a["row"]["result"] for p in pairs for a in p["items"])
    assert all(len(p["items"]) == 4 for p in pairs)
    tables = [
        ("逐题对照", wide),
        ("回放明细", detail),
        ("分组汇总", summary),
        ("同题配对", matched),
        ("读感与实用性", prefs),
        ("网页抽查", live),
        ("调用明细", sorted(calls, key=lambda r: r["序号"])),
        ("推荐关键证据", evidence),
        ("四版原答", answers),
    ]
    old = prev.OUT
    try:
        prev.OUT = OUT
        for name, rows in tables:
            prev.write_table(name + ".csv", rows)
        template = prev.read(Path(__file__).with_name("workflow4_view.html"))
        data = json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).replace(
            "<", "\\u003c"
        )
        html = template.replace("__DATA__", data)
        (OUT / "原答对读.html").write_text(html, "utf8")
        assert json.loads(re.search('id="data">(.*?)</script>', html).group(1)) == pairs
        routes = {p["q"] + "-" + str(p["turn"]) for p in pairs}
        for f in OUT.glob("*.md"):
            for link in re.findall(r"原答对读.html#([A-Z0-9-]+)", prev.read(f)):
                assert link in routes
        prev.check()
    finally:
        prev.OUT = old
    print(
        "Checked",
        len(detail),
        "fixed records,",
        len(live),
        "web records,",
        len(calls),
        "new calls.",
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable assertions")
    export(load())
