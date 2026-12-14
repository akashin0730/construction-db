"""国の公共工事の入札結果（地方整備局が月ごとに公表する Excel）を集め、工事・入札した会社・落札した会社にする。

取得元は scripts/bid_sources.json。各整備局の「入札結果データ」は全国共通の様式
（部局名・工事名・入札日・契約日・工種区分・入札方式・総合評価・入札業者名・予定価格・入札額・備考の「落札」）で、
落札した会社だけでなく入札した会社全員が載る。法人番号の列がある局（四国など）はそれを使い、
ない局は社名を法人番号に名寄せする（scripts/ontology.py の houjin_key と同じそろえ方）。

  python scripts/bids.py fetch [--minutes 60] [--refetch]
      ページを辿って Excel を集める（build/bids_raw/ に元ファイル、build/bids_state.json に取得記録）
  python scripts/bids.py parse
      元ファイルを全部読み直して表にする（build/bids.parquet: 1行 = 1工事 × 入札した1社）
  python scripts/bids.py publish
      法人番号に名寄せし、画面用 public/data/tender_construction.parquet（工事）・bidder_construction.parquet（入札した会社）
      と bids_stats.json を作る
  python scripts/bids.py check <社名か工事名の一部>
      読み取り結果を見る（直すときの確認用）

確からしさ（confidence）: A = 元の表に法人番号がある / B = 社名が建設関連の会社に1社だけ一致（同名が複数なら発注した局の管内で1社）
/ C = 共同企業体（JV）の構成員を略称から推定。名寄せできなかった社名は corp_no なしで残す（後で辞書を直せば読み直しで結べる）。
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import io
import json
import re
import sys
import tarfile
import time
import unicodedata
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, ROOT, http_get, log, now_jst, write_source_log  # noqa: E402
from ontology import LEGAL_WORDS, houjin_key  # noqa: E402

SOURCES = ROOT / "scripts" / "bid_sources.json"
RAW = BUILD / "bids_raw"
STATE = BUILD / "bids_state.json"
TABLE = BUILD / "bids.parquet"
DATA = PUBLIC / "data"
SOURCE_NAME = "国土交通省 各地方整備局「入札結果データ」"


def load_sources() -> list[dict]:
    return json.loads(SOURCES.read_text(encoding="utf-8"))["bureaus"]


# ---------------------------------------------------------------- fetch
def decode(b: bytes) -> str:
    for enc in ("utf-8", "cp932", "euc-jp"):
        try:
            return b.decode(enc)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", "replace")


def links(html: str, base: str):
    """<a href> と、その後ろの文字（</a> を閉じない古いページもあるので、次の <a> か </a> まで）。"""
    for m in re.finditer(r"<a\b[^>]*?href\s*=\s*(?:\"([^\"#]*)[^\"]*\"|'([^'#]*)[^']*'|([^\s>#]+))[^>]*>", html, re.I):
        rest = html[m.end():m.end() + 400]
        text = re.split(r"</a\s*>|<a\b", rest, maxsplit=1, flags=re.I)[0]
        url = urllib.parse.urljoin(base, (m.group(1) or m.group(2) or m.group(3) or "").strip())
        yield urllib.parse.quote(url, safe=":/?&=%#~+,;@!$'()*"), re.sub(r"<[^>]+>|\s+", " ", text).strip()


def get(url: str) -> tuple[str, bytes]:
    try:
        return url, http_get(url, timeout=90, retries=2)
    except Exception:  # noqa: BLE001  http → https に移った局がある
        if url.startswith("http://"):
            u = "https://" + url[7:]
            return u, http_get(u, timeout=90, retries=2)
        raise


def cmd_fetch(minutes: float, refetch: bool) -> None:
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"files": {}}
    files = state["files"]
    RAW.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + minutes * 60
    today = now_jst().date().isoformat()
    for b in load_sources():
        host = {urllib.parse.urlparse(u).netloc for u in b["start"]}
        seen, queue, found = set(), [(u, 0) for u in b["start"]], {}
        while queue and len(seen) < 60:
            url, depth = queue.pop(0)
            if url in seen:
                continue
            seen.add(url)
            try:
                final, body = get(url)
            except Exception as e:  # noqa: BLE001
                log(f"[{b['id']}] page NG {url}: {e}")
                continue
            time.sleep(1)
            for a, text in links(decode(body), final):
                if urllib.parse.urlparse(a).netloc not in host | {urllib.parse.urlparse(final).netloc}:
                    continue
                if re.search(b["file"], a, re.I) and (not b.get("file_text") or re.search(b["file_text"], text)):
                    found.setdefault(a, {"text": text, "page": final})
                elif depth < 2 and re.search(b["follow"], a, re.I):
                    queue.append((a, depth + 1))
        log(f"[{b['id']}] pages {len(seen)} files {len(found)}")
        for url, meta in sorted(found.items()):
            st = files.get(url)
            # 新しいファイルは取る。取ったものも、出てから120日のあいだは訂正があるので週に1回取り直す
            fresh = st and (refetch is False) and (
                st["first_seen"] < (now_jst().date() - dt.timedelta(days=120)).isoformat() or st["fetched_on"] > (now_jst().date() - dt.timedelta(days=7)).isoformat())
            if fresh:
                continue
            if time.time() > deadline:
                log("時間切れ。残りは次回")
                break
            try:
                _, body = get(url)
            except Exception as e:  # noqa: BLE001
                log(f"[{b['id']}] file NG {url}: {e}")
                write_source_log({"source": "bids", "url": url, "ok": False, "error": str(e)[:200], "at": now_jst().isoformat()}, "bids_source_log.jsonl")
                continue
            time.sleep(1)
            sha = hashlib.sha256(body).hexdigest()
            ext = url.rsplit(".", 1)[-1].lower()
            (RAW / f"{sha[:20]}.{ext}").write_bytes(body)
            files[url] = {"bureau": b["id"], "sha": sha[:20], "ext": ext, "text": meta["text"], "page": meta["page"],
                          "first_seen": (st or {}).get("first_seen", today), "fetched_on": today, "bytes": len(body)}
            write_source_log({"source": "bids", "url": url, "ok": True, "bytes": len(body), "sha": sha[:20], "at": now_jst().isoformat()}, "bids_source_log.jsonl")
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
    used = {f"{v['sha']}.{v['ext']}" for v in files.values()}
    for p in RAW.iterdir():  # 差し替えられた古い版は消す（取得記録は state に残る）
        if p.name not in used:
            p.unlink()
    log(f"files {len(files)}")


def pack() -> None:
    """Releases に置く1ファイル（元の Excel 全部）。"""
    with tarfile.open(BUILD / "bids_raw.tar.gz", "w:gz") as t:
        t.add(RAW, arcname="bids_raw")
        t.add(STATE, arcname="bids_state.json")


def unpack() -> None:
    p = BUILD / "bids_raw.tar.gz"
    if p.exists():
        with tarfile.open(p) as t:
            t.extractall(BUILD, filter="data")


# ---------------------------------------------------------------- parse
def rows_of(path: Path):
    """Excel の全シートを [[セル, ...], ...] で返す。"""
    if path.suffix == ".xls":
        import xlrd
        wb = xlrd.open_workbook(path)
        for s in wb.sheets():
            out = []
            for i in range(s.nrows):
                row = []
                for j, c in enumerate(s.row(i)):
                    if c.ctype == xlrd.XL_CELL_DATE:
                        try:
                            row.append(xlrd.xldate.xldate_as_datetime(c.value, wb.datemode))
                            continue
                        except Exception:  # noqa: BLE001
                            pass
                    row.append(c.value)
                out.append(row)
            yield s.name, out
    else:
        import openpyxl
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for s in wb.worksheets:
            yield s.title, [list(r) for r in s.iter_rows(values_only=True)]


def norm(s) -> str:
    return re.sub(r"[\s　]+", "", unicodedata.normalize("NFKC", str(s or ""))).strip("=\"")


HEADERS_SEEN: list | None = None  # parse で各局の見出しを1つずつログに出す（様式が変わったときに気づくため）
COLS = {  # 見出し → 列名（NFKC・空白なしで前方一致）
    "部局名": "office", "発注機関": "office", "発注事務所": "office", "工事名": "title", "入札日": "bid_date", "入札年月日": "bid_date", "開札": "bid_date", "入札執行日": "bid_date",
    "施工場所": "place", "工事場所": "place",
    "契約日": "contract_date", "契約締結日": "contract_date", "契約年月日": "contract_date",
    "工種区分": "work_type", "工種": "work_type", "入札方式": "method", "入札形式": "method", "契約方式": "method", "総合評価": "sogo",
    "入札業者名": "bidder", "業者名": "bidder", "本店住所": "address", "住所": "address", "法人番号": "corp_no_raw",
    "予定価格": "yotei", "調査基準価格": "kijun", "基礎点": "tech_score", "基準点": "tech_score", "技術点": "tech_score",
    "入札結果": "amount", "見積金額": "estimate", "備考": "note",
}
ERA = {"R": 2018, "令和": 2018, "H": 1988, "平成": 1988}


def to_date(v) -> str | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.date().isoformat()
    if isinstance(v, dt.date):
        return v.isoformat()
    if isinstance(v, (int, float)) and 20000 < v < 80000:  # Excel の通し日付
        return (dt.date(1899, 12, 30) + dt.timedelta(days=int(v))).isoformat()
    s = norm(v)
    m = re.match(r"(令和|平成|R|H)(\d+|元)[.年/](\d+)[.月/](\d+)", s)
    if m:
        y = ERA[m.group(1)] + (1 if m.group(2) == "元" else int(m.group(2)))
        try:
            return dt.date(y, int(m.group(3)), int(m.group(4))).isoformat()
        except ValueError:
            return None
    m = re.match(r"(\d{4})[-/.年](\d+)[-/.月](\d+)", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    return None


def to_num(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = norm(v).replace(",", "").replace("円", "")
    try:
        return float(s)
    except ValueError:
        return None


def parse_sheet(rows: list[list]) -> list[dict]:
    """共通様式の表を読む。見出し行（入札業者名と工事名がある行）を探し、その下を1行=1社として読む。"""
    head = None
    for i, r in enumerate(rows[:30]):
        t = [norm(c) for c in r]
        if any(x.startswith(("入札業者名", "業者名")) for x in t) and any(x.startswith("工事名") for x in t):
            head = i
            break
    if head is None:
        return []
    col = {}
    for j, c in enumerate(rows[head]):
        t = norm(c)
        for k, name in COLS.items():
            if t.startswith(k) and name not in col:
                col[name] = j
                break
    if "bidder" not in col or "title" not in col:
        return []
    if HEADERS_SEEN is not None:
        HEADERS_SEEN.append(([norm(c) for c in rows[head] if norm(c)], sorted(col)))
    out, last = [], {}
    for r in rows[head + 1:]:
        cell = lambda name: r[col[name]] if name in col and col[name] < len(r) else None  # noqa: E731
        bidder = norm(cell("bidder"))
        if not bidder or bidder in ("金額", "評価値") or re.fullmatch(r"[\d.]+|第?\d回目?", bidder):
            continue
        rec = {k: cell(k) for k in ("office", "title", "place", "bid_date", "contract_date", "work_type", "method", "sogo", "yotei", "kijun")}
        if not norm(rec["title"]):  # 2社目以降で工事の欄が空の様式（結合セル）
            rec = {k: rec[k] if norm(rec[k]) else last.get(k) for k in rec}
        last = rec
        amt_raw = cell("amount")
        note = " ".join(norm(x) for x in r[col["note"]:] if norm(x)) if "note" in col else ""
        # 入札額: 「入札結果」の1回目の金額。2回目・3回目があればその最後の金額（再入札）
        amounts = []
        if "amount" in col:
            end = col.get("estimate", col.get("note", len(r)))
            seg = r[col["amount"]:end]
            amounts = [to_num(x) for x in seg[0::2]]  # 金額・評価値が交互
            amounts = [a for a in amounts if a and a > 1000]
        result_words = " ".join(norm(x) for x in r[col["amount"]:col.get("note", len(r))] if isinstance(x, str) and not to_num(x)) if "amount" in col else ""
        out.append({
            "office": norm(rec["office"]), "title": norm(rec["title"]), "place": norm(rec["place"]) or None,
            "bid_date": to_date(rec["bid_date"]), "contract_date": to_date(rec["contract_date"]),
            "work_type": norm(rec["work_type"]), "method": norm(rec["method"]), "sogo": norm(rec["sogo"]),
            "yotei": to_num(rec["yotei"]), "kijun": to_num(rec["kijun"]),
            "bidder": bidder, "address": norm(cell("address")) or None,
            "corp_no_raw": (re.sub(r"\D", "", norm(cell("corp_no_raw")).split(".")[0]) or None) if "corp_no_raw" in col else None,
            "tech_score": to_num(cell("tech_score")), "amount": amounts[-1] if amounts else None,
            "result": result_words[:40] or None, "note": note[:60] or None,
            "won": bool(re.search(r"落札|決定|契約", note)) or bool(re.search(r"落札|決定", result_words)),
            "amount_raw": norm(amt_raw)[:20],
        })
    return out


def cmd_parse() -> None:
    import duckdb

    state = json.loads(STATE.read_text(encoding="utf-8"))
    names = {b["id"]: b["name"] for b in load_sources()}
    recs, nfiles, nzero, logged = [], 0, [], set()
    for url, f in sorted(state["files"].items()):
        p = RAW / f"{f['sha']}.{f['ext']}"
        if not p.exists():
            continue
        nfiles += 1
        got = 0
        global HEADERS_SEEN
        HEADERS_SEEN = [] if f["bureau"] not in logged else None
        try:
            for sheet, rows in rows_of(p):
                for r in parse_sheet(rows):
                    r |= {"bureau": f["bureau"], "bureau_name": names.get(f["bureau"]), "source_url": url, "sheet": sheet, "fetched_on": f["fetched_on"]}
                    recs.append(r)
                    got += 1
        except Exception as e:  # noqa: BLE001
            log(f"読めない {url}: {e}")
        if not got:
            nzero.append(url)
        if HEADERS_SEEN:
            logged.add(f["bureau"])
            log(f"[{f['bureau']}] 見出し {HEADERS_SEEN[0][0]} → 読めた列 {HEADERS_SEEN[0][1]}")
        nodate = sum(1 for r in recs[-got:] if not (r["bid_date"] or r["contract_date"])) if got else 0
        if nodate:
            log(f"  日付が読めない行 {nodate}/{got}: {url}")
    # 工事ごとに落札者の印がない様式（古い近畿など）は、総合評価なら評価値…は列が不定なので、最も低い有効な入札額の社を落札とみなす
    by = {}
    for r in recs:
        r["tender_id"] = hashlib.sha1("|".join([r["bureau"], r["office"], r["title"], r["bid_date"] or r["contract_date"] or ""]).encode()).hexdigest()[:16]
        by.setdefault(r["tender_id"], []).append(r)
    inferred = 0
    for rs in by.values():
        if not any(r["won"] for r in rs):
            ok = [r for r in rs if r["amount"] and not re.search(r"無効|辞退|失格|超過|欠席", (r["result"] or "") + (r["note"] or ""))]
            if len(ok) == 1 or (ok and not any("有" in (r["sogo"] or "") for r in rs)):
                w = min(ok, key=lambda r: r["amount"])
                w["won"], w["won_inferred"] = True, True
                inferred += 1
    # 同じ工事が2つのファイル（訂正版など）に出たら、後から取った方だけ残す
    newest = {}
    for r in recs:
        k = r["tender_id"]
        newest[k] = max(newest.get(k, ""), r["fetched_on"] + r["source_url"])
    recs = [r for r in recs if r["fetched_on"] + r["source_url"] == newest[r["tender_id"]]]
    con = duckdb.connect()
    cols = ["tender_id", "bureau", "bureau_name", "office", "title", "place", "bid_date", "contract_date", "work_type", "method", "sogo",
            "yotei", "kijun", "bidder", "address", "corp_no_raw", "tech_score", "amount", "result", "note", "won", "won_inferred",
            "source_url", "sheet", "fetched_on"]
    con.execute("CREATE TABLE t (" + ", ".join(f"{c} {'DOUBLE' if c in ('yotei', 'kijun', 'tech_score', 'amount') else 'BOOLEAN' if c in ('won', 'won_inferred') else 'VARCHAR'}" for c in cols) + ")")
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(cols))})", [[r.get(c) for c in cols] for r in recs])
    con.execute(f"COPY t TO '{TABLE}' (FORMAT parquet, COMPRESSION zstd)")
    n_t = len({r["tender_id"] for r in recs})
    log(f"files {nfiles}（工事の表が見つからない {len(nzero)}） rows {len(recs):,} tenders {n_t:,} 落札の印がなく推定 {inferred}")
    for u in nzero[:20]:
        log("  表なし:", u)


# ---------------------------------------------------------------- publish（名寄せ）
JV_RE = re.compile(r"(特定建設工事|経常建設|地域維持型建設|地域維持型|地域維持|復旧・復興建設工事|建設工事|建設)?共同企業体$|[ＪJ][ＶV]$|共同体$|\(共\)$")
JV_SHORT_SUFFIX = ["", "建設", "組", "工業", "建設工業", "土木", "工務店", "道路", "建設興業", "興業", "産業"]


def office_pref(office: str, prefs: list[str]) -> str | None:
    """事務所名に都道府県の短い名前が入っていればその県（例: 鳥取河川国道事務所 → 鳥取県）。"""
    for p in prefs:
        s = re.sub(r"[都道府県]$", "", p)
        if s and s in office:
            return p
    return None


def cmd_publish() -> None:
    import duckdb

    con = duckdb.connect()
    comp = DATA / "companies_construction.parquet"
    srcs = {b["id"]: b for b in load_sources()}
    all_prefs = [p for b in srcs.values() for p in b["prefectures"]] + ["北海道", "沖縄県"]
    # 名寄せの辞書: 商号（空白なし）→ [(法人番号, 都道府県, 許可あり)]
    exact, short = {}, {}
    for corp, name, pref, official in con.sql(f"SELECT corp_no, name, pref_name, official FROM '{comp}'").fetchall():
        k = re.sub(r"[\s　]+", "", name or "")
        exact.setdefault(k, []).append((corp, pref, bool(official)))
        s = LEGAL_WORDS.sub("", k)
        if len(s) >= 2 and official:
            short.setdefault(s, []).append((corp, pref, True))
    valid = {c for v in exact.values() for c, _, _ in v}

    def pick(cands, prefs):
        if len(cands) == 1:
            return cands[0][0]
        off = [c for c in cands if c[2]]
        if len(off) == 1:
            return off[0][0]
        loc = [c for c in (off or cands) if c[1] in prefs]
        if len(loc) == 1:
            return loc[0][0]
        return None

    rows = con.sql(f"SELECT * FROM '{TABLE}'").fetchall()
    cols = [d[0] for d in con.sql(f"SELECT * FROM '{TABLE}' LIMIT 0").description]
    memo = {}
    bidders, jv_members = [], []
    for row in rows:
        r = dict(zip(cols, row))
        b = srcs[r["bureau"]]
        op = office_pref(r["office"], all_prefs)
        prefs = [op] if op else b["prefectures"]
        if r.get("address"):
            ap = next((p for p in all_prefs if r["address"].startswith(p)), None)
            prefs = [ap] if ap else prefs
        name = r["bidder"]
        corp, conf, method = None, None, None
        raw = r.get("corp_no_raw")
        if raw and len(raw) == 13 and raw in valid:
            corp, conf, method = raw, "A", "corp_no"
        elif raw and len(raw) == 13:
            corp, conf, method = raw, "A", "corp_no(建設関連外)"
        elif not JV_RE.search(name):
            key = (name, tuple(prefs))
            if key not in memo:
                memo[key] = pick(exact.get(houjin_key(name), []), prefs)
            corp = memo[key]
            conf, method = ("B", "name") if corp else (None, "unmatched")
        else:
            method = "jv"
            body = JV_RE.sub("", name)
            for m in [x for x in re.split(r"[・･、,]", body) if x]:
                k = houjin_key(m)
                if LEGAL_WORDS.search(k):
                    c = pick(exact.get(k, []), prefs)
                else:  # JV の構成員は略称（「平山」=平山建設など）。よくある語尾を足して探し、管内で1社に絞れたときだけ
                    cands = [x for suf in JV_SHORT_SUFFIX for x in short.get(k + houjin_key(suf), [])]
                    c = pick(list({x[0]: x for x in cands}.values()), prefs)
                jv_members.append({"tender_id": r["tender_id"], "jv_name": name, "member": m, "corp_no": c, "confidence": "C" if c else None})
        bidders.append({"tender_id": r["tender_id"], "corp_no": corp, "name": name, "amount": r["amount"], "tech_score": r["tech_score"],
                        "result": r["result"], "won": bool(r["won"]), "won_inferred": bool(r.get("won_inferred")), "confidence": conf, "match": method})
    # 工事（1行 = 1工事）
    tenders = {}
    for row in rows:
        r = dict(zip(cols, row))
        t = tenders.setdefault(r["tender_id"], {k: r[k] for k in ("tender_id", "bureau", "bureau_name", "office", "title", "place", "bid_date", "contract_date",
                                                                    "work_type", "method", "sogo", "yotei", "kijun", "source_url")} | {"n_bidders": 0})
        t["n_bidders"] += 1
        # 都道府県: 施工場所（ある局だけ）→ 事務所名の県名 の順
        t["pref"] = next((x for x in all_prefs if (r.get("place") or "").startswith(x)), None) or office_pref(r["office"], all_prefs)
    # 事務所名に県名がない（淀川河川事務所など）ときは、その事務所の工事に入札した会社の所在地の多数（6割以上）で推定する
    pref_of = dict(con.sql(f"SELECT corp_no, pref_name FROM '{comp}'").fetchall())
    office_of = {r[cols.index("tender_id")]: (r[cols.index("bureau")], r[cols.index("office")]) for r in rows}
    votes = {}
    for x in bidders:
        if x["corp_no"] and pref_of.get(x["corp_no"]):
            bo = office_of[x["tender_id"]]
            if pref_of[x["corp_no"]] in srcs[bo[0]]["prefectures"]:
                votes.setdefault(bo, {}).setdefault(pref_of[x["corp_no"]], 0)
                votes[bo][pref_of[x["corp_no"]]] += 1
    guess = {}
    for bo, v in votes.items():
        p, n = max(v.items(), key=lambda kv: kv[1])
        if n >= 5 and n / sum(v.values()) >= 0.6:
            guess[bo] = p
    for t in tenders.values():
        if not t["pref"] and (t["bureau"], t["office"]) in guess:
            t["pref"], t["pref_guess"] = guess[(t["bureau"], t["office"])], True
    win = {}
    for x in bidders:
        if x["won"]:
            win.setdefault(x["tender_id"], x)
    for t in tenders.values():
        w = win.get(t["tender_id"])
        t |= {"winner": w["name"] if w else None, "winner_corp_no": w["corp_no"] if w else None, "contract_amount": w["amount"] if w else None}

    def write(name, recs, types):
        con.execute(f"CREATE OR REPLACE TABLE w ({', '.join(f'{k} {v}' for k, v in types.items())})")
        con.executemany(f"INSERT INTO w VALUES ({', '.join('?' * len(types))})", [[x.get(k) for k in types] for x in recs])
        con.execute(f"COPY (SELECT * FROM w ORDER BY 1) TO '{DATA / name}' (FORMAT parquet, COMPRESSION zstd)")

    V, D, B = "VARCHAR", "DOUBLE", "BOOLEAN"
    write("tender_construction.parquet", sorted(tenders.values(), key=lambda t: t["tender_id"]),
          {"tender_id": V, "bureau": V, "bureau_name": V, "office": V, "pref": V, "title": V, "place": V, "bid_date": "DATE", "contract_date": "DATE",
           "work_type": V, "method": V, "sogo": V, "yotei": D, "kijun": D, "pref_guess": B, "n_bidders": "INTEGER", "winner": V, "winner_corp_no": V,
           "contract_amount": D, "source_url": V})
    write("bidder_construction.parquet", bidders,
          {"tender_id": V, "corp_no": V, "name": V, "amount": D, "tech_score": D, "result": V, "won": B, "won_inferred": B, "confidence": V, "match": V})
    write("jv_member_construction.parquet", jv_members, {"tender_id": V, "jv_name": V, "member": V, "corp_no": V, "confidence": V})
    nb = len(bidders)
    matched = sum(1 for x in bidders if x["corp_no"])
    jv = sum(1 for x in bidders if x["match"] == "jv")
    stats = {"updated": now_jst().isoformat(), "source": SOURCE_NAME, "tenders": len(tenders), "bid_rows": nb,
             "matched_rows": matched, "jv_rows": jv, "unmatched_rows": nb - matched - jv,
             "jv_members": len(jv_members), "jv_members_matched": sum(1 for x in jv_members if x["corp_no"]),
             "companies": len({x["corp_no"] for x in bidders if x["corp_no"]}),
             "by_bureau": {k: v for k, v in con.sql(f"SELECT bureau, count(*) FROM '{DATA / 'tender_construction.parquet'}' GROUP BY 1 ORDER BY 1").fetchall()},
             "contract_from": str(con.execute(f"SELECT min(contract_date) FROM '{DATA / 'tender_construction.parquet'}'").fetchone()[0]),
             "contract_to": str(con.execute(f"SELECT max(contract_date) FROM '{DATA / 'tender_construction.parquet'}'").fetchone()[0])}
    (DATA / "bids_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(json.dumps(stats, ensure_ascii=False))


def cmd_check(q: str, n: int) -> None:
    import duckdb
    print(duckdb.sql(f"""SELECT t.bureau, t.office, t.title, t.contract_date, b.name, b.corp_no, b.confidence, b.amount, b.won
                         FROM '{DATA / 'bidder_construction.parquet'}' b JOIN '{DATA / 'tender_construction.parquet'}' t USING (tender_id)
                         WHERE b.name LIKE ? OR t.title LIKE ? ORDER BY t.contract_date DESC LIMIT {n}""", params=[f"%{q}%", f"%{q}%"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "parse", "publish", "check", "pack", "unpack"])
    ap.add_argument("q", nargs="?")
    ap.add_argument("--minutes", type=float, default=60)
    ap.add_argument("--refetch", action="store_true")
    ap.add_argument("-n", type=int, default=40)
    a = ap.parse_args()
    BUILD.mkdir(parents=True, exist_ok=True)
    if a.cmd == "fetch":
        cmd_fetch(a.minutes, a.refetch)
    elif a.cmd == "parse":
        cmd_parse()
    elif a.cmd == "publish":
        cmd_publish()
    elif a.cmd == "check":
        cmd_check(a.q or "", a.n)
    elif a.cmd == "pack":
        pack()
    elif a.cmd == "unpack":
        unpack()
    return 0


if __name__ == "__main__":
    sys.exit(main())
