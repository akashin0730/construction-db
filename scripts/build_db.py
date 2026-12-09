#!/usr/bin/env python3
"""build/ の Parquet をまとめて DuckDB ファイルと公開用ファイルを作る。

出力:
  build/construction.duckdb                 全テーブル入りの DB（GitHub Releases に置く）
  build/release/*.parquet                   テーブルごとの Parquet（同上。DuckDB からURLで直接読める）
  public/data/companies_construction.parquet 画面用: 建設関連の会社だけ（GitHub Pages に置く。100MB 未満に保つ）
  public/data/stats.json                    件数と最終取得日（鮮度チェック用）

建設関連の判定（segment テーブル）:
  official  … EDINET の業種=建設業 など公的データ由来
  inferred  … 商号のキーワードからの推定（建設業許可の名簿が使えるようになるまでのつなぎ）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, ROOT, log, now_jst  # noqa: E402

# 商号に含まれていれば「建設関連の候補」とする語（推定。誤りを含む前提で confidence='inferred'）
# 強い語はそれだけで候補。弱い語は建設以外にも多い（2026-12 の抜き取り検査で全体の約1割が建設以外、
# 多くは「ハウス」「ホーム」「工業所」など）ので、WEAK_EXCLUDE の語を含むときは候補にしない。
STRONG_KEYWORDS = [
    "建設", "建築", "工務店", "工務", "土木", "建工", "設備", "電設", "電工", "電気工事", "管工", "空調",
    "塗装", "防水", "内装", "解体", "舗装", "造園", "鉄筋", "鳶", "とび", "左官", "板金", "サッシ",
    "リフォーム", "ゼネコン",
]
WEAK_KEYWORDS = ["組", "基礎", "住宅", "ハウス", "ホーム", "工業所", "興業", "プラント", "エンジニアリング"]
NAME_KEYWORDS = STRONG_KEYWORDS + WEAK_KEYWORDS
WEAK_EXCLUDE = [
    "番組", "組紐", "自動車", "彫刻", "燃料", "塗料", "護謨", "ゴム", "パツキン", "パッキン", "印刷",
    "ケア", "介護", "福祉", "老人", "グループホーム", "デイ", "ゲストハウス", "ライブハウス", "ホームページ",
    "ホームセンター", "ホームヘルプ", "研究所", "基礎研", "学園", "保育", "医療", "クリニック", "プリント",
    "ソーイング", "家電",
]
# 「組」は「組合」「労働組合」などを除く（どの語でも）
EXCLUDE_PATTERNS = ["組合", "労働", "協同組合"]


def build():
    import duckdb

    master = BUILD / "company_history.parquet"
    if not master.exists():
        master = BUILD / "company_master.parquet"
    if not master.exists():
        raise SystemExit("企業マスタがありません。先に houjin.py full を実行してください")

    db_path = BUILD / "construction.duckdb"
    if db_path.exists():
        db_path.unlink()
    con = duckdb.connect(str(db_path))
    con.execute((ROOT / "sql" / "schema.sql").read_text())

    has_valid = "valid_from" in [r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{master}'").fetchall()]
    vf = "valid_from, valid_to" if has_valid else "COALESCE(assignment_date, DATE '1900-01-01'), NULL"
    con.execute(f"""
        INSERT INTO company
        SELECT corp_no, name, furigana, en_name, kind, pref_code, city_code, pref_name, city_name, street, post_code,
               assignment_date, change_date, close_date, close_cause, successor_corp_no, source, fetched_at, {vf}
        FROM '{master}'
    """)

    for name, table in (("company_id_edinet", "company_id"), ("segment_edinet", "segment"),
                        ("financials", "financials")):
        p = BUILD / f"{name}.parquet"
        if p.exists():
            con.execute(f"INSERT OR REPLACE INTO {table} SELECT * FROM '{p}'")

    like = lambda words: " OR ".join(f"name LIKE '%{k}%'" for k in words)  # noqa: E731
    kw = f"({like(STRONG_KEYWORDS)}) OR (({like(WEAK_KEYWORDS)}) AND NOT ({like(WEAK_EXCLUDE)}))"
    ex = like(EXCLUDE_PATTERNS)
    ts = now_jst().strftime("%Y-%m-%d %H:%M:%S")
    con.execute(f"""
        INSERT OR IGNORE INTO segment
        SELECT corp_no, 'construction', 'inferred', 'name_keyword', 'build_db', TIMESTAMP '{ts}'
        FROM company WHERE valid_to IS NULL AND close_date IS NULL AND ({kw}) AND NOT ({ex})
    """)

    log_p = BUILD / "source_log.jsonl"
    if log_p.exists():
        con.execute(f"""
            INSERT OR REPLACE INTO source_log
            SELECT run_id, source, url, CAST(started_at AS TIMESTAMP), CAST(finished_at AS TIMESTAMP),
                   rows_in, NULL, sha256, status, message
            FROM read_json('{log_p}', format='newline_delimited',
                 columns={{run_id:'VARCHAR', source:'VARCHAR', url:'VARCHAR', started_at:'VARCHAR',
                           finished_at:'VARCHAR', rows_in:'BIGINT', sha256:'VARCHAR', status:'VARCHAR',
                           message:'VARCHAR'}})
        """)

    rel = BUILD / "release"
    rel.mkdir(parents=True, exist_ok=True)
    for t in ("company", "segment", "company_id", "license", "financials", "event", "source_log"):
        con.execute(f"COPY {t} TO '{rel / (t + '.parquet')}' (FORMAT parquet, COMPRESSION zstd)")

    (PUBLIC / "data").mkdir(parents=True, exist_ok=True)
    out = PUBLIC / "data" / "companies_construction.parquet"
    con.execute(f"""
        COPY (
          SELECT c.corp_no, c.name, c.furigana, c.pref_name, c.city_name, c.street, c.kind, c.assignment_date,
                 bool_or(s.confidence = 'official') AS official,
                 string_agg(DISTINCT s.segment, ',') AS segments,
                 max(CASE WHEN i.id_type = 'sec_code' THEN i.id_value END) AS sec_code
          FROM company c
          JOIN segment s USING (corp_no)
          LEFT JOIN company_id i USING (corp_no)
          WHERE c.valid_to IS NULL AND c.close_date IS NULL
          GROUP BY ALL
          ORDER BY c.pref_name, c.city_name, c.name
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
    """)

    # 画面用: 建設関連の会社の通期決算（検索結果の詳細に出す）
    con.execute(f"""
        COPY (
          SELECT corp_no, period_end, metric, value, unit, doc_id, filed_on
          FROM financials
          WHERE period_type = 'FY' AND corp_no IN (SELECT corp_no FROM segment)
          ORDER BY corp_no, period_end, metric
        ) TO '{PUBLIC / "data" / "financials_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)

    q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
    stats = {
        "built_at": now_jst().isoformat(),
        "companies_total": q("SELECT count(*) FROM company WHERE valid_to IS NULL"),
        "companies_active": q("SELECT count(*) FROM company WHERE valid_to IS NULL AND close_date IS NULL"),
        "construction_official": q("SELECT count(DISTINCT corp_no) FROM segment WHERE confidence='official'"),
        "construction_inferred": q("SELECT count(DISTINCT corp_no) FROM segment WHERE confidence='inferred'"),
        "financial_rows": q("SELECT count(*) FROM financials"),
        "sources": [dict(zip(("source", "last_ok"), r)) for r in con.execute(
            "SELECT source, max(finished_at)::VARCHAR FROM source_log WHERE status='ok' GROUP BY 1 ORDER BY 1").fetchall()],
        "public_file_mb": round(out.stat().st_size / 1e6, 1),
    }
    (PUBLIC / "data" / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    con.close()
    log(json.dumps(stats, ensure_ascii=False, indent=1))
    if stats["public_file_mb"] > 90:
        raise SystemExit("公開用ファイルが 90MB を超えました（GitHub の1ファイル上限 100MB）。分割が必要です")


if __name__ == "__main__":
    build()
