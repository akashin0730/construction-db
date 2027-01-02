"""建設ロボット・自動施工・ドローンなどの論文の題名を Crossref（論文の登録機関の公開API）から集める。

  python scripts/papers.py fetch [--since 2015]   # 論文を取り、build/papers_raw.jsonl.gz に貯める（題名・誌名・日付・DOI・引用数だけ）
  python scripts/papers.py build                  # public/data/papers.parquet と papers_stats.json を作る

- 対象は (1) 建設の自動化の専門誌・国際会議（SERIES）の全論文のうち、テーマ physical_ai の言葉が題名にあるもの
  (2) 題名の検索（QUERIES）で当たった、ほかの雑誌の論文のうち、建設の言葉とロボットなどの言葉が両方題名にあるもの
- 著者名・要旨は持たない（ontology の「個人の情報の扱い」・著作権）。arXiv は robots.txt が API を断っているので使わない
- 鍵は DOI。消えても消さず、first_seen を残す。引用数は取り直すたびに新しくなる
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html
import json
import re
import time
import unicodedata
import urllib.parse

from common import BUILD, PUBLIC, ROOT, http_get, log, now_jst, write_source_log

API = "https://api.crossref.org/works"
RAW = BUILD / "papers_raw.jsonl.gz"
OUT = PUBLIC / "data" / "papers.parquet"
SLOG = "papers_source_log.jsonl"
SELECT = "DOI,title,container-title,issued,created,is-referenced-by-count,type"
# (id, 誌名, ISSN, 題名で絞るか)。専門誌 Construction Robotics は全部が対象
SERIES = [("autcon", "Automation in Construction", "0926-5805", True),
          ("conrob", "Construction Robotics", "2509-8780", False),
          ("isarc", "ISARC（建設の自動化とロボットの国際会議）", "2413-5844", True)]
QUERIES = ["construction robot", "construction site robotics", "autonomous excavator", "autonomous construction equipment", "construction 3D printing concrete",
           "humanoid robot construction site", "drone UAV construction site monitoring", "rebar tying robot", "drywall finishing robot",
           "teleoperation construction machinery", "quadruped robot construction inspection", "construction worker exoskeleton", "bridge inspection robot",
           "embodied AI construction"]
CON = re.compile(r"(?i:construction|building|excavat|earthmov|bulldoz|crane|concrete|rebar|drywall|brick|masonry|bridge|tunnel|scaffold|civil engineering|jobsite|job site|infrastructure|road|pavement)")
SKIP = re.compile(r"(?i:^(?:editorial|preface|erratum|corrigend|correction to|retract|author index|table of contents|front ?matter|contents)|editorial board)")


def theme_rx() -> re.Pattern:
    ts = json.loads((ROOT / "scripts" / "news_themes.json").read_text(encoding="utf-8"))["themes"]
    kw = next(t for t in ts if t["id"] == "physical_ai")["keywords"]
    return re.compile(kw + r"|(?i:\buavs?\b|\buas\b|unmanned aerial|tele-?operat|additive manufactur|automated (?:excavat|construction equipment|assembly|bricklay)|manipulator|embodied)")


def call(params: dict) -> dict:
    """1回だけ呼んで1秒あける（Crossref の公開の枠は毎秒数回まで）"""
    body = http_get(f"{API}?{urllib.parse.urlencode(params)}", timeout=90)
    time.sleep(1)
    return json.loads(body)["message"]


def ymd(p: dict | None) -> tuple[int, int | None, int | None] | None:
    d = ((p or {}).get("date-parts") or [[None]])[0]
    return (d[0], d[1] if len(d) > 1 else None, d[2] if len(d) > 2 else None) if d and d[0] else None


def row(x: dict, via: str) -> dict | None:
    """発行日は、先の号の日付（来年3月号など）なら登録日、月日が無ければ同じ年の登録日か1月1日を使う"""
    title = re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", "", (x.get("title") or [""])[0]))).strip()
    iss, cre = ymd(x.get("issued")), ymd(x.get("created"))
    if not title or not x.get("DOI") or not (iss or cre) or SKIP.search(title):
        return None
    created = dt.date(cre[0], cre[1] or 1, cre[2] or 1) if cre else None
    if iss and iss[1]:
        d = dt.date(iss[0], iss[1], iss[2] or 1)
    elif iss:
        d = created if created and created.year == iss[0] else dt.date(iss[0], 1, 1)
    else:
        d = created
    if created and d > created:
        d = created
    return {"doi": x["DOI"].lower(), "title": title, "journal": html.unescape((x.get("container-title") or [""])[0]), "date": d.isoformat(),
            "cited": x.get("is-referenced-by-count") or 0, "type": x.get("type"), "via": via}


def load() -> dict[str, dict]:
    if not RAW.exists():
        return {}
    return {r["doi"]: r for r in map(json.loads, gzip.decompress(RAW.read_bytes()).decode().splitlines())}


def cmd_fetch(since: int, max_pages: int) -> None:
    store, rx, day, new, fails = load(), theme_rx(), now_jst().date().isoformat(), 0, 0

    def put(items: list[dict], via: str, ok) -> int:
        n = 0
        for x in items:
            r = row(x, via)
            if not r or not ok(unicodedata.normalize("NFKC", r["title"])):
                continue
            old = store.get(r["doi"])
            n += old is None
            store[r["doi"]] = {**r, "via": old["via"] if old else via, "first_seen": old["first_seen"] if old else day}
        return n

    jobs = [(f"series:{i}", {"filter": f"issn:{issn},from-pub-date:{since}", "rows": 500, "cursor": "*"}, (lambda t, c=cut: not c or bool(rx.search(t)))) for i, _, issn, cut in SERIES]
    jobs += [(f"query:{q}", {"query.title": q, "filter": f"from-pub-date:{since}", "rows": 200}, lambda t: bool(CON.search(t) and rx.search(t))) for q in QUERIES]
    for name, params, ok in jobs:
        t0, n, seen = now_jst(), 0, 0
        try:
            for _ in range(max_pages if "cursor" in params else 1):
                m = call({**params, "select": SELECT})
                n += put(m["items"], name, ok)
                seen += len(m["items"])
                if "cursor" not in params or len(m["items"]) < params["rows"]:
                    break
                params["cursor"] = m["next-cursor"]
            log(f"{name}: {seen} 件を見て 新規 {n}")
            write_source_log({"source": f"papers_{name}", "url": API, "started_at": t0, "finished_at": now_jst(), "status": "ok", "rows": n, "seen": seen}, SLOG)
        except Exception as e:  # noqa: BLE001  1つの検索の失敗で全体を止めない
            fails += 1
            log(f"::warning::{name}: {e}")
            write_source_log({"source": f"papers_{name}", "url": API, "started_at": t0, "finished_at": now_jst(), "status": "error", "message": str(e)[:300]}, SLOG)
        new += n
    BUILD.mkdir(parents=True, exist_ok=True)
    RAW.write_bytes(gzip.compress("\n".join(json.dumps(r, ensure_ascii=False) for r in store.values()).encode()))
    log(f"論文 {len(store):,} 件（新規 {new}）")
    if fails == len(jobs):
        raise SystemExit("Crossref から1つも取れなかった")


def cmd_build() -> None:
    import duckdb

    rows = sorted(load().values(), key=lambda r: (r["date"], r["doi"]), reverse=True)
    if not rows:
        raise SystemExit("論文が1件も無い（前の画面用ファイルを残す）")
    con = duckdb.connect()
    con.execute("create table p(doi varchar, title varchar, journal varchar, date date, cited integer, first_seen date)")
    con.executemany("insert into p values (?,?,?,?,?,?)", [[r[k] for k in ("doi", "title", "journal", "date", "cited", "first_seen")] for r in rows])
    con.execute(f"copy (select * from p order by date desc, doi) to '{OUT}' (format parquet, compression zstd)")
    st = {"built_at": now_jst().isoformat(), "papers": len(rows), "latest": rows[0]["date"],
          "by_year": dict(con.execute("select cast(year(date) as varchar), count(*) from p group by 1 order by 1").fetchall()),
          "by_journal": dict(con.execute("select journal, count(*) from p group by 1 order by 2 desc, 1 limit 20").fetchall())}
    (PUBLIC / "data" / "papers_stats.json").write_text(json.dumps(st, ensure_ascii=False, indent=1), encoding="utf-8")
    log(json.dumps(st, ensure_ascii=False))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--since", type=int, default=2015)
    f.add_argument("--max-pages", type=int, default=30)
    sub.add_parser("build")
    a = ap.parse_args()
    cmd_fetch(a.since, a.max_pages) if a.cmd == "fetch" else cmd_build()
