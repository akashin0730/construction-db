"""gBizINFO の下見 4（一時）。トークンは表示しない。一括ダウンロードの形を見る。"""
import os, re, io, json, time, zipfile, shutil, urllib.request, urllib.error, urllib.parse, http.cookiejar
T = os.environ.get("GBIZINFO_TOKEN", "")
cj = http.cookiejar.CookieJar(); op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(cj))
H = {"User-Agent": "construction-db/0.1"}
s = op.open(urllib.request.Request("https://info.gbiz.go.jp/hojin/DownloadTop", headers=H), timeout=60).read().decode()
i = s.find('id="down"'); f = s[i:s.find("</form>", i)]
print(re.sub(r"\n\s*\n", "\n", re.sub(r"<(?!input|select|option|button)[^>]+>", "", f))[:5000])
action = "https://info.gbiz.go.jp" + re.search(r'action="([^"]+)"', s[i-200:i+200]).group(1)
names = re.findall(r'<input[^>]*name="([^"]+)"[^>]*>', f)
print("names", sorted(set(names)), "action", action.split(";")[0])
vals = re.findall(r'name="downfile"[^>]*value="([^"]+)"', f)
print("downfile values", vals)
tokname = next((n for n in names if re.search("token|Token|accessKey|key", n)), None)
print("token field", tokname)
os.makedirs("/tmp/g", exist_ok=True)
for v in vals:
    form = {}
    for m in re.finditer(r'<input[^>]*type="hidden"[^>]*>', f):
        n = re.search(r'name="([^"]+)"', m.group(0)); val = re.search(r'value="([^"]*)"', m.group(0))
        if n: form[n.group(1)] = val.group(1) if val else ""
    form["downfile"] = v
    for n in set(names):
        if re.search("meta", n, re.I): form[n] = form.get(n) or "0"
        if re.search("char|moji|encod", n, re.I): form[n] = form.get(n) or "UTF-8"
    # ラジオ値は1つ目を既定に
    for n in set(names):
        if n not in form and n != "downfile":
            rv = re.findall(rf'name="{re.escape(n)}"[^>]*value="([^"]+)"', f)
            if rv: form[n] = rv[-1] if re.search("meta", n, re.I) else rv[0]
    if tokname: form[tokname] = T
    show = {k: (v2 if k != tokname else "***") for k, v2 in form.items()}
    print("POST", v, show)
    t0 = time.time()
    try:
        r = op.open(urllib.request.Request(action, data=urllib.parse.urlencode(form).encode(), headers=H), timeout=1800)
        print("  status", r.status, r.headers.get("Content-Type"), r.headers.get("Content-Length"), r.headers.get("Content-Disposition"))
        p = f"/tmp/g/{v}.bin"
        with open(p, "wb") as w: shutil.copyfileobj(r, w, 1 << 20)
        sz = os.path.getsize(p); print("  size", sz, f"{time.time()-t0:.0f}s")
        if zipfile.is_zipfile(p):
            z = zipfile.ZipFile(p)
            for zi in z.infolist()[:5]:
                print("   zip:", zi.filename, zi.file_size)
                with z.open(zi) as zf:
                    head = zf.read(3000).decode("utf-8", "replace")
                    print("   ", head[:1500].replace("\n", "\n    "))
        else:
            print(open(p, "rb").read(800).decode("utf-8", "replace"))
        os.remove(p)
    except urllib.error.HTTPError as e:
        print("  HTTP", e.code, e.read()[:300])
    except Exception as e:
        print("  ERR", e)
    time.sleep(5)
