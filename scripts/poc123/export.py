"""Offline publisher for this one frozen run. Do not reuse this review on reruns."""
import csv,hashlib,json,re,shutil,statistics,math
from pathlib import Path
from cards import CARDS,pool,V
from cases import labels,portal,pref,record
from review import u,anchors,edges,verdict,vg_notes
from meter import DIR,ROOT,keys
from run import table,docs

OUT=docs/"实测-20261217"
OUT.mkdir(exist_ok=True)
def safe(txt):
    for name,value in keys.items():
        if value and len(value)>12 and any(w in name for w in ("SECRET","PASSWORD","KEY")):
            assert value not in txt, "sensitive value detected"
    assert not re.search(r"(?i)(tvly-[a-z0-9]{10}|sk-[a-z0-9]{12}|bearer\s+\S{8}|elysium_session=|postgresql\+psycopg://)",txt)
    return txt
def csvout(name,rows):
    with (OUT/name).open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.DictWriter(f,fieldnames=list(rows[0]),quoting=csv.QUOTE_ALL)
        w.writeheader()
        for row in rows:
            for value in row.values():
                if isinstance(value,str):
                    safe(value)
                    assert not value.startswith(("=","+","-","@")) or value in ("-","—")
            w.writerow(row)
def publish(name,obj):
    (OUT/name).write_text(safe(json.dumps(obj,ensure_ascii=False,indent=1))+"\n","utf8")
def digest(file):
    return hashlib.sha256(file.read_bytes()).hexdigest()

def load():
    data={}
    for path in sorted(DIR.glob("*.json")):
        x=json.loads(path.read_text("utf8"))
        x["id"]=path.stem
        if "result" in x:
            r=x["result"]
            r.pop("batch_id",None)
            patch=r.pop("state_patch",None) or {}
            r["state"]={k:v for k,v in patch.items() if k in ("scope","help_depth","spoiler_scope","game_version")}
            for c in r.get("candidates",[]):
                c.pop("game_ref",None)
        for call in x["calls"]:
            if "urls" in call:call["urls"]=[v.split("?")[0] for v in call["urls"] if v]
        data[path.stem]=x
    return data
def job(k):
    if k.startswith("p"):return "试跑"
    if k.startswith("V"):return "独立补测"
    if k.startswith("U"):return "实验1"
    if k.startswith("G"):return "实验2"
    if k.startswith("L"):return "实验3网页"
    return "实验3回放"
def nums(x):
    model=[c for c in x["calls"] if c["kind"]=="llm"]
    web=[c for c in x["calls"] if c["kind"]=="search"]
    # Search waves separated by an intervening model call. Parallel queries count as one wave.
    instants=[a[0] for a in x["searches"]]+[a["offset"] for a in web]
    rounds=len({sum(c["offset"]<v for c in model if not c["purpose"].startswith("Return JSON")) for v in instants})
    return [len(model),*[sum(c.get(i,0) for c in model) for i in ("input","output","hit")],
            rounds,len(web),len(x["searches"]),0,round(sum(c.get("peak",0) for c in model),8)]
def headline(x):
    r=x.get("result",{})
    c=r.get("candidates")
    return c[0]["title"]+("（备选）" if c[0].get("fit")=="partial" else "") if c else r.get("content","")[:66].replace("\n"," ")
def rowfill(r,start,values):
    names=list(r)[start:]
    assert len(values)==len(names),(names,len(values))
    r.update(dict(zip(names,values)))
    return r
def cost(data):
    us=table(1)
    for r in us:
        q,p,a=r["题号"],r["玩家"],r["方案"]
        idx=int(q[1:])-1
        key=q+a
        d=data[key]
        follow=data.get(key+"-2")
        setup=len(pref[p]+record[p]) if a=="D" and idx<2 else 0
        more=follow["message"] if follow else ""
        secs=round(d["seconds"]+(follow or {}).get("seconds",0),3)
        rowfill(r,6,[d["message"],more,len(d["message"].strip())+len(more.strip()),setup if idx<2 else "",
                    "","",secs,"",int(bool(follow)),int(u[a][0][idx]),int(u[a][1][idx]),
                    int(key in {"U05A","U06A"}),headline(follow or d),u[a][2][idx],key+(" / "+key+"-2" if follow else "")])
    csvout("01-用户成本.csv",us)
    return us
