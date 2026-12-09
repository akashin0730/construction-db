"""一時: 各社ニュース一覧の構造と、PR TIMES の会社別RSS・カテゴリ・サイトマップを確かめる"""
import re, sys, urllib.request, urllib.parse
UA = "construction-db/0.1 (+https://github.com/akashin0730/construction-db)"
def get(url, n=600000):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"}), timeout=25)
        b = r.read(n); m = re.search(rb'charset=["\']?([\w-]+)', b[:4000]); enc = (r.headers.get_content_charset() or (m.group(1).decode() if m else "utf-8"))
        try: return r.status, r.geturl(), b.decode(enc, "replace")
        except LookupError: return r.status, r.geturl(), b.decode("utf-8", "replace")
    except Exception as e: return getattr(e, "code", str(e)[:80]), url, ""
def show(url, n=1500, grep=None):
    st, f, t = get(url)
    print(f"\n######## {url} -> {st} {f} len={len(t)}")
    if grep:
        for m in list(re.finditer(grep, t))[:12]: print("  ~", re.sub(r"\s+", " ", t[max(0, m.start()-150): m.end()+150]))
    else:
        body = t[t.find("<body"):] if "<body" in t else t
        print(re.sub(r"\s+", " ", body)[:n])
# PR TIMES
show("https://prtimes.jp/index.rdf", grep=r"<item ")
show("https://prtimes.jp/sitemap.xml", 2000)
show("https://prtimes.jp/main/action.php?run=html&page=searchkey&search_word=%E5%A4%A7%E5%92%8C%E3%83%8F%E3%82%A6%E3%82%B9%E5%B7%A5%E6%A5%AD", grep=r"company_id[/=]\d+")
show("https://prtimes.jp/companyrdf.php?company_id=1", 800)
show("https://prtimes.jp/main/html/searchbiscate/busi_cate_id/006", grep=r'href="/main/html/rd/p/')
# 社別ニュース一覧: 日付つきリンクの周辺と、年アーカイブへのリンク
DATE = r"(?:19|20)\d{2}\s*[年./-]\s*\d{1,2}\s*[月./-]\s*\d{1,2}"
for u in sys.argv[1:] or """https://www.obayashi.co.jp/news/ https://www.taisei.co.jp/about_us/wn/ https://www.shimz.co.jp/company/about/news-release/ https://www.takenaka.co.jp/news/ https://www.haseko.co.jp/hc/information/press/ https://www.kumagaigumi.co.jp/news/ https://www.ad-hzm.co.jp/news/ https://www.maeda.co.jp/news/ https://www.daiwahouse.co.jp/about/release/ https://www.ichijo.co.jp/news/ https://www.asahi-kasei.com/jp/news/2026 https://www.tte-net.com/newsrelease/index.html https://www.sanki.co.jp/news/ https://www.daidan.co.jp/news/ https://www.comsys-hd.co.jp/news/ https://www.jgc.com/jp/news/ https://www.chiyodacorp.com/jp/media/ https://www.toyo-eng.com/jp/ja/company/news/ https://www.toda.co.jp/news/ https://www.penta-ocean.co.jp/news/ https://www.arsocia.co.jp/news/ https://www.fujita.co.jp/information/ https://www.sekisui.co.jp/news/ https://www.tamahome.jp/news/ https://www.ighd.co.jp/news/ https://www.exeo.co.jp/news/ https://www.nishimatsu.co.jp/news/ https://www.sumitomoforestry.co.jp/news/ https://homes.panasonic.com/company/news/ https://www.kyudenko.co.jp/news/ https://www.craftia.co.jp/news/ https://www.okumuragumi.co.jp/news/ https://www.tokyu-cnst.co.jp/news/ https://www.konoike.co.jp/news/ https://www.openhouse-group.co.jp/news/ https://www.taikisha.co.jp/news/""".split():
    st, f, t = get(u)
    ds = [m for m in re.finditer(DATE, t)]
    yrs = sorted(set(re.findall(r'href=["\']([^"\']*(?:19|20)\d{2}[^"\']*)["\']', t)), key=len)[:25]
    print(f"\n######## {u} -> {st} {f} len={len(t)} dates={len(ds)}")
    for m in ds[:3]: print("  ~", re.sub(r"\s+", " ", t[max(0, m.start()-250): m.end()+300]))
    print("  年リンク:", [y for y in yrs if re.search(r"(?:19|20)\d{2}", y)][:25])
