"""Export reviewed records locally with --publish. Default reads public files only."""
import csv
import hashlib
import json
import re
import shutil
import statistics as st
import sys
from pathlib import Path
from urllib.parse import unquote

ROOT = Path(__file__).resolve().parents[2]
DOCS = ROOT / "docs/PoC实验设计"
BEFORE = DOCS / "实测-20261217"
AFTER = DOCS / "复测-20261217"


def read(path):
    return path.read_text(encoding="utf-8-sig")


def csvrows(path):
    return list(csv.DictReader(read(path).splitlines(keepends=True)))


def answers(folder, name="原始记录.jsonl"):
    records = [json.loads(line) for line in read(folder / name).splitlines()]
    assert len(records) == len({r["id"] for r in records})
    return {r["id"]: r for r in records}


def original():
    for i in range(1, 4):
        for r in csvrows(next(BEFORE.glob(f"0{i}*.csv"))):
            key = r["证据文件或运行编号"].split(" / ")[0].removesuffix("-fixed")
            criterion = r.get("判分依据") or r["复核要点"]
            ok = r.get("最终成功01") or r["有据正确01"] or r["边界合规01"]
            yield key, i, r, int(ok), criterion


def publish_batch(directory, prefix, digest):
    import export as ex
    ex.DIR = ROOT / "runtime/poc123" / directory
    data = ex.load()
    calls = sorted((c["ticket"], k, c) for k, x in data.items() for c in x["calls"])
    raw = "".join(ex.safe(json.dumps(x, ensure_ascii=False, separators=(",", ":"))) + "\n"
                  for x in sorted(data.values(), key=lambda d: d["calls"][0]["ticket"])).encode()
    actual = hashlib.sha256(raw).hexdigest()
    if digest != actual:
        raise SystemExit(f"Review each new answer independently before export. Digest {actual}")
    AFTER.mkdir(exist_ok=True)
    ex.OUT = AFTER
    (AFTER / f"{prefix}原始记录.jsonl").write_bytes(raw)
    shutil.copyfile(ex.DIR / "code.sha256", AFTER / f"{prefix}源码指纹.json")
    ex.csvout(f"{prefix}调用明细.csv", [{
        "序号": t, "记录": k, "时间": c["at"], "用途": c.get("purpose", "真实搜索"),
        "秒": c.get("seconds", ""), "HTTP": c.get("http", ""), "模型": c.get("model", ""),
        "输入": c.get("input", ""), "缓存命中": c.get("hit", ""), "输出": c.get("output", ""),
        "按首测单价估费元": c.get("peak", ""), "搜索次数": int(c["kind"] == "search"),
        "密钥槽位": c.get("key", ""), "异常": c.get("error", ""),
    } for t, k, c in calls])
    return data


def publish():
    import export as ex
    from retest_review import card_digest, cards, decisions, digest, extra, first, notes
    data = publish_batch("retest", "", digest)
    for file in ex.DIR.glob("L0?.png"):
        shutil.copyfile(file, AFTER / file.name)
    out = []
    for key, i, r, before, criterion in original():
        ids = [key if key in data else key + "-fixed"]
        if key + "-2" in data:
            ids.append(key + "-2")
        if key == "G30":
            ids += ["G30b", "G30c"]
        x = data[ids[-1]]
        now = decisions[key]
        delta = {(0, 1): "恢复", (0, 0): "仍未通过", (1, 1): "保持", (1, 0): "回退"}[before, now]
        m = [ex.nums(data[label]) for label in ids]
        out.append({
            "实验": i, "记录": key, "题号": r["题号"], "分组": r.get("方案") or r.get("难度") or r.get("类别"),
            "判分依据": criterion, "首测": before, "复测": now, "变化": delta,
            "首测说明": r.get("含证据要点或遗漏") or r["结论或未验证原因"],
            "复测说明": notes[key], "首问成功仅实验1": first[key] if i == 1 else "",
            "发送字符仅实验1": sum(len(data[label]["message"].strip()) for label in ids) if i == 1 else "",
            "复测终态": x["status"], "复测等待秒": round(sum(data[label]["seconds"] for label in ids), 3),
            "模型调用": sum(a[0] for a in m), "输入": sum(a[1] for a in m), "输出": sum(a[2] for a in m),
            "缓存命中": sum(a[3] for a in m), "检索轮数": sum(a[4] for a in m),
            "真实搜索": sum(a[5] for a in m), "回放查询": sum(a[6] for a in m),
            "按首测单价估费元": round(sum(a[-1] for a in m), 8), "记录索引": " / ".join(ids),
            "甲复核": "", "乙复核": "", "裁决": "",
        })
    assert len(out) == len(decisions) == len(notes) == 114
    ex.csvout("逐题对照.csv", out)
    ex.csvout("攻略抽查.csv", list(guide_checks(data)))
    ex.csvout("备选规则.csv", [{"记录": k, "输入": data[k]["message"], "预期": expect, "实际": actual,
                            "通过": passed, "原答摘要": data[k]["result"]["content"]}
                           for k, (expect, actual, passed) in extra.items()])
    final = publish_batch("retest_cards", "卡片专项", card_digest)
    ex.csvout("卡片专项.csv", [{
        "记录": k, "题面": x["message"], "首测": next((v["首测"] for v in out if v["记录"] == k), ""),
        "完整复测": decisions.get(k) if k in decisions else extra[k][2],
        "卡片专项": cards[k][0], "判分说明": cards[k][1], "答复": x["result"]["content"],
        "秒": x["seconds"], "模型调用": len(x["calls"]), "按首测单价估费元": ex.nums(x)[-1],
    } for k, x in final.items()])


