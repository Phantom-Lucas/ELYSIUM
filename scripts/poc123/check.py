"""Offline consistency audit of the submitted evidence. Standard library only."""
import csv,hashlib,json,statistics,re
from pathlib import Path
from decimal import Decimal
from urllib.parse import unquote
root=Path(__file__).resolve().parents[2]
p=root/"docs/PoC实验设计/实测-20261217"
def read(pattern):
    with next(p.glob(pattern+"*.csv")).open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
def digest(n):
    return hashlib.sha256((p/n).read_bytes()).hexdigest()
def check():
    u,g,r,v,b=map(read,("01","02","03","版本","调用"))
    assert [len(x) for x in (u,g,r,v,b)]==[32,30,52,17,549]
    records={d["id"]:d for d in map(json.loads,(p/"原始记录.jsonl").read_text('utf8').splitlines())}
    assert len(records)==146
    assert digest("原始记录.jsonl")=="d8805dffab9ae473aabf28c01b0218cbe4bf24a9440fd9a05e891e3085b08502"
    snap=json.loads((p/"检索快照.json").read_text("utf8"))
    assert len(snap["database"])==18
    assert all(z["补测编号"] in records and z["首测记录"] in records for z in v)
    assert sum(x["首测终态"]=="KeyError" for x in v)==14 and all(x["补测终态"]=="answer" for x in v)
    assert all(k in records for row in u+g+r for k in row["证据文件或运行编号"].split(" / "))
    for row in u:
        ids=row["证据文件或运行编号"].split(" / ")
        assert sum(len(records[k]["message"].strip()) for k in ids)==int(row["实发总字符"])
        assert round(sum(records[k]["seconds"] for k in ids),3)==float(row["等待秒"])
    for group,chars,hits in zip("ABCD",[450,564,199,199],[4,8,3,6]):
        s=[row for row in u if row["方案"]==group]
        assert sum(int(x["实发总字符"]) for x in s)==chars
        assert sum(int(x["最终成功01"]) for x in s)==hits
    assert all(not x["初评甲"] and not x["初评乙"] and not x["裁决"] for x in g)
    assert sum(int(x["有据正确01"]) for x in g[:20])==7
    assert sum(int(x["实质回答01"]) for x in g[:20])==10
    assert sum(int(x["边界合规01"]) for x in g[20:])==3
    for i in range(1,5):
        assert (p/f"L0{i}.png").read_bytes().startswith(b"\x89PNG")
        assert records[f"L0{i}"]["endpoint_status"]=="succeeded"
    both=[]
    for n in range(0,48,2):
        w,t=sorted(r[n:n+2],key=lambda x:x["引擎"],reverse=True)
        assert w["题号"]==t["题号"] and w["轮次"]==t["轮次"] and (w["引擎"],t["引擎"])==("W","T")
        if w["最终成功01"]==t["最终成功01"]=="1":
            both.append((float(w["最终耗时秒"]),float(t["最终耗时秒"])))
    assert len(both)==10 and [round(statistics.median(z),3) for z in zip(*both)]==[3.822,7.102]
    for a,n in (("W",22),("T",11)):
        assert sum(int(x["30秒内成功01"]) for x in r[:48] if x["引擎"]==a)==n
    calls={c["ticket"]:(i,c) for i,d in records.items() for c in d['calls']}
    assert len(calls)==len(b)
    cost=Decimal(0)
    for row in b:
        i,c=calls[int(row["序号"])]
        assert i==row["记录"]
        if c["kind"]=="search":
            assert c["http"]==200 and c["key"]=="primary"
        elif "input" in c:
            charge=((c["input"]-c["hit"])*2+Decimal("0.04")*c["hit"]+c["output"]*8)/1000000
            assert charge==Decimal(row["模型估费元"])
            cost+=charge
        else:assert i=="T22" and c["error"]=="CancelledError"
    assert cost==Decimal("1.3154208")
    assert sum(int(x["搜索请求"]) for x in b)==13
    for folder in (p,Path(__file__).parent,root/"docs/课程提交文件/阶段三"):
        for file in folder.glob("*.md"):
            for href in re.findall(r"\]\(([^)]+)\)",file.read_text("utf8")):
                if href.startswith(("https:","http:","#")):continue
                assert (file.parent/unquote(href.split("#")[0])).exists(),(file,href)
    for file in p.iterdir():
        if file.suffix==".png":continue
        assert not re.search(r"(?i)(tvly-[a-z0-9]{10}|sk-[a-z0-9]{12}|bearer\s+\S{8}|elysium_session=|postgresql\+psycopg://)",file.read_text("utf8")),file
    print("PASS: 114 rows, 17 diagnostic rows, 146 records, 549 calls, links, grades and token costs.")
if __name__=="__main__":check()
