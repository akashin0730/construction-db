"""取れていない情報の点検。DB の中身を毎日見て「あるはずなのに無いもの」を数え、public/data/coverage.json に書く。

収集が止まった・壊れたことは scripts/health.py が見る。ここは、収集は動いているのに中身に抜けがあるところを見る:
  1. 会社: 主要企業（ontology/companies.yaml）ごとに、見出し・自社の発表・決算・受注高があるか
  2. 話題: フィジカルAIの担い手と、テーマの深掘りの語（ontology/deep.yaml）で、見出しがほとんど無いもの
  3. 地域: 都道府県ごとに、自治体の入札結果・物件・経審の点数があるか
  4. 整理: テーマの付かない見出し、会社の取り違えが疑わしい紐付け、見出しに多いのに業界区分に無い会社
  5. 情報の種類: まだDBに無い種類の一覧（scripts/coverage_plan.json の backlog）

抜けの扱い（state）:
  auto  = 毎朝の収集が自分で埋めにいく（scripts/news.py gaps が、持っている媒体をその名前で検索する）
  todo  = 収集や辞書を足せば埋まる（毎朝の自動対応が上から順に取り組む）
  wait  = 本人の返事・申請待ち
  limit = 公開の無料の出典が無い・相手のサイトや規約で取れない

使い方:
  python scripts/coverage.py            # 点検して coverage.json と coverage_history.json を書く
  python scripts/coverage.py terms      # 今日、見出しを探しにいく名前を出すだけ
"""
from __future__ import annotations

import argparse
import datetime as dt
import functools
import json
import re
import unicodedata
from pathlib import Path

import duckdb

from common import PUBLIC, ROOT, now_jst

DATA = PUBLIC / "data"
OUT, HIST = DATA / "coverage.json", DATA / "coverage_history.json"
PLAN = ROOT / "scripts" / "coverage_plan.json"
HISTORY_DAYS = 365
FEW = 3             # 見出しがこの件数より少なければ「ほとんど無い」
STALE_DAYS = 400    # 入札結果がこの日数より古ければ「止まっている」
STAT_MONTHS = 4     # 毎月の統計の最新月がこれより前なら「古いまま」
TERMS_PER_DAY = 12  # 1日に探しにいく名前の数（媒体に負担をかけないため）
PREFS = ("北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 "
         "山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 "
         "徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県").split()


def nfkc(s: str | None) -> str:
    return unicodedata.normalize("NFKC", s or "")


def jload(p: Path):
    return json.loads(p.read_text(encoding="utf-8"))


def rows(sql: str, *args) -> list[tuple]:
    return duckdb.connect().execute(sql, list(args)).fetchall()


def pq(name: str) -> str:
    return f"read_parquet('{DATA / name}')"


def majors() -> dict[str, dict]:
    """主要企業（業界区分に入っている会社）: 法人番号 → {name, names}"""
    out: dict[str, dict] = {}
    for g in jload(DATA / "groups.json")["groups"]:
        for m in g["members"]:
            c = out.setdefault(m["corp_no"], {"name": m["short"], "names": set()})
            c["names"] |= {nfkc(x) for x in [m["short"], *m.get("aliases", [])]}
    return out


def have(name: str, where: str = "true") -> set[str]:
    return {r[0] for r in rows(f"select distinct corp_no from {pq(name)} where {where}")}


def titles() -> list[tuple[str, str]]:
    return [(nfkc(t), lang) for t, lang in rows(f"select title, lang from {pq('news.parquet')}")]


# ---------------------------------------------------------------- 点検

