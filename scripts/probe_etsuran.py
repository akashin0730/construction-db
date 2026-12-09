"""一時: 国交省 etsuran の一覧・詳細ページの構造を確かめる（数リクエストだけ）。"""
import re, time, urllib.parse, urllib.request, http.cookiejar, pathlib
B = "https://etsuran2.mlit.go.jp/TAKKEN"
out = pathlib.Path("probe"); out.mkdir(exist_ok=True)
cj = http.cookiejar.CookieJar()
op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
op.addheaders = [("User-Agent", "construction-db/0.1 (+https://github.com/akashin0730/construction-db)")]
def get(url, data=None, name=None):
    time.sleep(2)
    body = op.open(url, data=urllib.parse.urlencode(data, encoding="cp932").encode() if data else None, timeout=120).read()
    if name: (out / name).write_bytes(body)
    return body.decode("cp932", "replace")
top = get(f"{B}/kensetuKensaku.do?outPutKbn=1", name="search_form.html")
form = {"CMD": "search", "caller": "KS", "rdoSelect": "1", "rdoSelectJoken": "1", "rdoSelectSort": "1", "sortValue": "2",
        "comNameKanaOnly": "", "comNameKanjiOnly": "", "licenseNoFrom": "", "licenseNoTo": "", "keyWord": "",
        "dispCount": "10", "dispPage": "1", "licenseNoKbn": "00", "kenCode": "", "choice": "", "gyosyu": "", "gyosyuType": ""}
r = get(f"{B}/kensetuKensaku.do", form, "list.html")
codes = re.findall(r"js_ShowDetail\('(\d{8})'\)", r)
print("count", re.search(r'id="resultCount"[^>]*value="(\d+)"', r), codes[:3])
for m in re.finditer(r"function js_ShowDetail.*?\}", r, re.S): print(m.group(0))
for m in re.finditer(r"<form[^>]*>", r): print(m.group(0))
for m in re.finditer(r'<input[^>]*type="hidden"[^>]*>', r): print(m.group(0))
rows = re.findall(r"<tr>\s*<td.*?</tr>", r, re.S)
print("ROW0", rows[0][:1500] if rows else None)
hidden = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*type="hidden"[^>]*value="([^"]*)"', r))
for attempt, extra in enumerate([{"CMD": ""}, {"CMD": "init"}]):
    f = hidden | {"sv_licenseNo": codes[0]} | extra
    d = get(f"{B}/ksGaiyo.do", f)
    for enc in ("cp932", "euc-jp"):
        t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", d.encode("cp932", "replace").decode(enc, "replace") if False else d))
    raw = (out / "x").write_text("") or None
    print("DETAIL", attempt, extra, re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", d))[:4000])
