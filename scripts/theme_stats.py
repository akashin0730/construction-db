"""テーマ別の深掘りで見る政府統計（e-Stat・国土交通省）を取って、画面と毎朝の通知で使える形にする。

ontology/deep.yaml の stats に書く id と、ここの SERIES の id が対応する。
  big50_orders         建設工事受注動態統計調査（大手50社）: 受注高の時系列（発注者別・建築/土木・海外）と、
                       民間の工事種類別（工場・発電所、倉庫・流通、事務所、住宅など）
  construction_output  建設総合統計: 全国の出来高（建築の居住用・非居住用、土木、民間・公共）
  housing_starts       建築着工統計: 利用関係別の新設住宅戸数（持家・貸家・分譲…）。国交省の時系列表（毎月末に更新。e-Stat の DB は年1回しか更新されない）
  labor_shortage       建設労働需給調査: 職種別の技能労働者の過不足率（毎月25日ごろ。プラス=不足、マイナス=過剰）
  cost_deflator        建設工事費デフレーター: 工事費の水準（基準年度=100。毎月末）

  python scripts/theme_stats.py build     # 取得して build/theme_stats.parquet と public/data/theme_stats.json を書く

e-Stat の表は ESTAT_APP_ID（Actions のシークレット）が要る（scripts/estat.py）。国交省の Excel は xlrd / openpyxl で読む（キー不要）。
"""
from __future__ import annotations

import argparse
import io
import json
import re
import sys
import unicodedata
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import estat  # noqa: E402
from common import BUILD, PUBLIC, http_get, log, now_jst, write_source_log  # noqa: E402

OUT_JSON = PUBLIC / "data" / "theme_stats.json"
OUT_PQ = BUILD / "theme_stats.parquet"
KEEP_MONTHS = 12 * 12  # 画面用は直近12年

# 系列: table=e-Stat の表、filters=取る範囲、lines=(分類の値 → 画面の名前)。値は表の単位のまま（unit）
SERIES = [
    {"id": "big50_orders", "name": "大手50社の受注高", "unit": "百万円", "table": "0003126275",
     "source": "建設工事受注動態統計調査（大手50社調査・国土交通省）", "dim": "cat01",
     "lines": {"100": "合計", "120": "民間等", "130": "うち製造業", "140": "うち非製造業", "230": "公共機関",
               "340": "海外", "350": "建築", "360": "土木", "380": "手持ち工事高"}},
    {"id": "big50_private_by_use", "parent": "big50_orders", "name": "大手50社の民間からの受注（工事の種類別）", "unit": "百万円",
     "table": "0003126242", "source": "建設工事受注動態統計調査（大手50社調査・国土交通省）", "dim": "cat01",
     "filters": {"cdCat02": "220"},
     "lines": {"100": "事務所・庁舎", "120": "店舗", "130": "工場・発電所", "140": "倉庫・流通施設", "150": "住宅",
               "160": "教育・研究・文化", "170": "医療・福祉", "200": "建築計", "290": "土木計", "300": "合計"}},
    {"id": "construction_output", "name": "建設工事の出来高（全国）", "unit": "億円", "table": "0003458439",
     "source": "建設総合統計（国土交通省）", "dim": "cat01", "filters": {"cdTab": "100", "cdCat02": "100"},
     "lines": {"100": "合計", "120": "建築（居住用）", "130": "建築（非居住用）", "170": "土木"}},
    {"id": "construction_output_pp", "parent": "construction_output", "name": "建設工事の出来高（民間・公共）", "unit": "億円",
     "table": "0003458439", "source": "建設総合統計（国土交通省）", "dim": "cat02", "filters": {"cdTab": "100", "cdCat01": "100"},
     "lines": {"110": "民間", "120": "公共"}},
    {"id": "housing_starts", "name": "新設住宅着工戸数（利用関係別）", "unit": "戸", "read": "read_housing",
     "page": "https://www.mlit.go.jp/sogoseisaku/jouhouka/sosei_jouhouka_tk4_000002.html", "link": r"jyuu_ken\.xls",
     "source": "建築着工統計調査（国土交通省）",
     "lines": {"総計": "計", "持家": "持家", "貸家": "貸家", "分譲住宅": "分譲住宅", "マンション": "うちマンション", "一戸建て": "うち一戸建"}},
    {"id": "labor_shortage", "name": "技能労働者の過不足率（プラス＝不足、マイナス＝過剰）", "unit": "％", "read": "read_labor",
     "page": "https://www.mlit.go.jp/toukeijouhou/chojou/rodo.htm", "link": r"labor_xls_data/labor_[A-Z]\d+\.\d+\.xls",
     "source": "建設労働需給調査（国土交通省）",
     "lines": {"8職種計": "8職種計", "型わく工(土木)": "型わく工（土木）", "型わく工(建築)": "型わく工（建築）", "左官": "左官", "とび工": "とび工",
               "鉄筋工(土木)": "鉄筋工（土木）", "鉄筋工(建築)": "鉄筋工（建築）", "電工": "電工", "配管工": "配管工"}},
    {"id": "cost_deflator", "name": "建設工事費デフレーター（工事費の水準）", "unit": "（基準年度=100）", "read": "read_deflator",
     "page": "https://www.mlit.go.jp/statistics/details/t-other-2_tk_000362.html", "link": r"deftsuki_\d+\.xlsx",
     "source": "建設工事費デフレーター（国土交通省）",
     "lines": {"建設総合": "建設総合", "建築総合": "建築総合", "住宅総合": "住宅", "非住宅総合": "非住宅", "土木総合": "土木総合"}},
]
POINTS = {"％"}   # 割合の統計。前年同月比ではなく、前年同月との差（ポイント）で比べる


