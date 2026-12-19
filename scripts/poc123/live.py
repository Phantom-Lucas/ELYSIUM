"""L01..04 via a real local web build, an isolated ephemeral PostgreSQL, Chromium and live providers."""
import sys, os, secrets, subprocess, time, socket, threading, uuid
from contextlib import contextmanager
from pathlib import Path
import uvicorn
from app.main import create_app
from app.core import Settings
from run import table,write,DIR,initialize,trace,guides
sys.path.append(str(DIR/"browser"))
from playwright.sync_api import sync_playwright

@contextmanager
def postgres():
    name="poc-"+uuid.uuid4().hex[:10]
    pwd=secrets.token_hex(22)
    def docker(*args):
        return subprocess.check_output(["docker",*args],env={**os.environ,"POSTGRES_PASSWORD":pwd},text=True).strip()
    docker("run","--rm","-d","--name",name,"-e","POSTGRES_PASSWORD","-p","127.0.0.1::5432","postgres:17-alpine")
    try:
        port=int(docker("port",name,"5432/tcp").split(":")[-1])
        for _ in range(50):
            try:
                docker("exec",name,"pg_isready","-U","postgres","-h","127.0.0.1")
                break
            except subprocess.CalledProcessError:
                time.sleep(.35)
        yield f"postgresql+psycopg://postgres:{pwd}@127.0.0.1:{port}/postgres"
    finally:
        docker("stop","-t","1",name)
        print("Isolated container stopped")

@contextmanager
def server(url,active,engine="langchain"):
    with socket.socket() as sock:
        sock.bind(("127.0.0.1",0))
        port=sock.getsockname()[1]
    base="http://127.0.0.1:"+str(port)
    cfg=Settings(database_url=url,public_base_url=base,auto_create_schema=True,app_mode="real",
                 serve_frontend=False,session_secret=secrets.token_hex(24),runtime_dir=DIR,
                 secure_cookies=False,agent_engine=engine,maintenance_interval_seconds=3600)
    app=create_app(cfg)
    from fastapi.staticfiles import StaticFiles
    app.mount("/",StaticFiles(directory=DIR/"dist",html=True),name="frontend")
    for a in (app.state.providers.guide,app.state.providers.recommendation,app.state.providers.outside_recommendation):
        if a and hasattr(a.model,"stream_usage"):
            a.model.stream_usage=True
    @app.middleware("http")
    async def capture(request,call_next):
        trace.set(active)
        return await call_next(request)
    srv=uvicorn.Server(uvicorn.Config(app,host="127.0.0.1",port=port,log_level="critical",access_log=False))
    thread=threading.Thread(target=srv.run,daemon=True)
    thread.start()
    try:
        for _ in range(120):
            if srv.started:break
            time.sleep(.1)
        assert srv.started
        yield base,app
    finally:
        srv.should_exit=True
        thread.join(8)

def setup(api,app):
    def send(path,body,method="POST"):
        csrf=api.get("/api/v1/auth/csrf").json()["csrf_token"]
        r=api.fetch("/api/v1/"+path,method=method,data=body,headers={"X-CSRF-Token":csrf})
        if not r.ok:raise RuntimeError(path+" "+str(r.status))
        return r.json()
    send("auth/register",{"username":"pocplayer","password":secrets.token_hex(14)})
    send("me/settings",{"ai_context_consent":True},"PATCH")
    for n,title in [(646570,"Slay the Spire"),(413150,"Stardew Valley"),(105600,"Terraria"),(701160,"Kingdom Two Crowns"),(620,"Portal 2")]:
        send("library",dict(display_name=title,steam_app_id=n))
    from sqlalchemy import select
    from app.models import PlatformSnapshot,LibraryEntry,GameRef
    with app.state.db.session() as db:
        for entry,game in db.execute(select(LibraryEntry,GameRef).join(GameRef,LibraryEntry.game_ref==GameRef.id)):
            db.add(PlatformSnapshot(entry_id=entry.id,source_steam_id="00000000000000000",name=entry.display_name,
                app_id=int(game.external_id),playtime_minutes=0,import_job_id=str(uuid.uuid4())))
        db.commit()
    print("Prepared five owned games")
