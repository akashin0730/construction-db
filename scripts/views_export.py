"""検索結果の4つの画面（会社・比べる・地図・動き。public/views/）が読むファイルを public/data/views/ に作る。

公開時に pages.yml が動かす（生成物はコミットしない）。ネットには出ない。無いときは画面が今までの表と一覧を出す。

  core.json         質問を画面に振り分けるための名前（会社・市区町村・業種・県ごとの物件の数）
  race.json         比べる: 会社×年度の決算
  news.json         動き: 直近26週の日本語の見出し
  projects.json     地図: 位置の分かる物件
  co/<00-99>.json   会社: 1社ぶんの決算・事業・予想・役員・経審・処分・見出し（法人番号の下2桁で分割）
  area/<県>.json    地図: 市区町村×業種の許可業者の数と、資本金の大きい会社

  python scripts/views_export.py
"""
import json
import re
import shutil
from collections import defaultdict
from pathlib import Path

import duckdb

DATA = Path(__file__).resolve().parent.parent / "public" / "data"
OUT = DATA / "views"
GEO = DATA / "geo"
FIN = ("revenue", "operating_income", "ordinary_income", "net_income")
RACE = ("revenue", "operating_income", "net_income", "equity_ratio", "avg_salary")
RACE_FROM = 2015
# 届出の表には桁違いの値がある（高さ165,237m・延べ178万㎡など）。これを超えるものは「分からない」として出す
MAX_HEIGHT, MAX_AREA = 400, 500_000
CORP_WORDS = re.compile(r"株式会社|有限会社|合同会社|合資会社|合名会社|\s")

con = duckdb.connect()


def rows(sql, *files):
    """{0} {1} … を public/data の Parquet に置き換えて読み、辞書のリストで返す。ファイルが無ければ空。"""
    paths = [DATA / f"{f}.parquet" for f in files]
    if not all(p.exists() for p in paths):
        print("無いので飛ばす:", *files)
        return []
    cur = con.execute(sql.format(*(f"'{p}'" for p in paths)))
    names = [d[0] for d in cur.description]
    return [dict(zip(names, r)) for r in cur.fetchall()]


def by_corp(sql, *files):
    out = defaultdict(list)
    for r in rows(sql, *files):
        out[r.pop("corp_no")].append(r)
    return out


def write(name, obj):
    path = OUT / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")


def fiscal_year(period):
    """4月から翌年3月までに終わる決算を同じ年度とみなす（2026-03 → 2025、2025-12 → 2025）。"""
    return int(period[:4]) - (int(period[5:7]) <= 3)


def financials():
    out = defaultdict(lambda: defaultdict(dict))
    for r in rows("SELECT corp_no, metric, period_end::VARCHAR p, value FROM {0} ORDER BY filed_on", "financials_construction"):
        if r["metric"] in FIN + RACE:
            out[r["corp_no"]][r["p"]][r["metric"]] = r["value"]
    return out


