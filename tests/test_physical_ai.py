"""フィジカルAIのテーマの範囲と、会員名簿の読み取りの答え合わせ。
  python tests/test_physical_ai.py
"""
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
from physical_ai import merge, parse_bbox  # noqa: E402

rx = re.compile(next(t for t in json.loads((ROOT / "scripts/news_themes.json").read_text(encoding="utf-8"))["themes"] if t["id"] == "physical_ai")["keywords"])
IN = ["西松建設/現場でフィジカルAI実用化/二足歩行ヒューマノイドで建機自律運転", "熊谷組/トンネル発破で「親ダイ」装填自動化", "道路陥没対策/点検にロボ活用",
      "鴻池組、ARAV/ジブクレーンを自動運転", "Bedrock Robotics raises $270M", "COBOD debuts 3D-printed school", "Autonomous excavator digs trench"]
OUT = ["大阪府/遠隔臨場試行要領案を改定", "三機工業/図面チェックにBIM/自動で問題箇所を抽出", "人材の自主・自律を育てる", "山陰自動車道が開通",
       "NVIDIA、自律型AI基盤を提供", "Contractor wins job in autonomous region of Kurdistan", "Drone strike hits Kyiv power plant"]
bad = [t for t in IN if not rx.search(t)] + [t for t in OUT if rx.search(t)]
assert not bad, f"テーマの範囲が違う: {bad}"

w = lambda x, y, t: f'<word xMin="{x}" yMin="{y}" xMax="{x + 9}" yMax="{y + 9}">{t}</word>'  # noqa: E731
doc = "<page >" + w(454, 79, "令和8年12月1日時点") + w(52, 90, "非公表含め212者。プロジェクト会員には○を記載。") + \
      w(62, 121, "1") + w(90, 121.5, "株式会社A") + w(414, 121, "○") + w(62, 132, "2") + w(90, 132, "立命館大学") + w(140, 132, "研究室") + w(496, 132, "○") + w(62, 143, "3") + w(90, 143, "C株式会社")
asof, total, rows = parse_bbox(doc)
assert (asof, total) == ("2026-12-01", 212), (asof, total)
assert [(r["name"], r["machine_pt"], r["work_pt"]) for r in rows] == [("株式会社A", True, False), ("立命館大学 研究室", False, True), ("C株式会社", False, False)], rows

old = {"members": [{"name": "C株式会社", "first_seen": "2026-10-01", "last_seen": "2026-11-01", "corp_no": "1"}, {"name": "やめた会社", "first_seen": "2026-10-01", "last_seen": "2026-11-01"}]}
m = {x["name"]: x for x in merge(old, rows, asof)}
assert m["C株式会社"]["first_seen"] == "2026-10-01" and m["C株式会社"]["corp_no"] == "1" and m["やめた会社"]["last_seen"] == "2026-11-01"
print("OK")
