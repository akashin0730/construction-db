import json, urllib.request, urllib.parse, re, subprocess, io, csv
UA={"User-Agent":"construction-db/0.1 (+https://github.com/akashin0730/construction-db)"}
def get(u, t=60):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t) as r: return r.read()
    except Exception as e: print("ERR", u, e); return b""
def dec(b):
    for e in ("utf-8-sig","cp932"):
        try: return b.decode(e)
        except: pass
    return b.decode("utf-8","replace")
C="https://catalog.data.metro.tokyo.lg.jp/api/3/action/"
def show(name, n=3, allres=False):
    p=json.loads(get(C+"package_show?id="+name) or b"{}").get("result",{})
    print("=====",name,p.get("title"),(p.get("organization") or {}).get("title"))
    for r in p.get("resources",[]): print("  -",r.get("format"),r.get("name"),r["url"])
    for r in p.get("resources",[])[-1:]:
        b=get(r["url"],120); s=dec(b)
        if (r.get("format") or "").lower()=="csv":
            rows=list(csv.reader(io.StringIO(s))); print("  rows",len(rows))
            for x in rows[:n]: print("  |",x)
        else: print("  bytes",len(b))
for n in ["t132021d3000000003","t131105d0000000233","t131148d0000000144","t000008d0000010019","t131148d0000000142"]: show(n)
show("t000008d0000000035",2)
idx="https://www.city.yokohama.lg.jp/business/bunyabetsu/kenchiku/tetsuduki/jorei/chukosojorei/todokedejokyo.html"
h=dec(get(idx))
for m in re.finditer(r'<a [^>]*href="([^"]+)"[^>]*>(.*?)</a>',h):
    if re.search("届出|状況|年|pdf|PDF",m.group(2)+m.group(1)): print("Y",m.group(1),re.sub("<[^>]+>","",m.group(2))[:60])
for u in ["https://www.city.chiba.jp/toshi/kenchiku/shido/documents/r8-8_tyuukousou.pdf"]:
    open("/tmp/c.pdf","wb").write(get(u)); print(subprocess.run(["pdftotext","-layout","/tmp/c.pdf","-"],capture_output=True,text=True).stdout[:1500])
