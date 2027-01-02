"""国交省の Excel の読み方（scripts/theme_stats.py）の答え合わせ。
  python tests/test_theme_stats.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import theme_stats as t  # noqa: E402

pad = lambda *a: list(a)  # noqa: E731
# 住宅着工: 元号つきの行、数字だけの行、文字で入った数字、年度計・累計（読まない）
house = [[""], [""], ["", "総計", "持家"], ["", "", ""], [""], [""], ["", "戸数", "戸数"], ["令和 7 年度", 9, 9], [" 8．1－ 8．11", 9, 9], [3.0, 9, 9],
         ["H３１年  １月", 1.0, 10.0], [2.0, 2.0, 20.0], ["3", 3.0, 30.0], ["", "", ""], ["R１年  ５月", 5.0, 50.0]]
t.xls_rows = lambda body, sheet: house
assert t.read_housing(b"", ["総計", "持家"]) == {"総計": {"2019-01": 1, "2019-02": 2, "2019-03": 3, "2019-05": 5}, "持家": {"2019-01": 10, "2019-02": 20, "2019-03": 30, "2019-05": 50}}

# 過不足率: 年平均は読まない。年は前の行から続く。表紙の調査月より先の空の行（0 が入っている）は読まない
cover = [["（令和", 2.0, "年", 2.0, "月調査）"]]
labor = [[""]] * 3 + [["職", "とび工"], ["", ""]] + [[""]] * 4 + [["30年平均", 9], ["平成30年12月", 1.0], ["31年 1月", 2.0], ["令和元年 5月", 3.0], [" 12月", -4.0], [" 1月", 0.0], ["2月", 5.0], ["3月", 0.0]]
t.xls_rows = lambda body, sheet: cover if sheet == "表紙" else labor
assert t.read_labor(b"", ["とび工"])["とび工"] == {"2018-12": 1, "2019-01": 2, "2019-05": 3, "2019-12": -4, "2020-01": 0, "2020-02": 5}

# 月が飛んだら止まる
ok = {f"{y}-{m:02d}": 1.0 for y in (2024, 2025) for m in range(1, 13)}
t.check_months({"a": ok})
try:
    t.check_months({"a": {k: v for k, v in ok.items() if k != "2024-06"}})
except ValueError:
    pass
else:
    raise AssertionError("月が飛んでいるのに通った")
assert t.diff([["2024-11", 0.2], ["2025-11", 1.2]]) == 1.0 and t.diff([["2025-11", 1.2]]) is None
print("OK")
