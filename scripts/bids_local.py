"""都道府県・市区町村の公共工事の入札結果（落札者）を集め、国の入札結果（scripts/bids.py）と同じ形の表にする。

取得元は scripts/bid_sources_local.json。自治体ごとに様式がばらばらなので、見出しの言い方（「契約業者名」「落札者」「請負業者名」…）を
COLS の言い換えで読み、1行 = 1工事 にそろえる。入れるのは CSV・Excel で出ていて、利用規約で再配布が認められているもの（CC BY など）だけ。

  python scripts/bids_local.py fetch [--minutes 30] [--refetch]
      ページ（または CKAN）を辿ってファイルを集める（build/bids_local_raw/、build/bids_local_state.json）
  python scripts/bids_local.py parse
      全部読み直して build/bids_local.parquet（1行 = 1工事 × 入札した1社。多くの自治体は落札者だけ）
  python scripts/bids_local.py publish
      法人番号に名寄せし、画面用 public/data/tender_local.parquet・bidder_local.parquet・jv_member_local.parquet と bids_local_stats.json
  python scripts/bids_local.py check <社名か工事名の一部>

発注者の id は「lg:全国地方公共団体コード」（例 lg:300004 = 和歌山県）。edges.py が 会社 → 発注者 の線（won_from）にする。
確からしさ: B = 社名が建設関連の会社に1社だけ一致（同名が複数なら発注した自治体の都道府県で1社）/ C = JV の構成員を略称から推定。
"""
from __future__ import annotations

import argparse
import csv
import datetime as dt
import hashlib
import io
import json
import re
import sys
import tarfile
import time
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from bids import JV_RE, JV_SHORT_SUFFIX, decode, get, links, norm, rows_of, to_num  # noqa: E402
from bids import to_date as _to_date  # noqa: E402
from common import BUILD, PUBLIC, ROOT, log, now_jst, write_source_log  # noqa: E402
from ontology import LEGAL_WORDS, houjin_key  # noqa: E402

SOURCES = ROOT / "scripts" / "bid_sources_local.json"
RAW = BUILD / "bids_local_raw"
STATE = BUILD / "bids_local_state.json"
TABLE = BUILD / "bids_local.parquet"
DATA = PUBLIC / "data"


def load_sources() -> list[dict]:
    return json.loads(SOURCES.read_text(encoding="utf-8"))["sources"]


# ---------------------------------------------------------------- fetch
def find_files(s: dict) -> dict[str, dict]:
    """取りに行くファイル → {text, page}。"""
    found = {}
    if s["mode"] == "ckan":
        _, body = get(s["api"])
        for r in json.loads(body)["result"]["resources"]:
            if re.search(s.get("resource_name", ""), r.get("name") or "") and (r.get("format") or "").upper() in ("CSV", "XLS", "XLSX"):
                found[r["url"]] = {"text": r.get("name"), "page": s["terms_url"]}
        return found
    host = {urllib.parse.urlparse(u).netloc for u in s["start"]}
    seen, queue = set(), [(u, 0) for u in s["start"]]
    while queue and len(seen) < 40:
        url, depth = queue.pop(0)
        if url in seen:
            continue
        seen.add(url)
        try:
            final, body = get(url)
        except Exception as e:  # noqa: BLE001
            log(f"[{s['id']}] page NG {url}: {e}")
            continue
        time.sleep(1)
        before = len(found)
        for a, text in links(decode(body), final):
            if urllib.parse.urlparse(a).netloc not in host | {urllib.parse.urlparse(final).netloc}:
                continue
            if re.search(s["file"], a, re.I) and (not s.get("file_text") or re.search(s["file_text"], text)):
                found.setdefault(a, {"text": text, "page": final})
            elif depth < 1 and s.get("follow_text") and re.search(s["follow_text"], text) and not a.lower().endswith((".pdf", ".xls", ".xlsx", ".csv")):
                queue.append((a, depth + 1))
        log(f"[{s['id']}] page {final} → files {len(found) - before}")
    return found


