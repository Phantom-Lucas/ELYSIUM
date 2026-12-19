"""Build an offline, self-contained record viewer from the published CSV and JSONL."""
import csv,json
from pathlib import Path
folder=Path(__file__).resolve().parents[2]/"docs/PoC实验设计/实测-20261217"
def read(key):
    with next(folder.glob(key+"*.csv")).open(encoding="utf-8-sig",newline="") as f:return list(csv.DictReader(f))
raw={d["id"]:d for d in map(json.loads,(folder/"原始记录.jsonl").read_text('utf8').splitlines())}
def turn(id):
    d=raw[id]
    r=d.get("result",{})
    parts=[r.get('content','')]
    for c in r.get('candidates',[]):
        parts.append(c["title"]+"  ·  "+str(c.get("fit") or "推荐")+"\n"+c["reason"]+"\n"+"\n".join(str(v) for v in (c.get("card_copy") or {}).values() if v))
    if not r:parts=[d["status"]+" · 此次没有用户可用的回答"]
    return [id,d["message"],"\n\n".join(parts),d["seconds"],len([c for c in d["calls"] if c["kind"]=="llm"])]
rows=[]
for key in ("01","02","03","版本"):
    for r in read(key):
        q=r['题号']
        ids=r.get("证据文件或运行编号",r.get("补测编号")).split(" / ")
        note=r.get("结论或未验证原因") or r.get("初步观察")
        if key=="03":note=r['含证据要点或遗漏']
        ok=r.get("最终成功01") if key!="02" else (r["有据正确01"] or r['边界合规01'])
        tag=str(int(key)) if key!="版本" else "V"
        if q.startswith("L"):tag="L"
        rows.append([tag,q,ok,note,[turn(i) for i in ids]])
