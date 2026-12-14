# 民間物件の届出一覧を取ってきて、PDFは表をJSONにして probe/data/ に置く（手元で読み方を作るため・一時）
import json, urllib.request, urllib.parse, re, io, os, csv, time
import pdfplumber
UA={"User-Agent":"construction-db/0.1 (+https://github.com/akashin0730/construction-db)"}
OUT="probe/data"; os.makedirs(OUT,exist_ok=True)
def get(u, t=60):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t) as r: return r.read()
    except Exception as e: print("ERR", u, e); return b""
def dec(b):
    for e in ("utf-8-sig","cp932"):
        try: return b.decode(e)
        except: pass
    return b.decode("utf-8","replace")
def pdf_json(b, name):
    pages=[]
    with pdfplumber.open(io.BytesIO(b)) as pdf:
        for p in pdf.pages: pages.append(p.extract_tables())
    json.dump(pages, open(f"{OUT}/{name}.json","w"), ensure_ascii=False)
    print(name, "pages", len(pages), "rows", sum(len(t) for pg in pages for t in pg))
C="https://catalog.data.metro.tokyo.lg.jp/api/3/action/"
p=json.loads(get(C+"package_show?id=t000008d0000000035"))["result"]
for i,r in enumerate(p["resources"]):
    b=get(r["url"]); open(f"{OUT}/tokyo_chosei_{i}.csv","w").write(dec(b)); print("tokyo",i,r["name"],len(b))
d=json.loads(get(C+"package_search?rows=100&q="+urllib.parse.quote("標識設置届")))["result"]
for p in d["results"]:
    if "標識設置" not in p["title"]: continue
    for i,r in enumerate(p["resources"]):
        if (r.get("format") or "").lower()!="csv": continue
        b=get(r["url"],30)
        if b: open(f"{OUT}/std_{p['name']}_{i}.csv","w").write(dec(b)); print("std",p["name"],p["title"],(p.get("organization") or {}).get("title"),len(b))
Y="https://www.city.yokohama.lg.jp/business/bunyabetsu/kenchiku/tetsuduki/jorei/chukosojorei/"
names=set(re.findall(r'todokedejokyo\.files/([^"]+\.pdf)', dec(get(Y+"todokedejokyo.html"))))
names|={"0105_20260603.pdf","0106_20260707.pdf","0107_20260805.pdf","0108_20260907.pdf","0109_20261006.pdf"}
for n in sorted(names):
    b=get(Y+"todokedejokyo.files/"+n)
    if b: pdf_json(b,"yokohama_"+n[:-4])
h=dec(get("https://www.city.chiba.jp/toshi/kenchiku/shido/chuukousou.html"))
print("chiba links", re.findall(r'href="([^"]+\.pdf)"',h)[:40])
for r in (6,7,8):
    for m in range(1,13):
        u=f"https://www.city.chiba.jp/toshi/kenchiku/shido/documents/r{r}-{m}_tyuukousou.pdf"
        b=get(u,30)
        if b[:4]==b"%PDF": pdf_json(b,f"chiba_r{r}-{m}")
        time.sleep(1)
