"""「つながりをたどる」検索（public/views/trace.js・trace-core.js）が読む1枚のグラフを public/data/views/trace.json に作る。

公開時に pages.yml が views_export.py のあとに動かす（生成物はコミットしない）。ネットには出ない。

入れる線（すべて公開済みの public/data/ から）
  edges.parquet の会社・発注者・役員・物件の線（scripts/edges.py）
  tech     会社 → 技術。ontology/tech.yaml の語が、特許・ニュース・プレスリリース・補助金・落札した工事・物件の名前に出たもの
  partner  会社 → 会社/相手先。ニュースの見出しの「AとBが協業」「A×B」「Bと提携／A」から読み取った協業・共同開発（推定 C）
  conews   会社 ― 会社。同じ見出しに2回以上一緒に出た（推定 C。取引があるとは限らない）

形: {asof, nodes: {id[], t[], n[]}, attr: {列: 値}, rels: {種類: {a[], b[], n[], d[], c, x[]}}, urls[], techs, techGroups, sizes}
  a/b はノードの番号、n は回数（株は比率）、d は新しい方の年月、c は確からしさ（A/B/C を線の数だけ並べた文字）、
  x は根拠（文字か、[見出し, 日付, 出典, url の先頭の番号, 残り]の並び）

  python scripts/trace_export.py            # 書き出す
  python scripts/trace_export.py backtest   # 「次に競いそうな会社」の当たり具合を、過去の入札で確かめる
"""
from __future__ import annotations

import json
import math
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "public" / "data"
OUT = DATA / "views" / "trace.json"
CORP_WORDS = re.compile(r"株式会社|有限会社|合同会社|合資会社|合名会社|\(株\)|（株）|㈱|\(有\)|（有）")
# 上場していない会社でも、見出しの社名の当て違いが起きにくい名前（graph.js の SURE_NAME と同じ）
SURE = re.compile(r"建設|組$|工務店|工業|土木|電設|設備|ハウス|ホーム|住宅|道路|舗装|技研|エンジニアリング|ゼネコン")
NFKC = lambda s: unicodedata.normalize("NFKC", s or "")  # noqa: E731
con = duckdb.connect()


def rows(sql: str, *files: str):
    cur = con.execute(sql.format(*[f"'{DATA / (f + '.parquet')}'" for f in files]))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def have(f: str) -> bool:
    return (DATA / f"{f}.parquet").exists()


# ---------------------------------------------------------------- 見出しから協業の相手を読む
COOP = re.compile(r"協業|提携|共同(?:開発|研究|実証|運営|出資|で)|資本参加|出資|共働|開発着手|開発に着手|協働|連携(?!協定|強化を|を要望)|実証実験|実証$|タッグ")
NOT_COOP = re.compile(r"災害|防災協定|意見交換|要望|包括連携協定|まちづくり|協定で|市民|随契|ＪＶ|JV|落札|協会|建協|組合|人事")
SEP = r"[/／、,=＝|｜「『\s]"
NAME = r"[^/／、,=＝|｜「」『』()（）\s×・とがをにではも]{2,18}"
PAIR = re.compile(rf"^({NAME}(?:・{NAME})?)(?:と|×|、|・)({NAME})(?:ら(?:\d+者)?|が|と|で|、|/|／|=|＝|,|$)")
TAIL = re.compile(rf"(?:^|[/／、])({NAME})と(?:業務|資本業務|資本|戦略的?)?(?:提携|協業|共同開発|共同研究|連携|共同実証).*[/／]({NAME})(?:ら)?$")
BACK = re.compile(rf"^({NAME})(?:／|/|、)({NAME})と(?:業務|資本業務|資本|戦略的?)?(?:提携|協業|共同開発|共同研究|共同で|連携して|共同実証)")
# 会社・大学ではない語
NOT_ORG = re.compile(r"(?:[市県区町村省局庁都府国協会連]|団体|組合|業界|企業|各社|スタートアップ|ゼネコン|メーカー|大手|自治体|者|社|課題|技術|事業|工事|現場|開発|関連|地域|民間|学校|高校|整備|住民|大臣|モデル|システム|サービス|ロボット|施工|建設業|連携|協定|締結|生|向け|化|発表|学会|支援|活用|ビル|住宅地|モデルハウス|ネオポリス|拡大|協業|人材|など|販売|金融機関|計画|設計|製品|商品|建材|建物)$"
                     r"|^(?:AI|DX|IT|ICT|BIM|CIM|GX|ZEH|ZEB|IoT|官民|産学|産官学|日本|世界|海外|米国?|中国|台湾|東京|大阪|国|県|市|\d.*)$|^[ぁ-ん]{2,4}$|\d{2,}|年|月|円|%")


