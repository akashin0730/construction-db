import json, urllib.request, urllib.parse, sys, io, csv, re
UA={"User-Agent":"construction-db-probe/0.1 (+https://github.com/akashin0730/construction-db)"}
def get(u,t=60):
    with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=t) as r: return r.read()
CATS={
 "bodik":"https://data.bodik.jp/api/3/action/package_search",
 "egov":"https://data.e-gov.go.jp/data/api/action/package_search",
 "tokyo":"https://catalog.data.metro.tokyo.lg.jp/api/3/action/package_search",
 "osaka":"https://data.city.osaka.lg.jp/api/3/action/package_search",
 "yokohama":"https://data.city.yokohama.lg.jp/api/3/action/package_search",
 "kobe":"https://data.city.kobe.lg.jp/api/3/action/package_search",
 "fukuoka":"https://ckan.open-governmentdata.org/api/3/action/package_search",
 "ckanjp":"https://search.ckan.jp/api/3/action/package_search",
}
KW=re.compile(r"入札結果|落札|契約結果|入札状況|契約実績|入札・契約|開札結果")
seen=set()
for cat,api in CATS.items():
  for q in ["入札結果","落札","契約結果","開札結果"]:
    try:
      d=json.loads(get(api+"?"+urllib.parse.urlencode({"q":q,"rows":200})))
    except Exception as e:
      print(f"## {cat} {q} NG {e}"); break
    r=d.get("result",{}); print(f"## {cat} q={q} count={r.get('count')}")
    for p in r.get("results",[]):
      t=p.get("title","")
      if not KW.search(t) or "資格" in t: continue
      if (cat,p["name"]) in seen: continue
      seen.add((cat,p["name"]))
      org=(p.get("organization") or {}).get("title")
      res=p.get("resources",[])
      fm=sorted({(x.get("format") or "").upper() for x in res})
      print(f"{cat}\t{org}\t{t}\t{p.get('license_title')}\tres={len(res)} {fm}\t{p.get('metadata_modified','')[:10]}\t{p['name']}")
      if res: print("   e.g.", res[-1].get("url"), "|", res[0].get("url"))
