"""e-Stat API（政府統計の総合窓口）から建設業の「人」と「事業所」の統計を取る。

アプリケーションIDは環境変数 ESTAT_APP_ID（GitHub Actions のシークレット）。

  python scripts/estat.py build          # 下の DATASETS を全部取り、build/estat_values.parquet と public/data/workforce.json を作る
  python scripts/estat.py search "<語>" [--code 統計コード] [--year 2020]   # 表を探す
  python scripts/estat.py meta <表ID>     # 表の項目（分類コード）を見る

取る統計（表IDは e-Stat の統計表ID。新しい調査が出たらここを足す）
  - 国勢調査 2020 抽出詳細集計: 職業（小分類）× 従業上の地位（雇人のない業主＝一人親方の目安）× 全国・都道府県・大都市
  - 国勢調査 2020 抽出詳細集計: 職業（小分類）× 年齢（5歳階級）× 全国・都道府県・大都市
  - 国勢調査 時系列（1985〜2020、全国）: 職業（小分類）× 従業上の地位。分類が年ごとに違うので名前で合わせる
  - 経済センサス‐活動調査 2021: 産業小分類（建設業 06〜08）× 経営組織 × 全国・都道府県・市区町村の事業所数・従業者数
  - 賃金構造基本統計調査（2020年〜）: 職種（小分類）別の賃金・年齢・労働者数（全国、都道府県）
出典表記: 「政府統計の総合窓口(e-Stat)」の各統計を加工して作成（利用規約: 政府標準利用規約2.0 準拠、出典明記で再配布可）
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sys
import urllib.parse
from collections import defaultdict

sys.path.insert(0, os.path.dirname(__file__))
from common import BUILD, PUBLIC, ROOT, http_get, log, now_jst, write_source_log  # noqa: E402

API = "https://api.e-stat.go.jp/rest/3.0/app/json/"

# ---------- 職種（職人の呼び名と各統計のコード）は ontology/occupations.yaml ----------
def load_occupations() -> list[dict]:
    import yaml
    return yaml.safe_load((ROOT / "ontology" / "occupations.yaml").read_text(encoding="utf-8"))["occupations"]


OCCUPATIONS = load_occupations()
CENSUS_TOTAL = "0"  # 職業 総数（全職業）

# 国勢調査 2020 抽出詳細集計
CENSUS_STATUS_TABLE = "0003464348"   # 男女，従業上の地位，職業（小分類）別就業者数
CENSUS_AGE_TABLE = "0003464389"      # 男女，年齢（5歳階級），職業（小分類）別就業者数
STATUS = {"0": "total", "1": "employee", "2": "officer", "3": "employer", "4": "self_employed", "5": "family"}
# 時系列（全国）: 職業（小分類），従業上の地位（7区分），男女別就業者数
CENSUS_TS = {1985: "0003412456", 1990: "0003412189", 1995: "0003412188", 2000: "0003412187",
             2005: "0003412186", 2010: "0003412185", 2015: "0003412184", 2020: "0004003081"}
# 経済センサス‐活動調査 2021: 産業(小分類)、経営組織(5区分)別全事業所数、男女別従業者数及び常用雇用者数
ECON_TABLE = "0004005689"
ECON_INDUSTRIES = ["AS", "D", "06", "061", "062", "063", "064", "065", "066", "07", "071", "072", "073", "074", "075",
                   "076", "077", "078", "079", "08", "081", "082", "083", "084", "089"]
ECON_ORG = {"0": "total", "11": "individual", "12": "corporate", "121": "company"}
ECON_TAB = {"102-2021": "establishments", "113-2021": "workers", "121-2021": "regular_employees"}
# 賃金構造基本統計調査（一般労働者、2020年〜）
WAGE_TABLE = "0003426315"        # 一般_職種（小分類）DB（全国、企業規模別）
WAGE_PREF_TABLE = "0003445758"   # 一般_都道府県別_職種（特掲）DB
WAGE_TAB = {"01": "age", "02": "tenure", "04": "hours", "06": "overtime_hours", "08": "monthly_pay",
            "10": "scheduled_pay", "12": "annual_bonus", "13": "workers_10"}
# 全国の表は同じ項目が 33〜45 の番号で入っている
WAGE_TAB.update({"33": "age", "34": "tenure", "36": "hours", "38": "overtime_hours", "40": "monthly_pay",
                 "42": "scheduled_pay", "44": "annual_bonus", "45": "workers_10"})
WAGE_EXTRA = {"1093": "測量技術者"}


# ---------- API ----------
def app_id() -> str:
    v = os.environ.get("ESTAT_APP_ID", "").strip()
    if not v:
        sys.exit("ESTAT_APP_ID が空です（Actions のシークレットに登録してください）")
    return v


def call(method: str, **params) -> dict:
    q = {"appId": app_id(), "lang": "J", **{k: v for k, v in params.items() if v not in (None, "")}}
    url = API + method + "?" + urllib.parse.urlencode(q)
    return json.loads(http_get(url, timeout=300))


def as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def txt(x):
    return x.get("$", "") if isinstance(x, dict) else (x or "")


def num(s):
    try:
        return float(str(s).replace(",", ""))
    except (TypeError, ValueError):
        return None  # "-" "…" "x" "***" など（該当なし・秘匿）


def meta_classes(table_id: str) -> dict:
    """{分類id: {コード: 名前}} と表の名前"""
    d = call("getMetaInfo", statsDataId=table_id)["GET_META_INFO"]
    out = {}
    for obj in as_list(d["METADATA_INF"]["CLASS_INF"]["CLASS_OBJ"]):
        out[obj["@id"]] = {c["@code"]: c["@name"] for c in as_list(obj.get("CLASS"))}
    ti = d["METADATA_INF"]["TABLE_INF"]
    out["_title"] = txt(ti.get("STATISTICS_NAME")) + " " + txt(ti.get("TITLE"))
    out["_survey"] = str(ti.get("SURVEY_DATE", ""))
    out["_updated"] = str(ti.get("UPDATED_DATE", ""))
    return out


def stats_data(table_id: str, **filters):
    """値を全部（ページをたどって）返す。各行は {'tab':..,'cat01':..,'area':..,'time':..,'value':float|None}"""
    start, n = 1, 0
    while True:
        d = call("getStatsData", statsDataId=table_id, metaGetFlg="N", cntGetFlg="N", sectionHeaderFlg="2",
                 limit=100000, startPosition=start, **filters)["GET_STATS_DATA"]
        st = d["RESULT"]
        if str(st.get("STATUS")) not in ("0", "1"):
            raise RuntimeError(f"{table_id}: {st}")
        sd = d.get("STATISTICAL_DATA", {})
        for v in as_list(sd.get("DATA_INF", {}).get("VALUE")):
            row = {k[1:]: val for k, val in v.items() if k.startswith("@")}
            row["value"] = num(v.get("$"))
            n += 1
            yield row
        nxt = sd.get("RESULT_INF", {}).get("NEXT_KEY")
        if not nxt:
            break
        start = int(nxt)
    log(f"{table_id}: {n} 値")


# ---------- 取得と整形 ----------
class Out:
    """long 形式で全部ためる（DB 用）。dataset ごとの次元は dim1..dim4 に入れ、名前も持つ"""
    def __init__(self):
        self.rows = []
        self.tables = []

    def add(self, dataset, table_id, area_code, area_name, time, dims, measure, value, unit):
        d = list(dims) + [("", "")] * (4 - len(dims))
        self.rows.append([dataset, table_id, area_code, area_name, time, *[x[0] for x in d], *[x[1] for x in d], measure, value, unit])


def strip_code(name: str) -> str:
    """時系列表の職業名の頭に付いた分類番号（「227大工」「(47)建設作業者」「091建築技術者」「Ｊ建設・採掘従事者」）を取る"""
    return re.sub(r"^(?:[(（]\d+[)）]|\d+[a-z]?|[A-ZＡ-Ｚ](?=[\s　]|[^\x00-\x7f]))[\s　]*", "", name)


def compact(x):
    """JSON を小さく: 整数の小数は整数に"""
    if isinstance(x, float):
        return int(x) if x.is_integer() else round(x, 2)
    if isinstance(x, dict):
        return {k: compact(v) for k, v in x.items()}
    if isinstance(x, list):
        return [compact(v) for v in x]
    return x


def census_occ_codes():
    return [CENSUS_TOTAL] + sorted({o["census"] for o in OCCUPATIONS})


def fetch_census_status(out: Out, ui: dict):
    m = meta_classes(CENSUS_STATUS_TABLE)
    out.tables.append((CENSUS_STATUS_TABLE, m["_title"], m["_survey"], m["_updated"]))
    areas = m["area"]
    vals = defaultdict(dict)  # (occ, area) -> {status_sex: v}
    for r in stats_data(CENSUS_STATUS_TABLE, cdCat01="0,2", cdCat02=",".join(census_occ_codes()), cdCat03=",".join(STATUS)):
        occ, st, sex, area = r["cat02"], r["cat03"], r["cat01"], r["area"]
        out.add("census_status", CENSUS_STATUS_TABLE, area, areas.get(area, ""), "2020",
                [(occ, m["cat02"].get(occ, "")), (st, m["cat03"].get(st, "")), (sex, m["cat01"].get(sex, ""))], "workers", r["value"], "人")
        vals[(occ, area)][f"{STATUS[st]}{'_f' if sex == '2' else ''}"] = r["value"]
    ui["areas"] = [{"code": c, "name": n} for c, n in areas.items()]
    ui["census_status"] = {f"{o}|{a}": v for (o, a), v in vals.items()}
    ui["census_occ_names"] = {c: m["cat02"].get(c, "") for c in census_occ_codes()}


def fetch_census_age(out: Out, ui: dict):
    m = meta_classes(CENSUS_AGE_TABLE)
    out.tables.append((CENSUS_AGE_TABLE, m["_title"], m["_survey"], m["_updated"]))
    ages = [c for c in m["cat03"] if re.fullmatch(r"\d{2}|R2", c)]
    ui["age_classes"] = [{"code": c, "name": m["cat03"][c]} for c in ages]
    vals = defaultdict(dict)
    for r in stats_data(CENSUS_AGE_TABLE, cdCat01="0", cdCat02=",".join(census_occ_codes()), cdCat03=",".join(ages)):
        occ, age, area = r["cat02"], r["cat03"], r["area"]
        out.add("census_age", CENSUS_AGE_TABLE, area, m["area"].get(area, ""), "2020",
                [(occ, m["cat02"].get(occ, "")), (age, m["cat03"].get(age, ""))], "workers", r["value"], "人")
        vals[(occ, area)][age] = r["value"]
    ui["census_age"] = {f"{o}|{a}": v for (o, a), v in vals.items()}


def fetch_census_ts(out: Out, ui: dict):
    series = {o["id"]: {} for o in OCCUPATIONS}
    series["all"] = {}
    matched = defaultdict(set)
    for year, tid in CENSUS_TS.items():
        try:
            m = meta_classes(tid)
        except Exception as e:  # noqa: BLE001
            log(f"時系列 {year} {tid}: {e}")
            continue
        out.tables.append((tid, m["_title"], m["_survey"], m["_updated"]))
        # 分類 id は表ごとに違うので名前で探す
        occ_key = next(k for k, v in m.items() if isinstance(v, dict) and any("大工" in n for n in v.values()))
        st_key = next((k for k, v in m.items() if isinstance(v, dict) and any("雇人のない業主" in n for n in v.values())), None)
        sex_key = next((k for k, v in m.items() if isinstance(v, dict) and k not in (occ_key, st_key) and any(n in ("男", "男性") for n in v.values())), None)
        occ_names = {c: strip_code(n) for c, n in m[occ_key].items()}
        if year in (1985, 2000, 2010):
            log(f"時系列 {year} 職業名（確認用）: " + " / ".join(n for n in occ_names.values() if re.search("電|ブロック|タイル|れんが|型枠|鉄筋|塗装|建設|採掘|総数", n)))
        tot_codes = {c for c, n in occ_names.items() if re.fullmatch(r"総数(（職業.*）)?|職業総数|職業計", n)}
        if not tot_codes:
            log(f"時系列 {year}: 総数が見つからない。先頭: {list(occ_names.values())[:5]}")
        st_ok = {c for c, n in (m.get(st_key) or {}).items() if n in ("総数", "雇人のない業主")}
        sex_ok = {c for c, n in (m.get(sex_key) or {}).items() if n in ("総数", "男女計")}
        for r in stats_data(tid):
            if st_key and r.get(st_key) not in st_ok:
                continue
            if sex_key and r.get(sex_key) not in sex_ok:
                continue
            occ = r.get(occ_key)
            name = occ_names.get(occ, "")
            stn = (m.get(st_key) or {}).get(r.get(st_key), "総数")
            out.add("census_ts", tid, "00000", "全国", str(year), [(occ, name), (r.get(st_key, ""), stn)], "workers", r["value"], "人")
            if r["value"] is None:
                continue
            key = "total" if stn == "総数" else "self_employed"
            targets = ["all"] if occ in tot_codes else [o["id"] for o in OCCUPATIONS if re.search(o["ts"], name)]
            for t in targets:
                d = series[t].setdefault(str(year), {})
                d[key] = d.get(key, 0) + r["value"]
                matched[t].add(f"{year}:{name}")
    for k, v in sorted(matched.items()):
        log(f"時系列 {k}: " + " / ".join(sorted(v)))
    ui["census_ts"] = series
    ui["census_ts_matched"] = {k: sorted(v) for k, v in matched.items()}


def fetch_econ(out: Out, ui: dict):
    m = meta_classes(ECON_TABLE)
    out.tables.append((ECON_TABLE, m["_title"], m["_survey"], m["_updated"]))
    inds = [c for c in ECON_INDUSTRIES if c in m["cat01"]]
    vals = defaultdict(dict)
    for r in stats_data(ECON_TABLE, cdTab=",".join(ECON_TAB), cdCat01=",".join(inds), cdCat02=",".join(ECON_ORG)):
        ind, org, area, tab = r["cat01"], r["cat02"], r["area"], r["tab"]
        out.add("econ_census", ECON_TABLE, area, m["area"].get(area, ""), "2021",
                [(ind, m["cat01"].get(ind, "")), (org, m["cat02"].get(org, ""))], ECON_TAB[tab], r["value"], "事業所" if tab.startswith("102") else "人")
        # 画面用は全国と都道府県だけ
        if area == "00000" or (area.endswith("000") and len(area) == 5):
            vals[(ind, area)][f"{ECON_TAB[tab]}_{ECON_ORG[org]}"] = r["value"]
    ui["econ_industries"] = {c: m["cat01"][c] for c in inds}
    ui["econ"] = {f"{i}|{a}": v for (i, a), v in vals.items()}


def fetch_wage(out: Out, ui: dict):
    codes = sorted({o["wage"] for o in OCCUPATIONS if o.get("wage")} | set(WAGE_EXTRA))
    # 全国（企業規模計・男女計）
    m = meta_classes(WAGE_TABLE)
    out.tables.append((WAGE_TABLE, m["_title"], m["_survey"], m["_updated"]))
    occ_key = next(k for k, v in m.items() if isinstance(v, dict) and "1661" in v)
    size_key = next(k for k, v in m.items() if isinstance(v, dict) and k != occ_key and any("企業規模計" in n for n in v.values()))
    sex_key = next(k for k, v in m.items() if isinstance(v, dict) and k not in (occ_key, size_key) and any(n == "男女計" for n in v.values()))
    size_tot = next(c for c, n in m[size_key].items() if "企業規模計" in n)
    sex_tot = next(c for c, n in m[sex_key].items() if n == "男女計")
    nat = defaultdict(dict)
    for r in stats_data(WAGE_TABLE, **{f"cd{size_key.capitalize()}": size_tot, f"cd{sex_key.capitalize()}": sex_tot,
                                       f"cd{occ_key.capitalize()}": ",".join(codes)}):
        tab = r["tab"]
        out.add("wage", WAGE_TABLE, "00000", "全国", r["time"][:4], [(r[occ_key], m[occ_key].get(r[occ_key], "")), (tab, m["tab"].get(tab, ""))],
                WAGE_TAB.get(tab, "tab" + tab), r["value"], "")
        nat[(r[occ_key], r["time"][:4])][WAGE_TAB.get(tab, "tab" + tab)] = r["value"]
    ui["wage_names"] = {c: m[occ_key].get(c, "") for c in codes}
    ui["wage"] = {f"{o}|{y}": v for (o, y), v in nat.items()}
    # 全職種の平均（比べる物差し）: 全職種（小分類）を労働者数で重み付けして平均する
    acc = defaultdict(lambda: defaultdict(float))
    for r in stats_data(WAGE_TABLE, **{f"cd{size_key.capitalize()}": size_tot, f"cd{sex_key.capitalize()}": sex_tot}):
        k = WAGE_TAB.get(r["tab"])
        if k and r["value"] is not None:
            acc[(r[occ_key], r["time"][:4])][k] = r["value"]
    tot = defaultdict(lambda: defaultdict(float))
    for (occ, y), v in acc.items():
        w = v.get("workers_10")
        if not w:
            continue
        tot[y]["workers_10"] += w
        for f in ("age", "tenure", "monthly_pay", "scheduled_pay", "annual_bonus"):
            if f in v:
                tot[y][f] += v[f] * w
                tot[y]["_w_" + f] += w
    for y, v in tot.items():
        ui["wage"][f"all|{y}"] = {f: round(v[f] / v["_w_" + f], 1) for f in ("age", "tenure", "monthly_pay", "scheduled_pay", "annual_bonus") if v.get("_w_" + f)}
        ui["wage"][f"all|{y}"]["workers_10"] = v["workers_10"]
    # 都道府県（男女計）
    m = meta_classes(WAGE_PREF_TABLE)
    out.tables.append((WAGE_PREF_TABLE, m["_title"], m["_survey"], m["_updated"]))
    occ_key = next(k for k, v in m.items() if isinstance(v, dict) and "1661" in v)
    sex_key = next(k for k, v in m.items() if isinstance(v, dict) and k != occ_key and any(n == "男女計" for n in v.values()))
    sex_tot = next(c for c, n in m[sex_key].items() if n == "男女計")
    pref = defaultdict(dict)
    for r in stats_data(WAGE_PREF_TABLE, **{f"cd{sex_key.capitalize()}": sex_tot, f"cd{occ_key.capitalize()}": ",".join(codes),
                                            "cdTab": ",".join(WAGE_TAB)}):
        tab = r["tab"]
        out.add("wage_pref", WAGE_PREF_TABLE, r["area"], m["area"].get(r["area"], ""), r["time"][:4],
                [(r[occ_key], m[occ_key].get(r[occ_key], "")), (tab, m["tab"].get(tab, ""))], WAGE_TAB[tab], r["value"], "")
        pref[(r[occ_key], r["area"], r["time"][:4])][WAGE_TAB[tab]] = r["value"]
    ui["wage_pref"] = {f"{o}|{a}|{y}": v for (o, a, y), v in pref.items()}
    ui["wage_tabs"] = {v: m["tab"].get(k, "") + "（" + str(k) + "）" for k, v in WAGE_TAB.items()}


def build(only: list[str] | None = None):
    BUILD.mkdir(parents=True, exist_ok=True)
    out, ui = Out(), {}
    steps = {"census_status": fetch_census_status, "census_age": fetch_census_age, "census_ts": fetch_census_ts,
             "econ": fetch_econ, "wage": fetch_wage}
    prev = {}
    pj = PUBLIC / "data" / "workforce.json"
    if pj.exists():
        prev = json.loads(pj.read_text(encoding="utf-8"))
    failed = []
    for name, fn in steps.items():
        if only and name not in only:
            continue
        try:
            fn(out, ui)
        except Exception as e:  # noqa: BLE001
            log(f"::warning::{name} の取得に失敗: {e}")
            failed.append(name)
    # 取れなかった部分は前回の値を残す（劣化させない）
    for k, v in prev.items():
        ui.setdefault(k, v)
    ui["occupations"] = [{k: v for k, v in o.items() if k != "ts"} for o in OCCUPATIONS]
    ui["sources"] = [{"table_id": t, "title": ti, "survey": s, "updated": u} for t, ti, s, u in out.tables] or prev.get("sources", [])
    ui["fetched_at"] = now_jst().isoformat()
    ui["credit"] = "出典: 政府統計の総合窓口(e-Stat)（総務省「国勢調査」「経済センサス‐活動調査」、厚生労働省「賃金構造基本統計調査」）を加工して作成"
    pj.write_text(json.dumps(compact(ui), ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    log(f"public/data/workforce.json {pj.stat().st_size / 1e3:.0f} KB")

    if out.rows:
        csv_p = BUILD / "estat_values.csv"
        with open(csv_p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["dataset", "table_id", "area_code", "area_name", "time", "dim1", "dim2", "dim3", "dim4",
                        "dim1_name", "dim2_name", "dim3_name", "dim4_name", "measure", "value", "unit"])
            w.writerows(out.rows)
        import duckdb
        con = duckdb.connect()
        con.execute(f"""COPY (SELECT * FROM read_csv('{csv_p}', header=true, all_varchar=true)
                     ) TO '{BUILD / 'estat_values.raw.parquet'}' (FORMAT parquet)""")
        con.execute(f"""COPY (SELECT dataset, table_id, area_code, area_name, time, dim1, dim2, dim3, dim4,
                       dim1_name, dim2_name, dim3_name, dim4_name, measure, TRY_CAST(value AS DOUBLE) AS value, unit,
                       TIMESTAMP '{now_jst().strftime('%Y-%m-%d %H:%M:%S')}' AS fetched_at
                     FROM '{BUILD / 'estat_values.raw.parquet'}') TO '{BUILD / 'estat_values.parquet'}' (FORMAT parquet, COMPRESSION zstd)""")
        log(f"build/estat_values.parquet {len(out.rows):,} 行")
        os.remove(csv_p)
        os.remove(BUILD / "estat_values.raw.parquet")
    ts = now_jst().isoformat()
    counts = defaultdict(int)
    for r in out.rows:
        counts[r[1]] += 1
    for t, ti, sv, u in out.tables:
        write_source_log({"run_id": f"estat-{t}-{ts[:10]}", "source": "e-stat", "url": f"https://www.e-stat.go.jp/dbview?sid={t}",
                          "started_at": ts, "finished_at": ts, "rows_in": counts.get(t, 0), "sha256": None, "status": "ok",
                          "message": f"{ti}（調査 {sv}・更新 {u}）"}, "estat_source_log.jsonl")
    if failed:
        sys.exit(f"失敗: {failed}")


def search(word: str, code: str | None, year: str | None, limit: int = 60):
    d = call("getStatsList", searchWord=word, statsCode=code, surveyYears=year, limit=limit)["GET_STATS_LIST"]
    tables = as_list(d.get("DATALIST_INF", {}).get("TABLE_INF"))
    print(f"## search word={word} code={code} year={year} hits={d.get('DATALIST_INF', {}).get('NUMBER')}")
    for t in tables:
        print("\t".join([t.get("@id", ""), txt(t.get("STAT_NAME")), str(t.get("SURVEY_DATE", "")),
                         txt(t.get("STATISTICS_NAME"))[:60], txt(t.get("TITLE"))[:120], str(t.get("OVERALL_TOTAL_NUMBER", ""))]))


def meta(table_id: str):
    for k, v in meta_classes(table_id).items():
        if isinstance(v, dict):
            print(f"## {k} ({len(v)})")
            for c, n in list(v.items())[:400]:
                print(f"  {c}\t{n}")
        else:
            print(f"## {k}: {v}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--only", nargs="*")
    s = sub.add_parser("search"); s.add_argument("word"); s.add_argument("--code"); s.add_argument("--year"); s.add_argument("--limit", type=int, default=60)
    m = sub.add_parser("meta"); m.add_argument("table_id")
    a = ap.parse_args()
    if a.cmd == "build":
        build(a.only)
    elif a.cmd == "search":
        search(a.word, a.code, a.year, a.limit)
    else:
        meta(a.table_id)


if __name__ == "__main__":
    main()
