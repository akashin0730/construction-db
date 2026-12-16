"""gBizINFO の下見 3（一時）。トークンは表示しない。"""
import os, re, io, json, time, zipfile, urllib.request, urllib.error, urllib.parse, http.cookiejar
T = os.environ.get("GBIZINFO_TOKEN", "")
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
H = {"User-Agent": "construction-db/0.1"}
s = op.open(urllib.request.Request("https://info.gbiz.go.jp/hojin/DownloadTop", headers=H), timeout=60).read().decode()
i = s.find("<form"); print(s[i:i+9000])
for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>([^<]*(?:規約|概要|出典)[^<]*)<', s): print("LINK", m.group(1), m.group(2))
t = op.open(urllib.request.Request("https://content.info.gbiz.go.jp/api/index.html", headers=H), timeout=60).read().decode()
for m in re.finditer(r'<a[^>]+href="([^"]+)"[^>]*>\s*([^<]*(?:規約|変更点)[^<]*)<', t): print("LINK", m.group(1), m.group(2))
