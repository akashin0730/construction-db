"""ウォッチリスト（気になる会社・キーワード・地域）の新着を作る。

ウォッチリストの置き場: public/watchlist.json（画面の「通知にも載せる」で中身をコピーして、GitHub で貼って保存する）
  {"version": 1, "updated": "2026-12-16", "items": [
     {"type": "company", "corp_no": "1010001000006", "name": "五洋建設"},
     {"type": "keyword", "q": "フィジカルAI"},
     {"type": "region", "pref": "東京都", "city": "港区"}]}   # city は省略可

画面（public/watch.js）は同じ規則をブラウザで動かす。種類（kind）と並びはそちらと揃えること。
毎朝の通知（scripts/digest.py）からは watch_events() を import して使う。

使い方: python scripts/watch.py --since 2026-12-15 [--watchlist public/watchlist.json] [--json]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import unicodedata
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
WATCHLIST = ROOT / "public" / "watchlist.json"
JST = dt.timezone(dt.timedelta(hours=9))

KINDS = ["決算", "落札", "人事", "処分", "発表", "ニュース", "物件", "廃業"]


def norm(s: str | None) -> str:
    """検索用の正規化（画面の norm と同じ: NFKC・小文字・ひらがな→カタカナ）"""
    s = unicodedata.normalize("NFKC", s or "").lower()
    return "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in s)


def load_watchlist(path: Path | str = WATCHLIST) -> list[dict]:
    p = Path(path)
    if not p.exists():
        return []
    items = json.loads(p.read_text(encoding="utf-8")).get("items", [])
    return [x for x in items if x.get("type") in ("company", "keyword", "region")]


def label(item: dict) -> str:
    if item["type"] == "company":
        return item.get("name") or item["corp_no"]
    if item["type"] == "keyword":
        return f"「{item['q']}」"
    return (item.get("pref") or "") + (item.get("city") or "")


def _q(con, sql: str, params: list) -> list[dict]:
    cur = con.execute(sql, params)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _f(name: str, data: Path) -> str | None:
    p = data / name
    return str(p).replace("'", "''") if p.exists() else None


def _d(v) -> str:
    return v.isoformat()[:10] if isinstance(v, (dt.date, dt.datetime)) else str(v or "")[:10]


def oku(v) -> str:
    if v is None:
        return ""
    v = float(v)
    return f"{v / 1e8:,.1f}億円" if abs(v) >= 1e8 else f"{v / 1e4:,.0f}万円"


def company_events(con, corps: list[str], since: str, data: Path) -> list[dict]:
    out: list[dict] = []
    if not corps:
        return out
    ph = ",".join("?" * len(corps))
    if (f := _f("financials_construction.parquet", data)):
        # 決算: 提出日ごとに売上高・営業利益と前の期からの増減
        for kind_file, ptype in ((f, "FY"), (_f("financials_interim_construction.parquet", data), None)):
            if not kind_file:
                continue
            pt = "period_type" if ptype is None else "'FY'"
            rows = _q(con, f"""
              with x as (select corp_no, period_end, {pt} as pt, doc_id, filed_on, metric, value from '{kind_file}'
                         where corp_no in ({ph}) and metric in ('revenue','operating_income')),
              p as (select *, lag(value) over (partition by corp_no, pt, metric order by period_end) as prev from x)
              select corp_no, period_end, pt, doc_id, max(filed_on) as filed_on,
                     max(case when metric='revenue' then value end) as rev, max(case when metric='revenue' then prev end) as rev0,
                     max(case when metric='operating_income' then value end) as op, max(case when metric='operating_income' then prev end) as op0
              from p where filed_on >= ? group by all""", [*corps, since])
            for r in rows:
                name = {"FY": "通期", "P6": "中間期", "P3": "第1四半期", "P9": "第3四半期"}.get(r["pt"], "途中")
                parts = []
                for lab, v, v0 in (("売上高", r["rev"], r["rev0"]), ("営業利益", r["op"], r["op0"])):
                    if v is not None:
                        g = f"（前年比{(v / v0 - 1) * 100:+.1f}%）" if v0 and v0 > 0 else ""
                        parts.append(f"{lab} {oku(v)}{g}")
                out.append({"corp_no": r["corp_no"], "kind": "決算", "date": _d(r["filed_on"]),
                            "title": f"{_d(r['period_end'])[:7]}期 {name}の決算" + (f": {'・'.join(parts)}" if parts else ""),
                            "url": None})
    if (b := _f("bidder_construction.parquet", data)) and (t := _f("tender_construction.parquet", data)):
        for r in _q(con, f"""select b.corp_no, coalesce(t.contract_date, t.bid_date) as d, t.title, t.office, b.amount, t.source_url
                   from '{b}' b join '{t}' t using (tender_id) where b.won and b.corp_no in ({ph})
                   and coalesce(t.contract_date, t.bid_date) >= ?""", [*corps, since]):
            out.append({"corp_no": r["corp_no"], "kind": "落札", "date": _d(r["d"]),
                        "title": f"{r['title']}（{r['office'] or ''}{'・' + oku(r['amount']) if r['amount'] else ''}）", "url": r["source_url"]})
    if (f := _f("jinji_construction.parquet", data)):
        for r in _q(con, f"""select corp_no, announced_on, any_value(doc_title) as t, url, count(*) as n from '{f}'
                   where corp_no in ({ph}) and announced_on >= ? group by corp_no, announced_on, url""", [*corps, since]):
            out.append({"corp_no": r["corp_no"], "kind": "人事", "date": _d(r["announced_on"]), "title": f"{r['t']}（{r['n']}人）", "url": r["url"]})
    if (f := _f("sanction_construction.parquet", data)):
        for r in _q(con, f"select corp_no, date, kind, agency, action, cause from '{f}' where corp_no in ({ph}) and date >= ?", [*corps, since]):
            out.append({"corp_no": r["corp_no"], "kind": "処分", "date": _d(r["date"]),
                        "title": f"{r['agency'] or ''} {r['kind'] or ''}: {r['action'] or ''}", "url": None})
    for fn, kind in (("event_construction.parquet", "発表"), ("news_construction.parquet", "ニュース")):
        if (f := _f(fn, data)):
            for r in _q(con, f"select corp_no, occurred_on, title, url, publisher from '{f}' where corp_no in ({ph}) and occurred_on >= ?", [*corps, since]):
                out.append({"corp_no": r["corp_no"], "kind": kind, "date": _d(r["occurred_on"]),
                            "title": r["title"] + (f"（{r['publisher']}）" if kind == "ニュース" and r["publisher"] else ""), "url": r["url"]})
    if (f := _f("project_party_construction.parquet", data)):
        for r in _q(con, f"select corp_no, date, role, project_name, stage, source_url from '{f}' where corp_no in ({ph}) and date >= ?", [*corps, since]):
            out.append({"corp_no": r["corp_no"], "kind": "物件", "date": _d(r["date"]),
                        "title": f"{r['project_name']}（{r['role']}・{r['stage'] or ''}）", "url": r["source_url"]})
    if (f := _f("closure_construction.parquet", data)):
        for r in _q(con, f"select corp_no, date, cause, successor_name, source_url from '{f}' where corp_no in ({ph}) and date >= ?", [*corps, since]):
            out.append({"corp_no": r["corp_no"], "kind": "廃業", "date": _d(r["date"]),
                        "title": f"登記の閉鎖: {r['cause']}" + (f"（承継: {r['successor_name']}）" if r["successor_name"] else ""), "url": r["source_url"]})
    return out


def keyword_events(con, q: str, since: str, data: Path) -> list[dict]:
    """キーワード: ニュース（業界紙・官公庁・海外）、各社の発表、物件、国の入札の件名"""
    out: list[dict] = []
    n = norm(q)
    if not n:
        return out
    if (f := _f("news.parquet", data)):
        for r in _q(con, f"select date, title, media, url from '{f}' where date >= ?", [since]):
            if n in norm(r["title"]):
                out.append({"kind": "ニュース", "date": _d(r["date"]), "title": f"{r['title']}（{r['media']}）", "url": r["url"], "corp_no": None})
    if (f := _f("event_construction.parquet", data)):
        for r in _q(con, f"select corp_no, occurred_on, title, url from '{f}' where occurred_on >= ?", [since]):
            if n in norm(r["title"]):
                out.append({"kind": "発表", "date": _d(r["occurred_on"]), "title": r["title"], "url": r["url"], "corp_no": r["corp_no"]})
    if (f := _f("project_construction.parquet", data)):
        for r in _q(con, f"select date, name, stage, source_url from '{f}' where date >= ?", [since]):
            if n in norm(r["name"]):
                out.append({"kind": "物件", "date": _d(r["date"]), "title": f"{r['name']}（{r['stage'] or ''}）", "url": r["source_url"], "corp_no": None})
    if (f := _f("tender_construction.parquet", data)):
        for r in _q(con, f"select coalesce(contract_date, bid_date) as d, title, winner, winner_corp_no, source_url from '{f}' where coalesce(contract_date, bid_date) >= ?", [since]):
            if n in norm(r["title"]):
                out.append({"kind": "落札", "date": _d(r["d"]), "title": f"{r['title']}（{r['winner'] or ''}）", "url": r["source_url"], "corp_no": r["winner_corp_no"]})
    return out


def region_events(con, pref: str, city: str | None, since: str, data: Path) -> list[dict]:
    """地域: 物件・落札（国）・処分・廃業（廃業は日ごとの社数にまとめる）"""
    out: list[dict] = []
    city = city or ""
    if (f := _f("project_construction.parquet", data)):
        for r in _q(con, f"select date, name, stage, city, source_url from '{f}' where pref = ? and coalesce(city,'') like ? and date >= ?", [pref, f"%{city}%", since]):
            out.append({"kind": "物件", "date": _d(r["date"]), "title": f"{r['name']}（{r['city'] or ''}・{r['stage'] or ''}）", "url": r["source_url"], "corp_no": None})
    if (f := _f("tender_construction.parquet", data)):
        for r in _q(con, f"""select coalesce(contract_date, bid_date) as d, title, winner, winner_corp_no, contract_amount, source_url from '{f}'
                   where pref = ? and coalesce(place,'') like ? and coalesce(contract_date, bid_date) >= ?""", [pref, f"%{city}%", since]):
            out.append({"kind": "落札", "date": _d(r["d"]), "title": f"{r['title']}（{r['winner'] or ''}{'・' + oku(r['contract_amount']) if r['contract_amount'] else ''}）",
                        "url": r["source_url"], "corp_no": r["winner_corp_no"]})
    if (f := _f("sanction_construction.parquet", data)):
        for r in _q(con, f"select date, name, corp_no, agency, action from '{f}' where address like ? and date >= ?", [f"{pref}%{city}%", since]):
            out.append({"kind": "処分", "date": _d(r["date"]), "title": f"{r['name']}: {r['action'] or ''}（{r['agency'] or ''}）", "url": None, "corp_no": r["corp_no"]})
    if (f := _f("closure_construction.parquet", data)):
        for r in _q(con, f"select date, count(*) as n from '{f}' where pref_name = ? and coalesce(city_name,'') like ? and date >= ? group by date", [pref, f"%{city}%", since]):
            out.append({"kind": "廃業", "date": _d(r["date"]), "title": f"{pref}{city}で廃業・解散など {r['n']}社（登記の閉鎖）", "url": None, "corp_no": None})
    return out


def watch_events(since: dt.date | str, watchlist_path: Path | str = WATCHLIST, data_dir: Path | str = DATA,
                 items: list[dict] | None = None) -> list[dict]:
    """ウォッチ対象ごとの新着。since 以降（その日を含む）の日付のもの。新しい順。
    各要素: {watch, type, kind, date, title, url, corp_no}"""
    since = _d(since)
    data = Path(data_dir)
    items = load_watchlist(watchlist_path) if items is None else items
    con = duckdb.connect()
    out: list[dict] = []
    corps = {x["corp_no"]: x for x in items if x["type"] == "company" and x.get("corp_no")}
    for e in company_events(con, list(corps), since, data):
        out.append({"watch": label(corps[e["corp_no"]]), "type": "company", **e})
    for x in items:
        if x["type"] == "keyword" and x.get("q"):
            out += [{"watch": label(x), "type": "keyword", **e} for e in keyword_events(con, x["q"], since, data)]
        elif x["type"] == "region" and x.get("pref"):
            out += [{"watch": label(x), "type": "region", **e} for e in region_events(con, x["pref"], x.get("city"), since, data)]
    out.sort(key=lambda e: (e["date"], KINDS.index(e["kind"]) * -1), reverse=True)
    return out


def markdown(events: list[dict], limit_per_watch: int = 8, items: list[dict] | None = None) -> str:
    """通知用の短い Markdown（ウォッチ対象ごと・登録順に、新しい順で最大 limit_per_watch 件）"""
    by: dict[str, list[dict]] = {label(x): [] for x in (items or [])}
    for e in events:
        by.setdefault(e["watch"], []).append(e)
    lines = []
    for w, es in by.items():
        if not es:
            continue
        lines.append(f"**{w}** {len(es)}件")
        for e in es[:limit_per_watch]:
            t = re.sub(r"\s+", " ", e["title"]).strip()
            lines.append(f"- {e['date'][5:].replace('-', '/')} [{e['kind']}] " + (f"[{t}]({e['url']})" if e.get("url") else t))
        if len(es) > limit_per_watch:
            lines.append(f"- ほか{len(es) - limit_per_watch}件")
    return "\n".join(lines)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--since", default=(dt.datetime.now(JST).date() - dt.timedelta(days=1)).isoformat())
    ap.add_argument("--watchlist", default=str(WATCHLIST))
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args()
    items = load_watchlist(a.watchlist)
    ev = watch_events(a.since, items=items)
    print(json.dumps(ev, ensure_ascii=False, indent=1) if a.json else (markdown(ev, items=items) or "新着なし"))


if __name__ == "__main__":
    main()
