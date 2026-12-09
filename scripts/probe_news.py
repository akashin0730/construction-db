"""一時: ニュース元の到達性・robots・RSS件数・日付範囲を調べる。"""
import re, sys, urllib.request, urllib.parse, email.utils, time
UA = "Mozilla/5.0 (compatible; construction-db/0.1; +https://github.com/akashin0730/construction-db)"
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}), timeout=30) as r:
            return r.status, r.headers.get("content-type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, "", b""
    except Exception as e:
        return str(e)[:80], "", b""
def summary(u):
    st, ct, b = get(u)
    t = b.decode("utf-8", "replace")
    items = re.findall(r"<(?:item|entry)[ >].*?</(?:item|entry)>", t, re.S)
    dates = []
    for it in items:
        m = re.search(r"<(?:pubDate|dc:date|published|updated)>(.*?)<", it)
        if m: dates.append(m.group(1).strip())
    title = re.search(r"<title>(?:<!\[CDATA\[)?(.*?)(?:\]\]>)?</title>", items[0], re.S).group(1)[:60] if items else ""
    print(f"{st} {ct[:30]} items={len(items)} first={dates[:1]} last={dates[-1:]} | {title} | {u}")
    return items
FEEDS = sys.argv[1:] if len(sys.argv) > 1 else []
hosts = set()
for u in open("scripts/probe_feeds.txt", encoding="utf-8").read().split():
    if u.startswith("#"): continue
    summary(u); hosts.add(urllib.parse.urlsplit(u).scheme + "://" + urllib.parse.urlsplit(u).netloc)
    time.sleep(1)
print("\n===== robots.txt")
for h in sorted(hosts):
    st, ct, b = get(h + "/robots.txt")
    lines = [l for l in b.decode("utf-8", "replace").splitlines() if l.strip() and not l.startswith("#")]
    print(f"--- {h} {st}"); print("\n".join(lines[:25]))
print("\n===== Google News 過去分")
for q in ["ゼネコン", "大成建設", "工務店 倒産"]:
    for y in [2008, 2012, 2015, 2018, 2020, 2022, 2024, 2025]:
        qq = f"{q} after:{y}-03-01 before:{y}-04-01"
        u = "https://news.google.com/rss/search?" + urllib.parse.urlencode({"q": qq, "hl": "ja", "gl": "JP", "ceid": "JP:ja"})
        items = summary(u)
        if items and y == 2015:
            print("   sample:", re.sub(r"\s+", " ", items[0])[:500])
        time.sleep(2)
