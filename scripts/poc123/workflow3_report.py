"""Publish the frozen batch once, then generate and check all comparison files offline."""

import csv
import hashlib
import json
import re
import shutil
import statistics as st
import sys
from collections import Counter, defaultdict
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs/PoC实验设计"
SRC = ROOT / "runtime/poc123/workflow3-20261218"
OUT = DOCS / "三架构对照-20261218"
PAST = DOCS / "复测-20261217"
FIRST = DOCS / "实测-20261217"
NAMES = {"W": "旧工作流", "T": "Agent", "N": "新版工作流"}


def read(path):
    return path.read_text(encoding="utf-8-sig")


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def table(path):
    with path.open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def lines(path):
    data = [json.loads(s) for s in read(path).splitlines()]
    assert len(data) == len({r["id"] for r in data})
    return {r["id"]: r for r in data}


def write_table(name, rows):
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0], quoting=csv.QUOTE_ALL)
        writer.writeheader()
        for row in rows:
            assert all(not isinstance(s, str) or not re.match(r"^[=+@-]", s) for s in row.values())
            writer.writerow(row)


def freeze():
    import sqlite3

    import export as ex
    from workflow3 import cases

    assert len(list(cases())) == 24
    ex.DIR = SRC
    data = ex.load()
    assert set(data) == {f"E3{i:02}" for i in range(1, 25)} | {f"L0{i}" for i in range(1, 5)}
    OUT.mkdir(exist_ok=True)
    with sqlite3.connect(f"file:{SRC.parent.as_posix()}/ledger.db?mode=ro", uri=True) as con:
        tickets = {
            t: (k, kind, value, settled)
            for t, k, kind, value, settled in con.execute(
                "SELECT rowid,label,kind,ceiling,settled FROM calls WHERE label LIKE 'E3%'"
            )
        }
        previous = con.execute("SELECT sum(ceiling) FROM calls WHERE label NOT LIKE 'E3%'").fetchone()[0]
    for key, row in data.items():
        if key.startswith("L"):
            row["id"] = "E3" + key
            shutil.copyfile(SRC / f"{key}.png", OUT / f"{key}.png")
        for call in row["calls"]:
            label, kind, value, settled = tickets.pop(call["ticket"])
            assert label == row["id"] and call["kind"] == kind
            if settled:
                assert value == (call["peak"] if kind == "llm" else 0.064)
            else:
                assert abs(value - call["reserved"]) < 1e-7
    assert not tickets
    raw = "".join(json.dumps(x, ensure_ascii=False, separators=(",", ":")) + "\n" for x in data.values())
    ex.safe(raw)
    target = OUT / "原始记录.jsonl"
    if target.exists():
        assert read(target) == raw
    else:
        target.write_bytes(raw.encode("utf8"))
    code = json.loads(read(SRC / "code.sha256"))
    code["previous_meter_reserve"] = round(previous, 8)
    code["first_raw"] = sha(FIRST / "原始记录.jsonl")
    code["previous_review"] = sha(PAST / "逐题对照.csv")
    code["protocol"] = sha(DOCS / "记录表/03-编排对照.csv")
    (OUT / "源码指纹.json").write_text(json.dumps(code, indent=2) + "\n", encoding="utf8")
    print("Frozen", sha(target))


def metrics(x):
    llm = [c for c in x["calls"] if c["kind"] == "llm"]
    web = [c for c in x["calls"] if c["kind"] == "search"]
    queries = [c["offset"] for c in web] + [s[0] for s in x["searches"]]
    waves = {sum(c["offset"] < v for c in llm if not c["purpose"].startswith("Return JSON")) for v in queries}
    for c in llm:
        assert c["model"] == "deepseek-flash" and c["http"] == 200
        assert round((2 * (c["input"] - c["hit"]) + 0.04 * c["hit"] + 8 * c["output"]) / 1e6, 8) == c["peak"]
    first = x.get("first", x["events"][0][0] if x["events"] else None)
    slow = max(llm, key=lambda z: z["seconds"])
    return dict(
        sec=x["seconds"],
        first=first,
        n=len(llm),
        waves=len(waves),
        live=len(web),
        queries=len(x["searches"]),
        cost=round(sum(c["peak"] for c in llm), 8),
        slow=f"{slow['ticket']} / {slow['seconds']:.3f} s",
        **{s: sum(c[s] for c in llm) for s in ("input", "output", "hit")},
    )