def cmd_fetch(minutes: float, refetch: bool, only: str | None) -> None:
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"files": {}}
    files = state["files"]
    RAW.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + minutes * 60
    today = now_jst().date()
    for s in load_sources():
        if only and s["id"] != only:
            continue
        try:
            found = find_files(s)
        except Exception as e:  # noqa: BLE001
            log(f"[{s['id']}] 一覧 NG: {e}")
            continue
        log(f"[{s['id']}] files {len(found)}")
        for url, meta in sorted(found.items()):
            st = files.get(url)
            # 新しいファイルは取る。取ったものも、出てから1年のあいだは月の途中で書き足される（年度・月のファイル）ので週に1回取り直す
            if st and not refetch and (st["first_seen"] < (today - dt.timedelta(days=400)).isoformat()
                                       or st["fetched_on"] > (today - dt.timedelta(days=7)).isoformat()):
                continue
            if time.time() > deadline:
                log("時間切れ。残りは次回")
                break
            try:
                _, body = get(url)
            except Exception as e:  # noqa: BLE001
                log(f"[{s['id']}] file NG {url}: {e}")
                write_source_log({"source": "bids_local", "url": url, "ok": False, "error": str(e)[:200], "at": now_jst().isoformat()}, "bids_local_source_log.jsonl")
                continue
            time.sleep(1)
            sha = hashlib.sha256(body).hexdigest()[:20]
            ext = "xlsx" if body[:2] == b"PK" else "xls" if body[:4] == b"\xd0\xcf\x11\xe0" else "csv"
            (RAW / f"{sha}.{ext}").write_bytes(body)
            files[url] = {"source": s["id"], "sha": sha, "ext": ext, "text": meta["text"], "page": meta["page"],
                          "first_seen": (st or {}).get("first_seen", today.isoformat()), "fetched_on": today.isoformat(), "bytes": len(body)}
            write_source_log({"source": "bids_local", "url": url, "ok": True, "bytes": len(body), "sha": sha, "at": now_jst().isoformat()}, "bids_local_source_log.jsonl")
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=0), encoding="utf-8")
    used = {f"{v['sha']}.{v['ext']}" for v in files.values()}
    for p in RAW.iterdir():
        if p.name not in used:
            p.unlink()
    log(f"files {len(files)}")


def pack() -> None:
    with tarfile.open(BUILD / "bids_local_raw.tar.gz", "w:gz") as t:
        t.add(RAW, arcname="bids_local_raw")
        t.add(STATE, arcname="bids_local_state.json")


def unpack() -> None:
    p = BUILD / "bids_local_raw.tar.gz"
    if p.exists():
        with tarfile.open(p) as t:
            t.extractall(BUILD, filter="data")


# ---------------------------------------------------------------- parse
COLS = [  # (列名, 見出しの言い方)。見出しは NFKC・空白なしにして前方一致。先に書いたものを優先
    ("title", r"工事名|工事・業務名|工事件名|案件名|件名|工事\(委託\)名|調達案件名称|入札件名"),
    ("dept", r"担当部局名|部局名"),
    ("office", r"執行課所名|執行課名|担当課名|担当課|事務所名|組織名|発注課|所管課|契約担当課"),
    ("place", r"工事場所|施工場所|履行場所|工事箇所|納入場所"),
    ("bid_date", r"入札日|開札日|開札年月日|入札年月日|入札執行日|開札日時"),
    ("contract_date", r"契約日|契約年月日|契約締結日|契約締結年月日"),
    ("work_type", r"工種又は業種名|発注工種名称|工種|業種|工事の種類|品目分類"),
    ("method", r"入札方式|入札形式|契約方法|契約名称|入札・契約方式|公示種別"),
    ("kind", r"契約種別|カテゴリー|執行区分名称|区分$"),
    ("yotei", r"予定価格"),
    ("kijun", r"最低制限価格|調査基準価格|低入札調査基準価格"),
    ("amount", r"落札価格|落札金額|落札\(決定\)金額|契約金額|当初契約金額|落札額|契約額"),
    ("winner", r"契約業者名|契約者名|落札者|落札業者|請負業者名|契約相手方|受注者|契約の相手方|落札者名称|事業者名"),
    ("bidders", r"入札業者名|入札参加者名|入札者名"),
    ("n_bidders", r"応札業者数|入札参加者数|応札者数|入札者数|参加者数|指名業者数"),
    ("case_no", r"工事番号|工事・業務番号|契約番号|整理番号|入札公告番号|案件番号"),
    ("winner_corp_no", r"法人番号|落札者法人番号"),
]
NOT_HEAD = re.compile(r"率|番号$|^no\.?$|^番号$")
PAREN = r"(\s*[（(][^）)]*[）)])*$"
NOT_WORK = re.compile(r"(業務|委託|設計|測量|調査|点検|購入|借上|賃貸借|監理)" + PAREN)  # 件名の終わりで工事かどうかを見る
IS_WORK = re.compile(r"工事" + PAREN)