TIED = re.compile(r"^(?:が|、|で|/|／|=|＝|,|も|、?\d+者が?)?\s*(?:業務|資本業務|資本・業務|資本|戦略的?|包括|販売|技術)?(?:提携|協業|共同|共働|協働|連携|タッグ|実証|AI分野)")


def partner_names(title: str) -> tuple[list[str], bool]:
    """見出し → (協業している当事者の名前, つなぎ方がはっきりしているか)。読み取れなければ空。
    「AとBが提携」「A×B」は、はっきりしている。「A、B／共同で…」は B が話題の語のことも多いので、両方とも知っている会社のときだけ使う。"""
    t = re.sub(r"^【[^】]*】", "", NFKC(title).strip())
    if not (COOP.search(t) or "×" in t[:30]) or NOT_COOP.search(t):
        return [], False
    for pat in (PAIR, TAIL, BACK):
        m = pat.search(t)
        if m and (pat is not PAIR or COOP.search(t[m.end(1):]) or "×" in t[:m.end()]):
            names = [x.strip("・ ") for g in m.groups() for x in (g.split("・") if pat is PAIR else [g])]
            names = [re.sub(r"(?:提携|ら|グループ|コラボ)$", "", x) for x in names]
            if all(len(x) >= 2 and not NOT_ORG.search(x) for x in names):
                joint = t[m.end(1):m.start(2)]
                return names, pat is not PAIR or joint == "と" and bool(TIED.search(t[m.end(2):]))
    return [], False


# ---------------------------------------------------------------- グラフ
class Graph:
    def __init__(self):
        self.ids, self.types, self.names, self.at = [], [], [], {}
        self.rels = defaultdict(list)
        self.urls = {}

    def node(self, key: str, typ: str, name: str | None) -> int:
        i = self.at.get(key)
        if i is None:
            i = self.at[key] = len(self.ids)
            self.ids.append(key if typ != "c" else key)
            self.types.append(typ)
            self.names.append(name)
        elif name and not self.names[i]:
            self.names[i] = name
        return i

    def url(self, u: str | None):
        head, tail = re.match(r"(.*?)([^/=]*/?)$", u or "").groups()
        return [self.urls.setdefault(head, len(self.urls)), tail]

    def add(self, rel, a, b, n=1, d=None, conf="B", x=None):
        self.rels[rel].append((a, b, n, str(d)[:7] if d else "", conf or "C", x))


