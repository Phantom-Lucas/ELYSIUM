"""Build the offline side-by-side reader from the two published batches."""
from html import escape

from retest_report import AFTER, BEFORE, answers, csvrows, original


def display(x):
    r = x.get("result", {})
    parts = [r.get("content") or "本次没有可用答复"]
    for c in r.get("candidates", []):
        parts.append(c["title"] + (" · 备选" if c.get("fit") == "partial" else " · 推荐"))
        copy = c.get("card_copy") or {}
        parts.extend(v for v in copy.values() if v)
        if not copy:
            parts.extend([c["reason"], *c.get("limitations", [])])
    info = f'{x["id"]}　{x["status"]}　{x["seconds"]:.2f} 秒'
    return f'<small>{escape(info)}</small><p class="question">{escape(x["message"])}</p>' + "".join(
        f'<p>{escape(v)}</p>' for v in parts)


def panel(title, data, ids, note, outcome=""):
    status = {"0": "未通过", "1": "通过", "": "仅定位问题"}[outcome]
    body = "".join(display(data[i]) for i in ids.split(" / "))
    return (f'<section><h3>{title}<b class="s{outcome}">{status}</b></h3>'
            f'<div class="note">{escape(note)}</div>{body}</section>')


def entries():
    first, second = answers(BEFORE), answers(AFTER)
    third = answers(AFTER, "卡片专项原始记录.jsonl")
    cards = {r["记录"]: r for r in csvrows(AFTER / "卡片专项.csv")}
    diag = {r["题号"]: r for r in csvrows(BEFORE / "版本补测.csv")}
    prior = {k: row["证据文件或运行编号"] for k, _, row, _, _ in original()}
    rows = csvrows(AFTER / "逐题对照.csv")
    for x in csvrows(AFTER / "备选规则.csv"):
        rows.append({"记录": x["记录"], "题号": "备选", "判分依据": x["预期"], "变化": "专项",
                     "复测": x["通过"], "复测说明": x["实际"], "记录索引": x["记录"]})
    for r in rows:
        k = r["记录"]
        primary = k[0]
        delta = r["变化"]
        heading = r["题号"] + " · " + k if k != r["题号"] else k
        msg = second[k]["message"] or r["判分依据"]
        content = ""
        if k in prior:
            content = panel("首测", first, prior[k], r["首测说明"], r["首测"])
        content += panel("完整复测", second, r["记录索引"], r["复测说明"], r["复测"])
        if k in cards:
            content += panel("卡片专项", third, k, cards[k]["判分说明"], cards[k]["卡片专项"])
        appendix = ""
        if k in diag:
            p = panel("诊断补测", first, diag[k]["补测编号"], diag[k]["初步观察"])
            appendix = f"<details><summary>查看正式修复前的诊断答复</summary>{p}</details>"
        if primary in "WT":
            seq = int(k[1:])
            pair = ("W" if primary == "T" else "T") + f"{(seq - 1 ^ 1) + 1:02d}"
            appendix = f'<button data-pair="{pair}">对读同题另一引擎 {pair}</button>'
        yield (f'<article data-group="{primary}" data-state="{delta}" id="{k}"><details>'
               f'<summary><strong>{heading}</strong><span>{escape(msg)}</span><b>{delta}</b></summary>'
               f'<aside>判据　{escape(r["判分依据"])}</aside><div class="pair">{content}</div>'
               f'{appendix}</details></article>')


