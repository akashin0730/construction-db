import urllib.request, urllib.parse, re, io
import pdfplumber
UA={"User-Agent":"construction-db/0.1 (+https://github.com/akashin0730/construction-db)"}
def get(u, t=60):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t) as r: return r.read()
    except Exception as e: print("ERR", u, e); return b""
def tables(u, pages=1, rows=6):
    b=get(u); print("#####",u,len(b))
    if not b: return
    with pdfplumber.open(io.BytesIO(b)) as pdf:
        print("pages",len(pdf.pages))
        for p in pdf.pages[:pages]:
            for t in p.extract_tables():
                print("table rows",len(t))
                for r in t[:rows]: print("  |",[ (c or '').replace('\n','⏎') for c in r])
# chiba index
h=get("https://www.city.chiba.jp/toshi/kenchiku/shido/chukoso.html").decode("utf-8","replace")
for m in re.finditer(r'href="([^"]+\.pdf)"',h): print("C",m.group(1))
for m in re.finditer(r'<title>(.*?)</title>',h): print(m.group(1))
tables("https://www.city.chiba.jp/toshi/kenchiku/shido/documents/r8-8_tyuukousou.pdf",1,8)
tables("https://data.bodik.jp/dataset/d8b4b2e7-5171-4ff4-a506-093c7d2b1a24/resource/b3fe2155-450d-4e2f-912b-5a001d56f69e/download/202610216768.pdf",1,6)
tables("https://www.city.yokohama.lg.jp/business/bunyabetsu/kenchiku/tetsuduki/jorei/chukosojorei/todokedejokyo.files/0111_20261204.pdf",1,6)
