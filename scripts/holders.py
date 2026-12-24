"""有価証券報告書（EDINET）の「大株主の状況」と「株式の保有状況（政策保有株式＝特定投資株式）」から、株主のつながりを作る。

  python scripts/holders.py fetch [--minutes 60]
      build/yuho_state.json（scripts/yuho.py scan が作る有報の一覧）から、会社ごとに最新の有報を選び、
      XBRL からこの2つの文章ブロックだけを build/holders_raw.jsonl.gz に足す（一度取った書類は取り直さない）
  python scripts/holders.py parse [--master build/company.parquet]
      表を読み、株主・保有先の社名を法人番号に名寄せして
        public/data/shareholder_construction.parquet   1行 = 会社 × 大株主（上位10位前後。株数・割合）
        public/data/crossholding_construction.parquet  1行 = 会社 × 保有している上場株式の銘柄（株数・貸借対照表計上額・保有目的・相手が自社株を持つか）
        public/data/holders_stats.json
  python scripts/holders.py check <社名>   読み取り結果を見る

名寄せの確からしさ: A = 有報を出している会社どうし（EDINET の法人番号） / B = 社名が企業マスタで1社だけ一致。
信託銀行の信託口・カストディ口座（中身は年金や投資信託の持ち分で、銀行自身の持ち分ではない）は線にしない。
個人の大株主は公開ファイルに出さない（取得記録 holders_raw.jsonl.gz も公開しない。Actions のキャッシュに暗号化して置く: scripts/private_store.sh）。
出典: EDINET（金融庁）。API キーは環境変数 EDINET_API_KEY。
"""
from __future__ import annotations

import argparse
import gzip
import io
import json
import os
import re
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, guard_docs, http_get, log, now_jst  # noqa: E402
from ontology import houjin_key  # noqa: E402
from yuho import grid, html_root, nfkc, slim_html  # noqa: E402

API = "https://api.edinet-fsa.go.jp/api/v2"
STATE = BUILD / "yuho_state.json"
RAW = BUILD / "holders_raw.jsonl.gz"
BLOCKS = {"MajorShareholdersTextBlock": "major", "ShareholdingsTextBlock": "holdings"}
CUSTODY = re.compile(r"信託口|カストディ|CUSTODY|NOMINEE|ノミニー|口座|退職給付信託|ESOP|持株会|自己株|株式給付信託|BNYM|STATE STREET|JP ?MORGAN|"
                     r"GOLDMAN|MORGAN STANLEY|CITI|HSBC|UBS|BNP|SSBTC|NORTHERN TRUST|BARCLAYS|DEUTSCHE|SOCIETE|MSIP|BOFA|"
                     r"JPLLC|LIMITED|LTD|INC|FUND|TRUST|BANK|PLC|S\.A|N\.A|AG$", re.I)


