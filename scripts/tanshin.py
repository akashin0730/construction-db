"""決算短信（四半期・中間期・通期）と業績予想の修正を、東証の「上場会社情報サービス」から取る。

なぜここから取るか:
  2024年4月に四半期報告書がなくなり、第1・第3四半期の数字は決算短信にしか出ない。
  TDnet（release.tdnet.info）と eir-parts は robots.txt で全面禁止なので使わない。
  東証の上場会社情報サービス（www2.jpx.co.jp/tseHpFront）は robots.txt が無く、
  ページに「東証は本サービスで公開している情報の利用を制限しておりません」とある。
  会社ごとの「決算情報」に約10年分の決算短信の PDF と XBRL（zip）が並ぶ。
  ここから取るのは zip の中の「サマリー」（短信1枚目の表）の数字だけ。文章や PDF は持たない（出典の URL だけ持つ）。

対象: 画面の会社一覧（companies_construction.parquet）で証券コードのある会社（約800社）。
  建設業（listed_construction）と業界グループ（groups.json）の会社は取れるだけ（約10年）、
  ほかの会社は DEEP_FROM_OTHERS 以降だけ。

使い方:
  python scripts/tanshin.py fetch --minutes 60    # 会社ごとの一覧を見て、まだ読んでいない短信の zip を読む
  python scripts/tanshin.py parse                 # 読んだ数字を決算の形にする（build/financials_tanshin.parquet ほか）
  python scripts/tanshin.py merge-public          # 画面用の決算ファイルに、EDINET に無い期・指標だけ足す

ファイル（build/、Releases の data-latest に置く）:
  tanshin_state.json      会社ごとの最後に見た日・読んだ zip
  tanshin_facts.parquet   サマリーの数値をそのまま（要素名・コンテキスト・期末・値）。読み直しはここから
出力:
  build/financials_tanshin.parquet           決算（financials と同じ形。source='tse-tanshin'）
  public/data/forecast_construction.parquet  業績予想（発表ごと。修正の履歴が追える）
  public/data/tanshin_stats.json             取れた件数など
"""
from __future__ import annotations

import argparse
import datetime as dt
import io
import json
import re
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from http.cookiejar import CookieJar

sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, UA, fix_shifted_fy, log, now_jst, write_source_log  # noqa: E402

BASE = "https://www2.jpx.co.jp"
INIT = BASE + "/tseHpFront/JJK010010Action.do?Show=Show"
DETAIL = BASE + "/tseHpFront/JJK010030Action.do"
WAIT = 1.5                     # 1回ごとに待つ秒数（東証のサーバーに負担をかけない）
DEEP_FROM_OTHERS = "2023-04-01"  # 建設業以外の会社（許可を持つ商社・メーカーなど）はこの日以降の短信だけ
RECHECK_DAYS = 14              # 何もなくても、この日数ごとに一覧を見直す（業績予想の修正などを拾う）
DUE_AFTER_DAYS = 75            # 前の短信からこの日数たったら、毎日見に行く（次の短信が出るころ）

STATE = BUILD / "tanshin_state.json"
FACTS = BUILD / "tanshin_facts.parquet"
SOURCE_LOG = "tanshin_source_log.jsonl"