# ---------------------------------------------------------------- 国交省の Excel（→ {列の見出し: {YYYY-MM: 値}}）

ERA = {"R": 2018, "H": 1988, "令和": 2018, "平成": 1988}


def squash(v) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(v if v is not None else "")))


def num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def column(head: list[list], name: str) -> int:
    """見出しの行のどこかに name がある、いちばん左の列"""
    for j in range(max(len(r) for r in head)):
        if any(j < len(r) and squash(r[j]) == name for r in head):
            return j
    raise ValueError(f"列「{name}」が見つからない（表の作りが変わった疑い）")


def xls_rows(body: bytes, sheet) -> list[list]:
    import xlrd
    b = xlrd.open_workbook(file_contents=body)
    s = b.sheet_by_index(sheet) if isinstance(sheet, int) else b.sheet_by_name(sheet)
    return [s.row_values(i) for i in range(s.nrows)]


def take(rows: list[tuple[str, list]], cols: dict[str, int]) -> dict[str, dict[str, float]]:
    return {name: {m: v for m, r in rows if (v := num(r[j])) is not None} for name, j in cols.items()}


def read_housing(body: bytes, names: list[str]) -> dict:
    """月の行は「R8年11月」か、前の行から続く月の数字だけ（「H9年1月」の下の 2、3…）。上にある年度計・累計と昭和の行は読まない"""
    R = xls_rows(body, 0)
    cols = {n: column(R[2:6], n) for n in names}
    rows, year, prev = [], None, 0
    for r in R:
        if m := re.fullmatch(r"([RH])(\d+)年(\d+)月", squash(r[0])):
            year, prev = ERA[m[1]] + int(m[2]), int(m[3])
        elif year and re.sub(r"\.0$", "", squash(r[0])) == str(prev + 1) and prev < 12:   # 数字が文字で入っている行もある
            prev += 1
        else:
            continue
        rows.append((f"{year}-{prev:02d}", r))
    return take(rows, cols)


def read_labor(body: bytes, names: list[str]) -> dict:
    """表－1（職種別の過不足率の推移、原数値）。月の行は「令和2年 3月」か「6月」だけ（年は前の行から続く）。表紙の調査月より先は空の行"""
    cover = "".join(squash(c) for r in xls_rows(body, "表紙")[:8] for c in r)
    m = re.search(r"\(令和(\d+)(?:\.0)?年(\d+)(?:\.0)?月調査\)", cover)
    if not m:
        raise ValueError("表紙の調査月が読めない")
    last = f"{ERA['令和'] + int(m[1])}-{int(m[2]):02d}"
    R = xls_rows(body, "職種別表")
    cols = {n: column(R[3:5], n) for n in names}
    rows, year, prev = [], None, 0
    for r in R[9:]:
        t = squash(r[0])
        x = re.fullmatch(r"(?:(令和|平成)?(元|\d+)年)?(\d+)月", t)
        if not x:
            continue
        mo = int(x[3])
        if x[1]:
            year = ERA[x[1]] + (1 if x[2] == "元" else int(x[2]))
        elif year is None:
            continue
        elif mo < prev:   # 「31年1月」「1月」: 12月の次の行
            year += 1
        prev = mo
        ym = f"{year}-{mo:02d}"
        if ym <= last:
            rows.append((ym, r))
    return take(rows, cols)


def read_deflator(body: bytes, names: list[str]) -> dict:
    import openpyxl
    R = [list(r) for r in openpyxl.load_workbook(io.BytesIO(body), data_only=True).worksheets[0].iter_rows(values_only=True)]
    cols = {n: column([R[9]], n) for n in names}   # 見出しは上の段の名前を下まで埋めてあるので、いちばん下の段で見る
    return take([(f"{int(r[0])}-{int(r[1]):02d}", r) for r in R[10:] if num(r[0]) and num(r[1])], cols)


def check_months(got: dict[str, dict[str, float]]) -> None:
    """月が飛んでいたら読み違い（画面に誤った数字を出さず、前回の値を残す）"""
    for name, pts in got.items():
        ms = sorted(pts)
        idx = [int(m[:4]) * 12 + int(m[5:]) for m in ms]
        if len(ms) < 24 or idx[-1] - idx[0] != len(idx) - 1:
            raise ValueError(f"{name}: 月が続いていない（{ms[:1]}〜{ms[-1:]}・{len(ms)}か月）")