def build() -> dict:
    onto = json.loads((DATA / "ontology.json").read_text(encoding="utf-8"))
    tech = onto["tech"]
    comp = {r["corp_no"]: r for r in rows("SELECT corp_no, name, pref_name, sec_code, kyoka_trades FROM {0}", "companies_construction")}
    short = {c["corp_no"]: c["short"] for c in onto["companies"]}
    G = Graph()

    def strip(name):
        return CORP_WORDS.sub("", NFKC(name)).strip()

    def co(corp, name=None):
        return G.node(corp, "c", short.get(corp) or (strip(comp[corp]["name"]) if corp in comp else None) or (strip(name) if name else None))

    def sure(corp):
        return corp in short or (corp in comp and (comp[corp]["sec_code"] or SURE.search(strip(comp[corp]["name"]))))

    # 名前 → 法人番号（見出しの相手先を会社に結ぶ）。同じ名前が2社以上なら、上場か辞書の会社だけ
    by_name = defaultdict(set)
    for c, r in comp.items():
        by_name[strip(r["name"]).lower()].add(c)
    alias = {}
    for c in onto["companies"]:
        for w in [c["short"], *c["aliases"], *c["former_names"], *c["aliases_en"]]:
            alias[NFKC(w).lower()] = c["corp_no"]
    org_by_word, org_legal = {}, {}
    for o in tech["orgs"]:
        hit = by_name.get(strip(o["legal"]).lower(), set()) if o.get("legal") else set()
        org_legal[o["id"]] = next(iter(hit)) if len(hit) == 1 else None
        for w in o["names"]:
            org_by_word[NFKC(w).lower()] = o

    def org_node(o):
        return co(org_legal[o["id"]]) if org_legal[o["id"]] else G.node("o:" + o["id"], "o", o["name"])

    def resolve(name):
        """見出しの名前 → (ノード, 知っている会社か)"""
        k = NFKC(name).lower()
        if k in alias:
            return co(alias[k]), True
        if k in org_by_word:
            return org_node(org_by_word[k]), True
        ends = [(m.end(), o) for o, p in orgs for m in p.finditer(NFKC(name))]
        if ends:                         # 「東大発AIスタートアップの燈」のように前に説明が付く相手先は、いちばん後ろの名前
            return org_node(max(ends, key=lambda x: x[0])[1]), True
        cs = by_name.get(k, set())
        if len(cs) > 1:
            cs = {c for c in cs if comp[c]["sec_code"]}
        if len(cs) == 1:
            return co(next(iter(cs))), True
        return None, False

    # ---- edges.parquet
    keep = {"parent_of": "parent", "merged_into": "merged", "won_from": "won", "jv_with": "jv", "bid_against": "rival", "shareholder_of": "holder",
            "holds_shares_of": "xhold", "officer_of": "officer", "builds": "builds", "designs": "designs", "orders": "orders", "built_for": "client",
            "sanctioned_by": "sanction", "commended_by": "award", "subsidized_by": "subsidy", "procured_by": "procure"}
    for e in rows("SELECT a, a_type, rel, b, b_type, a_name, b_name, coalesce(valid_to, valid_from)::VARCHAR d0, valid_from::VARCHAR d1, n, amount, confidence, source_url, evidence FROM {0}", "edges"):
        rel = keep.get(e["rel"])
        if not rel:
            continue
        # 閉鎖した会社どうしの合併は、許可業者などの「会社」が片方に残るものだけでも数が多い。合併先は必ず残す
        T = {"company": "c", "person": "p", "agency": "a", "project": "b"}
        ends = []
        for k, t, nm in ((e["a"], e["a_type"], e["a_name"]), (e["b"], e["b_type"], e["b_name"])):
            ends.append(co(k, nm) if t == "company" else G.node(f"{T[t]}:{k}", T[t], nm or k))
        x, n = e["evidence"] or "", e["n"] or 1
        if rel in ("holder", "parent"):
            n = round(e["amount"], 1) if e["amount"] else 0
        elif rel == "xhold":
            n = round(e["amount"] or 0)
        elif rel in ("won", "subsidy", "procure"):
            x = round((e["amount"] or 0) / 1e6)      # 百万円
        elif rel == "rival":
            m = re.findall(r"落札 (\d+)回 対 (\d+)回", x)
            x = [sum(int(p[0]) for p in m), sum(int(p[1]) for p in m)]
        elif rel in ("sanction", "builds", "designs", "orders"):
            x = [x[:90], *G.url(e["source_url"])]
        elif rel == "merged":
            x = 0
        else:
            x = x[:80]
        # 処分は決めた日（valid_from）。ほかは新しい方
        G.add(rel, *ends, n, e["d1"] if rel == "sanction" else e["d0"] or e["d1"], e["confidence"], x)

    # ---- 技術
    techs = [(t["id"], re.compile(t["match"], re.I), re.compile(t["not"], re.I) if t.get("not") else None) for t in tech["techs"]]
    for t in tech["techs"]:
        G.node("t:" + t["id"], "t", t["name"])
    any_tech = re.compile("|".join(f"(?:{t['match']})" for t in tech["techs"]), re.I)

    def tags(title):
        s = NFKC(title)
        if not any_tech.search(s):
            return []
        return [i for i, m, no in techs if m.search(s) and not (no and no.search(s))]

    hits = defaultdict(lambda: {"p": 0, "n": 0, "r": 0, "s": 0, "w": 0, "d": "", "x": [], "seen": set()})

    def hit(node, title, date, src, label, url):
        for t in tags(title):
            h = hits[(node, t)]
            k = re.sub(r"\W", "", NFKC(title))[:24]
            if k in h["seen"]:
                continue
            h["seen"].add(k)
            h[src] += 1
            h["d"] = max(h["d"], str(date or "")[:7])
            h["x"].append((str(date or ""), src, title[:80], label, url))

    sure_memo = {}
    conews = defaultdict(lambda: [0, "", None])
    def word(w):
        w = NFKC(w)
        if w.isascii():
            return rf"(?<![A-Za-z0-9]){re.escape(w)}(?![A-Za-z0-9])"
        if len(w) > 2:
            return re.escape(w)
        return rf"(?<![一-龠々]){re.escape(w)}(?:(?=発)|(?![一-龠々]))"      # 「燈」「東大」は「街路燈」「東大阪」に当てない
    orgs = [(o, re.compile("|".join(word(w) for w in o["names"]))) for o in tech["orgs"]]
    # フィジカルAIの担い手（ontology/physical_ai.yaml の players）。tech.yaml の orgs と同じ相手は二重に足さない
    known = {NFKC(w).lower() for o in tech["orgs"] for w in [o["name"], *o["names"]]}
    pj = ROOT / "scripts" / "physical_ai.json"
    for p in json.loads(pj.read_text(encoding="utf-8"))["players"] if pj.exists() else []:
        if NFKC(p["name"]).lower() not in known:
            hit1 = by_name.get(strip(p["name"]).lower(), set())
            o = {"id": "pa:" + p["name"], "name": p["name"], "names": [p["name"]]}
            org_legal[o["id"]] = next(iter(hit1)) if len(hit1) == 1 and p.get("country") == "日本" else None
            org_by_word[NFKC(p["name"]).lower()] = o
            orgs.append((o, re.compile(p["regex"])))
    any_org = re.compile("|".join(f"(?:{p.pattern})" for _, p in orgs))
    partners = {}

    def partner(nodes, r):
        for i, a in enumerate(nodes):
            for b in nodes[i + 1:]:
                if a != b:
                    k = (min(a, b), max(a, b))
                    p = partners.setdefault(k, {"n": 0, "d": "", "x": [], "seen": set()})
                    s = re.sub(r"\W", "", NFKC(r["title"]))[:10]
                    if s in p["seen"]:
                        continue
                    p["seen"].add(s)
                    p["n"] += 1
                    p["d"] = max(p["d"], r["d"][:7])
                    p["x"].append((r["d"], "n", r["title"][:80], r["media"], r["url"]))

    for r in rows("SELECT date::VARCHAR d, title, media, url, corp_nos, lang FROM {0}", "news"):
        cs = []
        t = NFKC(r["title"])
        for c in dict.fromkeys(re.split(r"[ ,;|]+", r["corp_nos"] or "")):
            if c and c not in sure_memo:
                sure_memo[c] = bool(sure(c))
            # 辞書にない会社は、社名が長い語の一部（「宇宙建設技術」の宇宙建設）なら当て違いとみなす
            if c and sure_memo[c] and (c in short or re.search(re.escape(strip(comp[c]["name"])) + r"(?![一-龠々ァ-ヶーA-Za-z])", t)):
                cs.append(co(c))
        os_ = [org_node(o) for o, p in orgs if p.search(t)] if any_org.search(t) else []
        nodes = list(dict.fromkeys(cs + os_))
        for n in nodes:
            hit(n, r["title"], r["d"], "n", r["media"], r["url"])
        for i, a in enumerate(nodes):
            for b in nodes[i + 1:]:
                w = conews[(min(a, b), max(a, b))]
                w[0] += 1
                if r["d"] > w[1]:
                    w[1], w[2] = r["d"], r
        names, tied = partner_names(r["title"]) if r["lang"] == "ja" else ([], False)
        got = [resolve(x) for x in names]
        if names and (all if not tied else any)(k for _, k in got):
            partner([g if k else G.node("o:" + NFKC(nm), "o", nm) for (g, k), nm in zip(got, names)], r)
        elif len(nodes) == 2 and re.search(r"協業|提携|共同開発|共同研究|×", t) and not NOT_COOP.search(t):
            partner(nodes, r)

    for (a, b), (n, d, r) in conews.items():
        if n >= 2:
            G.add("conews", a, b, n, d, "C", [[r["title"][:80], d, r["media"], *G.url(r["url"])]])
    for (a, b), p in partners.items():
        G.add("partner", a, b, p["n"], p["d"], "C", [[t, d, m, *G.url(u)] for d, _, t, m, u in sorted(p["x"], reverse=True)[:3]])

    if have("event_construction"):
        for r in rows("SELECT corp_no, occurred_on::VARCHAR d, title, url, publisher FROM {0}", "event_construction"):
            if r["corp_no"] in comp:
                hit(co(r["corp_no"]), r["title"], r["d"], "r", "各社の発表" if r["publisher"] == "自社サイト" else r["publisher"], r["url"])
    for r in rows("SELECT corp_no, filed::VARCHAR d, title FROM {0} WHERE ip_type = '特許'", "gbiz_patent_construction") if have("gbiz_patent_construction") else []:
        if r["corp_no"] in comp and tags(r["title"]):
            hit(co(r["corp_no"]), r["title"], r["d"], "p", "特許（出願日）", None)
    for r in rows("SELECT corp_no, date::VARCHAR d, title, agency FROM {0} WHERE NOT gone", "gbiz_subsidy_construction") if have("gbiz_subsidy_construction") else []:
        if r["corp_no"] in comp and tags(r["title"]):
            hit(co(r["corp_no"]), r["title"], r["d"], "s", f"補助金（{r['agency']}）", "https://info.gbiz.go.jp/")
    for f, ag in (("tender_construction", "bureau_name"), ("tender_local", "agency_name")):
        for r in rows(f"SELECT winner_corp_no c, coalesce(contract_date, bid_date)::VARCHAR d, title, {ag} ag, source_url FROM {{0}} WHERE winner_corp_no IS NOT NULL", f) if have(f) else []:
            if r["c"] in comp and tags(r["title"]):
                hit(co(r["c"]), r["title"], r["d"], "w", f"落札した工事（{r['ag']}）", r["source_url"])
    for (n, t), h in hits.items():
        xs = sorted(h["x"], reverse=True)
        best = []                       # 出どころの違うものを先に3つ
        for s in "nrpsw":
            best += [x for x in xs if x[1] == s][:1]
        best = (best + [x for x in xs if x not in best])[:3]
        G.add("tech", n, G.at["t:" + t], h["p"] + h["n"] + h["r"] + h["s"] + h["w"], h["d"], "B",
              [[h[k] for k in "pnrsw"], [[x[2], x[0], x[3], *G.url(x[4])] for x in best]])

    # 国交省「建設分野のフィジカルAI活用推進コンソーシアム」の会員名簿（scripts/physical_ai.py）
    mp = DATA / "physical_ai_members.json"
    if mp.exists():
        m = json.loads(mp.read_text(encoding="utf-8"))
        club = G.node("a:club:physical_ai", "a", "フィジカルAI活用推進コンソーシアム")
        for x in m["members"]:
            if x.get("corp_no") and x.get("last_seen", m["asof"]) >= m["asof"]:
                G.add("member", co(x["corp_no"], x["name"]), club, 1, m["asof"], "B", [["会員名簿に記載", *G.url(m["source"])]][0])

    # ---- 名前の分からない会社（建設関連の外）は線ごと落とす。どこにもつながらない点も落とす
    ok = [bool(n) for n in G.names]
    used = set()
    rels = {}
    for rel, es in G.rels.items():
        es = sorted((e for e in es if ok[e[0]] and ok[e[1]] and e[0] != e[1]), key=lambda e: (e[0], e[1]))
        rels[rel] = es
        used.update(i for e in es for i in e[:2])
    order = sorted(used)
    new = {o: i for i, o in enumerate(order)}
    trades = onto["trades"]
    abbr = {t["abbr"]: i for i, t in enumerate(trades)}
    prefs = [p["name"] for p in onto["places"]["prefectures"]]
    pi = {p: i for i, p in enumerate(prefs)}
    pref, tr, listed = [], [], []
    for o in order:
        r = comp.get(G.ids[o]) if G.types[o] == "c" else None
        pref.append(pi.get(r["pref_name"], -1) if r else -1)
        listed.append("1" if r and r["sec_code"] else "0")
        tr.append(".".join(str(abbr[a]) for a in (re.sub(r"\(.*?\)|特|般", "", x).strip() for x in re.split(r"[,、 ]", r["kyoka_trades"] or "")) if a in abbr) if r else "")
    patents = {r["corp_no"]: r["patents"] for r in rows("SELECT corp_no, patents FROM {0} WHERE patents > 0", "gbiz_profile_construction")} if have("gbiz_profile_construction") else {}
    out = {
        "asof": max(r["d"] for r in rows("SELECT max(date)::VARCHAR d FROM {0}", "news")),
        "nodes": {"id": [G.ids[o] for o in order], "t": "".join(G.types[o] for o in order), "n": [G.names[o] for o in order]},
        "prefs": prefs, "trades": [t["name"] for t in trades],
        "attr": {"pref": pref, "trade": tr, "listed": "".join(listed), "patents": [patents.get(G.ids[o], 0) for o in order]},
        "rels": {k: {"a": [new[e[0]] for e in es], "b": [new[e[1]] for e in es], "n": [e[2] for e in es], "d": [e[3] for e in es],
                     "c": "".join(e[4] for e in es), "x": [e[5] for e in es]} for k, es in rels.items()},
        "urls": list(G.urls),
        "check": backtest() if have("bidder_construction") and have("bidder_local") else None,
    }
    return out


