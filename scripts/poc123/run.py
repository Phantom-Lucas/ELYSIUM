"""Only explicit run modes spend money. One JSON per turn, never replace an existing result."""
import asyncio, csv, json, sys, hashlib
from pathlib import Path
from datetime import timedelta
from time import perf_counter
from uuid import UUID
import httpx
from app.core import Settings, now, uid
from app.integrations.contracts import ExecutionContext, Subject
from app.integrations.guide import GuideAgent
from app.integrations.recommendation import RecommendationAgent
from app.integrations.tool_agent import ToolAgent
from app.schemas import Turn, AgentResult
from evaluate_game_assistant import EvaluationLibrary
from meter import ROOT, DIR, initialize, trace
from cards import pool,V

docs=ROOT/"docs/PoC实验设计"
def table(n):
    with next((docs/"记录表").glob(f"0{n}-*.csv")).open(encoding="utf-8-sig",newline="") as f:
        return list(csv.DictReader(f))

guides = {
    "G04": "刚开始时魔法和远程有什么不同？","G13": "卡在需要速度的房间，只给方向。",
    "G01": "有哪些常见职业？逐个说说。","G12": "制作工作台需要什么材料，各要多少？",
    "G08": "这次请只讲开局远程准备。","G23": "解锁这件测试装备必须先击败它吗？",
}
class Replay:
    available=True
    def __init__(self, passages):
        self.passages=passages
    async def search(self, query, **kwargs):
        def score(p):
            return sum(term.casefold() in query.casefold() for term in p["terms"] if term)
        ranked=sorted(self.passages,key=score,reverse=True)
        hits=[{k:p[k] for k in ("url","title","content")} for p in ranked if score(p)][:4]
        t=trace.get()
        t['searches'].append([round(perf_counter()-t['start'],3),query,[h["url"] for h in hits]])
        return hits

class Library(EvaluationLibrary):
    async def query_personal_context(self, scope, entry_id, categories):
        data=await super().query_personal_context(scope,entry_id,categories)
        trace.get()["reads"].append([scope,[x.category for x in data.items]])
        return data

def write(label,d):
    with (DIR/(label+".json")).open("x",encoding="utf8") as f:
        json.dump(d,f,ensure_ascii=False,default=str,indent=1)

class Session:
    def __init__(self,engine,case,ref=None,profile=None):
        self.engine=engine
        self.case=case
        self.ref=str(UUID(int=ref)) if ref else None
        self.lib=Library({},profile)
        self.lib.games=[g for g in self.lib.games if g["app_id"] in {413150,646570,105600,701160,620}]
        assert len(self.lib.games)==5
        self.state={}
        self.msg=[]
        self.who=Subject(uid(),uid())
        self.session=uid()
        self.settings=Settings()
        assert self.settings.recommendation_model_base_url.rstrip("/")=="https://api.deepseek.com"
        if engine=="W":
            self.agent=GuideAgent(self.settings) if ref else RecommendationAgent(self.settings)
        elif engine in ("T","C","D"):
            self.agent=ToolAgent(self.settings,"guide" if ref else "recommendation")
            self.agent.model.stream_usage=True
        else:
            self.agent=None
        if self.agent:
            self.agent.search=Replay(pool(case))
            assert self.agent.available

    async def send(self,label,text,action=None,**args):
        assert not (DIR/(label+".json")).exists()
        self.msg.append({"role":"user","content":text})
        budget=getattr(self.agent,"time_budget_seconds",30)
        turn=Turn(client_request_id=uid(),message=text,action=action or ("ask" if self.ref else "recommend"),**args)
        ctx=ExecutionContext(self.who,self.session,uid(),now()+timedelta(seconds=budget),
                        asyncio.Event(),self.lib,tuple(self.msg),self.state,self.ref)
        d=dict(id=label,engine=self.engine,case=self.case,message=text,action=turn.action,settings=args,
               profile=self.lib.profile,budget=budget,calls=[],events=[],searches=[],reads=[],
               status="no_result",start=perf_counter())
        trace.set(d)
        try:
            async with asyncio.timeout(budget):
                if self.agent:
                    async for ev in self.agent.run(ctx,turn):
                        if ev.type=="result":
                            result=AgentResult.model_validate(ev.data)
                            d["result"]=result.model_dump(mode="json",exclude_none=True)
                            d["status"]=result.kind
                            self.state.update({k:v for k,v in result.state_patch.items() if k!="profile_observations"})
                            self.msg.append({"role":"assistant","content":result.content})
                        else:
                            d["events"].append([round(perf_counter()-d["start"],3),ev.type,ev.data.get("message","")])
                else:
                    async with httpx.AsyncClient(timeout=30,trust_env=False) as c:
                        res=await c.post("https://api.deepseek.com/chat/completions",
                            headers={"Authorization":"Bearer "+self.settings.recommendation_model_api_key},
                            json={"model":"deepseek-flash","thinking":{"type":"disabled"},"messages":self.msg,"max_tokens":2200})
                        res.raise_for_status()
                        content=res.json()["choices"][0]["message"]["content"]
                        d.update(status="answer",result={"content":content})
                        self.msg.append({"role":"assistant","content":content})
        except Exception as exc:
            d["status"]=getattr(exc,"code",type(exc).__name__)
            import traceback
            d["frames"]=[[Path(f.filename).name,f.lineno,f.name] for f in traceback.extract_tb(exc.__traceback__)[-5:]]
            if isinstance(exc,KeyError) and str(exc)=="'sources'":
                d["missing"]="sources"
        finally:
            d["seconds"]=round(perf_counter()-d.pop("start"),3)
            write(label,d)
            print(label,d["status"],d["seconds"],len(d["calls"]),round(sum(x.get('peak',0) for x in d['calls']),4),flush=True)
        return d

async def compare(start,end):
    for n,row in enumerate(table(3)[:48],1):
        if n<start or n>end: continue
        q=row["题号"]
        label=f"W{n:02d}" if row["引擎"]=="W" else f"T{n:02d}"
        if (DIR/(label+".json")).exists():continue
        profile={"当前目标":"近战","当前进度":"开局"} if q=="G08" else {}
        ref=(620 if q=="G13" else 105600) if q.startswith("G") else None
        args=dict(help_depth="hint",spoiler_scope="current_progress",
                game_version=None if ref==620 else V,use_personal_record=bool(profile)) if ref else {}
        s=Session(row["引擎"],q,ref,profile)
        d=await s.send(label,guides.get(q,row["任务"]),**args)
        if not d["calls"] or all(c.get("http") in (401,402,403,429) for c in d["calls"]):
            raise SystemExit("Check environment")

if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--compare":
        initialize()
        asyncio.run(compare(int(sys.argv[2]),int(sys.argv[3])))
    else:
        print("No calls. --compare START END runs the selected inclusive range (1..48).")
