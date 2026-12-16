"""gBizINFO の下見 2（一時）。トークンは表示しない。"""
import os, re, json, time, urllib.request, urllib.error
T = os.environ.get("GBIZINFO_TOKEN", "")
KAJIMA = "8010401006744"
B = "https://api.info.gbiz.go.jp/hojin"
def get(url, tok=True):
    h = {"User-Agent": "construction-db/0.1", "Accept": "application/json, text/html, */*"}
    if tok: h["X-hojinInfo-api-token"] = T
    t = time.time()
    try:
        with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=120) as r:
            b = r.read(); print("==", r.status, url, r.headers.get("Content-Type"), len(b), f"{time.time()-t:.1f}s", dict((k, v) for k, v in r.headers.items() if 'rate' in k.lower() or 'limit' in k.lower())); return b
    except urllib.error.HTTPError as e:
        b = e.read(); print("==", e.code, url, b[:300]); return b""
    except Exception as e:
        print("== ERR", url, e); return b""
def short(o, n=3):
    if isinstance(o, dict): return {k: short(v, n) for k, v in o.items()}
    if isinstance(o, list): return [short(x, n) for x in o[:n]] + ([f"...+{len(o)-n}"] if len(o) > n else [])
    return o
# 1) スキーマ: v2 の各サブパス
for sub in ["", "/certification", "/commendation", "/corporation", "/finance", "/patent", "/procurement", "/subsidy", "/workplace"]:
    b = get(f"{B}/v2/hojin/{KAJIMA}{sub}?metadata_flg=true")
    if b: print(json.dumps(short(json.loads(b)), ensure_ascii=False)[:3500])
# 2) 検索パラメータの全量と updateInfo の応答
d = json.loads(get("https://info.gbiz.go.jp/hojin/v3/api-docs", tok=False))
for p in ["/v2/hojin", "/v2/hojin/updateInfo/subsidy"]:
    op = d["paths"][p]["get"]
    print(p, op.get("summary"), op.get("description"))
    for x in op.get("parameters", []): print("   ", x.get("name"), x.get("description"), x.get("schema"))
for p in ["subsidy", "procurement", "commendation", "certification", "workplace", "patent", "finance", ""]:
    b = get(f"{B}/v2/hojin/updateInfo{'/' + p if p else ''}?from=20261201&to=20261210&page=1")
    if b:
        j = json.loads(b); print(p, {k: v for k, v in j.items() if k != "hojin-infos"}, "n=", len(j.get("hojin-infos") or []))
        print(json.dumps(short(j, 1), ensure_ascii=False)[:1500])
# 3) 検索で建設業×補助金ありが絞れるか
for q in ["subsidy=true&prefecture=13&limit=5", "business_item=124&limit=5&page=1"]:
    b = get(f"{B}/v2/hojin?{q}")
    if b: j = json.loads(b); print(q, {k: v for k, v in j.items() if k != "hojin-infos"}, len(j.get("hojin-infos") or []))
# 4) 一括ダウンロードと利用規約のページ
for u in ["https://info.gbiz.go.jp/hojin/DownloadTop", "https://content.info.gbiz.go.jp/api/index.html"]:
    s = get(u, tok=False).decode("utf-8", "replace")
    links = sorted(set(re.findall(r'(?:href|action|src)="([^"]+)"', s)))
    print([l for l in links if not re.search(r"\.(css|png|svg|jpg|ico|woff2?)$|fonts\.", l)][:150])
    txt = re.sub(r"\s+", " ", re.sub(r"<script.*?</script>|<style.*?</style>", " ", s, flags=re.S))
    txt = re.sub(r"<[^>]+>", " ", txt); txt = re.sub(r"\s+", " ", txt)
    print(txt[:6000])
