import re, json, time, urllib.parse
from pages import get, dec, links, dump
POL=re.compile(r"著作権|サイトポリシー|利用規約|サイトの利用|このサイトについて|ご利用に|免責|オープンデータ")
KEY=re.compile(r"[^。\n]{0,80}(政府標準利用規約|CC BY|クリエイティブ・コモンズ|自由に(利用|複製|転載)|二次利用|転載|複製|営利|禁止|許可なく|無断)[^。\n]{0,80}")
S=json.load(open("probe/terms.json"))
for name,u in S["terms"].items():
    print(f"\n######## 規約 {name}")
    try: fu,ct,b=get(u)
    except Exception as e: print(" NG",e); continue
    html=dec(b); host=urllib.parse.urlparse(fu).netloc
    cand=[(a,t) for a,t in links(html,fu) if POL.search(t) and urllib.parse.urlparse(a).netloc==host and not a.endswith(".pdf")][:4]
    for a,t in cand:
        try: _,_,bb=get(a)
        except Exception as e: print("  NG",a,e); continue
        txt=re.sub(r"<script.*?</script>|<style.*?</style>","",dec(bb),flags=re.S|re.I)
        txt=re.sub(r"<[^>]+>"," ",txt); txt=re.sub(r"[ \t\r]+"," ",txt)
        hits=list(dict.fromkeys(m.group(0).strip() for m in KEY.finditer(txt)))[:8]
        print(f"  [{t[:30]}] {a}")
        for h in hits: print("     ・",h[:220])
        time.sleep(1)
for name,u in S["dump"].items():
    print(f"\n######## 中身 {name}"); dump(u)
for name,u in S["list"].items():
    print(f"\n######## 一覧 {name}")
    try: fu,ct,b=get(u)
    except Exception as e: print(" NG",e); continue
    html=dec(b)
    t=re.search(r"<title>(.*?)</title>",html,re.S); print("  title:",t and t.group(1).strip()[:80])
    n=0
    for a,tx in links(html,fu):
        if re.search(r"入札|落札|契約|結果|年度|\d+月|xls|csv",tx+a,re.I) and not re.search(r"javascript|mailto",a):
            print("   ",tx[:60],"|",a); n+=1
            if n>60: break
    if n==0: print(re.sub(r"\s+"," ",re.sub(r"<[^>]+>"," ",html))[:1500])
