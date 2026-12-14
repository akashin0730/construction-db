"""一時調査: 各地方整備局の入札結果ページを辿り、Excel等のリンクと見本を保存する（PR前に消す）。"""
import re, sys, json, urllib.request, urllib.parse, ssl
from pathlib import Path
OUT = Path("probe/out"); OUT.mkdir(parents=True, exist_ok=True)
UA = "construction-db/0.1 (+https://github.com/akashin0730/construction-db)"
START = {
 "thr": "http://www.thr.mlit.go.jp/Bumon/B00013/K00730/nyusatu/nyusatukekka/index.html",
 "ktr": "http://www.ktr.mlit.go.jp/kyoku/bid/data/index.htm",
 "hrr": "http://www.hrr.mlit.go.jp/keiyaku/kekka.html",
 "cbr": "http://www.cbr.mlit.go.jp/contract/nyusatsu_result/index.htm",
 "kkr": "http://www.kkr.mlit.go.jp/n_info/nyusatukekka/index.html",
 "cgr": "http://www.cgr.mlit.go.jp/hattyu/result/index.htm",
 "skr": "http://www.skr.mlit.go.jp/send/nyuusatu/index.html",
 "qsr": "https://www.qsr.mlit.go.jp/nyusatu_joho/keiyaku/nyusatu_data/index.html",
 "hkd": "http://www.hkd.mlit.go.jp/topics/nyuusatu/kekka/kouji/data.html",
 "ogb": "http://www.dc.ogb.go.jp/Kyoku/Contract/",
 "mlit": "https://www.mlit.go.jp/chotatsu/chotatsujyouhou.html",
}
ctx = ssl.create_default_context()
def get(u):
    for v in (u, u.replace("http://", "https://", 1)):
        try:
            with urllib.request.urlopen(urllib.request.Request(v, headers={"User-Agent": UA}), timeout=60, context=ctx) as r:
                return r.geturl(), r.read()
        except Exception as e:
            err = e
    raise err
def dec(b):
    for enc in ("utf-8", "cp932", "euc-jp"):
        try: return b.decode(enc)
        except Exception: pass
    return b.decode("utf-8", "replace")
report = {}
for k, u in START.items():
    d = OUT / k; d.mkdir(exist_ok=True)
    rep = {"start": u, "pages": [], "files": []}
    try:
        seen = set(); queue = [(u, 0)]
        while queue and len(seen) < 25:
            url, depth = queue.pop(0)
            if url in seen: continue
            seen.add(url)
            try: final, body = get(url)
            except Exception as e:
                rep["pages"].append({"url": url, "error": str(e)}); continue
            html = dec(body)
            rep["pages"].append({"url": final, "len": len(body)})
            (d / f"page{len(seen):02d}.html").write_text(html, encoding="utf-8")
            for href, text in re.findall(r'<a[^>]+href="([^"#]+)"[^>]*>(.*?)</a>', html, re.S | re.I):
                a = urllib.parse.urljoin(final, href.strip()); t = re.sub(r"<[^>]+>|\s+", " ", text).strip()
                if re.search(r"\.(xlsx?|csv|zip)$", a, re.I):
                    rep["files"].append({"url": a, "text": t[:80], "page": final})
                elif depth < 2 and re.search(r"\.html?$|/$", a) and urllib.parse.urlparse(a).netloc == urllib.parse.urlparse(final).netloc \
                        and re.search(r"入札|結果|契約|工事|年度|月|data|kekka|nyusa", t + a, re.I):
                    queue.append((a, depth + 1))
        # 見本: 工事っぽい最新のExcel 3つ
        fs = [f for f in rep["files"] if re.search(r"xlsx?$|csv$", f["url"], re.I)]
        pick = [f for f in fs if re.search(r"工事", f["text"])][:3] or fs[:3]
        for i, f in enumerate(pick):
            try:
                _, b = get(f["url"]); ext = f["url"].rsplit(".", 1)[-1]
                (d / f"sample{i}.{ext}").write_bytes(b); f["saved"] = f"sample{i}.{ext}"
            except Exception as e: f["error"] = str(e)
    except Exception as e:
        rep["error"] = str(e)
    report[k] = rep
    print(k, len(rep["pages"]), "pages", len(rep["files"]), "files", file=sys.stderr)
(OUT / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