assert len(rows)==131
data=json.dumps(rows,ensure_ascii=False,separators=(",",":")).replace("<","\\u003c")
page=r"""<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>ELYSIUM｜PoC 实测与回答核查</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f5f5f0;color:#172d30;font:15px/1.65 system-ui,"Microsoft YaHei",sans-serif;font-variant-numeric:tabular-nums}
main{max-width:1170px;margin:auto;padding:32px}header{background:#103638;color:#f5f6ef}
header main{padding-block:28px 38px}.meta{letter-spacing:.13em;font-size:12px;color:#98d6c5}h1{margin:.45em 0 .16em;font-size:clamp(26px,4vw,42px);line-height:1.25;font-weight:650}
header p{margin:12px 0 0;color:#d0e7df}h2{font-size:21px;line-height:1.35;margin:0 0 18px}small,.muted{color:#4f6565}
.grid{display:grid;grid-template-columns:repeat(3,1fr);gap:16px}article,section{border:1px solid #d6deda;background:white;border-radius:13px;padding:22px}
.label{font-weight:bold;font-size:12px;letter-spacing:.12em;color:#187267;margin-bottom:10px}.big{font-size:34px;font-weight:640;line-height:1.1;display:inline-block;margin-bottom:6px}
.b{display:grid;grid-template-columns:70px 1fr 51px;gap:7px;align-items:center;font-size:13px;margin:13px 0}.b strong{text-align:right}
.track{height:12px;background:#eef1ee;border-radius:3px}.track div{height:100%;background:#127567;border-radius:3px}
.track .other{background:#597389}.track .warn{background:#ad562b}article p{margin:16px 0 0;font-size:14px}section{margin-top:18px}
.duo{display:flex;justify-content:space-between;align-items:center;gap:12px;flex-wrap:wrap}button,input{font:inherit;padding:8px 13px;border:1px solid #cad4ce;background:white;border-radius:7px;color:#173b3b}
button{cursor:pointer}button[aria-pressed=true]{background:#174f4b;color:white}button:hover{border-color:#197363}
nav{display:flex;gap:6px;flex-wrap:wrap}input{min-width:210px;max-width:100%}summary{cursor:pointer;display:grid;grid-template-columns:155px 76px 1fr 76px;gap:12px;align-items:baseline;padding:13px 4px}
summary:hover,details[open] summary{background:#f3f7f4}summary strong{font-size:14px}summary strong:before{content:"＋ ";color:#187267}details[open] summary strong:before{content:"− "}
summary span:last-child{text-align:right}details{border-top:1px solid #dce2dd}
.pass{color:#117264}.fail{color:#a14620}.turn{margin:12px 8px 20px;border-left:3px solid #71a79c;padding:0 0 0 16px;white-space:pre-wrap;overflow-wrap:anywhere}
.turn b{display:block;color:#275658;margin-bottom:7px}.turn div{margin:9px 0 6px;font-weight:600}
#count{font-size:13px;margin:15px 0}footer{font-size:13px;margin-top:20px;color:#506768}
@media(max-width:900px){.grid{grid-template-columns:1fr}main{padding:16px}section{padding:14px}summary{grid-template-columns:1fr 76px 74px}summary span:nth-child(3){grid-row:2;grid-column:1/-1}summary span:last-child{grid-column:3;grid-row:1}}
@media print{nav,input{display:none}.grid{grid-template-columns:repeat(3,1fr)}article,details{break-inside:avoid}*{print-color-adjust:exact}main{padding:10px}}
</style>
<header><main><div class="meta">ELYSIUM &nbsp; / &nbsp; 阶段三 &nbsp; · &nbsp; 2026.12.17 &nbsp; · &nbsp; bf29dc7</div>
<h1>少写了多少，答对了几题？</h1>
<p>114 行正式记录　·　17 条隔离补测另列　·　AI 初评，待双人复核</p></main></header>
<main><div class="grid">
<article><div class="label">01　玩家画像</div><h2>用户需要输入的字符</h2><div class="big">−64.7%</div>　<small>仅计实发正文</small>
<div id="inputs"></div><p>按严格首选计分，B 完成 8/8，D 完成 6/8。两次仅给备选。计入建档后仍省 290 字。</p></article>
<article><div class="label">02　攻略核验</div><h2>有据且正确的回答</h2><div class="big">7 / 20</div>　<small>目标 18 题</small>
<div id="guide"></div><p>指定版本的 17 题中，14 题发生异常。补测均能返回，VG12 却增加了错误材料。</p></article>
<article><div class="label">03　编排对照</div><h2>同题同轮的任务完成数</h2><div class="big">22 : 11</div>　<small>每种引擎各 24 次</small>
<div id="compare"></div><p>10 对同时通过，耗时中位数 W 为 3.82 秒、T 为 7.10 秒。8 次技术中断计入 T 的分母。</p></article>
</div>
<section><h2>翻阅逐题结果</h2>
<p class="muted">点开记录查看输入、回答和模型请求数。U 为四组画像对照，G 为攻略题，W 为预定义工作流，T 为工具调用，L 为网页实测，V 为补测。时间含同一行的多轮等待。</p>
<div class="duo"><nav id="tabs"></nav><input type="search" aria-label="搜索题号或内容" placeholder="输入题号或关键词"></div>
<div id="count" class="muted" role="status"></div><div id="list"></div></section>
<footer>固定资料回放和网页实测分开统计。补测只展示观察，未计入正式成绩。模型估费、完整引用与复核栏见同目录 CSV 和 JSONL。页面可离线使用。</footer>
</main>
<script>
const data=DATASET;
const el=(t,txt,cls='')=>{let e=document.createElement(t);e.textContent=txt;e.className=cls;return e}
function bars(id,vals){for(let [name,x,total,cls,label] of vals){
 let row=el('div','','b'),bg=el('div','','track'),v=el('div','',cls);
 v.style.width=x/total*100+'%';bg.append(v);row.append(el('span',name),bg,el('strong',label||String(x)));document.getElementById(id).append(row)}}
bars('inputs',[['B 完整',564,564,'other'],['D 短问',199,564],['D 含建档',274,564]])
bars('guide',[['实质回答',10,20,'other','10/20'],['有据正确',7,20,'warn','7/20'],['边界合规',3,10,'warn','3/10']])
bars('compare',[['W 工作流',22,24,'','22/24'],['T 工具',11,24,'other','11/24'],['双方成功',10,24,'','10/24']])
let f='*';let search=document.querySelector('input'),tabs=document.querySelector('nav');
function render(){let list=document.getElementById('list');list.replaceChildren();
 for(let b of tabs.children)b.setAttribute('aria-pressed',String(b.dataset.sel===f));
 for(let row of data){let [tag,q,ok,note,turns]=row;
 if(f==='!'?ok!=='0':f!=='*'&&f!==tag)continue;
 if(!JSON.stringify(row).toLowerCase().includes(search.value.trim().toLowerCase()))continue;
 let d=el('details',''),s=el('summary','');d.append(s);
 let id=turns[0][0],sum=turns.reduce((a,b)=>a+b[3],0);
 s.append(el('strong',q===id||id.startsWith(q)?id:q+' · '+id),el('span',ok==='1'?'通过':ok==='0'?'未通过':'补测',ok==='1'?'pass':ok==='0'?'fail':'muted'),el('span',note),el('span',sum.toFixed(2)+' s','muted'));
 for(let [k,input,out,secs,n] of turns){let t=el('div','','turn');t.append(el('b',k+'　'+secs.toFixed(3)+' 秒　·　模型请求 '+n+' 次'),el('div',input),el('span',out));d.append(t)} list.append(d)}
 document.getElementById('count').textContent='当前显示 '+list.children.length+' 条记录'}
for(let [id,title] of [['*','全部'],['1','画像'],['2','攻略'],['3','编排'],['L','网页'],['V','补测'],['!','只看未通过']]){
 let b=el('button',title);b.dataset.sel=id;b.onclick=()=>{f=id;render()};tabs.append(b)}
search.oninput=render;render()
</script></html>"""
(folder/"结果看板.html").write_text(page.replace("DATASET",data),encoding="utf8")