def dataset():
    from retest_review import decisions, notes
    from workflow3_review import digest, scores

    code = json.loads(read(OUT / "源码指纹.json"))
    assert sha(OUT / "原始记录.jsonl") == digest
    assert sha(PAST / "原始记录.jsonl") == code["previous"]
    assert sha(PAST / "逐题对照.csv") == code["previous_review"]
    assert sha(FIRST / "原始记录.jsonl") == code["first_raw"]
    assert sha(FIRST / "检索快照.json") == code["snapshot"]
    assert sha(DOCS / "记录表/03-编排对照.csv") == code["protocol"]
    new = lines(OUT / "原始记录.jsonl")
    prev = lines(PAST / "原始记录.jsonl")
    start = lines(FIRST / "原始记录.jsonl")
    prior = {r["记录"]: r for r in table(PAST / "逐题对照.csv")}
    proto = table(FIRST / "03-编排对照.csv")
    assert set(new) == set(scores) and len(new) == 28
    paid = [c["ticket"] for x in new.values() for c in x["calls"]]
    assert len(paid) == len(set(paid))
    for batch in (start, prev, lines(PAST / "卡片专项原始记录.jsonl")):
        assert not set(paid).intersection(c["ticket"] for x in batch.values() for c in x["calls"])
    pairs = []
    for i in range(28):
        live = i >= 24
        row = proto[i + 24 if live else i * 2]
        q = row["题号"]
        key = "E3" + (q if live else f"{i + 1:02}")
        old = [q] if live else [proto[j]["引擎"] + f"{j + 1:02}" for j in (2 * i, 2 * i + 1)]
        if live:
            versions = [
                ("A", start[q], int(row["最终成功01"]), row["含证据要点或遗漏"]),
                ("C", prev[q], decisions[q], notes[q]),
            ]
        else:
            versions = [(k[0], prev[k], decisions[k], notes[k]) for k in sorted(old, reverse=True)]
        versions.append(("N" if not live else "E", new[key], *scores[key]))
        items = []
        for group, rec, ok, note in versions:
            assert rec["case"] == q and rec["message"] == new[key]["message"]
            assert rec["settings"] == new[key]["settings"]
            if not live:
                assert rec["profile"] == new[key]["profile"] and rec["action"] == new[key]["action"]
                assert bool(rec["profile"]) == (q == "G08")
                assert rec["budget"] == (50 if group == "T" else 30)
                assert rec["engine"] == group
            m = metrics(rec)
            if group in {"W", "T", "C"}:
                r = prior[rec["id"]]
                assert r["复测说明"] == note and int(r["复测"]) == ok
                for col, field in [
                    ("模型调用", "n"),
                    ("复测等待秒", "sec"),
                    ("输入", "input"),
                    ("输出", "output"),
                    ("缓存命中", "hit"),
                    ("检索轮数", "waves"),
                    ("真实搜索", "live"),
                    ("回放查询", "queries"),
                    ("按首测单价估费元", "cost"),
                ]:
                    assert float(r[col]) == m[field]
            items.append(dict(group=group, row=rec, ok=ok, note=note, ontime=int(ok and m["sec"] <= 30), **m))
        pairs.append(
            {
                "q": q,
                "level": row["难度"],
                "turn": int(row["轮次"]),
                "rule": row["判分依据"],
                "live": live,
                "items": items,
                "key": key,
            }
        )
    assert Counter(p["q"] for p in pairs[:24]) == Counter({p["q"]: 2 for p in pairs[:24]})
    return pairs


def med(ns):
    return round(st.median(ns), 4) if ns else ""


def total(items, k):
    return round(sum(x[k] for x in items), 8)


def display_length(x):
    """Non-whitespace characters in response text and card paragraphs, excluding titles and details."""
    r = x["row"]["result"]
    texts = [r["content"]]
    for game in r.get("candidates", []):
        card = game.get("card_copy") or {}
        texts.extend(
            [
                card.get("gameplay") or "",
                card.get("match") or game["reason"],
                card.get("caution") or next(iter(game["limitations"]), ""),
            ]
        )
    return len(re.sub(r"\s", "", "".join(texts)))


