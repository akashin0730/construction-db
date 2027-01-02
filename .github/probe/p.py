"""収集元の候補が使えるかの確認: robots.txt を読み、許されていれば RSS などを1回だけ読む。"""
import re,sys,urllib.request,urllib.robotparser,urllib.parse,json,concurrent.futures as cf
UA="construction-db/0.1 (+https://github.com/akashin0730/construction-db)"
def get(u,t=30):
    try:
        r=urllib.request.urlopen(urllib.request.Request(u,headers={"User-Agent":UA,"Accept":"*/*"}),timeout=t)
        return r.status,r.headers.get("content-type",""),r.read()
    except Exception as e: return getattr(e,"code",0),str(e)[:80],b""
def allowed(u):
    p=urllib.parse.urlsplit(u); s,c,b=get(f"{p.scheme}://{p.netloc}/robots.txt")
    if s!=200: return f"robots{s}"
    rp=urllib.robotparser.RobotFileParser(); rp.parse(b.decode("utf8","replace").splitlines())
    return "OK" if rp.can_fetch(UA,u) else "DENY"
def one(l):
    k,u=l.split(None,1); u=u.strip(); r=allowed(u)
    if r=="DENY": return f"{k} | robots=DENY（読まない）"
    s,c,b=get(u); tx=b.decode("utf8","replace")
    n=len(re.findall(r"<(?:item|entry)[ >]",tx)); t=re.findall(r"<title[^>]*>(.*?)</title>",tx,re.S)[1:4]
    d=re.findall(r"<(?:pubDate|updated|dc:date|published)>(.*?)<",tx)
    links=re.findall(r'<link[^>]+application/(?:rss|atom)\+xml[^>]*>',tx)[:3]
    terms=re.findall(r'href="([^"]*(?:terms|policy|copyright|kiyaku|sitepolicy)[^"]*)"',tx)[:3]
    w=""
    if k.startswith("wp_"):
        try: w=" WP:"+str([(p["date"],p["title"]["rendered"][:50]) for p in json.loads(b)[:2]])
        except Exception: w=" WPx"
    return f"{k} | robots={r} | {s} {c[:40]} | items={n} last={d[1:2] or d[:1]} | {[x.strip()[:60] for x in t]} {links if not n else ''} {terms}{w}"
if __name__=="__main__":
  L=[l for l in open(sys.argv[1]) if l.strip()]
  with cf.ThreadPoolExecutor(8) as ex:
      for o in ex.map(one,L): print("##",o,flush=True)