def check_companies(add) -> None:
    M = majors()
    listed = {r[0] for r in rows(f"select corp_no from {pq('companies_construction.parquet')} where sec_code is not null")}
    label = lambda cs: [M[c]["name"] for c in cs]  # noqa: E731

    miss = [c for c in M if c not in have("news_construction.parquet")]
    add("co-news", "会社", "見出しが1件も無い主要企業", "auto", label(miss), len(M), "毎朝、持っている媒体を会社名で検索する。見つからない会社は、自社サイトの発表を集めて補う")

    press = jload(ROOT / "scripts" / "press_sources.json")["sources"]
    off = {str(s.get("corp_no")): s.get("note") or "" for s in press if s.get("enabled") is False}
    miss = [c for c in M if c not in have("event_construction.parquet", "publisher = '自社サイト'")]
    todo = [c for c in miss if c not in off or re.search("要調査|確認中|要調整", off[c])]
    add("co-press", "会社", "自社サイトの発表を集めていない主要企業", "todo", label(todo), len(M), "各社のお知らせの一覧ページを収集先に足す", where="scripts/press_sources.json")
    add("co-press-refused", "会社", "サイト側が自動の取得を断っている主要企業", "limit", label([c for c in miss if c not in todo]), len(M),
        "断られているので取りにいかない。PR TIMES と業界紙の見出しで補う")

    L = [c for c in M if c in listed]
    for gid, f, name in (("co-fin", "financials_construction.parquet", "決算"), ("co-quarter", "financials_interim_construction.parquet", "四半期決算"),
                         ("co-orders", "orders_construction.parquet", "受注高")):
        got = have(f)
        add(gid, "会社", f"{name}が無い上場企業", "todo", label([c for c in L if c not in got]), len(L), "有報・短信の読み取りを確かめる")


def check_topics(add, T) -> None:
    ja = "\n".join(t for t, lang in T if lang == "ja")
    both = "\n".join(t for t, _ in T)
    players = jload(ROOT / "scripts" / "physical_ai.json")["players"]
    few = [p["name"] for p in players if len(re.findall(p["regex"], both)) < FEW]
    add("pai-players", "話題", f"見出しが{FEW}件未満のフィジカルAIの担い手", "auto", few, len(players), "持っている媒体を名前で検索して探しにいく")
    words = deep_words()
    few = [w for w in words if len(re.findall(re.escape(nfkc(w)), ja if re.search(r"[^\x00-\x7f]", w) else both, re.I)) < FEW]
    add("deep-words", "話題", f"見出しが{FEW}件未満の深掘りの語", "auto", few, len(words), "曜日ごとの深掘りと、毎朝の検索で探しにいく")


def deep_words() -> list[str]:
    return list(dict.fromkeys(w for p in jload(DATA / "ontology.json")["deep"]["plan"] for w in p.get("search") or []))


def check_regions(add, today: dt.date) -> None:
    last = dict(rows(f"select pref, max(coalesce(bid_date, contract_date)) from {pq('tender_local.parquet')} group by 1"))
    add("pref-bids", "地域", "自治体の入札結果が無い都道府県", "todo", [p for p in PREFS if p not in last], 47,
        "機械で読める形で公開し、再利用を認めている自治体を探して足す", where="scripts/bid_sources_local.json")
    old = [f"{p}（{d:%Y/%m}まで）" for p, d in last.items() if d and (today - d).days > STALE_DAYS]
    add("pref-bids-old", "地域", "自治体の入札結果が1年以上前で止まっている都道府県", "todo", old, len(last), "新しい年度のファイルが出ていないか探す")
    n = dict(rows(f"select pref, count(*) from {pq('project_construction.parquet')} group by 1"))
    add("pref-projects", "地域", f"建設物件が{FEW}件未満の都道府県", "todo", [p for p in PREFS if n.get(p, 0) < FEW], 47,
        "建築計画の届出を公開している市を探して足す", where="scripts/project_sources.json")
    lic = rows(f"""select c.pref_name, count(distinct c.corp_no), count(distinct k.corp_no) from {pq('companies_construction.parquet')} c
                   left join {pq('keishin_construction.parquet')} k using (corp_no) where c.official group by 1""")
    low = sorted((b / a, p) for p, a, b in lic if p in PREFS and b / a < 0.03)
    add("pref-keishin", "地域", "経審の点数がある会社が許可業者の3%に満たない都道府県", "limit", [p for _, p in low], 47,
        "国の名簿に載る会社だけなので地場の会社が抜ける。東北・中国の整備局は外からつながらず、県の名簿は利用条件の確認が要る")