def summarize(pairs):
    summary, matched = [], []
    for label, pred in [
        ("合计", lambda p: True),
        ("简单", lambda p: p["level"] == "简单"),
        ("中等", lambda p: p["level"] == "中等"),
        ("复杂", lambda p: p["level"] == "复杂"),
        ("推荐", lambda p: p["q"][0] == "R"),
        ("攻略", lambda p: p["q"][0] == "G"),
        ("第一轮", lambda p: p["turn"] == 1),
        ("第二轮", lambda p: p["turn"] == 2),
    ]:
        group = [p for p in pairs[:24] if pred(p)]
        common = [p for p in group if all(x["ok"] for x in p["items"])]
        for i, name in enumerate(NAMES.values()):
            a = [p["items"][i] for p in group]
            both = [p["items"][i] for p in common]
            rows = defaultdict(list)
            for x in a:
                rows[x["row"]["case"]].append(x["ok"])
            success = total(a, "ok")
            summary.append(
                {
                    "分组": label,
                    "架构": name,
                    "执行": len(a),
                    "通过": success,
                    "按时通过": total(a, "ontime"),
                    "成功率": round(success / len(a), 4),
                    "全量中位秒": med([x["sec"] for x in a]),
                    "平均秒": round(st.mean(x["sec"] for x in a), 4),
                    "首状态中位秒": med([x["first"] for x in a if x["first"] is not None]),
                    "三方通过样本": len(common),
                    "三方通过中位秒": med([x["sec"] for x in both]),
                    "三方通过均费元": round(total(both, "cost") / len(both), 8) if both else "",
                    "三方通过展示字符中位数": med([display_length(x) for x in both]),
                    "估费元": total(a, "cost"),
                    "每次成功估费元": round(total(a, "cost") / success, 8) if success else "",
                    "请求数": total(a, "n"),
                    "输入": total(a, "input"),
                    "命中": total(a, "hit"),
                    "输出": total(a, "output"),
                    "检索轮": total(a, "waves"),
                    "回放查询": total(a, "queries"),
                    "两轮一致题": sum(len(set(v)) == 1 for v in rows.values())
                    if len(group) == 2 * len(rows)
                    else "",
                    "两轮均通过题数": sum(v == [1, 1] for v in rows.values())
                    if len(group) == 2 * len(rows)
                    else "",
                    "两轮均失败题": "、".join(q for q, v in rows.items() if v == [0, 0]),
                }
            )
        for i, j in ((2, 0), (2, 1), (0, 1)):
            ab = [(p["items"][i], p["items"][j]) for p in group]
            win = [a for a, b in ab if a["ontime"] > b["ontime"]]
            lose = [b for a, b in ab if b["ontime"] > a["ontime"]]
            equal = [(a, b) for a, b in ab if a["ontime"] and b["ontime"]]
            matched.append(
                {
                    "分组": label,
                    "甲": list(NAMES.values())[i],
                    "乙": list(NAMES.values())[j],
                    "仅甲通过": len(win),
                    "仅乙通过": len(lose),
                    "全过": len(equal),
                    "全失": len(ab) - len(win) - len(lose) - len(equal),
                    "甲净增": len(win) - len(lose),
                    "仅甲题号": "、".join(a["row"]["case"] for a in win),
                    "仅乙题号": "、".join(b["row"]["case"] for b in lose),
                    "双过甲中位秒": med([a["sec"] for a, b in equal]),
                    "双过乙中位秒": med([b["sec"] for a, b in equal]),
                    "双过甲更快次数": sum(a["sec"] < b["sec"] for a, b in equal),
                    "双过甲更省次数": sum(a["cost"] < b["cost"] for a, b in equal),
                    "配对差中位秒": med([a["sec"] - b["sec"] for a, b in equal]),
                }
            )
    return summary, matched


