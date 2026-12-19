"""Offline export for the F batch and label-masked review of rendered answers."""

import hashlib
import json
import shutil
import sqlite3
import sys

import workflow3_report as prev

SRC = prev.SRC.parent / "workflow4-20261218"
OUT = prev.DOCS / "四版本对照-20261218"


def freeze():
    import export

    export.DIR = SRC
    rows = export.load()
    assert set(rows) == {f"F3{i:02}" for i in range(1, 25)} | {
        f"L0{i}" for i in range(1, 5)
    }
    code = json.loads(prev.read(SRC / "batch.sha256"))
    with sqlite3.connect(
        f"file:{SRC.parent.as_posix()}/ledger.db?mode=ro", uri=True
    ) as db:
        bills = {
            i: (label, kind, fee, paid)
            for i, label, kind, fee, paid in db.execute(
                "select rowid,* from calls where label like 'F3%'"
            )
        }
    for k, x in rows.items():
        if k.startswith("L"):
            x["id"] = "F3" + k
            if k != "L02":
                assert x["engine"] == "N"
                x["engine"] = "F"
            shutil.copyfile(SRC / (k + ".png"), OUT / (k + ".png"))
        for c in x["calls"]:
            label, kind, fee, paid = bills.pop(c["ticket"])
            assert label == x["id"] and kind == c["kind"]
            assert paid and fee == (c["peak"] if kind == "llm" else 0.064)
    assert not bills
    target = OUT / "原始记录.jsonl"
    raw = export.safe(
        "".join(
            json.dumps(r, ensure_ascii=False, separators=(",", ":")) + "\n"
            for r in rows.values()
        )
    )
    if target.exists():
        assert prev.read(target) == raw
    else:
        target.write_bytes(raw.encode("utf8"))
    print(prev.sha(target))
    code["raw"] = prev.sha(target)
    code["rubric"] = prev.sha(OUT / "评阅口径.md")
    (OUT / "源码指纹.json").write_text(json.dumps(code, indent=2) + "\n", "utf8")


def body(x):
    r = x.get("result", {})
    text = [r.get("content", "")]
    for c in r.get("candidates", []):
        b = c.get("card_copy") or {}
        text.extend(
            [
                c["title"] + ("（备选）" if c.get("fit") == "partial" else "（推荐）"),
                b.get("gameplay"),
                b.get("match") or c["reason"],
                b.get("caution") or next(iter(c["limitations"]), ""),
            ]
        )
    return "\n".join(t for t in text if t)


def shuffled(rows):
    return sorted(
        rows, key=lambda r: hashlib.sha256(("read4|" + r["id"]).encode()).digest()
    )


def masked(lo, hi):
    for i, p in enumerate(prev.dataset()[:24], 1):
        if not lo <= i <= hi:
            continue
        x = json.loads(prev.read(SRC / f"F3{i:02}.json"))
        print(i, x["case"], x["message"])
        for label, row in zip("ABCD", shuffled([a["row"] for a in p["items"]] + [x])):
            print(label, body(row).replace("\n", " / "))


if __name__ == "__main__":
    assert __debug__
    if sys.argv[1:] == ["--freeze"]:
        freeze()
    elif len(sys.argv) == 3:
        masked(*map(int, sys.argv[1:]))