def company_files(corps, fin):
    base = {r["corp_no"]: r for r in rows("SELECT corp_no, name, coalesce(pref_name, '') || coalesce(city_name, '') AS place FROM {0}", "companies_construction") if r["corp_no"] in corps}
    segment = by_corp("SELECT corp_no, period, segment n, revenue r, profit p, profit_basis b FROM {0}", "segment_construction")
    forecast = by_corp("""SELECT corp_no, fy_end::VARCHAR fy, metric, value, announced_on::VARCHAR d, pdf_url u FROM {0}
        WHERE metric IN ('operating_income', 'net_income') AND value IS NOT NULL ORDER BY announced_on""", "forecast_construction")
    officer = by_corp("SELECT corp_no, period p, title t, name n, birth_ym b, career c FROM {0} WHERE title LIKE '%代表%'", "officer_construction")
    sanction = by_corp("SELECT corp_no, date::VARCHAR d, action, cause, agency, source_url u FROM {0} ORDER BY date DESC", "sanction_construction")
    keishin = by_corp("SELECT corp_no, trade t, score s, grade g, list_name l, as_of::VARCHAR d FROM {0} WHERE kind = '経営事項評価点数' ORDER BY score DESC", "keishin_construction")
    news = by_corp("SELECT corp_no, occurred_on::VARCHAR d, title t, publisher p, url u FROM {0} ORDER BY occurred_on DESC", "news_construction")
    press = by_corp("SELECT corp_no, occurred_on::VARCHAR d, title t, publisher p, url u FROM {0} ORDER BY occurred_on DESC", "event_construction")
    jinji = by_corp("SELECT corp_no, effective_on::VARCHAR d, name n, post_new a FROM {0} WHERE effective_on IS NOT NULL ORDER BY effective_on DESC", "jinji_construction")
    shards = defaultdict(dict)
    for c in corps:
        latest = max((s["period"] for s in segment[c]), default=None)
        before = latest and f"{int(latest[:4]) - 1}{latest[4:]}"
        fy = max((f["fy"] for f in forecast[c]), default=None)
        shards[c[-2:]][c] = {
            "full": base.get(c, {}).get("name"), "at": base.get(c, {}).get("place", ""),
            "fin": [{"p": p, **{k: v for k, v in fin[c][p].items() if k in FIN}} for p in sorted(fin[c])[-11:]],
            "segp": latest, "seg": [{k: s[k] for k in "nrpb"} for s in segment[c] if s["period"] == latest],
            "segPrev": {s["n"]: s["p"] for s in segment[c] if s["period"] == before},
            "fc": [f for f in forecast[c] if f["fy"] == fy], "off": officer[c], "san": sanction[c], "kei": keishin[c][:6],
            "news": news[c][:20], "press": press[c][:12], "jin": jinji[c][:8]}
    for k, v in shards.items():
        write(f"co/{k}.json", v)
    return base


def race_file(corps, fin):
    # 受注高: 連結と単体を別々に持つ（scripts/orders.py）。どちらで並べるかは画面が決める
    orders = by_corp("SELECT corp_no, period_end::VARCHAR p, scope, value v, partial FROM {0} WHERE metric = 'orders' AND part = '' AND period_type = 'FY'",
                     "orders_construction")
    out = {}
    for c in corps:
        years = defaultdict(dict)
        for p in sorted(fin[c]):
            if fiscal_year(p) >= RACE_FROM:
                years[fiscal_year(p)].update({k: v for k, v in fin[c][p].items() if k in RACE})
        for o in orders[c]:
            if fiscal_year(o["p"]) in years:
                years[fiscal_year(o["p"])]["orders_c" if o["scope"] == "連結" else "orders_s"] = o["v"]
                if o["partial"]:      # 注文住宅だけなど、一部の事業の受注高しか公表していない会社
                    years[fiscal_year(o["p"])]["orders_part"] = 1
        if years:
            out[c] = years
    write("race.json", out)


def news_file():
    seen, prefixes, out = set(), {}, []
    for r in rows("""SELECT date::VARCHAR d, title t, media m, url u, themes h, corp_nos c FROM {0}
            WHERE lang = 'ja' AND date >= (SELECT max(date::DATE) FROM {0}) - INTERVAL 182 DAY ORDER BY date DESC""", "news"):
        if (r["t"], r["m"]) in seen:
            continue
        seen.add((r["t"], r["m"]))
        # 同じ媒体の URL は先頭が同じなので、先頭の一覧と残りに分ける
        head, tail = re.match(r"(.*?)([^/=]*/?)$", r["u"] or "").groups()
        out.append([r["d"], r["t"], r["m"], prefixes.setdefault(head, len(prefixes)), tail, r["h"] or "", r["c"] or ""])
    write("news.json", {"urls": list(prefixes), "rows": out})


def project_file():
    found = rows("""SELECT name n, kind k, stage s, date::VARCHAR d, start_plan::VARCHAR a, pref, city, address ad, lat, lon, "use" u,
            floors f, height h, area m, owner o, designer ds, contractor ct, contractor_corp_no cc, source_name sn, source_url su, confidence cf
        FROM {0} WHERE lat IS NOT NULL AND (kind = '届出' OR date::DATE >= (SELECT max(date::DATE) FROM {0}) - INTERVAL 550 DAY)""", "project_construction")
    for p in found:
        if p["h"] and not 3 < p["h"] <= MAX_HEIGHT:
            p["h"] = None
        if p["m"] and p["m"] > MAX_AREA:
            p["m"] = None
    found = [{k: v for k, v in p.items() if v is not None} for p in found]
    write("projects.json", found)
    count = defaultdict(int)
    for p in found:
        count[p.get("pref")] += 1
    return count


