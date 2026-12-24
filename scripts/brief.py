"""「今日の建設業」（public/data/brief.json。検索窓に「今日の建設業」と入れると開く）と、
トップページの収録件数（public/data/counts.json）を作る。

開いた瞬間に「おっ」と思えるように、手元の Parquet から次を集める:
- 数字のヘッドライン（決算の伸び・急に話題になった会社/テーマ・大型落札・処分）
- 最新ニュース・プレスリリース・海外・人事・物件・処分の短い一覧
- 同じものを業界ごと（スーパーゼネコン・売上1000億円以上のゼネコン・ハウスメーカー・プラント・サブコン・その他）にも作る。
  業界タブを押すと、その業界の版に切り替わる。

ネットには出ない。公開（pages.yml）のたびに作り直すので、データ更新が画面にそのまま出る。
使い方: python scripts/brief.py [--asof 2026-12-15]
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import re
import sys
from collections import Counter
from pathlib import Path

import duckdb

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import JINJI_TITLE  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
OUT = DATA / "brief.json"
JST = dt.timezone(dt.timedelta(hours=9))

# 業界紙（毎日ほぼ同じ量が入る）。テーマ・言葉の伸びはこの2紙の中での割合で測る（収集元が増えた影響を受けないように）
TRADE_PAPERS = ("建設通信新聞", "日刊建設工業新聞")
# 各社サイトの IR の定型文。トップに出しても驚きがないので出さない
BORING = re.compile(r"自己株式|株主|定款|有価証券報告書|コーポレート・?ガバナンス|決算公告|内部統制|株式報酬|譲渡制限|定時株主|招集|臨時報告書|ハラスメント|個人情報|サイトメンテナンス|休業のお知らせ|年末年始")
# PR TIMES は建設と無関係な発表も多い。建設の言葉を含むものだけ出す
CONSTRUCTION = re.compile(r"建設|建築|施工|工事|住宅|ハウス|ゼネコン|設計|BIM|CIM|現場|職人|土木|不動産|マンション|リフォーム|リノベ|解体|改修|竣工|着工|設備|工務店|インフラ|プラント|木造|耐震|断熱|i-Construction|ドローン|測量")

# トップの業界タブ。categories は ontology の業界区分、themes はニュースのテーマ（会社が付いていない記事も拾う）
# min_revenue: 最新の通期売上高がこれ以上の会社だけ（売上が取れない会社は区分 keep_if_unknown にあれば残す）
SEGMENTS = [
    {"id": "super", "name": "スーパーゼネコン", "categories": ["super_general"], "themes": ["super_general"]},
    {"id": "general", "name": "ゼネコン（売上1000億円以上）", "short": "ゼネコン1000億+",
     "categories": ["semi_major_general", "mid_general", "regional_general", "marine", "road"], "exclude": ["super_general"],
     "min_revenue": 1e11, "keep_if_unknown": ["semi_major_general"], "themes": []},
    {"id": "house", "name": "ハウスメーカー", "categories": ["house_maker", "power_builder"], "themes": ["house_maker"]},
    {"id": "plant", "name": "プラント・エンジニアリング", "short": "プラント", "categories": ["plant"], "themes": ["plant"]},
    {"id": "subcon", "name": "サブコン（設備工事）", "short": "サブコン", "categories": ["subcon", "telecom_construction"], "themes": ["subcon"]},
    {"id": "other", "graph": ["road"], "name": "その他（道路・橋梁・基礎・マリコン・中小ゼネコン・工務店など）", "short": "その他", "categories": None, "themes": ["koumuten"]},
]


def jst_today() -> dt.date:
    return dt.datetime.now(JST).date()


def oku(v: float | None) -> str | None:
    """円 → 「880億円」「3.5億円」「1.2兆円」"""
    if v is None:
        return None
    a = abs(v)
    if a >= 1e12:
        return f"{v / 1e12:.2f}".rstrip("0").rstrip(".") + "兆円"
    if a >= 1e10:
        return f"{v / 1e8:,.0f}億円"
    if a >= 1e8:
        return f"{v / 1e8:.1f}".rstrip("0").rstrip(".") + "億円"
    return f"{v / 1e4:,.0f}万円"


def pct(x: float) -> str:
    return f"{'+' if x >= 0 else ''}{x * 100:.0f}%"


class Data:
    """必要な Parquet を一度だけ読んで持つ"""

    def __init__(self, asof: dt.date):
        self.asof = asof
        self.con = con = duckdb.connect()
        self.onto = json.loads((DATA / "ontology.json").read_text(encoding="utf-8"))
        self.themes = {t["id"]: t for t in self.onto.get("themes", [])}
        self.short = {c["corp_no"]: c["short"] for c in self.onto.get("companies", [])}
        self.cats = {c["corp_no"]: set(c.get("categories", [])) for c in self.onto.get("companies", [])}
        self.full: dict[str, str] = {}
        d = self.d

        def q(f, sql, args=()):
            if not (DATA / f).exists():
                return []
            return con.execute(sql.replace("{f}", f"'{DATA / f}'"), list(args)).fetchall()

        # ニュース: (date, title, media, url, themes[], corps[], lang)
        self.news = [(r[0], r[1], r[2], r[3], [t for t in r[4].split(",") if t], [c for c in r[5].split(",") if c], r[6]) for r in
                     q("news.parquet", "select date, title, media, url, coalesce(themes,''), coalesce(corp_nos,''), lang from {f} where date <= ? and date >= ? order by date desc", [asof, d(120)])]
        # 各社の発表: (date, title, url, publisher, corp)
        self.press = q("event_construction.parquet", "select occurred_on, title, url, publisher, corp_no from {f} where occurred_on <= ? and occurred_on >= ? order by occurred_on desc", [asof, d(120)])
        self.revenue = dict(q("financials_construction.parquet", "select corp_no, arg_max(value, period_end) from {f} where metric='revenue' group by 1"))
        self.tender_last = (q("tender_construction.parquet", "select max(contract_date) from {f} where contract_date <= ?", [asof]) or [[None]])[0][0]
        last = self.tender_last or asof
        self.tenders = q("tender_construction.parquet", """select contract_date, title, winner, winner_corp_no, contract_amount, bureau_name, pref, n_bidders, yotei
            from {f} where contract_date > ? and contract_date <= ? and contract_amount is not null order by contract_amount desc""", [last - dt.timedelta(days=60), last])
        self.sanc_last = (q("sanction_construction.parquet", "select max(date) from {f} where date <= ?", [asof]) or [[None]])[0][0]
        last = self.sanc_last or asof
        self.sanctions = q("sanction_construction.parquet", "select date, name, corp_no, agency, action, kind, cause, source_url from {f} where date > ? and date <= ? order by date desc",
                           [last - dt.timedelta(days=30), last])
        self.projects = q("project_construction.parquet", """select date, name, stage, pref, city, use, floors, height, owner, owner_corp_no, contractor, contractor_corp_no,
                designer, source, source_name, source_url, evidence, designer_corp_no from {f} where date <= ? and date > ? order by date desc""", [asof, d(90)])
        self.jinji = q("event_construction.parquet", f"""select corp_no, occurred_on, title, url from {{f}}
            where occurred_on <= ? and occurred_on > ? and corp_no is not null and regexp_matches(title, '{JINJI_TITLE}')
            order by occurred_on desc""", [asof, d(120)])
        self.interim = q("financials_interim_construction.parquet", "select corp_no, period_end, period_type, metric, value from {f} where metric in ('operating_income','revenue') and filed_on <= ?", [asof])
        # 入札で競り合った組（直近1年。辞書の会社どうし）: (a, b, 回数, aの落札, bの落札)
        known = ",".join(f"'{c}'" for c in self.short) or "''"
        self.rivals = q("bidder_construction.parquet", f"""with b as (select b.tender_id, b.corp_no, b.won from {{f}} b
                join '{DATA / 'tender_construction.parquet'}' t using (tender_id)
                where t.contract_date > ? and t.contract_date <= ? and b.corp_no in ({known}))
            select x.corp_no, y.corp_no, count(*) n, sum(x.won::int), sum(y.won::int) from b x join b y
            on x.tender_id = y.tender_id and x.corp_no < y.corp_no group by 1, 2 order by n desc limit 400""", [d(365), asof])
        # 社長・会長の交代（有報を前の期と比べた変化。直近1年）
        self.top_changes = q("officer_change_construction.parquet", """select corp_no, period, change, name, title_before, title_after from {f}
            where period >= ? and change <> '退任' and regexp_matches(coalesce(title_after, ''), '社長|会長')
              and not regexp_matches(coalesce(title_before, ''), '社長|会長')
            order by period desc""", [d(365).strftime("%Y-%m")])
        # 国（Gビズインフォ。scripts/gbiz.py）: 表彰（日付のあるもの）・国との大きな契約（直近90日）・DX認定
        self.gov_awards = q("gbiz_commendation_construction.parquet", """select date, corp_no, title, agency, target from {f}
            where date is not null and date <= ? and date > ? and not gone order by date desc""", [asof, d(365 * 3)])
        self.gov_contracts = q("gbiz_procurement_construction.parquet", """select date, corp_no, title, agency, amount from {f}
            where date > ? and date <= ? and amount is not null and not gone order by amount desc limit 500""", [d(90), asof])
        self.gov_dx = q("gbiz_certification_construction.parquet", "select date, corp_no from {f} where title like '%ＤＸ%' and date <= ? order by date desc", [asof])
        self._members: dict[str, set[str]] = {}

    def d(self, n: int) -> dt.date:
        return self.asof - dt.timedelta(days=n)

    def load_names(self, corps):
        need = [c for c in corps if c and c not in self.short and c not in self.full]
        if not need:
            return
        self.con.execute("create or replace temp table need(corp_no varchar)")
        self.con.executemany("insert into need values (?)", [(c,) for c in need])
        for corp, name in self.con.execute(f"select corp_no, name from '{DATA / 'companies_construction.parquet'}' join need using (corp_no)").fetchall():
            self.full[corp] = name

    def name(self, corp):
        if not corp:
            return None
        if corp in self.short:
            return self.short[corp]
        n = self.full.get(corp)
        return (re.sub(r"株式会社|有限会社|合同会社|\(株\)|（株）", "", n).strip() or n) if n else None

    def co(self, corp):
        n = self.name(corp)
        return {"corp_no": corp, "name": n, "known": corp in self.short} if n else None

    def members(self, seg: dict | None) -> set[str] | None:
        """業界タブの会社（法人番号の集合）。None は全体"""
        if seg is None:
            return None
        if seg["id"] in self._members:
            return self._members[seg["id"]]
        if seg["categories"] is None:  # その他 = 辞書の会社のうち、ほかのタブに入らない会社
            taken = set().union(*(self.members(s) for s in SEGMENTS if s["categories"] is not None))
            out = {c for c in self.short if c not in taken}
        else:
            out = set()
            for c, cats in self.cats.items():
                if not cats & set(seg["categories"]) or cats & set(seg.get("exclude", [])):
                    continue
                if seg.get("min_revenue"):
                    rv = self.revenue.get(c)
                    if rv is None and not cats & set(seg.get("keep_if_unknown", [])):
                        continue
                    if rv is not None and rv < seg["min_revenue"]:
                        continue
                out.add(c)
        self._members[seg["id"]] = out
        return out


def section(D: Data, seg: dict | None) -> dict:
    """全体（seg=None）か業界タブ1つ分の中身"""
    d = D.d
    mem = D.members(seg)
    themes = D.themes
    seg_themes = set(seg["themes"]) if seg else set()

    def inseg(c):
        return mem is None or c in mem

    corps: set[str] = set()
    out: dict = {}

    # ---------- ニュース ----------
    news = [r for r in D.news if r[6] == "ja" and (mem is None or any(c in mem for c in r[5]) or bool(seg_themes & set(r[4])))]
    latest = max((r[0] for r in D.news), default=None)
    if seg is None:
        out["pulse"] = {"news_latest_day": latest.isoformat() if latest else None,
                        "news_day": sum(1 for r in D.news if r[0] == latest), "news_week": sum(1 for r in D.news if r[0] > d(7)),
                        "press_latest_day": max((r[0] for r in D.press), default=D.asof).isoformat(),
                        "press_week": sum(1 for r in D.press if r[0] > d(7)),
                        "projects_week": sum(1 for r in D.projects if r[0] > d(7))}
        recent = [r for r in news if latest and r[0] >= latest - dt.timedelta(days=1)]
    else:
        recent = [r for r in news if r[0] > d(14)]
        out["pulse"] = {"news_latest_day": latest.isoformat() if latest else None, "news_week": sum(1 for r in news if r[0] > d(7)),
                        "press_week": sum(1 for r in D.press if r[0] > d(7) and inseg(r[4])), "members": len(mem)}
    # 会社・テーマが付いたものを先に、媒体が偏らないように交互に取る
    recent.sort(key=lambda r: (r[0], bool(r[5]) + bool(r[4])), reverse=True)
    by_media: dict[str, list] = {}
    for r in recent:
        by_media.setdefault(r[2], []).append(r)
    picked = []
    while len(picked) < 12 and any(by_media.values()):
        for m in by_media:
            if by_media[m] and len(picked) < 12:
                picked.append(by_media[m].pop(0))
    picked.sort(key=lambda r: r[0], reverse=True)
    for r in picked:
        corps.update(r[5])

    # 海外（英語）は全体だけ
    if seg is None:
        out["overseas"] = [{"date": r[0].isoformat(), "title": r[1], "media": r[2], "url": r[3]} for r in D.news if r[6] != "ja"][:6]

    # テーマ・言葉の伸び（全体だけ）: 業界紙の見出しに占める割合（直近7日 ÷ その前の12週）
    rising_themes = []
    if seg is None:
        rising_words = []
        trade = [r for r in D.news if r[2] in TRADE_PAPERS and r[6] == "ja"]
        wk = [r for r in trade if r[0] > d(7)]
        base = [r for r in trade if d(91) < r[0] <= d(7)]
        if wk and base:
            cw, cb = Counter(t for r in wk for t in r[4]), Counter(t for r in base for t in r[4])
            for tid, n in cw.items():
                if tid not in themes or tid in ("general", "overseas") or n < 4:
                    continue
                rising_themes.append({"id": tid, "name": themes[tid]["name"], "q": (themes[tid].get("query_words") or [themes[tid]["name"]])[0],
                                      "week": n, "base_week": round(cb[tid] / 12, 1), "ratio": round((n / len(wk)) / ((cb[tid] + 2) / len(base)), 2)})
            rising_themes.sort(key=lambda x: -x["ratio"])
            words = sorted({w for t in themes.values() for w in t.get("query_words", []) if len(w) >= 3 or re.fullmatch(r"[A-Za-z]{2,}", w)})
            cw = Counter(w for r in wk for w in words if w in r[1])
            cb = Counter(w for r in base for w in words if w in r[1])
            for w, n in cw.items():
                ratio = (n / len(wk)) / ((cb[w] + 3) / len(base))
                if n >= 4 and ratio >= 1.5:
                    rising_words.append({"word": w, "week": n, "base_week": round(cb[w] / 12, 1), "ratio": round(ratio, 2)})
            rising_words.sort(key=lambda x: -x["ratio"])
        out["rising_themes"] = rising_themes[:6]
        # テーマごとの週の見出し数（直近12週。業界紙の見出しに占める千分率）。トップの「テーマで俯瞰」に使う
        trend = []
        for tid, t in themes.items():
            if tid in ("general",):
                continue
            weeks = []
            for w in range(11, -1, -1):
                lo, hi = d(7 * (w + 1)), d(7 * w)
                rs = [r for r in trade if lo < r[0] <= hi]
                weeks.append(round(1000 * sum(1 for r in rs if tid in r[4]) / len(rs), 1) if rs else 0)
            wk_n = sum(1 for r in D.news if r[0] > d(7) and tid in r[4])
            rt = next((x["ratio"] for x in rising_themes if x["id"] == tid), None)
            trend.append({"id": tid, "name": t["name"], "q": (t.get("query_words") or [t["name"]])[0], "week": wk_n, "ratio": rt, "weeks": weeks})
        trend.sort(key=lambda x: -(x["ratio"] or 0))
        out["theme_trend"] = trend
        out["rising_words"] = rising_words[:8]

    # ---------- 各社の発表 ----------
    days = 10 if seg is None else 45
    cand = [r for r in D.press if r[0] > d(days) and inseg(r[4]) and (r[3] != "PR TIMES" or CONSTRUCTION.search(r[1] or ""))
            and not BORING.search(r[1] or "")]
    cand.sort(key=lambda r: (r[0], r[4] in D.short), reverse=True)
    press, seen = [], Counter()
    for r in cand:
        if seen[r[4]] >= 2:
            continue
        seen[r[4]] += 1
        press.append(r)
        corps.add(r[4])
        if len(press) >= 12:
            break

    # ---------- 話題の会社（ニュース＋発表の件数が、いつもの週より多い） ----------
    cnt_w, cnt_b = Counter(), Counter()
    for r in D.news:
        if r[6] != "ja":
            continue
        for c in set(r[5]):
            if r[0] > d(7):
                cnt_w[c] += 1
            elif r[0] > d(91):
                cnt_b[c] += 1
    for r in D.press:
        if r[0] > d(7):
            cnt_w[r[4]] += 1
        elif r[0] > d(91):
            cnt_b[r[4]] += 1
    rising = []
    for c, n in cnt_w.items():
        if n < (3 if seg is None else 1) or c not in D.short or not inseg(c):
            continue
        b = cnt_b[c] / 12
        rising.append({"corp_no": c, "week": n, "base_week": round(b, 1), "ratio": round(n / (b + 1), 2)})
    rising.sort(key=lambda x: (-x["ratio"], -x["week"]))
    rising = rising[:8]
    for x in rising:  # その会社のこの7日の見出し（何が起きているかが一目で分かるように）
        ex = [(r[0], r[1], r[3]) for r in D.news if r[0] > d(7) and r[6] == "ja" and x["corp_no"] in r[5]]
        ex += [(r[0], r[1], r[2]) for r in D.press if r[0] > d(7) and r[4] == x["corp_no"] and not BORING.search(r[1] or "")]
        ex.sort(key=lambda e: e[0], reverse=True)
        x["examples"] = [{"date": e[0].isoformat(), "title": e[1], "url": e[2]} for e in ex[:3]]

    # ---------- 決算（最新の中間期・四半期。前年同期と比べた営業利益） ----------
    earn = None
    known = set(D.short) if mem is None else mem
    rows = [r for r in D.interim if r[0] in known]
    per_n = Counter((r[1], r[2]) for r in rows if r[3] == "operating_income")
    # 全体は20社以上そろったいちばん新しい期。業界タブは決算期がばらばら（ハウスメーカーは12月・1月決算も多い）なので、
    # 3社以上そろった期のうち、いちばん新しい期から4か月以内で社数が最も多い期
    if mem is None:
        pers = sorted([k for k, n in per_n.items() if n >= 20], reverse=True)
    else:
        ok = [k for k, n in per_n.items() if n >= 3]
        newest = max((k[0] for k in ok), default=None)
        pers = sorted([k for k in ok if (newest - k[0]).days <= 120], key=lambda k: (per_n[k], k[0]), reverse=True) if ok else []
    if pers:
        pe, pt = pers[0]
        pp = pe.replace(year=pe.year - 1, day=28) if (pe.month == 2 and pe.day == 29) else pe.replace(year=pe.year - 1)
        v = {(r[0], r[1], r[3]): r[4] for r in rows if r[2] == pt}
        items = []
        for (c, p, m), now in v.items():
            if p != pe or m != "operating_income":
                continue
            prev = v.get((c, pp, "operating_income"))
            if prev is None or now is None:
                continue
            rv, rvp = v.get((c, pe, "revenue")), v.get((c, pp, "revenue"))
            items.append({"corp_no": c, "now": now, "prev": prev, "diff": now - prev, "yoy": (now - prev) / abs(prev) if prev else None, "rev": rv, "rev_prev": rvp})
        up = sorted([x for x in items if x["diff"] > 0], key=lambda x: -x["diff"])
        # 減益は「率」で大きい順（大手の小さな減益より、中堅の半減のほうが驚きがある）。前年同期30億円以上だけ（業界タブは10億円以上）
        floor = 3e9 if mem is None else 1e9
        down = sorted([x for x in items if x["diff"] < 0 and abs(x["prev"]) >= floor], key=lambda x: x["yoy"])
        label = {"P3": "第1四半期", "P6": "中間期", "P9": "第3四半期"}.get(pt, pt)

        def fmt(x):
            return {"corp_no": x["corp_no"], "name": D.name(x["corp_no"]), "now": x["now"], "prev": x["prev"],
                    "now_label": oku(x["now"]), "prev_label": oku(x["prev"]), "diff_label": oku(x["diff"]),
                    "yoy": round(x["yoy"], 3) if x["yoy"] is not None else None, "rev_label": oku(x["rev"]),
                    "rev_yoy": round((x["rev"] - x["rev_prev"]) / abs(x["rev_prev"]), 3) if x["rev"] and x["rev_prev"] else None}
        earn = {"period_end": pe.isoformat(), "period_type": pt, "label": f"{pe.year % 100}年{pe.month}月{label}", "companies": len(items),
                "up_count": len(up), "down_count": sum(1 for x in items if x["diff"] < 0), "up": [fmt(x) for x in up[:5]], "down": [fmt(x) for x in down[:5]]}

    # ---------- 国の公共工事の大型落札（直近60日の契約） ----------
    bids = []
    for r in D.tenders:
        if not inseg(r[3]):
            continue
        bids.append({"date": r[0].isoformat(), "title": r[1], "winner": r[2], "corp_no": r[3], "amount": r[4], "amount_label": oku(r[4]),
                     "bureau": r[5], "pref": r[6], "bidders": r[7], "rate": round(r[4] / r[8], 3) if r[8] else None})
        corps.add(r[3])
        if len(bids) >= 5:
            break

    # ---------- 処分（全体は直近30日。業界タブはその業界の会社だけ） ----------
    sanc = None
    srows = [r for r in D.sanctions if inseg(r[2])]
    if D.sanc_last and srows:
        heavy = [r for r in srows if r[4] in ("営業停止", "許可取消")]
        sanc = {"through": D.sanc_last.isoformat(), "count": len(srows), "heavy": len(heavy), "by_action": dict(Counter((r[4] or r[5]) for r in srows).most_common()),
                "items": [{"date": r[0].isoformat(), "name": r[1], "corp_no": r[2], "agency": r[3], "action": r[4] or r[5], "cause": (r[6] or "")[:90], "url": r[7]} for r in srows[:5]]}

    # ---------- 物件（受注・着工・計画。業界タブは施工・施主・設計がその業界の会社） ----------
    prow = [r for r in D.projects if (r[13] not in ("news", "press") or r[8] or r[10] or r[12])
            and (mem is None or any(c in mem for c in (r[9], r[11], r[17]) if c))]
    rank = {"受注": 0, "落札": 0, "着工": 1, "計画（届出）": 2, "計画": 3, "竣工": 2, "上棟": 2}
    prow.sort(key=lambda r: (r[0] > d(7 if mem is None else 30), -rank.get(r[2], 4), bool(r[11] or r[9]), r[0]), reverse=True)
    projects = []
    for r in prow[:8]:
        projects.append({"date": r[0].isoformat(), "name": r[1], "stage": r[2], "place": " ".join(x for x in (r[3], r[4]) if x) or None,
                         "use": r[5], "floors": r[6], "height": r[7], "owner": r[8], "owner_corp_no": r[9], "contractor": r[10], "contractor_corp_no": r[11],
                         "designer": r[12], "media": r[14], "url": r[15], "headline": r[16] if r[13] in ("news", "press") else None})
        corps.update(x for x in (r[9], r[11]) if x)

    # ---------- 人事（直近の発表） ----------
    jinji = []
    for r in D.jinji:
        if r[1] <= d(60 if mem is None else 120) or not inseg(r[0]):
            continue
        jinji.append({"corp_no": r[0], "date": r[1].isoformat(), "title": r[2], "url": r[3]})
        corps.add(r[0])
        if len(jinji) >= 5:
            break

    # ---------- 入札で競り合う会社・トップの交代 ----------
    rivals = [{"a": a, "b": b, "n": n, "a_won": aw, "b_won": bw} for a, b, n, aw, bw in D.rivals if mem is None or a in mem or b in mem][:6]
    is_top = re.compile(r"(?<![支副所店部])社長|会長")
    tops = [{"corp_no": r[0], "period": r[1], "name": r[3], "title": r[5], "before": r[4]} for r in D.top_changes
            if inseg(r[0]) and r[0] in D.short and is_top.search(r[5] or "") and not is_top.search(r[4] or "")][:6]

    # ---------- 国（Gビズインフォ）: 表彰・国との大きな契約・DX認定 ----------
    # 建設関連の会社には IT・電機の大手も入る（電気通信工事の許可など）ので、工事らしい名前のものを出す
    works = re.compile(r"工事|建設|建築|解体|施工|補修|舗装|浚渫|除染|新築|顕彰")
    not_works = re.compile(r"システム|ハードウェア|ソフトウェア|賃貸借|保守")
    aw = [r for r in D.gov_awards if inseg(r[1]) and works.search(r[2] or "")][:4]
    ct = [r for r in D.gov_contracts if inseg(r[1]) and works.search(r[2] or "") and not not_works.search(r[2] or "")][:4]
    dx = [r for r in D.gov_dx if inseg(r[1])]
    dx_last = dx[0][0] if dx else None
    gov = None
    if aw or ct or dx:
        gov = {"awards": [{"date": r[0].isoformat(), "corp_no": r[1], "title": r[2], "agency": r[3], "target": r[4]} for r in aw],
               "contracts": [{"date": r[0].isoformat(), "corp_no": r[1], "title": r[2], "agency": r[3], "amount_label": oku(r[4])} for r in ct],
               "dx_total": len({r[1] for r in dx}), "dx_last": dx_last.isoformat() if dx_last else None,
               "dx_new": [r[1] for r in dx if r[0] == dx_last][:6]}
        corps.update([r[1] for r in aw] + [r[1] for r in ct] + gov["dx_new"])

    # ---------- 名前を付けて整形 ----------
    D.load_names(corps)
    out["rivals"] = [{**x, "a_name": D.name(x["a"]), "b_name": D.name(x["b"])} for x in rivals]
    out["top_changes"] = [{**x, "company": D.name(x["corp_no"])} for x in tops]
    out["headlines"] = [{"date": r[0].isoformat(), "title": r[1], "media": r[2], "url": r[3],
                         "themes": [themes[t]["name"] for t in r[4] if t in themes and t != "general"][:2],
                         "companies": [c for c in (D.co(x) for x in r[5]) if c and c["known"]][:2]} for r in picked]
    out["press"] = [{"date": r[0].isoformat(), "title": r[1], "url": r[2], "media": r[3], "company": D.co(r[4])} for r in press]
    out["rising_companies"] = [{**x, "name": D.name(x["corp_no"])} for x in rising if D.name(x["corp_no"])]
    for b in bids:
        b["company"] = D.co(b["corp_no"])
    out["bids"] = bids
    out["bids_through"] = D.tender_last.isoformat() if D.tender_last else None
    out["sanctions"] = sanc
    for p in projects:
        p["contractor_name"] = D.name(p["contractor_corp_no"]) or p["contractor"]
        p["owner_name"] = D.name(p["owner_corp_no"]) or p["owner"]
    out["projects"] = projects
    for j in jinji:
        j["company"] = D.co(j["corp_no"])
    out["jinji"] = jinji
    out["earnings"] = earn
    if gov:
        for x in gov["awards"] + gov["contracts"]:
            x["company"] = D.co(x["corp_no"])
        gov["dx_new"] = [c for c in (D.co(x) for x in gov["dx_new"]) if c]
    out["gov"] = gov
    if mem is not None:
        # タブの顔ぶれ（この7日のニュース・発表が多い順。押すとその会社）
        out["members"] = sorted([{"corp_no": c, "name": D.name(c), "week": cnt_w[c]} for c in mem if D.name(c)], key=lambda x: (-x["week"], x["name"]))

    # ---------- 数字のヘッドライン（カード）。押すと検索窓にその質問が入る ----------
    cards = []
    if earn and earn["up"]:
        x = earn["up"][0]
        cards.append({"kind": "earnings", "tone": "up", "eyebrow": f"決算 {earn['label']}", "big": x["now_label"], "unit": "営業利益",
                      "title": f"{x['name']}、営業利益が前年同期の{x['prev_label']}から{x['now_label']}へ",
                      "sub": f"前年同期比 {pct(x['yoy'])}（{x['diff_label']}増）。{earn['companies']}社中 増益{earn['up_count']}社・減益{earn['down_count']}社",
                      "q": f"{x['name']}の決算"})
    if out["rising_companies"]:
        x = out["rising_companies"][0]
        cards.append({"kind": "company", "tone": "hot", "eyebrow": "今週いちばん話題の会社", "big": f"{x['week']}", "unit": "件",
                      "title": f"{x['name']}の記事・発表が{'急増' if x['ratio'] >= 2 else '最多'}",
                      "sub": f"この7日で{x['week']}件（いつもは週{x['base_week']}件）" + (f"。{x['examples'][0]['title'][:40]}" if x.get("examples") else ""),
                      "q": f"{x['name']}のニュース"})
    if rising_themes:
        x = rising_themes[0]
        cards.append({"kind": "theme", "tone": "hot", "eyebrow": "伸びているテーマ", "big": f"×{x['ratio']:.1f}", "unit": "",
                      "title": f"「{x['name']}」の見出しがいつもの{x['ratio']:.1f}倍",
                      "sub": f"業界紙の見出しに占める割合で比較。この7日{x['week']}件（いつもは週{x['base_week']}件）", "q": x["q"]})
    if bids:
        x = bids[0]
        who = (x["company"] or {}).get("name") or x["winner"]
        cards.append({"kind": "bid", "tone": "neutral", "eyebrow": "国の工事 直近60日で最大の落札", "big": x["amount_label"], "unit": "",
                      "title": f"{who}が「{x['title']}」",
                      "sub": f"{x['bureau']}・{x['date'][5:].replace('-', '/')}契約・{x['bidders']}者応札" + (f"・落札率{x['rate'] * 100:.1f}%" if x.get("rate") else ""),
                      "q": f"{who}の入札" if x["company"] else x["title"][:20]})
    if sanc and sanc["count"] and mem is None:
        cards.append({"kind": "sanction", "tone": "down", "eyebrow": f"行政処分（{sanc['through'][5:].replace('-', '/')}までの30日）", "big": f"{sanc['count']}", "unit": "件",
                      "title": f"うち営業停止・許可取消が{sanc['heavy']}件",
                      "sub": "最新: " + "、".join(f"{s['name']}（{s['agency']}・{s['action']}）" for s in sanc["items"][:2]), "q": "行政処分"})
    if earn and earn["down"]:
        x = earn["down"][0]
        cards.append({"kind": "earnings", "tone": "down", "eyebrow": f"決算 {earn['label']}", "big": x["now_label"], "unit": "営業利益",
                      "title": f"{x['name']}、営業利益が前年同期の{x['prev_label']}から減少",
                      "sub": f"前年同期比 {pct(x['yoy'])}（{x['diff_label'].lstrip('-')}減）", "q": f"{x['name']}の決算"})
    if mem is not None and len(cards) < 6 and press:  # 業界タブはカードが足りなければ最新の発表で埋める
        r = press[0]
        cards.append({"kind": "press", "tone": "neutral", "eyebrow": f"最新の発表・{r[0].month}/{r[0].day}", "big": D.name(r[4]) or "", "unit": "",
                      "title": r[1][:60], "sub": "各社サイト・PR TIMES", "q": f"{D.name(r[4])}のプレスリリース"})
    out["cards"] = cards
    # トップの関係図で最初に見せる中心（押すと切り替わる）。id は graph.js の点の id（c:会社 g:業界区分 t:テーマ）
    opts = []
    if seg:
        cid = (seg.get("graph") or seg["categories"] or [None])[0]
        cname = next((c["name"] for c in D.onto.get("categories", []) if c["id"] == cid), seg.get("short", seg["name"]))
        opts.append({"label": f"業界 {cname}", "focus": [f"g:{cid}"]})
    if out["rising_companies"]:
        x = out["rising_companies"][0]
        opts.append({"label": f"話題 {x['name']}", "focus": [f"c:{x['corp_no']}"]})
    if earn and earn["up"]:
        x = earn["up"][0]
        if not any(o["focus"] == [f"c:{x['corp_no']}"] for o in opts):
            opts.append({"label": f"増益 {x['name']}", "focus": [f"c:{x['corp_no']}"]})
    if rising_themes:
        opts.append({"label": f"テーマ {rising_themes[0]['name']}", "focus": [f"t:{rising_themes[0]['id']}"]})
    elif seg and seg["themes"]:
        opts.append({"label": f"テーマ {themes[seg['themes'][0]]['name']}", "focus": [f"t:{seg['themes'][0]}"]})
    out["graph"] = [o for o in opts if o["focus"]]
    return out


def schedule() -> list[dict]:
    """収集の更新時刻（.github/workflows/update-*.yml の cron の行に書いた「# 7:00JST」などの注記から）"""
    out = []
    for f in sorted((ROOT / ".github" / "workflows").glob("update-*.yml")):
        text = f.read_text(encoding="utf-8")
        m = re.search(r"^name:\s*(.+)$", text, re.M)
        times = re.findall(r"cron:.*#\s*(.+)$", text, re.M)
        if m and times:
            out.append({"name": m.group(1).strip().replace("の更新", ""), "when": [t.strip() for t in times]})
    return out


