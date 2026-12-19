import asyncio,sys,json
from run import Session,table,initialize,DIR
from cases import *

def restore(s,d):
    r=d.get("result",{})
    s.msg.extend([{"role":"user","content":d["message"]},{"role":"assistant","content":r.get("content","")}])
    s.state.update({k:v for k,v in r.get("state_patch",{}).items() if k!="profile_observations"})
def get(label):
    return json.loads((DIR/(label+".json")).read_text("utf8"))

def player(r):
    q,a,p=r["题号"],r["方案"],r["玩家"]
    g=q in ("U05","U06")
    profile=({"当前进度":"刚开始探索地表","当前目标":goal[p]} if g else {"玩法偏好":pref[p]}) if a=="D" else {}
    text=r["短题面"]
    if a=="B":text=(record[p] if g else library+pref[p])+text
    args=dict(help_depth="hint",spoiler_scope="current_progress",use_personal_record=True) if g and a in "CD" else {}
    return Session(a,q,105600 if g else None,profile),text,args
async def cost(follow=False):
    if follow:
        from supplements import replies
    for r in table(1):
        label=r["题号"]+r["方案"]
        if follow and label not in replies:continue
        name=label+("-2" if follow else "")
        if (DIR/(name+".json")).exists():continue
        s,text,args=player(r)
        if follow:
            restore(s,get(label))
            text=replies[label]
        await s.send(name,text,**args)

fallback={1:"近战侧重近身攻击，远程用弹药，魔法耗法力，召唤靠仆从。",
          9:"先准备便于移动的战斗场地。",10:"先在空旷处铺一条长平台，便于边移动边躲避。",
          13:"观察落差与速度。",14:"试着改变进入传送门之前的下落高度。",
          30:"留意落差和速度的关系。",31:"换一个更高的起跳点试一试。"}
async def guides(prefix="",selected=None):
    blocked=False
    for n in range(1,33):
        if selected is not None and n not in selected:continue
        i=min(n,30)
        q=f"G{i:02d}"
        name=prefix+q+{31:"b",32:"c"}.get(n,"")
        follow=n in [2,10,11,14,15,31,32]
        if not follow:
            profile={"当前进度":"开局","当前目标":"远程" if i==7 else "近战"} if i in (7,8) else {}
            s=Session("T",q,620 if portal(i) else 105600,profile)
            s.state.update(settings(i))
            blocked=False
        s.case=q
        if blocked:name+="-fixed"
        action="deepen" if n in (10,14,31,32) else "feedback" if n in (11,15) else "ask"
        text=inputs[n-1] if n<=30 else MORE
        if (DIR/(name+".json")).exists():
            d=get(name)
            restore(s,d)
        else:
            d=await s.send(name,text,action=action,**({} if follow else settings(n)))
        if n in fallback and d["status"]!="answer":
            blocked=True
            if s.msg[-1]["role"]=="assistant":s.msg.pop()
            s.msg.append({"role":"assistant","content":fallback[n]})
            s.state.update(last_guide_reply_without_profile=fallback[n],
                           help_depth="detailed" if n in (10,14,31) else "hint")
async def main(mode):
    if mode in ("--main","--profiles"):await cost()
    if mode in ("--main","--guides"):await guides()
    if mode=="--supplement":await cost(True)

if __name__=="__main__" and sys.argv[1:] in (["--main"],["--profiles"],["--guides"],["--supplement"]):
    initialize()
    asyncio.run(main(sys.argv[1]))
