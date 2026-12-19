"""テーマ別の深掘りで見る政府統計（e-Stat）を取って、画面と毎朝の通知で使える形にする。

ontology/deep.yaml の stats に書く id と、ここの SERIES の id が対応する。
  big50_orders         建設工事受注動態統計調査（大手50社）: 受注高の時系列（発注者別・建築/土木・海外）と、
                       民間の工事種類別（工場・発電所、倉庫・流通、事務所、住宅など）
  construction_output  建設総合統計: 全国の出来高（建築の居住用・非居住用、土木、民間・公共）
  housing_starts       住宅着工統計（時系列表）: 利用関係別の新設住宅戸数（持家・貸家・分譲…）
                       ※ e-Stat の DB は年1回まとめて更新されるため、最新月は国交省の公表より遅れる

  python scripts/theme_stats.py build     # 取得して build/theme_stats.parquet と public/data/theme_stats.json を書く

ESTAT_APP_ID（Actions のシークレット）が要る。取得の仕組みは scripts/estat.py を使う。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import estat  # noqa: E402
from common import BUILD, PUBLIC, log, now_jst, write_source_log  # noqa: E402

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
    {"id": "housing_starts", "name": "新設住宅着工戸数（利用関係別・e-Stat の時系列表は年1回の更新）", "unit": "戸", "table": "0003119771",
     "source": "住宅着工統計（国土交通省）", "dim": "cat01", "filters": {"cdTab": "19"},
     "lines": {"11": "計", "12": "持家", "13": "貸家", "15": "分譲住宅", "16": "うちマンション", "17": "うち一戸建"}},
]


def month_of(code: str) -> str | None:
    """e-Stat の時間コード 2026001010 → 2026-10（月次以外は None）"""
    s = str(code)
    if len(s) == 10 and s[4:6] == "00" and s[6:8] == s[8:10] and "01" <= s[8:10] <= "12":
        return f"{s[:4]}-{s[8:10]}"
    return None


def fetch(series: dict) -> tuple[list[dict], dict]:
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


def build(only: list[str] | None = None) -> None:
    import duckdb

    BUILD.mkdir(parents=True, exist_ok=True)
    old = json.loads(OUT_JSON.read_text(encoding="utf-8")) if OUT_JSON.exists() else {"series": {}}
    doc = {"_about": "テーマ別の深掘りで見る政府統計（e-Stat）。scripts/theme_stats.py が作る。値は表の単位のまま。",
           "built_at": now_jst().isoformat(), "series": dict(old.get("series", {}))}
    all_rows, failed = [], []
    for s in SERIES:
        if only and s["id"] not in only and s.get("parent") not in only:
            continue
        t0 = now_jst()
        try:
            rows, meta = fetch(s)
        except Exception as e:  # noqa: BLE001  1つの表の失敗で全体を止めない（前回の値を残す）
            log(f"::warning::{s['id']}: {e}")
            failed.append(s["id"])
            write_source_log({"source": f"theme_stats_{s['id']}", "url": f"https://www.e-stat.go.jp/dbview?sid={s['table']}",
                              "started_at": t0, "finished_at": now_jst(), "status": "error", "message": str(e)[:300]}, "theme_source_log.jsonl")
            continue
        all_rows += rows
        lines = []
        for label in s["lines"].values():
            pts = sorted([[r["month"], r["value"]] for r in rows if r["line"] == label])[-KEEP_MONTHS:]
            if pts:
                lines.append({"label": label, "points": pts, "last": pts[-1], "yoy": yoy(pts)})
        doc["series"][s["id"]] = {"name": s["name"], "unit": s["unit"], "source": s["source"], "parent": s.get("parent"),
                                  "table": s["table"], "url": f"https://www.e-stat.go.jp/dbview?sid={s['table']}",
                                  "title": meta["title"], "updated": meta["updated"],
                                  "latest": max((ln["last"][0] for ln in lines), default=None), "lines": lines}
        log(f"{s['id']}: {len(rows)} 値・最新 {doc['series'][s['id']]['latest']}")
        write_source_log({"source": f"theme_stats_{s['id']}", "url": f"https://www.e-stat.go.jp/dbview?sid={s['table']}",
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
