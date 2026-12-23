"""民間の建設物件（誰が・どこで・何を建てるか）を集めて、点（物件）と線（施主・設計・施工）にする。

取り方は2つ。
  1. 届出の一覧（scripts/project_sources.json の notices）
     中高層建築物の条例で、建てる前に現地に「建築計画のお知らせ」の標識を出し、役所に届け出る。その届出の一覧を役所が公開している。
     - 東京都（都が受け付ける大規模な建物）と都内の区市: オープンデータの CSV（CC BY）。建物名・場所・高さ・延べ面積・着工予定・用途
     - 横浜市: 月ごとの PDF。建築主（会社名と本店住所）・場所・用途・階数・延べ面積
     - 千葉市: 月ごとの PDF。建築主・設計者・工事施工者・場所・用途・階数・延べ面積・着工/完了予定
     建築主が個人のときは名前を載せない（会社・法人だけ）。
  2. 見出し（DBにすでにあるもの。新しく取りに行かない）
     - 業界紙のニュース（public/data/news.parquet: 日刊建設工業新聞・建設通信新聞）の「○○／××ビル／竹中工務店で着工」のような見出し
     - 各社のプレスリリース（public/data/event_construction.parquet）の「○○を受注」「○○が竣工」
     見出しから 施主・物件名・施工者・設計者・段階（計画/着工/竣工/受注/落札）・市区町村 を読む。読み取りは推定なので確からしさ C。

会社の名寄せ（法人番号）:
  - 届出の会社名: 企業マスタ（build/company.parquet、国税庁の全法人）で商号が一致し、本店の住所（届出に書いてあれば都道府県・市区町村）で1社に絞れたもの → B
  - 見出しの略称（「竹中工務店」「鹿島」「長谷工」）: ontology/companies.yaml の呼び名と、建設業許可のある会社の商号 → C
場所: 国土地理院の住所検索 API（msearch.gsi.go.jp）で緯度経度にする。結果は build/geocode_cache.json に残して次から聞かない。

  python scripts/projects.py fetch [--minutes N]          届出の一覧を build/projects_raw/ に取る（前回分は Releases の projects_raw.tar.gz）
  python scripts/projects.py pack | unpack
  python scripts/projects.py publish [--master build/company.parquet] [--no-geocode]
      → public/data/project_construction.parquet（1行 = 1物件）
        public/data/project_party_construction.parquet（1行 = 物件×会社×役割。会社カードの「物件」タブ用に物件の列も持つ）
        public/data/projects_stats.json
  python scripts/projects.py check "見出し"               見出しの読み取りを試す
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
import sys
import tarfile
import time
import unicodedata
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, http_get, log, now_jst  # noqa: E402
from ontology import LEGAL_WORDS, houjin_key  # noqa: E402

DATA = PUBLIC / "data"
RAW = BUILD / "projects_raw"
SOURCES = Path(__file__).resolve().parent / "project_sources.json"
GEOCACHE = BUILD / "geocode_cache.json"
GSI = "https://msearch.gsi.go.jp/address-search/AddressSearch?q="

PREFS = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県", "埼玉県", "千葉県", "東京都", "神奈川県",
         "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県", "静岡県", "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県",
         "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県", "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県",
         "熊本県", "大分県", "宮崎県", "鹿児島県", "沖縄県"]


def nfkc(s) -> str:
    return unicodedata.normalize("NFKC", str(s or "")).strip()


def sources() -> list[dict]:
    return json.loads(SOURCES.read_text(encoding="utf-8"))["notices"]


def decode(b: bytes) -> str:
    for enc in ("utf-8-sig", "cp932"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", "replace")


# ---------------------------------------------------------------- 取得
def index_load() -> dict:
    p = RAW / "index.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def index_save(idx: dict) -> None:
    RAW.mkdir(parents=True, exist_ok=True)
    (RAW / "index.json").write_text(json.dumps(idx, ensure_ascii=False, indent=1), encoding="utf-8")


def save_raw(idx: dict, src: str, url: str, body: bytes, ext: str, title: str = "", keep_versions: bool = False) -> None:
    """取った元ファイルを残す。CSV は同じ URL を上書き（いつも全期間が入っている）、PDF は名前が月ごとに変わるので全部残す。"""
    h = hashlib.sha256(body).hexdigest()[:16]
    name = hashlib.sha1(url.encode()).hexdigest()[:12] + (("_" + h) if keep_versions else "") + ext
    d = RAW / src
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_bytes(body)
    key = url + ("#" + h if keep_versions else "")
    idx[key] = {"source": src, "url": url, "file": f"{src}/{name}", "sha": h, "title": title, "fetched": now_jst().isoformat()}


def fetch_ckan(idx: dict, s: dict) -> int:
    api = s["api"]
    if s["kind"] == "ckan_package":
        pkgs = [json.loads(http_get(api + "package_show?id=" + s["package"]))["result"]]
    else:
        res = json.loads(http_get(api + "package_search?rows=100&q=" + urllib.parse.quote(s["q"])))["result"]["results"]
        pkgs = [p for p in res if "標識設置届" in p["title"] and p["name"] not in s.get("exclude_packages", [])]
    n = 0
    for p in pkgs:
        org = (p.get("organization") or {}).get("title") or ""
        for r in p["resources"]:
            if (r.get("format") or "").lower() != "csv":
                continue
            try:
                body = http_get(r["url"], timeout=40, retries=2)
            except Exception as e:  # noqa: BLE001  区のサーバーがつながらないことがある（中野区）→ 前回の分を使う
                log(f"  取れない {org} {r['url']}: {e}")
                continue
            save_raw(idx, s["id"], r["url"], body, ".csv", f"{org}|{p['name']}|{r.get('name') or ''}")
            n += 1
    return n


def fetch_pdfs(idx: dict, s: dict) -> int:
    urls = []
    if s["kind"] == "pdf_index":
        html = decode(http_get(s["page"]))
        urls = [urllib.parse.urljoin(s["page"], m) for m in re.findall(s["link_re"], html)]
    else:
        y = now_jst().year - 2018
        for r in range(s.get("from_reiwa", y), y + 1):
            for m in range(1, 13):
                urls.append(s["pattern"].format(r=r, m=m))
    n = 0
    seen = {v["url"] for v in idx.values()}
    for u in dict.fromkeys(urls):
        # 千葉市の過去の月は一度取れたらもう取らない（今月と先月だけ取り直す）
        if s["kind"] == "pdf_pattern" and u in seen and not any(u.endswith(f"-{m}_tyuukousou.pdf") for m in recent_months()):
            continue
        try:
            body = http_get(u, timeout=60, retries=1)
        except Exception:  # noqa: BLE001  まだ出ていない月は 404
            continue
        if body[:4] != b"%PDF":
            continue
        save_raw(idx, s["id"], u, body, ".pdf", keep_versions=True)
        n += 1
        time.sleep(1)
    return n


def recent_months() -> list[int]:
    m = now_jst().month
    return [m, (m - 2) % 12 + 1]


def cmd_fetch(a) -> None:
    idx = index_load()
    for s in sources():
        try:
            n = fetch_ckan(idx, s) if s["kind"].startswith("ckan") else fetch_pdfs(idx, s)
            log(f"{s['id']}: {n} ファイル")
        except Exception as e:  # noqa: BLE001  1つの役所が落ちていても、ほかは続ける
            log(f"{s['id']}: 取れない {e}")
    index_save(idx)


def cmd_pack(a) -> None:
    with tarfile.open(BUILD / "projects_raw.tar.gz", "w:gz") as t:
        t.add(RAW, arcname="projects_raw")


def cmd_unpack(a) -> None:
    p = BUILD / "projects_raw.tar.gz"
    if p.exists():
        with tarfile.open(p) as t:
            t.extractall(BUILD, filter="data")


# ---------------------------------------------------------------- 届出の一覧を読む
def wareki(s) -> str | None:
    """R8.4.3 / R08/11/2 / R8.12上旬 / 令和8年4月1日 / 2026-04-01 → YYYY-MM-DD（上旬・中旬・下旬は1日・11日・21日）"""
    t = nfkc(s)
    if not t or t in ("未定", "-"):
        return None
    m = re.match(r"(\d{4})[-/.](\d{1,2})(?:[-/.](\d{1,2}))?", t)
    if m:
        return f"{int(m[1]):04d}-{int(m[2]):02d}-{int(m[3] or 1):02d}"
    m = re.match(r"(?:R|令和)\s*(\d{1,2}|元)[年./](\d{1,2})(?:[月./](\d{1,2}))?", t)
    if not m:
        return None
    y = 2018 + (1 if m[1] == "元" else int(m[1]))
    d = int(m[3]) if m[3] else {"上旬": 1, "中旬": 11, "下旬": 21}.get(next((w for w in ("上旬", "中旬", "下旬") if w in t), ""), 1)
    try:
        return f"{y:04d}-{int(m[2]):02d}-{d:02d}"
    except ValueError:
        return None


def num(s) -> float | None:
    t = nfkc(s).replace(",", "").replace("㎡", "").replace("m", "").replace("階", "").replace("戸", "").replace("棟", "").strip()
    m = re.match(r"-?\d+(\.\d+)?", t)
    return float(m[0]) if m else None


# これを超える値は書き間違いか読み違いとみて「分からない」にする（国内でいちばん高いビルが約330m、1棟の延べ面積は大きくても約46万㎡）
LIMITS = {"height": 400, "area": 500_000, "floors": 80}
CIRCLED = re.compile(r"[\u2460-\u2473]")   # ①〜⑳


def measure(s, kind: str) -> float | None:
    """届出の表の 高さ・延べ面積・階数。1つの欄に何棟分も書いてあることがある（「①65②37.95」「B棟：24.161、C棟：21.361」）。
    高さと階数はいちばん高い棟、延べ面積は全棟の合計にする。読み切れない・ありえない値は None。
    丸数字は NFKC でふつうの数字になり、となりの値とくっつく（①65②37.95 → 165237.95）ので、先に区切りに替える。"""
    t = nfkc(CIRCLED.sub("|", str(s or "")).replace("㎡", " ").replace("m²", " "))
    t = re.sub(r"\d+(?=\s*(?:号|棟|期|街区|工区))", "", t)            # 棟の番号（「1号棟：24.1」）
    t = re.sub(r"B\d+(?:階|F)?", " ", t)                             # 地下の階数（「B1・21」は地上21階）
    t = re.sub(r"(?<![\d.])(\d{1,3})、(?=\d{3}(?!\d))", r"\1,", t)   # 桁区切りが読点（16、120.54）
    vals = []
    for x in re.findall(r"\d[\d,.]*", t):
        x = re.sub(r",(\d{2})$", r".\1", x.rstrip(",."))             # 小数点がコンマ（17,800,00）
        if not re.fullmatch(r"\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?", x):
            return None
        vals.append(float(x.replace(",", "")))
    if not vals or (kind == "area" and len(vals) > 1 and re.search(r"[~〜]", t)):
        return None
    v = round(sum(vals), 3) if kind == "area" else max(vals)
    return v if 0 < v <= LIMITS[kind] else None


def find_col(header: list[str], *names: str) -> int | None:
    h = [nfkc(x).replace(" ", "").replace("　", "") for x in header]
    for n in names:   # 同じ名前の列を先に（「用途」と「用途地域」）
        if n in h:
            return h.index(n)
    for n in names:
        for i, x in enumerate(h):
            if x.startswith(n):
                return i
    return None


def parse_csv(text: str, s: dict, meta: dict) -> list[dict]:
    rows = list(csv.reader(io.StringIO(text)))
    hi = next((i for i, r in enumerate(rows[:10]) if any("建築物の名称" in (c or "") for c in r)), None)
    if hi is None:
        log(f"  見出しが見つからない: {meta['url']}")
        return []
    H = rows[hi]
    c = {k: find_col(H, *v) for k, v in {
        "name": ("建築物の名称",), "received": ("受付年月日",), "posted": ("設置年月日",), "address": ("建築敷地地名地番", "建築敷地_地名地番", "建築敷地"),
        "city": ("所在地_市区町村",), "lat": ("緯度",), "lon": ("経度",), "use": ("主要用途",), "work": ("工事種別",),
        "height": ("高さ(m)最高", "高さ(m)", "高さ"), "floors": ("階数_地上", "階数"), "area": ("延べ面積(m2)合計", "延べ面積(㎡)", "延べ面積"),
        "start": ("着工予定",), "end": ("完了予定",), "owner": ("建築主",), "designer": ("設計者",), "contractor": ("工事施工者", "施工者"),
        "lg": ("地方公共団体名",),
    }.items()}
    g = lambda r, k: (r[c[k]] if c[k] is not None and c[k] < len(r) else "") or ""  # noqa: E731
    org = meta.get("title", "").split("|")[0]
    out = []
    for r in rows[hi + 1:]:
        name = nfkc(g(r, "name"))
        if not name:
            continue
        addr = nfkc(g(r, "address"))
        if addr and not addr.startswith(s["pref"]):
            addr = s["pref"] + addr
        src_name = s["name"] if s["kind"] == "ckan_package" else f"{nfkc(g(r, 'lg')) or org}「標識設置届」（東京都オープンデータカタログ）"
        out.append({
            "name": name, "date": wareki(g(r, "received")) or wareki(g(r, "posted")), "address": addr, "use": nfkc(g(r, "use")) or None,
            "work": nfkc(g(r, "work")) or None, "height": measure(g(r, "height"), "height"), "floors": measure(g(r, "floors"), "floors"), "area": measure(g(r, "area"), "area"),
            "start_plan": wareki(g(r, "start")), "end_plan": wareki(g(r, "end")),
            "lat": num(g(r, "lat")), "lon": num(g(r, "lon")),
            "parties": [(role, nfkc(g(r, k)), None) for role, k in (("施主", "owner"), ("設計", "designer"), ("施工", "contractor")) if nfkc(g(r, k))],
            "source": s["id"], "source_name": src_name, "source_url": meta["url"], "license": s["license"],
        })
    return out


def pdf_tables(path: Path) -> list[list[list[str]]]:
    import pdfplumber
    out = []
    with pdfplumber.open(path) as pdf:
        for p in pdf.pages:
            for t in p.extract_tables():
                out.append([[(x or "").strip() for x in row] for row in t])
    return out


def split_name_addr(cell: str) -> tuple[list[str], str]:
    """「株式会社〇〇⏎東京都中央区…」→ ([名前], 住所)"""
    lines = [nfkc(x) for x in cell.split("\n") if nfkc(x)]
    first_addr = next((i for i, x in enumerate(lines) if re.match(r"^(北海道|.{2,3}[都府県]|.{1,6}[市区町村郡])", x) and i > 0), len(lines))
    names = [x for x in lines[:first_addr] if x != "未定"]
    return (org_names("\n".join(names)) if names else []), "".join(lines[first_addr:])


ENTITY = r"株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人|公益社団法人|公益財団法人|医療法人社団|医療法人財団|医療法人|学校法人|社会福祉法人|宗教法人|独立行政法人|国立大学法人|特定非営利活動法人"
TITLE_WORDS = re.compile(r"代表|取締|理事|社長|会長|院長|病院長|学長|園長|支配人|執行役|^役$|^長$")


def org_names(cell: str) -> list[str]:
    """建築主の欄から会社・法人・役所の名前だけ取り出す（代表者の氏名や個人の建築主は捨てる）。
    折り返しで語の途中が切れても、会社名の部分は1語に残るように行を空白でつなぐ。支店名は Matcher.clean で落とす。"""
    # 折り返しで法人格の語が切れている（「株式会⏎社」）ときはつなぐ
    cell = re.sub("|".join("[\\s]*".join(w) for w in ENTITY.split("|")), lambda m: re.sub(r"\s+", "", m[0]), nfkc(cell))
    toks = cell.replace("\n", " ").split()
    out, i = [], 0
    while i < len(toks):
        t = toks[i]
        m = re.search(ENTITY, t)
        if m:
            name = t
            if m.start() == 0 and m.end() == len(t) and i + 1 < len(toks):   # 「医療法人社団 鴨居病院」
                name, i = t + toks[i + 1], i + 1
            # 1語に2社がくっついている（「〇〇株式会社△△株式会社」）ときは分ける
            out += [x for x in re.findall(rf"(?:{ENTITY})[^\s]*?(?=(?:{ENTITY})|$)|[^\s]+?(?:{ENTITY})", name) if x] or [name]
        elif looks_corp(t) and not TITLE_WORDS.search(t) and len(t) >= 2 and not re.search(r"(?:本部|本店|支店|支社|事務所|部|課|室)$", t):
            out.append(t)
        elif re.fullmatch(r".{1,6}(?:都|道|府|県|市|区|町|村)長", t):   # 「千葉市長」→ 千葉市
            out.append(t[:-1])
        i += 1
    return list(dict.fromkeys(out))


def parse_yokohama(path: Path, s: dict, meta: dict) -> list[dict]:
    out, H = [], None
    for t in pdf_tables(path):
        for row in t:
            if "建築主氏名" in row:
                H = row
                continue
            if not H or not row or not re.match(r"^\d+$", row[0] or ""):
                continue
            g = lambda *n: row[find_col(H, *n)] if find_col(H, *n) is not None and find_col(H, *n) < len(row) else ""  # noqa: E731
            names = org_names(g("建築主氏名"))
            # 住所: 2社なら2つ（都道府県・市で始まる行が区切り）。1社なら折り返しをつなぐ
            addrs = [x for x in re.split(r"\n(?=北海道|東京都|大阪府|京都府|.{2,3}県|横浜市|川崎市|相模原市)", g("建築主住所")) if x.strip()]
            addrs = [nfkc(x.replace("\n", "")) for x in addrs]
            if len(addrs) > 1 and len(names) == 1:
                addrs = ["".join(addrs)]
            site = nfkc(g("敷地地名地番").replace("\n", ""))
            out.append({
                "name": f"{site.split('番')[0].split(' ')[0]}の{nfkc(g('用途')).replace(chr(10), '')}（{nfkc(g('工種'))}）", "date": wareki(g("設置届")),
                "address": "神奈川県横浜市" + site if site else None, "use": nfkc(g("用途").replace("\n", "")) or None, "work": nfkc(g("工種")) or None,
                "structure": nfkc(g("構造").replace("\n", "")) or None, "floors": measure(g("階数"), "floors"), "height": measure(g("高さ"), "height"), "units": num(g("住戸")),
                "area": measure(g("延べ面積"), "area"), "start_plan": None, "end_plan": None,
                "parties": [("施主", n, addrs[i] if i < len(addrs) else None) for i, n in enumerate(names)],
                "source": s["id"], "source_name": s["name"], "source_url": meta["url"], "license": s["license"], "no": row[0],
            })
    return out


def parse_chiba(path: Path, s: dict, meta: dict) -> list[dict]:
    """1件が4行に分かれる表。1行目: 番号・受付日・建築主・設計者・工事施工者・標識連絡先・地名地番…着工予定 / 2行目: 建面⏎延面・用途 / 3行目: 民間/公共・完了予定 / 4行目: 階数・棟数・住戸数"""
    m = re.search(r"r(\d+)-(\d+)_", meta["url"])
    year = 2018 + int(m[1]) if m else None
    out = []
    for t in pdf_tables(path):
        recs, cur = [], None
        for row in t:
            if re.match(r"^\d+$", row[0] or "") and len(row) >= 17:
                cur = [row]
                recs.append(cur)
            elif cur is not None:
                cur.append(row)
        for rec in recs:
            r1 = rec[0]
            rest = rec[1:]
            cell = lambda rr, i: (rr[i] if rr and i < len(rr) else "") or ""  # noqa: E731
            md = re.match(r"(\d{1,2})月(\d{1,2})日", nfkc(r1[1]))
            date = f"{year}-{int(md[1]):02d}-{int(md[2]):02d}" if md and year else None
            if date and md and year and int(md[1]) <= 3 and m and int(m[2]) >= 4:
                date = f"{year + 1}-{int(md[1]):02d}-{int(md[2]):02d}"
            site = nfkc(r1[6].replace("\n", " "))
            use = next((nfkc(cell(x, 13).replace("\n", "")) for x in rest if nfkc(cell(x, 13)) and not re.search(r"階|棟", cell(x, 13))), "")
            areas = [measure(v, "area") for x in rest[:1] for v in cell(x, 11).split("\n") if num(v)]
            floors = next((num(cell(x, 12)) for x in rest if re.search(r"\d+階", cell(x, 12))), None)
            units = next((num(cell(x, 14)) for x in rest if re.search(r"\d+戸", cell(x, 14))), None)
            end = next((wareki(cell(x, 16)) for x in rest if wareki(cell(x, 16))), None)
            public = next((nfkc(cell(x, 1)) for x in rest if nfkc(cell(x, 1)) in ("民間", "公共")), None)
            parties = []
            for role, i in (("施主", 2), ("設計", 3), ("施工", 4)):
                ns, a = split_name_addr(r1[i])
                parties += [(role, x, a) for x in ns]
            city = site.split(" ")[0]
            out.append({
                "name": f"千葉市{city}{site.split(' ')[1] if ' ' in site else ''}の{use or '建物'}（{nfkc(r1[13]) or '新築'}）".replace("１", "1"),
                "date": date, "address": "千葉県千葉市" + site.replace(" ", ""), "use": use or None, "work": nfkc(r1[13]) or None,
                "structure": nfkc(r1[15]) or None, "height": measure(r1[12], "height"), "floors": floors, "units": units,
                "area": areas[1] if len(areas) > 1 else (areas[0] if areas else None), "start_plan": wareki(r1[16]), "end_plan": end,
                "public": public, "parties": parties,
                "source": s["id"], "source_name": s["name"], "source_url": meta["url"], "license": s["license"], "no": r1[0],
            })
    return out


def read_notices() -> list[dict]:
    idx = index_load()
    by_id = {s["id"]: s for s in sources()}
    out = []
    for meta in idx.values():
        s = by_id.get(meta["source"])
        p = RAW / meta["file"]
        if not s or not p.exists():
            continue
        try:
            if p.suffix == ".csv":
                rows = parse_csv(decode(p.read_bytes()), s, meta)
            elif s["id"] == "yokohama":
                rows = parse_yokohama(p, s, meta)
            elif s["id"] == "chiba":
                rows = parse_chiba(p, s, meta)
            else:
                rows = []
        except Exception as e:  # noqa: BLE001
            log(f"  読めない {meta['url']}: {e}")
            continue
        log(f"  {s['id']} {meta['url'].rsplit('/', 1)[-1]}: {len(rows)} 件")
        out += rows
    # 同じ届出が何度も出る（横浜市は年度累計のPDF、東京都は同じCSVが2つのカタログに）→ 1件にする
    seen, uniq = set(), []
    for r in sorted(out, key=lambda r: r["source_url"], reverse=True):
        k = (r["source"], r.get("no") or "", r["name"], r.get("address") or "", r.get("date") or "")
        if k in seen:
            continue
        seen.add(k)
        uniq.append(r)
    return uniq


# ---------------------------------------------------------------- 見出しを読む
STAGES = [("落札", "落札"), ("受注", "受注"), ("起工", "着工"), ("着工", "着工"), ("上棟", "上棟"), ("竣工", "竣工"), ("完成", "竣工"), ("開業", "竣工")]
PLAN_WORDS = re.compile(r"目指す|目指し|予定|へ$|へ/|方針|検討|見込|計画を?|めど|メド|準備")
# 物件らしさ（見出しのどこかにこれがあれば建物・施設の話）
FACILITY = re.compile(r"ビル|棟|館|工場|施設|センター|病院|学校|校舎|庁舎|再開発|マンション|共同住宅|共住|住宅|物流|倉庫|ホテル|駅|空港|発電所|発電|プラント|設備|"
                      r"トンネル|橋|道路|ダム|キャンパス|タワー|アリーナ|スタジアム|劇場|本社|本店|拠点|オフィス|店舗|モール|寮|研究所|ターミナル|地区|街区|"
                      r"工事|事業所|データセンター|清掃工場|社屋|新築|建て替え|建替|改築|改修|増築|整備|造成|区画整理|堤|護岸|港|下水|浄水|貯留|配送|美術館|博物館|図書館|体育館|保育|園舎|神殿|教会|寺|アパート|住まい|の家")
NOISE = re.compile(r"月次受注|受注高|受注動態|受注状況|受注額|受注実績|受注者表彰|受注機会|受注・売上|大手\d+社受注|何の日|統計|調査票|意見交換|要望|座談会|"
                   r"表彰|見学会|説明会|研修|講習|ＣＭ|CM|広告|特集|連載|DXする|決算|業績|人事|募集|受付|入札公告|公告")
ROLE_RE = [
    ("設計施工", re.compile(r"(?:設計・?施工|設計と施工|設計施工)(?:者)?(?:は|=|:|に)\s*([^/、,。]+)")),
    ("施工", re.compile(r"(?<!設計・)(?<!設計)施工(?:者)?(?:は|=|:|に)\s*([^/、,。]+)")),
    ("設計", re.compile(r"設計(?:監理|者)?(?:は|=|:)\s*([^/、,。]+?)(?:、|/|$)")),
    ("施工", re.compile(r"([^/、,\s「」]{2,20}?)(?:JV|・[^/、]+?JV)?で(?:\d+年度?)?(?:\d+月)?(?:上旬|中旬|下旬|末|内)?(?:に)?(?:着工|竣工|起工|施工|建設|新築)")),
    ("施工", re.compile(r"(?:^|/)([^/、,\s]{2,20}?)(?:JV)?が(?:受注|落札|施工)")),
]
# 業界紙の見出しで使う発注者の略称（「三井不」= 三井不動産）。見出しの施主を正式な商号に直して名寄せするため
OWNER_ABBR = {"三井不レジ": "三井不動産レジデンシャル", "大成有楽不": "大成有楽不動産", "中央日土地": "中央日本土地建物", "都市機構": "都市再生機構", "UR": "都市再生機構",
              "関電不開発": "関電不動産開発", "阪急阪神不": "阪急阪神不動産", "東急不": "東急不動産", "三菱地所レジ": "三菱地所レジデンス", "JR東日本": "東日本旅客鉄道",
              "JR西日本": "西日本旅客鉄道", "JR東海": "東海旅客鉄道", "JR九州": "九州旅客鉄道", "JR北海道": "北海道旅客鉄道", "JR四国": "四国旅客鉄道",
              "NEXCO東日本": "東日本高速道路", "NEXCO中日本": "中日本高速道路", "NEXCO西日本": "西日本高速道路", "西日本高速": "西日本高速道路", "東日本高速": "東日本高速道路",
              "中日本高速": "中日本高速道路", "首都高": "首都高速道路", "阪神高速": "阪神高速道路", "日本郵政不": "日本郵政不動産", "NTT都市開発": "ＮＴＴ都市開発"}
TAIL_CUT = re.compile(r"(JV|ＪＶ|ら|など|が担当|で\d.*|で着工.*|で竣工.*|に決定.*|を起用.*|\d+月.*|、.*)$")


class Matcher:
    """会社名（正式な商号・略称）→ 法人番号"""

    def __init__(self, master: Path | None):
        import duckdb

        con = duckdb.connect()
        comp = DATA / "companies_construction.parquet"
        onto = json.loads((DATA / "ontology.json").read_text(encoding="utf-8"))
        self.alias = {}  # 略称 → 法人番号（辞書に人が書いたもの）
        for c in onto["companies"]:
            for a in [c["short"], *c.get("aliases", []), *c.get("former_names", [])]:
                self.alias.setdefault(nfkc(a), c["corp_no"])
        self.full = {}  # 商号（国税庁の書き方）→ [(法人番号, 都道府県, 市区町村, 許可/上場)]
        rows = con.execute(f"SELECT corp_no, name, pref_name, city_name, coalesce(official, false) OR sec_code IS NOT NULL FROM '{comp}'").fetchall()
        self.listed = {c for (c,) in con.execute(f"SELECT corp_no FROM '{comp}' WHERE sec_code IS NOT NULL").fetchall()}
        self.short = {}  # 建設業許可のある会社の、株式会社などを除いた名前 → [法人番号]（見出しの略称用）
        for corp, name, pref, city, off in rows:
            k = houjin_key(name)
            self.full.setdefault(k, []).append((corp, pref, city, off))
            s = nfkc(LEGAL_WORDS.sub("", k))
            if off and len(s) >= 3 and re.search(r"建設|組$|工務店|工業|建工|土建|興業|ハウス|ホーム|住宅|工営|技建|建築|道路|開発|コーポレーション|設計|エンジニアリング", s):
                self.short.setdefault(s, []).append(corp)
        self.known = {c for c, *_ in rows}
        self.name_of = {corp: name for corp, name, *_ in rows}
        if master and master.exists():
            log("企業マスタで名寄せ（建築主は不動産・金融・メーカーなど建設業以外が多い）")
            for corp, name, pref, city in con.execute(
                    f"SELECT corp_no, name, pref_name, city_name FROM '{master}' WHERE valid_to IS NULL AND close_date IS NULL").fetchall():
                k = houjin_key(name)
                if corp not in self.known:
                    self.full.setdefault(k, []).append((corp, pref, city, False))
                    self.name_of.setdefault(corp, name)
        self.memo = {}

    @staticmethod
    def clean(name: str) -> str:
        """支店・事務所の部分を落とす（「株式会社大林組東京本店」「〇〇建設株式会社 一級建築士事務所」→ 会社名）"""
        t = nfkc(name)
        t = re.sub(r"\s*(?:(?:一級|二級|木造)?建築士事務所|一級建築士事務所.*)$", "", t)
        t = re.sub(r"\s*[^\s]{0,8}?(?:本店|支店|支社|営業所|事業所|本部|事業本部|事業部|設計部|設計室)$", "", t) if LEGAL_WORDS.search(houjin_key(t)) else t
        return t.strip()

    def formal(self, name: str, addr: str | None) -> tuple[str | None, str | None]:
        """届出の正式な会社名（＋本店住所）→ 法人番号。1社に絞れたら B"""
        key = (name, addr)
        if key in self.memo:
            return self.memo[key]
        k = houjin_key(self.clean(name))
        cands = self.full.get(k, [])
        res = (None, None)
        if len(cands) == 1:
            res = (cands[0][0], "B")
        elif cands and addr:
            a = nfkc(addr)
            pref = next((p for p in PREFS if a.startswith(p)), None)
            loc = [c for c in cands if (not pref or c[1] == pref) and c[2] and nfkc(a.replace(pref or "", "")).startswith(nfkc(c[2]))]
            if len(loc) != 1:
                loc = [c for c in cands if pref and c[1] == pref]
            if len(loc) == 1:
                res = (loc[0][0], "B")
        self.memo[key] = res
        return res

    def short_name(self, name: str) -> tuple[str | None, str]:
        """見出しの略称（「竹中工務店」「鹿島」「熊谷」）→ 法人番号（推定 C）。返り値の2つ目は見出しに出た名前"""
        t = TAIL_CUT.sub("", nfkc(name)).strip(" ・")
        if not t:
            return None, t
        if t in self.alias:
            return self.alias[t], t
        k = nfkc(LEGAL_WORDS.sub("", houjin_key(t)))
        c = self.short.get(k) or []
        if len(c) == 1:
            return c[0], t
        if LEGAL_WORDS.search(houjin_key(t)):
            return self.formal(t, None)[0], t
        c = self.licensed(t)
        return c, t

    def licensed(self, t: str) -> str | None:
        """「イチケン」「フジタ」のような略さない社名: 株式会社を前か後ろに付けて、建設業許可・上場の会社が1社だけ"""
        if len(t) < 3:
            return None
        hits = {x[0] for k in ("株式会社" + t, t + "株式会社") for x in self.full.get(houjin_key(k), []) if x[3]}
        if len(hits) > 1:
            hits &= self.listed  # 同じ商号がいくつもあるとき（イチケンは全国に十数社）は上場会社
        return hits.pop() if len(hits) == 1 else None

    def strong(self, name: str) -> bool:
        """辞書・建設らしい社名・上場の建設会社（見出しの先頭の会社を「建てた会社」と読んでよいもの）"""
        t = TAIL_CUT.sub("", nfkc(name)).strip(" ・")
        return t in self.alias or bool(self.short.get(nfkc(LEGAL_WORDS.sub("", houjin_key(t))))) or (self.licensed(t) in self.listed)

    def owner(self, name: str) -> tuple[str | None, str]:
        """見出しの施主（「三井不」「ニトリHD」「TOTO」「狛江市」）→ 法人番号（企業マスタに商号が1つだけあるとき。推定 C）"""
        t = TAIL_CUT.sub("", nfkc(name)).strip(" ・")
        full = OWNER_ABBR.get(t) or re.sub(r"不$", "不動産", re.sub(r"HD$", "ホールディングス", t))
        if t in self.alias:
            return self.alias[t], t
        for k in (full, full + "株式会社", "株式会社" + full):
            c = self.full.get(houjin_key(k), [])
            if len({x[0] for x in c}) == 1:
                return c[0][0], t
        return None, t

    def is_contractor(self, name: str) -> bool:
        t = TAIL_CUT.sub("", nfkc(name)).strip(" ・")
        return t in self.alias or len(self.short.get(nfkc(LEGAL_WORDS.sub("", houjin_key(t))), [])) >= 1 or bool(self.licensed(t))


def looks_corp(name: str) -> bool:
    """会社・法人・役所の名前か（個人の名前は載せない）"""
    return bool(re.search(r"株式会社|有限会社|合同会社|合資会社|合名会社|法人|組合|機構|公社|協会|学園|大学|学校|病院|銀行|信託|生命|保険|会社|"
                          r"(?:都|道|府|県|市|区|町|村)$|(?:都|道|府|県|市|区|町|村)(?:長|役所|役場)|省|庁|局|ＪＶ|JV|共同企業体|ホールディングス|HD|"
                          r"建設|組$|工務店|工業|不動産|地所|ハウス|ホーム|住宅|リート|投資|特定目的|SPC|TMK|ファンド|グループ", nfkc(name)))


def split_names(s: str) -> list[str]:
    s = re.sub(r"(JV|ＪＶ|共同企業体)$", "", nfkc(s))
    return [x for x in re.split(r"[・、,]", s) if x.strip()]


class Places:
    """見出しの中の市区町村（「大阪市大正区」「浦安市」「品川区」）と都道府県"""

    def __init__(self):
        import duckdb

        rows = duckdb.connect().execute(f"SELECT pref_name, city_name, count(*) FROM '{DATA / 'companies_construction.parquet'}' "
                                        "WHERE city_name IS NOT NULL GROUP BY ALL").fetchall()
        self.by_city = {}
        for p, c, n in rows:
            for k in {c, re.sub(r"^.+?市(.+区)$", r"\1", c) if re.match(r"^.+?市.+区$", c) else c, re.sub(r"(.+?市).+区$", r"\1", c)}:
                self.by_city.setdefault(k, {}).setdefault(p, 0)
                self.by_city[k][p] += n
        self.names = sorted(self.by_city, key=len, reverse=True)
        self.re = re.compile("|".join(re.escape(x) for x in self.names if len(x) >= 2))

    def find(self, text: str) -> tuple[str | None, str | None]:
        t = nfkc(text)
        pref = next((p for p in PREFS if p in t), None) or next((p for p in PREFS if re.search(re.escape(p[:-1]) + r"(?![都道府県市])", t) and len(p) > 2 and p[:-1] in ("北海", ) ), None)
        for m in self.re.finditer(t):
            c = m[0]
            # 「愛宕地区」「工区」などの「区」は市区町村ではない。直前が漢字の地名の途中なら飛ばす
            if c.endswith("区") and re.match(r"^(地|街|工|学|管|選挙)区", t[m.end() - 2:m.end()]):
                continue
            ps = self.by_city.get(c, {})
            if pref and pref in ps:
                return pref, c
            if len(ps) == 1:
                return next(iter(ps)), c
            # 「港区」「府中市」のように2つ以上あるときは、会社の数で6割以上を占める方（業界紙は東京の話が多い）
            if ps:
                p, n = max(ps.items(), key=lambda kv: kv[1])
                if n / sum(ps.values()) >= 0.6:
                    return p, c
        return pref, None


def parse_headline(title: str, media: str, M: Matcher, P: Places) -> dict | None:
    t = nfkc(title)
    explicit = re.search(r"(?:設計・?施工|設計と施工|設計施工|施工)(?:者)?(?:は|=|:)", t)
    if NOISE.search(t) or not (FACILITY.search(t) or explicit):
        return None
    st = next(((w, s) for w, s in STAGES if w in t), None)
    if not st:
        return None
    segs = [x.strip() for x in re.split(r"[/／]", t) if x.strip()]
    stage = st[1] if st[1] in ("受注", "落札") and not re.search(r"(?:受注|落札)(?:へ|予定|見込)", t) else ("計画" if PLAN_WORDS.search(t) else st[1])
    parties = []
    for role, rx in ROLE_RE:
        for m in rx.finditer(t):
            for n in split_names(m[1]):
                if role.startswith("施工") and rx in (ROLE_RE[3][1], ROLE_RE[4][1]) and not M.is_contractor(n):
                    continue
                if role == "設計施工":
                    parties += [("設計", n), ("施工", n)]
                else:
                    parties.append((role, n))
    # 施主: 建設通信新聞は最後の区切り、日刊建設工業新聞は最初の区切りに発注者・事業者を置くことが多い
    owner_seg = None
    if len(segs) >= 2:
        cand = segs[-1] if media == "建設通信新聞" else segs[0]
        if len(cand) <= 18 and "の" not in cand and not FACILITY.search(cand) and not re.search(r"\d|着工|竣工|完成|起工|受注|落札|施工|設計|目指|開業|オープン|供用", cand):
            has_c = any(r == "施工" for r, _ in parties)
            if media == "建設通信新聞" or has_c:
                if not any(n == cand for _, n in parties):
                    owner_seg = cand   # 建設通信新聞の最後の区切りは発注者。施工が別に書いてあれば先頭も発注者
            elif M.strong(cand):
                parties.append(("施工", cand))   # 「清水建設／国学院大学の神殿が竣工」: 先頭の建設会社は建てた会社
            else:
                owner_seg = cand
    if owner_seg:
        for n in re.split(r"[、・]|と(?=[^\s]{2,})", re.sub(r"ら$", "", owner_seg)):
            if n:
                parties.append(("施主", n))
    parties = list(dict.fromkeys((r, TAIL_CUT.sub("", n).strip(" ・") or n) for r, n in parties))
    if not parties and stage not in ("竣工", "着工", "受注", "落札"):
        return None
    # 物件名: 段階・役割の言葉を除いて、施設の言葉を含む区切り
    used = {n for _, n in parties} | ({owner_seg} if owner_seg else set())
    body = [x for x in segs if x not in used and not re.fullmatch(r"(?:設計・?施工|設計施工|施工)(?:は|=).*", x)]
    name = next((x for x in body if FACILITY.search(x)), body[0] if body else t)
    name = re.sub(r"(?:が|を)?(?:\d+年度?)?(?:\d+月)?(?:上旬|中旬|下旬|末)?(?:に)?(?:の)?(?:着工|竣工|完成|起工|上棟|受注|落札|開業)(?:目指す|へ|予定|式|を?祝う|した|し)?$", "", name)
    name = re.sub(r"^(?:[^\s、]{1,20}?で)(?=\d|[^\s]{4,})", "", name) if M.is_contractor(re.sub(r"で.*$", "", name)) else name
    name = re.sub(r"(?:、|,)?(?:設計・?施工|施工|設計と施工)(?:は|=).*$", "", name).strip(" 、")
    name = re.sub(r"(?:が|を)?(?:着工|竣工|完成|起工|上棟|受注)[、,].*$", "", name)
    name = re.sub(r"(?:の)?(?:着工|竣工|完成|起工)(?:について|のお知らせ|式を?(?:挙行|実施|開催)?)$|\d+月\d+日$|\s*PDF$", "", name).strip(" 、")
    name = name[:80]
    pref, city = P.find(t)
    return {"name": name or t, "stage": stage, "pref": pref, "city": city, "parties": parties}


def read_headlines(M: Matcher, P: Places) -> list[dict]:
    import duckdb

    con = duckdb.connect()
    out = []
    news = DATA / "news.parquet"
    if news.exists():
        for d, title, media, url in con.execute(f"SELECT date, title, media, url FROM '{news}' WHERE lang = 'ja' AND media IN ('日刊建設工業新聞', '建設通信新聞')").fetchall():
            h = parse_headline(title, media, M, P)
            if h:
                out.append(h | {"date": str(d) if d else None, "source": "news", "source_name": media, "source_url": url, "evidence": title,
                                "license": "見出しとリンクのみ（本文は出典へ）"})
    ev = DATA / "event_construction.parquet"
    if ev.exists():
        # 自社のリリース: 「○○を受注」「○○が竣工」→ 施工はリリースを出した会社
        for corp, d, title, url, pub in con.execute(f"SELECT corp_no, occurred_on, title, url, publisher FROM '{ev}' WHERE corp_no IS NOT NULL").fetchall():
            h = parse_headline(title, "", M, P)
            if not h or h["stage"] not in ("受注", "着工", "竣工", "上棟", "計画"):
                continue
            if not any(r == "施工" for r, _ in h["parties"]):
                h["parties"].append(("施工", corp))
            h["parties"] = [(r, n) for r, n in h["parties"] if not (r == "施主" and n == h["name"])]
            out.append(h | {"date": str(d) if d else None, "source": "press", "source_name": f"プレスリリース（{pub}）", "source_url": url, "evidence": title,
                            "license": "見出しとリンクのみ（本文は出典へ）"})
    return out


# ---------------------------------------------------------------- 位置
def geocode(queries: list[str], enabled: bool, budget_s: float = 2400) -> dict:
    cache = json.loads(GEOCACHE.read_text(encoding="utf-8")) if GEOCACHE.exists() else {}
    todo = [q for q in dict.fromkeys(queries) if q and q not in cache]
    log(f"位置: {len(queries):,} 件のうち未取得 {len(todo):,}{'（今回は聞かない）' if not enabled else ''}")
    if enabled:
        t0 = time.time()
        for i, q in enumerate(todo):
            if time.time() - t0 > budget_s:
                log(f"  時間切れ: 残り {len(todo) - i:,} 件は次回")
                break
            try:
                res = json.loads(http_get(GSI + urllib.parse.quote(q), timeout=20, retries=2))
                cache[q] = [res[0]["geometry"]["coordinates"][1], res[0]["geometry"]["coordinates"][0], res[0]["properties"]["title"]] if res else None
            except Exception as e:  # noqa: BLE001
                log(f"  位置が取れない {q}: {e}")
            time.sleep(0.4)
        GEOCACHE.parent.mkdir(parents=True, exist_ok=True)
        GEOCACHE.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return cache


def geo_query(addr: str | None) -> str | None:
    """地名地番 → 国土地理院に聞く文字（丁目まで。番地・「外」「他」は落とす）"""
    if not addr:
        return None
    a = nfkc(addr).split(" ")[0]
    a = re.sub(r"[、,].*$", "", a)
    a = re.sub(r"(\d+)番(?:地)?.*$", r"\1", a)
    return a


# ---------------------------------------------------------------- 出力
def cmd_publish(a) -> None:
    import duckdb

    M = Matcher(Path(a.master) if a.master else None)
    P = Places()
    notices = read_notices()
    heads = []
    # 同じ物件の同じ日の見出し（2紙とリリースに同じ話が出る）は1件にまとめ、施主・設計・施工は足し合わせる
    seen = {}
    for h in read_headlines(M, P):
        k = (re.sub(r"[\s・、()（）「」『』]", "", nfkc(h["name"])), h["stage"], h.get("date"))
        if k in seen:
            o = seen[k]
            o["parties"] += [x for x in h["parties"] if x not in o["parties"]]
            o["pref"], o["city"] = o.get("pref") or h.get("pref"), o.get("city") or h.get("city")
            continue
        seen[k] = h
        heads.append(h)
    log(f"届出 {len(notices):,} 件、見出し {len(heads):,} 件")
    projects, parties = [], []
    for r in notices + heads:
        pid = "pj" + hashlib.sha1(f"{r['source']}|{r.get('no') or ''}|{r['name']}|{r.get('address') or ''}|{r.get('date') or ''}|{r.get('evidence') or ''}".encode()).hexdigest()[:12]
        r["project_id"] = pid
        pref = r.get("pref") or next((p for p in PREFS if (r.get("address") or "").startswith(p)), None)
        city = r.get("city")
        if not city and r.get("address"):
            m = re.match(r"^(?:%s)((?:[^市区町村]{1,6}市[^区]{1,4}区)|(?:[^市区町村]{1,6}[市区町村]))" % "|".join(PREFS), nfkc(r["address"]))
            city = m[1] if m else None
        r["pref"], r["city"] = pref, city
        for role, name, *addr in r["parties"]:
            addr = addr[0] if addr else None
            if r["source"] in ("news", "press"):
                if re.fullmatch(r"\d{13}", name):
                    corp, conf, shown = name, "B", M.name_of.get(name)   # リリースを出した会社そのもの
                else:
                    corp, shown = M.owner(name) if role == "施主" else M.short_name(name)
                    conf = "C" if corp else None
            else:
                shown = M.clean(name)
                if not looks_corp(shown):
                    continue  # 個人の建築主は載せない
                corp, conf = M.formal(name, addr)
            parties.append({"project_id": pid, "role": role, "name": shown, "corp_no": corp, "confidence": conf})
        projects.append(r)
    # 位置: 届出は地名地番（丁目まで）、見出しは市区町村まで
    qs = {}
    for r in projects:
        if r.get("lat") and r.get("lon"):
            r["geo_level"] = "address"
            continue
        q = geo_query(r.get("address")) if r.get("address") else ((r["pref"] or "") + (r["city"] or "") if r.get("city") else None)
        qs[r["project_id"]] = q
    cache = geocode(list(qs.values()), not a.no_geocode)
    for r in projects:
        q = qs.get(r["project_id"])
        hit = cache.get(q) if q else None
        if hit:
            r["lat"], r["lon"] = hit[0], hit[1]
            r["geo_level"] = "address" if r.get("address") else "city"
    # 名前（法人番号が取れたら会社一覧の名前で出す側は画面）。物件に施主・設計・施工の名前をまとめて持たせる
    by = {}
    for x in parties:
        by.setdefault(x["project_id"], []).append(x)
    for r in projects:
        ps = by.get(r["project_id"], [])
        for role, col in (("施主", "owner"), ("設計", "designer"), ("施工", "contractor")):
            xs = [x for x in ps if x["role"] == role]
            r[col] = "・".join(dict.fromkeys(x["name"] or "" for x in xs if x["name"])) or None
            r[col + "_corp_no"] = next((x["corp_no"] for x in xs if x["corp_no"]), None)
        confs = [x["confidence"] for x in ps if x["confidence"]]
        r["confidence"] = "C" if r["source"] in ("news", "press") else (max(confs) if confs else "B")
        r["kind"] = "見出し" if r["source"] in ("news", "press") else "届出"
        r.setdefault("stage", "計画（届出）")
    P_COLS = {"project_id": "VARCHAR", "name": "VARCHAR", "kind": "VARCHAR", "stage": "VARCHAR", "date": "DATE", "start_plan": "DATE", "end_plan": "DATE",
              "pref": "VARCHAR", "city": "VARCHAR", "address": "VARCHAR", "lat": "DOUBLE", "lon": "DOUBLE", "geo_level": "VARCHAR",
              "use": "VARCHAR", "work": "VARCHAR", "structure": "VARCHAR", "floors": "DOUBLE", "height": "DOUBLE", "area": "DOUBLE", "units": "DOUBLE",
              "owner": "VARCHAR", "owner_corp_no": "VARCHAR", "designer": "VARCHAR", "designer_corp_no": "VARCHAR", "contractor": "VARCHAR", "contractor_corp_no": "VARCHAR",
              "confidence": "VARCHAR", "source": "VARCHAR", "source_name": "VARCHAR", "source_url": "VARCHAR", "license": "VARCHAR", "evidence": "VARCHAR"}
    con = duckdb.connect()

    def write(name, recs, types, order):
        con.execute(f"CREATE OR REPLACE TABLE w ({', '.join(f'{k} {v}' for k, v in types.items())})")
        con.executemany(f"INSERT INTO w VALUES ({', '.join('?' * len(types))})", [[x.get(k) for k in types] for x in recs])
        con.execute(f"COPY (SELECT * FROM w ORDER BY {order}) TO '{DATA / name}' (FORMAT parquet, COMPRESSION zstd)")
        log(f"wrote {name}: {len(recs):,} 行 ({(DATA / name).stat().st_size:,} bytes)")

    write("project_construction.parquet", projects, P_COLS, "date DESC NULLS LAST, project_id")
    # 会社カードの「物件」タブ用: 法人番号のある行だけ、物件の主な列を一緒に持つ
    pj = {r["project_id"]: r for r in projects}
    party_rows = [{k: pj[x["project_id"]].get(k) for k in ("stage", "date", "pref", "city", "use", "area", "floors", "owner", "designer", "contractor", "lat", "lon", "source_name", "source_url", "kind")}
                  | {"project_name": pj[x["project_id"]]["name"], "party_name": x["name"]} | {k: x[k] for k in ("project_id", "role", "corp_no", "confidence")}
                  for x in parties if x["corp_no"]]
    write("project_party_construction.parquet", party_rows,
          {"corp_no": "VARCHAR", "project_id": "VARCHAR", "role": "VARCHAR", "party_name": "VARCHAR", "project_name": "VARCHAR", "kind": "VARCHAR", "stage": "VARCHAR", "date": "DATE",
           "pref": "VARCHAR", "city": "VARCHAR", "use": "VARCHAR", "area": "DOUBLE", "floors": "DOUBLE", "owner": "VARCHAR", "designer": "VARCHAR", "contractor": "VARCHAR",
           "lat": "DOUBLE", "lon": "DOUBLE", "confidence": "VARCHAR", "source_name": "VARCHAR", "source_url": "VARCHAR"}, "corp_no, date DESC NULLS LAST")
    cnt = lambda f: dict(sorted(((k, sum(1 for r in projects if f(r) == k)) for k in {f(r) for r in projects}), key=lambda kv: -kv[1]))  # noqa: E731
    stats = {"updated": now_jst().isoformat(), "projects": len(projects), "by_source": cnt(lambda r: r["source"]), "by_stage": cnt(lambda r: r["stage"]),
             "with_location": sum(1 for r in projects if r.get("lat")), "parties": len(parties),
             "parties_matched": sum(1 for x in parties if x["corp_no"]), "companies": len({x["corp_no"] for x in parties if x["corp_no"]}),
             "by_pref": dict(list(cnt(lambda r: r["pref"] or "不明").items())[:15])}
    (DATA / "projects_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(json.dumps(stats, ensure_ascii=False))


def cmd_check(a) -> None:
    M, P = Matcher(None), Places()
    for t in a.titles:
        print(t, "→", parse_headline(t, a.media, M, P))


def main() -> int:
    ap = argparse.ArgumentParser()
    sp = ap.add_subparsers(dest="cmd", required=True)
    sp.add_parser("fetch").add_argument("--minutes", type=float, default=30)
    sp.add_parser("pack")
    sp.add_parser("unpack")
    p = sp.add_parser("publish")
    p.add_argument("--master")
    p.add_argument("--no-geocode", action="store_true")
    p = sp.add_parser("check")
    p.add_argument("titles", nargs="+")
    p.add_argument("--media", default="")
    a = ap.parse_args()
    {"fetch": cmd_fetch, "pack": cmd_pack, "unpack": cmd_unpack, "publish": cmd_publish, "check": cmd_check}[a.cmd](a)
    return 0


if __name__ == "__main__":
    sys.exit(main())