def raw_load() -> dict:
    out = {}
    if RAW.exists():
        with gzip.open(RAW, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out[r["doc_id"]] = r
    return out


def raw_save(raw: dict) -> None:
    with gzip.open(RAW, "wt", encoding="utf-8") as f:
        for k in sorted(raw):
            f.write(json.dumps(raw[k], ensure_ascii=False) + "\n")


def latest_docs(n_per: int = 1) -> list[tuple[str, dict]]:
    docs = json.loads(STATE.read_text(encoding="utf-8"))["docs"]
    by = {}
    for k, d in docs.items():
        by.setdefault(d.get("edinet"), []).append((d.get("period_end") or "", d.get("submitted") or "", k, d))
    out = []
    for xs in by.values():
        xs.sort(reverse=True)
        seen = set()
        for pe, _, k, d in xs:
            if pe in seen:
                continue
            seen.add(pe)
            out.append((k, d))
            if len(seen) >= n_per:
                break
    return out


def extract(zbytes: bytes) -> dict:
    from lxml import etree

    z = zipfile.ZipFile(io.BytesIO(zbytes))
    inst = [n for n in z.namelist() if "PublicDoc/" in n and n.endswith(".xbrl")]
    root = etree.fromstring(z.read(inst[0]), parser=etree.XMLParser(huge_tree=True, recover=True))
    out = {}
    for el in root:
        if not isinstance(el.tag, str) or "}" not in el.tag:
            continue
        local = el.tag.split("}")[1]
        cref = el.get("contextRef") or ""
        if local in BLOCKS and (cref.startswith("FilingDate") or cref.startswith("CurrentYear")):
            out[BLOCKS[local]] = slim_html(el.text or "")
    return out


def cmd_fetch(a) -> None:
    key = os.environ.get("EDINET_API_KEY")
    if not key:
        log("EDINET_API_KEY がない")
        return
    raw = raw_load()
    deadline = time.time() + a.minutes * 60
    todo = [(k, d) for k, d in latest_docs(a.years) if k not in raw]
    log(f"[holders] 取る有報 {len(todo)} 件（取得済み {len(raw)}）")
    ok = 0
    for k, d in todo:
        if time.time() > deadline:
            log("時間切れ。続きは次回")
            break
        try:
            b = http_get(f"{API}/documents/{k}?type=1&Subscription-Key={key}", timeout=120, retries=3)
            x = extract(b)
        except Exception as e:  # noqa: BLE001
            log(f"NG {k} {d.get('filer')}: {e}")
            continue
        raw[k] = {"doc_id": k, "meta": d, **x}
        ok += 1
        if ok % 25 == 0:
            log(f"  {ok} 件")
            raw_save(raw)
        time.sleep(1)
    raw_save(raw)
    log(f"[holders] 取得 {ok} 件、蓄積 {len(raw)} 件")


def num(s: str) -> float | None:
    s = nfkc(s).replace(",", "").replace("，", "")
    m = re.search(r"-?\d+(?:\.\d+)?", s)
    return float(m.group(0)) if m else None


def major_from_html(s: str) -> list[dict]:
    """大株主の状況: 氏名又は名称 | 住所 | 所有株式数 | 割合。"""
    root = html_root(s)
    if root is None:
        return []
    out = []
    for t in root.iter("table"):
        g = grid(t)
        cols, unit = {}, 1.0
        for row in g:
            if not cols:
                if any("氏名" in c or "名称" in c for c in row) and any("割合" in c for c in row):
                    for i, h in enumerate(row):
                        h2 = h.replace(" ", "")
                        if ("氏名" in h2 or "名称" in h2) and "name" not in cols:
                            cols["name"] = i
                        elif "住所" in h2 and "addr" not in cols:
                            cols["addr"] = i
                        elif "割合" in h2:
                            cols["ratio"] = i
                        elif "株式数" in h2 or "所有株" in h2:
                            cols["shares"] = i
                            unit = 1000.0 if "千株" in h2 else (100.0 if "百株" in h2 else 1.0)
                continue
            get = lambda k: row[cols[k]] if k in cols and cols[k] < len(row) else ""  # noqa: E731
            name = re.sub(r"\s+", " ", get("name")).strip()
            if not name or name in ("計", "合計") or "氏名" in name or name.startswith("(注") or name.startswith("（注"):
                continue
            r = num(get("ratio"))
            if r is None or r > 100:
                continue
            sh = num(get("shares"))
            out.append({"name": name, "address": get("addr"), "shares": sh * unit if sh is not None else None, "ratio": r})
        if out:
            break
    return out


def holdings_from_html(s: str) -> list[dict]:
    """特定投資株式の明細: 銘柄ごとに2行（株式数 / 貸借対照表計上額）。保有目的と「当社の株式の保有の有無」。"""
    root = html_root(s)
    if root is None:
        return []
    out, kind = [], None
    for el in root.iter("p", "table", "h3", "h4", "h5", "span", "div"):
        if el.tag != "table":
            if el.find(".//table") is not None:
                continue
            t = nfkc(" ".join(el.itertext()))
            if "特定投資株式" in t and len(t) < 60:
                kind = "特定投資株式"
            elif "みなし保有株式" in t and len(t) < 60:
                kind = "みなし保有株式"
            elif "保有目的が純投資目的である" in t and len(t) < 80:
                kind = "純投資"
            continue
        if kind not in ("特定投資株式", "みなし保有株式"):
            continue
        g = grid(el)
        if not g or not any("銘柄" in c for c in g[0] + (g[1] if len(g) > 1 else [])):
            continue
        hdr = next(i for i, row in enumerate(g) if any("銘柄" in c for c in row))
        heads = g[hdr]
        i_mut = next((i for i, h in enumerate(heads) if "保有の有無" in h), None)
        i_pur = next((i for i, h in enumerate(heads) if "保有目的" in h), None)
        i_cur = next((i for i, h in enumerate(heads) if "当事業年度" in h), 1)
        body = [r for r in g[hdr + 1:] if not any(("株式数" in c and "(株)" in c) for c in r[:1])]
        # 2行目の見出し（株式数(株) / 貸借対照表計上額(百万円)）を飛ばす
        body = [r for r in body if not (r and ("株式数" in r[0] or "貸借対照表" in r[0]))]
        prev = None
        for r in body:
            name = re.sub(r"\s+", " ", r[0]).strip() if r else ""
            if not name or "銘柄" in name or re.match(r"^(非上場株式|合計|計$|小計|その他|[-―－‐]+$)", name):
                continue
            if prev and prev["name"] == name:   # 同じ銘柄の2行目 = 貸借対照表計上額
                if prev.get("amount") is None:
                    prev["amount"] = num(r[i_cur]) if i_cur < len(r) else None
                continue
            m = r[i_mut] if i_mut is not None and i_mut < len(r) else ""
            prev = {"kind": kind, "name": name, "shares": num(r[i_cur]) if i_cur < len(r) else None, "amount": None,
                    "purpose": (r[i_pur] if i_pur is not None and i_pur < len(r) else "")[:400],
                    "mutual": True if re.match(r"\s*(有|○)", m) else (False if re.match(r"\s*(無|-|―|－)", m) else None)}
            out.append(prev)
    return out


def norm_issuer(name: str) -> str:
    """注記の印（※1、*、(注)2）と、社名の後ろの括弧書き（(信託口)など。(株)は残す）を外す。"""
    n = re.sub(r"※\d*|\*+\d*|[(（]注\d*[)）]\d*", "", nfkc(name)).strip()
    n = re.sub(r"[(（](?!株|有|同)[^)）]*[)）]\s*$", "", n).strip()
    return n


# 会社・団体の名前に出てくる語。どれも無い名前は個人とみなして公開しない（迷うものは個人の側に倒す）
ORG_WORDS = re.compile(r"会社|銀行|金庫|生命|保険|証券|信託|組合|財団|機構|公社|法人|協会|基金|共済|\(株\)|\(有\)|㈱|㈲|株式会|持株会|"
                       r"(?:共栄|協力|協和|互助|投資|育資|友愛|親和|従業員|社員|取引先|共和|協友|持株)会|ユニオン|ファンド|ホールディングス|"
                       r"株会|[德徳]会$|[A-Za-z]{2,}|^(?:北海道|東京都|(?:京都|大阪)府|.{2,3}県)$")


def is_person(name: str) -> bool:
    return not ORG_WORDS.search(nfkc(name))


def cmd_parse(a) -> None:
    import duckdb

    raw = raw_load()
    guard_docs(len(raw), PUBLIC / "data" / "holders_stats.json")
    con = duckdb.connect()
    data = PUBLIC / "data"
    comp = data / "companies_construction.parquet"
    # 名寄せ先: 有報を出した会社（EDINET の法人番号）→ 建設関連の会社 → 企業マスタ全体（1社だけ一致のとき）
    filer = {}
    for r in raw.values():
        m = r["meta"]
        if m.get("corp_no"):
            filer[houjin_key(m.get("filer"))] = m["corp_no"]
    # EDINET コードリスト（有報を出す全社。上場会社の法人番号）: 政策保有株の銘柄はほぼ上場会社
    listed = {}
    try:
        from edinet_link import CODELIST, read_codelist
        for r in read_codelist(http_get(CODELIST)):
            if len(r.get("corp_no") or "") == 13:
                k = houjin_key(r["name"])
                if r.get("listed") == "上場" or k not in listed:
                    listed[k] = r["corp_no"]
        log(f"EDINET コードリスト {len(listed):,} 社")
    except Exception as e:  # noqa: BLE001
        log(f"EDINET コードリストが取れない: {e}")
    keys = {}
    for corp, name in con.execute(f"SELECT corp_no, name FROM '{comp}'").fetchall():
        keys.setdefault(houjin_key(name), set()).add(corp)
    master = Path(a.master) if a.master else None
    full = {}
    if master and master.exists():
        log("企業マスタで名寄せ（株主・保有先は建設業以外が多い）")
        for corp, name in con.execute(f"SELECT corp_no, name FROM '{master}' WHERE valid_to IS NULL AND close_date IS NULL").fetchall():
            k = houjin_key(name)
            if k in full and full[k] != corp:
                full[k] = None
            else:
                full[k] = corp

    def match(name: str) -> tuple[str | None, str | None]:
        n = norm_issuer(name)
        cands = [n] if re.search(r"株式会社|有限会社|合同会社|\(株\)|㈱", n) else [n + "株式会社", "株式会社" + n, n]
        for c in cands:
            k = houjin_key(c)
            if k in filer:
                return filer[k], "A"
        for c in cands:
            k = houjin_key(c)
            if k in listed:
                return listed[k], "A"
        for c in cands:
            k = houjin_key(c)
            if len(keys.get(k, ())) == 1:
                return next(iter(keys[k])), "B"
        hits = {full.get(houjin_key(c)) for c in cands if full.get(houjin_key(c))}
        return (hits.pop(), "B") if len(hits) == 1 else (None, None)

    sh, ch, n_person = [], [], 0
    for r in raw.values():
        m = r["meta"]
        base = {"corp_no": m.get("corp_no"), "period": (m.get("period_end") or "")[:7], "doc_id": r["doc_id"]}
        for i, x in enumerate(major_from_html(r.get("major", ""))):
            custody = bool(CUSTODY.search(x["name"])) or bool(re.search(r"[A-Z]{3,}", x["name"]))
            if not custody and is_person(x["name"]):
                n_person += 1
                continue
            corp, conf = (None, None) if custody else match(x["name"])
            sh.append({**base, "rank": i + 1, **x, "holder_type": "custody" if custody else "company",
                       "holder_corp_no": corp, "confidence": conf})
        for x in holdings_from_html(r.get("holdings", "")):
            corp, conf = match(x["name"])
            ch.append({**base, **x, "issuer_corp_no": corp, "confidence": conf})
    S = {"corp_no": "VARCHAR", "period": "VARCHAR", "doc_id": "VARCHAR", "rank": "INTEGER", "name": "VARCHAR", "address": "VARCHAR",
         "shares": "DOUBLE", "ratio": "DOUBLE", "holder_type": "VARCHAR", "holder_corp_no": "VARCHAR", "confidence": "VARCHAR"}
    C = {"corp_no": "VARCHAR", "period": "VARCHAR", "doc_id": "VARCHAR", "kind": "VARCHAR", "name": "VARCHAR", "shares": "DOUBLE",
         "amount": "DOUBLE", "purpose": "VARCHAR", "mutual": "BOOLEAN", "issuer_corp_no": "VARCHAR", "confidence": "VARCHAR"}
    for tbl, cols, rows, dst in (("sh", S, sh, "shareholder_construction.parquet"), ("ch", C, ch, "crossholding_construction.parquet")):
        con.execute(f"CREATE OR REPLACE TABLE {tbl} ({', '.join(f'{c} {t}' for c, t in cols.items())})")
        if rows:
            con.executemany(f"INSERT INTO {tbl} VALUES ({','.join('?' * len(cols))})", [[x.get(c) for c in cols] for x in rows])
        con.execute(f"COPY (SELECT * EXCLUDE (doc_id) FROM {tbl} WHERE corp_no IS NOT NULL ORDER BY corp_no, period DESC) "
                    f"TO '{data / dst}' (FORMAT parquet, COMPRESSION zstd)")
    q = lambda s: con.execute(s).fetchall()  # noqa: E731
    stats = {"built_at": now_jst().isoformat(), "docs": len(raw),
             "docs_without_major": sum(1 for r in raw.values() if not major_from_html(r.get("major", ""))),
             "docs_without_holdings": sum(1 for r in raw.values() if not holdings_from_html(r.get("holdings", ""))),
             "shareholder_rows": len(sh), "shareholder_by_type": dict(q("SELECT holder_type, count(*) FROM sh GROUP BY 1")),
             "shareholder_matched": q("SELECT count(*) FROM sh WHERE holder_corp_no IS NOT NULL")[0][0],
             "crossholding_rows": len(ch), "crossholding_matched": q("SELECT count(*) FROM ch WHERE issuer_corp_no IS NOT NULL")[0][0],
             "crossholding_mutual": q("SELECT count(*) FROM ch WHERE mutual")[0][0]}
    (data / "holders_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    log(json.dumps(stats, ensure_ascii=False, indent=1))
    for row in q("SELECT name, count(*) n, any_value(holder_corp_no) FROM sh WHERE holder_type='company' GROUP BY 1 ORDER BY 2 DESC LIMIT 15"):
        log(f"  よく出る株主 {row}")
    for row in q("SELECT name, count(*) n, any_value(issuer_corp_no) FROM ch GROUP BY 1 ORDER BY 2 DESC LIMIT 15"):
        log(f"  よく持たれる銘柄 {row}")
    for row in q("SELECT name FROM ch WHERE issuer_corp_no IS NULL GROUP BY 1 ORDER BY count(*) DESC LIMIT 20"):
        log(f"  名寄せできない銘柄 {row[0]}")


def cmd_check(a) -> None:
    for r in raw_load().values():
        if a.q in (r["meta"].get("filer") or ""):
            print("=" * 60, r["doc_id"], r["meta"].get("filer"), r["meta"].get("period_end"))
            for x in major_from_html(r.get("major", "")):
                print("  大株主", x)
            for x in holdings_from_html(r.get("holdings", ""))[: a.n]:
                print("  保有", x)


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--minutes", type=float, default=60)
    f.add_argument("--years", type=int, default=1, help="会社ごとに新しい方から何期分")
    p = sub.add_parser("parse")
    p.add_argument("--master", default="")
    c = sub.add_parser("check")
    c.add_argument("q")
    c.add_argument("-n", type=int, default=30)
    a = ap.parse_args()
    {"fetch": cmd_fetch, "parse": cmd_parse, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