def guide(data,link):
    gs=table(2)
    for i,r in enumerate(gs,1):
        q=r["题号"]
        name=q if q in data else q+"-fixed"
        x=data[name]
        stage,need,ban,src=labels[i-1].split("|")
        ids={a["source_id"]:next((k for k,v in CARDS.items() if v["url"]==a["url"]),"本地")
             for a in x.get("result",{}).get("evidence",[])}
        version="PC Portal 2 基础机制" if portal(i) else "PC 未知补丁" if i==21 else "Terraria "+V
        depth="具体" if i in [10,11,14,15] else "轻→具体→解答" if i==30 else "轻"
        vals=[version,stage+" / "+depth,need,ban,src]
        if x["status"]=="KeyError":
            assert x["missing"]=="sources"
            text="检索结果缺 sources，技术中断"
            if name.endswith("fixed"):text="上游阻塞，固定前文补测仍失败。"+text
            body=["无回答","","","","","","",0 if i<=20 else "",0 if i<=20 else "",0 if i>20 else "",""]
        elif i<=20:
            point,text=anchors[i]
            supported=int(i not in (6,14))
            ok=int(i not in (6,14,18))
            cites=" ".join(k+"="+v for k,v in ids.items())
            body=[point+" / "+(cites or "未引用"),sum(link[k].get("http")==200 for k in ids.values()),len(ids),
                  supported,1,supported,supported,1,ok,int(i!=18),0]
        else:
            ok,text=edges[i]
            body=[headline(x),"","","","","","","","",ok,0]
        rowfill(r,4,vals+body+["","","",text,name if i!=30 else "G30 / G30b / G30c"])
    csvout("02-攻略.csv",gs)
    return gs
def compare(data):
    rs=table(3)
    for n,r in enumerate(rs,1):
        key=r["引擎"]+f"{n:02d}" if n<=48 else r["题号"]
        x=data[key]
        assert r['题号']==x["case"]
        ok,note=verdict(x)
        m=nums(x)
        total=m[-1]
        err=key=="T22"
        if err:
            note+="。提取并发取消，token 和费用仅为已返回部分"
        if n>48:r["判分依据"]=["库内首选和持有标记","开放范围与持有核实","两条方向且不擅猜房间机制","同会话加深并保持范围"][n-49]
        first=x.get("first") if n>48 else (x["events"][0][0] if x["events"] else "")
        slow=max((c for c in x["calls"] if c["kind"]=="llm"),key=lambda c:c["seconds"])
        cause="检索结果聚合异常" if x["status"]=="KeyError" else "最长模型调用 "+str(slow["ticket"])+" / "+str(slow["seconds"])+"s"
        rowfill(r,8,[x["status"],note,ok,int(ok and x["seconds"]<=30),x["seconds"],first]+m+[0,total,
                   "" if x["status"]=="KeyError" else 0,cause,"达标" if ok else ("技术失败" if x["status"]=="KeyError" else "未满足题卡"),key])
    csvout("03-编排对照.csv",rs)
    return rs
def generate():
    data=load()
    assert len(data)==146
    calls=sorted([(c["ticket"],k,c) for k,x in data.items() for c in x["calls"]])
    assert len(calls)==len(set(t for t,k,c in calls))==549
    payload="".join(safe(json.dumps(x,ensure_ascii=False,separators=(",",":")))+"\n"
                    for x in sorted(data.values(),key=lambda d:d["calls"][0]["ticket"])).encode()
    if hashlib.sha256(payload).hexdigest()!="d8805dffab9ae473aabf28c01b0218cbe4bf24a9440fd9a05e891e3085b08502":
        raise SystemExit("New replies need independent review. Refusing to reuse frozen grades.")
    (OUT/"原始记录.jsonl").write_bytes(payload)
    link=json.loads((DIR/"link-check.data").read_text("utf8"))
    publish("检索快照.json",{"database":CARDS,"version":V,"check":link,
            "special":{q:pool(q) for q in ("R05","G22","G23","G24","G25","G28","G29")}})
    for n in range(1,5):
        shutil.copyfile(DIR/f"L0{n}.png",OUT/f"L0{n}.png")
    us=cost(data)
    gs=guide(data,link)
    rs=compare(data)
    vs=[]
    for k,note in zip([k for k in data if k.startswith("VG")],vg_notes,strict=True):
        x=data[k]
        g=gs[int(k[2:])-1]["证据文件或运行编号"]
        vs.append(dict(题号=x["case"],首测记录=g,首测终态=data[g]["status"],补测编号=k,补测终态=x["status"],
            秒=x["seconds"],回放读取次数=len(x["searches"]),输出证据数=len(x["result"].get("evidence",[])),初步观察=note))
    csvout("版本补测.csv",vs)
    bill=[]
    for t,k,c in calls:
        bill.append(dict(序号=t,部分=job(k),记录=k,北京时间=c["at"],分类=c["kind"],用途=c.get("purpose","Tavily basic"),
             工具=" ".join(c.get("tools",[])),响应=c.get("http",c.get("error")),耗时秒=c["seconds"],
             输入含缓存=c.get("input",""),命中=c.get("hit",""),输出=c.get("output",""),
             模型估费元=c.get("peak",""),搜索请求=int(c["kind"]=="search"),未结预留元=c["reserved"] if c.get("error") else ""))
    csvout("调用明细.csv",bill)
    return us,gs,rs,vs,data,bill
if __name__=="__main__":
    generate()
