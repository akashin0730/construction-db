import re, json, io, zipfile, urllib.parse
from pages import get, dec, links, dump
CC=re.compile(r"[^<>]{0,60}(creativecommons|クリエイティブ|CC ?BY|CC-BY|ライセンス|二次利用)[^<>]{0,60}",re.I)
for name,u in {"名古屋常時監視":"https://www.city.nagoya.jp/jigyou/nyusatsu/1014157/1044931.html",
  "豊田R7工事":"https://www.city.toyota.aichi.jp/shisei/keiyaku/nyusatsu/nyusatsujoho/1073863/1065450.html",
  "青森市OD":"https://www.city.aomori.aomori.jp/shisei/jouhokoukai/opendata/1006195/1006215.html",
  "青森市ODtop":"https://www.city.aomori.aomori.jp/shisei/jouhokoukai/opendata/index.html",
  "沖縄市DB":"https://www.city.okinawa.okinawa.jp/k010-004/shiseijouhou/dashboard/nyusatu_kozi.html",
  "山形市OD":"https://www.city.yamagata-yamagata.lg.jp/opendata/category/1007066/1002550.html"}.items():
    print(f"\n######## CC {name}")
    try: fu,ct,b=get(u)
    except Exception as e: print(" NG",e); continue
    h=dec(b)
    for m in list(dict.fromkeys(x.group(0).strip() for x in CC.finditer(h)))[:8]: print("   ・",re.sub(r"\s+"," ",m)[:200])
    for a,t in links(h,fu):
        if "creativecommons" in a: print("   link",a)
for pid in ["090000_nyuusatsu","232114_constraction_bidding","472115_bid_result_construction_20241209","300004_081100_koji_nyusatsu_kekka"]:
    print(f"\n######## bodik {pid}")
    try:
        d=json.loads(get("https://data.bodik.jp/api/3/action/package_show?id="+pid)[2])["result"]
        print("  license",d.get("license_title"),d.get("license_id"),"| modified",d.get("metadata_modified"))
        for r in d["resources"][:40]: print("   ",r.get("name"),"|",r.get("format"),"|",r.get("url"))
    except Exception as e: print(" NG",e)
print("\n######## 名古屋 zip")
try:
    _,_,b=get("https://www.city.nagoya.jp/_res/projects/default_project/_page_/001/044/931/r7_kanshi.zip",120)
    z=zipfile.ZipFile(io.BytesIO(b))
    for i in z.infolist()[:30]: print("  ",i.filename.encode('cp437').decode('cp932','replace') if i.flag_bits & 0x800==0 else i.filename, i.file_size)
    import tempfile,os
    for i in z.infolist()[:3]:
        p=os.path.join(tempfile.gettempdir(),"x_"+str(abs(hash(i.filename))))
        open(p,"wb").write(z.read(i))
        print("  ---",i.filename.encode('cp437').decode('cp932','replace'))
        dump("file://"+p)
except Exception as e: print(" NG",e)
for name,u in {"和歌山H27":"https://www.pref.wakayama.lg.jp/prefg/081100/bid/27kekka/27kekka.html","和歌山R8":"https://www.pref.wakayama.lg.jp/prefg/081100/bid/31kekka/d00222010.html","和歌山R1":"https://www.pref.wakayama.lg.jp/prefg/081100/bid/31kekka/31kekka.html","和歌山過去":"https://www.pref.wakayama.lg.jp/prefg/081100/bid/kakokekka.html"}.items():
    print(f"\n######## {name}")
    try: fu,ct,b=get(u)
    except Exception as e: print(" NG",e); continue
    for a,t in links(dec(b),fu):
        if re.search(r"\.(xlsx?|csv)$",a,re.I): print("   ",t[:50],"|",a)
