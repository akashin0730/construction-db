"""会社の深掘り: 1社について DB に貯まったものを全部横断して、1枚の Markdown にまとめる。

決算・四半期・業績予想の修正・セグメント・同業比較・M&A と関係会社の出入り・株主と持ち合い・役員と人事・
プレスリリース・ニュース・特許・国との関係（補助金・表彰・契約）・物件と入札・働く人・グループ会社を1社分集め、
数字から自動で「注目点」を挙げる。新しいデータが入るたびに作り直すので、レポートが古くならない。

  python scripts/company_deep.py add 住友林業 [積水ハウス ...]   # 会社を足して作る（略称・商号・法人番号のどれでも）
  python scripts/company_deep.py build                           # 足した会社を全部作り直す（毎朝のワークフロー）

出力: public/reports/company-<法人番号>.md と public/reports/index.json の1行
      （検索窓で「住友林業 深掘り」「住友林業」と打つとレポートとして出る）。
対象の会社: public/reports/companies.json（add で増える。手で直してもよい）。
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
    return r[0][0], re.sub(r"^(株式会社|\(株\))|(株式会社|\(株\))$", "", r[0][1])


def peers(corp: str) -> tuple[str, list[dict]]:
    for g in groups():
        ms = g.get("members", [])
        if any(m["corp_no"] == corp for m in ms):
            return g["name"], ms
    return "", []


# ---------------------------------------------------------------- 1社のレポート

def build_one(db: DB, corp: str, short: str, today: dt.date) -> tuple[str, dict]:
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

    # 同業
    gname, members = peers(corp)
    peer_rows = []
    for m in members:
        r = db.q("financials_construction.parquet", "select period_end, metric, value from {f} where corp_no = ? and "
                 "metric in ('revenue','operating_income','net_income') and period_end >= (select max(period_end) from {f} "
                 "where corp_no = ? and metric = 'revenue') - interval 13 month", [m["corp_no"], m["corp_no"]])
        d: dict[dt.date, dict] = {}
        for pe, mt, v in r:
            d.setdefault(pe, {})[mt] = v
        if not d:
            continue
        ks = sorted(d)
        a, b = d[ks[-1]], (d[ks[-2]] if len(ks) > 1 else {})
        peer_rows.append((m["short"], ks[-1], a.get("revenue"), pct(a.get("revenue"), b.get("revenue")),
                          a.get("operating_income"), a.get("net_income"), m["corp_no"] == corp))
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
    new_aff = [r for r in aff if r[1] == "加わった"][:5]
    if new_aff:
        notes.append("最近加わった関係会社: " + "、".join(f"{r[2]}（{r[0]}）" for r in new_aff))
    fin_words = re.compile(r"社債|シンジケートローン|借入|増資|自己株式|株式取得|子会社化|子会社の設立|買収|株式.*売却|有価証券売却|譲渡|特別利益|特別損失|減損|業績予想の修正")
    fin_ev = [r for r in ev if fin_words.search(r[2] or "") and not re.search(r"ランキング|受賞|仲介", r[2] or "")][:8]
    if fin_ev:
        notes.append("お金・M&Aに関わる最近の開示: " + "／".join(f"{r[0]:%Y-%m-%d} {r[2][:45]}" for r in fin_ev))
    if jin_top:
        notes.append(f"経営陣の人事（直近の発表 {jin_top[0][0]}）: " + "、".join(f"{r[2]} → {r[3][:24]}" for r in jin_top[:4]))
    if held_by:
        notes.append("株主になっている先: " + "、".join(f"{n}（{r:.1f}%）" for n, r, _ in held_by[:5]))

    # ---------------------------------------------------------------- Markdown
    L: list[str] = [f"# {short}の深掘り", "",
                    f"<sub>{today:%Y-%m-%d} 時点で DB にあるものから自動で作成。データが増えると毎朝作り直します。"
                    f"法人番号 {corp}{f'・証券コード {sec}' if sec else ''}・{pref}{city}{street or ''}</sub>", ""]
    L += ["## 注目点", ""] + [f"- {n}" for n in notes] + [""]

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
                 f"{o / r * 100:.1f}%" if o and r else "—", oku(n)] for s, pe, r, g, o, n, me in peer_rows]
        L += [f"## 同業（{gname}）と比べる", "", table(["会社", "期", "売上高", "前期比", "営業利益", "営業利益率", "純利益"], rows), ""]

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
            L += [f"国の入札（地方整備局）: 参加 {bids[0][0]}件・落札 {bids[0][1]}件", ""]
        if bids_l and bids_l[0][0]:
            L += [f"自治体の入札: 参加 {bids_l[0][0]}件・落札 {bids_l[0][1]}件", ""]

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

    if grp or trades:
        L += ["## 建設業許可とグループ会社", ""]
        if trades:
            L += [f"{short}本体の許可: {trades}{'（特定あり）' if tokutei else ''}", ""]
        if grp:
            L += [table(["会社", "所在地", "許可業種", "資本金"],
                        [[n, c, t or "—", f"{cap / 1e5:,.1f}億円" if cap else "—"] for n, c, t, cap in grp[:15]]), ""]

    L += ["---", f"<sub>出典: EDINET（有報）・東証（決算短信）・各社サイトの発表・業界紙/海外誌の見出し・Gビズインフォ・国税庁法人番号・"
                 f"国交省の建設業許可・入札結果。画面: [{short}を検索]({SITE}#q={short})</sub>", ""]
    meta = {"id": f"company-{corp}", "title": f"{short}の深掘り", "date": str(today),
            "keywords": [short, "深掘り"], "corp_no": corp, "kind": "company"}
    return "\n".join(L), meta


# ---------------------------------------------------------------- 一覧

def load_targets() -> list[dict]:
    return json.loads(TARGETS.read_text()).get("companies", []) if TARGETS.exists() else []


def save_targets(ts: list[dict]):
    TARGETS.write_text(json.dumps({"_about": "会社の深掘りレポートを毎朝作り直す会社（scripts/company_deep.py add で増える）",
                                   "companies": ts}, ensure_ascii=False, indent=1) + "\n")


def write_index(metas: list[dict]):
    p = REPORTS / "index.json"
    j = json.loads(p.read_text()) if p.exists() else {"reports": []}
    ids = {m["id"] for m in metas}
    j["reports"] = [r for r in j.get("reports", []) if r.get("id") not in ids] + metas
    p.write_text(json.dumps(j, ensure_ascii=False, indent=1) + "\n")


def build(targets: list[dict], today: dt.date) -> list[dict]:
    db = DB()
    metas = []
    for t in targets:
        md, meta = build_one(db, t["corp_no"], t["short"], today)
        (REPORTS / f"{meta['id']}.md").write_text(md)
        metas.append(meta)
        print(f"{t['short']}: public/reports/{meta['id']}.md", file=sys.stderr)
    write_index(metas)
    return metas


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a1 = sub.add_parser("add")
    a1.add_argument("names", nargs="+")
    sub.add_parser("build")
    ap.add_argument("--asof")
    a = ap.parse_args(argv)
    today = dt.date.fromisoformat(a.asof) if a.asof else dt.datetime.now(JST).date()
    ts = load_targets()
    if a.cmd == "add":
        db = DB()
        for n in a.names:
            r = resolve(db, n)
            if not r:
                raise SystemExit(f"見つかりません: {n}")
            if all(t["corp_no"] != r[0] for t in ts):
                ts.append({"corp_no": r[0], "short": r[1]})
        save_targets(ts)
        build([t for t in ts if t["corp_no"] in {resolve(db, n)[0] for n in a.names}], today)
    else:
        build(ts, today)


if __name__ == "__main__":
    main()
