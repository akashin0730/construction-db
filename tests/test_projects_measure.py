"""標識設置届の高さ・延べ面積・階数の読み取り（scripts/projects.py の measure）の答え合わせ。例は実際の届出の書き方。
  python tests/test_projects_measure.py
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from projects import measure  # noqa: E402

CASES = [
    ("height", "85.87 ", 85.87), ("height", "64.326\n", 64.326), ("height", "11.700ｍ", 11.7), ("height", "未定", None), ("height", "", None),
    ("height", "①65②37.95", 65), ("height", "①14.15②13.9", 14.15), ("height", "B棟：24.161、C棟：21.361", 24.161),
    ("height", "計画建物36.10タワーパーキング23.28", 36.1), ("height", "ﾃﾞｰﾀｾﾝﾀｰ:59.98ﾎﾃﾙ:59.80", 59.98), ("height", "1号棟：24.1、2号棟：30", 30),
    ("height", "165237.95", None),
    ("area", "53,780.28 ", 53780.28), ("area", "1,180.74㎡", 1180.74), ("area", "①16、120.54②638.12", 16758.66),
    ("area", "①17632.94、②482.17", 18115.11), ("area", "①8208.00②5118.91", 13326.91), ("area", "B棟：4,767.41、C棟：1,472.87", 6240.28),
    ("area", "17,800,00", 17800), ("area", "366,000.00 ", 366000), ("area", "1,780,000", None), ("area", "1,23,456", None),
    ("floors", "10階", 10), ("floors", "14", 14), ("floors", "B1・21", 21), ("floors", "B2・8", 8),
]
bad = [(k, s, want, measure(s, k)) for k, s, want in CASES if measure(s, k) != want]
for b in bad:
    print("NG", b)
print(f"{len(CASES) - len(bad)}/{len(CASES)} OK")
sys.exit(bool(bad))