# ---------------------------------------------------------------- 当たり具合の確かめ
def backtest():
    """ある日までの入札で「まだ当たっていないが次に競いそうな会社」を出し、その後の入札で本当に当たったかを見る。
    点の付け方は public/views/trace-core.js の nextRivals と同じ（共通の競争相手。相手の多い会社は軽く）。"""
    bids = []
    for t, b, d in (("tender_construction", "bidder_construction", "coalesce(bid_date, contract_date)"), ("tender_local", "bidder_local", "coalesce(bid_date, contract_date)")):
        bids += [(r["tender_id"], r["corp_no"], r["d"]) for r in rows(
            f"SELECT DISTINCT b.tender_id, b.corp_no, {d}::VARCHAR d FROM {{0}} b JOIN {{1}} t USING (tender_id) WHERE b.corp_no IS NOT NULL", b, t) if r["d"]]
    days = sorted({d for _, _, d in bids})
    cut = sorted(d for _, _, d in bids)[int(len(bids) * .75)]
    def pairs(rows_):
        by = defaultdict(set)
        for t, c, _ in rows_:
            by[t].add(c)
        n = Counter()
        for cs in by.values():
            cs = sorted(cs)
            for i, a in enumerate(cs):
                for b in cs[i + 1:]:
                    n[(a, b)] += 1
        return n
    old, new = pairs([b for b in bids if b[2] < cut]), pairs([b for b in bids if b[2] >= cut])
    adj = defaultdict(dict)
    for (a, b), n in old.items():
        if n >= 2:                      # 画面の線と同じく2回以上
            adj[a][b] = adj[b][a] = n
    met = defaultdict(set)
    for a, b in old:
        met[a].add(b); met[b].add(a)
    later = defaultdict(set)
    for a, b in new:
        later[a].add(b); later[b].add(a)
    base_n = base_hit = near_n = near_hit = 0
    pref = {r["corp_no"]: r["pref_name"] for r in rows("SELECT corp_no, pref_name FROM {0}", "companies_construction")}
    K, hit, tot, firms, atleast = 5, 0, 0, 0, 0
    everyone = [c for c in adj if c in later]
    for a in everyone:
        s = Counter()
        for m, w in adj[a].items():
            for b, w2 in adj[m].items():
                if b != a and b not in met[a]:
                    s[b] += math.log1p(w) * math.log1p(w2) / math.log(2 + len(adj[m]))
        top = [b for b, _ in s.most_common(K)]
        if len(top) < K:
            continue
        firms += 1
        h = sum(b in later[a] for b in top)
        hit += h; tot += K; atleast += h > 0
        pool = [b for b in everyone if b != a and b not in met[a]]
        base_n += len(pool); base_hit += sum(b in later[a] for b in pool)
        near = [b for b in pool if pref.get(b) == pref.get(a)]      # くじ引きより厳しい比べ方: 同じ県の会社から選ぶ
        near_n += len(near); near_hit += sum(b in later[a] for b in near)
    r = {"cut": cut, "from": days[0], "to": days[-1], "firms": firms, "precision_at_5": round(hit / tot, 4), "any_hit": round(atleast / firms, 4),
         "same_pref": round(near_hit / near_n, 4), "random": round(base_hit / base_n, 5), "lift": round(hit / tot / (base_hit / base_n), 1)}
    print(json.dumps(r, ensure_ascii=False))
    return r


def main():
    if sys.argv[1:] == ["backtest"]:
        backtest()
        return
    out = build()
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    print(f"点 {len(out['nodes']['id']):,}・線 {sum(len(r['a']) for r in out['rels'].values()):,} {json.dumps({k: len(r['a']) for k, r in out['rels'].items()})}・{OUT.stat().st_size / 1e6:.1f}MB")


if __name__ == "__main__":
    main()
