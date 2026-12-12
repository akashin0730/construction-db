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
from common import BUILD, PUBLIC, http_get, log, now_jst, write_source_log  # noqa: E402

API = "https://api.e-stat.go.jp/rest/3.0/app/json/"

# ---------- 職種（画面で使う職人の呼び名） ----------
# census: 国勢調査2020の職業コード / ts: 時系列表（1985〜2020）で当てる職業名の正規表現（複数当たれば合計）
# wage: 賃金構造基本統計調査の職種コード（2020年〜。職種のくくりが国勢調査より粗いものは wage_note に書く）
# industry: 経済センサスの産業小分類（その職人が主に働く工事業）/ trade: 建設業許可の29業種コード（ontology/trades.yaml）
OCCUPATIONS = [
    {"id": "construction_all", "name": "建設・採掘従事者", "census": "J", "ts": r"^建設・採掘従事者$|^建設作業者$|^採掘作業者$", "industry": "D",
     "words": ["建設・採掘従事者", "建設技能者", "建設技能労働者", "技能労働者", "技能者", "建設職人", "職人"]},
    {"id": "katawaku", "name": "型枠大工", "census": "651", "ts": r"^型枠大工$", "wage": "1651", "wage_note": "賃金は「建設躯体工事従事者」（型枠大工・とび職・鉄筋工の合計）", "industry": "072", "trade": 2,
     "words": ["型枠大工", "型枠工", "型枠"]},
    {"id": "tobi", "name": "とび職", "census": "652", "ts": r"^とび職$", "wage": "1651", "wage_note": "賃金は「建設躯体工事従事者」（型枠大工・とび職・鉄筋工の合計）", "industry": "072", "trade": 5,
     "words": ["とび職", "とび", "鳶職", "鳶", "鳶職人", "とび職人"]},
    {"id": "tekkin", "name": "鉄筋工", "census": "653", "ts": r"^鉄筋作業従事者$|^鉄筋工$", "wage": "1651", "wage_note": "賃金は「建設躯体工事従事者」（型枠大工・とび職・鉄筋工の合計）", "industry": "073", "trade": 12,
     "words": ["鉄筋工", "鉄筋作業従事者", "鉄筋職人"]},
    {"id": "daiku", "name": "大工", "census": "661", "ts": r"^大工$", "wage": "1661", "industry": "071", "trade": 3,
     "words": ["大工", "大工さん", "大工職人"]},
    {"id": "block_tile", "name": "ブロック積・タイル張", "census": "662", "ts": r"^ブロック積・タイル張従事者$|^ブロック積工$|^タイル張工$|^れんが積工", "wage": "1669", "wage_note": "賃金は「その他の建設従事者」（左官・屋根ふき・畳職などを含む）", "industry": "074", "trade": 10,
     "words": ["タイル職人", "タイル工", "ブロック工", "タイル張り"]},
    {"id": "yane", "name": "屋根ふき", "census": "663", "ts": r"^屋根ふき", "wage": "1669", "wage_note": "賃金は「その他の建設従事者」（左官・屋根ふき・畳職などを含む）", "industry": "076", "trade": 7,
     "words": ["屋根職人", "屋根ふき", "屋根葺き", "瓦職人"]},
    {"id": "sakan", "name": "左官", "census": "664", "ts": r"^左官$", "wage": "1669", "wage_note": "賃金は「その他の建設従事者」（左官・屋根ふき・畳職などを含む）", "industry": "075", "trade": 4,
     "words": ["左官", "左官職人", "左官屋"]},
    {"id": "tatami", "name": "畳職", "census": "665", "ts": r"^畳職$", "wage": "1669", "wage_note": "賃金は「その他の建設従事者」（左官・屋根ふき・畳職などを含む）", "industry": "078",
     "words": ["畳職", "畳職人", "畳屋"]},
    {"id": "haikan", "name": "配管工", "census": "666", "ts": r"^配管従事者$|^配管工$", "wage": "1666", "industry": "083", "trade": 9,
     "words": ["配管工", "配管従事者", "配管職人", "設備職人"]},
    {"id": "doboku", "name": "土木作業者", "census": "681", "ts": r"^土木従事者$|^土木作業者$|^土木作業従事者$", "wage": "1681", "wage_note": "賃金は「土木従事者，鉄道線路工事従事者」", "industry": "062", "trade": 1,
     "words": ["土木作業員", "土木作業者", "土木従事者", "土工"]},
    {"id": "denki", "name": "電気工事従事者", "census": "67", "ts": r"^電気工事従事者$|^電気工事作業者$|^電線架線・敷設従事者$|^電気通信設備工事従事者$|^その他の電気工事従事者$|^電気工事作業者$|^電線架線工$|^電気通信設備工$|^その他の電気工事作業者$", "wage": "1671", "industry": "081", "trade": 8,
     "words": ["電気工事士", "電気工事従事者", "電工", "電気職人"]},
    {"id": "kikai", "name": "建設機械オペレーター", "census": "645", "ts": r"^建設・さく井機械運転従事者$|^建設機械運転作業者$|^建設機械運転工$", "wage": "1645", "industry": "062",
     "words": ["建設機械オペレーター", "重機オペレーター", "オペレーター", "重機運転手", "建設機械運転"]},
    {"id": "crane", "name": "クレーン運転", "census": "643", "ts": r"^クレーン・ウインチ運転従事者$|^クレーン・ウインチ運転作業者$|^クレーン", "wage": "1643",
     "words": ["クレーンオペレーター", "クレーン運転士", "クレーン運転"]},
    {"id": "toso", "name": "塗装工（看板制作・画工を含む）", "census": "59n", "ts": r"^画工，塗装・看板制作従事者$|^塗装作業者$|^塗装工$", "industry": "077", "trade": 17,
     "words": ["塗装工", "塗装職人", "ペンキ屋"]},
    {"id": "bankin", "name": "板金工（建築以外を含む）", "census": "49g", "ts": r"^板金従事者$|^板金工$|^板金作業者$", "industry": "076", "trade": 15,
     "words": ["板金工", "板金職人"]},
    {"id": "zoen", "name": "植木職・造園師", "census": "463", "ts": r"^植木職，造園師$|^植木職・造園師$", "trade": 23,
     "words": ["造園師", "植木職", "植木職人", "庭師"]},
    {"id": "kenchiku_eng", "name": "建築技術者", "census": "091", "ts": r"^建築技術者$", "wage": "1091", "industry": "064",
     "words": ["建築技術者", "施工管理", "現場監督", "建築士", "設計士"]},
    {"id": "doboku_eng", "name": "土木・測量技術者", "census": "09a", "ts": r"^土木・測量技術者$|^土木技術者$|^測量技術者$", "wage": "1092", "wage_note": "賃金は「土木技術者」（測量技術者は別に 1093）", "industry": "062",
     "words": ["土木技術者", "測量技術者", "測量士", "土木施工管理"]},
]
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
WAGE_ALL_TABLE = "0003426334"    # 一般_職種（大分類）DB（全職種の計を取る）
WAGE_TAB = {"01": "age", "02": "tenure", "04": "hours", "06": "overtime_hours", "08": "monthly_pay",
            "10": "scheduled_pay", "12": "annual_bonus", "13": "workers_10"}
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
        occ_names = m[occ_key]
        if year in (1985, 2020):
            log(f"時系列 {year} 職業名（建設関係）: " + " / ".join(n for n in occ_names.values() if re.search("建設|大工|左官|とび|鉄筋|配管|土木|電気工事|電線|屋根|畳|ブロック|タイル|塗装|板金|植木|造園|技術者|機械運転|クレーン", n)))
        tot_codes = {c for c, n in occ_names.items() if re.fullmatch(r"総数|総数（職業）|職業総数", n)}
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
    # 全職種の計（比べる物差し）
    try:
        ma = meta_classes(WAGE_ALL_TABLE)
        out.tables.append((WAGE_ALL_TABLE, ma["_title"], ma["_survey"], ma["_updated"]))
        okey = next(k for k, v in ma.items() if isinstance(v, dict) and any("職種計" in n or n == "計" for n in v.values()))
        skey = next((k for k, v in ma.items() if isinstance(v, dict) and k != okey and any("企業規模計" in n for n in v.values())), None)
        xkey = next((k for k, v in ma.items() if isinstance(v, dict) and k not in (okey, skey) and any(n == "男女計" for n in v.values())), None)
        f = {f"cd{okey.capitalize()}": next(c for c, n in ma[okey].items() if "職種計" in n or n == "計")}
        if skey:
            f[f"cd{skey.capitalize()}"] = next(c for c, n in ma[skey].items() if "企業規模計" in n)
        if xkey:
            f[f"cd{xkey.capitalize()}"] = next(c for c, n in ma[xkey].items() if n == "男女計")
        for r in stats_data(WAGE_ALL_TABLE, **f):
            if r["tab"] in WAGE_TAB:
                ui["wage"].setdefault(f"all|{r['time'][:4]}", {})[WAGE_TAB[r["tab"]]] = r["value"]
    except Exception as e:  # noqa: BLE001
        log(f"全職種の賃金: {e}")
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
    pj.write_text(json.dumps(ui, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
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
    for t, ti, s, u in out.tables:
        write_source_log({"source": "e-stat", "table_id": t, "title": ti, "survey_date": s, "updated": u,
                          "fetched_at": now_jst().isoformat()}, "estat_source_log.jsonl")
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
