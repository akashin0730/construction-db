"""台本を書く前の材料出し。直近の発表・落札・決算・処分・海外の見出しを、出典URLつきで1枚にまとめる。

使い方: python radio/material.py [--asof 2026-12-24] > radio/out/material.md
業界紙の見出しは「話題になっているか」の目安だけ。台本の出典には使わない（GUIDE.md）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
sys.path.insert(0, str(ROOT / "scripts"))
from brief import BORING, CONSTRUCTION, jst_today, oku  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", type=dt.date.fromisoformat, default=jst_today())
    asof = ap.parse_args().asof
    con = duckdb.connect()
    q = lambda sql, *p: con.execute(sql, list(p)).fetchall()
    f = lambda name: f"'{DATA / name}.parquet'"
    day = lambda n: asof - dt.timedelta(days=n)

    print(f"# 台本の材料 {asof}（{'月火水木金土日'[asof.weekday()]}）\n")

    used: dict[str, str] = {}
    for p in sorted((ROOT / "radio" / "scripts").glob("*.json"))[-14:]:
        for g in json.loads(p.read_text())["segments"]:
            for u in g.get("links", []):
                used[u] = p.stem
    mark = lambda u: f" ★{used[u]}に放送済み" if u in used else ""

    print("## 各社の発表（直近3日。出典に使える）")
    names = dict(q(f"select corp_no, any_value(name) from {f('companies_construction')} group by 1"))
    for d, c, t, u, m in q(f"select occurred_on, corp_no, title, url, publisher from {f('event_construction')} where occurred_on between ? and ? order by (publisher='PR TIMES'), 1 desc", day(3), asof):
        if BORING.search(t or "") or (m == "PR TIMES" and not CONSTRUCTION.search(t or "")):
            continue
        print(f"- {d:%m/%d} {names.get(c, '')}「{t}」 {u}{mark(u)}")

    print("\n## 国の工事の落札（最近60日の契約から大きい順。出典に使える）")
    for d, w, t, a, n, y, b, u in q(f"select contract_date, winner, title, contract_amount, n_bidders, yotei, bureau_name, source_url from {f('tender_construction')} where contract_date between ? and ? and contract_amount is not null order by contract_amount desc limit 25", day(60), asof):
        rate = f"・予定価格の{a / y:.1%}" if y else ""
        print(f"- {d:%m/%d} {oku(a)} {w}「{t}」{b}・{n}者{rate} {u}{mark(u)}")
    print("\n参加した会社が多かった入札（同じ期間）")
    for d, w, t, a, n, b, u in q(f"select contract_date, winner, title, contract_amount, n_bidders, bureau_name, source_url from {f('tender_construction')} where contract_date between ? and ? and n_bidders between 12 and 60 order by n_bidders desc limit 8", day(60), asof):
        print(f"- {n}者 {d:%m/%d} {w}「{t}」{oku(a) or '金額なし'}・{b} {u}{mark(u)}")

    print("\n## 官公庁の見出し（直近3日。リンク先を読んで使う）")
    for d, m, t, u in q(f"select date, media, title, url from {f('news')} where date between ? and ? and media in ('国土交通省','厚生労働省','経済産業省') order by 1 desc limit 30", day(3), asof):
        print(f"- {d:%m/%d} {m}「{t}」 {u}{mark(u)}")

    brief = DATA / "brief.json"
    if brief.exists():
        b = json.loads(brief.read_text())
        print("\n## 決算と、伸びている話題（数字のコーナーの候補）")
        e = b.get("earnings") or {}
        if e:
            print(f"- {e['label']} {e['companies']}社のうち営業増益{e['up_count']}社・減益{e['down_count']}社")
            for x in e["up"] + e["down"]:
                print(f"  - {x['name']} 営業利益 {x['now_label']}（前年同期 {x['prev_label']}）")
        for x in b.get("rising_themes", []):
            print(f"- 話題 {x['name']} この7日{x['week']}本（普段の{x['ratio']}倍）")

    print("\n## 業界紙の見出し（話題の目安だけ。台本の出典にはしない）")
    for d, m, t in q(f"select date, media, title from {f('news')} where date between ? and ? and media in ('建設通信新聞','日刊建設工業新聞','日経クロステック') order by 1 desc limit 120", day(1), asof):
        print(f"- {d:%m/%d} {t}")


if __name__ == "__main__":
    main()