def analysis(api):
    r=api.get("/api/v1/library-analysis").json()
    return {k:r.get(k) for k in ("status","updated_at","stale")}
def live(base,active,pw,prefix=""):
    base,app=base
    exe=Path(os.environ.get("LOCALAPPDATA","."))/"ms-playwright/chromium_headless_shell-1228/chrome-headless-shell-win64/chrome-headless-shell.exe"
    browser=pw.chromium.launch(executable_path=str(exe) if exe.exists() else None,headless=True)
    b=browser.new_context(base_url=base,viewport={"width":1440,"height":1040},locale="zh-CN")
    api=b.request
    setup(api,app)
    page=b.new_page()
    page.set_default_timeout(11000)
    page.goto("/",wait_until="domcontentloaded")
    def click(act):
        page.locator('[data-action="'+act+'"]:visible').first.click()
    def task(label,message=None):
        if (DIR/(label+".json")).exists():raise RuntimeError("Already run")
        if message:page.locator('textarea[name="question"]').fill(message)
        cfg=analysis(api)
        active.clear()
        engine="N" if app.state.settings.agent_engine=="workflow" and label!="L02" else "T"
        active.update(id=prefix+label,engine=engine,case=label,analysis_before=cfg,
            calls=[],events=[],reads=[],searches=[],start=time.perf_counter(),status="no_result")
        page.evaluate("""() => {
          window.w0=0; window.w1=0; window.w2=0;
          let observer=new MutationObserver(() => {
             let busy=document.querySelector('[data-action="cancel"]')
             if(busy && !window.w1) window.w1=performance.now();
             if(!busy && window.w1 && !window.w2){window.w2=performance.now();observer.disconnect()}
          });
          observer.observe(document.body,{childList:true,subtree:true});
          document.addEventListener('click',()=>window.w0=performance.now(),{once:true,capture:true})
        }""")
        with page.expect_response(lambda r:r.url.endswith("/turns") and r.request.method=="POST") as wait:
            if message:page.locator('form[data-form=chat] button[type=submit]').click()
            else:page.locator('[data-action=deeper]').last.click()
        r=wait.value
        active["accept_http"]=r.status
        data=r.request.post_data_json
        active["settings"]={k:v for k,v in data.items() if k!="client_request_id"}
        active["message"]=data["message"]
        if r.ok:
            path="/api/v1/requests/"+r.json()["request_id"]
            page.wait_for_function("window.w2>0",timeout=72000)
            a,b1,c=page.evaluate("[window.w0,window.w1,window.w2]")
            active["first"]=round((b1-a)/1000,3)
            active["seconds"]=round((c-a)/1000,3)
            row=api.get(path).json()
            active["endpoint_status"]=row.get("status")
            active["result"]=row.get("result") or {}
            active["status"]=active["result"].get("kind") or row.get("error_code") or row.get("status")
            active["visible"]=page.locator(".el-messages").inner_text()[:3800]
            page.screenshot(path=str(DIR/(label+".png")),full_page=True)
        active["analysis_after"]=analysis(api)
        active.pop("start")
        write(label,active)
        print(label,active["status"],active.get("first"),active.get("seconds"),len(active["calls"]),flush=True)
    r04=next(r['任务'] for r in table(3) if r['题号']=='R04')
    page.locator('[data-action="recommend"]').first.wait_for()
    if not (DIR/"L02.json").exists():
        click("recommend")
        page.locator('textarea[name="question"]').wait_for()
        if not (DIR/"L01.json").exists():task("L01",r04)
        click("new-chat")
        page.locator('[data-key=scope][data-value=all]').click()
        task("L02",r04)
        click("library")
    page.locator('[data-action=detail][aria-label^="Portal 2"]').first.click()
    click("guide")
    page.locator('textarea[name="question"]').wait_for()
    task("L03",guides["G13"])
    if page.locator('[data-action=deeper]').count():
        task("L04")
    browser.close()

if __name__=="__main__" and sys.argv[1:]==["--live"]:
    initialize()
    active={}
    with postgres() as url,server(url,active) as base,sync_playwright() as pw:
        live(base,active,pw)
