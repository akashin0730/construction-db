"""取れていない情報の点検（scripts/coverage.py）と、会社の取り違えの直しの答え合わせ。
  python tests/test_coverage.py
"""
import datetime as dt
import json
import re
import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))
import coverage  # noqa: E402
import news  # noqa: E402

# 一覧の書き方
plan = json.loads((ROOT / "scripts/coverage_plan.json").read_text(encoding="utf-8"))
ids = [b["id"] for b in plan["backlog"]]
assert len(ids) == len(set(ids)), "id の重なり"
for b in plan["backlog"]:
    assert b["status"] in ("todo", "wait", "limit", "done") and b["title"] and b["why"] and b["priority"] in (1, 2, 3), b
    assert b["status"] != "done" or b.get("done_on"), f"done には done_on を書く: {b['id']}"

# 見直しの日が来た limit は todo に戻り、done は出ない
got = {}
fake = {"backlog": [{"id": "a", "status": "limit", "recheck": "2027-02-01", "title": "A", "why": "x"}, {"id": "b", "status": "done", "title": "B", "why": "x"}]}
add = lambda gid, area, title, state, *_, **__: got.__setitem__(gid, state)  # noqa: E731
coverage.check_backlog(add, fake, dt.date(2027, 1, 31))
assert got == {"kind:a": "limit"}, got
coverage.check_backlog(add, fake, dt.date(2027, 2, 1))
assert got == {"kind:a": "todo"}, got

# 今のデータで点検が通り、どの抜けにも扱いが付く
doc, hist = coverage.run(news.now_jst())
assert doc["gaps"] and all(g["state"] in ("todo", "auto", "wait", "limit") for g in doc["gaps"])
assert set(hist["days"][news.now_jst().date().isoformat()]) >= {"co-news", "pref-bids", "untagged"}

# 探しにいく名前は1日の上限まで。日をまたいで全部回る
d0 = dt.date(2027, 1, 4)
days = [coverage.search_terms(d0 + dt.timedelta(days=i), limit=5) for i in range(40)]
assert all(len(x) <= 5 for x in days)
assert len({t["term"] for x in days for t in x}) == len(coverage.search_terms(d0, limit=10**6)), "回りきらない名前がある"
for t in days[0]:
    re.compile(t["regex"])

# 会社の取り違え: 「関東整備局」は関東整備株式会社ではない
if "ahocorasick" in sys.modules or not isinstance(__import__("importlib").util.find_spec("ahocorasick"), types.NoneType):
    A, _ = news.build_matcher()
    hit = lambda t: [w for _, w in news.match_companies(A, t)]  # noqa: E731
    for t in ["関東整備局／管内の工事を公告", "大和ハウスと川崎市が包括協定、まちづくりや福祉で", "道路舗装各社／ハイウェイテクノフェアで多機能舗装"]:
        assert not set(hit(t)) & {"関東整備", "まちづくり", "ハイウェイテクノ"}, (t, hit(t))
    assert "テノックス" in hit("人事異動・テノックス")
    assert "竹中土木" in hit("竹中土木に決まる/アクセス道路整備/JAEA")
print("OK")
