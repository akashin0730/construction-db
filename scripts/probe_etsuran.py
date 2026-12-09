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
if codes:
    d = get(f"{B}/ksGaiyo.do", {"CMD": "init", "sv_licenseNo": codes[0], "caller": "KS"}, "detail.html")
    print(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", d))[:3000])
