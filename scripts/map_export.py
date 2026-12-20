"""地図重ね（akashin0730/japan-population-map）に渡す地図用ファイルを public/map/ に書き出す。

公開（pages.yml）のたびに作り直すので、毎日のデータ更新がそのまま地図にも出る。
地図重ねは https://akashin0730.github.io/construction-db/map/ から直接読む（地図重ね側にコピーは置かない）。

出力
- public/map/projects.geojson: 建設物件の点（位置が取れたものだけ）。
    n 名前, st 段階, d 日付, u 用途, fl 階数, ar 延べ面積(㎡), un 戸数, o 施主, ds 設計, c 施工,
    s 出典名, url 出典URL, g 位置の細かさ（address 番地・丁目まで / city 市区町村の中心）, cf 確からしさ（A/B/C）
- public/map/muni.json: 市区町村（2020年の境界、地図重ねの市区町村コード）ごとの建設会社の数と廃業。
    a 建設関連の会社（社名からの推定を含む・存続）, k うち建設業許可のある会社, t うち特定建設業,
    x 直近12か月の廃業・解散（合併を除く）, xa うち許可のあった会社, y 年ごとの廃業・解散（years に対応）,
    pop 2025年の推計人口（人口あたりの計算用）, w 1 = 区割りが変わった政令市で、市全体を人口で区に割り振った値
- public/map/meta.json: 作成日時・件数・出典の書き方

市区町村コードの表 scripts/muni_codes.json は地図重ねの data/muni.json（2020年の境界）から作ったもの
（code → [都道府県, 市区町村名, 2025年の推計人口]）。
使い方: python scripts/map_export.py
"""
from __future__ import annotations

import datetime as dt
import json
import math
import re
from collections import defaultdict
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
OUT = ROOT / "public" / "map"
JST = dt.timezone(dt.timedelta(hours=9))

ATTR = ("建設業DB（https://akashin0730.github.io/construction-db/）："
        "国税庁法人番号公表サイト・国土交通省 建設業者・宅建業者等企業情報検索システムなどを加工して作成")


def load_codes():
    raw = json.loads((ROOT / "scripts" / "muni_codes.json").read_text(encoding="utf-8"))
    by_name = {(p, n): c for c, (p, n, _) in raw.items()}
    pop = {c: v[2] for c, v in raw.items()}
    # 政令市の区（2020年の境界）: 「浜松市」→ [浜松市中区, ...]
    wards = defaultdict(list)
    for c, (p, n, _) in raw.items():
        m = re.match(r"^(.+?市)(.+区)$", n)
        if m:
            wards[(p, m.group(1))].append(c)
    return raw, by_name, pop, wards


def resolver(by_name, pop, wards):
    """(都道府県, 市区町村名) → [(code, 重み)]。見つからなければ []。"""
    cache = {}

    def res(pref, city):
        key = (pref, city)
        if key in cache:
            return cache[key]
        out = []
        if pref and city:
            c = city.replace("惠", "恵").replace("檮", "梼").replace("竈", "竃")
            cands = [c, re.sub(r"^.+?郡(.+[町村])$", r"\1", c), re.sub(r"^.+?島(.+[町村])$", r"\1", c)]
            for x in cands:
                if (pref, x) in by_name:
                    out = [(by_name[(pref, x)], 1.0)]
                    break
            else:
                # 区割りが変わった政令市（浜松市の中央区・浜名区など）や区の書いていない住所 → 市全体を2020年の区に人口で割り振る
                m = re.match(r"^(.+?市)", c)
                ws = wards.get((pref, m.group(1))) if m else None
                if ws:
                    tot = sum(pop[w] for w in ws) or 1
                    out = [(w, pop[w] / tot) for w in ws]
        cache[key] = out
        return out

    return res


def r1(x):
    return round(x, 1) if x is not None and not math.isnan(x) else None


