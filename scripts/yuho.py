#!/usr/bin/env python3
"""有価証券報告書（EDINET）から、役員・関係会社・沿革・セグメントを年ごとに取り出す。

対象: EDINET コードリストで業種が「建設業」の提出者と、public/data/groups.json に載っている会社
     （ハウスメーカー・プラントなど業種が建設業以外の会社も含む）。上場・非上場は問わない（有報を出していれば取る）。

  python scripts/yuho.py scan [--minutes 60] [--years 10]
      EDINET API の書類一覧を1日ずつ見て、対象会社の有報（書類種別 120）を build/yuho_state.json に覚える。
      前回の続き（新しい日）を先に、残り時間で過去へさかのぼる（API で見られる約10年前まで）。
  python scripts/yuho.py fetch [--minutes 120] [--refetch]
      まだ読んでいない有報の XBRL を取り、必要な部分だけを build/yuho_raw.jsonl.gz に足す（取得そのままの記録）。
  python scripts/yuho.py parse
      yuho_raw.jsonl.gz から表を作る（読み方を直したら parse だけやり直せる）:
        build/yuho_doc.parquet          1行=1書類（会社・決算期・提出日・書類ID）
        build/yuho_officer.parquet      1行=1書類×役員（役職・氏名・生年月・任期・所有株式数・社外・略歴）
        build/yuho_officer_change.parquet  前の期の有報との差（新任・退任・役職の変更）
        build/yuho_affiliate.parquet    1行=1書類×関係会社（区分・名称・住所・資本金・事業・議決権割合・関係）
        build/yuho_affiliate_change.parquet 前の期との差（関係会社に加わった・外れた）
        build/yuho_history.parquet      沿革（年月・出来事）。書類ごと
        build/yuho_segment.parquet      セグメント（名称・売上高・利益・資産・従業員数）。書類ごと
        public/data/officer_construction.parquet ほか画面用

出典: EDINET（金融庁）。API キーは環境変数 EDINET_API_KEY。
個人情報: 役員の生年月日は年と月だけ持つ（日は捨てる）。有報で公表されている役員の情報だけを扱う。
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import html as htmllib
import io
import json
import os
import re
import sys
import time
import unicodedata
import urllib.parse
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, ROOT, http_get, log, now_jst, write_source_log  # noqa: E402

API = "https://api.edinet-fsa.go.jp/api/v2"
STATE = BUILD / "yuho_state.json"
RAW = BUILD / "yuho_raw.jsonl.gz"
SLOG = "yuho_source_log.jsonl"
DOC_TYPES = {"120"}          # 有価証券報告書（訂正 130 は今は使わない）
EXTRACT_VERSION = 1          # fetch で取り出す中身を変えたら上げる（全部取り直し）

# 取り出す文章ブロック（XBRL の要素名 → 短い名前）
TEXT_BLOCKS = {
    "CompanyHistoryTextBlock": "history",
    "OverviewOfAffiliatedEntitiesTextBlock": "affiliates",
    "InformationAboutOfficersTextBlock": "officers",
    "DescriptionOfBusinessTextBlock": "business",
    "InformationAboutEmployeesTextBlock": "employees",
}
DEI = ("EDINETCodeDEI", "FilerNameInJapaneseDEI", "SecurityCodeDEI", "CurrentFiscalYearEndDateDEI",
       "CurrentPeriodEndDateDEI", "TypeOfCurrentPeriodDEI", "AccountingStandardsDEI", "WhetherConsolidatedFinancialStatementsArePreparedDEI")


def api_key() -> str:
    k = os.environ.get("EDINET_API_KEY", "").strip()
    if not k:
        raise SystemExit("EDINET_API_KEY が設定されていません（リポジトリの Settings → Secrets → Actions）")
    return k


def api(path: str, **q) -> bytes:
    q["Subscription-Key"] = api_key()
    return http_get(f"{API}/{path}?{urllib.parse.urlencode(q)}", timeout=180)


def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text())
    return {"docs": {}}


def save_state(st: dict):
    BUILD.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=0, default=str))
    tmp.replace(STATE)


# ---------- 対象の会社 ----------
def targets() -> dict[str, dict]:
    """EDINET コード → {corp_no, name, listed}。業種=建設業 と groups.json の会社。"""
    from edinet_link import CODELIST, read_codelist

    rows = read_codelist(http_get(CODELIST))
    group_corps = set()
    gp = PUBLIC / "data" / "groups.json"
    if gp.exists():
        for g in json.loads(gp.read_text()).get("groups", []):
            group_corps |= {m["corp_no"] for m in g.get("members", [])}
    out = {}
    for r in rows:
        if r["industry"] == "建設業" or (r["corp_no"] and r["corp_no"] in group_corps):
            out[r["edinet"]] = {"corp_no": r["corp_no"] or None, "name": r["name"], "listed": r["listed"],
                                "industry": r["industry"]}
    log(f"対象の提出者 {len(out):,}（建設業 {sum(v['industry'] == '建設業' for v in out.values()):,}）")
    return out


# ---------- scan: 書類一覧 ----------
def scan_day(day: dt.date, tg: dict, docs: dict) -> int:
    j = json.loads(api("documents.json", date=day.isoformat(), type=2))
    st = (j.get("metadata") or {}).get("status")
    if str(st) != "200":
        raise RuntimeError(f"{day}: {(j.get('metadata') or {}).get('message')}")
    n = 0
    for d in j.get("results") or []:
        e = d.get("edinetCode")
        if e not in tg or d.get("docTypeCode") not in DOC_TYPES:
            continue
        if d.get("withdrawalStatus") not in (None, "0") or d.get("xbrlFlag") != "1":
            continue
        cur = docs.get(d["docID"], {})
        docs[d["docID"]] = {
            **cur,
            "edinet": e, "corp_no": tg[e]["corp_no"], "sec_code": (d.get("secCode") or "")[:4] or None,
            "filer": d.get("filerName"), "type": d.get("docTypeCode"), "desc": d.get("docDescription"),
            "period_start": d.get("periodStart"), "period_end": d.get("periodEnd"),
            "submitted": d.get("submitDateTime"),
        }
        n += 1
    return n


def cmd_scan(a):
    started = now_jst()
    deadline = time.time() + a.minutes * 60
    st = load_state()
    docs = st.setdefault("docs", {})
    tg = targets()
    today = dt.date.today()
    oldest = today - dt.timedelta(days=int(365.25 * a.years))
    # 新しい側: 前回の続き〜昨日
    until = dt.date.fromisoformat(st["scanned_until"]) if st.get("scanned_until") else None
    back = dt.date.fromisoformat(st["scanned_back_to"]) if st.get("scanned_back_to") else None
    if until is None:
        until = back = today
    found, days, errors = 0, 0, 0
    day = until + dt.timedelta(days=1)
    while day < today and time.time() < deadline:
        try:
            found += scan_day(day, tg, docs)
        except Exception as e:  # noqa: BLE001
            log(f"[scan] {day} 失敗: {e}")
            errors += 1
            break
        st["scanned_until"] = day.isoformat()
        days += 1
        day += dt.timedelta(days=1)
        time.sleep(0.3)
    if "scanned_until" not in st:
        st["scanned_until"] = (today - dt.timedelta(days=1)).isoformat()
    # 古い側: さかのぼる
    day = back - dt.timedelta(days=1)
    while day >= oldest and time.time() < deadline and not st.get("back_done"):
        try:
            found += scan_day(day, tg, docs)
        except Exception as e:  # noqa: BLE001
            log(f"[scan] {day} 失敗（ここが API で見られる一番古い日の可能性）: {e}")
            errors += 1
            if errors >= 5:
                st["back_done"] = True
                st["back_stop_reason"] = str(e)[:200]
            day -= dt.timedelta(days=1)
            continue
        st["scanned_back_to"] = day.isoformat()
        days += 1
        if days % 60 == 0:
            log(f"[scan] {day} までさかのぼった（有報 {len(docs):,} 件）")
            save_state(st)
        day -= dt.timedelta(days=1)
        time.sleep(0.3)
    if day < oldest:
        st["back_done"] = True
    st.setdefault("scanned_back_to", back.isoformat())
    save_state(st)
    log(f"[scan] {days} 日分を確認、対象の有報 {found} 件（累計 {len(docs):,} 件）"
        f" 範囲 {st.get('scanned_back_to')}〜{st.get('scanned_until')}")
    write_source_log({"run_id": started.isoformat(), "source": "edinet_documents", "url": f"{API}/documents.json",
                      "started_at": started, "finished_at": now_jst(), "rows_in": found,
                      "status": "ok" if not errors or days else "error",
                      "message": f"days={days} range={st.get('scanned_back_to')}..{st.get('scanned_until')}"}, SLOG)


# ---------- fetch: XBRL から必要な部分だけ ----------
STYLE_ATTR = re.compile(r'\s(?:style|class|width|height|valign|align|id|lang|xml:lang|cellpadding|cellspacing|border)="[^"]*"')


def slim_html(s: str) -> str:
    return re.sub(r"\s+", " ", STYLE_ATTR.sub("", s or "")).strip()


def extract(zbytes: bytes) -> dict:
    """XBRL の zip から、文章ブロック・役員の個別要素・セグメントの数値・DEI を取り出す。"""
    from lxml import etree

    z = zipfile.ZipFile(io.BytesIO(zbytes))
    names = z.namelist()
    inst = [n for n in names if "PublicDoc/" in n and n.endswith(".xbrl")]
    if not inst:
        raise ValueError("PublicDoc に .xbrl が無い")
    root = etree.fromstring(z.read(inst[0]), parser=etree.XMLParser(huge_tree=True, recover=True))
    XBRLI = "http://www.xbrl.org/2003/instance"
    XBRLDI = "http://xbrl.org/2006/xbrldi"
    ctx = {}
    for c in root.iter(f"{{{XBRLI}}}context"):
        dims = {}
        for m in c.iter(f"{{{XBRLDI}}}explicitMember"):
            dims[m.get("dimension").split(":")[-1]] = (m.text or "").strip()
        inst_el = c.find(f".//{{{XBRLI}}}instant")
        end_el = c.find(f".//{{{XBRLI}}}endDate")
        ctx[c.get("id")] = {"dims": dims, "date": (inst_el if inst_el is not None else end_el).text
                            if (inst_el is not None or end_el is not None) else None}
    out = {"dei": {}, "text": {}, "officer_facts": [], "segment_facts": [], "member_labels": {}}
    for el in root:
        if not isinstance(el.tag, str) or el.tag.startswith(f"{{{XBRLI}}}") or "}" not in el.tag:
            continue
        ns, local = el.tag[1:].split("}")
        cref = el.get("contextRef")
        if not cref:
            continue
        val = el.text or ""
        if local in DEI:
            out["dei"][local] = val.strip()
        elif local in TEXT_BLOCKS:
            if cref.startswith("FilingDate") or cref.startswith("CurrentYear"):
                out["text"][TEXT_BLOCKS[local]] = slim_html(val)
        elif "InformationAboutDirectorsAndCorporateAuditors" in local or "DirectorsAndOtherOfficers" in local:
            out["officer_facts"].append({"el": local, "ctx": cref, "dims": ctx.get(cref, {}).get("dims", {}),
                                         "v": slim_html(val) if local.endswith("TextBlock") else val.strip()})
        else:
            c = ctx.get(cref) or {}
            dims = c.get("dims") or {}
            if (any("Segment" in k for k in dims) and cref.startswith(("CurrentYear", "Prior1Year"))
                    and el.get("unitRef") and len(dims) == 1):
                out["segment_facts"].append({"el": local, "ns": ns.rsplit("/", 3)[-3] if ns.count("/") >= 3 else ns,
                                             "ctx": cref, "dims": dims, "v": val.strip(), "unit": el.get("unitRef")})
    # 会社独自のメンバー（セグメント・役員）の日本語ラベル
    wanted = {m.split(":")[-1] for f in out["segment_facts"] + out["officer_facts"] for m in f["dims"].values()}
    for n in names:
        if "PublicDoc/" in n and n.endswith("_lab.xml"):
            lab = etree.fromstring(z.read(n), parser=etree.XMLParser(huge_tree=True, recover=True))
            XL = "http://www.w3.org/1999/xlink"
            loc = {}
            for e in lab.iter("{http://www.xbrl.org/2003/linkbase}loc"):
                loc[e.get(f"{{{XL}}}label")] = e.get(f"{{{XL}}}href", "").split("#")[-1]
            arcs = {}
            for e in lab.iter("{http://www.xbrl.org/2003/linkbase}labelArc"):
                arcs[e.get(f"{{{XL}}}to")] = loc.get(e.get(f"{{{XL}}}from"))
            for e in lab.iter("{http://www.xbrl.org/2003/linkbase}label"):
                role = e.get(f"{{{XL}}}role", "")
                if not role.endswith("/label"):
                    continue
                href = arcs.get(e.get(f"{{{XL}}}label")) or ""
                key = href.split("_", 2)[-1] if "_" in href else href
                for w in wanted:
                    if href.endswith(w) and (e.text or "").strip():
                        out["member_labels"][w] = e.text.strip()
    return out


def raw_load() -> dict[str, dict]:
    out = {}
    if RAW.exists():
        with gzip.open(RAW, "rt", encoding="utf-8") as f:
            for line in f:
                if line.strip():
                    r = json.loads(line)
                    out[r["doc_id"]] = r
    return out


def raw_save(raw: dict[str, dict]):
    tmp = RAW.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        for k in sorted(raw):
            f.write(json.dumps(raw[k], ensure_ascii=False) + "\n")
    tmp.replace(RAW)


def cmd_fetch(a):
    started = now_jst()
    deadline = time.time() + a.minutes * 60
    st = load_state()
    raw = raw_load()
    docs = st.get("docs", {})
    todo = [k for k, d in docs.items()
            if a.refetch or k not in raw or raw[k].get("v") != EXTRACT_VERSION]
    todo.sort(key=lambda k: docs[k].get("submitted") or "", reverse=True)   # 新しい書類から
    if a.limit:
        todo = todo[: a.limit]
    log(f"[fetch] 未読の有報 {len(todo):,} 件（取得済み {len(raw):,}）")
    ok = ng = 0
    for i, k in enumerate(todo):
        if time.time() > deadline:
            log("[fetch] 時間切れ。続きは次回")
            break
        d = docs[k]
        try:
            x = extract(api(f"documents/{k}", type=1))
        except Exception as e:  # noqa: BLE001
            ng += 1
            d["error"] = str(e)[:200]
            log(f"[fetch] {k} {d.get('filer')} 失敗: {e}")
            time.sleep(2)
            continue
        raw[k] = {"doc_id": k, "v": EXTRACT_VERSION, "fetched_at": now_jst().isoformat(), "meta": d, **x}
        d.pop("error", None)
        ok += 1
        if ok % 25 == 0:
            log(f"[fetch] {ok} 件（{d.get('filer')} {d.get('period_end')}）")
            raw_save(raw)
            save_state(st)
        time.sleep(1.0)
    raw_save(raw)
    save_state(st)
    log(f"[fetch] 取得 {ok} 件、失敗 {ng} 件、蓄積 {len(raw):,} 件")
    write_source_log({"run_id": started.isoformat(), "source": "edinet_yuho_xbrl", "url": f"{API}/documents",
                      "started_at": started, "finished_at": now_jst(), "rows_in": ok,
                      "status": "ok" if ok or not ng else "error", "message": f"ng={ng} left={len(todo) - ok - ng}"},
                     SLOG)


# ---------- parse: 表にする ----------
def nfkc(s) -> str:
    return unicodedata.normalize("NFKC", s or "").strip()


def text_of(el) -> str:
    t = " ".join(x.strip() for x in el.itertext() if x and x.strip())
    return re.sub(r"\s+", " ", nfkc(t)).strip()


def grid(table) -> list[list[str]]:
    """<table> を rowspan / colspan を広げた2次元の文字の表にする。"""
    rows, carry = [], {}   # carry: 列 → (残り行数, 文字)
    for tr in table.xpath("./tr | ./thead/tr | ./tbody/tr | ./tfoot/tr"):   # 入れ子の表の行は含めない
        row, col = [], 0
        cells = [c for c in tr if isinstance(c.tag, str) and c.tag in ("td", "th")]
        ci = 0
        while ci < len(cells) or col in carry:
            if col in carry:
                n, t = carry[col]
                row.append(t)
                if n <= 1:
                    del carry[col]
                else:
                    carry[col] = (n - 1, t)
                col += 1
                continue
            c = cells[ci]
            ci += 1
            t = text_of(c)
            cs = int(re.sub(r"\D", "", c.get("colspan") or "1") or 1)
            rs = int(re.sub(r"\D", "", c.get("rowspan") or "1") or 1)
            for _ in range(min(cs, 20)):
                row.append(t)
                if rs > 1:
                    carry[col] = (rs - 1, t)
                col += 1
        if any(row):
            rows.append(row)
    return rows


def html_root(s: str):
    import lxml.html

    if not s:
        return None
    try:
        return lxml.html.fromstring(f"<div>{s}</div>")
    except Exception:  # noqa: BLE001
        return None


ERA = {"明治": 1867, "大正": 1911, "昭和": 1925, "平成": 1988, "令和": 2018}
YM_RE = re.compile(r"(明治|大正|昭和|平成|令和)?\s*(元|\d{1,4})\s*年\s*(\d{1,2})?\s*月?")


def to_ym(s: str) -> str | None:
    s = nfkc(s)
    m = YM_RE.search(s)
    if not m:
        return None
    y = 1 if m.group(2) == "元" else int(m.group(2))
    if m.group(1):
        y += ERA[m.group(1)]
    elif y < 100:
        return None
    if not 1850 <= y <= 2100:
        return None
    mo = int(m.group(3)) if m.group(3) else None
    return f"{y:04d}-{mo:02d}" if mo and 1 <= mo <= 12 else f"{y:04d}"


NAME_PAREN = re.compile(r"[(（][^)）]*[)）]")


def squash(s: str) -> str:
    return re.sub(r"\s+", "", nfkc(s))


def one_line(s: str) -> str:
    return re.sub(r"\s+", " ", nfkc(s)).strip()


def norm_person(s: str) -> str:
    s = NAME_PAREN.sub("", nfkc(s))
    return re.sub(r"[\s・]+", "", s)


def officers_from_facts(r: dict) -> list[dict]:
    by = {}
    for f in r.get("officer_facts", []):
        el = f["el"]
        if not f["dims"]:
            continue
        proposal = "Proposal" in el
        p = by.setdefault((proposal, f["ctx"]), {"basis": "総会後（議案）" if proposal else "提出日現在"})
        if el.startswith("OfficialTitle") or el.startswith("Title"):  
            p["title"] = f["v"]
        elif el.startswith("Name"):
            p["name"] = f["v"]
        elif el.startswith("DateOfBirth"):
            p["birth"] = f["v"]
        elif el.startswith("CareerSummary"):
            p["career"] = text_of(html_root(f["v"])) if html_root(f["v"]) is not None else f["v"]
        elif el.startswith("TermOfOffice"):
            p["term"] = f["v"]
        elif el.startswith("NumberOfSharesHeld"):
            p["shares"] = f["v"]
    people = [p for p in by.values() if p.get("name")]
    # 株主総会の前に提出した有報は、総会で選ぶ予定の役員（議案）も載せる。全員が載っていれば変遷はそちら
    # （総会後の顔ぶれ）で見る。新任・異動の人だけを載せる会社もあるので、そのときは提出日現在を使う
    prop = [p for p in people if p["basis"] != "提出日現在"]
    cur = [p for p in people if p["basis"] == "提出日現在"]
    use_prop = bool(prop) and len(prop) >= 0.7 * len(cur)
    for p in people:
        p["effective"] = (p in prop) if use_prop else (p in cur)
    return people


HEAD = {"title": ("役名", "役職", "職名", "地位"), "name": ("氏名",), "birth": ("生年月日",), "career": ("略歴",),
        "term": ("任期",), "shares": ("所有株式",)}


def officers_from_html(s: str) -> list[dict]:
    root = html_root(s)
    if root is None:
        return []
    out = []
    for table in root.iter("table"):
        g = grid(table)
        hi = next((i for i, row in enumerate(g[:5]) if any("氏名" in squash(c) for c in row)), None)
        if hi is None:
            continue
        cols = {}
        for ci, h in enumerate(g[hi]):
            h2 = h.replace(" ", "")
            for k, keys in HEAD.items():
                if any(x in h2 for x in keys):
                    cols.setdefault(k, []).append(ci)
        # 役職と生年月日の列がある表だけ（補欠監査役の候補・執行役員の一覧は除く）
        if "name" not in cols or "title" not in cols or "birth" not in cols:
            continue
        cur = None
        for row in g[hi + 1:]:
            get = lambda k: " ".join(dict.fromkeys(row[c] for c in cols.get(k, []) if c < len(row) and row[c]  # noqa: E731
                                                   and not re.fullmatch(r"[\s\-―‐－—]+", row[c]))).strip()
            name, birth = get("name"), get("birth")
            key = (get("title"), name)
            if cur and cur["_key"] == key:
                if get("career"):
                    cur["career"] = (cur.get("career", "") + " " + get("career")).strip()
                continue
            # 新しい役員の行は、生年月日が読めて、氏名が短いこと（列がずれた行や注記を役員にしない）
            if (not name or not birth_ym(birth) or len(squash(NAME_PAREN.sub("", name))) > 12
                    or any(w in name for w in ("当社", "同社", "入社", "取締役", "(注)", "注)"))):
                if cur and get("career"):
                    cur["career"] = (cur.get("career", "") + " " + get("career")).strip()
                continue
            cur = {"_key": key, "title": key[0], "name": name, "birth": birth, "career": get("career"),
                   "term": get("term"), "shares": get("shares")}
            out.append(cur)
    for o in out:
        o.pop("_key", None)
    return out


def outside_names(s: str) -> set[str]:
    """役員の状況の注記から「社外取締役」「社外監査役」と書かれた人（正規化した氏名を含む文）を拾う材料。"""
    root = html_root(s)
    if root is None:
        return set()
    lines = []
    for el in root.iter("p", "li", "td", "span"):
        t = text_of(el)
        if "社外" in t and len(t) < 600:
            lines.append(re.sub(r"[\s・]+", "", t))
    return set(lines)


def birth_ym(s: str) -> str | None:
    s = nfkc(s)
    m = re.search(r"(\d{4})\s*[年/\-.]\s*(\d{1,2})", s)
    if m:
        return f"{int(m.group(1)):04d}-{int(m.group(2)):02d}"
    return to_ym(s)


def shares_num(s: str):
    s = nfkc(s or "").replace(",", "")
    m = re.search(r"\d+(?:\.\d+)?", s)
    if not m:
        return None
    v = float(m.group())
    if "千株" in s:
        v *= 1000
    return v


AFF_CAT = re.compile(r"^\s*(?:[(（]?\s*\d+\s*[)）.．]|[①-⑳]|[\(（]?[a-zA-Zａ-ｚ][)）])?\s*[(（\[【〔<＜]?\s*"
                     r"((?:連結|非連結)子会社|持分法適用(?:の)?(?:非連結子会社|関連会社|会社)|関連会社|親会社|その他の関係会社)"
                     r"\s*[)）\]】〕>＞]?")
AFF_HEAD = {"name": ("名称", "会社名"), "address": ("住所", "所在地"), "capital": ("資本金", "出資金"),
            "business": ("主要な事業", "事業の内容", "事業内容"), "ratio": ("議決権",), "relation": ("関係内容",)}
NOTE_MARK = re.compile(r"(?:[※*＊]\s*\d*(?:\s*[,、]\s*\d+)*|\(注\)\s*\d*(?:\s*[,、]\s*\d+)*|\(注\s*\d+(?:\s*[,、]\s*\d+)*\)|注\s*\d+(?:\s*[,、]\s*\d+)*)")


def company_key(name: str) -> str:
    """期ごとの比較用。空白・注記の印を除き、法人格の書き方をそろえる。"""
    t = NOTE_MARK.sub("", nfkc(name))
    for a, b in (("株式会社", "(株)"), ("有限会社", "(有)"), ("合同会社", "(同)")):
        t = t.replace(a, b)
    return re.sub(r"[\s・,.、。]+", "", t).lower()


def affiliates_from_html(s: str) -> list[dict]:
    root = html_root(s)
    if root is None:
        return []
    out, cat = [], None
    for el in root.iter("p", "table", "h1", "h2", "h3", "h4", "h5", "span", "div"):
        if el.tag != "table":
            if el.find(".//table") is not None:
                continue
            t = text_of(el)
            m = AFF_CAT.search(t) if len(t) < 40 else None
            if m:
                cat = m.group(1)
            continue
        g = grid(el)
        cols, started = {}, False
        for row in g:
            joined = "".join(dict.fromkeys(row))
            m = AFF_CAT.search(joined) if len(joined) < 40 else None
            if m:
                cat = m.group(1)
                continue
            if not started:
                if any("名称" in c or "会社名" in c for c in row) and any("議決権" in c or "住所" in c for c in row):
                    for ci, h in enumerate(row):
                        h2 = h.replace(" ", "")
                        for k, keys in AFF_HEAD.items():
                            if any(x in h2 for x in keys):
                                cols.setdefault(k, []).append(ci)
                    started = "name" in cols
                continue
            get = lambda k: " ".join(dict.fromkeys(row[c] for c in cols.get(k, []) if c < len(row) and row[c])).strip()  # noqa: E731
            name = get("name")
            # 「(連結子会社)」が社名の欄に入っている（単独の行、または社名の前）
            m = AFF_CAT.match(name)
            if m and re.match(r"^\s*[(（\[【〔<＜]", name):
                cat = m.group(1)
                name = name[m.end():].strip()
                if not name:
                    continue
            if (not name or any(h in name for h in ("名称", "会社名")) or re.match(r"^(その他|他).*\d+\s*社$", name)
                    or name in ("計", "合計") or re.fullmatch(r"[\d\s.()（）]+", name)):
                continue
            if re.fullmatch(r"[(（〔【<＜].*[)）〕】>＞]", name) and not get("ratio") and not get("address"):
                continue   # 「(国内関係会社)」のような小見出し
            if any(h in name for h in ("議決権", "住所")):
                continue
            clean = NOTE_MARK.sub("", name).strip(" 　,、")
            ratio = get("ratio")
            outer = re.sub(r"[(（][^)）]*[)）]", " ", ratio.replace(",", ""))
            rm = re.findall(r"\d+(?:\.\d+)?", outer) or re.findall(r"\d+(?:\.\d+)?", ratio.replace(",", ""))
            if out and out[-1]["name_raw"] == name and out[-1]["category"] == cat:   # 関係内容が複数行
                rel = get("relation")
                if rel and rel not in out[-1]["relation"]:
                    out[-1]["relation"] = (out[-1]["relation"] + " " + rel).strip()
                continue
            out.append({"category": cat, "name": clean, "name_raw": name, "address": get("address"),
                        "capital": get("capital"), "business": get("business"), "ratio_text": ratio,
                        "ratio": float(rm[0]) if rm else None, "relation": get("relation")})
    return out


def history_from_html(s: str) -> list[dict]:
    root = html_root(s)
    if root is None:
        return []
    out = []
    for table in root.iter("table"):
        last = None
        for row in grid(table):
            cells = [c for c in dict.fromkeys(row) if c]   # 同じ文字の連続（colspan）をまとめる
            if not cells:
                continue
            if any(h in "".join(cells[:2]) for h in ("年月", "沿革")) and len(" ".join(cells)) < 20:
                continue
            ym = to_ym(cells[0]) if len(cells[0]) <= 16 else None
            if ym and len(cells) >= 3 and re.fullmatch(r"\d{1,2}\s*月?", cells[1] or ""):
                mo = int(re.sub(r"\D", "", cells[1]))
                ym = f"{ym[:4]}-{mo:02d}" if 1 <= mo <= 12 else ym
            if ym:
                last = ym
                event = cells[-1] if len(cells) > 1 else ""
            else:
                event = cells[-1]
            if event and last and not to_ym(event[:12]) == event:
                out.append({"ym": last, "event": event})
    if not out:   # 表でなく段落で書かれている
        for el in root.iter("p"):
            t = text_of(el)
            m = re.match(r"^((?:明治|大正|昭和|平成|令和)?\s*(?:元|\d{1,4})\s*年\s*\d{1,2}\s*月)\s*(.+)$", t)
            if m and to_ym(m.group(1)):
                out.append({"ym": to_ym(m.group(1)), "event": m.group(2)})
    return out


SEG_STD = {"OperatingSegmentsNotIncludedInReportableSegmentsAndOtherRevenueGeneratingBusinessActivitiesMember": "その他",
           "OtherReportableSegmentsMember": "その他", "OtherOperatingSegmentsAxisMember": "その他",
           "OtherOperatingSegmentsMember": "その他"}
SEG_SKIP = ("ReportableSegmentsMember", "TotalMember", "TotalOfReportableSegmentsAndOthersMember", "ReconcilingItemsMember", "ConsolidatedMember",
            "CorporateSharedMember", "EliminationsMember", "UnallocatedAmountsAndEliminationMember")
SEG_METRIC = [
    ("revenue", re.compile(r"^(?:RevenuesFromExternalCustomers|NetSales|Revenue|OperatingRevenue\d*|NetSalesOfCompletedConstructionContracts)$")),
    ("profit", re.compile(r"^(?:SegmentProfitLoss|OperatingIncome|OperatingProfitLoss|ProfitLossFromOperatingActivities|SegmentIncome)")),
    ("assets", re.compile(r"^(?:SegmentAssets|Assets)$")),
    ("employees", re.compile(r"^NumberOfEmployees$")),
]


def segments(r: dict) -> list[dict]:
    labels = r.get("member_labels", {})
    by = {}
    for f in r.get("segment_facts", []):
        if not f["ctx"].startswith("CurrentYear"):
            continue
        axis, member = next(iter(f["dims"].items()))
        if "OperatingSegments" not in axis and "Segments" not in axis:
            continue
        mloc = member.split(":")[-1]
        if mloc in SEG_SKIP:
            continue
        p = by.setdefault(mloc, {"member": mloc, "segment": labels.get(mloc) or SEG_STD.get(mloc) or mloc})
        for key, rx in SEG_METRIC:
            if key not in p and rx.search(f["el"]):
                try:
                    p[key] = float(f["v"])
                except ValueError:
                    pass
    return list(by.values())


def period_end(r: dict) -> str | None:
    m = r.get("meta", {})
    return m.get("period_end") or r.get("dei", {}).get("CurrentFiscalYearEndDateDEI")


def cmd_parse(a):
    import duckdb

    started = now_jst()
    raw = raw_load()
    st = load_state()
    # 同じ会社・同じ決算期に有報が2通（出し直し）あれば新しいほう
    latest = {}
    for k, r in raw.items():
        m = r.get("meta", {})
        key = (m.get("edinet"), period_end(r))
        if key not in latest or (m.get("submitted") or "") > (raw[latest[key]]["meta"].get("submitted") or ""):
            latest[key] = k
    docs_rows, off, aff, his, seg = [], [], [], [], []
    for k in latest.values():
        r = raw[k]
        m = r["meta"]
        pe = period_end(r)
        base = {"corp_no": m.get("corp_no"), "edinet": m.get("edinet"), "doc_id": k, "period_end": pe}
        docs_rows.append({**base, "filer": m.get("filer"), "sec_code": m.get("sec_code"),
                          "submitted": m.get("submitted"), "description": m.get("desc")})
        txt = r.get("text", {})
        people = officers_from_facts(r)
        how = "xbrl"
        if not people:
            people, how = officers_from_html(txt.get("officers", "")), "html"
        notes = outside_names(txt.get("officers", ""))
        for i, p in enumerate(people):
            nk = norm_person(p.get("name"))
            title = one_line(p.get("title"))
            outside = "社外" in title or any(nk and nk in line and ("社外取締役" in line or "社外監査役" in line)
                                              for line in notes)
            off.append({**base, "seq": i + 1, "title": title, "name": squash(NAME_PAREN.sub("", p.get("name") or "")) or squash(p.get("name")),
                        "name_key": nk, "basis": p.get("basis", "表から"), "effective": p.get("effective", True),
                        "birth_ym": birth_ym(p.get("birth") or ""), "term": nfkc(p.get("term")),
                        "shares": shares_num(p.get("shares")), "outside": bool(outside),
                        "career": nfkc(p.get("career"))[:4000], "parsed_by": how})
        for i, x in enumerate(affiliates_from_html(txt.get("affiliates", ""))):
            aff.append({**base, "seq": i + 1, **x, "name_key": company_key(x["name"])})
        for i, x in enumerate(history_from_html(txt.get("history", ""))):
            his.append({**base, "seq": i + 1, **x})
        for x in segments(r):
            seg.append({**base, **{k2: x.get(k2) for k2 in ("member", "segment", "revenue", "profit", "assets",
                                                              "employees")}})
    con = duckdb.connect()
    BUILD.mkdir(parents=True, exist_ok=True)

    def save(name: str, rows: list[dict], ddl: str):
        con.execute(f"CREATE OR REPLACE TABLE {name} ({ddl})")
        cols = [c.strip().split()[0] for c in ddl.split(",")]
        if rows:
            con.executemany(f"INSERT INTO {name} VALUES ({','.join('?' * len(cols))})",
                            [[r.get(c) for c in cols] for r in rows])
        con.execute(f"COPY {name} TO '{BUILD / ('yuho_' + name + '.parquet')}' (FORMAT parquet, COMPRESSION zstd)")
        log(f"[parse] {name}: {len(rows):,} 行")

    B = "corp_no VARCHAR, edinet VARCHAR, doc_id VARCHAR, period_end DATE"
    save("doc", docs_rows, f"{B}, filer VARCHAR, sec_code VARCHAR, submitted VARCHAR, description VARCHAR")
    save("officer", off, f"{B}, seq INTEGER, title VARCHAR, name VARCHAR, name_key VARCHAR, birth_ym VARCHAR, "
                         "basis VARCHAR, effective BOOLEAN, term VARCHAR, shares DOUBLE, outside BOOLEAN, career VARCHAR, parsed_by VARCHAR")
    save("affiliate", aff, f"{B}, seq INTEGER, category VARCHAR, name VARCHAR, name_raw VARCHAR, address VARCHAR, "
                           "capital VARCHAR, business VARCHAR, ratio_text VARCHAR, ratio DOUBLE, relation VARCHAR, "
                           "name_key VARCHAR")
    save("history", his, f"{B}, seq INTEGER, ym VARCHAR, event VARCHAR")
    save("segment", seg, f"{B}, member VARCHAR, segment VARCHAR, revenue DOUBLE, profit DOUBLE, assets DOUBLE, "
                         "employees DOUBLE")

    # 前の期との差（同じ会社の有報を決算期の順に並べ、1つ前と比べる）
    con.execute("""
        CREATE OR REPLACE TABLE seqdoc AS
        SELECT edinet, corp_no, doc_id, period_end,
               lag(doc_id) OVER (PARTITION BY edinet ORDER BY period_end) AS prev_doc,
               lag(period_end) OVER (PARTITION BY edinet ORDER BY period_end) AS prev_end
        FROM doc
    """)
    con.execute(f"""
        COPY (
          WITH cur AS (SELECT s.*, o.name_key, o.name, o.title FROM seqdoc s JOIN officer o USING (doc_id)
                       WHERE s.prev_doc IS NOT NULL AND o.effective),
               prv AS (SELECT s.edinet, s.corp_no, s.doc_id, s.period_end, s.prev_end, o.name_key, o.name, o.title
                       FROM seqdoc s JOIN officer o ON o.doc_id = s.prev_doc AND o.effective)
          SELECT corp_no, edinet, period_end, prev_end, '新任' AS change, name, NULL AS title_before, title AS title_after
          FROM cur WHERE name_key NOT IN (SELECT name_key FROM prv WHERE prv.doc_id = cur.doc_id)
          UNION ALL
          SELECT corp_no, edinet, period_end, prev_end, '退任', name, title, NULL
          FROM prv WHERE name_key NOT IN (SELECT name_key FROM cur WHERE cur.doc_id = prv.doc_id)
          UNION ALL
          SELECT c.corp_no, c.edinet, c.period_end, c.prev_end, '役職変更', c.name, p.title, c.title
          FROM cur c JOIN prv p ON p.doc_id = c.doc_id AND p.name_key = c.name_key
          WHERE regexp_replace(p.title, '[\\s\\-―‐－—]', '', 'g') <> regexp_replace(c.title, '[\\s\\-―‐－—]', '', 'g')
          ORDER BY corp_no, period_end, change, name
        ) TO '{BUILD / "yuho_officer_change.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.execute(f"""
        COPY (
          WITH cur AS (SELECT s.*, a.name_key, a.name, a.category, a.ratio FROM seqdoc s JOIN affiliate a USING (doc_id)
                       WHERE s.prev_doc IS NOT NULL),
               prv AS (SELECT s.edinet, s.corp_no, s.doc_id, s.period_end, s.prev_end, a.name_key, a.name, a.category, a.ratio
                       FROM seqdoc s JOIN affiliate a ON a.doc_id = s.prev_doc)
          SELECT corp_no, edinet, period_end, prev_end, '加わった' AS change, name, category, ratio
          FROM cur WHERE name_key NOT IN (SELECT name_key FROM prv WHERE prv.doc_id = cur.doc_id)
          UNION ALL
          SELECT corp_no, edinet, period_end, prev_end, '外れた', name, category, ratio
          FROM prv WHERE name_key NOT IN (SELECT name_key FROM cur WHERE cur.doc_id = prv.doc_id)
          ORDER BY corp_no, period_end, change, name
        ) TO '{BUILD / "yuho_affiliate_change.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    # 画面用（法人番号のある会社だけ）
    pub = PUBLIC / "data"
    pub.mkdir(parents=True, exist_ok=True)
    con.execute("CREATE OR REPLACE TABLE last_doc AS SELECT * FROM doc QUALIFY row_number() OVER "
                "(PARTITION BY edinet ORDER BY period_end DESC) = 1")
    con.execute(f"""
        COPY (SELECT o.corp_no, strftime(o.period_end, '%Y-%m') AS period, o.title, o.name, o.birth_ym,
                     o.term, o.shares, o.outside, o.career
              FROM officer o JOIN last_doc USING (doc_id) WHERE o.corp_no IS NOT NULL AND o.effective
              ORDER BY o.corp_no, o.seq)
        TO '{pub / "officer_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.execute(f"""
        COPY (SELECT corp_no, strftime(period_end, '%Y-%m') AS period, change, name, title_before, title_after
              FROM '{BUILD / "yuho_officer_change.parquet"}' WHERE corp_no IS NOT NULL
              ORDER BY corp_no, period DESC, change, name)
        TO '{pub / "officer_change_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.execute(f"""
        COPY (
          SELECT corp_no, strftime(period_end, '%Y-%m') AS period, change, name, category, ratio
          FROM '{BUILD / "yuho_affiliate_change.parquet"}' WHERE corp_no IS NOT NULL
          UNION ALL
          SELECT a.corp_no, strftime(a.period_end, '%Y-%m'), '現在', a.name, a.category, a.ratio
          FROM affiliate a JOIN last_doc USING (doc_id) WHERE a.corp_no IS NOT NULL
          ORDER BY 1, 2 DESC, 3, 4
        ) TO '{pub / "affiliate_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.execute(f"""
        COPY (SELECT h.corp_no, h.ym, h.event FROM history h JOIN last_doc USING (doc_id)
              WHERE h.corp_no IS NOT NULL ORDER BY h.corp_no, h.seq)
        TO '{pub / "history_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    con.execute(f"""
        COPY (SELECT corp_no, strftime(period_end, '%Y-%m') AS period, segment, revenue, profit, employees
              FROM segment WHERE corp_no IS NOT NULL ORDER BY corp_no, period DESC, revenue DESC NULLS LAST)
        TO '{pub / "segment_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)
    """)
    q = lambda s: con.execute(s).fetchone()  # noqa: E731
    summary = {
        "built_at": now_jst().isoformat(),
        "docs": q("SELECT count(*) FROM doc")[0],
        "companies": q("SELECT count(DISTINCT edinet) FROM doc")[0],
        "period_range": [str(x) for x in q("SELECT min(period_end), max(period_end) FROM doc")],
        "officer_rows": q("SELECT count(*) FROM officer")[0],
        "docs_without_officers": q("SELECT count(*) FROM doc WHERE doc_id NOT IN (SELECT doc_id FROM officer)")[0],
        "docs_without_affiliates": q("SELECT count(*) FROM doc WHERE doc_id NOT IN (SELECT doc_id FROM affiliate)")[0],
        "docs_without_history": q("SELECT count(*) FROM doc WHERE doc_id NOT IN (SELECT doc_id FROM history)")[0],
        "docs_without_segments": q("SELECT count(*) FROM doc WHERE doc_id NOT IN (SELECT doc_id FROM segment)")[0],
        "affiliate_rows": q("SELECT count(*) FROM affiliate")[0],
        "history_rows": q("SELECT count(*) FROM history")[0],
        "segment_rows": q("SELECT count(*) FROM segment")[0],
        "scan_range": [st.get("scanned_back_to"), st.get("scanned_until")],
        "known_docs": len(st.get("docs", {})),
    }
    (pub / "yuho_stats.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    log(json.dumps(summary, ensure_ascii=False, indent=1))
    write_source_log({"run_id": started.isoformat(), "source": "edinet_yuho_parse", "url": "",
                      "started_at": started, "finished_at": now_jst(), "rows_in": summary["docs"], "status": "ok"},
                     SLOG)


def cmd_check(a):
    """取得済みの書類から、会社名を指定して読み取り結果を見る（直すときの確認用）。"""
    raw = raw_load()
    for k, r in raw.items():
        m = r["meta"]
        if a.q not in (m.get("filer") or "") and a.q != m.get("sec_code") and a.q != k:
            continue
        txt = r.get("text", {})
        print("=" * 80, k, m.get("filer"), period_end(r))
        print("officer_facts", len(r.get("officer_facts", [])), "segment_facts", len(r.get("segment_facts", [])))
        ppl = officers_from_facts(r) or officers_from_html(txt.get("officers", ""))
        for p in ppl[:a.n]:
            print("  役員", {k2: (v[:60] if isinstance(v, str) else v) for k2, v in p.items()})
        for x in affiliates_from_html(txt.get("affiliates", ""))[:a.n]:
            print("  関係会社", x)
        for x in history_from_html(txt.get("history", ""))[:a.n]:
            print("  沿革", x)
        for x in segments(r)[:a.n]:
            print("  セグメント", x)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--minutes", type=float, default=60)
    s.add_argument("--years", type=float, default=10)
    s = sub.add_parser("fetch")
    s.add_argument("--minutes", type=float, default=120)
    s.add_argument("--limit", type=int, default=0)
    s.add_argument("--refetch", action="store_true")
    sub.add_parser("parse")
    s = sub.add_parser("check")
    s.add_argument("q")
    s.add_argument("-n", type=int, default=8)
    a = ap.parse_args()
    {"scan": cmd_scan, "fetch": cmd_fetch, "parse": cmd_parse, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
