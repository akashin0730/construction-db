"""一時: プレスリリースの取り先を確かめる（robots・RSS・ニュース一覧・過去年）"""
import re, sys, json, datetime as dt, urllib.request, urllib.parse, urllib.robotparser
UA = "Mozilla/5.0 (compatible; construction-db-probe; +https://github.com/akashin0730/construction-db)"
def get(url, n=400000):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja"}), timeout=20)
        b = r.read(n); ct = r.headers.get("Content-Type", "")
        enc = (re.search(r"charset=([\w-]+)", ct) or re.search(rb'charset=["\']?([\w-]+)', b[:3000]))
        enc = (enc.group(1).decode() if isinstance(enc.group(1), bytes) else enc.group(1)) if enc else "utf-8"
        try: t = b.decode(enc, "replace")
        except LookupError: t = b.decode("utf-8", "replace")
        return r.status, r.geturl(), t
    except Exception as e:
        return getattr(e, "code", str(e)[:60]), url, ""
COS = {
 "鹿島": "kajima.co.jp", "大林組": "obayashi.co.jp", "大成建設": "taisei.co.jp", "清水建設": "shimz.co.jp", "竹中工務店": "takenaka.co.jp",
 "長谷工": "haseko.co.jp", "戸田建設": "toda.co.jp", "五洋建設": "penta-ocean.co.jp", "西松建設": "nishimatsu.co.jp", "三井住友建設": "smcon.co.jp",
 "熊谷組": "kumagaigumi.co.jp", "安藤ハザマ": "ad-hzm.co.jp", "東急建設": "tokyu-cnst.co.jp", "奥村組": "okumuragumi.co.jp", "フジタ": "fujita.co.jp",
 "前田建設": "maeda.co.jp", "インフロニア": "infroneer.com", "鴻池組": "konoike.co.jp",
 "積水ハウス": "sekisuihouse.co.jp", "大和ハウス": "daiwahouse.co.jp", "住友林業": "sfc.jp", "積水化学": "sekisui.co.jp", "旭化成ホームズ": "asahi-kasei.co.jp",
 "パナソニックホームズ": "homes.panasonic.com", "ミサワホーム": "misawa.co.jp", "トヨタホーム": "toyotahome.co.jp", "一条工務店": "ichijo.co.jp", "タマホーム": "tamahome.jp", "飯田GHD": "ighd.co.jp", "ヒノキヤ": "hinokiya.jp",
 "関電工": "kandenko.co.jp", "きんでん": "kinden.co.jp", "高砂熱学": "tte-net.com", "九電工": "kyudenko.co.jp", "三機工業": "sanki.co.jp", "ダイダン": "daidan.co.jp", "エクシオ": "exeo.co.jp", "コムシス": "comsys-hd.co.jp",
 "日揮": "jgc.com", "千代田化工": "chiyodacorp.com", "東洋エンジ": "toyo-eng.com",
}
NEWS = re.compile(r'href=["\']([^"\']+)["\'][^>]*>([^<]{0,40}(?:ニュース|プレス|リリース|お知らせ|News|NEWS|Press|IR)[^<]{0,20})<', re.I)
RSS = re.compile(r'<link[^>]+type=["\']application/(?:rss|atom)\+xml["\'][^>]*>', re.I)
out = {}
for name, dom in COS.items():
    base = f"https://www.{dom}/"
    rp = urllib.robotparser.RobotFileParser(); st, _, rob = get(base + "robots.txt", 50000)
    rp.parse(rob.splitlines() if st == 200 else [])
    dis = [l.strip() for l in rob.splitlines() if l.lower().startswith(("disallow", "crawl-delay", "user-agent"))][:8]
    st2, final, top = get(base)
    links = []
    for h, t in NEWS.findall(top):
        u = urllib.parse.urljoin(final, h)
        if u not in [x[0] for x in links]: links.append((u, t.strip()))
    rss = [urllib.parse.urljoin(final, (re.search(r'href=["\']([^"\']+)', l) or [None, ""])[1]) for l in RSS.findall(top)]
    # ニュース一覧を1つ開いて、年アーカイブ（過去何年まで）を数える
    years, nst, nurl = [], None, None
    for u, t in links[:6]:
        if any(k in t for k in ("ニュース", "プレス", "リリース", "News", "Press")) and dom.split(".")[0] in u:
            nst, nurl, page = get(u)
            if nst == 200:
                years = sorted({int(y) for y in re.findall(r'(?<!\d)(19[89]\d|20[0-2]\d)(?:年|/|-|\.|_|\b)', page)})
                rss += [urllib.parse.urljoin(nurl, (re.search(r'href=["\']([^"\']+)', l) or [None, ""])[1]) for l in RSS.findall(page)]
                rss += sorted(set(urllib.parse.urljoin(nurl, x) for x in re.findall(r'href=["\']([^"\']*(?:rss|\.rdf|atom|feed)[^"\']*)', page, re.I)))[:3]
                break
    ok = rp.can_fetch("*", nurl) if nurl else None
    out[name] = dict(robots=st, top=st2, final=final, news=nurl, news_status=nst, robots_ok=ok, years=(years[:1] + years[-1:]) if years else [], rss=sorted(set(rss))[:4], dis=dis)
    print(name, json.dumps(out[name], ensure_ascii=False), flush=True)

print("\n==== TDnet ====")
today = dt.date.today()
for d in (0, 1, 7, 30, 31, 40, 60):
    day = today - dt.timedelta(days=d)
    st, _, t = get(f"https://www.release.tdnet.info/inbs/I_list_001_{day:%Y%m%d}.html")
    print("tdnet", day, st, len(t), (re.search(r'(\d+)件', t) or [None, ""])[0] if t else "")
st, _, t = get("https://www.release.tdnet.info/robots.txt"); print("tdnet robots", st, t[:300])
st, _, t = get("https://www.release.tdnet.info/inbs/I_list_001_%s.html" % today.strftime("%Y%m%d")); print(t[2000:3500])

print("\n==== 配信サイト ====")
for u in ["https://prtimes.jp/robots.txt", "https://prtimes.jp/index.rdf", "https://prtimes.jp/main/html/kiyaku", "https://www.atpress.ne.jp/robots.txt", "https://www.value-press.com/robots.txt", "https://kyodonewsprwire.jp/robots.txt", "https://www.dreamnews.jp/robots.txt"]:
    st, f, t = get(u); print("==", u, st, len(t)); print(t[:700] if "robots" in u or "rdf" in u else re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))[:200])
for kw in ["複製", "転載", "二次利用", "スクレイピング", "クローラ", "RSS"]:
    st, f, t = get("https://prtimes.jp/main/html/kiyaku")
    txt = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t))
    for m in re.finditer(kw, txt): print("PRTIMES規約", kw, txt[max(0, m.start()-120): m.end()+120]); break

print("\n==== 過去分（Wayback）====")
for dom in ["kajima.co.jp/news/press", "obayashi.co.jp/news", "sekisuihouse.co.jp/company/newsobj"]:
    st, _, t = get(f"https://web.archive.org/cdx/search/cdx?url={dom}*&output=json&limit=3&from=2005")
    print("wayback", dom, st, t[:400])
