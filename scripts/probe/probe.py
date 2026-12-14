#!/usr/bin/env python3
"""調査用: クラウドから届かないサイトの中身を Actions で見る（あとで消す）。"""
import io, os, re, sys, time, zipfile, urllib.parse, urllib.request, json, html as H
UA = "Mozilla/5.0 (construction-db research; +https://github.com/akashin0730/construction-db)"

def get(u, timeout=60):
    with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}), timeout=timeout) as r:
        return r.geturl(), r.read(), r.headers.get("Content-Type", "")

def dec(b):
    for e in ("utf-8", "cp932", "euc-jp"):
        try: return b.decode(e)
        except Exception: pass
    return b.decode("utf-8", "replace")

def links(s, base):
    for m in re.finditer(r"<a\b[^>]*?href\s*=\s*[\"']?([^\"'\s>#]+)[^>]*>(.*?)(?=</a|<a\b)", s, re.I | re.S):
        yield urllib.parse.urljoin(base, m.group(1).strip()), re.sub(r"<[^>]+>|\s+", " ", m.group(2)).strip()[:80]

def crawl(start, kw, depth=2, maxpages=40, show_all=False):
    print("=" * 30, start, kw)
    host = urllib.parse.urlparse(start).netloc
    seen, q = set(), [(start, 0)]
    while q and len(seen) < maxpages:
        u, d = q.pop(0)
        if u in seen: continue
        seen.add(u)
        try: f, b, ct = get(u)
        except Exception as e: print("NG", u, e); continue
        s = dec(b)
        t = re.search(r"<title>(.*?)</title>", s, re.I | re.S)
        print(f"\n## d{d} {f} [{ct}] {t.group(1).strip()[:80] if t else ''}")
        for fm in re.finditer(r"<form\b[^>]*>", s, re.I):
            print("  FORM", fm.group(0)[:200])
        for im in re.finditer(r"<(input|select)\b[^>]*name=[\"']?([^\"'\s>]+)[^>]*>", s, re.I):
            print("  FIELD", im.group(1), im.group(2), im.group(0)[:140])
        for a, txt in links(s, f):
            hit = re.search(kw, txt + " " + a)
            if hit or show_all:
                print(f"  - {txt} | {a}")
            if hit and d < depth and urllib.parse.urlparse(a).netloc == host and not re.search(r"\.(pdf|xlsx?|zip|csv|docx?)$", a, re.I):
                q.append((a, d + 1))
        time.sleep(1)

def edinet(doc):
    key = os.environ.get("EDINET_API_KEY")
    u = f"https://api.edinet-fsa.go.jp/api/v2/documents/{doc}?type=1&Subscription-Key={key}"
    _, b, _ = get(u, 120)
    z = zipfile.ZipFile(io.BytesIO(b))
    inst = [n for n in z.namelist() if "PublicDoc/" in n and n.endswith(".xbrl")][0]
    x = dec(z.read(inst))
    names = sorted(set(re.findall(r"<(jpcrp[\w]*_cor:\w*TextBlock)\b", x)))
    print("TEXTBLOCKS", doc, len(names))
    for n in names: print("  ", n)
    for n in names:
        if re.search(r"Shareholder|Investment|Shareholding", n):
            m = re.search(rf"<{n}\b[^>]*>(.*?)</{n}>", x, re.S)
            t = re.sub(r"<[^>]+>", " ", H.unescape(H.unescape(m.group(1)))) if m else ""
            print("\n####", n, "\n", re.sub(r"\s+", " ", t)[:3000])

def raw(u, n=6000):
    f, b, ct = get(u)
    s = dec(b)
    print("=" * 30, "RAW", f, ct, len(b))
    print(s[:n])

def post(u, data, n=12000):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(u, data=body, headers={"User-Agent": UA, "Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(req, timeout=90) as r:
        s = dec(r.read())
    print("=" * 30, "POST", u, data, len(s))
    s = re.sub(r"<script.*?</script>|<style.*?</style>", "", s, flags=re.S)
    print(s[:n])

def options(u, n=4000):
    f, b, ct = get(u)
    s = dec(b)
    for m in re.finditer(r"<select\b[^>]*name=[\"']?(\w+)[^>]*>(.*?)</select>", s, re.S | re.I):
        print("SELECT", m.group(1), re.findall(r"<option[^>]*value=[\"']?([^\"'>]*)[^>]*>([^<]*)", m.group(2))[:80])

if __name__ == "__main__":
    for line in open(sys.argv[1], encoding="utf-8"):
        line = line.strip()
        if not line or line.startswith("#"): continue
        p = line.split("\t")
        try:
            if p[0] == "edinet": edinet(p[1])
            elif p[0] == "raw": raw(p[1], int(p[2]) if len(p) > 2 else 6000)
            elif p[0] == "options": options(p[1])
            elif p[0] == "post": post(p[1], json.loads(p[2]), int(p[3]) if len(p) > 3 else 12000)
            else: crawl(p[1], p[2], int(p[3]) if len(p) > 3 else 2, int(p[4]) if len(p) > 4 else 40, len(p) > 5)
        except Exception as e:
            print("ERROR", line, e)