# サマリーの要素名 → 決算の指標名（scripts/edinet_link.py / company-analysis と同じ名前）
METRIC = {
    "NetSales": "revenue", "OperatingRevenues": "revenue", "OperatingRevenue": "revenue", "Revenue": "revenue",
    "Revenues": "revenue", "NetRevenue": "revenue", "Sales": "revenue", "SalesAndOperatingRevenue": "revenue",
    "OrdinaryRevenues": "revenue", "GrossOperatingRevenue": "revenue",
    "OperatingIncome": "operating_income", "OperatingProfit": "operating_income",
    "OrdinaryIncome": "ordinary_income", "OrdinaryProfit": "ordinary_income",
    "ProfitBeforeTax": "pretax_income", "IncomeBeforeIncomeTaxes": "pretax_income",
    "ProfitAttributableToOwnersOfParent": "net_income", "NetIncome": "net_income", "Profit": "net_income",
    "NetIncomeAttributableToOwnersOfParent": "net_income",
    "NetIncomePerShare": "eps", "BasicEarningsPerShare": "eps",
    "TotalAssets": "total_assets",
    # equity は画面で「純資産」（EDINET 由来の数字も純資産）。短信の OwnersEquity（自己資本）は使わない
    "NetAssets": "equity", "TotalEquity": "equity", "Equity": "equity",
    "CapitalAdequacyRatio": "equity_ratio", "RatioOfOwnersEquityToGrossAssets": "equity_ratio",
    "EquityAttributableToOwnersOfParentToTotalAssetsRatio": "equity_ratio",
    "CashFlowsFromOperatingActivities": "ocf", "CashFlowsFromInvestingActivities": "icf",
    "CashAndEquivalentsEndOfPeriod": "cash",
}
SUFFIX = re.compile(r"(IFRS|US|JMIS)$")
PTYPE = {"Q1": "P3", "Q2": "P6", "Q3": "P9"}


# ---------------------------------------------------------------- 取得

def page_head(html: str) -> str:
    """思った形でないページの題と本文の出だし（何が返ってきたかを記録に残す）。"""
    t = re.sub(r"(?is)<(script|style).*?</\1>|<!--.*?-->", " ", html)
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()[:150]


class Maintenance(Exception):
    """東証側のメンテナンス（年末年始など）。どの URL でも 200 で「サーバ一時停止のお知らせ」が返る。"""


class Client:
    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        self.op.addheaders = [("User-Agent", UA)]
        self.calls = 0
        self._req(INIT)

    def _req(self, url, data=None, tries=3):
        body = urllib.parse.urlencode(data).encode() if data else None
        for i in range(tries):
            time.sleep(WAIT)
            self.calls += 1
            try:
                with self.op.open(url, body, timeout=90) as r:
                    b = r.read()
                if "サーバ一時停止のお知らせ".encode() in b[:20000]:
                    raise Maintenance("東証のサイトがメンテナンス中（サーバ一時停止のお知らせ）")
                return b
            except Maintenance:
                raise
            except Exception as e:  # noqa: BLE001
                if i == tries - 1:
                    raise
                log(f"  やり直し {i + 1}: {url}: {e}")
                time.sleep(10 * (i + 1))

    def earnings(self, code4: str) -> list[dict]:
        """会社の「決算情報」の一覧（新しい順）。1行 = {date, title, pdf, zip}。"""
        html = self._req(DETAIL, {"BaseJh": "BaseJh", "mgrCd": code4 + "0", "jjHisiFlg": "1"}).decode("utf-8", "replace")
        if 'id="body_disclosure"' not in html:
            raise RuntimeError(f"詳細ページの形が違う（東証に上場していない・サイトの変更など）: {page_head(html)}")
        out = []
        for m in re.finditer(r'<tr[^>]*id="1101_\d+"[^>]*>(.*?)</tr>', html, re.S):
            row = m.group(1)
            tds = re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
            if len(tds) < 2:
                continue
            date = re.sub(r"<[^>]+>|\s", "", tds[0])
            title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", tds[1])).strip()
            pdf = re.search(r'href="(/disc/[^"]+\.pdf)"', row)
            z = re.search(r"'(/[^']+\.zip)'", row)
            if not re.fullmatch(r"\d{4}/\d{2}/\d{2}", date):
                continue
            out.append({"date": date.replace("/", "-"), "title": title,
                        "pdf": BASE + pdf.group(1) if pdf else None, "zip": z.group(1) if z else None})
        return out

    def summary(self, zip_path: str) -> str | None:
        """zip の中のサマリー（短信1枚目）の inline XBRL。"""
        data = self._req(BASE + "/disc" + zip_path)
        zf = zipfile.ZipFile(io.BytesIO(data))
        # 決算短信は XBRLData/Summary/ に、業績予想の修正（tse-rvfc-…）は zip の直下にある
        names = [n for n in zf.namelist() if "/Summary/" in n and n.endswith("ixbrl.htm")] or \
                [n for n in zf.namelist() if "/" not in n and n.endswith("ixbrl.htm")]
        return zf.read(names[0]).decode("utf-8", "replace") if names else None


