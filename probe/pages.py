import re, sys, io, csv, time, urllib.request, urllib.parse, json
UA={"User-Agent":"construction-db-probe/0.1 (+https://github.com/akashin0730/construction-db)"}
def get(u,t=60):
    with urllib.request.urlopen(urllib.request.Request(u,headers=UA),timeout=t) as r: return r.geturl(), r.headers.get("content-type",""), r.read()
def dec(b):
    for e in ("utf-8","cp932","euc-jp"):
        try: return b.decode(e)
        except: pass
    return b.decode("utf-8","replace")
def links(html,base):
    for m in re.finditer(r'<a\b[^>]*?href\s*=\s*["\']?([^"\'\s>#]+)[^>]*>(.*?)</a', html, re.I|re.S):
        yield urllib.parse.urljoin(base,m.group(1)), re.sub(r"<[^>]+>|\s+"," ",m.group(2)).strip()
FILE=re.compile(r"\.(xlsx?|csv|zip)(\?|$)|/download/|/documents/d/",re.I)
FOL=re.compile(r"入札結果|落札|契約結果|入札状況|開札|執行結果|契約状況|年度")
def dump(u):
    try: fu,ct,b=get(u)
    except Exception as e: print("    DL NG",e); return
    print(f"    DL {len(b)}B ct={ct} {fu}")
    rows=[]
    try:
        if b[:2]==b"PK":
            import openpyxl; wb=openpyxl.load_workbook(io.BytesIO(b),read_only=True,data_only=True)
            for s in wb.worksheets[:2]:
                print("    sheet",s.title, s.max_row)
                for i,r in enumerate(s.iter_rows(values_only=True)):
                    if i>=9: break
                    print("     ",[c for c in r if c is not None][:16])
        elif b[:4]==b"\xd0\xcf\x11\xe0":
            import xlrd; wb=xlrd.open_workbook(file_contents=b)
            for s in wb.sheets()[:2]:
                print("    sheet",s.name,s.nrows)
                for i in range(min(9,s.nrows)): print("     ",[c for c in s.row_values(i) if c!=""][:16])
        else:
            t=dec(b)
            if "<html" in t[:500].lower(): print("    (html)"); return
            for i,r in enumerate(csv.reader(io.StringIO(t))):
                if i>=6: break
                print("     ",r[:16])
    except Exception as e: print("    parse NG",e)
def main():
  START=json.load(open("probe/starts.json"))
  for name,starts in START.items():
    print(f"\n######## {name}")
    files={}; pages=[]; seen=set(); q=[(s,0) for s in starts]
    while q and len(seen)<12:
        u,d=q.pop(0)
        if u in seen: continue
        seen.add(u)
        if FILE.search(u) and d==0:
            files[u]="(start)"; continue
        try: fu,ct,b=get(u)
        except Exception as e: print("  page NG",u,e); continue
        time.sleep(1)
        html=dec(b)
        if d==0:
            t=re.search(r"<title>(.*?)</title>",html,re.S); print("  title:",t and t.group(1).strip()[:80])
        host=urllib.parse.urlparse(fu).netloc
        for a,tx in links(html,fu):
            if FILE.search(a) and not a.lower().endswith(".pdf"): files.setdefault(a,tx)
            elif d<1 and urllib.parse.urlparse(a).netloc==host and FOL.search(tx) and a.endswith(("html","htm","/")): q.append((a,d+1))
    print(f"  pages {len(seen)} files {len(files)}")
    for a,tx in list(files.items())[:25]: print("   ",tx[:50],"|",a)
    for a in list(files)[:2]: dump(a)