def check_stats(add, today: dt.date) -> None:
    S = {k: v for k, v in jload(DATA / "theme_stats.json")["series"].items() if v.get("latest")}
    age = lambda m: (today.year - int(m[:4])) * 12 + today.month - int(m[5:7])  # noqa: E731
    old = [f"{v['name']}（{v['latest']}まで）" for v in S.values() if age(v["latest"]) > STAT_MONTHS]
    add("stats-old", "情報の種類", "最新月が古いままの毎月の統計", "todo", old, len(S), "もっと早く出る公表元に切り替える", where="scripts/theme_stats.py")


def check_tidy(add, today: dt.date, ok_names: set[str]) -> dict:
    n, no = rows(f"select count(*), count(*) filter (where coalesce(themes, '') = '') from {pq('news.parquet')} where lang = 'ja'")[0]
    ex = [r[0] for r in rows(f"select title from {pq('news.parquet')} where lang = 'ja' and coalesce(themes, '') = '' order by date desc, url limit 8")]
    add("untagged", "整理", "テーマの付いていない日本語の見出し", "todo", ex, n, "テーマを判定する語を見直す", count=no, where="ontology/themes.yaml の news_regex")

    known = set(majors())
    strip = re.compile(r"(?:株式|有限|合同|合資|合名)会社|(?:一般|公益)(?:社団|財団)法人|\s")
    hot = [(strip.sub("", nfkc(name)), k) for c, name, k in rows(f"""select corp_no, any_value(c.name), count(*) k from {pq('news_construction.parquet')} n
              join {pq('companies_construction.parquet')} c using (corp_no) where n.occurred_on > ? group by 1 having k >= 8 order by k desc""",
                                                                today - dt.timedelta(days=365)) if c not in known]
    add("names", "整理", "見出しに多いのに業界区分に無い名前（会社の取り違えが無いか確かめる）", "todo", [f"{x}（{k}件）" for x, k in hot if x not in ok_names], len(hot),
        "一般の言葉を会社名と取り違えていないか確かめ、主要な会社なら区分に足す",
        where="本当にその会社なら ontology/companies.yaml に足すか coverage_plan.json の ok_names へ。一般語なら scripts/news.py の NOT_COMPANY へ")
    return {"headlines_ja": n, "untagged": no}


def check_backlog(add, plan: dict, today: dt.date) -> None:
    for b in plan["backlog"]:
        if b["status"] == "done":
            continue
        st = "todo" if b["status"] == "limit" and b.get("recheck", "9999") <= today.isoformat() else b["status"]   # 見直しの日が来た
        add("kind:" + b["id"], "情報の種類", b["title"], st, [], None, b["why"], count=1, priority=b.get("priority", 2), where=b.get("where", ""))


# ---------------------------------------------------------------- 毎朝の検索（news.py gaps が使う）

@functools.lru_cache(maxsize=1)
def term_candidates() -> list[dict]:
    """見出しが少ない名前の全部。数えるのに時間がかかるので、1回の実行で1度だけ数える（日付には関係しない）"""
    T = titles()
    both = "\n".join(t for t, _ in T)
    got = have("news_construction.parquet")
    out = [{"term": v["name"], "regex": "|".join(re.escape(x) for x in sorted(v["names"], key=len, reverse=True) if len(x) >= 3) or re.escape(nfkc(v["name"]))}
           for c, v in majors().items() if c not in got]
    for p in jload(ROOT / "scripts" / "physical_ai.json")["players"]:
        if len(re.findall(p["regex"], both)) < FEW:
            out.append({"term": p["name"], "regex": p["regex"]})
    for w in deep_words():
        rx = "(?i:" + re.escape(nfkc(w)) + ")"
        if len(re.findall(rx, both)) < FEW:
            out.append({"term": w, "regex": rx})
    return list({x["term"]: x for x in out}.values())