def parse_summary(html: str) -> list[dict]:
    """inline XBRL の数値（ix:nonFraction）を {element, context, period_start, period_end, value} にする。"""
    ctx = {}
    for m in re.finditer(r'<xbrli:context[^>]*id="([^"]+)"[^>]*>(.*?)</xbrli:context>', html, re.S):
        body = m.group(2)
        end = re.search(r"<xbrli:(?:endDate|instant)>([\d-]+)<", body)
        start = re.search(r"<xbrli:startDate>([\d-]+)<", body)
        ctx[m.group(1)] = (start.group(1) if start else None, end.group(1) if end else None)
    out = []
    for m in re.finditer(r"<ix:nonFraction([^>]*)>(.*?)</ix:nonFraction>", html, re.S):
        a = m.group(1)
        g = lambda k: (re.search(k + r'="([^"]*)"', a) or [None, None])[1]  # noqa: E731
        if g("xsi:nil") == "true":
            continue
        txt = re.sub(r"<[^>]+>|[,\s]", "", m.group(2))
        if not re.fullmatch(r"-?[\d.]+", txt or ""):
            continue
        v = float(txt) * 10 ** int(g("scale") or 0)
        if g("sign") == "-":
            v = -v
        c = g("contextRef") or ""
        s, e = ctx.get(c, (None, None))
        out.append({"element": (g("name") or "").split(":")[-1], "context": c, "period_start": s, "period_end": e, "value": v})
    return out


def targets() -> list[dict]:
    import duckdb
    gp = json.loads((PUBLIC / "data" / "groups.json").read_text())
    grp = {m["corp_no"] for g in gp.get("groups", []) for m in g.get("members", []) if m.get("corp_no")}
    rows = duckdb.sql(f"""SELECT corp_no, name, sec_code, coalesce(segments LIKE '%listed_construction%', false)
                          FROM '{PUBLIC / "data" / "companies_construction.parquet"}' WHERE sec_code IS NOT NULL""").fetchall()
    return [{"corp_no": c, "name": n, "code": s[:4], "deep": bool(d) or c in grp} for c, n, s, d in rows]


