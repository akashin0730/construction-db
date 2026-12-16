"""gBizINFO の下見（一時）。トークンは表示しない。"""
import os, re, json, urllib.request, urllib.error
T = os.environ.get("GBIZINFO_TOKEN", "")
print("token length:", len(T))
KAJIMA = "8010401006744"
def get(url, tok=True, n=1500):
    h = {"User-Agent": "construction-db/0.1", "Accept": "application/json, text/html, */*"}
    if tok: h["X-hojinInfo-api-token"] = T
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=60) as r:
            b = r.read(); print("==", r.status, url, r.headers.get("Content-Type"), len(b)); return b
    except urllib.error.HTTPError as e:
        b = e.read(); print("==", e.code, url, b[:300]); return b""
    except Exception as e:
        print("== ERR", url, e); return b""
for u in ["https://info.gbiz.go.jp/hojin/v1/hojin/" + KAJIMA,
          "https://info.gbiz.go.jp/hojin/v2/hojin/" + KAJIMA,
          "https://api.info.gbiz.go.jp/hojin/v2/hojin/" + KAJIMA,
          ]:
    b = get(u); print(b[:1500].decode("utf-8", "replace"))
for u in ["https://info.gbiz.go.jp/hojin/v2/api-docs", "https://info.gbiz.go.jp/hojin/v3/api-docs",
          "https://info.gbiz.go.jp/hojin/api-docs", "https://info.gbiz.go.jp/hojin/swagger-ui.html",
          "https://info.gbiz.go.jp/hojin/swagger-ui/index.html", "https://api.info.gbiz.go.jp/hojin/v3/api-docs",
          "https://api.info.gbiz.go.jp/hojin/swagger-ui/index.html", "https://info.gbiz.go.jp/hojin/v3/api-docs/swagger-config"]:
    b = get(u)
    s = b.decode("utf-8", "replace")
    if s.lstrip().startswith("{"):
        try:
            d = json.loads(s)
            print("servers", d.get("servers"), d.get("host"), d.get("basePath"))
            for p, m in d.get("paths", {}).items():
                for verb, op in m.items():
                    params = [x.get("name") for x in op.get("parameters", [])] if isinstance(op, dict) else []
                    print("  ", verb.upper(), p, params[:30])
        except Exception as e: print("json err", e, s[:500])
    else:
        print(s[:800])
for u in ["https://info.gbiz.go.jp/", "https://info.gbiz.go.jp/hojin/DataDownload", "https://info.gbiz.go.jp/hojin/Download",
          "https://info.gbiz.go.jp/api/index.html", "https://info.gbiz.go.jp/hojin/api_registration/form"]:
    s = get(u, tok=False).decode("utf-8", "replace")
    links = sorted(set(re.findall(r'href="([^"]+)"', s)))
    print(len(s), [l for l in links if re.search(r"download|csv|zip|json|api|v2|Download|policy|kiyaku|terms", l, re.I)][:80])
    print(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", s))[:1500])
