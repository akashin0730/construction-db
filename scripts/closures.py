"""建設関連の会社の「廃業・解散・合併による消滅」と、建設業許可がなくなった業者を一覧にする。

  python scripts/closures.py [--master build/release/company.parquet] [--license-history build/kyoka_license_history.parquet]
                             [--license-match build/release/license_match.parquet]
      → public/data/closure_construction.parquet（1行=1社の閉鎖、または1件の許可の消滅）と closure_stats.json

元データ
  1) 国税庁 法人番号（登記記録の閉鎖）。2015年10月以降。閉鎖事由:
       01 清算の結了等（解散→清算の終わり。破産手続の終結もここに入る）
       11 合併による解散等（合併先＝承継先法人番号）
       21 登記官による閉鎖（休眠会社のみなし解散のあと、職権で閉じたもの）
       31 その他の清算の結了等
     建設関連かどうかは「建設業許可と名寄せできた会社」（A）か、「社名の語から推定」（C、約1割は他業種）で決める。
  2) 国交省 建設業者・宅建業者等企業情報検索システム（scripts/kyoka.py の許可の履歴）。
     一覧から消えた許可＝廃業届・失効・取消（理由は一覧からはわからない）。同じ会社に別の許可が残っていれば許可換えなので除く。
     個人事業主（一人親方を含む）の許可は氏名なので行には載せず、件数だけ数える。

倒産（破産・民事再生の申立て）を1社ずつ載せる公開の無料の出典は今は無い。清算結了には破産の終わりも含まれるが区別できない。
倒産件数の動向は、業界紙が報じた民間調査会社の集計の見出しを画面で出す（ニュースから）。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from build_db import EXCLUDE_PATTERNS, STRONG_KEYWORDS, WEAK_EXCLUDE, WEAK_KEYWORDS  # noqa: E402
from common import BUILD, PUBLIC, log, now_jst  # noqa: E402
from kyoka import TRADES  # noqa: E402

DATA = PUBLIC / "data"
OUT = DATA / "closure_construction.parquet"
STATS = DATA / "closure_stats.json"
CAUSE = {"01": "清算結了", "11": "合併で消滅", "21": "休眠会社の整理（登記官による閉鎖）", "31": "清算結了（その他）"}
# 社名の語で拾うと入ってしまう他業種（「自動車解体」など）
EXTRA_EXCLUDE = ["自動車", "解体業", "ハウスクリーニング", "設備投資", "医療設備"]
HOUJIN_URL = "https://www.houjin-bangou.nta.go.jp/henkorireki-johoto.html?selHouzinNo="


def first(*paths: Path | None) -> Path | None:
    return next((p for p in paths if p and p.exists()), None)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--master", type=Path)
    ap.add_argument("--license-history", type=Path)
    ap.add_argument("--license-match", type=Path)
    a = ap.parse_args()
    master = first(a.master, BUILD / "release" / "company.parquet", BUILD / "company.parquet")
    lic_h = first(a.license_history, BUILD / "kyoka_license_history.parquet")
    lic_m = first(a.license_match, BUILD / "release" / "license_match.parquet", BUILD / "license_match.parquet")
    if not master:
        sys.exit("企業マスタ（company.parquet）がありません")
    import duckdb

    con = duckdb.connect()
    like = lambda words: " OR ".join(f"name LIKE '%{k}%'" for k in words)  # noqa: E731
    kw = (f"(({like(STRONG_KEYWORDS)}) OR (({like(WEAK_KEYWORDS)}) AND NOT ({like(WEAK_EXCLUDE)})))"
          f" AND NOT ({like(EXCLUDE_PATTERNS + EXTRA_EXCLUDE)})")
    con.execute(f"CREATE TABLE m AS SELECT * FROM '{master}' WHERE valid_to IS NULL")
    con.execute(f"CREATE TABLE lm AS SELECT DISTINCT corp_no, license_code FROM '{lic_m}' WHERE corp_no IS NOT NULL" if lic_m else
                "CREATE TABLE lm (corp_no VARCHAR, license_code VARCHAR)")
    if lic_h:
        con.execute(f"CREATE TABLE lh AS SELECT * FROM '{lic_h}'")
    else:
        con.execute("CREATE TABLE lh (license_code VARCHAR, authority VARCHAR, license_number BIGINT, is_individual BOOLEAN, name VARCHAR,"
                    " name_key VARCHAR, pref_name VARCHAR, city_name VARCHAR, trades VARCHAR, has_tokutei BOOLEAN, valid_from DATE, valid_to DATE)")
    # 許可ごとの最後の姿（業種・行政庁）。会社ごとにまとめる
    con.execute("""CREATE TABLE lic AS
        SELECT license_code, arg_max(authority, valid_from) authority, arg_max(license_number, valid_from) license_number,
               arg_max(trades, valid_from) trades, bool_or(is_individual) is_individual, arg_max(name, valid_from) name,
               arg_max(name_key, valid_from) name_key, arg_max(pref_name, valid_from) pref_name, arg_max(city_name, valid_from) city_name,
               min(valid_from) first_seen, max(coalesce(valid_to, DATE '9999-12-31')) last_to
        FROM lh GROUP BY 1""")
    # 業種の番号（"02:1,08:2"）を会社一覧と同じ略称（"建,電特"）にする
    con.execute("CREATE TABLE trade_abbr (code VARCHAR, abbr VARCHAR)")
    con.executemany("INSERT INTO trade_abbr VALUES (?, ?)", [(f"{c:02d}", ab) for c, ab, _ in TRADES])
    con.execute("""CREATE OR REPLACE TABLE lic AS
        SELECT l.* REPLACE ((SELECT string_agg(t.abbr || CASE WHEN split_part(x, ':', 2) = '2' THEN '特' ELSE '' END, ',')
                             FROM unnest(string_split(l.trades, ',')) AS u(x) JOIN trade_abbr t ON t.code = split_part(x, ':', 1)) AS trades)
        FROM lic l""")
    con.execute("""CREATE TABLE lic_corp AS
        SELECT lm.corp_no, string_agg(DISTINCT l.authority, '・') authority, string_agg(DISTINCT l.trades, ',') trades
        FROM lm JOIN lic l USING (license_code) GROUP BY 1""")

    # 1) 法人番号の閉鎖
    con.execute(f"""CREATE TABLE c1 AS
        SELECT m.corp_no, m.name, m.pref_name, m.city_name, m.close_date AS date, 'houjin' AS source_kind, m.close_cause AS cause_code,
               m.successor_corp_no, s.name AS successor_name,
               CASE WHEN k.corp_no IS NOT NULL THEN 'A' ELSE 'C' END AS confidence,
               CASE WHEN k.corp_no IS NOT NULL THEN '建設業許可あり' ELSE '社名から推定' END AS basis,
               k.authority AS license_authority, k.trades AS license_trades, m.assignment_date
        FROM m LEFT JOIN lic_corp k USING (corp_no)
        LEFT JOIN m s ON s.corp_no = m.successor_corp_no
        WHERE m.close_date IS NOT NULL AND (k.corp_no IS NOT NULL OR ({kw.replace('name LIKE', 'm.name LIKE')}))""")

    # 2) 一覧から消えた許可。同じ会社（名寄せ先）か、同じ名前・都道府県にまだ許可が残っていれば許可換え・番号替えとして除く
    con.execute("""CREATE TABLE gone AS
        SELECT l.*, lm.corp_no FROM lic l LEFT JOIN lm USING (license_code)
        WHERE l.last_to < DATE '9999-12-31'
          AND NOT EXISTS (SELECT 1 FROM lic x LEFT JOIN lm y USING (license_code)
                          WHERE x.last_to = DATE '9999-12-31'
                            AND ((lm.corp_no IS NOT NULL AND y.corp_no = lm.corp_no)
                                 OR (x.name_key = l.name_key AND x.pref_name = l.pref_name)))""")
    con.execute("""CREATE TABLE c2 AS
        SELECT g.corp_no, g.name, g.pref_name, g.city_name, g.last_to AS date, 'license' AS source_kind, 'L' AS cause_code,
               NULL::VARCHAR AS successor_corp_no, NULL::VARCHAR AS successor_name,
               CASE WHEN g.corp_no IS NOT NULL THEN 'A' ELSE 'B' END AS confidence, '建設業許可あり' AS basis,
               g.authority AS license_authority, g.trades AS license_trades, NULL::DATE AS assignment_date
        FROM gone g WHERE NOT g.is_individual
          -- 法人番号の閉鎖で同じ会社が載っていれば、そちらの1行にまとめる
          AND (g.corp_no IS NULL OR g.corp_no NOT IN (SELECT corp_no FROM c1))""")
    indiv = con.execute("SELECT count(*), min(last_to), max(last_to) FROM gone WHERE is_individual").fetchone()
    lic_since = con.execute("SELECT min(first_seen) FROM lic").fetchone()[0]

    cause_case = " ".join(f"WHEN '{k}' THEN '{v}'" for k, v in CAUSE.items())
    DATA.mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (
        SELECT corp_no, name, pref_name, city_name, date, source_kind, cause_code,
               CASE cause_code {cause_case} WHEN 'L' THEN '建設業許可がなくなった（廃業届・失効など）' END AS cause,
               successor_corp_no, successor_name, confidence, basis, license_authority, license_trades, assignment_date,
               CASE WHEN source_kind = 'houjin' THEN '{HOUJIN_URL}' || corp_no
                    ELSE 'https://etsuran2.mlit.go.jp/TAKKEN/kensetuKensaku.do' END AS source_url
        FROM (SELECT * FROM c1 UNION ALL BY NAME SELECT * FROM c2)
        ORDER BY date DESC, corp_no) TO '{OUT}' (FORMAT parquet, COMPRESSION zstd)""")

    q = lambda s: con.execute(s.replace("{f}", f"'{OUT}'")).fetchall()  # noqa: E731
    last = q("SELECT max(date) FROM {f} WHERE source_kind = 'houjin'")[0][0]
    stats = {
        "built_at": now_jst().isoformat(timespec="seconds"),
        "rows": q("SELECT count(*) FROM {f}")[0][0],
        "latest_date": str(last) if last else None,
        "by_cause": dict(q("SELECT cause, count(*) FROM {f} GROUP BY 1 ORDER BY 2 DESC")),
        "by_basis": dict(q("SELECT basis, count(*) FROM {f} GROUP BY 1 ORDER BY 2 DESC")),
        "by_year": {str(y): {"清算結了": a, "合併": b, "休眠会社の整理": c, "許可の消滅": d} for y, a, b, c, d in q(
            """SELECT year(date), count(*) FILTER (WHERE cause_code IN ('01','31')), count(*) FILTER (WHERE cause_code = '11'),
                      count(*) FILTER (WHERE cause_code = '21'), count(*) FILTER (WHERE cause_code = 'L')
               FROM {f} GROUP BY 1 ORDER BY 1""")},
        "license_tracking_since": str(lic_since) if lic_since else None,
        "individual_licenses_gone": {"count": indiv[0], "from": str(indiv[1]) if indiv[1] else None, "to": str(indiv[2]) if indiv[2] else None},
        "sources": ["国税庁 法人番号公表サイト（登記記録の閉鎖・閉鎖事由・承継先）", "国土交通省 建設業者・宅建業者等企業情報検索システム（許可の一覧から消えたもの）"],
        "note": "建設関連の判定は、建設業許可と名寄せできた会社（確からしさA）と社名の語からの推定（C、約1割は他業種）。清算結了には破産手続の終結も含まれ区別できない。",
    }
    STATS.write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    log(f"{OUT.name}: {stats['rows']:,} 行 {stats['by_cause']}")


if __name__ == "__main__":
    main()