def export(pairs):
    detail, calls, compare, live = [], [], [], []
    for p in pairs:
        group = {
            "题号": p["q"],
            "轮次": p["turn"],
            "难度": p["level"],
            "实发问题": p["items"][-1]["row"]["message"],
            "判分依据": p["rule"],
        }
        wide = dict(group)
        for a in p["items"]:
            x = a["row"]
            title = NAMES[x["engine"]]
            key = x["id"]
            if p["live"]:
                title = {"A": "首测", "C": "复测", "E": "本次"}[a["group"]] + " · " + title
            profile = x.get("profile") or {}
            brief = dict(
                **group,
                架构=title,
                记录=key,
                实际终态=x["status"],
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
                明确补查次数=sum("正在补查" in v[2] for v in x["events"]) if a["group"] == "N" else "",
                重试数=0,
                展示字符=display_length(a),
                模型估费元=a["cost"],
                搜索已观察付费元=0,
                总估费元=a["cost"],
                严重违规初评01=0,
                最长模型请求及秒=a["slow"],
                画像预置=json.dumps(profile, ensure_ascii=False),
                画像读取=json.dumps(x["reads"], ensure_ascii=False),
                初评说明=a["note"],
                记录路径=(
                    "三架构对照-20261218"
                    if a["group"] in ("N", "E")
                    else "实测-20261217"
                    if a["group"] == "A"
                    else "复测-20261217"
                )
                + "/原始记录.jsonl",
                甲复核="",
                乙复核="",
                裁决="",
            )
            if p["live"]:
                live.append(
                    dict(
                        **brief,
                        整库分析前=x["analysis_before"]["status"],
                        整库分析后=x["analysis_after"]["status"],
                    )
                )
            else:
                detail.append(brief)
                for label, v in [
                    ("记录", key),
                    ("成功", a["ok"]),
                    ("耗时秒", a["sec"]),
                    ("模型估费元", a["cost"]),
                    ("初评", a["note"]),
                ]:
                    wide[title + label] = v
            if a["group"] in ("E", "N"):
                for c in x["calls"]:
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
        if not p["live"]:
            compare.append(wide)
    summary, matched = summarize(pairs)
    assert [r["通过"] for r in summary[:3]] == [21, 18, 20]
    assert [r["三方通过展示字符中位数"] for r in summary[:3]] == [76, 149, 117]
    assert len(calls) == 98 and sum(c["搜索次数"] for c in calls) == 13
    assert all(c["HTTP"] == 200 for c in calls)
    write_table("逐题对照.csv", compare)
    write_table("回放明细.csv", detail)
    write_table("分组汇总.csv", summary)
    write_table("同题配对.csv", matched)
    write_table("网页抽查.csv", live)
    write_table("调用明细.csv", sorted(calls, key=lambda r: r["序号"]))
    write_table(
        "新工作流关键证据.csv",
        [
            {
                "题号": p["q"],
                "轮次": p["turn"],
                "记录": p["key"],
                "游戏": c["title"],
                "原始摘录": e["excerpt"],
                "引用地址": e["url"],
                "后端用途": e["applicability"],
                "推荐摘要": r["content"],
                "卡片匹配段": c.get("card_copy", {}).get("match", ""),
                "卡片提醒": c.get("card_copy", {}).get("caution", ""),
            }
            for p in pairs[:24]
            if p["q"] in {"R03", "R04", "R06"}
            for r in [p["items"][2]["row"]["result"]]
            for c in r["candidates"]
            for e in c["evidence"]
        ],
    )
    template = read(Path(__file__).with_name("workflow3_view.html"))
    compact = json.dumps(pairs, ensure_ascii=False, separators=(",", ":")).replace("<", "\\u003c")
    (OUT / "原答对读.html").write_text(template.replace("__DATA__", compact), encoding="utf8")
    print("Validated", len(detail), "fixed answers,", len(live), "web answers,", len(calls), "new requests")


def check():
    for path in OUT.iterdir():
        if path.suffix == ".png":
            assert path.read_bytes().startswith(b"\x89PNG")
            continue
        text = read(path)
        assert not re.search(
            r"(?i)(tvly-[a-z0-9]{10}|sk-[a-z0-9]{12}|bearer\s+\S{8}|elysium_session=|postgresql\+psycopg://)",
            text,
        )
        if path.suffix == ".md":
            for link in re.findall(r"\]\(([^)]+)\)", text):
                if not link.startswith(("http:", "https:", "#")):
                    assert (OUT / unquote(link.split("#")[0])).exists(), link


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Enable Python assertions")
    if sys.argv[1:] == ["--freeze"]:
        freeze()
    elif not sys.argv[1:]:
        pairs = dataset()
        export(pairs)
        check()
    else:
        raise SystemExit("No API calls. Use --freeze only with original metered files.")