def cmd_fetch(minutes: float, only: list[str] | None = None):
    import duckdb
    started = now_jst()
    deadline = time.time() + minutes * 60
    state = json.loads(STATE.read_text()) if STATE.exists() else {}
    today = started.date()
    tg = targets()
    if only:
        tg = [t for t in tg if t["code"] in only]

    def priority(t):
        s = state.get(t["code"])
        if not s:
            return (0, "0" if t["deep"] else "1")          # まだ一度も見ていない（さかのぼり。建設業の会社から）
        if s.get("pending"):
            return (1, s.get("checked", ""))               # 前回、読み残した zip がある
        if s.get("error") and not s.get("done"):           # 名証・札証・福証だけの会社など。東証には無いので毎日は見ない
            return (4, s.get("checked", "")) if s.get("checked", "")[:10] <= str(today - dt.timedelta(days=RECHECK_DAYS)) else (9, "")
        if s.get("error"):
            return (2, s.get("checked", ""))               # 前回は一覧を取れなかった（いつもは取れる会社）
        last = dt.date.fromisoformat(s["last_doc"]) if s.get("last_doc") else dt.date(2000, 1, 1)
        if (today - last).days >= DUE_AFTER_DAYS and s.get("checked", "")[:10] < str(today):
            return (2, s.get("checked", ""))               # 次の短信が出るころ
        if s.get("checked", "")[:10] <= str(today - dt.timedelta(days=RECHECK_DAYS)):
            return (3, s.get("checked", ""))               # しばらく見ていない
        return (9, "")
    tg = sorted((t for t in tg if priority(t)[0] < 9), key=priority)
    log(f"見に行く会社 {len(tg)} 社（全 {len(targets())} 社）")

    new_facts, n_docs, n_err, n_co = [], 0, 0, 0
    paused = None
    before = {t["code"]: json.dumps(state[t["code"]]) for t in tg if t["code"] in state}
    try:
        cl = Client()
    except Maintenance as e:   # 予定された休止は失敗にしない。何も変えずに終わり、次の回でまた見に行く
        log(f"{e}。次の回でまた見に行く")
        write_source_log({"run_id": started.isoformat(), "source": "tse-tanshin", "url": INIT, "started_at": started,
                          "finished_at": now_jst(), "rows_in": 0, "status": "paused", "message": str(e)}, SOURCE_LOG)
        return
    except Exception as e:  # noqa: BLE001
        write_source_log({"run_id": started.isoformat(), "source": "tse-tanshin", "url": INIT, "started_at": started,
                          "finished_at": now_jst(), "rows_in": 0, "status": "error", "message": str(e)[:300]}, SOURCE_LOG)
        raise
    for t in tg:
        if time.time() > deadline:
            break
        s = state.setdefault(t["code"], {"done": []})
        try:
            items = cl.earnings(t["code"])
        except Maintenance as e:
            log(f"{e}。ここまでで終わる")
            paused = str(e)
            break
        except Exception as e:  # noqa: BLE001
            log(f"  {t['code']} {t['name']}: 一覧を取れない: {e}")
            n_err += 1
            s["checked"] = now_jst().isoformat()
            s["error"] = str(e)[:200]
            if n_err > 30 and n_co == 0:
                break
            continue
        n_co += 1
        s.pop("error", None)
        done = set(s.get("done", []))
        tanshin = [i for i in items if i["zip"] and ("短信" in i["title"] or "予想" in i["title"])]
        if tanshin:
            s["last_doc"] = max(i["date"] for i in tanshin if "短信" in i["title"]) if any("短信" in i["title"] for i in tanshin) else s.get("last_doc")
        todo = [i for i in tanshin if i["zip"] not in done and (t["deep"] or i["date"] >= DEEP_FROM_OTHERS)]
        todo.sort(key=lambda i: i["date"], reverse=True)  # 新しい短信から（時間切れでも直近の数字は先に入る）
        s["pending"] = False
        for i in todo:
            if time.time() > deadline:
                s["pending"] = True
                break
            doc_id = re.sub(r"\D", "", i["pdf"].rsplit("/", 1)[-1]) if i["pdf"] else re.sub(r"\D", "", i["zip"].rsplit("/", 1)[-1])
            try:
                html = cl.summary(i["zip"])
            except Maintenance as e:   # 残りは次の回（次の会社の一覧でも同じになり、そこで終わる）
                log(f"  {t['code']}: {e}")
                s["pending"] = True
                break
            except Exception as e:  # noqa: BLE001
                log(f"  {t['code']} {i['date']} {i['title'][:30]}: zip を読めない: {e}")
                n_err += 1
                s["pending"] = True
                continue
            kind = "tanshin" if "短信" in i["title"] else "forecast_revision"
            for f in parse_summary(html or ""):
                new_facts.append({"corp_no": t["corp_no"], "code": t["code"], "doc_id": doc_id, "filed_on": i["date"],
                                  "title": i["title"], "kind": kind, "pdf_url": i["pdf"], **f})
            done.add(i["zip"])
            n_docs += 1
        s["done"] = sorted(done)
        s["checked"] = now_jst().isoformat()
        log(f"  {t['code']} {t['name']}: 一覧 {len(tanshin)} 件・新しく読んだ {len([1 for i in todo if i['zip'] in done])} 件")
        if n_co % 20 == 0:
            STATE.write_text(json.dumps(state, ensure_ascii=False))

    if n_co == 0:      # 東証側が応答していない。「見た」ことにせず、次の回でまた見に行く
        for t in tg:
            state.pop(t["code"], None)
        state.update({k: json.loads(v) for k, v in before.items()})

    BUILD.mkdir(parents=True, exist_ok=True)
    if new_facts:
        con = duckdb.connect()
        con.execute("""CREATE TABLE n(corp_no VARCHAR, code VARCHAR, doc_id VARCHAR, filed_on DATE, title VARCHAR,
                       kind VARCHAR, pdf_url VARCHAR, element VARCHAR, context VARCHAR, period_start DATE, period_end DATE,
                       value DOUBLE)""")
        cols = ["corp_no", "code", "doc_id", "filed_on", "title", "kind", "pdf_url", "element", "context",
                "period_start", "period_end", "value"]
        con.executemany(f"INSERT INTO n VALUES ({','.join('?' * len(cols))})", [[f[c] for c in cols] for f in new_facts])
        old = f"SELECT * FROM '{FACTS}' WHERE doc_id NOT IN (SELECT doc_id FROM n) UNION ALL " if FACTS.exists() else ""
        con.execute(f"COPY ({old} SELECT * FROM n) TO '{FACTS}.tmp' (FORMAT parquet, COMPRESSION zstd)")
        con.close()
        (BUILD / "tanshin_facts.parquet.tmp").replace(FACTS)
    STATE.write_text(json.dumps(state, ensure_ascii=False))
    msg = f"companies={n_co} docs={n_docs} facts={len(new_facts)} errors={n_err} requests={cl.calls}"
    log(msg)
    write_source_log({"run_id": started.isoformat(), "source": "tse-tanshin", "url": DETAIL, "started_at": started,
                      "finished_at": now_jst(), "rows_in": len(new_facts),
                      "status": "paused" if paused else "ok" if n_co or not tg else "error", "message": paused or msg}, SOURCE_LOG)
    if tg and n_co == 0 and not paused:
        raise SystemExit("一社も一覧を取れませんでした")