def search_terms(day: dt.date | None = None, limit: int = TERMS_PER_DAY) -> list[dict]:
    """今日、見出しを探しにいく名前。[{term, regex}]。regex に合う見出しだけを足す（検索は本文にも当たるため）。
    候補を日付で順に回すので、見つからなかった名前も何日かおきに探し直す。"""
    day = day or now_jst().date()
    out = term_candidates()
    if len(out) <= limit:
        return out
    at = day.toordinal() * limit % len(out)
    return (out + out)[at:at + limit]


# ---------------------------------------------------------------- まとめ

def run(at: dt.datetime) -> tuple[dict, dict]:
    today, plan = at.date(), jload(PLAN)
    hist = jload(HIST) if HIST.exists() else {"days": {}}
    past = sorted(d for d in hist["days"] if d < today.isoformat())
    prev = hist["days"][past[-1]] if past else {}
    gaps: list[dict] = []
    area_rank = {"情報の種類": 0, "会社": 1, "地域": 2, "話題": 3, "整理": 4}

    def add(gid, area, title, state, items, total, how, count=None, priority=2, where=""):
        n = len(items) if count is None else count
        gaps.append({"id": gid, "area": area, "title": title, "state": state, "missing": n, "total": total, "items": items[:60], "how": how,
                     "where": where, "priority": priority, "before": prev.get(gid)})

    check_companies(add)
    check_topics(add, titles())
    check_regions(add, today)
    check_stats(add, today)
    check_tidy(add, today, set(plan["ok_names"]))
    check_backlog(add, plan, today)

    hist["days"][today.isoformat()] = {g["id"]: g["missing"] for g in gaps}
    for d in sorted(hist["days"])[:-HISTORY_DAYS]:
        del hist["days"][d]
    gaps = [g for g in gaps if g["missing"] or g["before"]]
    gaps.sort(key=lambda g: (["todo", "auto", "wait", "limit"].index(g["state"]), g["priority"], area_rank[g["area"]]))
    open_ = [g for g in gaps if g["missing"]]
    n = {s: sum(g["state"] == s for g in open_) for s in ("todo", "auto", "wait", "limit")}
    filled = [f"{g['title']} {g['before']:,}→{g['missing']:,}" for g in gaps if g["before"] is not None and g["missing"] < g["before"]]
    done = [{"title": b["title"], "on": b.get("done_on")} for b in plan["backlog"] if b["status"] == "done"]
    line = f"取れていない情報 {len(open_)}項目（これから足す {n['todo']}・自動で探し中 {n['auto']}・返事待ち {n['wait']}・出典なし {n['limit']}）"
    if filled:
        line += "。前回から減ったもの: " + "、".join(filled[:3])
    return {"checked_at": at.isoformat(), "summary": line, "counts": n, "filled": filled, "gaps": gaps, "done": done}, hist


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", nargs="?", default="check", choices=["check", "terms"])
    a = ap.parse_args()
    if a.mode == "terms":
        for x in search_terms():
            print(x["term"], x["regex"], sep="\t")
        return
    doc, hist = run(now_jst())
    OUT.write_text(json.dumps(doc, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    HIST.write_text(json.dumps(hist, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    print(doc["summary"])
    for g in doc["gaps"]:
        print(f"  [{g['state']}] {g['id']} {g['title']}: {g['missing']:,}" + (f"/{g['total']:,}" if g["total"] else "") + ("  " + "、".join(g["items"][:12]) if g["items"] else ""))


if __name__ == "__main__":
    main()
