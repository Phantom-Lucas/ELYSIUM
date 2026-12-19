"""Exploratory replay only. Keep the same allowlist. Narrowly normalize dotted version numbers."""
import re,sys,asyncio
from app.integrations.tool_agent import TurnTools
from groups import DIR,guides,initialize

selected=[*range(1,13),*range(22,27)]
original=TurnTools.lookup
def normalize(topic):
    return re.sub(r"(?<![\w.])\d{1,2}(?:\.\d{1,3}){1,3}(?![\w.])",lambda m:m[0].replace("."," "),topic)
async def safe(self,topic,game=0):
    row=await original(self,normalize(topic),game)
    row.setdefault("sources",[])
    return row

async def offline():
    class NoNetwork:
        async def search(self,q):
            return []
    probe=TurnTools(None,NoNetwork(),{"public_title":"Terraria"})
    for q in ["1.4.4.9 ranged weapons","ranged weapons","https://fixture.invalid/"]:
        before=await original(probe,q)
        after=await safe(probe,q)
        print(q,before.get("status"),"sources" in before,after["status"],"sources" in after)

if __name__=="__main__":
    asyncio.run(offline())
    if sys.argv[1:]==["--versioned"]:
        if not (DIR/"G26.json").exists():
            raise SystemExit("Complete the unmodified baseline first")
        initialize()
        TurnTools.lookup=safe
        asyncio.run(guides("V",selected))