def build(asof: dt.date) -> dict:
    D = Data(asof)
    out = {"built_at": dt.datetime.now(JST).replace(microsecond=0).isoformat(), "asof": asof.isoformat()}
    out.update(section(D, None))
    out["schedule"] = schedule()
    stats = {}
    for f in ("stats.json", "news_stats.json", "yuho_stats.json", "bids_stats.json", "projects_stats.json", "nega_stats.json", "bids_local_stats.json", "edges_stats.json", "gbiz_stats.json"):
        try:
            stats[f.removesuffix(".json")] = json.loads((DATA / f).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    g = lambda f, k: (stats.get(f) or {}).get(k)  # noqa: E731
    kpis = [(g("stats", "companies_total"), "法人番号", "国税庁の全法人"), (g("stats", "licenses_current"), "建設業許可", "国交省 許可業者"),
            (g("stats", "financial_rows"), "決算データ", "EDINET 行数"), (g("yuho_stats", "docs"), "有報", "役員・関係会社・沿革"),
            (g("news_stats", "articles"), "ニュース", "業界紙・官公庁・海外"), (g("bids_stats", "tenders"), "国の工事", "入札結果"),
            (g("projects_stats", "projects"), "建設物件", "届出・見出し"), (g("nega_stats", "rows"), "行政処分", "監督処分・指名停止"),
            (sum((((stats.get("gbiz_stats") or {}).get("kinds") or {}).get(k) or {}).get("rows") or 0 for k in ("subsidy", "commendation", "certification", "procurement")) or None,
             "国とのかかわり", "補助金・表彰・認定・契約"),
            (g("edges_stats", "edges"), "つながり", "会社・人・工事の線")]
    out["kpis"] = [{"n": n, "label": l, "sub": sub} for n, l, sub in kpis if n]
    # トップの検索窓の下に出す件数。会社は検索できる建設関連の会社、公共工事は国と自治体の入札結果
    works = (g("bids_stats", "tenders") or 0) + (g("bids_local_stats", "tenders") or 0)
    counts = [(g("stats", "construction_total"), "会社", "社"), (g("stats", "financial_rows"), "決算データ", "件"),
              (g("news_stats", "articles"), "ニュース", "本"), (works, "公共工事", "件"), (g("edges_stats", "edges"), "つながり", "本")]
    out["counts"] = [{"n": n, "label": l, "unit": u} for n, l, u in counts if n]
    out["segments"] = [{"id": s["id"], "name": s["name"], "short": s.get("short", s["name"]), **section(D, s)} for s in SEGMENTS]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof", help="この日までのデータで作る（既定: 今日 JST）")
    ap.add_argument("--out", default=str(OUT))
    a = ap.parse_args()
    asof = dt.date.fromisoformat(a.asof) if a.asof else jst_today()
    b = build(asof)
    Path(a.out).with_name("counts.json").write_text(json.dumps({"asof": b["asof"], "items": b.pop("counts")}, ensure_ascii=False), encoding="utf-8")
    Path(a.out).write_text(json.dumps(b, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
    print(f"brief: cards={len(b['cards'])} headlines={len(b['headlines'])} press={len(b['press'])} "
          + " ".join(f"{s['id']}={len(s['members'])}社/{len(s['headlines'])}本/{len(s['press'])}発表/{len(s['cards'])}枚" for s in b["segments"]) + f" -> {a.out}")


if __name__ == "__main__":
    main()
