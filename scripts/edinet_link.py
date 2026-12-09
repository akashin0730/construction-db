#!/usr/bin/env python3
"""EDINET コードリスト → 法人番号との対応表、上場建設会社のタグ、company-analysis の決算の取り込み

出典:
  EDINET コードリスト（金融庁、API キー不要）
    https://disclosure2dl.edinet-fsa.go.jp/searchdocument/codelist/Edinetcode.zip
    列: ＥＤＩＮＥＴコード, 提出者種別, 上場区分, …, 提出者業種, 証券コード, 提出者法人番号
  決算: akashin0730/company-analysis の data/u/co/JP_*.json（全上場の数値）と data/co/JP_*.json（38社、書類ID付き）

使い方:
  python scripts/edinet_link.py codes                         # build/company_id_edinet.parquet, build/segment_edinet.parquet
  python scripts/edinet_link.py codes --zip Edinetcode.zip
  python scripts/edinet_link.py financials --repo ../company-analysis   # build/financials.parquet
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import sys
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, http_get, log, now_jst, write_source_log  # noqa: E402

CODELIST = "https://disclosure2dl.edinet-fsa.go.jp/searchdocument/codelist/Edinetcode.zip"


def read_codelist(zip_bytes: bytes) -> list[dict]:
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        name = next(n for n in zf.namelist() if n.lower().endswith(".csv"))
        text = zf.read(name).decode("cp932", "replace")
    lines = text.splitlines()
    # 1行目はダウンロード日などの説明、2行目が見出し
    head_i = next(i for i, l in enumerate(lines[:5]) if "ＥＤＩＮＥＴコード" in l or "EDINETコード" in l)
    rows = list(csv.DictReader(lines[head_i:]))
    norm = []
    for r in rows:
        g = lambda *ks: next((r[k].strip() for k in ks if k in r and r[k] is not None), "")  # noqa: E731
        norm.append({
            "edinet": g("ＥＤＩＮＥＴコード", "EDINETコード"),
            "listed": g("上場区分"),
            "name": g("提出者名"),
            "industry": g("提出者業種"),
            "sec_code": g("証券コード"),
            "corp_no": g("提出者法人番号"),
        })
    return norm


def cmd_codes(zip_path: str | None):
    import duckdb

    started = now_jst()
    data = Path(zip_path).read_bytes() if zip_path else http_get(CODELIST)
    rows = [r for r in read_codelist(data) if len(r["corp_no"]) == 13]
    src, ts = f"edinet_codelist_{started:%Y%m%d}", started.strftime("%Y-%m-%d %H:%M:%S")
    ids, segs = [], []
    for r in rows:
        ids.append((r["corp_no"], "edinet", r["edinet"], src, ts))
        if r["sec_code"]:
            ids.append((r["corp_no"], "sec_code", r["sec_code"][:4], src, ts))
        if r["industry"] == "建設業":
            segs.append((r["corp_no"], "construction", "official", "edinet_industry=建設業", src, ts))
        if r["listed"] == "上場" and r["industry"] == "建設業":
            segs.append((r["corp_no"], "listed_construction", "official", "edinet_listed_construction", src, ts))
    con = duckdb.connect()
    con.execute("CREATE TABLE i(corp_no VARCHAR, id_type VARCHAR, id_value VARCHAR, source VARCHAR, fetched_at TIMESTAMP)")
    con.executemany("INSERT INTO i VALUES (?,?,?,?,?)", ids)
    con.execute("CREATE TABLE s(corp_no VARCHAR, segment VARCHAR, confidence VARCHAR, basis VARCHAR, source VARCHAR, fetched_at TIMESTAMP)")
    if segs:
        con.executemany("INSERT INTO s VALUES (?,?,?,?,?,?)", segs)
    BUILD.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY (SELECT DISTINCT * FROM i) TO '{BUILD / 'company_id_edinet.parquet'}' (FORMAT parquet)")
    con.execute(f"COPY (SELECT DISTINCT * FROM s) TO '{BUILD / 'segment_edinet.parquet'}' (FORMAT parquet)")
    log(f"EDINET コード {len(rows):,} 件（法人番号あり）、建設業タグ {len(segs):,} 件")
    write_source_log({"run_id": started.isoformat(), "source": src, "url": CODELIST, "started_at": started,
                      "finished_at": now_jst(), "rows_in": len(rows), "status": "ok"})


def cmd_financials(repo: Path):
    """company-analysis の JSON を（法人番号, 期末, 期の種類, 指標）の縦長に直す。"""
    import duckdb

    started = now_jst()
    ids = BUILD / "company_id_edinet.parquet"
    if not ids.exists():
        raise SystemExit("先に `edinet_link.py codes` を実行してください")
    con = duckdb.connect()
    code2corp = dict(con.execute(f"SELECT id_value, corp_no FROM '{ids}' WHERE id_type='sec_code'").fetchall())
    ts = started.strftime("%Y-%m-%d %H:%M:%S")
    rows, missing = {}, set()
    # 広く浅い全上場（値だけ）を先に、書類ID付きの詳しい38社で上書き
    for sub, detailed in (("data/u/co", False), ("data/co", True)):
        for p in sorted((repo / sub).glob("JP_*.json")):
            code = p.stem.split("_", 1)[1]
            corp = code2corp.get(code)
            if not corp:
                missing.add(code)
                continue
            facts = json.loads(p.read_text()).get("facts", {})
            for key, vals in facts.items():
                ptype, _, end = key.partition(":")
                filed = vals.get("_f") if isinstance(vals, dict) else None
                for metric, v in vals.items():
                    if metric.startswith("_"):
                        continue
                    if detailed and isinstance(v, dict):
                        val, doc, fd = v.get("v"), v.get("src"), v.get("filed")
                    else:
                        val, doc, fd = v, None, filed
                    if not isinstance(val, (int, float)):
                        continue
                    rows[(corp, end, ptype, metric)] = (corp, end, ptype, metric, float(val), "JPY" if metric not in
                                                        ("equity_ratio", "roe") else "ratio", doc, fd,
                                                        f"company-analysis:{sub}", ts)
    con.execute("""CREATE TABLE f(corp_no VARCHAR, period_end DATE, period_type VARCHAR, metric VARCHAR, value DOUBLE,
                   unit VARCHAR, doc_id VARCHAR, filed_on DATE, source VARCHAR, fetched_at TIMESTAMP)""")
    con.executemany("INSERT INTO f VALUES (?,?,?,?,?,?,?,?,?,?)", list(rows.values()))
    con.execute(f"COPY f TO '{BUILD / 'financials.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
    log(f"決算 {len(rows):,} 行、法人番号に結べなかった証券コード {len(missing)} 件")
    write_source_log({"run_id": started.isoformat(), "source": "company-analysis", "url": str(repo),
                      "started_at": started, "finished_at": now_jst(), "rows_in": len(rows), "status": "ok",
                      "message": f"unmatched={len(missing)}"})


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["codes", "financials"])
    ap.add_argument("--zip")
    ap.add_argument("--repo", default="../company-analysis")
    a = ap.parse_args(argv)
    if a.cmd == "codes":
        cmd_codes(a.zip)
    else:
        cmd_financials(Path(a.repo))


if __name__ == "__main__":
    main()
