"""トップページの「今日の建設業」（public/data/brief.json）を作る。

開いた瞬間に「おっ」と思えるように、手元の Parquet から次を集める:
- 数字のヘッドライン（決算の伸び・急に話題になった会社/テーマ・大型落札・処分・新しい物件）
- 最新ニュース・プレスリリース・海外・人事・物件・処分の短い一覧

ネットには出ない。公開（pages.yml）のたびに作り直すので、データ更新が画面にそのまま出る。
使い方: python scripts/brief.py [--asof 2026-12-15]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
OUT = DATA / "brief.json"
JST = dt.timezone(dt.timedelta(hours=9))

# 業界紙（毎日ほぼ同じ量が入る）。テーマ・言葉の伸びはこの2紙の中での割合で測る（収集元が増えた影響を受けないように）
TRADE_PAPERS = ("建設通信新聞", "日刊建設工業新聞")
# 各社サイトの IR の定型文。トップに出しても驚きがないので後ろへ回す
BORING = re.compile(r"自己株式|株主|定款|有価証券報告書|コーポレート・?ガバナンス|決算公告|内部統制|株式報酬|譲渡制限|定時株主|招集|臨時報告書|ハラスメント|個人情報|サイトメンテナンス|休業のお知らせ|年末年始")
# PR TIMES は建設と無関係な発表も多い。建設の言葉を含むものだけ出す
CONSTRUCTION = re.compile(r"建設|建築|施工|工事|住宅|ハウス|ゼネコン|設計|BIM|CIM|現場|職人|土木|不動産|マンション|リフォーム|リノベ|解体|改修|竣工|着工|設備|工務店|インフラ|プラント|木造|耐震|断熱|i-Construction|ドローン|測量")


def jst_today() -> dt.date:
    return dt.datetime.now(JST).date()


def oku(v: float | None) -> str | None:
    """円 → 「880億円」「3.5億円」「1.2兆円」"""
    if v is None:
        return None
    a = abs(v)
    if a >= 1e12:
        s = f"{v / 1e12:.2f}".rstrip("0").rstrip(".") + "兆円"
    elif a >= 1e10:
        s = f"{v / 1e8:,.0f}億円"
    elif a >= 1e8:
        s = f"{v / 1e8:.1f}".rstrip("0").rstrip(".") + "億円"
    else:
        s = f"{v / 1e4:,.0f}万円"
    return s


def pct(x: float) -> str:
    return f"{'+' if x >= 0 else ''}{x * 100:.0f}%"


class Names:
    """法人番号 → 画面に出す短い社名と、検索窓に入れる語"""

    def __init__(self, con, onto: dict):
        self.short = {c["corp_no"]: c["short"] for c in onto.get("companies", [])}
        self.cats = {c["corp_no"]: c.get("categories", []) for c in onto.get("companies", [])}
        self.con = con
        self.full: dict[str, str] = {}

    def load(self, corps: set[str]):
        need = [c for c in corps if c and c not in self.short and c not in self.full]
        if not need:
            return
        self.con.execute("create or replace temp table need(corp_no varchar)")
        self.con.executemany("insert into need values (?)", [(c,) for c in need])
        for corp, name in self.con.execute(
            f"select corp_no, name from '{DATA / 'companies_construction.parquet'}' join need using (corp_no)").fetchall():
            self.full[corp] = name

    def name(self, corp: str | None) -> str | None:
        if not corp:
            return None
        if corp in self.short:
            return self.short[corp]
        n = self.full.get(corp)
        if not n:
            return None
        return re.sub(r"株式会社|有限会社|合同会社|\(株\)|（株）", "", n).strip() or n

    def known(self, corp: str | None) -> bool:
        return bool(corp) and corp in self.short


def build(asof: dt.date) -> dict:
    con = duckdb.connect()
    onto = json.loads((DATA / "ontology.json").read_text(encoding="utf-8"))
    themes = {t["id"]: t for t in onto.get("themes", [])}
    names = Names(con, onto)
    has = lambda f: (DATA / f).exists()  # noqa: E731
    pq = lambda f: f"'{DATA / f}'"  # noqa: E731
    d = lambda n: asof - dt.timedelta(days=n)  # noqa: E731
    out: dict = {"built_at": dt.datetime.now(JST).replace(microsecond=0).isoformat(), "asof": asof.isoformat(),
                 "cards": [], "pulse": {}}
    corps: set[str] = set()

    # ---------- ニュース ----------
    news = []
    if has("news.parquet"):
        news = con.execute(f"""select date, title, media, url, coalesce(themes,''), coalesce(corp_nos,''), lang
            from {pq('news.parquet')} where date <= ? and date >= ? order by date desc""", [asof, d(120)]).fetchall()
    latest_news = max((r[0] for r in news), default=None)
    out["pulse"]["news_latest_day"] = latest_news.isoformat() if latest_news else None
    out["pulse"]["news_day"] = sum(1 for r in news if r[0] == latest_news)
    out["pulse"]["news_week"] = sum(1 for r in news if r[0] > d(7))

    # 最新の見出し: 直近2日の和文。会社かテーマが付いたものを先に、媒体が偏らないように交互に
    recent = [r for r in news if r[6] == "ja" and latest_news and r[0] >= latest_news - dt.timedelta(days=1)]
    recent.sort(key=lambda r: (r[0], bool(r[5]) + bool(r[4])), reverse=True)
    by_media: dict[str, list] = defaultdict(list)
    for r in recent:
        by_media[r[2]].append(r)
    picked = []
    while len(picked) < 12 and any(by_media.values()):
        for m in list(by_media):
            if by_media[m]:
                picked.append(by_media[m].pop(0))
    picked.sort(key=lambda r: r[0], reverse=True)
    for r in picked:
        corps.update(c for c in r[5].split(",") if c)
    out["headlines"] = picked  # 後で整形

    # 海外（英語）
    overseas = [r for r in news if r[6] != "ja"][:6]
    out["overseas"] = [{"date": r[0].isoformat(), "title": r[1], "media": r[2], "url": r[3]} for r in overseas]

    # テーマの伸び: 業界紙の見出しに占める割合（直近7日 ÷ その前の12週）
    trade = [r for r in news if r[2] in TRADE_PAPERS and r[6] == "ja"]
    wk = [r for r in trade if r[0] > d(7)]
    base = [r for r in trade if d(91) < r[0] <= d(7)]
    rising_themes = []
    if wk and base:
        cw, cb = Counter(), Counter()
        for r in wk:
            cw.update(t for t in r[4].split(",") if t)
        for r in base:
            cb.update(t for t in r[4].split(",") if t)
        for tid, n in cw.items():
            if tid not in themes or tid in ("general", "overseas") or n < 4:
                continue
            ratio = (n / len(wk)) / ((cb[tid] + 2) / len(base))
            rising_themes.append({"id": tid, "name": themes[tid]["name"], "q": themes[tid]["query_words"][0] if themes[tid].get("query_words") else themes[tid]["name"],
                                  "week": n, "base_week": round(cb[tid] / 12, 1), "ratio": round(ratio, 2)})
        rising_themes.sort(key=lambda x: -x["ratio"])
    out["rising_themes"] = rising_themes[:6]

    # 言葉の伸び（テーマの言葉で見出しを数える。2文字の語は誤爆が多いので3文字以上か英字）
    rising_words = []
    if wk and base:
        words = sorted({w for t in themes.values() for w in t.get("query_words", []) if len(w) >= 3 or re.fullmatch(r"[A-Za-z]{2,}", w)})
        cw, cb = Counter(), Counter()
        for r in wk:
            cw.update(w for w in words if w in r[1])
        for r in base:
            cb.update(w for w in words if w in r[1])
        for w, n in cw.items():
            if n < 4:
                continue
            ratio = (n / len(wk)) / ((cb[w] + 3) / len(base))
            if ratio >= 1.5:
                rising_words.append({"word": w, "week": n, "base_week": round(cb[w] / 12, 1), "ratio": round(ratio, 2)})
        rising_words.sort(key=lambda x: -x["ratio"])
    out["rising_words"] = rising_words[:8]

    # ---------- プレスリリース ----------
    press = []
    if has("event_construction.parquet"):
        rows = con.execute(f"""select occurred_on, title, url, publisher, corp_no from {pq('event_construction.parquet')}
            where occurred_on <= ? and occurred_on >= ? order by occurred_on desc""", [asof, d(120)]).fetchall()
        latest_press = max((r[0] for r in rows), default=None)
        out["pulse"]["press_latest_day"] = latest_press.isoformat() if latest_press else None
        out["pulse"]["press_week"] = sum(1 for r in rows if r[0] > d(7))
        cand = [r for r in rows if r[0] > d(10) and (r[3] != "PR TIMES" or CONSTRUCTION.search(r[1] or ""))]
        cand.sort(key=lambda r: (r[0], not BORING.search(r[1] or ""), names.known(r[4])), reverse=True)
        seen = Counter()
        for r in cand:
            if BORING.search(r[1] or "") or seen[r[4]] >= 2:
                continue
            seen[r[4]] += 1
            press.append(r)
            corps.add(r[4])
            if len(press) >= 12:
                break
        press_rows = rows
    else:
        press_rows = []

    # ---------- 話題の会社（ニュース＋リリースの件数が、いつもの週より多い） ----------
    cnt_w, cnt_b = Counter(), Counter()
    for r in news:
        if r[6] != "ja":
            continue
        for c in {c for c in r[5].split(",") if c}:
            (cnt_w if r[0] > d(7) else cnt_b if r[0] > d(91) else Counter())[c] += 1
    for r in press_rows:
        (cnt_w if r[0] > d(7) else cnt_b if r[0] > d(91) else Counter())[r[4]] += 1
    rising_cos = []
    for c, n in cnt_w.items():
        if n < 3 or not names.known(c):
            continue
        b = cnt_b[c] / 12
        rising_cos.append({"corp_no": c, "week": n, "base_week": round(b, 1), "ratio": round(n / (b + 1), 2)})
    rising_cos.sort(key=lambda x: (-x["ratio"], -x["week"]))
    rising_cos = rising_cos[:8]
    for x in rising_cos:  # その会社のこの7日の見出し（何が起きているかが一目で分かるように）
        ex = [(r[0], r[1], r[3]) for r in news if r[0] > d(7) and r[6] == "ja" and x["corp_no"] in r[5].split(",")]
        ex += [(r[0], r[1], r[2]) for r in press_rows if r[0] > d(7) and r[4] == x["corp_no"] and not BORING.search(r[1] or "")]
        ex.sort(key=lambda e: e[0], reverse=True)
        x["examples"] = [{"date": e[0].isoformat(), "title": e[1], "url": e[2]} for e in ex[:3]]
    corps.update(x["corp_no"] for x in rising_cos)

    # ---------- 決算（最新の中間期・四半期。前年同期と比べて営業利益の増減額が大きい会社） ----------
    earn = None
    if has("financials_interim_construction.parquet"):
        known = list(names.short)
        con.execute("create or replace temp table k(corp_no varchar)")
        con.executemany("insert into k values (?)", [(c,) for c in known])
        f = pq("financials_interim_construction.parquet")
        # いちばん新しく、20社以上がそろった期
        per = con.execute(f"""select period_end, period_type, count(distinct corp_no) n from {f} join k using (corp_no)
            where metric='operating_income' and filed_on <= ? group by 1,2 having n >= 20 order by 1 desc limit 1""", [asof]).fetchone()
        if per:
            pe, pt, n = per
            rows = con.execute(f"""
                with m as (select corp_no, period_end, metric, value from {f} join k using (corp_no)
                    where period_type = ? and metric in ('operating_income','revenue') and filed_on <= ?)
                select a.corp_no, a.value, b.value, ra.value, rb.value
                from m a join m b on a.corp_no=b.corp_no and a.metric=b.metric and b.period_end = a.period_end - interval 1 year
                left join m ra on ra.corp_no=a.corp_no and ra.period_end=a.period_end and ra.metric='revenue'
                left join m rb on rb.corp_no=a.corp_no and rb.period_end=b.period_end and rb.metric='revenue'
                where a.metric='operating_income' and a.period_end = ?""", [pt, asof, pe]).fetchall()
            items = []
            for corp, now, prev, rv, rvp in rows:
                if prev is None or now is None:
                    continue
                items.append({"corp_no": corp, "now": now, "prev": prev, "diff": now - prev,
                              "yoy": (now - prev) / abs(prev) if prev else None, "rev": rv, "rev_prev": rvp})
            up = sorted([x for x in items if x["diff"] > 0], key=lambda x: -x["diff"])
            # 減益は「率」で大きい順（大手の小さな減益より、中堅の半減のほうが驚きがある）。前年同期30億円以上だけ
            down = sorted([x for x in items if x["diff"] < 0 and abs(x["prev"]) >= 3e9], key=lambda x: x["yoy"])
            label = {"P3": "第1四半期", "P6": "中間期", "P9": "第3四半期"}.get(pt, pt)
            earn = {"period_end": pe.isoformat(), "period_type": pt,
                    "label": f"{pe.year % 100}年{pe.month}月{label}", "companies": len(items),
                    "up_count": len(up), "down_count": sum(1 for x in items if x["diff"] < 0), "up": up[:5], "down": down[:5]}
            corps.update(x["corp_no"] for x in up[:5] + down[:5])

    # ---------- 国の公共工事の大型落札（直近60日の契約） ----------
    bids = []
    if has("tender_construction.parquet"):
        last = con.execute(f"select max(contract_date) from {pq('tender_construction.parquet')} where contract_date <= ?", [asof]).fetchone()[0]
        if last:
            rows = con.execute(f"""select contract_date, title, winner, winner_corp_no, contract_amount, bureau_name, pref, n_bidders, yotei
                from {pq('tender_construction.parquet')} where contract_date > ? and contract_date <= ? and contract_amount is not null
                order by contract_amount desc limit 5""", [last - dt.timedelta(days=60), last]).fetchall()
            for r in rows:
                bids.append({"date": r[0].isoformat(), "title": r[1], "winner": r[2], "corp_no": r[3], "amount": r[4],
                             "amount_label": oku(r[4]), "bureau": r[5], "pref": r[6], "bidders": r[7],
                             "rate": round(r[4] / r[8], 3) if r[8] else None})
                corps.add(r[3])
            out["bids_through"] = last.isoformat()

    # ---------- 処分（直近30日） ----------
    sanc = None
    if has("sanction_construction.parquet"):
        f = pq("sanction_construction.parquet")
        last = con.execute(f"select max(date) from {f} where date <= ?", [asof]).fetchone()[0]
        if last:
            rows = con.execute(f"""select date, name, corp_no, agency, action, kind, cause, source_url from {f}
                where date > ? and date <= ? order by date desc""", [last - dt.timedelta(days=30), last]).fetchall()
            heavy = [r for r in rows if r[4] in ("営業停止", "許可取消")]
            sanc = {"through": last.isoformat(), "count": len(rows), "heavy": len(heavy),
                    "by_action": dict(Counter((r[4] or r[5]) for r in rows).most_common()),
                    "items": [{"date": r[0].isoformat(), "name": r[1], "corp_no": r[2], "agency": r[3], "action": r[4] or r[5],
                               "cause": (r[6] or "")[:90], "url": r[7]} for r in rows[:5]]}

    # ---------- 物件（直近の受注・着工・計画） ----------
    projects = []
    if has("project_construction.parquet"):
        rows = con.execute(f"""select date, name, stage, pref, city, use, floors, height, owner, owner_corp_no, contractor, contractor_corp_no,
                designer, source, source_name, source_url, evidence
            from {pq('project_construction.parquet')} where date <= ? and date > ? order by date desc""", [asof, d(30)]).fetchall()
        out["pulse"]["projects_week"] = sum(1 for r in rows if r[0] > d(7))
        # 受注（誰が取ったか分かる）→ 条例の届出（階数・場所が分かる）→ 業界紙の見出しの順に混ぜる
        rank = {"受注": 0, "落札": 0, "着工": 1, "計画（届出）": 2, "計画": 3, "竣工": 2, "上棟": 2}
        rows = [r for r in rows if r[13] not in ("news", "press") or r[8] or r[10] or r[12]]
        rows.sort(key=lambda r: (r[0] > d(7), -rank.get(r[2], 4), bool(r[11] or r[9]), r[0]), reverse=True)
        for r in rows[:8]:
            projects.append({"date": r[0].isoformat(), "name": r[1], "stage": r[2], "place": " ".join(x for x in (r[3], r[4]) if x) or None,
                             "use": r[5], "floors": r[6], "height": r[7], "owner": r[8], "owner_corp_no": r[9],
                             "contractor": r[10], "contractor_corp_no": r[11], "designer": r[12],
                             "media": r[14], "url": r[15], "headline": r[16] if r[13] in ("news", "press") else None})
            corps.update(x for x in (r[9], r[11]) if x)

    # ---------- 人事（直近の発表） ----------
    jinji = []
    if has("jinji_construction.parquet"):
        rows = con.execute(f"""select corp_no, announced_on, doc_title, url, count(*) n, min(effective_on)
            from {pq('jinji_construction.parquet')} where announced_on <= ? and announced_on > ?
            group by all order by announced_on desc limit 5""", [asof, d(60)]).fetchall()
        for r in rows:
            jinji.append({"corp_no": r[0], "date": r[1].isoformat(), "title": r[2], "url": r[3], "people": r[4],
                          "effective": r[5].isoformat() if r[5] else None})
            corps.add(r[0])

    # ---------- 名前を付けて整形 ----------
    names.load(corps)
    nm = names.name

    def co(corp):
        n = nm(corp)
        return {"corp_no": corp, "name": n, "known": names.known(corp)} if n else None

    out["headlines"] = [{"date": r[0].isoformat(), "title": r[1], "media": r[2], "url": r[3],
                         "themes": [themes[t]["name"] for t in r[4].split(",") if t in themes and t != "general"][:2],
                         "companies": [c for c in (co(x) for x in r[5].split(",") if x) if c and c["known"]][:2]} for r in out["headlines"]]
    out["press"] = [{"date": r[0].isoformat(), "title": r[1], "url": r[2], "media": r[3], "company": co(r[4])} for r in press]
    out["rising_companies"] = [{**x, "name": nm(x["corp_no"])} for x in rising_cos if nm(x["corp_no"])]
    for b in bids:
        b["company"] = co(b["corp_no"])
    out["bids"] = bids
    out["sanctions"] = sanc
    for p in projects:
        p["contractor_name"] = nm(p["contractor_corp_no"]) or p["contractor"]
        p["owner_name"] = nm(p["owner_corp_no"]) or p["owner"]
    out["projects"] = projects
    for j in jinji:
        j["company"] = co(j["corp_no"])
    out["jinji"] = jinji
    if earn:
        for side in ("up", "down"):
            earn[side] = [{"corp_no": x["corp_no"], "name": nm(x["corp_no"]), "now": x["now"], "prev": x["prev"],
                           "now_label": oku(x["now"]), "prev_label": oku(x["prev"]), "diff_label": oku(x["diff"]),
                           "yoy": round(x["yoy"], 3) if x["yoy"] is not None else None,
                           "rev_label": oku(x["rev"]), "rev_yoy": round((x["rev"] - x["rev_prev"]) / abs(x["rev_prev"]), 3) if x["rev"] and x["rev_prev"] else None}
                          for x in earn[side] if nm(x["corp_no"])]
    out["earnings"] = earn

    # ---------- 数字のヘッドライン（カード）。押すと検索窓にその質問が入る ----------
    cards = []
    if earn and earn["up"]:
        x = earn["up"][0]
        cards.append({"kind": "earnings", "tone": "up", "eyebrow": f"決算 {earn['label']}",
                      "big": x["now_label"], "unit": "営業利益",
                      "title": f"{x['name']}、営業利益が前年同期の{x['prev_label']}から{x['now_label']}へ",
                      "sub": f"前年同期比 {pct(x['yoy'])}（{x['diff_label']}増）。{earn['companies']}社中 増益{earn['up_count']}社・減益{earn['down_count']}社",
                      "q": f"{x['name']}の決算"})
    if out["rising_companies"]:
        x = out["rising_companies"][0]
        cards.append({"kind": "company", "tone": "hot", "eyebrow": "今週いちばん話題の会社",
                      "big": f"{x['week']}", "unit": "件",
                      "title": f"{x['name']}の記事・発表が急増",
                      "sub": f"この7日で{x['week']}件（いつもは週{x['base_week']}件）" + (f"。{x['examples'][0]['title'][:40]}" if x.get("examples") else ""),
                      "q": f"{x['name']}のニュース"})
    if rising_themes:
        x = rising_themes[0]
        cards.append({"kind": "theme", "tone": "hot", "eyebrow": "伸びているテーマ",
                      "big": f"×{x['ratio']:.1f}", "unit": "",
                      "title": f"「{x['name']}」の見出しがいつもの{x['ratio']:.1f}倍",
                      "sub": f"業界紙の見出しに占める割合で比較。この7日{x['week']}件（いつもは週{x['base_week']}件）",
                      "q": x["q"]})
    if bids:
        x = bids[0]
        who = (x["company"] or {}).get("name") or x["winner"]
        cards.append({"kind": "bid", "tone": "neutral", "eyebrow": "国の工事 直近60日で最大の落札",
                      "big": x["amount_label"], "unit": "",
                      "title": f"{who}が「{x['title']}」",
                      "sub": f"{x['bureau']}・{x['date'][5:].replace('-', '/')}契約・{x['bidders']}者応札" + (f"・落札率{x['rate'] * 100:.1f}%" if x.get("rate") else ""),
                      "q": f"{who}の入札" if x["company"] else x["title"][:20]})
    if sanc and sanc["count"]:
        cards.append({"kind": "sanction", "tone": "down", "eyebrow": f"行政処分（{sanc['through'][5:].replace('-', '/')}までの30日）",
                      "big": f"{sanc['count']}", "unit": "件",
                      "title": f"うち営業停止・許可取消が{sanc['heavy']}件",
                      "sub": "最新: " + "、".join(f"{s['name']}（{s['agency']}・{s['action']}）" for s in sanc["items"][:2]),
                      "q": "行政処分"})
    drops = sorted([x for x in (earn or {}).get("down", []) if x["yoy"] is not None and abs(x["prev"]) >= 3e9], key=lambda x: x["yoy"])
    if drops:
        x = drops[0]
        cards.append({"kind": "earnings", "tone": "down", "eyebrow": f"決算 {earn['label']}",
                      "big": x["now_label"], "unit": "営業利益",
                      "title": f"{x['name']}、営業利益が前年同期の{x['prev_label']}から減少",
                      "sub": f"前年同期比 {pct(x['yoy'])}（{x['diff_label'].lstrip('-')}減）",
                      "q": f"{x['name']}の決算"})
    out["cards"] = cards
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", help="この日までのデータで作る（既定: 今日 JST）")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    asof = dt.date.fromisoformat(a.asof) if a.asof else jst_today()
    b = build(asof)
    Path(a.out).write_text(json.dumps(b, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"brief: cards={len(b['cards'])} headlines={len(b['headlines'])} press={len(b['press'])} -> {a.out}")


if __name__ == "__main__":
    main()
