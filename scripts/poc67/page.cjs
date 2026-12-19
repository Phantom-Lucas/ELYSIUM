const { chromium } = require("playwright");
const fs = require("node:fs");
const { url, cookies } = JSON.parse(fs.readFileSync(0,"utf8"));
(async () => {
  const browser = await chromium.launch({channel:"msedge", headless:true});
  try {
    const page = await browser.newPage();
    page.setDefaultTimeout(15000);
    await page.route("**/*", route => route.request().url().startsWith(url+"/") ? route.continue() : route.abort());
    await page.context().addCookies(Object.entries(cookies).map(([name,value])=>({name,value,url})));
    await page.goto(url);
    const button = name => page.getByRole("button",{name}).first();
    await button("找一款游戏，进入推荐").click();
    await page.getByLabel("推荐需求").fill("今晚想轻松一点");
    const stream = await page.context().newCDPSession(page);
    const frames = [];
    stream.on("Page.screencastFrame", ({data,sessionId}) => {
      stream.send("Page.screencastFrameAck",{sessionId}).catch(()=>{});
      const t = Math.round(performance.now()-start);
      if (t - (frames.at(-1)?.[0] ?? -500) >= 180) frames.push([t,data]);
    });
    const start = performance.now();
    await stream.send("Page.startScreencast",{format:"jpeg",quality:70,maxWidth:960});
    const elapsed = () => Math.round(performance.now()-start)/1000;
    const accepted = page.waitForResponse(r=>r.url().endsWith("/turns") && r.status()===202).then(elapsed);
    await button("开始推荐 ↑").click();
    await button("停止生成").waitFor();
    const times = [elapsed(), await accepted];
    for (const text of ["核对库内候选","核对游玩时长"]) {
      await page.getByText(text,{exact:true}).first().waitFor();
      times.push(elapsed());
    }
    await button("停止生成").waitFor({state:"hidden"});
    const result = page.locator(".el-messages");
    await result.getByText(/Portal 2|Fixture game|Contract test|Fixture result/).first().waitFor({timeout:2000}).catch(async e=>{
      console.error((await result.innerText()).slice(-240)); throw e;
    });
    times.push(elapsed());
    await page.waitForTimeout(450);
    await stream.send("Page.stopScreencast");
    if (process.env.POC_RECORD) {
      const last = await page.screenshot({type:"jpeg",quality:80,fullPage:true});
      frames.push([Math.round(performance.now()-start), last.toString("base64")]);
      const out = process.env.POC_RECORD;
      fs.writeFileSync(out, `<!doctype html><meta charset="utf-8"><title>T01 · 页面录屏</title>
<style>body{font:16px system-ui;margin:2% auto;width:min(960px,95%)}img,input{width:100%}</style>
<h2>T01 · 合成账号推荐任务</h2><p>确认、HTTP 202、进度一、进度二、结果（秒）　${times.join(" / ")}</p>
<button id="play">重新播放</button> <output id="stamp"></output><input type="range" id="seek" min="0" max="${frames.at(-1)[0]}"><img id="frame">
<script>const frames=${JSON.stringify(frames)};
const [frame,stamp,seek,play]=["frame","stamp","seek","play"].map(id=>document.getElementById(id));
let timer;function show(t){seek.value=t;stamp.value=(t/1000).toFixed(2)+" 秒";
frame.src="data:image/jpeg;base64,"+(frames.findLast(f=>f[0]<=t)||frames[0])[1]}
seek.oninput=()=>{clearInterval(timer);show(+seek.value)};
play.onclick=()=>{clearInterval(timer);const start=performance.now();timer=setInterval(()=>{
let t=performance.now()-start;show(Math.min(t,+seek.max));if(t>=seek.max)clearInterval(timer)},100)};play.click()</script>`,{flag:"wx"});
    }
    console.log(JSON.stringify(times));
  } finally { await browser.close(); }
})().catch(e=>{console.error(e.message);process.exitCode=1});