PAGE = """<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>ELYSIUM · 方案迭代与原答对读</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f5f1;color:#173833;font:16px/1.65 system-ui,"Microsoft YaHei",sans-serif}
header{background:#123933;color:white;padding:30px 5vw}h1{font-size:clamp(24px,4vw,38px);margin:.25em 0}
header small{color:#b4dccf;letter-spacing:2px}header p{margin:0;color:#e2eee9}
main{max-width:1380px;margin:auto;padding:0 4vw 80px}nav{display:flex;align-items:center;flex-wrap:wrap;gap:8px;padding:16px 0}
select,input,button{font:inherit;padding:8px 12px;border:1px solid #bccbc3;background:white;color:inherit;border-radius:8px}
input{flex:1;min-width:160px}button,summary,select{cursor:pointer}summary:hover,button:hover{background:#e9f2ed}
article{background:white;border:1px solid #d6dfda;margin-bottom:10px;border-radius:10px;overflow:hidden}
summary{padding:13px 18px}summary span{display:inline-block;width:calc(100% - 235px);white-space:nowrap;overflow:hidden;vertical-align:bottom;text-overflow:ellipsis}
strong{display:inline-block;width:142px;font-variant-numeric:tabular-nums}b{float:right;font-size:14px;color:#54655e}
[data-state="恢复"] summary b,b.s1{color:#047356}[data-state="回退"] summary b,b.s0{color:#a63420}
aside{background:#f5f6ef;padding:12px 18px}.pair{display:grid;grid-template-columns:repeat(auto-fit,minmax(min(315px,100%),1fr))}
section{padding:15px 20px;overflow-wrap:anywhere;border:1px solid #ebefed}h3{margin:0 0 10px}
section p{white-space:pre-wrap}section small{display:block;color:#536861;margin-top:16px}
.note{background:#e8f4f0;border-radius:6px;padding:10px 12px}.question{font-weight:600;margin:6px 0}
details button{margin:12px 18px}footer{font-size:14px;color:#46635e}
@media(max-width:650px){summary span{display:block;width:100%;white-space:normal}summary b{float:none}}
</style>
<header><small>ELYSIUM　/　PoC　/　2026.12.17</small><h1>同一道题，修复前后怎么答？</h1>
<p>工具调用 Agent 从 11/24 到 18/24　·　原先失败的 13 次中恢复 10 次，另有 3 次回退。工作流从 22/24 到 21/24。</p></header>
<main><nav><select id="group" aria-label="实验分组"><option value="">全部记录</option>
<option value="T" selected>实验 3 · T 工具调用</option><option value="W">实验 3 · W 工作流</option>
<option value="L">实验 3 · 网页</option><option value="U">实验 1 · 玩家画像</option>
<option value="G">实验 2 · 攻略</option><option value="X">备选规则</option></select>
<select id="state" aria-label="变化"><option value="">全部变化</option><option value="failed" selected>首测失败</option>
<option>恢复</option><option>仍未通过</option><option>回退</option><option>保持</option></select>
<input id="q" placeholder="搜索题号、原答或判分依据" aria-label="搜索"><button id="reset">显示全部</button><output></output></nav>
<footer>点击题目展开。颜色与变化按两次完整测试计算。诊断和卡片专项单列。以下为 AI 初评，仍待双人复核。</footer>
<p></p>ENTRIES</main>
<script>
const get=id=>document.getElementById(id), g=get('group'), s=get('state'), q=get('q');
const all=[...document.querySelectorAll('article')];
function update(){
  let shown=0;
  for (const e of all){
    let state=s.value==='failed'?['恢复','仍未通过'].includes(e.dataset.state):!s.value||s.value===e.dataset.state;
    e.hidden=!(state&&(!g.value||g.value===e.dataset.group)&&e.textContent.toLowerCase().includes(q.value.trim().toLowerCase()));
    if (!e.hidden) shown++;
  }
  document.querySelector('output').textContent=shown+' 条';
}
for(const el of [g,s,q])el.oninput=()=>{if(el===g&&g.value==='X')s.value='';update()};
function reset(){g.value=s.value=q.value='';update()}
get('reset').onclick=reset;
for(const b of document.querySelectorAll('[data-pair]'))b.onclick=()=>{
  let other=get(b.dataset.pair), current=b.closest('article');
  reset();for(const e of all)e.hidden=e!==current&&e!==other;
  other.firstElementChild.open=true;document.querySelector('output').textContent='同题 2 条';other.scrollIntoView();
};
update();get('T06').firstElementChild.open=true;
</script></html>"""


if __name__ == "__main__":
    (AFTER / "原答对读.html").write_text(PAGE.replace("ENTRIES", "".join(entries())), encoding="utf8")