# ---------------------------------------------------------------- 決算の形にする

def classify(context: str):
    """コンテキスト名 → (種類, 期の種類, 連結/単体)。種類は result（実績）/ forecast（予想）/ None（使わない）。"""
    parts = context.split("_")
    if "PreviousMember" in parts:      # 業績予想の修正の「前回発表の予想」
        return None, None, None
    parts = [p for p in parts if p != "CurrentMember"]  # 業績予想の修正の「今回の予想」
    head = parts[0]
    cons = "cons" if "ConsolidatedMember" in parts else "single" if "NonConsolidatedMember" in parts else None
    if "ResultMember" in parts:
        kind = "result"
    elif "ForecastMember" in parts:
        kind = "forecast"
    else:
        return None, None, None
    # 配当や四半期の中の区分（FirstQuarterMember など）が付いたものは通期の年間配当だけ使う
    extra = [p for p in parts[1:] if p not in ("ConsolidatedMember", "NonConsolidatedMember", "ResultMember", "ForecastMember")]
    m = re.fullmatch(r"Current(?:Accumulated)?(Q[123])(?:Duration|Instant)", head)
    if m and not extra:
        return kind, PTYPE[m.group(1)], cons
    if head in ("CurrentYearDuration", "CurrentYearInstant") and (not extra or extra == ["AnnualMember"]):
        return kind, "FY", cons
    if head == "NextYearDuration" and kind == "forecast" and (not extra or extra == ["AnnualMember"]):
        return "forecast", "NFY", cons
    return None, None, None


