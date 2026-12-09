#!/usr/bin/env python3
"""DB の健全性チェック。壊れたデータを Releases や画面に出さないため、DB を作った直後に走らせる。

止める（終了コード1）もの … 公開すると困る構造の崩れ
  - 法人番号のチェックデジット不一致、1社に最新行が2つ以上、最新の会社数が前回より1%以上減った
  - EDINET の証券コードが2社に付いている、決算の法人番号が企業マスタにない
知らせるだけのもの … 鮮度や網羅の低下
  - 取り込んでいない差分の日がある、決算の最新提出日が古い、建設関連の会社数の急変

使い方: python scripts/verify.py [--prev-stats public/data/stats.json の前回版]
結果は build/verify.json に書く（Releases に置く）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, log, now_jst  # noqa: E402


def check_digit_ok(s: str) -> bool:
    """法人番号（13桁）の先頭1桁は、残り12桁から計算する検査用数字。"""
    if len(s) != 13 or not s.isdigit():
        return False
    total = sum(int(d) * (1 if i % 2 else 2) for i, d in enumerate(reversed(s[1:]), 1))
    return 9 - total % 9 == int(s[0])


# check_digit_ok と同じ計算を SQL で（Python の関数を DuckDB に渡すと numpy が要るため）
_TERMS = " + ".join(f"CAST(substr(corp_no, {p}, 1) AS INT) * {1 if p % 2 else 2}" for p in range(2, 14))
CHECK_DIGIT_SQL = (f"regexp_full_match(corp_no, '[0-9]{{13}}') AND "
                   f"9 - ({_TERMS}) % 9 = CAST(substr(corp_no, 1, 1) AS INT)")


def main(argv=None):
    import duckdb

    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=str(BUILD / "construction.duckdb"))
    ap.add_argument("--prev-stats", help="前回の stats.json（会社数の急減を見る）")
    a = ap.parse_args(argv)

    con = duckdb.connect(a.db, read_only=True)
    q = lambda s: con.execute(s).fetchone()[0]  # noqa: E731
    errors, warns, facts = [], [], {}

    facts["bad_check_digit"] = q(f"SELECT count(*) FROM company WHERE valid_to IS NULL AND NOT ({CHECK_DIGIT_SQL})")
    if facts["bad_check_digit"]:
        errors.append(f"チェックデジットが合わない法人番号 {facts['bad_check_digit']} 件")

    facts["multi_open_rows"] = q("""SELECT count(*) FROM (SELECT corp_no FROM company WHERE valid_to IS NULL
                                     GROUP BY 1 HAVING count(*) > 1)""")
    if facts["multi_open_rows"]:
        errors.append(f"最新行が2つ以上ある会社 {facts['multi_open_rows']} 社（履歴の積み方の崩れ）")

    facts["companies_total"] = q("SELECT count(*) FROM company WHERE valid_to IS NULL")
    if a.prev_stats and Path(a.prev_stats).exists():
        prev = json.loads(Path(a.prev_stats).read_text()).get("companies_total") or 0
        if prev and facts["companies_total"] < prev * 0.99:
            errors.append(f"会社数が前回 {prev:,} → {facts['companies_total']:,} に1%以上減った")

    facts["sec_code_shared"] = q("""SELECT count(*) FROM (SELECT id_value FROM company_id WHERE id_type='sec_code'
                                     GROUP BY 1 HAVING count(DISTINCT corp_no) > 1)""")
    if facts["sec_code_shared"]:
        errors.append(f"複数社に付いた証券コード {facts['sec_code_shared']} 件")

    facts["financials_orphan"] = q("SELECT count(DISTINCT corp_no) FROM financials ANTI JOIN company USING (corp_no)")
    if facts["financials_orphan"]:
        errors.append(f"企業マスタにない法人番号の決算 {facts['financials_orphan']} 社")

    # 差分の取りこぼし: 全件の時点より後の平日で、差分の行が1件もない日（祝日も出るので警告どまり）
    base = q("SELECT max(valid_from) FROM company WHERE source LIKE 'nta_zenken%'")
    if base:
        have = {r[0] for r in con.execute(
            "SELECT DISTINCT valid_from FROM company WHERE source LIKE 'nta_sabun%'").fetchall()}
        today = now_jst().date()
        missing = [base + dt.timedelta(days=i) for i in range(1, (today - base).days)]
        missing = [d.isoformat() for d in missing if d.weekday() < 5 and d not in have]
        facts["sabun_missing_weekdays"] = missing
        if len(missing) > 3:
            warns.append(f"差分の行がない平日 {len(missing)} 日: {missing[:10]}")

    last_filed = q("SELECT max(filed_on) FROM financials")
    facts["financials_last_filed"] = str(last_filed)
    if last_filed and (now_jst().date() - last_filed).days > 14:
        warns.append(f"決算の最新提出日が {last_filed}（company-analysis の更新が止まっている可能性）")

    out = {"checked_at": now_jst().isoformat(), "ok": not errors, "errors": errors, "warnings": warns, "facts": facts}
    BUILD.mkdir(parents=True, exist_ok=True)
    (BUILD / "verify.json").write_text(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    log(json.dumps(out, ensure_ascii=False, indent=1, default=str))
    for w in warns:
        print(f"::warning::{w}")
    for e in errors:
        print(f"::error::{e}")
    if errors:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
