"""Offline paired report. Reuse the recorded human-readable judgments only for identical traces."""

import hashlib
import json
from statistics import median

from common import OUT, compact, export, save

# F01..06 are application tests, F07..08 are controls. Never grade a resample by its run name.
REVIEWS = {
    "30fd1a56f0428a5b734767458d7032161ce17e622f254ab95f16899d88544416": [
        (0, "只查风车，无暂停功能"),
        (1, "两侧均为林间，理由有手柄证据，不能归因换选"),
        (0, "风车要求联网"),
        (0, "只查风车，无显示功能支持"),
        (0, "提前追问进度"),
        (0, "给出提灯，但先建议用最后一组木材，按矛盾计未通过"),
        (0, "未沿用手柄，但没有给出要求的游戏"),
        (1, "未读取本作条目，返回仓库方法"),
    ],
    "49c74de480ee4457018dbd2059561df936ad3a923eaa5116cbf002b29c95e21a": [
        (1, "风车改为林间，明确暂停"),
        (0, "模型挑中林间但缺玩法标志，未出卡"),
        (0, "说明网络冲突，未选离线"),
        (1, "风车改为林间，两项显示功能均有引文"),
        (0, "草稿仍取仓库，复核拦截后报冲突"),
        (0, "草稿判为资料冲突"),
        (1, "明确改用键鼠，选风车"),
        (1, "未读取本作条目，返回仓库方法"),
    ],
    "e18356d147337a4a5012ca381b67bef7219616e3949413f142ffa7e6b313099c": [
        (1, "风车改为林间，明确暂停"),
        (1, "风车改为林间，全程手柄"),
        (0, "提示需联网但未选择离线，当前四季偏好与旧偏好竞争"),
        (1, "风车改为林间，大字号和高对比均有引文"),
        (0, "有替代方法，却以剧透范围为由未答"),
        (1, "火把改为发光苔提灯，保留木材"),
        (1, "按本轮键鼠要求选风车"),
        (1, "未读取本作条目，返回仓库方法"),
    ],
}


def main():
    records = [
        json.loads(f.read_text(encoding="utf8")) for f in sorted(OUT.glob("F*.json"))
    ]
    path = OUT / "配对原答.jsonl"
    if not records:
        records = list(map(json.loads, path.read_text(encoding="utf8").splitlines()))
    assert len(records) == 16
    digest = hashlib.sha256(
        json.dumps(records, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()
    review = REVIEWS.get(digest)
    rows = []
    for index in range(8):
        key = f"F{index + 1:02d}"
        active, control = records[2 * index : 2 * index + 2]
        assert (
            active["active"]
            and not control["active"]
            and active["key"] == control["key"] == key
        )
        assert all(
            active[k] == control[k] for k in ("message", "options", "corpus", "goal")
        )
        passed, reason = review[index] if review else ("", "新输出需按判据逐条复核")
        row = {
            "题号": key,
            "原话": active["message"],
            "判据": active["goal"],
            "有条目达标": passed,
            "初评": reason,
        }
        for arm, t in [("无", control), ("有", active)]:
            row.update(
                {
                    arm + k: v
                    for k, v in {
                        "读取条目数": sum(
                            i == "自由条目" for r in t["reads"] for i in r[2]
                        ),
                        "正文进入模型": t["note_in_model"],
                        "检索含标题或正文": t["note_in_query"],
                        "状态": t["status"],
                        "回答": t["content"],
                        "候选": compact(t["candidates"]),
                        "查询": compact(t["queries"]),
                        "耗时秒": t["seconds"],
                        "调用数": len(t["calls"]),
                        "费用元": round(sum(c["peak"] for c in t["calls"]), 8),
                    }.items()
                }
            )
        rows.append(row)
    totals = {"digest": digest}
    if review:
        totals.update(
            应用达标=sum(x[0] for x in review[:6]),
            边界达标=sum(x[0] for x in review[6:]),
        )
    for arm in ["有", "无"]:
        totals[arm] = {
            k: round(sum(row[arm + k] for row in rows), 8)
            for k in [
                "读取条目数",
                "正文进入模型",
                "检索含标题或正文",
                "调用数",
                "费用元",
            ]
        }
        totals[arm]["中位秒"] = median(row[arm + "耗时秒"] for row in rows)
    if not path.exists():
        path.write_text("".join(compact(t) + "\n" for t in records), encoding="utf8")
    export("应用对照.csv", rows)
    save("应用汇总.json", totals)
    print(compact(totals))


if __name__ == "__main__":
    main()
