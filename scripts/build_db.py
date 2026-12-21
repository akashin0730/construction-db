#!/usr/bin/env python3
"""build/ の Parquet をまとめて DuckDB ファイルと公開用ファイルを作る。

出力:
  build/construction.duckdb                 全テーブル入りの DB（GitHub Releases に置く）
  build/release/*.parquet                   テーブルごとの Parquet（同上。DuckDB からURLで直接読める）
  public/data/companies_construction.parquet 画面用: 建設関連の会社だけ（GitHub Pages に置く。100MB 未満に保つ）
  public/data/stats.json                    件数と最終取得日（鮮度チェック用）

建設関連の判定（segment テーブル）:
  official  … EDINET の業種=建設業、国交省の建設業許可（法人番号に名寄せできたもの）など公的データ由来
  inferred  … 商号のキーワードからの推定（建設業許可の名簿が使えるようになるまでのつなぎ）
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, ROOT, fix_shifted_fy, log, now_jst  # noqa: E402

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
YUHO_TABLES = ("doc", "officer", "officer_change", "affiliate", "affiliate_change", "history", "segment")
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

    # 決算短信（scripts/tanshin.py が作る）: EDINET に無い期・指標だけ足す（第1・第3四半期は2024年4月から短信にしか無い）
    p = BUILD / "financials_tanshin.parquet"
    if p.exists():
        con.execute(f"INSERT OR IGNORE INTO financials SELECT * FROM '{p}'")

    load_kyoka(con)

    # プレスリリース（scripts/press.py が作る。見出し・日付・URL だけ）
    p = BUILD / "event_press.parquet"
    if p.exists():
        con.execute(f"INSERT OR REPLACE INTO event SELECT * FROM '{p}'")

    # 政府統計（scripts/estat.py が作る。国勢調査・経済センサス・賃金構造。long 形式のまま）
    p = BUILD / "estat_values.parquet"
    con.execute(f"CREATE TABLE stat_value AS SELECT * FROM '{p}'" if p.exists() else
                "CREATE TABLE stat_value (dataset VARCHAR, table_id VARCHAR, area_code VARCHAR, value DOUBLE)")

    # 有報から: 役員・関係会社・沿革・セグメント（scripts/yuho.py が作る。表はそのまま入れる）
    for name in YUHO_TABLES:
        p = BUILD / f"yuho_{name}.parquet"
        con.execute(f"CREATE TABLE yuho_{name} AS SELECT * FROM '{p}'" if p.exists() else
                    f"CREATE TABLE yuho_{name} (corp_no VARCHAR)")

    like = lambda words: " OR ".join(f"name LIKE '%{k}%'" for k in words)  # noqa: E731
    kw = f"({like(STRONG_KEYWORDS)}) OR (({like(WEAK_KEYWORDS)}) AND NOT ({like(WEAK_EXCLUDE)}))"
    ex = like(EXCLUDE_PATTERNS)
    ts = now_jst().strftime("%Y-%m-%d %H:%M:%S")
    con.execute(f"""
        INSERT OR IGNORE INTO segment
        SELECT corp_no, 'construction', 'inferred', 'name_keyword', 'build_db', TIMESTAMP '{ts}'
        FROM company WHERE valid_to IS NULL AND close_date IS NULL AND ({kw}) AND NOT ({ex})
    """)

    for log_p in (BUILD / "source_log.jsonl", BUILD / "kyoka_source_log.jsonl", BUILD / "press_source_log.jsonl",
                  BUILD / "yuho_source_log.jsonl", BUILD / "estat_source_log.jsonl",
                  BUILD / "tanshin_source_log.jsonl"):
        if not log_p.exists():
            continue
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
    for t in ("company", "segment", "company_id", "license", "license_trade", "license_detail", "license_match",
              "financials", "event", "source_log", "stat_value", *(f"yuho_{n}" for n in YUHO_TABLES)):
        con.execute(f"COPY {t} TO '{rel / (t + '.parquet')}' (FORMAT parquet, COMPRESSION zstd)")

    (PUBLIC / "data").mkdir(parents=True, exist_ok=True)
    out = PUBLIC / "data" / "companies_construction.parquet"
    con.execute(f"""
        COPY (
          SELECT c.corp_no, c.name, c.furigana, c.pref_name, c.city_name, c.street, c.kind, c.assignment_date,
                 bool_or(s.confidence = 'official') AS official,
                 string_agg(DISTINCT s.segment, ',') AS segments,
                 max(CASE WHEN i.id_type = 'sec_code' THEN i.id_value END) AS sec_code,
                 k.kyoka_codes, k.kyoka_trades, k.kyoka_tokutei, k.kyoka_expires, k.capital_thousand_yen
          FROM company c
          JOIN segment s USING (corp_no)
          LEFT JOIN company_id i USING (corp_no)
          LEFT JOIN kyoka_by_corp k USING (corp_no)
          WHERE c.valid_to IS NULL AND c.close_date IS NULL
          GROUP BY ALL
          ORDER BY c.pref_name, c.city_name, c.name
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
    """)

    # 画面用: 建設関連の会社の通期決算（検索結果の詳細に出す）。決算期を変えた会社の期末のずれを直してから書く
    con.execute("""
        CREATE TEMP TABLE fy_pub AS
        SELECT corp_no, period_end, metric, value, unit, doc_id, filed_on
        FROM financials
        WHERE period_type = 'FY' AND corp_no IN (SELECT corp_no FROM segment)
    """)
    fix_shifted_fy(con, "fy_pub")
    con.execute(f"""
        COPY (SELECT * FROM fy_pub ORDER BY corp_no, period_end, metric)
        TO '{PUBLIC / "data" / "financials_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)

    # 画面用: 建設関連の会社の中間期・四半期決算（P6=中間期の累計など。「26年9月期の決算」のような質問に使う）
    con.execute(f"""
        COPY (
          SELECT corp_no, period_end, period_type, metric, value, unit, doc_id, filed_on
          FROM financials
          WHERE period_type <> 'FY' AND corp_no IN (SELECT corp_no FROM segment)
          ORDER BY corp_no, period_end, period_type, metric
        ) TO '{PUBLIC / "data" / "financials_interim_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)

    # 画面用: 建設業許可（会社を開いたときに出す。1行=1許可。public/app.js の DETAIL_SOURCES が読む）
    con.execute(f"""
        COPY (
          SELECT l.corp_no,
                 l.license_kind || '許可 第' || lpad(CAST(l.license_number AS VARCHAR), 6, '0') || '号' AS permit_no,
                 l.authority, l.holder_name,
                 string_agg(t.trade || '(' || t.grade || ')', '、' ORDER BY t.trade_code) AS trade,
                 CASE WHEN l.has_tokutei THEN '特定あり' ELSE '一般のみ' END AS grade,
                 any_value(d.expires_on) AS expires_on,
                 any_value(d.capital_thousand_yen) AS "資本金(千円)"
          FROM license l
          LEFT JOIN license_trade t ON t.license_code = l.license_code AND t.valid_from = l.valid_from
          LEFT JOIN license_detail d ON d.license_code = l.license_code AND d.valid_to IS NULL
          WHERE l.valid_to IS NULL AND l.corp_no IS NOT NULL
          GROUP BY ALL
          ORDER BY l.corp_no, permit_no
        ) TO '{PUBLIC / "data" / "license_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)

    q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
    stats = {
        "built_at": now_jst().isoformat(),
        "companies_total": q("SELECT count(*) FROM company WHERE valid_to IS NULL"),
        "companies_active": q("SELECT count(*) FROM company WHERE valid_to IS NULL AND close_date IS NULL"),
        "construction_official": q("SELECT count(DISTINCT corp_no) FROM segment WHERE confidence='official'"),
        "construction_inferred": q("SELECT count(DISTINCT corp_no) FROM segment WHERE confidence='inferred'"),
        "financial_rows": q("SELECT count(*) FROM financials"),
        "licenses_current": q("SELECT count(*) FROM license WHERE valid_to IS NULL"),
        "licenses_individual": q("SELECT count(*) FROM license WHERE valid_to IS NULL AND is_individual"),
        "licenses_matched": q("SELECT count(*) FROM license WHERE valid_to IS NULL AND corp_no IS NOT NULL"),
        "licenses_with_detail": q("SELECT count(*) FROM license_detail WHERE valid_to IS NULL"),
        "construction_total": q("SELECT count(DISTINCT corp_no) FROM segment WHERE segment='construction'"),
        "sources": [dict(zip(("source", "last_ok"), r)) for r in con.execute(
            "SELECT source, max(finished_at)::VARCHAR FROM source_log WHERE status='ok' GROUP BY 1 ORDER BY 1").fetchall()],
        "public_file_mb": round(out.stat().st_size / 1e6, 1),
    }
    (PUBLIC / "data" / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    con.close()
    log(json.dumps(stats, ensure_ascii=False, indent=1))
    if stats["public_file_mb"] > 90:
        raise SystemExit("公開用ファイルが 90MB を超えました（GitHub の1ファイル上限 100MB）。分割が必要です")


def load_kyoka(con):
    """建設業許可（scripts/kyoka.py の出力）を入れ、名寄せできた会社に建設業の official タグを付ける。"""
    from kyoka import TRADES

    lic = BUILD / "kyoka_license_history.parquet"
    if not lic.exists():
        con.execute("CREATE TEMP TABLE kyoka_by_corp (corp_no VARCHAR, kyoka_codes VARCHAR, kyoka_trades VARCHAR, "
                    "kyoka_tokutei BOOLEAN, kyoka_expires DATE, capital_thousand_yen BIGINT)")
        return
    match = BUILD / "kyoka_match.parquet"
    if match.exists():
        con.execute(f"INSERT INTO license_match SELECT * FROM '{match}'")
    con.execute(f"""
        INSERT INTO license
        SELECT l.license_code, m.corp_no, l.authority_code, l.license_kind, l.authority, l.license_number,
               l.is_individual, l.name, l.pref_name, l.city_name, l.address, l.trades, l.trade_count, l.has_tokutei,
               m.method, l.source, l.fetched_at, l.valid_from, l.valid_to
        FROM '{lic}' l LEFT JOIN license_match m USING (license_code)
    """)
    vals = ", ".join(f"({c}, '{a}', '{n}')" for c, a, n in TRADES)
    con.execute(f"CREATE TEMP TABLE trade_name (trade_code INTEGER, abbr VARCHAR, trade VARCHAR); "
                f"INSERT INTO trade_name VALUES {vals}")
    con.execute("""
        INSERT INTO license_trade
        SELECT license_code, valid_from, valid_to, CAST(split_part(t, ':', 1) AS INTEGER) AS trade_code, n.trade,
               CASE split_part(t, ':', 2) WHEN '2' THEN '特定' ELSE '一般' END
        FROM (SELECT license_code, valid_from, valid_to, unnest(string_split(trades, ',')) AS t
              FROM license WHERE trades <> '') x
        JOIN trade_name n ON n.trade_code = CAST(split_part(x.t, ':', 1) AS INTEGER)
    """)
    det = BUILD / "kyoka_detail_history.parquet"
    if det.exists():
        con.execute(f"""
            INSERT INTO license_detail
            SELECT license_code, permit_label, name, furigana, post_code, address, phone, corp_or_individual,
                   capital_thousand_yen, side_business, permit_dates, valid_from_permit, expires_on, permit_conditions,
                   trades, source, fetched_at, valid_from, valid_to
            FROM '{det}'
        """)
    con.execute("""
        INSERT OR IGNORE INTO segment
        SELECT corp_no, 'construction', 'official', 'mlit_kyoka', 'mlit_etsuran', max(fetched_at)
        FROM license WHERE valid_to IS NULL AND corp_no IS NOT NULL GROUP BY corp_no
    """)
    con.execute("""
        INSERT OR IGNORE INTO company_id
        SELECT corp_no, 'kyoka', license_code, 'mlit_etsuran', fetched_at
        FROM license WHERE valid_to IS NULL AND corp_no IS NOT NULL
    """)
    # 画面用: 会社ごとに許可番号・業種（略号、特定は「特」付き）・一番早い有効期限・資本金
    con.execute("""
        CREATE TEMP TABLE kyoka_by_corp AS
        SELECT l.corp_no,
               string_agg(DISTINCT l.license_code, ',') AS kyoka_codes,
               string_agg(DISTINCT n.abbr || CASE WHEN t.grade = '特定' THEN '特' ELSE '' END, ',') AS kyoka_trades,
               bool_or(l.has_tokutei) AS kyoka_tokutei,
               min(d.expires_on) AS kyoka_expires,
               max(d.capital_thousand_yen) AS capital_thousand_yen
        FROM license l
        LEFT JOIN license_trade t ON t.license_code = l.license_code AND t.valid_to IS NULL
        LEFT JOIN trade_name n USING (trade_code)
        LEFT JOIN license_detail d ON d.license_code = l.license_code AND d.valid_to IS NULL
        WHERE l.valid_to IS NULL AND l.corp_no IS NOT NULL
        GROUP BY l.corp_no
    """)


if __name__ == "__main__":
    build()
