"""Process-local instrumentation, shared persistent cap. Never log headers or credentials."""
import json
import sqlite3
from contextvars import ContextVar
from datetime import datetime, timezone, timedelta
from pathlib import Path
from time import perf_counter
import os
import httpx
import httpx2
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
DIR = ROOT / "runtime" / "poc123"
DIR.mkdir(parents=True, exist_ok=True)
DB = DIR / "ledger.db"
BJT = timezone(timedelta(hours=8))
trace = ContextVar("trace")
SEND = httpx.AsyncClient.send
SEND2 = httpx2.AsyncClient.send
keys = dotenv_values(ROOT / ".env")
cap = 30.0
with sqlite3.connect(DB) as con:
    con.execute("CREATE TABLE IF NOT EXISTS calls(label TEXT, kind TEXT, ceiling REAL, settled INTEGER)")
    con.execute("CREATE TABLE IF NOT EXISTS info(k TEXT PRIMARY KEY, v TEXT)")

def balance():
    with httpx.Client(timeout=10, trust_env=False) as client:
        res = client.get("https://api.deepseek.com/user/balance",headers={
            "Authorization":"Bearer "+keys["RECOMMENDATION_MODEL_API_KEY"]})
        res.raise_for_status()
        return next(i['total_balance'] for i in res.json()['balance_infos'] if i['currency']=='CNY')

def quota(key):
    with httpx.Client(timeout=10,trust_env=False) as client:
        res = client.get("https://api.tavily.com/usage",headers={"Authorization":"Bearer "+keys[key]})
        res.raise_for_status()
        b = res.json()
        a = b["account"]
        remaining = a["plan_limit"]-a["plan_usage"]
        if b["key"].get("limit") is not None:
            remaining = min(remaining,b["key"]["limit"]-b["key"]["usage"])
        return remaining, a.get('paygo_usage')

def initialize():
    with sqlite3.connect(DB) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT v FROM info WHERE k='before'").fetchone():
            primary,secondary = quota('TAVILY_API_KEY'),quota('TAVILY_API_KEY_BACKUP')
            db.executemany("INSERT INTO info VALUES (?,?)",[
                ('before',balance()),('primary',str(primary[0])),('backup',str(secondary[0]))])
    httpx.AsyncClient.send=watch
    httpx2.AsyncClient.send=watch

def reserve(label,kind,amount):
    with sqlite3.connect(DB) as db:
        db.execute("BEGIN IMMEDIATE")
        used = db.execute("SELECT coalesce(sum(ceiling),0) FROM calls").fetchone()[0]
        if used + amount > cap:
            raise SystemExit("BUDGET STOP")
        return db.execute("INSERT INTO calls VALUES (?,?,?,0)",(label,kind,amount)).lastrowid

def mark(i,cost):
    with sqlite3.connect(DB) as db:
        db.execute("UPDATE calls SET ceiling=?,settled=1 WHERE rowid=?",(cost,i))

def tally(u):
    i = u["prompt_tokens"]
    h = u.get("prompt_cache_hit_tokens", (u.get("prompt_tokens_details") or {}).get("cached_tokens",0))
    o = u["completion_tokens"]
    return dict(input=i,hit=h,output=o,peak=round((2*(i-h)+.04*h+8*o)/1e6,8))

def start(kind):
    t=trace.get()
    entry=dict(kind=kind,at=datetime.now(BJT).isoformat(timespec="milliseconds"),
               offset=round(perf_counter()-t["start"],3))
    t["calls"].append(entry)
    return entry

async def watch(client,request,**kwargs):
    dispatch=SEND2 if isinstance(client,httpx2.AsyncClient) else SEND
    host=request.url.host
    if host not in ("api.deepseek.com","api.tavily.com") or request.method!="POST":
        return await dispatch(client,request,**kwargs)
    payload=json.loads(request.content)
    search=host=="api.tavily.com"
    label=trace.get()["id"]
    d=start("search" if search else "llm")
    if search:
        assert payload["search_depth"]=="basic" and request.url.path=="/search"
        k="TAVILY_API_KEY"
        with sqlite3.connect(DB) as db:
            db.execute("BEGIN IMMEDIATE")
            n=db.execute("SELECT count(*) FROM calls WHERE kind='search'").fetchone()[0]
            available=int(db.execute("SELECT v FROM info WHERE k='primary'").fetchone()[0])
        if n>=available:
            remaining,_=quota(k)
            if remaining<=0:
                k="TAVILY_API_KEY_BACKUP"
                if quota(k)[0]<=0:
                    raise SystemExit("No included Tavily credits")
        request.headers["Authorization"]="Bearer "+keys[k]
        d.update(query=payload["query"],key="backup" if k.endswith("BACKUP") else "primary")
        limit=.064
    else:
        assert request.url.path.endswith("/chat/completions") and payload["model"]=="deepseek-flash"
        ceiling=payload.get('max_tokens') or payload.get('max_completion_tokens') or 65536
        limit=((len(request.content)+8192)*2+8*ceiling)/1e6
        msg=payload["messages"][0]
        d.update(purpose=str(msg["content"])[:36] if msg["role"]=="system" else "通用对话",
                 max_tokens=ceiling,stream=bool(payload.get("stream")))
    idx=reserve(label,d['kind'],limit)
    d.update(ticket=idx,reserved=round(limit,8))
    t=perf_counter()
    try:
        res=await dispatch(client,request,**kwargs)
        d["http"]=res.status_code
        if not res.is_success:
            return res
        raw=await res.aread()
        if search:
            d["urls"]=[v.get("url") for v in res.json().get("results",[])]
            mark(idx,.064)
        else:
            if d['stream']:
                rows=[json.loads(row[6:]) for row in raw.splitlines()
                      if row.startswith(b"data: {")]
            else:
                rows=[res.json()]
            usage=next((r["usage"] for r in reversed(rows) if r.get("usage")),None)
            if usage:
                d.update(**tally(usage))
                mark(idx,d["peak"])
            d["model"]=rows[0].get("model")
            if d["purpose"].startswith("Plan evidence"):
                try:
                    d["public_queries"]=json.loads(rows[0]["choices"][0]["message"]["content"]).get("queries")
                except (ValueError,KeyError,TypeError,AttributeError):
                    pass
            d["tools"]=[x['function']['name'] for r in rows for c in r.get('choices',[])
                        for x in (c.get('message') or c.get('delta') or {}).get('tool_calls',[])
                        if (x.get('function') or {}).get('name')]
        return res
    except BaseException as exc:
        d["error"]=type(exc).__name__
        raise
    finally:
        d["seconds"]=round(perf_counter()-t,3)

def audit():
    from decimal import Decimal
    with sqlite3.connect(DB) as db:
        info=dict(db.execute('SELECT k,v FROM info'))
        print(db.execute("SELECT kind,settled,count(*),round(sum(ceiling),6) FROM calls GROUP BY kind,settled").fetchall())
        if info:
            print('CNY difference',Decimal(info['before'])-Decimal(balance()))
            for name,key in [('primary','TAVILY_API_KEY'),('backup','TAVILY_API_KEY_BACKUP')]:
                remaining,extra=quota(key)
                print(name,'credits used since baseline',int(info[name])-remaining,'paygo usage',extra)
if __name__=='__main__':
    audit()