def trades_of(text):
    """「土木工事業(特定)、建築工事業(特定)」→ {土木工事業, 建築工事業}"""
    return {t for t in re.sub(r"\(.*?\)", "", text or "").split("、") if t}


def area_files():
    licensed = rows("""SELECT c.pref_name, c.city_name, l.corp_no, c.name, l.trade, l."資本金(千円)" cap
        FROM {0} l JOIN {1} c USING (corp_no)""", "license_construction", "companies_construction")
    trades = sorted({t for r in licensed for t in trades_of(r["trade"])})
    at = {t: i for i, t in enumerate(trades)}
    in_pref = defaultdict(lambda: defaultdict(list))
    for r in licensed:
        if r["pref_name"] and r["city_name"]:
            in_pref[r["pref_name"]][r["city_name"]].append(r)
    cities, prefs = [], {}
    for path in sorted(GEO.glob("[0-9][0-9].json")):
        geo = json.loads(path.read_text(encoding="utf-8"))
        prefs[path.stem] = geo["pref"]
        here, firms, firm_at, out = in_pref[geo["pref"]], [], {}, {}
        for m in geo["m"]:
            cities.append([m["c"], m["n"]])
            # 許可の側は「余市郡余市町」のように郡がつく
            found = here.get(m["n"]) or [r for name, rs in here.items() if re.fullmatch(r".+郡" + re.escape(m["n"]), name) for r in rs]
            count, top = [0] * len(trades), defaultdict(list)
            for r in found:
                for t in trades_of(r["trade"]):
                    count[at[t]] += 1
                    top[at[t]].append(r)
            best = {}
            for i, rs in top.items():
                best[i] = []
                for r in sorted(rs, key=lambda r: -(r["cap"] or 0))[:4]:
                    if r["corp_no"] not in firm_at:
                        firm_at[r["corp_no"]] = len(firms)
                        firms.append([r["name"], r["cap"], r["corp_no"]])
                    best[i].append(firm_at[r["corp_no"]])
            out[m["c"]] = {"t": len(found), "k": count, "top": best}
        write(f"area/{path.stem}.json", {"m": out, "f": firms})
    # 政令市は区ごとの形しかないので、市そのものの番号と名前も足す（横浜市 = 14100）
    big = {}
    for code, name in cities:
        ward = re.fullmatch(r"(.+市).+区", name)
        if ward:
            big.setdefault((code[:2], ward[1]), f"{int(code) // 10 * 10:05d}")
    return trades, prefs, cities + [[code, name] for (_, name), code in big.items()]


def main():
    shutil.rmtree(OUT, ignore_errors=True)
    OUT.mkdir(parents=True)
    onto = json.loads((DATA / "ontology.json").read_text(encoding="utf-8"))
    fin = financials()
    newest = max(p for periods in fin.values() for p in periods)
    recent = f"{int(newest[:4]) - 2}{newest[4:]}"
    listed = {c for c, periods in fin.items() if any(p >= recent and "revenue" in v for p, v in periods.items())}
    short = {c["corp_no"]: c["short"] for c in onto["companies"]}
    corps = sorted(listed | set(short))
    base = company_files(corps, fin)
    race_file(corps, fin)
    news_file()
    projects = project_file()
    trades, prefs, cities = area_files()
    write("core.json", {
        "asof": json.loads((DATA / "stats.json").read_text(encoding="utf-8"))["built_at"][:10],
        "co": {c: short.get(c) or CORP_WORDS.sub("", base[c]["name"]) for c in corps if c in short or c in base},
        "groups": [{"id": g["id"], "n": g["name"], "m": g["members"]} for g in onto["categories"]],
        "t": trades, "prefs": prefs, "cities": cities, "projects": {p: projects.get(n, 0) for p, n in prefs.items()}})
    size = sum(p.stat().st_size for p in OUT.rglob("*.json"))
    print(f"会社 {len(corps)}社・市区町村 {len(cities)}・{size / 1e6:.1f}MB")


if __name__ == "__main__":
    main()