def fetch_mlit(s: dict) -> tuple[list[dict], dict]:
    page = http_get(s["page"]).decode("utf-8", "replace")
    m = re.search(r'href="([^"]*' + s["link"] + ')"', page)
    if not m:
        raise ValueError("ページに Excel へのリンクが見つからない")
    url = urllib.parse.urljoin(s["page"], m[1])
    got = globals()[s["read"]](http_get(url), list(s["lines"]))
    check_months(got)
    rows = [{"series": s["id"], "line": s["lines"][n], "month": mo, "value": round(v, 2), "unit": s["unit"]} for n, pts in got.items() for mo, v in pts.items()]
    return rows, {"title": s["name"], "updated": None}


def month_of(code: str) -> str | None:
    """e-Stat の時間コード 2026001010 → 2026-10（月次以外は None）"""
    s = str(code)
    if len(s) == 10 and s[4:6] == "00" and s[6:8] == s[8:10] and "01" <= s[8:10] <= "12":
        return f"{s[:4]}-{s[8:10]}"
    return None


def fetch(series: dict) -> tuple[list[dict], dict]:
    if series.get("read"):
        return fetch_mlit(series)
    meta = estat.meta_classes(series["table"])
    want = set(series["lines"])
    rows = []
    for r in estat.stats_data(series["table"], **(series.get("filters") or {})):
        k = r.get(series["dim"])
        m = month_of(r.get("time", ""))
        if k not in want or m is None or r["value"] is None:
            continue
        rows.append({"series": series["id"], "line": series["lines"][k], "month": m, "value": r["value"], "unit": series["unit"]})
    return rows, {"title": meta.get("_title"), "updated": meta.get("_updated")}


def yoy(points: list[list]) -> float | None:
    if len(points) < 13:
        return None
    last_m, last_v = points[-1]
    y, mo = int(last_m[:4]) - 1, last_m[5:]
    prev = dict(points).get(f"{y}-{mo}")
    return None if not prev else last_v / prev - 1


def diff(points: list[list]) -> float | None:
    """前年同月との差（割合の統計用）"""
    m, v = points[-1]
    prev = dict(points).get(f"{int(m[:4]) - 1}-{m[5:]}")
    return None if prev is None else round(v - prev, 2)


def build(only: list[str] | None = None) -> None:
    import duckdb

    BUILD.mkdir(parents=True, exist_ok=True)
    old = json.loads(OUT_JSON.read_text(encoding="utf-8")) if OUT_JSON.exists() else {"series": {}}
    doc = {"_about": "テーマ別の深掘りで見る政府統計（e-Stat・国土交通省）。scripts/theme_stats.py が作る。値は表の単位のまま。",
           "built_at": now_jst().isoformat(), "series": dict(old.get("series", {}))}
    all_rows, failed = [], []
    for s in SERIES:
        if only and s["id"] not in only and s.get("parent") not in only:
            continue
        t0 = now_jst()
        url = s.get("page") or f"https://www.e-stat.go.jp/dbview?sid={s['table']}"
        try:
            rows, meta = fetch(s)
        except Exception as e:  # noqa: BLE001  1つの表の失敗で全体を止めない（前回の値を残す）
            log(f"::warning::{s['id']}: {e}")
            failed.append(s["id"])
            write_source_log({"source": f"theme_stats_{s['id']}", "url": url,
                              "started_at": t0, "finished_at": now_jst(), "status": "error", "message": str(e)[:300]}, "theme_source_log.jsonl")
            continue
        all_rows += rows
        lines = []
        for label in s["lines"].values():
            pts = sorted([[r["month"], r["value"]] for r in rows if r["line"] == label])[-KEEP_MONTHS:]
            if pts:
                lines.append({"label": label, "points": pts, "last": pts[-1], "yoy": None if s["unit"] in POINTS else yoy(pts),
                              **({"diff": diff(pts)} if s["unit"] in POINTS else {})})
        doc["series"][s["id"]] = {"name": s["name"], "unit": s["unit"], "source": s["source"], "parent": s.get("parent"),
                                  "table": s.get("table"), "url": url,
                                  "title": meta["title"], "updated": meta["updated"],
                                  "latest": max((ln["last"][0] for ln in lines), default=None), "lines": lines}
        log(f"{s['id']}: {len(rows)} 値・最新 {doc['series'][s['id']]['latest']}")
        write_source_log({"source": f"theme_stats_{s['id']}", "url": url,
                          "started_at": t0, "finished_at": now_jst(), "status": "ok", "rows": len(rows),
                          "message": f"{meta['title']}（更新 {meta['updated']}）"}, "theme_source_log.jsonl")
    OUT_JSON.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    if all_rows:
        con = duckdb.connect()
        tmp = BUILD / "theme_stats.jsonl"
        tmp.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in all_rows), encoding="utf-8")
        con.execute(f"COPY (SELECT * FROM read_json('{tmp}', format='newline_delimited') ORDER BY series, line, month) "
                    f"TO '{OUT_PQ}' (FORMAT parquet, COMPRESSION zstd)")
    if failed:
        sys.exit(f"失敗: {failed}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build")
    b.add_argument("--only", nargs="*")
    a = ap.parse_args()
    build(a.only)


if __name__ == "__main__":
    main()
