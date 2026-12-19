"""Independent link checks, never request a URL supplied by a model."""
import asyncio,re,json,html
import httpx
from cards import CARDS
from meter import DIR

async def check(client,k,row):
    try:
        r=await client.get(row["url"])
        src=re.sub(r'(?is)<(script|style)\b.*?</\1>'," ",r.text)
        src=re.sub(r"\s+"," ",html.unescape(re.sub(r"<[^>]*>"," ",src))).strip()
        (DIR/(k+".txt")).write_text(src,encoding="utf-8")
        print(k,r.status_code,src[:65])
        return k,dict(http=r.status_code,final=str(r.url).split("?")[0],length=len(src),start=src[:90])
    except Exception as e:
        print(k,type(e).__name__)
        return k,dict(error=type(e).__name__)
async def main():
    async with httpx.AsyncClient(timeout=15,trust_env=False,follow_redirects=True,limits=httpx.Limits(max_connections=4)) as c:
        results=dict(await asyncio.gather(*(check(c,k,v) for k,v in CARDS.items())))
    (DIR/"link-check.data").write_text(json.dumps(results,ensure_ascii=False,indent=1),encoding="utf8")
if __name__=="__main__":
    asyncio.run(main())
