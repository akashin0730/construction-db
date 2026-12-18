import re, io, zipfile, sys, time, requests
B = "https://www2.jpx.co.jp"
s = requests.Session(); s.headers["User-Agent"] = "construction-db/0.1 (+https://github.com/akashin0730/construction-db)"
for z in sys.argv[1:]:
    zr = s.get(B + "/disc" + z); print("zip", z, zr.status_code, len(zr.content))
    zf = zipfile.ZipFile(io.BytesIO(zr.content))
    for n in zf.namelist():
        if "/Summary/" in n and n.endswith("ixbrl.htm"):
            t = zf.read(n).decode("utf-8")
            print(n, len(t))
            for m in re.finditer(r"<ix:(nonFraction|nonNumeric)([^>]*)>(.*?)</ix:\1>", t, re.S):
                a = m.group(2); val = re.sub(r"<[^>]+>", "", m.group(3)).strip()[:40]
                g = lambda k: (re.search(k + r'="([^"]*)"', a) or [None, ""])[1]
                print(m.group(1)[3], g("name"), g("contextRef"), g("scale"), g("sign"), g("format"), val, sep="\t")
    time.sleep(2)