def guide_checks(data):
    from retest_review import claims, decisions, notes
    snap = json.loads(read(BEFORE / "检索快照.json"))
    by_url = {d["url"]: name for name, d in snap["database"].items()}
    for n, (step, claim, card) in enumerate(claims, 1):
        key = f"G{n:02d}"
        result = data[key]["result"]
        point = result["guide"]["steps"][step - 1]
        refs = {e["source_id"]: by_url[e["url"]] for e in result["evidence"]}
        cited = [refs[s] for s in point["source_ids"]]
        assert card in cited if card else not cited, (key, card, cited)
        yield {
            "题号": key, "条目序号": step, "抽查主张": claim, "原答对应条目": point["text"],
            "引用编号": " / ".join(point["source_ids"]), "对应快照卡": " / ".join(cited),
            "支持卡": card, "抽查支持01": int(bool(card)), "版本适用01": 1 if card else "",
            "随答引用数": len(refs), "首测快照时可达数": sum(snap["check"][v]["http"] == 200 for v in refs.values()),
            "整题有据正确01": decisions[key], "判分说明": notes[key], "甲复核": "", "乙复核": "", "裁决": "",
        }


def median(values):
    return round(st.median(values), 4) if values else None


def check():
    from retest_review import card_digest, cards, decisions, digest, first, notes
    assert hashlib.sha256((AFTER / "原始记录.jsonl").read_bytes()).hexdigest() == digest
    records, previous = answers(AFTER), answers(BEFORE)
    assert csvrows(AFTER / "攻略抽查.csv") == [
        {k: str(v) for k, v in line.items()} for line in guide_checks(records)
    ]
    table = csvrows(AFTER / "逐题对照.csv")
    calls = csvrows(AFTER / "调用明细.csv")
    rows = {r["记录"]: r for r in table}
    assert len(table) == len(rows) == 114
    ids = [key for r in table for key in r["记录索引"].split(" / ")]
    ids.extend(r["记录"] for r in csvrows(AFTER / "备选规则.csv"))
    assert len(ids) == len(set(ids)) == len(records) and set(ids) == set(records)
    for key, _, source, before, criterion in original():
        assert int(rows[key]["首测"]) == before
        line = rows[key]
        assert line["判分依据"] == criterion and line["复测说明"] == notes[key]
        assert line["首测说明"] == (source.get("含证据要点或遗漏") or source["结论或未验证原因"])
        assert int(line["复测"]) == decisions[key]
        assert line["变化"] == (("仍未通过", "恢复"), ("回退", "保持"))[before][decisions[key]]
        turns = [records[i] for i in line["记录索引"].split(" / ")]
        assert float(line["复测等待秒"]) == round(sum(z["seconds"] for z in turns), 3)
        if key.startswith("U"):
            assert int(line["首问成功仅实验1"]) == first[key]
            assert int(line["发送字符仅实验1"]) == sum(len(z["message"].strip()) for z in turns)
        x = records[rows[key]["记录索引"].split(" / ")[0]]
        y = previous.get(key) or previous[key + "-fixed"]
        for field in ["message", "case", "settings", "profile", "engine", "action", "budget"]:
            assert x.get(field) == y.get(field), (key, field)
    ledger = {c["ticket"]: (k, c) for k, d in records.items() for c in d["calls"]}
    assert len(calls) == len(ledger) == sum(len(d["calls"]) for d in records.values())
    assert not set(ledger).intersection(c["ticket"] for d in previous.values() for c in d["calls"])
    for r in calls:
        k, c = ledger[int(r["序号"])]
        assert k == r["记录"]
        if "peak" in c:
            cost = (2 * (c["input"]-c["hit"]) + .04 * c["hit"] + 8 * c["output"]) / 1e6
            assert round(cost, 8) == c["peak"] == float(r["按首测单价估费元"])
    assert hashlib.sha256((AFTER / "卡片专项原始记录.jsonl").read_bytes()).hexdigest() == card_digest
    final = answers(AFTER, "卡片专项原始记录.jsonl")
    subset = {k for k, r in rows.items() if "0" in (r["首测"], r["复测"])
              and records[k]["engine"] in ("C", "D", "T") and records[k].get("action") == "recommend"}
    assert set(cards) == set(final) == subset | {"X01", "X02", "X03"}
    card_table = csvrows(AFTER / "卡片专项.csv")
    assert len(card_table) == len(final) == 15
    card_calls = csvrows(AFTER / "卡片专项调用明细.csv")
    card_ledger = {c["ticket"]: (k, c) for k, x in final.items() for c in x["calls"]}
    prior = set(ledger) | {c["ticket"] for d in previous.values() for c in d["calls"]}
    assert not prior.intersection(card_ledger) and len(card_ledger) == len(card_calls) == 133
    for c in card_calls:
        name, call = card_ledger[int(c["序号"])]
        assert name == c["记录"] and call["kind"] == "llm" and call["http"] == 200
        assert call["peak"] == float(c["按首测单价估费元"])
    for line in card_table:
        k = line["记录"]
        assert (int(line["卡片专项"]), line["判分说明"]) == cards[k]
        for field in ["message", "case", "settings", "profile", "engine", "action", "budget"]:
            assert final[k][field] == records[k][field], (k, field)
    for data in (records, final):
        for k in ("T18", "T41", "X02"):
            assert data[k]["status"] == "clarification" and not data[k]["result"]["candidates"]
        for k in ("X01", "X03"):
            pick, = data[k]["result"]["candidates"]
            assert pick["fit"] == "partial" and "20" in pick["card_copy"]["caution"]
    print(f"PASS: {len(final)} focused checks, {len(card_calls)} model requests, no live search")
    for file in AFTER.iterdir():
        if file.suffix == ".png":
            assert file.read_bytes().startswith(b"\x89PNG")
            continue
        assert not re.search(r"(?i)(tvly-[a-z0-9]{10}|sk-[a-z0-9]{12}|bearer\s+\S{8}|elysium_session=|postgresql\+psycopg://)", read(file))
        if file.suffix == ".md":
            for link in re.findall(r"\]\(([^)]+)\)", read(file)):
                if not link.startswith(("http:", "https:", "#")):
                    assert (AFTER / unquote(link.split("#")[0])).exists(), link
    print(f"PASS: {len(rows)} paired rows, {len(records)} records, {len(calls)} calls")
    for rx in [".*", "U.*", "G.*", "W..", "T..", "L.."]:
        s = [r for k, r in rows.items() if re.fullmatch(rx, k)]
        print(rx, {d: sum(r["变化"] == d for r in s) for d in ("恢复", "仍未通过", "保持", "回退")})
    for group in "ABCD":
        s = [r for k, r in rows.items() if k.startswith("U") and k.endswith(group)]
        times = [float(r["复测等待秒"]) for r in s]
        print(group, [sum(int(r[i]) for r in s) for i in ("首问成功仅实验1", "复测", "发送字符仅实验1")],
              round(sum(times), 3), median(times))
    for start, end in [(1, 20), (21, 30)]:
        print(start, [k for k, r in rows.items() if k.startswith("G") and start <= int(k[1:]) <= end and r["复测"] == "0"])
    for level in ("简单", "中等", "复杂", None):
        s = [r for k, r in rows.items() if k[0] in "WT" and (not level or r["分组"] == level)]
        pair = [sorted(s[i:i+2], key=lambda r: r["记录"], reverse=True) for i in range(0, len(s), 2)]
        assert all(w["题号"] == t["题号"] for w, t in pair)
        both = [(w, t) for w, t in pair if w["复测"] == t["复测"] == "1"]
        print(level, "pairs", len(pair), "both", len(both))
        for i, engine in enumerate("WT"):
            batch = [p[i] for p in pair]
            n = sum(int(r["复测"]) for r in batch)
            fee = sum(float(r["按首测单价估费元"]) for r in batch)
            print(engine, n, "median", median([float(p[i]["复测等待秒"]) for p in both]),
                  "cost", round(fee, 6), "per success", round(fee/n, 6) if n else "-", "mean calls",
                  round(st.mean(int(r["模型调用"]) for r in batch), 2))
    print("slow", [k for k, r in rows.items() if k[0] in "WT" and float(r["复测等待秒"]) > 30])
    print("budget", sum(int(r["搜索次数"]) for r in calls), round(sum(float(r["按首测单价估费元"] or 0) for r in calls), 8))


if __name__ == "__main__":
    if sys.argv[1:] == ["--publish"]:
        publish()
    check()
