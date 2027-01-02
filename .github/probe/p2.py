"""候補の媒体の利用規約のうち、自動取得・リンク・転載・RSS に触れた文だけを抜き出す。"""
import re,html,urllib.parse,concurrent.futures as cf,sys
sys.path.insert(0,".github/probe")
from p import get,allowed
def txt(b): return re.sub(r"\s+"," ",html.unescape(re.sub(r"<[^>]+>"," ",re.sub(r"(?s)<(script|style).*?</\1>"," ",b.decode("utf8","replace")))))
def one(l):
    k,u=l.split(); o=[]
    if allowed(u)=="DENY": return f"{k} DENY"
    s,c,b=get(u); h=b.decode("utf8","replace")
    L=[]
    for a,t in re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>',h,re.S):
        t=re.sub(r"<[^>]+>|\s+","",t)
        if re.search(r"利用規約|ご利用|サイトポリシー|著作権|免責|利用条件|このサイトについて|運営|(?i:terms|copyright|disclaimer|legal)",t):
            a=urllib.parse.urljoin(u,a)
            if a not in L: L.append(a)
    for a in L[:4]:
        if allowed(a)=="DENY": o.append(f"   {a} DENY"); continue
        s2,_,b2=get(a); t=txt(b2); o.append(f"   {a} {s2} {len(t)}字")
        for m in re.split(r"(?<=[。.])\s*",t):
            if re.search(r"スクレイピ|クロー[ルラ]|自動(?:的|化|取得)|ロボット等|リンク|転載|RSS|商用|営利|(?i:scrap|crawl|automated|spider|data min|rss|non-?commercial|hyperlink|link to)",m): o.append("      - "+m[:260])
    return f"{k} {s} {u}\n"+"\n".join(o[:22])
T="""built https://built.itmedia.co.jp/
itmedia https://corp.itmedia.co.jp/corp/inquiry/articleuse/
buildapp https://news.build-app.jp/
conshift https://conshift.net/
innovatopia https://innovatopia.jp/
dronejp https://www.drone.jp/
ran https://roboticsandautomationnews.com/
3dpi https://3dprintingindustry.com/
dronelife https://dronelife.com/
highways https://highways.today/
voxel https://www.voxelmatters.com/
ieee https://spectrum.ieee.org/
robohub https://robohub.org/
newatlas https://newatlas.com/
digicon https://digital-construction.jp/
robotstart https://robotstart.info/
humanoidsdaily https://www.humanoidsdaily.com/terms""".splitlines()
if __name__=="__main__":
    with cf.ThreadPoolExecutor(8) as ex:
        for r in ex.map(one,T): print("\n".join("## "+x for x in r.split("\n")),flush=True)