def cmd_parse():
    import duckdb
    if not FACTS.exists():
        log("まだ短信を読んでいません")
        return
    con = duckdb.connect()
    facts = con.execute(f"SELECT corp_no, doc_id, filed_on, title, kind, pdf_url, element, context, period_end, value FROM '{FACTS}'").fetchall()
    ts = now_jst().strftime("%Y-%m-%d %H:%M:%S")
    res, fc = {}, []
    # 連結の数字がある書類は連結だけ使う
    has_cons = {(f[1], *classify(f[7])[:2]) for f in facts if classify(f[7])[2] == "cons"}
    for corp, doc, filed, title, kind, pdf, el, c, pe, v in facts:
        k, pt, cons = classify(c)
        if not k or pe is None:
            continue
        base = SUFFIX.sub("", el)
        metric = "dps" if base == "DividendPerShare" else METRIC.get(base)
        if not metric:
            continue
        if metric == "dps":
            if "AnnualMember" not in c or pt not in ("FY", "NFY"):
                continue
        elif "AnnualMember" in c:
            continue
        if cons == "single" and (doc, k, pt) in has_cons and metric != "dps":
            continue
        if k == "result" and pt != "NFY":
            key = (corp, pe, pt, metric)
            row = (corp, pe, pt, metric, v, "ratio" if metric == "equity_ratio" else "JPY", f"TSE{doc}", filed,
                   "tse-tanshin", ts)
            # 同じ期・指標が複数の書類にあるときは、その期の短信（訂正があれば新しいほう）を使う
            if key not in res or (filed, doc) > (res[key][7], res[key][6][3:]):
                res[key] = row
        elif k == "forecast" and pt in ("FY", "NFY"):
            fc.append((corp, pe, metric, v, filed, f"TSE{doc}", title, pdf, kind))
    con.execute("""CREATE TABLE f(corp_no VARCHAR, period_end DATE, period_type VARCHAR, metric VARCHAR, value DOUBLE,
                   unit VARCHAR, doc_id VARCHAR, filed_on DATE, source VARCHAR, fetched_at TIMESTAMP)""")
    if res:
        con.executemany("INSERT INTO f VALUES (?,?,?,?,?,?,?,?,?,?)", list(res.values()))
    con.execute(f"COPY (SELECT * FROM f ORDER BY ALL) TO '{BUILD / 'financials_tanshin.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
    con.execute("""CREATE TABLE fc(corp_no VARCHAR, fy_end DATE, metric VARCHAR, value DOUBLE, announced_on DATE,
                   doc_id VARCHAR, title VARCHAR, pdf_url VARCHAR, kind VARCHAR)""")
    if fc:
        con.executemany("INSERT INTO fc VALUES (?,?,?,?,?,?,?,?,?)", fc)
    # 業績予想: 発表ごとに1行。前の発表から変わったかどうか（修正）も付ける
    con.execute(f"""
        COPY (
          SELECT DISTINCT ON (corp_no, fy_end, metric, announced_on) *,
                 lag(value) OVER (PARTITION BY corp_no, fy_end, metric ORDER BY announced_on, doc_id) AS prev_value
          FROM fc ORDER BY corp_no, fy_end, metric, announced_on, doc_id DESC
        ) TO '{PUBLIC / "data" / "forecast_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    stats = {
        "built_at": now_jst().isoformat(),
        "source": "東証 上場会社情報サービス（決算短信・業績予想の修正のサマリー）",
        "companies": con.execute("SELECT count(DISTINCT corp_no) FROM f").fetchone()[0],
        "documents": con.execute(f"SELECT count(DISTINCT doc_id) FROM '{FACTS}'").fetchone()[0],
        "rows": len(res),
        "by_period_type": dict(con.execute("SELECT period_type, count(*) FROM f GROUP BY 1 ORDER BY 1").fetchall()),
        "last_filed": str(con.execute("SELECT max(filed_on) FROM f").fetchone()[0]),
        "forecast_rows": len(fc),
        "latest_by_type": {k: str(v) for k, v in con.execute("SELECT period_type, max(period_end) FROM f GROUP BY 1").fetchall()},
    }
    (PUBLIC / "data" / "tanshin_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    log(json.dumps(stats, ensure_ascii=False, indent=1))


# ---------------------------------------------------------------- 画面用の決算ファイルに足す

def cmd_merge_public():
    """画面の決算ファイル（EDINET 由来）に、短信にしかない期・指標を足す。EDINET の数字があればそちらを優先。
    前回足した短信の行（doc_id が TSE…）はいったん外してから足し直す（訂正を反映するため）。"""
    import duckdb
    src = BUILD / "financials_tanshin.parquet"
    if not src.exists():
        return
    d = PUBLIC / "data"
    con = duckdb.connect()
    corps = f"(SELECT corp_no FROM '{d / 'companies_construction.parquet'}')"
    fy, it = d / "financials_construction.parquet", d / "financials_interim_construction.parquet"
    con.execute(f"""
        CREATE TABLE a AS
        SELECT * FROM '{fy}' WHERE doc_id IS NULL OR doc_id NOT LIKE 'TSE%'
        UNION ALL
        SELECT t.corp_no, t.period_end, t.metric, t.value, t.unit, t.doc_id, t.filed_on
        FROM '{src}' t WHERE t.period_type = 'FY' AND t.corp_no IN {corps}
          AND NOT EXISTS (SELECT 1 FROM '{fy}' e WHERE e.corp_no = t.corp_no AND e.period_end = t.period_end
                          AND e.metric = t.metric AND (e.doc_id IS NULL OR e.doc_id NOT LIKE 'TSE%'))
    """)
    con.execute(f"""
        CREATE TABLE b AS
        SELECT * FROM '{it}' WHERE doc_id IS NULL OR doc_id NOT LIKE 'TSE%'
        UNION ALL
        SELECT t.corp_no, t.period_end, t.period_type, t.metric, t.value, t.unit, t.doc_id, t.filed_on
        FROM '{src}' t WHERE t.period_type <> 'FY' AND t.corp_no IN {corps}
          AND NOT EXISTS (SELECT 1 FROM '{it}' e WHERE e.corp_no = t.corp_no AND e.period_end = t.period_end
                          AND e.period_type = t.period_type AND e.metric = t.metric
                          AND (e.doc_id IS NULL OR e.doc_id NOT LIKE 'TSE%'))
    """)
    shifted = fix_shifted_fy(con, "a")
    if shifted:
        log(f"決算期の変更でずれていた期末を直した書類: {shifted}")
    na, nb = (con.execute(f"SELECT count(*) FROM {t} WHERE doc_id LIKE 'TSE%'").fetchone()[0] for t in ("a", "b"))
    con.execute(f"COPY (SELECT * FROM a ORDER BY corp_no, period_end, metric) TO '{fy}.tmp' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY (SELECT * FROM b ORDER BY corp_no, period_end, period_type, metric) TO '{it}.tmp' (FORMAT parquet, COMPRESSION zstd)")
    con.close()
    for p in (fy, it):
        p.with_suffix(".parquet.tmp").replace(p)
    log(f"画面の決算に短信から足した行: 通期 {na:,}・四半期/中間期 {nb:,}")


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--minutes", type=float, default=60)
    f.add_argument("--only", nargs="*", help="証券コード4桁（試すとき）")
    sub.add_parser("parse")
    sub.add_parser("merge-public")
    a = ap.parse_args(argv)
    if a.cmd == "fetch":
        cmd_fetch(a.minutes, a.only)
    elif a.cmd == "parse":
        cmd_parse()
    else:
        cmd_merge_public()


if __name__ == "__main__":
    main()