def to_date(v) -> str | None:
    if isinstance(v, (int, float)) and 19000101 <= v <= 21001231:
        v = str(int(v))
    s = norm(v)
    m = re.fullmatch(r"(\d{4})(\d{2})(\d{2})", s)
    if m:
        try:
            return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3))).isoformat()
        except ValueError:
            return None
    return _to_date(v)


def money(v) -> float | None:
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return float(v)
    s = re.sub(r"[\\¥￥,円\s]", "", norm(v))
    m = re.match(r"-?\d+(\.\d+)?", s)
    return float(m.group(0)) if m else None


# 会社名の後ろに付いた代表者の肩書と氏名・所在地は外す（個人名は載せない）
REP = re.compile(r"[\s　]+(代表|取締役|社長|理事長|会長|専務|常務|所長|支店長|営業所長|執行役員|組合長|会頭)\S*([\s　]+\S+)*$")
PERSONAL = re.compile(r"^(個人|一人親方)$")


BRANCH = re.compile(r"^(.+?(?:株式会社|有限会社|合同会社|合資会社|合名会社|\(株\)|\(有\)|\(同\)|\(資\)|\(名\)))\s*(\S*(?:支店|支社|営業所|出張所|事業所|本店|本社)\S*)$")
BRANCH_TAIL = re.compile(r"^(.+?(?:株式会社|有限会社|合同会社|合資会社|合名会社|\(株\)|\(有\)|\(同\)|\(資\)|\(名\))?\S*)\s+\S*(?:支店|支社|営業所|出張所|事業所)\S*$")


def clean_company(s) -> str:
    raw = unicodedata_norm(str(s or "")).strip()
    raw = REP.sub("", raw)
    raw = re.sub(r"\s+", " ", raw).strip(" 　\n\t")
    # 「日本調理機(株)東北支店青森営業所」「○○株式会社 青森営業所」→ 会社の名前だけ（支店は法人番号を持たない）
    m = BRANCH.match(raw) or BRANCH_TAIL.match(raw)
    if m and re.search(r"株式会社|有限会社|合同会社|合資会社|合名会社|\((株|有|同|資|名)\)", m.group(1)):
        raw = m.group(1).strip()
    return raw


