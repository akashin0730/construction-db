"""決算期を変えた会社の期末のずれ直し（scripts/common.py の fix_shifted_fy）の答え合わせ。
  python tests/test_fix_shifted_fy.py
"""
from __future__ import annotations

import sys
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from common import fix_shifted_fy  # noqa: E402


def main():
    con = duckdb.connect()
    con.execute("""CREATE TABLE a(corp_no VARCHAR, period_end DATE, metric VARCHAR, value DOUBLE, unit VARCHAR,
                   doc_id VARCHAR, filed_on DATE)""")
    con.execute("""INSERT INTO a VALUES
      -- 3月決算の年の数字（短信。決算のすぐ後に出た）
      ('1', '2017-03-31', 'revenue', 100, 'JPY', 'TSE1', '2017-05-12'),
      ('1', '2017-03-31', 'net_income', 10, 'JPY', 'TSE1', '2017-05-12'),
      -- 12月決算に変えた後の有報の過去5年から来て、期末が 2016-12-31 にずれた行
      ('1', '2016-12-31', 'revenue', 100, 'JPY', 'S1', '2022-03-29'),
      ('1', '2016-12-31', 'net_income', 10, 'JPY', 'S1', '2022-03-29'),
      ('1', '2016-12-31', 'employees', 5, 'JPY', 'S1', '2022-03-29'),
      -- ずれていない会社（毎年同じ値でも動かさない）
      ('2', '2023-03-31', 'revenue', 50, 'JPY', 'S2', '2023-06-28'),
      ('2', '2023-03-31', 'net_income', 5, 'JPY', 'S2', '2023-06-28'),
      ('2', '2024-03-31', 'revenue', 50, 'JPY', 'S3', '2024-06-27'),
      ('2', '2024-03-31', 'net_income', 5, 'JPY', 'S3', '2024-06-27')""")
    assert fix_shifted_fy(con, "a") == 1
    got = con.execute("SELECT corp_no, period_end::VARCHAR, metric, doc_id FROM a ORDER BY ALL").fetchall()
    assert ("1", "2017-03-31", "employees", "S1") in got, got          # 短信に無い指標は正しい期末へ移る
    assert not [r for r in got if r[1] == "2016-12-31"], got            # ずれた期末は消える
    assert len([r for r in got if r[0] == "1"]) == 3, got               # 重なる指標は短信の行だけ残る
    assert len([r for r in got if r[0] == "2"]) == 4, got               # 関係ない会社はそのまま
    print("ok")


if __name__ == "__main__":
    main()
