import json, urllib.request, urllib.parse, re, subprocess, io, csv
UA={"User-Agent":"construction-db/0.1 (+https://github.com/akashin0730/construction-db)"}
def get(u, n=None):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=60) as r: return r.read()
    except Exception as e: print("ERR", u, e); return b""
def dec(b):
    for e in ("utf-8-sig","cp932"):
        try: return b.decode(e)
        except: pass
    return b.decode("utf-8","replace")
C="https://catalog.data.metro.tokyo.lg.jp/api/3/action/"
print("robots tokyo:", dec(get("https://catalog.data.metro.tokyo.lg.jp/robots.txt"))[:300])
seen=set()
for q in ["標識設置届","建築計画","中高層建築物","解体工事","大規模小売店舗","建築確認","開発許可","再開発"]:
    d=json.loads(get(C+"package_search?rows=60&q="+urllib.parse.quote(q)) or b"{}").get("result",{})
    print(f"== q={q} count={d.get('count')}")
    for p in d.get("results",[]):
        t=p["title"]
        if not re.search("標識|建築計画|中高層|解体|大規模小売|確認|開発|再開発",t): continue
        print(" ",p["name"],t,"|",(p.get("organization") or {}).get("title"),"|",p.get("license_title"),"| res",len(p["resources"]))
        if p["name"] in seen: continue
        seen.add(p["name"])
        if re.search("標識設置|建築計画|中高層|大規模小売",t):
            rs=[r for r in p["resources"] if (r.get("format") or "").lower() in ("csv","xlsx","xls")]
            for r in rs[-1:]:
                print("   RES",r.get("name"),r["url"])
                b=get(r["url"])
                if (r.get("format") or "").lower()=="csv":
                    s=dec(b); rows=list(csv.reader(io.StringIO(s)))
                    print("   rows",len(rows)); [print("   |",x) for x in rows[:4]]
# Yokohama
idx="https://www.city.yokohama.lg.jp/business/bunyabetsu/kenchiku/tetsuduki/jorei/chukosojorei/todokedejokyo.html"
h=dec(get(idx)); print("YOKO page len",len(h))
pdfs=re.findall(r'href="([^"]+\.pdf)"',h); print(pdfs[:30])
if pdfs:
    u=urllib.parse.urljoin(idx,pdfs[0]); open("/tmp/y.pdf","wb").write(get(u))
    print(subprocess.run(["pdftotext","-layout","/tmp/y.pdf","-"],capture_output=True,text=True).stdout[:3000])
print("robots yoko:", dec(get("https://www.city.yokohama.lg.jp/robots.txt"))[:300])
# GSI geocoder
print(dec(get("https://msearch.gsi.go.jp/address-search/AddressSearch?q="+urllib.parse.quote("東京都中野区中野4丁目")))[:500])