def unicodedata_norm(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFKC", s)


def read_table(path: Path):
    """ファイルを [(シート名, 行のリスト)] にする。CSV は文字コードを当てる。"""
    if path.suffix == ".csv":
        text = decode(path.read_bytes()).lstrip("﻿")
        yield "csv", list(csv.reader(io.StringIO(text)))
    else:
        yield from rows_of(path)


HEADERS_SEEN: dict[str, str] = {}


def find_header(rows: list[list]) -> tuple[int, dict] | None:
    for i, r in enumerate(rows[:40]):
        t = [norm(c) for c in r]
        col = {}
        for j, x in enumerate(t):
            if not x or len(x) > 40:
                continue
            for name, pat in COLS:
                if name in col:
                    continue
                if re.match(pat, x) and not (name in ("title", "winner") and NOT_HEAD.search(x)):
                    col[name] = j
                    break
        if "title" in col and ("winner" in col or "bidders" in col):
            return i, col
    return None


def parse_sheet(rows: list[list], src: dict, key: str) -> list[dict]:
    h = find_header(rows)
    if not h:
        return []
    head, col = h
    if src["id"] not in HEADERS_SEEN:
        HEADERS_SEEN[src["id"]] = f"見出し {[norm(c) for c in rows[head] if norm(c)]} → {sorted(col)}"
        log(f"[{src['id']}] {HEADERS_SEEN[src['id']]}")
    out, last = [], {}
    for r in rows[head + 1:]:
        cell = lambda name: r[col[name]] if name in col and col[name] < len(r) else None  # noqa: E731
        title = norm(cell("title"))
        winner = clean_company(cell("winner"))
        bidders_raw = str(cell("bidders") or "")
        if not title and not winner and not bidders_raw.strip():
            continue
        if not title and last:  # 結合セルの2社目以降
            title = last["title"]
        if not title or title in ("合計", "計") or re.fullmatch(r"[\d,.\s]+", title):
            continue
        kind = norm(cell("kind"))
        wt = norm(cell("work_type"))
        # 工事だけ（委託・物品・役務は外す）。種別の列がなければ件名で見る
        if kind and not re.search(r"工事", kind) or kind and re.search(r"委託|業務", kind):
            continue
        if not kind and NOT_WORK.search(title) and not IS_WORK.search(title):
            continue
        office = " ".join(x for x in (norm(cell("dept")), norm(cell("office"))) if x)
        rec = {"source": src["id"], "agency": f"lg:{src['code']}", "agency_name": src["name"], "agency_kind": src["kind"], "pref": src["pref"],
               "office": office, "title": title, "place": norm(cell("place")) or None,
               "bid_date": to_date(cell("bid_date")), "contract_date": to_date(cell("contract_date")),
               "work_type": wt or None, "method": norm(cell("method")) or None,
               "yotei": money(cell("yotei")), "kijun": money(cell("kijun")),
               "n_bidders": int(money(cell("n_bidders")) or 0) or None, "case_no": norm(cell("case_no")) or None, "source_key": key}
        last = rec
        amount = money(cell("amount"))
        names = []
        if bidders_raw.strip():  # 「(1)A社\n(2)B社（辞退）」のように入札した全社が1つのセルにある様式
            for part in re.split(r"\n|(?=\(\d+\))|(?=（\d+）)", unicodedata_norm(bidders_raw)):
                part = re.sub(r"^\(\d+\)\s*", "", part.strip())
                if not part:
                    continue
                note = "".join(re.findall(r"\((辞退|無効|失格|欠席|不参加)\)$", part))
                nm = clean_company(re.sub(r"\((辞退|無効|失格|欠席|不参加)\)$", "", part))
                names.append((nm, note))
        if winner and winner not in [n for n, _ in names]:
            names.append((winner, ""))
        for nm, note in names:
            if not nm or PERSONAL.search(nm):
                continue
            won = bool(winner) and nm == winner
            out.append(rec | {"bidder": nm, "won": won, "winner_name": winner, "amount": amount if won else None, "result": note or None,
                              "corp_no_raw": re.sub(r"\D", "", norm(cell("winner_corp_no"))) or None if won else None})
    return out


def cmd_parse() -> None:
    import duckdb

    state = json.loads(STATE.read_text(encoding="utf-8"))
    srcs = {s["id"]: s for s in load_sources()}
    recs, zero = [], []
    for url, f in sorted(state["files"].items()):
        p = RAW / f"{f['sha']}.{f['ext']}"
        s = srcs.get(f["source"])
        if not p.exists() or not s:
            continue
        got = 0
        try:
            for sheet, rows in read_table(p):
                for r in parse_sheet(rows, s, url):
                    recs.append(r | {"source_url": url, "page_url": f["page"], "fetched_on": f["fetched_on"]})
                    got += 1
        except Exception as e:  # noqa: BLE001
            log(f"読めない {url}: {e}")
        if not got:
            zero.append(url)
    for r in recs:
        d = r["contract_date"] or r["bid_date"] or ""
        # 同じ日に同じ件名の工事（工区違いなど）が別の会社に落ちることがあるので、番号と落札者も id に入れる
        r["tender_id"] = "L" + hashlib.sha1("|".join([r["agency"], r["office"], r["title"], d, r.get("case_no") or "", r.get("winner_name") or ""]).encode()).hexdigest()[:15]
    # 同じ工事が2つのファイル（訂正版・年度と月の両方・BODIK と県サイト）に出たら、後から取った方だけ残す
    newest = {}
    for r in recs:
        newest[r["tender_id"]] = max(newest.get(r["tender_id"], ""), r["fetched_on"] + r["source_url"])
    recs = [r for r in recs if r["fetched_on"] + r["source_url"] == newest[r["tender_id"]]]
    seen, uniq = set(), []
    for r in recs:  # 同じファイルの中の重複行
        k = (r["tender_id"], r["bidder"])
        if k not in seen:
            seen.add(k)
            uniq.append(r)
    recs = uniq
    cols = {"tender_id": "VARCHAR", "source": "VARCHAR", "agency": "VARCHAR", "agency_name": "VARCHAR", "agency_kind": "VARCHAR", "pref": "VARCHAR",
            "office": "VARCHAR", "title": "VARCHAR", "place": "VARCHAR", "bid_date": "VARCHAR", "contract_date": "VARCHAR", "work_type": "VARCHAR",
            "method": "VARCHAR", "yotei": "DOUBLE", "kijun": "DOUBLE", "n_bidders": "INTEGER", "bidder": "VARCHAR", "won": "BOOLEAN",
            "amount": "DOUBLE", "result": "VARCHAR", "corp_no_raw": "VARCHAR", "source_url": "VARCHAR", "page_url": "VARCHAR", "fetched_on": "VARCHAR"}
    con = duckdb.connect()
    con.execute(f"CREATE TABLE t ({', '.join(f'{k} {v}' for k, v in cols.items())})")
    con.executemany(f"INSERT INTO t VALUES ({', '.join('?' * len(cols))})", [[r.get(c) for c in cols] for r in recs])
    con.execute(f"COPY t TO '{TABLE}' (FORMAT parquet, COMPRESSION zstd)")
    log(f"rows {len(recs):,} tenders {len({r['tender_id'] for r in recs}):,} 表が見つからない {len(zero)}")
    for k, n, t, d0, d1 in con.execute("SELECT source, count(*), count(DISTINCT tender_id), min(coalesce(contract_date, bid_date)), max(coalesce(contract_date, bid_date)) FROM t GROUP BY 1 ORDER BY 1").fetchall():
        log(f"  {k}: 行 {n:,} 工事 {t:,} {d0}〜{d1}")
    for u in zero[:30]:
        log("  表なし:", u)


# ---------------------------------------------------------------- publish（名寄せ）
BRANCH_END = re.compile(r".{0,10}(支店|支社|営業所|出張所|事業所|本社|本店)$")


def stem(city: str) -> str:
    """市区町村名の語幹（「真岡市」→「真岡」、「有田郡広川町」→「広川」）。担当事務所の名前（真岡土木事務所）にも当たるように。"""
    c = re.sub(r"^.+?郡", "", city or "")
    c = re.sub(r"^(.+?市).+区$", r"\1", c)
    return re.sub(r"[市区町村]$", "", c)


def cmd_publish() -> None:
    import duckdb

    con = duckdb.connect()
    comp = DATA / "companies_construction.parquet"
    srcs = {s["id"]: s for s in load_sources()}
    exact, short = {}, {}
    for corp, name, pref, official, city, lic in con.sql(
            f"SELECT corp_no, name, pref_name, official, city_name, kyoka_expires IS NOT NULL FROM '{comp}'").fetchall():
        k = re.sub(r"[\s　]+", "", name or "")
        c = (corp, pref, bool(official), city or "", bool(lic))
        exact.setdefault(k, []).append(c)
        sk = LEGAL_WORDS.sub("", k)
        if len(sk) >= 2 and official:
            short.setdefault(sk, []).append(c)

    def pick(cands, pref, where=""):
        """同じ名前の会社が何社もあるときは、発注した自治体の都道府県 → 今も建設業許可がある → 工事場所・担当課に市区町村名が出る、の順で1社に絞る。"""
        if len(cands) == 1:
            return cands[0][0]
        off = [c for c in cands if c[2]]
        if len(off) == 1:
            return off[0][0]
        loc = [c for c in (off or cands) if c[1] == pref]
        if len(loc) == 1:
            return loc[0][0]
        lic = [c for c in loc if c[4]]
        if len(lic) == 1:
            return lic[0][0]
        near = [c for c in (lic or loc) if len(stem(c[3])) >= 2 and stem(c[3]) in where]
        return near[0][0] if len(near) == 1 else None

    rows = con.sql(f"SELECT * FROM '{TABLE}'").fetchall()
    cols = [d[0] for d in con.sql(f"SELECT * FROM '{TABLE}' LIMIT 0").description]
    memo, bidders, jv_members, tenders = {}, [], [], {}
    for row in rows:
        r = dict(zip(cols, row))
        name, pref = r["bidder"], r["pref"]
        where = f"{r['place'] or ''} {r['office'] or ''} {r['title'] or ''}"
        corp, conf, method = None, None, None
        if r.get("corp_no_raw") and len(r["corp_no_raw"]) == 13:
            corp, conf, method = r["corp_no_raw"], "A", "corp_no"
        elif not JV_RE.search(name):
            key = (name, pref, where)
            if key not in memo:
                k = houjin_key(name)
                c = pick(exact.get(k, []), pref, where)
                if not c and not LEGAL_WORDS.search(k):  # 「○○建設」のように法人の種類を省いた書き方
                    c = pick(short.get(k, []), pref, where)
                if not c and BRANCH_END.search(k):  # 「株式会社ウエスコ和歌山営業所」→ 前から縮めて商号に当たるところ
                    for i in range(len(k) - 2, 3, -1):
                        if k[:i] in exact and BRANCH_END.fullmatch(k[i:]):
                            c = pick(exact[k[:i]], pref, where)
                            break
                memo[key] = c
            corp = memo[key]
            conf, method = ("B", "name") if corp else (None, "unmatched")
        else:
            method = "jv"
            for m in [x for x in re.split(r"[・･、,]", JV_RE.sub("", name)) if x]:
                k = houjin_key(m)
                if LEGAL_WORDS.search(k):
                    c = pick(exact.get(k, []), pref, where)
                else:
                    cands = [x for suf in JV_SHORT_SUFFIX for x in short.get(k + houjin_key(suf), [])]
                    c = pick(list({x[0]: x for x in cands}.values()), pref, where)
                jv_members.append({"tender_id": r["tender_id"], "jv_name": name, "member": m, "corp_no": c, "confidence": "C" if c else None})
        bidders.append({"tender_id": r["tender_id"], "corp_no": corp, "name": name, "amount": r["amount"], "result": r["result"],
                        "won": bool(r["won"]), "confidence": conf, "match": method})
        t = tenders.setdefault(r["tender_id"], {k: r[k] for k in ("tender_id", "source", "agency", "agency_name", "agency_kind", "pref", "office", "title", "place",
                                                                   "bid_date", "contract_date", "work_type", "method", "yotei", "kijun", "source_url")}
                               | {"n_bidders": r["n_bidders"], "n_listed": 0, "source_name": f"{srcs[r['source']]['name']}の入札結果（{srcs[r['source']]['license']}）",
                                  "winner": None, "winner_corp_no": None, "contract_amount": None})
        t["n_listed"] += 1
        if r["won"]:
            t |= {"winner": name, "winner_corp_no": corp, "contract_amount": r["amount"]}

    def write(name, recs, types):
        con.execute(f"CREATE OR REPLACE TABLE w ({', '.join(f'{k} {v}' for k, v in types.items())})")
        con.executemany(f"INSERT INTO w VALUES ({', '.join('?' * len(types))})", [[x.get(k) for k in types] for x in recs])
        con.execute(f"COPY (SELECT * FROM w ORDER BY 1) TO '{DATA / name}' (FORMAT parquet, COMPRESSION zstd)")

    V, D, B, I = "VARCHAR", "DOUBLE", "BOOLEAN", "INTEGER"
    write("tender_local.parquet", sorted(tenders.values(), key=lambda t: t["tender_id"]),
          {"tender_id": V, "source": V, "agency": V, "agency_name": V, "agency_kind": V, "pref": V, "office": V, "title": V, "place": V,
           "bid_date": "DATE", "contract_date": "DATE", "work_type": V, "method": V, "yotei": D, "kijun": D, "n_bidders": I, "n_listed": I,
           "winner": V, "winner_corp_no": V, "contract_amount": D, "source_name": V, "source_url": V})
    write("bidder_local.parquet", bidders, {"tender_id": V, "corp_no": V, "name": V, "amount": D, "result": V, "won": B, "confidence": V, "match": V})
    write("jv_member_local.parquet", jv_members, {"tender_id": V, "jv_name": V, "member": V, "corp_no": V, "confidence": V})
    tp = DATA / "tender_local.parquet"
    by = {}
    for sid, name, n, w, wm, d0, d1 in con.execute(f"""
            SELECT t.source, any_value(t.agency_name), count(*), count(t.winner), count(t.winner_corp_no),
                   min(coalesce(t.contract_date, t.bid_date)), max(coalesce(t.contract_date, t.bid_date))
            FROM '{tp}' t GROUP BY 1 ORDER BY 1""").fetchall():
        by[sid] = {"name": name, "tenders": n, "with_winner": w, "winner_matched": wm, "from": str(d0), "to": str(d1),
                   "license": srcs[sid]["license"], "terms_url": srcs[sid]["terms_url"]}
    nb = len(bidders)
    stats = {"updated": now_jst().isoformat(), "tenders": len(tenders), "bid_rows": nb,
             "matched_rows": sum(1 for x in bidders if x["corp_no"]), "jv_rows": sum(1 for x in bidders if x["match"] == "jv"),
             "companies": len({x["corp_no"] for x in bidders if x["corp_no"]}), "by_source": by,
             "skipped": json.loads(SOURCES.read_text(encoding="utf-8"))["skipped"]}
    (DATA / "bids_local_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(json.dumps({k: v for k, v in stats.items() if k != "skipped"}, ensure_ascii=False))
    for n, c in con.execute(f"SELECT name, count(*) FROM '{DATA / 'bidder_local.parquet'}' WHERE corp_no IS NULL AND match = 'unmatched' GROUP BY 1 ORDER BY 2 DESC LIMIT 25").fetchall():
        log(f"  名寄せできない: {n} ×{c}")


def cmd_check(q: str, n: int) -> None:
    import duckdb
    print(duckdb.sql(f"""SELECT t.agency_name, t.office, t.title, t.contract_date, b.name, b.corp_no, b.confidence, b.amount, b.won
                         FROM '{DATA / 'bidder_local.parquet'}' b JOIN '{DATA / 'tender_local.parquet'}' t USING (tender_id)
                         WHERE b.name LIKE ? OR t.title LIKE ? ORDER BY t.contract_date DESC LIMIT {n}""", params=[f"%{q}%", f"%{q}%"]))


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "parse", "publish", "check", "pack", "unpack"])
    ap.add_argument("q", nargs="?")
    ap.add_argument("--minutes", type=float, default=30)
    ap.add_argument("--refetch", action="store_true")
    ap.add_argument("--only")
    ap.add_argument("-n", type=int, default=40)
    a = ap.parse_args()
    BUILD.mkdir(parents=True, exist_ok=True)
    {"fetch": lambda: cmd_fetch(a.minutes, a.refetch, a.only), "parse": cmd_parse, "publish": cmd_publish,
     "check": lambda: cmd_check(a.q or "", a.n), "pack": pack, "unpack": unpack}[a.cmd]()
    return 0


if __name__ == "__main__":
    sys.exit(main())