def build_muni(con, res, pop, today):
    acc = defaultdict(lambda: defaultdict(float))
    spread = set()
    years = list(range(today.year - 5, today.year + 1))
    rows = con.execute(f"""
        SELECT pref_name, city_name, count(*) a,
               count(*) FILTER (WHERE kyoka_codes IS NOT NULL AND kyoka_codes <> '') k,
               count(*) FILTER (WHERE kyoka_tokutei) t
        FROM '{DATA / "companies_construction.parquet"}' GROUP BY ALL""").fetchall()
    unmatched = {"companies": 0, "closures": 0}
    for p, c, a, k, t in rows:
        to = res(p, c)
        if not to:
            unmatched["companies"] += a
        for code, w in to:
            if w < 1:
                spread.add(code)
            acc[code]["a"] += a * w
            acc[code]["k"] += k * w
            acc[code]["t"] += t * w
    since = today - dt.timedelta(days=365)
    rows = con.execute(f"""
        SELECT pref_name, city_name,
               count(*) FILTER (WHERE date > DATE '{since}') x,
               count(*) FILTER (WHERE date > DATE '{since}' AND confidence = 'A') xa,
               {", ".join(f"count(*) FILTER (WHERE year(date) = {y}) y{y}" for y in years)}
        FROM '{DATA / "closure_construction.parquet"}'
        WHERE cause_code IS DISTINCT FROM '11'  -- 合併で消えた会社は廃業に数えない
        GROUP BY ALL""").fetchall()
    for p, c, x, xa, *ys in rows:
        to = res(p, c)
        if not to:
            unmatched["closures"] += x
        for code, w in to:
            if w < 1:
                spread.add(code)
            acc[code]["x"] += x * w
            acc[code]["xa"] += xa * w
            for i, v in enumerate(ys):
                acc[code][f"y{i}"] += v * w
    muni = {}
    for code in sorted(pop):
        o = acc.get(code, {})
        d = {k: round(o.get(k, 0)) for k in ("a", "k", "t", "x", "xa")}
        d["y"] = [round(o.get(f"y{i}", 0)) for i in range(len(years))]
        d["pop"] = pop[code]
        if code in spread:
            d["w"] = 1
        muni[code] = d
    return {"years": years, "since": str(since + dt.timedelta(days=1)), "muni": muni}, unmatched


def build_projects(con):
    rows = con.execute(f"""
        SELECT project_id, name, stage, date, use, floors, area, units, owner, designer, contractor,
               source_name, source_url, geo_level, confidence, lat, lon, pref, city, address
        FROM '{DATA / "project_construction.parquet"}'
        WHERE lat IS NOT NULL AND lon IS NOT NULL
        ORDER BY date DESC NULLS LAST""").fetchall()
    feats = []
    for (pid, n, st, d, u, fl, ar, un, o, ds, c, s, url, g, cf, lat, lon, pref, city, addr) in rows:
        p = {"id": pid, "n": n, "st": st, "d": str(d) if d else None, "u": u,
             "fl": int(fl) if fl and not math.isnan(fl) else None,
             "ar": round(ar) if ar and not math.isnan(ar) else None,
             "un": int(un) if un and not math.isnan(un) else None,
             "o": o, "ds": ds, "c": c, "s": s, "url": url, "g": g or "city", "cf": cf,
             "ad": "".join(x for x in (pref, city, addr) if x) or None}
        feats.append({"type": "Feature", "geometry": {"type": "Point", "coordinates": [round(lon, 6), round(lat, 6)]},
                      "properties": {k: v for k, v in p.items() if v not in (None, "")}})
    return {"type": "FeatureCollection", "features": feats}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    now = dt.datetime.now(JST)
    con = duckdb.connect()
    _, by_name, pop, wards = load_codes()
    res = resolver(by_name, pop, wards)
    muni, unmatched = build_muni(con, res, pop, now.date())
    proj = build_projects(con)
    (OUT / "muni.json").write_text(json.dumps(muni, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    (OUT / "projects.geojson").write_text(json.dumps(proj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    tot = lambda k: sum(v[k] for v in muni["muni"].values())
    meta = {
        "updated": now.isoformat(timespec="seconds"),
        "attribution": ATTR,
        "files": {
            "projects.geojson": {"features": len(proj["features"]),
                                 "attribution": "建設物件：東京都・横浜市・千葉市・立川市の標識設置届、業界紙・各社プレスリリースの見出しをもとに建設業DBで作成（位置は国土地理院の住所検索）"},
            "muni.json": {"companies": tot("a"), "licensed": tot("k"), "closures_12m": tot("x"),
                          "unmatched": unmatched, "attribution": ATTR},
        },
    }
    (OUT / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(meta, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
