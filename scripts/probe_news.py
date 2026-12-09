"""一時: 過去分の深さ(WP REST / paged feed / sitemap)と規約ページ。"""
import re, urllib.request, time, json
UA = "Mozilla/5.0 (compatible; construction-db/0.1; +https://github.com/akashin0730/construction-db)"
def get(u):
    try:
        with urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": UA}), timeout=30) as r:
            return r.status, dict(r.headers), r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers or {}), ""
    except Exception as e:
        return str(e)[:80], {}, ""
def feed(u):
    st, h, t = get(u)
    d = re.findall(r"<pubDate>(.*?)<", t)
    print(st, len(re.findall("<item", t)), d[:1], d[-1:], u)
for base in ["https://www.decn.co.jp", "https://www.kensetsunews.com/web", "https://www.kensetsunews.com", "https://www.globalconstructionreview.com"]:
    st, h, t = get(base + "/wp-json/wp/v2/posts?per_page=100&_fields=id,date,link,title,categories")
    print("REST", st, {k: v for k, v in h.items() if k.lower().startswith("x-wp")}, t[:300].replace("\n", " "))
    st, h, t = get(base + "/wp-json/wp/v2/posts?per_page=1&order=asc&_fields=id,date,link,title")
    print("REST oldest", st, t[:300])
    for p in [2, 10, 50, 200, 1000]:
        feed(base + f"/feed?paged={p}"); time.sleep(1)
    for sm in ["/sitemap.xml", "/sitemap_index.xml", "/wp-sitemap.xml"]:
        st, h, t = get(base + sm)
        locs = re.findall(r"<loc>(.*?)</loc>", t)
        print("SITEMAP", st, sm, len(locs), locs[:3], locs[-2:])
    time.sleep(1)
for u in ["https://www.decn.co.jp/", "https://www.kensetsunews.com/", "https://xtech.nikkei.com/", "https://www.tsr-net.co.jp/"]:
    st, h, t = get(u)
    for href, txt in re.findall(r'<a[^>]+href="([^"]+)"[^>]*>([^<]{0,40})</a>', t):
        if re.search(r"規約|著作|ポリシー|policy|copyright|リンク|免責|RSS", txt + href, re.I):
            print("POLICY", u, href, txt.strip())
for u in ["https://www.decn.co.jp/?page_id=183", "https://www.kensetsunews.com/web/copyright"]:
    pass
