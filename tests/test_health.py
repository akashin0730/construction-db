"""収集の見張り（scripts/health.py）の答え合わせ。壊れたときに本当に気づけるかを、わざと壊したデータで確かめる。
  python tests/test_health.py
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import health  # noqa: E402

T = dt.datetime(2026, 12, 17, 7, 30, tzinfo=health.JST)


def make(tmp: Path, news_days_ago: int = 0, gcr_days_ago: int = 0):
    con = duckdb.connect()
    con.execute(f"""copy (select (date '2026-12-17' - interval (i % 30) day - interval {news_days_ago} day)::date as date,
                          case when i % 2 = 0 then '建設通信新聞' else 'Global Construction Review' end as media
                   from range(3000) t(i)) to '{tmp / "news.parquet"}' (format parquet)""")
    if gcr_days_ago:
        con.execute(f"""copy (select * from read_parquet('{tmp / "news.parquet"}') where media = '建設通信新聞'
                       union all select (date '2026-12-17' - interval {gcr_days_ago} day)::date, 'Global Construction Review')
                       to '{tmp / "news2.parquet"}' (format parquet)""")
        (tmp / "news2.parquet").replace(tmp / "news.parquet")
    (tmp / "stats.json").write_text(json.dumps({"companies_total": 100, "built_at": "2026-12-16T19:00:00+09:00"}))


CFG = {"sources": [
    {"id": "master", "name": "企業マスタ", "group": "会社", "workflow": "update-master.yml",
     "count": {"json": "stats.json", "key": "companies_total"}, "fresh": {"json": "stats.json", "key": "built_at", "max_age_days": 4}},
    {"id": "news", "name": "ニュース", "group": "ニュース", "workflow": "update-news.yml",
     "count": {"parquet": "news.parquet"},
     "fresh": {"parquet": "news.parquet", "col": "date", "max_age_days": 3, "by": "media", "default_age": 7},
     "rate": {"parquet": "news.parquet", "col": "date", "by": "media", "min_weekly": 20},
     "log": {"file": "press_source_log.jsonl", "prefix": "press:"}},
]}


def run(tmp: Path, hist=None, wf=None, logs=()):
    (tmp / "press_source_log.jsonl").write_text("".join(json.dumps(x, ensure_ascii=False) + "\n" for x in logs))
    return health.run_checks(CFG, health.Data(tmp), tmp, wf or {}, hist or {"days": {}}, T)


def ids(res, level="alert"):
    return sorted(a["id"] for a in res["alerts"] if a["level"] == level)


def main():
    ok = 0
    with tempfile.TemporaryDirectory() as d:
        tmp = Path(d)
        make(tmp)
        # 取得先の予定された休止は注意まで。10日を超えたら異常
        for last, lv in (("2026-12-14", "warn"), ("2026-12-01", "alert")):
            r = run(tmp, logs=[{"source": "press:a", "finished_at": f"{last} 09:00:00+09:00", "status": "ok"}]
                    + [{"source": "press:a", "finished_at": f"2026-12-{x} 09:00:00+09:00", "status": "paused", "message": "メンテナンス中"} for x in (15, 16)])
            assert ids(r, lv) == ["news:press:a"] and r["status"] == lv, r["alerts"]; ok += 1
        r = run(tmp)
        assert r["status"] == "ok", r["alerts"]; ok += 1

        # 件数の急減（前の日は 200 社あった）
        r = run(tmp, hist={"days": {"2026-12-16": {"counts": {"master": 200}}}})
        assert "master" in ids(r), r["alerts"]; ok += 1

        # ワークフローの失敗
        wf = {"update-news.yml": {"file": "update-news.yml", "name": "ニュースの更新", "period_days": 1.0,
                                  "problems": [("alert", "最後の実行が失敗（2回続けて）")]}}
        r = run(tmp, wf=wf)
        assert "news" in ids(r) and "止まっている収集元" in r["summary"], r; ok += 1

        # 収集元のサイトが2回続けてエラー → 異常、1回 → 注意、止めた収集元 → 見るだけ
        logs = [{"source": "press:site:a", "started_at": "2026-12-15 06:30:00+09:00", "status": "error", "rows_in": 0},
                {"source": "press:site:a", "started_at": "2026-12-16 06:30:00+09:00", "status": "error", "rows_in": 0},
                {"source": "press:site:b", "started_at": "2026-12-15 06:30:00+09:00", "status": "ok", "rows_in": 10},
                {"source": "press:site:b", "started_at": "2026-12-16 06:30:00+09:00", "status": "error", "rows_in": 0},
                {"source": "press:site:c", "started_at": "2026-12-01 06:30:00+09:00", "status": "error", "rows_in": 0},
                {"source": "press:site:d", "started_at": "2026-12-15 06:30:00+09:00", "status": "ok", "rows_in": 12},
                {"source": "press:site:d", "started_at": "2026-12-16 06:30:00+09:00", "status": "ok", "rows_in": 0}]
        r = run(tmp, logs=logs)
        assert ids(r) == ["news:press:site:a"], r["alerts"]; ok += 1
        assert ids(r, "warn") == ["news:press:site:b", "news:press:site:d"], r["alerts"]; ok += 1

        # 全体の新着が10日止まった → 異常（最新日付）
        make(tmp, news_days_ago=10)
        r = run(tmp)
        assert "news" in ids(r), r["alerts"]; ok += 1

        # 1媒体だけ止まった → その媒体だけ注意
        make(tmp, gcr_days_ago=12)
        r = run(tmp)
        assert ids(r) == [] and "news:Global Construction Review" in ids(r, "warn"), r["alerts"]; ok += 1

    assert health.cron_period_days(["40 22 * * 0-4", "10 19 3 * *"]) == 3.0
    assert health.cron_period_days(["0 18 5 * *"]) == 31.0
    assert health.cron_period_days(["0 22 * * *", "0 4 * * *"]) == 1.0
    ok += 1
    print(f"ok {ok}")


if __name__ == "__main__":
    main()
