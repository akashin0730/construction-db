"""テーマ別の毎日の深掘り: その日のテーマを1枚にまとめ、記録として貯める。

曜日ごとのテーマと、テーマごとに何を見るかは ontology/deep.yaml（ontology.json の deep）に書く。
集めること自体は各収集（scripts/news.py deep が過去の見出しの掘り起こし、theme_stats.py が政府統計）が行い、
ここでは DB に貯まったものを、テーマの目で横断して読む:
  - 見出しの件数の推移（週ごと）と、業界紙の中での注目度（全記事に占める割合。収集元を増やしても変わらない物差し）
  - よく出る会社（直近30日と、その前の30日）
  - 急に増えた言葉（直近14日と、その前の180日の見出しを比べる）
  - 最新の見出し・各社の発表
  - テーマに合った DB のデータ（決算・落札・物件・処分・廃業・特許・補助金・職人の人数・海外の国別）
  - 政府統計（theme_stats.json）

  python scripts/theme_deep.py build [--asof 2026-12-19]   # public/data/themes.json と、今日のテーマの Markdown、記録を書く
  python scripts/theme_deep.py issue [--asof ...]          # 毎朝の通知に載せる「今日の深掘り」の Markdown を標準出力へ
  python scripts/theme_deep.py today                       # 今日のテーマの id（空白区切り）

記録: build/theme_history.jsonl.gz（Releases の data-latest。1行 = 日付×テーマの数字）。毎日1行ずつ増え、消さない。
Markdown: public/reports/themes/YYYY/MM-DD_<テーマ>.md（その日のテーマだけ。サイトと GitHub で読める）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import json
import re
import sys
import unicodedata
import urllib.parse
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
OUT = DATA / "themes.json"
REPORTS = ROOT / "public" / "reports" / "themes"
HISTORY = ROOT / "build" / "theme_history.jsonl.gz"
JST = dt.timezone(dt.timedelta(hours=9))
SITE = "https://akashin0730.github.io/construction-db/"
TRADE_PAPERS = ("建設通信新聞", "日刊建設工業新聞")
WD = "月火水木金土日"

# 急に増えた言葉の候補から外す、どのテーマにもよく出る言葉
STOP = set("""建設 工事 建築 土木 施工 受注 発注 発表 開始 決定 実施 開催 公表 公開 提供 導入 活用 推進 強化 拡大 締結 設立 取得 完成 竣工 着工
整備 事業 計画 検討 開発 研究 技術 会社 企業 社長 本社 支店 新社 新会社 新設 新築 予定 実証 実験 連携 協定 提携 協業 契約 対象 募集 支援
国交省 国土交通省 厚労省 全国 東京 大阪 名古屋 関東 関西 中部 九州 北海道 東北 中国 四国 北陸 年度 今年 今年度 来年 来年度 前年 前期 今期 上期 下期
本格 大型 新規 初の 方針 方向 体制 対応 活動 取組 取り組み 改正 制度 業界 市場 動向 状況 見通し 調査 結果 担当 部長 課長 会長 代表 役員 人事 異動
株式会社 グループ ホールディングス 日本 国内 海外 地域 現場 工場 建物 施設 ビル 住宅 新た 一部 全体 開始へ 最大 最高 最新 年間 月期 億円 万円 兆円
安全 大会 総会 講演 都内 県内 市内 興業 協組 協会 会議 意見交換 研修 研修会 セミナー 説明会 表彰 受賞 フォーラム シンポジウム 見学会 出前講座 忘年会 新年会
賀詞交歓会 懇親会 記念 周年 式典 祝賀会 講習会 勉強会 発表会 委員会 部会 幹事会 理事会 システム サービス プロジェクト センター オフィス 参加 受付 公告 採択
""".split())
COUNTRIES = {"米国": r"米国|アメリカ|米(?=[^\w]|$)|(?i:\bU\.?S\.?\b|united states|america)", "英国": r"英国|イギリス|(?i:\bU\.?K\.?\b|britain|england|london)",
             "中国": r"中国(?!地方|地整|整備|電力|経済|5県|ブロック|・四国|四国)|(?i:china|chinese)", "台湾": r"台湾|(?i:taiwan)", "韓国": r"韓国|(?i:korea)",
             "インド": r"インド(?!ア|ネシア)|(?i:\bindia)", "ベトナム": r"ベトナム|(?i:vietnam)", "タイ": r"(?<![ァ-ヶー])タイ(?![ァ-ヶー])|(?i:thailand)",
             "インドネシア": r"インドネシア|(?i:indonesia)", "フィリピン": r"フィリピン|(?i:philippine)", "シンガポール": r"シンガポール|(?i:singapore)",
             "マレーシア": r"マレーシア|(?i:malaysia)", "豪州": r"豪州|オーストラリア|(?i:australia)", "中東": r"中東|サウジ|UAE|ドバイ|カタール|(?i:saudi|dubai|qatar|middle east|\buae\b)",
             "欧州": r"欧州|ドイツ|フランス|(?i:europe|germany|france|\beu\b)", "アフリカ": r"アフリカ|(?i:africa)", "カナダ": r"カナダ|(?i:canada)"}


# ---------------------------------------------------------------- 計画（曜日とテーマ）

def onto() -> dict:
    return json.loads((DATA / "ontology.json").read_text(encoding="utf-8"))


def plans() -> list[dict]:
    return onto().get("deep", {}).get("plan", [])


def plan_of(theme: str) -> dict:
    for p in plans():
        if p["theme"] == theme:
            return p
    raise SystemExit(f"ontology/deep.yaml に無いテーマ: {theme}")


def jst_today() -> dt.date:
    return dt.datetime.now(JST).date()


def today_plans(day: dt.date | None = None) -> list[dict]:
    w = WD[(day or jst_today()).weekday()]
    return [p for p in plans() if p.get("day") == w]


# ---------------------------------------------------------------- データ

class DB:
    def __init__(self, asof: dt.date):
        import duckdb

        self.asof = asof
        self.con = duckdb.connect()
        self.o = onto()
        self.themes = {t["id"]: t for t in self.o["themes"]}
        self.short = {c["corp_no"]: c["short"] for c in self.o["companies"]}
        self.cats = {c["corp_no"]: set(c.get("categories") or []) for c in self.o["companies"]}
        self.full: dict[str, str] = {}
        self.news = self.q("news.parquet", """select date, title, media, url, coalesce(themes,''), coalesce(corp_nos,''), lang from {f}
                                             where date <= ? and date > ? order by date desc""", [asof, asof - dt.timedelta(days=400)])
        self.press = self.q("event_construction.parquet", "select occurred_on, title, url, publisher, corp_no from {f} where occurred_on <= ? and occurred_on > ? order by occurred_on desc",
                            [asof, asof - dt.timedelta(days=60)])
        st = DATA / "theme_stats.json"
        self.stats = json.loads(st.read_text(encoding="utf-8")).get("series", {}) if st.exists() else {}

    def q(self, f: str, sql: str, args=()):
        if not (DATA / f).exists():
            return []
        return self.con.execute(sql.replace("{f}", f"'{DATA / f}'"), list(args)).fetchall()

    def total(self, theme: str) -> int:
        """そのテーマの見出しの全期間の件数（self.news は直近400日だけ）"""
        return self.q("news.parquet", "select count(*) from {f} where date <= ? and list_contains(string_split(coalesce(themes,''), ','), ?)", [self.asof, theme])[0][0]

    def d(self, n: int) -> dt.date:
        return self.asof - dt.timedelta(days=n)

    def members(self, theme: str) -> set[str]:
        cats = set(self.themes[theme].get("categories") or [])
        return {c for c, cs in self.cats.items() if cs & cats}

    def load_names(self, corps) -> None:
        need = sorted({c for c in corps if c and c not in self.short and c not in self.full})
        if not need:
            return
        self.con.execute("create or replace temp table need(corp_no varchar)")
        self.con.executemany("insert into need values (?)", [(c,) for c in need])
        for corp, name in self.q("companies_construction.parquet", "select corp_no, name from {f} join need using (corp_no)"):
            self.full[corp] = name

    def name(self, corp: str | None) -> str | None:
        if not corp:
            return None
        if corp in self.short:
            return self.short[corp]
        n = self.full.get(corp)
        return (re.sub(r"株式会社|有限会社|合同会社|\(株\)|（株）", "", n).strip() or n) if n else None


# ---------------------------------------------------------------- 言葉

def tokens_ja(title: str) -> set[str]:
    t = unicodedata.normalize("NFKC", title)
    t = re.sub(r"[「」『』（）()【】\[\]〈〉《》・、。,:：/／!！?？\-ー―]", lambda m: " " if m.group(0) != "ー" else "ー", t)
    out = set()
    for m in re.finditer(r"[ァ-ヶー]{3,}|[A-Za-z][A-Za-z0-9.+\-]{2,}|[一-龠々]{2,6}", t):
        w = m.group(0).strip("ー")
        w = re.sub(r"(?<=[会式])開$", "", w)  # 「総会開く」「発表会開く」の「開」
        if len(w) >= 2 and w not in STOP and not re.fullmatch(r"\d+.*", w):
            out.add(w)
    return out


def rising_words(recent: list[tuple[str, str]], base: list[str], tok, names: set[str], top: int = 12) -> list[dict]:
    """直近の見出しで、それまでより目立って増えた言葉。recent は (見出し, 媒体)。
    1つの媒体だけに出る言葉（同じ記事の続報など）は5回以上のときだけ、会社名（またはその一部）は除く"""
    rc, media, bc = Counter(), {}, Counter()
    for t, m in recent:
        for w in tok(t):
            rc[w] += 1
            media.setdefault(w, set()).add(m)
    for t in base:
        bc.update(tok(t))
    nr, nb = max(len(recent), 1), max(len(base), 1)
    scored = []
    for w, c in rc.items():
        if c < 3 or (len(media[w]) < 2 and c < 5) or any(w in n or n in w for n in names if len(n) >= 2):
            continue
        expect = bc[w] * nr / nb
        lift = (c + 1) / (expect + 1)
        if lift >= 2 or bc[w] == 0:
            scored.append((lift * min(c, 10), w, c, bc[w]))
    scored.sort(reverse=True)
    # 長い言葉に含まれる短い言葉（「データセンター」と「センター」）は長い方だけ
    out = []
    for _, w, c, b in scored:
        if any(w in x["word"] or x["word"] in w for x in out):
            continue
        out.append({"word": w, "n": c, "before": b, "new": b == 0})
        if len(out) >= top:
            break
    return out


# ---------------------------------------------------------------- 1テーマのまとめ

def has(themes_csv: str, tid: str) -> bool:
    return tid in themes_csv.split(",")


def week_start(d: dt.date) -> dt.date:
    return d - dt.timedelta(days=d.weekday())


def dossier(db: DB, plan: dict) -> dict:
    tid = plan["theme"]
    th = db.themes[tid]
    asof = db.asof
    rx = re.compile(th["news_regex"])
    rows = [r for r in db.news if has(r[4], tid)]
    n7 = sum(1 for r in rows if r[0] > db.d(7))
    p7 = sum(1 for r in rows if db.d(14) < r[0] <= db.d(7))
    n28 = sum(1 for r in rows if r[0] > db.d(28))
    # 週ごとの件数（26週）。日本語と海外を分ける
    w0 = week_start(asof) - dt.timedelta(weeks=25)
    weeks = [w0 + dt.timedelta(weeks=i) for i in range(26)]
    wja, wen = Counter(), Counter()
    for r in rows:
        if r[0] >= w0:
            (wja if r[6] == "ja" else wen)[week_start(r[0])] += 1
    # 業界紙の中での割合（注目度）: 直近28日と、その前の84日
    tp = [r for r in db.news if r[2] in TRADE_PAPERS]
    def share(lo, hi):
        a = [r for r in tp if lo < r[0] <= hi]
        return (sum(1 for r in a if has(r[4], tid)) / len(a)) if a else None
    s_now, s_before = share(db.d(28), asof), share(db.d(112), db.d(28))
    # よく出る会社
    cc, pc = Counter(), Counter()
    for r in rows:
        for c in [c for c in r[5].split(",") if c]:
            if r[0] > db.d(30):
                cc[c] += 1
            elif r[0] > db.d(60):
                pc[c] += 1
    db.load_names(list(cc))
    companies = [{"corp_no": c, "name": db.name(c), "n": n, "prev": pc.get(c, 0), "known": c in db.short}
                 for c, n in cc.most_common(25) if db.name(c) and not db.name(c).startswith(("一般社団法人", "一般財団法人", "公益"))][:12]
    # 急に増えた言葉
    # 会社名は「よく出る会社」に出すので言葉からは除く（辞書の略称・別名と、見出しで当たった会社の名前）
    names = {unicodedata.normalize("NFKC", a) for c in db.o["companies"] for a in [c["short"], *c.get("aliases", [])]}
    names |= {unicodedata.normalize("NFKC", db.name(c) or "") for r in rows if r[0] > db.d(14) for c in r[5].split(",") if c}
    ja_recent = [(r[1], r[2]) for r in rows if r[6] == "ja" and r[0] > db.d(14)]
    ja_base = [r[1] for r in rows if r[6] == "ja" and db.d(194) < r[0] <= db.d(14)]
    words = rising_words(ja_recent, ja_base, tokens_ja, names - {""})
    # 見出し
    def item(r):
        corps = [c for c in r[5].split(",") if c]
        return {"date": r[0].isoformat(), "title": r[1], "media": r[2], "url": r[3], "company": db.name(corps[0]) if corps else None}
    head_ja = [item(r) for r in rows if r[6] == "ja"][:10]
    head_en = [item(r) for r in rows if r[6] != "ja"][:6]
    # 各社の発表: テーマの会社の発表か、見出しがテーマの言葉に当たるもの
    mem = db.members(tid)
    press = []
    for d, title, url, pub, corp in db.press:
        if (corp in mem or rx.search(unicodedata.normalize("NFKC", title or ""))) and not re.search(r"自己株式|株主|定款|有価証券|ガバナンス|決算公告|招集|IRカレンダー", title or ""):
            press.append({"date": d.isoformat(), "title": title, "url": url, "media": pub, "company": db.name(corp)})
        if len(press) >= 8:
            break
    db.load_names([c for c in mem])
    out = {"id": tid, "name": th["name"], "day": plan.get("day"), "asof": asof.isoformat(),
           "query": (th.get("query_words") or [th["name"]])[0],
           "news": {"n7": n7, "prev7": p7, "n28": n28, "total": db.total(tid),
                    "weeks": [[w.isoformat(), wja.get(w, 0), wen.get(w, 0)] for w in weeks],
                    "share28": s_now, "share_before": s_before},
           "companies": companies, "words": words, "headlines": head_ja, "overseas": head_en, "press": press,
           "extras": {}, "stats": []}
    for x in plan.get("extras") or []:
        f = EXTRAS.get(x)
        if f:
            try:
                v = f(db, plan, mem)
            except Exception as e:  # noqa: BLE001  1つの集計の失敗でまとめ全体を止めない
                print(f"::warning::{tid} {x}: {e}", file=sys.stderr)
                v = None
            if v:
                out["extras"][x] = v
    for sid in plan.get("stats") or []:
        for k, s in db.stats.items():
            if k == sid or s.get("parent") == sid:
                out["stats"].append({"id": k, "name": s["name"], "unit": s["unit"], "source": s["source"], "url": s["url"],
                                     "latest": s["latest"], "lines": [{"label": ln["label"], "last": ln["last"], "yoy": ln["yoy"], **({"diff": ln["diff"]} if "diff" in ln else {}),
                                                                       "points": ln["points"][-37:]} for ln in s["lines"]]})
    out["insights"] = insights(out)
    return out


# ---------------------------------------------------------------- テーマに合ったDBのデータ

def ex_earnings(db: DB, plan, mem):
    if not mem:
        return None
    corps = ",".join(f"'{c}'" for c in mem)
    rows = db.q("financials_interim_construction.parquet", f"""
        with x as (select corp_no, period_end, period_type, metric, value from {{f}} where corp_no in ({corps}) and metric in ('revenue','operating_income')),
        last as (select corp_no, max(period_end) pe from x group by 1)
        select x.corp_no, x.period_end, x.period_type, x.metric, x.value,
               (select y.value from x y where y.corp_no=x.corp_no and y.metric=x.metric and y.period_type=x.period_type
                  and y.period_end between x.period_end - interval 405 day and x.period_end - interval 325 day limit 1) prev
        from x join last on x.corp_no=last.corp_no and x.period_end=last.pe""")
    by = {}
    for corp, pe, pt, metric, v, prev in rows:
        e = by.setdefault(corp, {"corp_no": corp, "name": db.name(corp), "period_end": pe.isoformat(), "period_type": pt})
        e[metric] = v
        e[metric + "_yoy"] = (v / prev - 1) if prev and v is not None and prev > 0 else None
    out = [e for e in by.values() if e.get("name") and e.get("revenue")]
    out.sort(key=lambda e: -(e.get("revenue") or 0))
    up = sum(1 for e in out if (e.get("operating_income_yoy") or 0) > 0)
    return {"companies": out[:15], "n": len(out), "op_up": up}


def ex_bids(db: DB, plan, mem):
    if not mem:
        return None
    corps = ",".join(f"'{c}'" for c in mem)
    out = []
    for f, agency in (("tender_construction.parquet", "bureau_name"), ("tender_local.parquet", "agency_name")):
        out += db.q(f, f"""select contract_date, title, winner_corp_no, contract_amount, {agency}, n_bidders, source_url from {{f}}
                          where winner_corp_no in ({corps}) and contract_date > ? and contract_date <= ? and contract_amount is not null""",
                    [db.d(90), db.asof])
    if not out:
        return None
    out.sort(key=lambda r: -r[3])
    by = Counter()
    amt = Counter()
    for r in out:
        by[r[2]] += 1
        amt[r[2]] += r[3]
    return {"n": len(out), "amount": sum(r[3] for r in out),
            "top": [{"date": r[0].isoformat(), "title": r[1], "company": db.name(r[2]), "amount": r[3], "agency": r[4], "bidders": r[5], "url": r[6]} for r in out[:6]],
            "by_company": [{"name": db.name(c), "n": n, "amount": amt[c]} for c, n in by.most_common(8)]}


def ex_projects(db: DB, plan, mem):
    if not mem:
        return None
    corps = ",".join(f"'{c}'" for c in mem)
    rows = db.q("project_construction.parquet", f"""select date, name, stage, pref, city, use, contractor_corp_no, owner, source_url from {{f}}
                  where contractor_corp_no in ({corps}) and date > ? and date <= ? order by date desc""", [db.d(60), db.asof])
    if not rows:
        return None
    return {"n": len(rows), "items": [{"date": r[0].isoformat() if r[0] else None, "name": r[1], "stage": r[2], "place": " ".join(x for x in (r[3], r[4]) if x),
                                        "use": r[5], "company": db.name(r[6]), "owner": r[7], "url": r[8]} for r in rows[:8]]}


def ex_sanctions(db: DB, plan, mem):
    cond = f"corp_no in ({','.join(repr(c) for c in mem)})" if mem else "true"
    rows = db.q("sanction_construction.parquet", f"select date, name, corp_no, agency, action, kind, cause, source_url from {{f}} where {cond} and date > ? and date <= ? order by date desc",
                [db.d(90), db.asof])
    if not rows:
        return None
    kinds = Counter(r[5] for r in rows)
    return {"n": len(rows), "kinds": dict(kinds),
            "items": [{"date": r[0].isoformat(), "name": db.name(r[2]) or r[1], "agency": r[3], "action": r[4] or r[5], "cause": (r[6] or "")[:60], "url": r[7]} for r in rows[:6]]}


def ex_closures(db: DB, plan, mem):
    rows = db.q("closure_construction.parquet", """select strftime(date, '%Y-%m') m, count(*), count(*) filter (where license_trades is not null and license_trades <> '')
                  from {f} where date > ? and date <= ? group by 1 order by 1""", [db.d(400), db.asof])
    if not rows:
        return None
    rec = db.q("closure_construction.parquet", """select date, name, pref_name, city_name, cause, license_trades from {f}
                  where date > ? and date <= ? and license_trades is not null and license_trades <> '' order by date desc limit 8""", [db.d(30), db.asof])
    return {"months": [[m, n, k] for m, n, k in rows][-13:],
            "recent": [{"date": r[0].isoformat(), "name": r[1], "place": " ".join(x for x in (r[2], r[3]) if x), "cause": r[4], "trades": r[5]} for r in rec]}


def _gbiz_titles(db, f, rx, date_col, years):
    rows = db.q(f, f"select corp_no, {date_col}, title from {{f}} where {date_col} is not null")
    return [(c, d, t) for c, d, t in rows if t and rx.search(unicodedata.normalize("NFKC", t)) and d.year >= db.asof.year - years]


def ex_patents(db: DB, plan, mem):
    rx = re.compile(plan.get("patent_regex") or db.themes[plan["theme"]]["news_regex"])
    rows = db.q("gbiz_patent_construction.parquet", "select corp_no, filed, title, url from {f} where filed is not null")
    hit = [r for r in rows if r[2] and rx.search(unicodedata.normalize("NFKC", r[2]))]
    if not hit:
        return None
    by_year = Counter(r[1].year for r in hit if r[1].year >= db.asof.year - 11)
    all_year = Counter(r[1].year for r in rows if r[1].year >= db.asof.year - 11)
    recent = [r for r in hit if r[1].year >= db.asof.year - 3]
    by_co = Counter(r[0] for r in recent)
    db.load_names(list(by_co))
    latest = sorted([r for r in hit if r[0] in db.short] or hit, key=lambda r: r[1], reverse=True)[:6]
    db.load_names([r[0] for r in latest])
    return {"years": [[y, by_year.get(y, 0), all_year.get(y, 0)] for y in sorted(all_year)],
            "total": len(hit), "recent3y": len(recent),
            # 多い会社: 建設業の辞書の会社（ゼネコン・サブコン・ハウスメーカーなど）を先に。通信・電機など建設以外が本業の会社は後ろ
            "top": [{"name": db.name(c), "n": n} for c, n in by_co.most_common() if c in db.short][:10],
            "top_other": [{"name": db.name(c), "n": n} for c, n in by_co.most_common(30) if c not in db.short and db.name(c)][:6],
            "latest": [{"date": r[1].isoformat(), "title": r[2], "company": db.name(r[0]), "url": r[3]} for r in latest],
            "note": "特許庁の公報ではなく、Gビズインフォに載る建設関連の会社の特許（出願日）。最近の年は公開前のため少なく出る"}


def ex_subsidies(db: DB, plan, mem):
    rx = re.compile(db.themes[plan["theme"]]["news_regex"] + ("|" + plan["patent_regex"] if plan.get("patent_regex") else ""))
    rows = db.q("gbiz_subsidy_construction.parquet", "select corp_no, date, title, amount, agency from {f} where date > ? and date <= ? and not gone order by date desc",
                [db.d(730), db.asof])
    hit = [r for r in rows if r[2] and rx.search(unicodedata.normalize("NFKC", r[2]))]
    if not hit:
        return None
    db.load_names([r[0] for r in hit[:10]])
    return {"n": len(hit), "amount": sum(r[3] or 0 for r in hit),
            "items": [{"date": r[1].isoformat(), "title": r[2], "company": db.name(r[0]), "amount": r[3], "agency": r[4]} for r in hit[:6]]}


def ex_workforce(db: DB, plan, mem):
    p = DATA / "workforce.json"
    if not p.exists():
        return None
    w = json.loads(p.read_text(encoding="utf-8"))
    ts = (w.get("census_ts") or {}).get("construction_all") or {}
    if not ts:
        return None
    return {"census": [[y, v.get("total"), v.get("self_employed")] for y, v in sorted(ts.items())],
            "note": "国勢調査の建設・採掘従事者（self_employed は雇人のない業主＝一人親方に近い）"}


def ex_countries(db: DB, plan, mem):
    rows = [r for r in db.news if has(r[4], plan["theme"])]
    now, before = Counter(), Counter()
    for r in rows:
        t = unicodedata.normalize("NFKC", r[1])
        for name, pat in COUNTRIES.items():
            if re.search(pat, t):
                if r[0] > db.d(90):
                    now[name] += 1
                elif r[0] > db.d(180):
                    before[name] += 1
    if not now:
        return None
    return {"countries": [{"name": k, "n": n, "prev": before.get(k, 0)} for k, n in now.most_common(12)]}


def ex_physical_ai(db: DB, plan, mem):
    """フィジカルAI: 作業の分野・段階ごとの見出し、追いかける会社、国のコンソーシアムの会員と活用事例"""
    dic = json.loads((ROOT / "scripts" / "physical_ai.json").read_text(encoding="utf-8"))
    nfkc = lambda s: unicodedata.normalize("NFKC", s or "")  # noqa: E731
    # 会社は過去分も数える（全期間）。見出しはテーマの印が付いたものだけ、会社の名前はテーマの印が無い見出しでも当てる
    rows = [(d, nfkc(t), m, u, has(th, plan["theme"]), t) for d, t, m, u, th in
            db.q("news.parquet", "select date, title, media, url, coalesce(themes,'') from {f} where date <= ? order by date desc", [db.asof])]
    rows += [(d, nfkc(t), p, u, bool(re.search(db.themes[plan["theme"]]["news_regex"], nfkc(t))), t) for d, t, p, u in
             db.q("event_construction.parquet", "select distinct occurred_on, title, publisher, url from {f} where occurred_on <= ? order by 1 desc", [db.asof])]
    rows.sort(key=lambda r: r[0], reverse=True)
    mine = [r for r in rows if r[4]]
    y0, y1 = db.d(365), db.d(730)
    item = lambda r: {"date": r[0].isoformat(), "title": r[5], "media": r[2], "url": r[3]}  # noqa: E731
    fields = []
    for f in dic["fields"]:
        rx = re.compile(f["regex"])
        hit = [r for r in mine if rx.search(r[1])]
        fields.append({"id": f["id"], "name": f["name"], "mlit": f["mlit"], "total": len(hit), "y1": sum(r[0] > y0 for r in hit),
                       "y2": sum(y1 < r[0] <= y0 for r in hit), "latest": [item(r) for r in hit[:3]]})
    stages = {s["id"]: {"id": s["id"], "name": s["name"], "y1": 0, "latest": []} for s in dic["stages"]}
    srx = [(s["id"], re.compile(s["regex"])) for s in dic["stages"]]
    for r in mine:
        if r[0] <= y0:
            break
        sid = next((i for i, rx in srx if rx.search(r[1])), None)
        if sid:
            stages[sid]["y1"] += 1
            if len(stages[sid]["latest"]) < 4:
                stages[sid]["latest"].append(item(r))
    players = []
    for p in dic["players"]:
        rx = re.compile(p["regex"])
        hit = [r for r in rows if rx.search(r[1])]
        on = [r for r in hit if r[4]] or hit
        players.append({"name": p["name"], "country": p["country"], "does": p["does"], "total": len(hit),
                        "y1": sum(r[0] > y0 for r in hit), "latest": item(on[0]) if on else None})
    players.sort(key=lambda p: (-p["y1"], -p["total"]))
    out = {"total": len(mine), "fields": fields, "stages": list(stages.values()), "players": players,
           "cases": dic["cases"], "strategy": dic["strategy"]}
    f = DATA / "physical_ai_members.json"
    if f.exists():
        m = json.loads(f.read_text(encoding="utf-8"))
        now = [x for x in m["members"] if x["last_seen"] == m["asof"]]
        db.load_names([x["corp_no"] for x in now if x["corp_no"]])
        out["members"] = {"asof": m["asof"], "total": m["total"], "listed": m["listed"], "url": m["source"],
                          "new": [x["name"] for x in now if x["first_seen"] == m["asof"]] if any(x["first_seen"] < m["asof"] for x in now) else [],
                          "list": [[x["name"], x["corp_no"], int(x["machine_pt"]), int(x["work_pt"])] for x in now]}
    return out


def ex_papers(db: DB, plan, mem):
    """論文（題名・誌名・引用数だけ。scripts/papers.py）"""
    rows = db.q("papers.parquet", "select date, title, journal, cited, doi from {f} where date <= ? order by date desc", [db.asof])
    if not rows:
        return None
    item = lambda r: {"date": r[0].isoformat(), "title": r[1], "journal": r[2], "cited": r[3], "url": "https://doi.org/" + r[4]}  # noqa: E731
    years = Counter(r[0].year for r in rows)
    recent = [r for r in rows if r[0] > db.d(3 * 365)]
    return {"n": len(rows), "years": [[y, years[y]] for y in range(db.asof.year - 10, db.asof.year + 1)],
            "latest": [item(r) for r in rows[:6]], "cited": [item(r) for r in sorted(recent, key=lambda r: -r[3])[:6]]}


EXTRAS = {"papers": ex_papers, "physical_ai": ex_physical_ai, "earnings": ex_earnings, "bids": ex_bids, "projects": ex_projects, "sanctions": ex_sanctions, "closures": ex_closures,
          "patents": ex_patents, "subsidies": ex_subsidies, "workforce": ex_workforce, "countries": ex_countries}


# ---------------------------------------------------------------- 読みどころ（数字から言えること）

def pct(x: float | None) -> str:
    return "" if x is None else f"{'+' if x >= 0 else ''}{x * 100:.0f}%"


def insights(d: dict) -> list[str]:
    out = []
    n = d["news"]
    if n["prev7"] >= 3 and n["n7"] >= n["prev7"] * 1.5:
        out.append(f"直近7日の見出しが {n['n7']} 件で、その前の7日（{n['prev7']} 件）の {n['n7'] / n['prev7']:.1f} 倍")
    elif n["prev7"] >= 5 and n["n7"] <= n["prev7"] * 0.5:
        out.append(f"直近7日の見出しは {n['n7']} 件で、その前の7日（{n['prev7']} 件）から半分以下に")
    if n["share28"] is not None and n["share_before"]:
        r = n["share28"] / n["share_before"]
        if r >= 1.3 or r <= 0.7:
            out.append(f"業界紙の記事に占める割合が {n['share_before'] * 100:.1f}% → {n['share28'] * 100:.1f}%（直近28日。注目度が{'上がった' if r > 1 else '下がった'}）")
    rising = [c for c in d["companies"] if c["n"] >= 3 and c["n"] >= 2 * max(c["prev"], 1)]
    if rising:
        out.append("見出しに急に増えた会社: " + "、".join(f"{c['name']}（{c['prev']}→{c['n']}件）" for c in rising[:3]))
    new_words = [w["word"] for w in d["words"] if w["new"]][:4]
    if new_words:
        out.append("半年間なかった言葉が出てきた: " + "、".join(new_words))
    e = d["extras"].get("earnings")
    if e and e["n"]:
        out.append(f"直近の決算で営業利益が前年同期より増えたのは {e['n']} 社中 {e['op_up']} 社")
    for s in d["stats"]:
        big = [ln for ln in s["lines"] if ln.get("yoy") is not None and abs(ln["yoy"]) >= 0.3][:3]
        if big:
            out.append(f"{s['name']}（{big[0]['last'][0]}・単月の前年同月比）: " + "、".join(f"{ln['label']} {pct(ln['yoy'])}" for ln in big))
    pt = d["extras"].get("patents")
    if pt and len(pt["years"]) >= 6:
        y = d_year(d)
        ys = {yy: (k, n) for yy, k, n in pt["years"]}
        def sh(lo, hi):
            k = sum(ys.get(x, (0, 0))[0] for x in range(lo, hi + 1))
            n = sum(ys.get(x, (0, 0))[1] for x in range(lo, hi + 1))
            return k, (k / n if n else None)
        (a, sa), (b, sb) = sh(y - 6, y - 4), sh(y - 9, y - 7)
        if sa and sb and (sa >= 1.25 * sb or sa <= 0.8 * sb):
            out.append(f"建設関連の会社の特許に占めるこのテーマの割合は {y - 9}〜{y - 7}年 {sb * 100:.1f}%（{b}件）→ {y - 6}〜{y - 4}年 {sa * 100:.1f}%（{a}件）"
                       "（直近の年は公開前で少ないため除いて比べた）")
    return out


def d_year(d: dict) -> int:
    return int(d["asof"][:4])


# ---------------------------------------------------------------- Markdown（通知・記録）

def link(t: str, u: str | None) -> str:
    t = re.sub(r"\s+", " ", t or "").strip().replace("[", "［").replace("]", "］")
    return f"[{t}]({u})" if u else t


def oku(v) -> str:
    if v is None:
        return "-"
    return f"{v / 1e8:,.0f}億円" if abs(v) >= 1e8 else f"{v / 1e4:,.0f}万円"


def amount(v: float, unit: str) -> str:
    """統計の値を読みやすく（百万円・億円 → 億円／兆円）"""
    yen = v * 1e6 if unit == "百万円" else v * 1e8 if unit == "億円" else None
    if yen is None:
        return f"{v:,.1f}{unit}" if unit == "％" or "=100" in unit else f"{v:,.0f}{unit}"
    return f"{yen / 1e12:,.2f}兆円" if yen >= 1e12 else f"{yen / 1e8:,.0f}億円"


def vs_last_year(ln: dict) -> str:
    """前年同月との比べ方。割合の統計（diff がある）は差をポイントで"""
    if "diff" in ln:
        return "前年同月の値なし" if ln["diff"] is None else f"前年同月から {ln['diff']:+.1f}ポイント"
    return f"前年同月比 {pct(ln['yoy'])}"


def md(d: dict, short: bool = False) -> str:
    n = d["news"]
    q = urllib.parse.quote(d["query"])
    L = [f"### {d['name']}（{d['day']}曜の深掘り）",
         f"見出し 直近7日 **{n['n7']}件**（前の7日 {n['prev7']}件）・直近28日 {n['n28']}件・DBに計 {n['total']:,}件 ・ [画面で見る]({SITE}?q={q})"]
    if d["insights"]:
        L += ["", "**読みどころ**"] + [f"- {x}" for x in d["insights"]]
    if d["companies"]:
        L += ["", "**よく出る会社（直近30日・件数／その前30日）** " + "、".join(f"{c['name']} {c['n']}／{c['prev']}" for c in d["companies"][:8])]
    if d["words"]:
        L += ["", "**増えた言葉** " + "、".join(f"{w['word']}{'（新）' if w['new'] else ''}" for w in d["words"][:10])]
    hs = d["headlines"][: 4 if short else 8]
    if hs:
        L += ["", "**最新の見出し**"] + [f"- {h['date'][5:]} {link(h['title'], h['url'])}（{h['media']}）" for h in hs]
    if d["overseas"] and not short:
        L += ["", "**海外**"] + [f"- {h['date'][5:]} {link(h['title'], h['url'])}（{h['media']}）" for h in d["overseas"][:4]]
    if d["press"] and not short:
        L += ["", "**各社の発表**"] + [f"- {p['date'][5:]} {p['company'] or p['media'] or ''}: {link(p['title'], p['url'])}" for p in d["press"][:5]]
    ex = d["extras"]
    if "physical_ai" in ex:
        p = ex["physical_ai"]
        fs = sorted(p["fields"], key=lambda f: -f["y1"])
        L += ["", "**作業の分野（直近1年の見出しと発表・件数／その前の1年）** " + "、".join(f"{f['name'].split('（')[0]} {f['y1']}／{f['y2']}" for f in fs[:8] if f["y1"])]
        L += ["", "**段階（直近1年）** " + "、".join(f"{s['name']} {s['y1']}" for s in p["stages"])]
        L += ["", "**動きのある会社（直近1年）** " + "、".join(f"{x['name']} {x['y1']}" for x in p["players"][:10] if x["y1"])]
        if p.get("members"):
            m = p["members"]
            L += ["", f"**国交省のコンソーシアム** 会員 {m['total']}者（{m['asof']}時点・[名簿]({m['url']})）" + (f"。新しく入った会員: {'、'.join(m['new'][:10])}" if m["new"] else "")]
    if "papers" in ex:
        p = ex["papers"]
        L += ["", f"**論文** 計 {p['n']:,}件。新しいもの: " + "、".join(link(x["title"], x["url"]) for x in p["latest"][:3])]
    if "earnings" in ex:
        e = ex["earnings"]
        L += ["", f"**直近の決算**（営業利益が増えた会社 {e['op_up']}/{e['n']}社）"]
        if not short:
            L += ["| 会社 | 期末 | 売上高 | 前年比 | 営業利益 | 前年比 |", "|---|---|---:|---:|---:|---:|"]
            L += [f"| {c['name']} | {c['period_end'][:7]} {c['period_type']} | {oku(c.get('revenue'))} | {pct(c.get('revenue_yoy'))} | {oku(c.get('operating_income'))} | {pct(c.get('operating_income_yoy'))} |"
                  for c in e["companies"][:10]]
    if "bids" in ex:
        b = ex["bids"]
        L += ["", f"**落札（直近90日）** {b['n']}件・計 {oku(b['amount'])}。大きい順: " + "、".join(f"{x['company']} {oku(x['amount'])}「{x['title'][:24]}」" for x in b["top"][:3])]
    if "projects" in ex:
        p = ex["projects"]
        L += ["", f"**物件（直近60日）** {p['n']}件: " + "、".join(f"{x['company']}「{(x['name'] or '')[:20]}」{x['place']}" for x in p["items"][:4])]
    if "sanctions" in ex:
        s = ex["sanctions"]
        L += ["", f"**処分・指名停止（直近90日）** {s['n']}件: " + "、".join(f"{x['name']}（{x['action']}）" for x in s["items"][:4])]
    if "closures" in ex:
        c = ex["closures"]
        last = c["months"][-1] if c["months"] else None
        if last:
            L += ["", f"**廃業** {last[0]} は {last[1]:,}社（うち建設業許可あり {last[2]:,}社）"]
    if "patents" in ex:
        p = ex["patents"]
        L += ["", f"**特許** このテーマの特許 {p['total']:,}件（直近3年の出願 {p['recent3y']}件）。建設会社で多いのは " + "、".join(f"{x['name']} {x['n']}" for x in p["top"][:6])
              + ("。建設以外が本業の会社では " + "、".join(f"{x['name']} {x['n']}" for x in p["top_other"][:3]) if p.get("top_other") else "")]
    if "subsidies" in ex:
        s = ex["subsidies"]
        L += ["", f"**補助金（直近2年）** {s['n']}件・計 {oku(s['amount'])}"]
    if "countries" in ex:
        L += ["", "**国・地域別の見出し（直近90日／その前90日）** " + "、".join(f"{x['name']} {x['n']}／{x['prev']}" for x in ex["countries"]["countries"][:8])]
    if "workforce" in ex:
        c = ex["workforce"]["census"]
        if len(c) >= 2:
            L += ["", f"**職人の人数（国勢調査）** 建設・採掘従事者 {c[0][0]}年 {c[0][1]:,}人 → {c[-1][0]}年 {c[-1][1]:,}人（一人親方に近い雇人のない業主 {c[-1][2]:,}人）"]
    for s in d["stats"]:
        if s["lines"]:
            m = s["lines"][0]
            L += ["", f"**{s['name']}** {m['last'][0]} {m['label']} {amount(m['last'][1], s['unit'])}（{vs_last_year(m)}）"
                  + ("・" + "、".join(f"{ln['label']} " + (amount(ln["last"][1], s["unit"]) if "diff" in ln else pct(ln["yoy"])) for ln in s["lines"][1:9]
                                     if "diff" in ln or ln.get("yoy") is not None) if len(s["lines"]) > 1 else "")
                  + f"　[出典]({s['url']})"]
    return "\n".join(L)


def weekly_md(doc: dict) -> str:
    """日曜: 全テーマの1週間"""
    rows = sorted(doc["themes"].values(), key=lambda d: -d["news"]["n7"])
    L = ["### 週のまとめ（テーマ別の1週間）", "", "| テーマ | 7日 | 前の7日 | 増えた言葉 | よく出る会社 |", "|---|---:|---:|---|---|"]
    for d in rows:
        n = d["news"]
        L.append(f"| {d['name']} | {n['n7']} | {n['prev7']} | {'、'.join(w['word'] for w in d['words'][:3])} | {'、'.join(c['name'] for c in d['companies'][:3])} |")
    return "\n".join(L)


# ---------------------------------------------------------------- 記録

def snapshot(d: dict) -> dict:
    """毎日1行ずつ貯める数字（あとから「いつ何が増えたか」を追えるように）"""
    n = d["news"]
    ex = d["extras"]
    return {"date": d["asof"], "theme": d["id"], "n7": n["n7"], "n28": n["n28"], "total": n["total"], "share28": n["share28"],
            "companies": [[c["corp_no"], c["n"]] for c in d["companies"][:10]], "words": [w["word"] for w in d["words"][:10]],
            "patents_recent3y": (ex.get("patents") or {}).get("recent3y"), "bids_n": (ex.get("bids") or {}).get("n"),
            "op_up": (ex.get("earnings") or {}).get("op_up"), "earnings_n": (ex.get("earnings") or {}).get("n")}


def save_history(rows: list[dict]) -> int:
    old = []
    if HISTORY.exists():
        old = [json.loads(x) for x in gzip.decompress(HISTORY.read_bytes()).decode().splitlines() if x.strip()]
    keys = {(r["date"], r["theme"]) for r in rows}
    allr = [r for r in old if (r["date"], r["theme"]) not in keys] + rows
    allr.sort(key=lambda r: (r["date"], r["theme"]))
    HISTORY.parent.mkdir(parents=True, exist_ok=True)
    HISTORY.write_bytes(gzip.compress("\n".join(json.dumps(r, ensure_ascii=False) for r in allr).encode()))
    return len(allr)


# ---------------------------------------------------------------- コマンド

def build_doc(asof: dt.date) -> dict:
    db = DB(asof)
    today = [p["theme"] for p in today_plans(asof)]
    rotation = [{"day": w, "themes": [{"id": p["theme"], "name": db.themes[p["theme"]]["name"]} for p in plans() if p.get("day") == w]} for w in WD]
    doc = {"_about": "テーマ別の深掘り。scripts/theme_deep.py が ontology/deep.yaml の計画で毎日作る。",
           "built_at": dt.datetime.now(JST).replace(microsecond=0).isoformat(), "asof": asof.isoformat(),
           "today": today, "weekday": WD[asof.weekday()], "rotation": rotation, "themes": {}}
    for p in plans():
        doc["themes"][p["theme"]] = dossier(db, p)
    return doc


def cmd_build(asof: dt.date) -> None:
    doc = build_doc(asof)
    OUT.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
    n = save_history([snapshot(d) for d in doc["themes"].values()])
    # 今日のテーマ（日曜は週のまとめ）を Markdown で残す
    y = REPORTS / asof.strftime("%Y")
    y.mkdir(parents=True, exist_ok=True)
    head = f"# テーマ別の深掘り {asof.isoformat()}（{WD[asof.weekday()]}）\n\n建設業DB（{SITE}）に貯まったデータから毎日作る記録です。見出しは各媒体へのリンクです。\n\n"
    if doc["today"]:
        for t in doc["today"]:
            (y / f"{asof.strftime('%m-%d')}_{t}.md").write_text(head + md(doc["themes"][t]) + "\n", encoding="utf-8")
    else:
        (y / f"{asof.strftime('%m-%d')}_weekly.md").write_text(head + weekly_md(doc) + "\n", encoding="utf-8")
    print(f"themes.json: {len(doc['themes'])} テーマ・今日 {doc['today'] or '週のまとめ'}・記録 {n} 行")


def cmd_issue(asof: dt.date) -> str:
    doc = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else None
    if not doc or doc.get("asof") != asof.isoformat():
        doc = build_doc(asof)
    if not doc["today"]:
        body = weekly_md(doc)
    else:
        body = "\n\n".join(md(doc["themes"][t], short=len(doc["today"]) > 1) for t in doc["today"])
    rep = f"{SITE}reports/themes/{asof.strftime('%Y')}/"
    return f"## 今日の深掘り（{WD[asof.weekday()]}曜）\n\n{body}\n\n<sub>曜日ごとのテーマは ontology/deep.yaml。毎日の記録は [reports/themes]({rep})</sub>\n"


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    for c in ("build", "issue", "today"):
        p = sub.add_parser(c)
        p.add_argument("--asof")
    a = ap.parse_args()
    asof = dt.date.fromisoformat(a.asof) if a.asof else jst_today()
    if a.cmd == "build":
        cmd_build(asof)
    elif a.cmd == "issue":
        print(cmd_issue(asof))
    else:
        print(" ".join(p["theme"] for p in today_plans(asof)))


if __name__ == "__main__":
    main()
