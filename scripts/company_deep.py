"""会社の深掘り: 1社について DB に貯まったものを全部横断して、1枚の Markdown にまとめる。

決算・四半期・業績予想の修正・セグメント・同業比較・M&A と関係会社の出入り・株主と持ち合い・役員と人事・
プレスリリース・ニュース・特許・国との関係（補助金・表彰・契約）・物件と入札・働く人・グループ会社を1社分集め、
数字から自動で「注目点」を挙げ、前回の深掘りから変わったことを書く。

主要企業は計画（ontology/company_deep.yaml）に沿って、曜日のテーマの業界から数社ずつ順に回る。
決算・業績予想・関係会社・役員人事に変化があった会社を先に回し、残りはまだ見ていない会社→前回が古い会社の順。

  python scripts/company_deep.py plan [--dry]                    # 今日の分を選んで作る（毎朝のワークフロー）。--dry は選ぶだけ
  python scripts/company_deep.py add 住友林業 [積水ハウス ...]   # 計画と関係なく今すぐ作る（略称・商号・法人番号のどれでも）

出力: public/reports/companies/<法人番号>/YYYY-MM-DD.md（その日の版。消さない）
      public/reports/company-<法人番号>.md（最新版。検索窓で「住友林業 深掘り」「住友林業」と打つと出る）
      public/reports/company-deep.md（深掘りした会社と次の予定の一覧。「深掘り 一覧」で出る）
記録: public/reports/companies.json（会社ごとに作った日・変化の目印・前回の数字）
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

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
REPORTS = ROOT / "public" / "reports"
TARGETS = REPORTS / "companies.json"
PLAN = ROOT / "ontology" / "company_deep.yaml"
WD = "月火水木金土日"
JST = dt.timezone(dt.timedelta(hours=9))
SITE = "https://akashin0730.github.io/construction-db/"
METRIC_JA = {"revenue": "売上高", "operating_income": "営業利益", "ordinary_income": "経常利益", "net_income": "純利益",
             "eps": "1株利益", "dps": "配当"}


def oku(v) -> str:
    if v is None:
        return "—"
    return f"{v / 1e8:,.0f}億"


def yen(v) -> str:
    """金額を読みやすく（1億以上は億、それ未満は万円）。"""
    if v is None:
        return "—"
    return oku(v) if abs(v) >= 1e8 else f"{v / 1e4:,.0f}万円"


def pct(a, b) -> str:
    if a is None or not b:
        return "—"
    return f"{(a / b - 1) * 100:+.1f}%"


def cell(s) -> str:
    return str(s if s is not None else "").replace("|", "／").replace("\n", " ")


def table(head: list[str], rows: list[list]) -> str:
    if not rows:
        return ""
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    out += ["| " + " | ".join(cell(x) for x in r) + " |" for r in rows]
    return "\n".join(out)


class DB:
    def __init__(self, data: Path = DATA):
        self.data = data
        self.con = duckdb.connect()

    def q(self, f: str, sql: str, args=()) -> list[tuple]:
        p = self.data / f
        if not p.exists():
            return []
        return self.con.execute(sql.replace("{f}", f"'{p}'"), list(args)).fetchall()


def groups() -> list[dict]:
    p = DATA / "groups.json"
    return json.loads(p.read_text()).get("groups", []) if p.exists() else []


def resolve(db: DB, key: str) -> tuple[str, str] | None:
    """略称・商号・法人番号から（法人番号, 略称）。"""
    key = key.strip()
    for g in groups():
        for m in g.get("members", []):
            if key in (m.get("corp_no"), m.get("short"), *m.get("aliases", [])):
                return m["corp_no"], m["short"]
    if re.fullmatch(r"\d{13}", key):
        r = db.q("companies_construction.parquet", "select corp_no, name from {f} where corp_no = ?", [key])
    else:
        r = db.q("companies_construction.parquet",
                 "select corp_no, name from {f} where name in (?, ?, ?) order by sec_code nulls last limit 1",
                 [key, f"{key}株式会社", f"株式会社{key}"])
    if not r:
        return None
    return r[0][0], short_name(r[0][1])


def aliases_of(corp: str) -> list[str]:
    for g in groups():
        for m in g.get("members", []):
            if m["corp_no"] == corp:
                return list(m.get("aliases", []))
    return []


def peers(corp: str) -> tuple[str, list[dict]]:
    for g in groups():
        ms = g.get("members", [])
        if any(m["corp_no"] == corp for m in ms):
            return g["name"], ms
    return "", []


# ---------------------------------------------------------------- 1社のレポート

def build_one(db: DB, corp: str, short: str, today: dt.date, last_report: dict | None = None) -> tuple[str, dict, dict]:
    co = db.q("companies_construction.parquet", "select name, pref_name, city_name, street, sec_code, kyoka_trades, "
              "kyoka_tokutei, capital_thousand_yen from {f} where corp_no = ?", [corp])
    name, pref, city, street, sec, trades, tokutei, capital = co[0] if co else (short, "", "", "", None, None, None, None)

    # 通期
    fy = db.q("financials_construction.parquet", "select period_end, metric, value from {f} where corp_no = ?", [corp])
    fyv: dict[dt.date, dict] = {}
    for pe, m, v in fy:
        fyv.setdefault(pe, {})[m] = v
    years = sorted(fyv)[-10:]
    last = fyv[years[-1]] if years else {}
    prev = fyv[years[-2]] if len(years) > 1 else {}

    # 四半期累計（今期と前年同期）
    it = db.q("financials_interim_construction.parquet", "select period_end, period_type, metric, value from {f} "
              "where corp_no = ? and metric in ('revenue','operating_income','ordinary_income','net_income')", [corp])
    itv: dict[tuple, dict] = {}
    for pe, pt, m, v in it:
        itv.setdefault((pe, pt), {})[m] = v
    cur_q = max(itv) if itv else None
    prev_q = None
    if cur_q:
        want = cur_q[0].replace(year=cur_q[0].year - 1)
        prev_q = next((k for k in itv if k[1] == cur_q[1] and abs((k[0] - want).days) < 20), None)

    # 業績予想と修正
    fc = db.q("forecast_construction.parquet", "select fy_end, metric, value, announced_on, prev_value from {f} "
              "where corp_no = ? order by fy_end desc, announced_on", [corp])
    fc_end = fc[0][0] if fc else None
    fc_rows = [r for r in fc if r[0] == fc_end]
    fc_first = {}
    fc_last = {}
    fc_hist: dict[dt.date, dict] = {}
    for _, m, v, ann, _ in fc_rows:
        fc_first.setdefault(m, v)
        fc_last[m] = v
        fc_hist.setdefault(ann, {})[m] = v

    # セグメント（最新2期）
    seg = db.q("segment_construction.parquet", "select * exclude(corp_no) from {f} where corp_no = ? "
               "and revenue is not null order by period desc, revenue desc", [corp])
    seg_cols = [d[0] for d in db.con.description] if seg else []
    segd = [dict(zip(seg_cols, r)) for r in seg]
    seg_periods = sorted({s["period"] for s in segd}, reverse=True)[:2]

    # 受注高・繰越高（手持ち工事）。連結と単体は混ぜない
    od = db.q("orders_construction.parquet", "select scope, period_end, period_type, metric, part, value, partial from {f} where corp_no = ? "
              "order by period_end", [corp])
    od_some = {r[0] for r in od if r[6]}      # 一部の事業の受注高しか公表していない範囲
    odv: dict[str, dict[dt.date, dict]] = {}
    for sc, pe, pt, m, part, v, _ in od:
        if pt == "FY" and not part:
            odv.setdefault(sc, {}).setdefault(pe, {})[m] = v

    # 関係会社・沿革・株主・持ち合い
    aff = db.q("affiliate_construction.parquet", "select period, change, name, category, ratio from {f} where corp_no = ? "
               "order by period desc", [corp])
    hist = db.q("history_construction.parquet", "select ym, event from {f} where corp_no = ? order by ym", [corp])
    sh = db.q("shareholder_construction.parquet", "select period, rank, name, ratio from {f} where corp_no = ? and "
              "period = (select max(period) from {f} where corp_no = ?) order by rank", [corp, corp])
    held_by = db.q("shareholder_construction.parquet", "select c.name, s.ratio, s.period from {f} s join "
                   f"'{DATA / 'companies_construction.parquet'}' c on c.corp_no = s.corp_no "
                   "where s.holder_corp_no = ? qualify row_number() over (partition by s.corp_no order by s.period desc) = 1 "
                   "order by s.ratio desc", [corp])
    xh = db.q("crossholding_construction.parquet", "select name, amount, purpose, mutual from {f} where corp_no = ? and "
              "period = (select max(period) from {f} where corp_no = ?) and kind like '特定%' order by amount desc nulls last limit 12",
              [corp, corp])

    # 人
    off = db.q("officer_construction.parquet", "select title, name, birth_ym, outside from {f} where corp_no = ? and "
               "period = (select max(period) from {f} where corp_no = ?)", [corp, corp])
    jin = db.q("jinji_construction.parquet", "select announced_on, effective_on, name, post_new, post_old from {f} "
               "where corp_no = ? order by announced_on desc", [corp])
    top_words = re.compile(r"代表|(?<!支)社長|会長|専務|常務|取締役|執行役員")
    rank = ("代表取締役", "社長", "会長", "副社長", "専務", "常務", "取締役", "執行役員")

    def jrank(r):  # 発表の新しい順、同じ日は役職の重い順（子会社の役職は本体より軽く見る）
        post = re.sub(r"^.*?\(株\)|^.*?株式会社", "子会社", (r[3] or "").replace("支社長", ""))
        return (-r[0].toordinal(), next((i for i, w in enumerate(rank) if w in post and not post.startswith("子会社")), 99))
    jin_top = sorted([r for r in jin if top_words.search(r[3] or "") and "退任" not in (r[3] or "")], key=jrank)[:12]

    # 発表・ニュース
    ev = db.q("event_construction.parquet", "select occurred_on, event_type, title, url from {f} where corp_no = ? "
              "order by occurred_on desc", [corp])
    nw = db.q("news_construction.parquet", "select occurred_on, publisher, title, url from {f} where corp_no = ? "
              "order by occurred_on desc", [corp])

    # 技術・国
    pat = db.q("gbiz_patent_construction.parquet", "select ip_type, count(*), max(filed) from {f} where corp_no = ? "
               "group by 1 order by 2 desc", [corp])
    pat_recent = db.q("gbiz_patent_construction.parquet", "select filed, title from {f} where corp_no = ? and ip_type = '特許' "
                      "order by filed desc limit 8", [corp])
    sub = db.q("gbiz_subsidy_construction.parquet", "select date, title, amount, agency from {f} where corp_no = ? "
               "order by date desc", [corp])
    com = db.q("gbiz_commendation_construction.parquet", "select date, title, agency from {f} where corp_no = ? "
               "order by date desc", [corp])
    proc = db.q("gbiz_procurement_construction.parquet", "select date, title, amount, agency from {f} where corp_no = ? "
                "order by date desc", [corp])
    prof_ip = db.q("gbiz_profile_construction.parquet", "select patents, designs, trademarks from {f} where corp_no = ?", [corp])
    prof = db.q("gbiz_profile_construction.parquet", "select employees, female_ratio, female_managers, managers, "
                "tenure_male, tenure_female, business_summary from {f} where corp_no = ?", [corp])

    # 物件・入札
    pj = db.q("project_party_construction.parquet", "select date, role, project_name, pref, city, stage, source_name from {f} "
              "where corp_no = ? order by date desc nulls last", [corp])
    bids = db.q("bidder_construction.parquet", "select count(*), count(*) filter (where won) from {f} where corp_no = ?", [corp])
    bids_l = db.q("bidder_local.parquet", "select count(*), count(*) filter (where won) from {f} where corp_no = ?", [corp])

    # グループ会社（商号に略称を含む会社）
    grp = db.q("companies_construction.parquet", "select name, city_name, kyoka_trades, capital_thousand_yen from {f} "
               "where name like ? and corp_no <> ? order by capital_thousand_yen desc nulls last", [f"%{short}%", corp])

    # 入札（国・自治体）: 勝った工事・発注者・よく競う相手
    T, TL = DATA / "tender_construction.parquet", DATA / "tender_local.parquet"
    wins = db.q("bidder_construction.parquet", f"select t.bid_date, t.bureau_name, t.title, t.contract_amount from {{f}} b "
                f"join '{T}' t using (tender_id) where b.corp_no = ? and b.won order by t.bid_date desc", [corp]) if T.exists() else []
    agencies = db.q("bidder_construction.parquet", f"select t.bureau_name, count(*), count(*) filter (where b.won) from {{f}} b "
                    f"join '{T}' t using (tender_id) where b.corp_no = ? group by 1 order by 2 desc limit 6", [corp]) if T.exists() else []
    wins_l = db.q("bidder_local.parquet", f"select t.bid_date, t.agency_name, t.title, t.contract_amount from {{f}} b "
                  f"join '{TL}' t using (tender_id) where b.corp_no = ? and b.won order by t.bid_date desc", [corp]) if TL.exists() else []
    rivals = db.q("edges.parquet", f"select coalesce(c.name, e.b), e.n, e.evidence from {{f}} e left join "
                  f"'{DATA / 'companies_construction.parquet'}' c on c.corp_no = e.b where e.a = ? and e.rel = 'bid_against' "
                  "order by e.n desc limit 8", [corp])
    # 処分・許可・人のつながり・ニュースのテーマ
    sanc = db.q("sanction_construction.parquet", "select date, kind, agency, action, period_from, period_to, left(cause, 120) "
                "from {f} where corp_no = ? order by date desc", [corp])
    lic = db.q("license_construction.parquet", "select permit_no, authority, trade, expires_on from {f} where corp_no = ?", [corp])
    origins = db.q("edges.parquet", "select e2.a_name, e2.rel, coalesce(e2.b_name, e2.b), e2.evidence from {f} e1 join {f} e2 "
                   "on e2.a = e1.a and e2.b <> ? and e2.rel in ('career_at', 'assoc_role') "
                   "where e1.rel = 'officer_of' and e1.b = ? order by e2.a_name limit 30", [corp, corp])
    parent = db.q("edges.parquet", f"select coalesce(e.a_name, c.name, e.a) from {{f}} e left join "
                  f"'{DATA / 'companies_construction.parquet'}' c on c.corp_no = e.a where e.b = ? and e.rel = 'parent_of' limit 1", [corp])
    themes = Counter()
    for (t,) in db.q("news.parquet", "select themes from {f} where corp_nos like ?", [f"%{corp}%"]):
        themes.update(x for x in (t or "").split(",") if x)
    theme_ja = {d.get("id"): d.get("name") for d in json.loads((DATA / "ontology.json").read_text()).get("themes", [])} \
        if (DATA / "ontology.json").exists() else {}

    # 同業
    gname, members = peers(corp)
    # 経審の点数（有資格業者名簿。工事の種類ごとに、いちばん新しい名簿。scripts/keishin.py）
    kei = db.q("keishin_construction.parquet", "select trade, score, grade, kind, list_name, as_of from {f} where corp_no = ? "
               "qualify row_number() over (partition by trade order by as_of desc, kind desc) = 1 "
               "order by score desc", [corp])
    peer_kei = []
    if kei and gname:
        ph = ",".join("?" * len(members))
        peer_kei = db.q("keishin_construction.parquet", "select corp_no, score from {f} where trade = ? and "
                        f"corp_no in ({ph}) qualify row_number() over (partition by corp_no order by as_of desc, "
                        "kind desc) = 1 order by score desc", [kei[0][0], *(m["corp_no"] for m in members)])
    peer_rows = []
    for m in members:
        r = db.q("financials_construction.parquet", "select period_end, metric, value from {f} where corp_no = ? and "
                 "metric in ('revenue','operating_income','net_income','roe','equity_ratio','avg_salary','employees') and "
                 "period_end >= (select max(period_end) from {f} where corp_no = ? and metric = 'revenue') - interval 13 month",
                 [m["corp_no"], m["corp_no"]])
        d: dict[dt.date, dict] = {}
        for pe, mt, v in r:
            d.setdefault(pe, {})[mt] = v
        if not d:
            continue
        ks = sorted(d)
        a, b = d[ks[-1]], (d[ks[-2]] if len(ks) > 1 else {})
        peer_rows.append((m["short"], ks[-1], a.get("revenue"), pct(a.get("revenue"), b.get("revenue")),
                          a.get("operating_income"), a.get("net_income"), m["corp_no"] == corp, a))
    peer_rows.sort(key=lambda x: -(x[2] or 0))

    # ---------------------------------------------------------------- 注目点（数字から自動で）
    notes: list[str] = []
    if fc_first and fc_last:
        for m in ("operating_income", "net_income"):
            a, b = fc_first.get(m), fc_last.get(m)
            if a and b and abs(b / a - 1) >= 0.05:
                notes.append(f"今期（{fc_end:%Y年%m月期}）の{METRIC_JA[m]}予想を期初 {oku(a)} → いま {oku(b)}（{pct(b, a)}）に"
                             f"{'下方' if b < a else '上方'}修正")
    if cur_q and prev_q:
        a, b = itv[cur_q], itv[prev_q]
        if a.get("operating_income") and b.get("operating_income"):
            notes.append(f"{cur_q[0]:%Y年%m月}までの累計: 売上 {oku(a.get('revenue'))}（前年同期比 {pct(a.get('revenue'), b.get('revenue'))}）、"
                         f"営業利益 {oku(a.get('operating_income'))}（{pct(a.get('operating_income'), b.get('operating_income'))}）")
        if fc_last.get("operating_income") and a.get("operating_income"):
            notes.append(f"通期の営業利益予想に対する進み具合 {a['operating_income'] / fc_last['operating_income'] * 100:.0f}%")
    if last.get("revenue") and prev.get("revenue"):
        notes.append(f"前期（{years[-1]:%Y年%m月期}）は売上 {oku(last['revenue'])}（{pct(last['revenue'], prev['revenue'])}）、"
                     f"営業利益 {oku(last.get('operating_income'))}（{pct(last.get('operating_income'), prev.get('operating_income'))}）")
    if len(years) >= 6 and fyv[years[-6]].get("revenue") and last.get("revenue"):
        notes.append(f"売上は5期で {last['revenue'] / fyv[years[-6]]['revenue']:.1f}倍（{years[-6]:%Y-%m}期→{years[-1]:%Y-%m}期）")
    for line in order_notes(odv):
        notes.append(line)
    if len(seg_periods) >= 1:
        cur = [s for s in segd if s["period"] == seg_periods[0]]
        tot = sum(s["revenue"] or 0 for s in cur)
        if tot:
            big = max(cur, key=lambda s: s["revenue"] or 0)
            notes.append(f"最大のセグメントは「{big['segment']}」で売上の {big['revenue'] / tot * 100:.0f}%"
                         + (f"、利益の {big['profit'] / sum(s['profit'] or 0 for s in cur) * 100:.0f}%" if big.get("profit") and sum(s["profit"] or 0 for s in cur) > 0 else ""))
        neg = [s["segment"] for s in cur if (s.get("profit") or 0) < 0]
        if neg:
            notes.append("赤字のセグメント: " + "、".join(neg))
    for d, k, a, ac, f1, f2, _ in sanc:
        if f2 and f2 >= today:
            notes.insert(0, f"いま{ac}中（{a}、{f1}〜{f2}）")
    new_aff = [r for r in aff if r[1] == "加わった"][:5]
    if new_aff:
        notes.append("最近加わった関係会社: " + "、".join(f"{r[2]}（{r[0]}）" for r in new_aff))
    fin_words = re.compile(r"社債|シンジケートローン|借入|増資|自己株式|株式取得|子会社化|子会社の設立|買収|株式.*売却|有価証券売却|譲渡|特別利益|特別損失|減損|業績予想の修正")
    fin_ev = [r for r in ev if fin_words.search(r[2] or "") and not re.search(r"ランキング|受賞|仲介", r[2] or "")][:8]
    if fin_ev:
        notes.append("お金・M&Aに関わる最近の開示: " + "／".join(f"{r[0]:%Y-%m-%d} {r[2][:45]}" for r in fin_ev))
    if jin_top and (today - jin_top[0][0]).days <= 365:
        notes.append(f"経営陣の人事（直近の発表 {jin_top[0][0]}）: " + "、".join(f"{r[2]} → {r[3][:24]}" for r in jin_top[:4]))
    if held_by:
        notes.append("株主になっている先: " + "、".join(f"{n}（{r:.1f}%）" for n, r, _ in held_by[:5]))

    # ---------------------------------------------------------------- Markdown
    L: list[str] = [f"# {short}の深掘り", "",
                    f"<sub>{today:%Y-%m-%d} 時点で DB にあるものから自動で作成。曜日ごとの計画で順に回り、決算などの変化があった会社を先に作り直します。"
                    f"法人番号 {corp}{f'・証券コード {sec}' if sec else ''}・{pref}{city}{street or ''}</sub>", ""]
    facts = {"fy": str(years[-1]) if years else None, "revenue": last.get("revenue"), "op": last.get("operating_income"),
             "fc_end": str(fc_end) if fc_end else None, "fc_ann": str(max(fc_hist)) if fc_hist else None,
             "fc_op": fc_last.get("operating_income"), "fc_ni": fc_last.get("net_income"),
             "q": f"{cur_q[0]} {cur_q[1]}" if cur_q else None, "q_op": itv[cur_q].get("operating_income") if cur_q else None,
             "president": next((n for t, n, _, _ in off if "社長" in t and "副社長" not in t), None),
             "jinji": str(jin_top[0][0]) if jin_top else None,
             "affiliates_new": [r[2] for r in aff if r[1] == "加わった"][:15], "events": len(ev), "news": len(nw)}
    if last_report and last_report.get("facts"):
        L += [f"## 前回（{last_report['built'][-1]}）から変わったこと", ""] + [f"- {x}" for x in changes(last_report["facts"], facts)] + [""]
    L += ["## よく聞かれること（DBの答え）", ""] + [f"- **{q}** {a}" for q, a in qa(locals()) if a] + [""]
    L += ["## 注目点", ""] + [f"- {n}" for n in (notes or ["DBに目立った動きは見つかっていない（データが少ない会社）"])] + [""]

    if years:
        ms = [("revenue", "売上高"), ("operating_income", "営業利益"), ("ordinary_income", "経常利益"), ("net_income", "純利益")]
        rows = []
        for y in years:
            v = fyv[y]
            om = (v.get("operating_income") / v["revenue"] * 100) if v.get("operating_income") and v.get("revenue") else None
            rows.append([f"{y:%Y-%m}", *[oku(v.get(m)) for m, _ in ms], f"{om:.1f}%" if om else "—",
                         f"{v['roe'] * 100:.1f}%" if v.get("roe") else "—",
                         f"{v['employees']:,.0f}" if v.get("employees") else "—"])
        L += ["## 業績の推移（通期）", "", table(["期", *[n for _, n in ms], "営業利益率", "ROE", "従業員(連結)"], rows), ""]

    for sc in ("連結", "単体"):
        ys = [y for y in sorted(odv.get(sc, {})) if {"orders", "backlog"} & odv[sc][y].keys()][-10:]
        if not ys:
            continue
        rows = []
        for y in ys:
            v, p = odv[sc][y], next((odv[sc][q] for q in odv[sc] if 350 <= (y - q).days <= 380), {})
            rows.append([f"{y:%Y-%m}", oku(v.get("orders")), pct(v.get("orders"), p.get("orders")), oku(v.get("backlog")),
                         pct(v.get("backlog"), p.get("backlog")), oku(v.get("completed")),
                         f"{v['backlog'] / v['completed']:.1f}年分" if v.get("backlog") and v.get("completed") else "—"])
        parts = [(m, part, v) for s_, pe, pt, m, part, v, _ in od if s_ == sc and pt == "FY" and part and pe == ys[-1]]
        L += [f"## 受注高と手持ち工事（{sc}{'＝グループ全体' if sc == '連結' else '＝提出会社だけ'}）", "",
              *(["受注高は売上高の半分に届かず、注文住宅や工事など一部の事業だけの数字とみられます。", ""] if sc in od_some else []),
              table(["期", "受注高", "前期比", "繰越高（手持ち工事）", "前期比", "完成高", "繰越高÷完成高"], rows), ""]
        if len({x[1] for x in parts}) > 1:
            names = list(dict.fromkeys(x[1] for x in parts))
            pv = {(m, n): v for m, n, v in parts}
            L += [f"内訳（{ys[-1]:%Y-%m}期、書類の表のとおり）", "",
                  table(["区分", "受注高", "繰越高"], [[n, oku(pv.get(("orders", n))), oku(pv.get(("backlog", n)))] for n in names]), ""]

    if fc_hist:
        rows = [[str(a), *[oku(d.get(m)) for m in ("revenue", "operating_income", "ordinary_income", "net_income")],
                 f"{d['dps']:.0f}円" if d.get("dps") else "—"] for a, d in sorted(fc_hist.items())]
        L += [f"## 今期（{fc_end:%Y年%m月期}）の会社予想と修正", "",
              table(["発表日", "売上高", "営業利益", "経常利益", "純利益", "配当"], rows), ""]
    if cur_q:
        qs = sorted([k for k in itv if k[1] == cur_q[1]])[-4:]
        rows = [[f"{k[0]:%Y-%m}", *[oku(itv[k].get(m)) for m in ("revenue", "operating_income", "ordinary_income", "net_income")]]
                for k in qs]
        L += [f"## 同じ時期の累計で比べる（{cur_q[1]}）", "", table(["期末", "売上高", "営業利益", "経常利益", "純利益"], rows), ""]
        # 3か月ごと（累計の差）
        seq = sorted(itv)[-9:]
        qrows = []
        for i, k in enumerate(seq):
            prevk = next((p for p in reversed(seq[:i]) if 0 < (k[0] - p[0]).days < 100), None)
            one = itv[k] if k[1] == "P3" or not prevk else {m: (itv[k].get(m) - itv[prevk].get(m)) if itv[k].get(m) is not None
                                                             and itv[prevk].get(m) is not None else None for m in itv[k]}
            if k[1] in ("P3", "P6", "P9") and (k[1] == "P3" or prevk):
                qrows.append([f"{k[0]:%Y-%m}", oku(one.get("revenue")), oku(one.get("operating_income")), oku(one.get("net_income"))])
        if len(qrows) > 1:
            L += ["3か月ごと（四半期の累計から差し引き。第4四半期は通期から別に計算できるが、ここでは出さない）", "",
                  table(["3か月の期末", "売上高", "営業利益", "純利益"], qrows), ""]

    if years:
        rows = []
        for y in years[-6:]:
            v = fyv[y]
            rows.append([f"{y:%Y-%m}", oku(v.get("total_assets")), f"{v['equity_ratio'] * 100:.1f}%" if v.get("equity_ratio") else "—",
                         oku(v.get("ocf")), oku(v.get("icf")), oku(v.get("capex")), f"{v['dps']:.0f}円" if v.get("dps") else "—",
                         f"{v['payout'] * 100:.0f}%" if v.get("payout") and v["payout"] < 5 else "—",
                         f"{v['per']:.1f}倍" if v.get("per") else "—"])
        L += ["## 財務・お金の流れ・株主還元", "", table(["期", "総資産", "自己資本比率", "営業CF", "投資CF", "設備投資", "配当",
                                                       "配当性向", "PER"], rows), ""]

    if seg_periods:
        names = list(dict.fromkeys(s["segment"] for s in segd if s["period"] in seg_periods))
        val = {(s["segment"], s["period"]): s for s in segd}
        basis = next((s.get("profit_basis") for s in segd if s.get("profit_basis")), None)
        rows = []
        for n in names:
            r = [n]
            for p in seg_periods:
                s = val.get((n, p))
                r += [oku(s["revenue"]) if s else "—", oku(s.get("profit")) if s else "—"]
            rows.append(r)
        head = ["セグメント"] + [x for p in seg_periods for x in (f"{p} 売上", f"{p} 利益")]
        L += ["## セグメント（有報）", "", table(head, rows), ""]
        if basis == "経常利益":
            L += ["<sub>この会社のセグメント利益は経常利益ベース（有報の開示どおり）。</sub>", ""]

    if peer_rows:
        rows = [[("**" + s + "**") if me else s, f"{pe:%Y-%m}", oku(r), g, oku(o),
                 f"{o / r * 100:.1f}%" if o and r else "—", oku(n),
                 f"{a['roe'] * 100:.1f}%" if a.get("roe") else "—", f"{a['equity_ratio'] * 100:.0f}%" if a.get("equity_ratio") else "—",
                 f"{a['avg_salary'] / 1e4:,.0f}万" if a.get("avg_salary") else "—"] for s, pe, r, g, o, n, me, a in peer_rows]
        L += [f"## 同業（{gname}）と比べる", "", table(["会社", "期", "売上高", "前期比", "営業利益", "営業利益率", "純利益",
                                                     "ROE", "自己資本比率", "平均年収"], rows), ""]

    if hist or aff:
        L += ["## M&A・グループの変化", ""]
        if hist:
            L += ["沿革（新しい順に15件）", ""] + [f"- {ym} {e}" for ym, e in hist[::-1][:15]] + [""]
        ch = [r for r in aff if r[1] in ("加わった", "外れた")][:20]
        if ch:
            L += ["関係会社の出入り（有報の主要な関係会社）", "",
                  table(["期", "変化", "会社", "区分", "議決権%"], [[p, c, n, k, r] for p, c, n, k, r in ch]), ""]
        now = [r for r in aff if r[1] == "現在"]
        if now:
            L += ["いまの主要な関係会社", "", table(["会社", "区分", "議決権%"], [[n, k, r] for _, _, n, k, r in now]), ""]

    if sh or xh or held_by:
        L += ["## 株主・持ち合い", ""]
        if sh:
            L += [f"大株主（{sh[0][0]}期）", "", table(["順位", "株主", "%"], [[r, n, x] for _, r, n, x in sh]), ""]
        if held_by:
            L += ["この会社が大株主になっている会社", "", table(["会社", "%", "期"], [[n, r, p] for n, r, p in held_by[:10]]), ""]
        if xh:
            L += ["持っている株（特定投資株式・金額の大きい順）", "",
                  table(["銘柄", "金額", "目的", "相互保有"], [[n, oku(a * 1e6) if a else "—", (p or "")[:40], "相互" if m else ""] for n, a, p, m in xh]), ""]

    if off or jin:
        L += ["## 経営陣と人事", ""]
        if off:
            L += ["役員（最新の有報）", "", table(["役職", "氏名", "生年月", "社外"], [[t, n, b, "社外" if o else ""] for t, n, b, o in off]), ""]
        if jin_top:
            L += ["役員クラスの人事（新しい順）", "", table(["発表", "発令", "氏名", "新", "旧"], [[a, e, n, (p or "")[:40], (o or "")[:40]] for a, e, n, p, o in jin_top]), ""]
        if jin:
            c = Counter(str(r[0]) for r in jin)
            L += [f"人事異動の発表 {len(jin)}人分（" + "、".join(f"{k} {v}人" for k, v in sorted(c.items(), reverse=True)[:6]) + "）", ""]

    if ev:
        c = Counter((r[1] or "").replace("カテゴリ: ", "") for r in ev)
        L += ["## 会社の発表（プレスリリース）", "",
              f"{len(ev)}件（{ev[-1][0]}〜{ev[0][0]}）。分類: " + "、".join(f"{k or 'なし'} {v}" for k, v in c.most_common(8)), ""]
        L += [f"- {d} [{t}]({u})" for d, _, t, u in ev[:20]] + [""]
    if nw:
        c = Counter(r[0].year for r in nw)
        L += ["## ニュース（業界紙・海外誌の見出し）", "",
              f"{len(nw)}件。年ごと: " + "、".join(f"{y} {n}" for y, n in sorted(c.items(), reverse=True)[:8]), ""]
        L += [f"- {d} {p}: [{t}]({u})" for d, p, t, u in nw[:20]] + [""]

    if pat or sub or com or proc:
        L += ["## 技術・知財と国との関係（Gビズインフォ）", ""]
        if pat:
            tot = f"（特許庁の登録数: 特許 {prof_ip[0][0]}・意匠 {prof_ip[0][1]}・商標 {prof_ip[0][2]}。下はGビズインフォで題名まで見られる分）" if prof_ip and prof_ip[0][0] else ""
            L += ["知財" + tot + ": " + "、".join(f"{t} {n}件（最新の出願 {m}）" for t, n, m in pat), ""]
            L += [f"- {f} {t}" for f, t in pat_recent] + [""]
        if last.get("rnd"):
            L += [f"研究開発費（{years[-1]:%Y-%m}期）: {oku(last['rnd'])}", ""]
        if sub:
            tot = sum(a or 0 for _, _, a, _ in sub)
            L += [f"補助金 {len(sub)}件・計 {yen(tot)}（金額の大きい順に5件）", ""]
            L += [f"- {d} {a2} {t[:60]}（{yen(a)}）" for d, t, a, a2 in sorted(sub, key=lambda x: -(x[2] or 0))[:5]] + [""]
        if com:
            c = Counter(t for _, t, _ in com)
            L += ["表彰・認定: " + "、".join(f"{t}" + (f"（{n}回）" if n > 1 else "") for t, n in c.most_common(8)), ""]
        if proc:
            L += ["国との契約: " + "、".join(f"{d} {t[:30]}（{a2}）" for d, t, _, a2 in proc[:6]), ""]

    if pj or (bids and bids[0][0]) or (bids_l and bids_l[0][0]):
        L += ["## 現場・物件・入札", ""]
        if pj:
            L += [table(["日付", "役割", "物件", "場所", "段階", "出典"],
                        [[d, r, n, f"{p or ''}{c or ''}", s, src] for d, r, n, p, c, s, src in pj[:12]]), ""]
        if bids and bids[0][0]:
            L += [f"国の入札（地方整備局）: 参加 {bids[0][0]}件・落札 {bids[0][1]}件"
                  + (f"、落札額の計 {oku(sum(w[3] or 0 for w in wins))}" if wins else ""), ""]
            if agencies:
                L += ["発注者別: " + "、".join(f"{a}（参加 {n}・落札 {w}）" for a, n, w in agencies), ""]
            if wins:
                L += [table(["入札日", "発注者", "工事", "契約額"], [[d, a, t, oku(m)] for d, a, t, m in wins[:10]]), ""]
        if bids_l and bids_l[0][0]:
            L += [f"自治体の入札: 参加 {bids_l[0][0]}件・落札 {bids_l[0][1]}件", ""]
            if wins_l:
                L += [table(["入札日", "発注者", "工事", "契約額"], [[d, a, t, oku(m)] for d, a, t, m in wins_l[:8]]), ""]
        if rivals:
            L += ["よく同じ工事で競う相手: " + "、".join(f"{n}（{k}回）" for n, k, _ in rivals), ""]

    if kei:
        L += ["## 経審（経営事項審査）の点数", "",
              table(["工事の種類", "経審の点数", "等級", "点数の種類", "名簿", "時点"], [[t, f"{sc:,}", g or "", k, ln, d] for t, sc, g, k, ln, d in kei[:12]]), ""]
        pos = next((i for i, r in enumerate(peer_kei) if r[0] == corp), None)
        if pos is not None and len(peer_kei) > 1:
            L += [f"{kei[0][0]}の点数は、{gname}で名簿に載っている{len(peer_kei)}社の中で{pos + 1}位。", ""]
        L += ["出典: 国土交通省 地方整備局など・福岡県の有資格業者名簿。国の「経営事項評価点数」は国の工事の区分ごとの点数で、経審の通知書の総合評定値（P）と一致しないことがある。点数は申請したときのもの。", ""]

    if sanc:
        L += ["## 行政処分・指名停止", "", table(["日付", "種類", "処分者", "内容", "期間", "理由（抜粋）"],
                                             [[d, k, a, ac, f"{f1}〜{f2}" if f1 else "", c] for d, k, a, ac, f1, f2, c in sanc[:10]]), ""]

    work = []
    for k, ja, fmt in (("employees_parent", "従業員（単体）", "{:,.0f}人"), ("avg_age", "平均年齢", "{:.1f}歳"),
                       ("avg_tenure", "平均勤続", "{:.1f}年"), ("avg_salary", "平均年収", None),
                       ("female_mgr", "女性管理職比率", "pct"), ("male_leave", "男性育休取得率", "pct"), ("pay_gap", "男女の賃金差（女性/男性）", "pct")):
        v = last.get(k)
        if v is None:
            continue
        work.append(f"{ja} " + (f"{v / 1e4:,.0f}万円" if k == "avg_salary" else f"{v * 100:.1f}%" if fmt == "pct" else fmt.format(v)))
    if work or prof:
        L += ["## 働く人", "", "・".join(work) + (f"（{years[-1]:%Y-%m}期の有報）" if work else ""), ""]
        if prof and prof[0][3]:
            e, fr, fm, mg, tm, tf, _ = prof[0]
            L += [f"Gビズインフォ: 管理職 {mg}人のうち女性 {fm}人、平均勤続 男性 {tm}年・女性 {tf}年", ""]

    if origins:
        rel_ja = {"career_at": "経歴・兼職", "assoc_role": "団体の役職"}
        L += ["## 役員の経歴・兼職（社外とのつながり）", "",
              table(["役員", "つながり", "相手", "根拠"], [[n, rel_ja.get(r, r), b, (e or "")[:50]] for n, r, b, e in origins]), ""]

    if themes:
        L += ["## ニュースのテーマ", "", "、".join(f"{theme_ja.get(t, t)} {n}件" for t, n in themes.most_common(12)), ""]

    if grp or trades or lic:
        L += ["## 建設業許可とグループ会社", ""]
        if trades:
            L += [f"{short}本体の許可: {trades}{'（特定あり）' if tokutei else ''}", ""]
        for no, auth, tr, exp in lic[:3]:
            L += [f"- {auth} {no}（有効期限 {exp}）: {(tr or '')[:200]}"]
        if lic:
            L += [""]
        if grp:
            L += [table(["会社", "所在地", "許可業種", "資本金"],
                        [[n, c, t or "—", f"{cap / 1e5:,.1f}億円" if cap else "—"] for n, c, t, cap in grp[:15]]), ""]

    L += ["---", f"<sub>出典: EDINET（有報）・東証（決算短信）・各社サイトの発表・業界紙/海外誌の見出し・Gビズインフォ・国税庁法人番号・"
                 f"国交省の建設業許可・入札結果・有資格業者名簿。画面: [{short}を検索]({SITE}#q={short})</sub>", ""]
    meta = {"id": f"company-{corp}", "title": f"{short}の深掘り", "date": str(today),
            "keywords": [short, *aliases_of(corp), "深掘り"], "corp_no": corp, "kind": "company"}
    return "\n".join(L), meta, facts


def qa(v: dict) -> list[tuple[str, str]]:
    """よく聞かれる質問に、DBの数字で一行ずつ答える（build_one の中の変数を受け取る）。"""
    last, years, segd, seg_periods = v["last"], v["years"], v["segd"], v["seg_periods"]
    out = []
    segs = [s["segment"] for s in segd if seg_periods and s["period"] == seg_periods[0]]
    summ = re.sub(r"\s+", "", (v["prof"][0][6] or "")) if v["prof"] else ""
    summ = re.sub(r"^[０-９0-9]+[．.、]", "", re.split(r"[。\n]|[２2][．.]", summ)[0])
    out.append(("どんな会社？", "、".join(x for x in [("事業: " + "・".join(segs)) if segs else "", summ[:80],
                                                   f"本社 {v['pref']}{v['city']}" if v["pref"] else ""] if x)))
    if last.get("revenue"):
        rank = ""
        if v["peer_rows"]:
            ordered = [r for r in v["peer_rows"] if r[2]]
            me = next((i for i, r in enumerate(ordered) if r[6]), None)
            if me is not None:
                rank = f"。{v['gname']}{len(ordered)}社の中で売上 {me + 1}位"
        size = f"売上 {oku(last['revenue'])}・営業利益 {oku(last.get('operating_income'))}"
        if last.get("employees"):
            size += f"・従業員 {last['employees']:,.0f}人（連結）"
        out.append(("規模は？", f"{size}（{years[-1]:%Y-%m}期）{rank}"))
    if last.get("operating_income") and last.get("revenue"):
        om = last["operating_income"] / last["revenue"] * 100
        peers_om = [r[4] / r[2] * 100 for r in v["peer_rows"] if r[4] and r[2] and not r[6]]
        avg = f"（同業の平均 {sum(peers_om) / len(peers_om):.1f}%）" if peers_om else ""
        out.append(("儲かっている？", f"営業利益率 {om:.1f}%{avg}" + (f"、ROE {last['roe'] * 100:.1f}%" if last.get("roe") else "")))
    if v["odv"]:
        sc = next((s for s in ("連結", "単体") if any("orders" in x for x in v["odv"].get(s, {}).values())), None)
        ys = sorted(y for y, x in v["odv"].get(sc, {}).items() if "orders" in x)
        if ys:
            a, p = v["odv"][sc][ys[-1]], next((v["odv"][sc][q] for q in ys if 350 <= (ys[-1] - q).days <= 380), {})
            g = f"（前期比 {pct(a['orders'], p['orders'])}）" if p.get("orders") else ""
            b_sc = next((s for s in ("連結", "単体") if "backlog" in v["odv"].get(s, {}).get(ys[-1], {})), None)
            b = v["odv"][b_sc][ys[-1]] if b_sc else {}
            out.append(("仕事は取れている？", f"受注高 {oku(a['orders'])}{g}（{ys[-1]:%Y-%m}期、{sc}）"
                        + (f"。手持ち工事（繰越高）{oku(b['backlog'])}（{b_sc}）" if b else "")
                        + (f"で、1年の完成高の {b['backlog'] / b['completed']:.1f}年分" if b.get("completed") else "")))
    if v["fc_last"]:
        fe, fl, ff = v["fc_end"], v["fc_last"], v["fc_first"]
        rev = "" if ff.get("operating_income") == fl.get("operating_income") else f"（期初は {oku(ff.get('operating_income'))}）"
        out.append(("今期の見通しは？", f"{fe:%Y年%m月期} 売上 {oku(fl.get('revenue'))}・営業利益 {oku(fl.get('operating_income'))}{rev}"
                    f"・純利益 {oku(fl.get('net_income'))}" + (f"・配当 {fl['dps']:.0f}円" if fl.get("dps") else "")))
    pres = next(((t, n, b) for t, n, b, _ in v["off"] if "社長" in t and "副社長" not in t), None)
    if pres:
        out.append(("社長は？", f"{pres[1]}（{pres[2][:4]}年生まれ、有報）" if pres[2] else pres[1]))
    if v["parent"]:
        out.append(("親会社は？", v["parent"][0][0]))
    holders = [n for _, _, n, _ in v["sh"] if not re.search(r"信託|カストディ|ノミニー|BNY|STATE STREET|JP ?MORGAN|持株会|ステート|バンク|トラスト|常任代理人|GOLDMAN|証券", n, re.I)]
    if holders:
        out.append(("大株主は？", "、".join(f"{n}（{x}%）" for _, _, n, x in v["sh"] if n in holders[:3])))
    key2 = v["short"][:2]
    subs = sorted([(n, k) for _, c, n, k, _ in v["aff"] if c == "現在"],
                  key=lambda x: (key2 not in x[0], "連結" not in (x[1] or ""), x[0]))[:6]
    subs = [n for n, _ in subs]
    if subs:
        out.append(("主な子会社・関連会社は？", "、".join(subs)))
    ma = [f"{ym} {e[:40]}" for ym, e in v["hist"][::-1] if re.search(r"取得|買収|合併|子会社化|資本提携", e)][:3]
    if ma:
        out.append(("最近のM&Aは？", "／".join(ma)))
    if last.get("avg_salary"):
        out.append(("給料は？", f"平均年収 {last['avg_salary'] / 1e4:,.0f}万円・平均 {last.get('avg_age') or 0:.1f}歳（単体、有報）"))
    b = v["bids"][0] if v["bids"] else (0, 0)
    bl = v["bids_l"][0] if v["bids_l"] else (0, 0)
    if b[0] or bl[0]:
        out.append(("公共工事は？", f"国の入札 参加 {b[0]}・落札 {b[1]}、自治体 参加 {bl[0]}・落札 {bl[1]}（DBにある分）"))
    if v["kei"]:
        out.append(("経審の点数は？", "、".join(f"{t} {sc:,}点" + (f"（{g}等級）" if g else "") for t, sc, g, *_ in v["kei"][:3])))
    out.append(("処分歴は？", f"{len(v['sanc'])}件（最新 {v['sanc'][0][0]} {v['sanc'][0][2]}の{v['sanc'][0][3]}）" if v["sanc"] else "DBには無し"))
    if v["pat"] or last.get("rnd"):
        out.append(("技術・研究開発は？", "、".join(x for x in [f"研究開発費 {oku(last['rnd'])}" if last.get("rnd") else "",
                                                       "知財 " + "・".join(f"{t}{n}" for t, n, _ in v["pat"]) if v["pat"] else ""] if x)))
    return out


def order_notes(odv: dict) -> list[str]:
    """受注高・繰越高の目立つ動き（1割以上の増減、手元の期でいちばん多い）"""
    out = []
    for m, ja in (("orders", "受注高"), ("backlog", "手持ち工事（繰越高）")):
        sc = next((s for s in ("連結", "単体") if any(m in x for x in odv.get(s, {}).values())), None)
        if not sc:
            continue
        ys = sorted(y for y, x in odv[sc].items() if m in x)
        a = odv[sc][ys[-1]][m]
        b = next((odv[sc][q][m] for q in ys if 350 <= (ys[-1] - q).days <= 380), None)
        top = len(ys) >= 5 and a >= max(odv[sc][y][m] for y in ys)
        if (b and abs(a / b - 1) >= 0.1) or top:
            out.append(f"{ja}（{sc}、{ys[-1]:%Y-%m}期）は {oku(a)}" + (f"、前期比 {pct(a, b)}" if b else "")
                       + (f"。DBにある{len(ys)}期でいちばん多い" if top else ""))
    return out


def changes(a: dict, b: dict) -> list[str]:
    """前回の数字 a と今回の数字 b の違いを文にする。"""
    out = []
    if b.get("fy") and a.get("fy") != b.get("fy"):
        out.append(f"通期決算（{b['fy'][:7]}期）が入った: 売上 {oku(b.get('revenue'))}、営業利益 {oku(b.get('op'))}")
    if b.get("fc_ann") and a.get("fc_ann") != b.get("fc_ann"):
        same = a.get("fc_end") == b.get("fc_end")
        out.append(f"業績予想（{b['fc_ann']} 発表）: 営業利益 " + (f"{oku(a.get('fc_op'))} → " if same else "") + oku(b.get("fc_op"))
                   + "、純利益 " + (f"{oku(a.get('fc_ni'))} → " if same else "") + oku(b.get("fc_ni")))
    if b.get("q") and a.get("q") != b.get("q"):
        out.append(f"四半期決算（{b['q']}）が入った: 営業利益の累計 {oku(b.get('q_op'))}")
    if b.get("president") and a.get("president") and a["president"] != b["president"]:
        out.append(f"社長: {a['president']} → {b['president']}（有報）")
    if b.get("jinji") and a.get("jinji") != b.get("jinji"):
        out.append(f"役員クラスの人事の発表（{b['jinji']}）")
    new = [x for x in b.get("affiliates_new", []) if x not in a.get("affiliates_new", [])]
    if new:
        out.append("関係会社に加わった: " + "、".join(new))
    for k, ja in (("events", "会社の発表"), ("news", "ニュース")):
        d = (b.get(k) or 0) - (a.get(k) or 0)
        if d > 0:
            out.append(f"{ja} +{d}件")
    return out or ["大きな変化なし"]


# ---------------------------------------------------------------- 計画と記録

def load_state() -> dict[str, dict]:
    if not TARGETS.exists():
        return {}
    return {c["corp_no"]: c for c in json.loads(TARGETS.read_text()).get("companies", []) if c.get("built")}


def last_plan() -> str | None:
    return json.loads(TARGETS.read_text()).get("last_plan") if TARGETS.exists() else None


def save_state(st: dict[str, dict], plan_day: str | None = None):
    TARGETS.write_text(json.dumps({"_about": "会社の深掘りの記録（scripts/company_deep.py が書く）。built=作った日、"
                                   "signature=変化の目印、facts=前回の数字、last_plan=計画で回した最後の日",
                                   "last_plan": plan_day or last_plan(), "companies": list(st.values())},
                                  ensure_ascii=False, indent=1) + "\n")


def load_plan() -> dict:
    import yaml
    return yaml.safe_load(PLAN.read_text(encoding="utf-8"))


def signatures(db: DB) -> dict[str, str]:
    """会社ごとの「変化の目印」: 決算・四半期・予想・関係会社・人事の最新の日付をつないだもの。変わったら深掘りし直す。"""
    got = []
    for f, col in (("financials_construction.parquet", "filed_on"), ("financials_interim_construction.parquet", "period_end"),
                   ("forecast_construction.parquet", "announced_on"), ("affiliate_construction.parquet", "period"),
                   ("jinji_construction.parquet", "announced_on")):
        got.append(dict(db.q(f, f"select corp_no, cast(max({col}) as varchar) from {{f}} group by 1")))
    parts = {c: [g.get(c) or "" for g in got] for c in set().union(*got)}
    return {c: "|".join(v) for c, v in parts.items()}


def revenues(db: DB) -> dict[str, float]:
    return dict(db.q("financials_construction.parquet",
                     "select corp_no, arg_max(value, period_end) from {f} where metric = 'revenue' group by 1"))


def short_name(name: str) -> str:
    return re.sub(r"^(株式会社|\(株\))\s*|\s*(株式会社|\(株\))$", "", name).strip()


def all_groups(db: DB) -> dict[str, dict]:
    """業界区分（groups.json）に、区分の無い建設会社（有報を出している建設業・Gビズインフォの業種が建設業で決算がある会社）を
    「_others: その他の建設会社」として足したもの。"""
    gs = {g["id"]: g for g in groups()}
    known = {m["corp_no"] for g in gs.values() for m in g.get("members", [])}
    y = {r[0] for r in db.q("officer_construction.parquet", "select distinct corp_no from {f}")}
    d = {r[0] for r in db.q("gbiz_profile_construction.parquet", "select corp_no from {f} where industry like 'D%'")}
    rev = revenues(db)
    others = [c for c in (y | d) - known if c in rev or c in y]
    names = dict(db.q("companies_construction.parquet", "select corp_no, name from {f}"))
    ms = sorted(({"corp_no": c, "short": short_name(names[c])} for c in others if c in names), key=lambda m: -(rev.get(m["corp_no"]) or 0))
    gs["_others"] = {"id": "_others", "name": "その他の建設会社", "members": ms}
    return gs


def choose(db: DB, st: dict, today: dt.date) -> list[dict]:
    plan = load_plan()
    day = (plan.get("days") or {}).get(WD[today.weekday()])
    if not day:
        return []
    gap = int(plan.get("min_gap_days", 21))
    changed_gap = int(plan.get("changed_gap_days", 7))
    gs = all_groups(db)
    cands: dict[str, dict] = {}
    for gid in day.get("groups", []):
        for m in gs.get(gid, {}).get("members", []):
            cands.setdefault(m["corp_no"], {"corp_no": m["corp_no"], "short": m["short"], "group": gs[gid]["name"]})
    sig, rev = signatures(db), revenues(db)

    def key(c):
        s = st.get(c["corp_no"])
        if not s:
            return (1, -(rev.get(c["corp_no"]) or 0), "")
        age = (today - dt.date.fromisoformat(s["built"][-1])).days
        changed = s.get("signature") != sig.get(c["corp_no"], "")
        if age < (changed_gap if changed else gap):
            return (9, 0, "")
        return (0 if changed else 2, -(rev.get(c["corp_no"]) or 0) if changed else 0, s["built"][-1])
    ranked = sorted(cands.values(), key=key)
    picked = [c for c in ranked if key(c)[0] < 9][: int(day.get("per_day", 3))]
    for c in picked:
        c["reason"] = {0: "変化あり", 1: "初めて", 2: "前回が古い"}[key(c)[0]]
        c["signature"] = sig.get(c["corp_no"], "")
    return picked


def build(db: DB, targets: list[dict], today: dt.date, st: dict) -> list[dict]:
    sig = None
    metas = []
    for t in targets:
        prev = st.get(t["corp_no"])
        md, meta, facts = build_one(db, t["corp_no"], t["short"], today, prev)
        d = REPORTS / "companies" / t["corp_no"]
        d.mkdir(parents=True, exist_ok=True)
        (d / f"{today}.md").write_text(md)
        (REPORTS / f"{meta['id']}.md").write_text(md)
        if "signature" not in t:
            sig = sig or signatures(db)
        built = [x for x in (prev or {}).get("built", []) if x != str(today)] + [str(today)]
        st[t["corp_no"]] = {"corp_no": t["corp_no"], "short": t["short"], "built": built,
                            "signature": t.get("signature") or sig.get(t["corp_no"], ""), "facts": facts}
        metas.append(meta)
        print(f"{t['short']}（{t.get('reason', '指定')}）: public/reports/companies/{t['corp_no']}/{today}.md", file=sys.stderr)
    return metas


def write_overview(db: DB, st: dict, today: dt.date):
    """深掘りした会社と、次に回る予定の一覧（public/reports/company-deep.md）。"""
    plan = load_plan()
    gs = all_groups(db)
    L = ["# 主要企業の深掘り（一覧と予定）", "",
         f"<sub>{today} 時点。曜日ごとにその業界の会社を順に深掘りし、決算・予想・人事などの変化があった会社を先に回します"
         f"（計画: ontology/company_deep.yaml）。過去の版は残しています。</sub>", ""]
    for wd, day in (plan.get("days") or {}).items():
        names = [gs[g]["name"] for g in day.get("groups", []) if g in gs]
        L += [f"## {wd}曜: " + "・".join(names) + f"（1日 {day.get('per_day')}社）", ""]
        rows, seen = [], set()
        for g in day.get("groups", []):
            for m in gs.get(g, {}).get("members", []):
                if m["corp_no"] in seen:
                    continue
                seen.add(m["corp_no"])
                s = st.get(m["corp_no"])
                rows.append([f"[{m['short']}](#report=company-{m['corp_no']})" if s else m["short"], gs[g]["name"],
                             s["built"][-1] if s else "まだ", len(s["built"]) if s else 0])
        done = sum(1 for r in rows if r[2] != "まだ")
        L += [f"{len(rows)}社のうち {done}社 深掘り済み", "", table(["会社", "業界", "最新の深掘り", "回数"], rows), ""]
    other = [s for c, s in st.items() if not any(c == m["corp_no"] for d in (plan.get("days") or {}).values()
                                                    for g in d.get("groups", []) for m in gs.get(g, {}).get("members", []))]
    if other:
        L += ["## 計画の外で深掘りした会社", "", table(["会社", "最新の深掘り", "回数"],
                                                  [[f"[{s['short']}](#report=company-{s['corp_no']})", s["built"][-1], len(s["built"])] for s in other]), ""]
    (REPORTS / "company-deep.md").write_text("\n".join(L))
    return {"id": "company-deep", "title": "主要企業の深掘り（一覧と予定）", "date": str(today),
            "keywords": ["深掘り", "一覧"], "kind": "company_index"}


def write_index(metas: list[dict]):
    p = REPORTS / "index.json"
    j = json.loads(p.read_text()) if p.exists() else {"reports": []}
    ids = {m["id"] for m in metas}
    j["reports"] = [r for r in j.get("reports", []) if r.get("id") not in ids] + metas
    p.write_text(json.dumps(j, ensure_ascii=False, indent=1) + "\n")


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--asof")
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("add")
    a1.add_argument("names", nargs="+")
    sub.add_parser("all")  # 計画の全社を今すぐ作る（最初の一回や、レポートの形を変えたとき）
    a2 = sub.add_parser("plan")
    a2.add_argument("--dry", action="store_true")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.asof) if a.asof else dt.datetime.now(JST).date()
    db, st = DB(), load_state()
    if a.cmd == "add":
        targets = []
        for n in a.names:
            r = resolve(db, n)
            if not r:
                raise SystemExit(f"見つかりません: {n}")
            targets.append({"corp_no": r[0], "short": r[1]})
    elif a.cmd == "all":
        gs, plan = all_groups(db), load_plan()
        seen, targets = set(), []
        for day in (plan.get("days") or {}).values():
            for g in day.get("groups", []):
                for m in gs.get(g, {}).get("members", []):
                    if m["corp_no"] not in seen:
                        seen.add(m["corp_no"])
                        targets.append({"corp_no": m["corp_no"], "short": m["short"], "reason": "全社"})
    else:
        if last_plan() == str(today) and not a.dry:  # ワークフローは1日に何度も動く。計画で回すのは1日1回
            print(f"{today} の分は作成済み", file=sys.stderr)
            return
        targets = choose(db, st, today)
        for t in targets:
            print(f"{WD[today.weekday()]}曜の深掘り: {t['short']}（{t['group']}・{t['reason']}）", file=sys.stderr)
        if a.dry:
            return
    metas = build(db, targets, today, st)
    save_state(st, str(today) if a.cmd == "plan" else None)
    write_index(metas + [write_overview(db, st, today)])


if __name__ == "__main__":
    main()
