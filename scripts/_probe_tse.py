import re, io, zipfile, sys, time, requests
from bs4 import BeautifulSoup
B = "https://www2.jpx.co.jp"
s = requests.Session(); s.headers["User-Agent"] = "construction-db/0.1 (+https://github.com/akashin0730/construction-db)"
r = s.get(B + "/tseHpFront/JJK010010Action.do", params={"Show": "Show"}); print("init", r.status_code, len(r.text))
for code in sys.argv[1:]:
    r = s.post(B + "/tseHpFront/JJK010030Action.do", data={"BaseJh": "BaseJh", "mgrCd": code + "0", "jjHisiFlg": "1"})
    print("detail", code, r.status_code, len(r.text))
    soup = BeautifulSoup(r.text, "html.parser")
    d = soup.find("div", id="body_disclosure")
    if not d: print(r.text[:2000]); continue
    ids = {}
    for tr in d.find_all("tr", id=True):
        ids.setdefault(tr["id"].rsplit("_", 1)[0], 0); ids[tr["id"].rsplit("_", 1)[0]] += 1
    print("rows", ids)
    first_zip = None
    for tr in d.find_all("tr", id=True):
        if not tr["id"].startswith("1101"): continue
        tds = tr.find_all("td"); a = tds[1].find("a") if len(tds) > 1 else None
        img = tr.find("img", alt="XBRL"); z = None
        if img:
            z = next((p for p in str(img.get("onclick", "")).split("'") if p.endswith(".zip")), None)
        print(" ", tds[0].get_text(strip=True), "|", tds[1].get_text(" ", strip=True)[:60], "|", a.get("href") if a else None, "|", z, "|", img.get("onclick") if img else None)
        first_zip = first_zip or z
    # ボタンで過去分を出す仕組みがあるか
    print([ (i.get("name"), i.get("value"), i.get("onclick")) for i in d.find_all("input")][:20])
    if first_zip:
        zr = s.get(B + "/disc" + first_zip); print("zip", zr.status_code, zr.headers.get("content-type"), len(zr.content))
        try:
            zf = zipfile.ZipFile(io.BytesIO(zr.content)); print("\n".join(zf.namelist()[:40]))
        except Exception as e:
            print("notzip", e, zr.text[:500])
    time.sleep(2)
