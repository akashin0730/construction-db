#!/usr/bin/env python3
"""有価証券報告書・半期報告書（EDINET）から、建設会社の受注高・繰越高（手持ち工事）を取り出す。

  python scripts/orders.py scan [--minutes 30]
      書類一覧から半期報告書（書類種別 160。2024年4月以降）を探して build/orders_state.json に覚える。
      有報（120）は scripts/yuho.py が見つけたもの（build/yuho_state.json）をそのまま使う。
  python scripts/orders.py fetch [--minutes 150]
      まだ読んでいない書類の XBRL から、受注の表が載る章だけを build/orders_raw.jsonl.gz に足す（取得そのままの記録）。
  python scripts/orders.py parse [-v]
      orders_raw.jsonl.gz から表を作る（読み方を直したら parse だけやり直せる）:
        build/orders.parquet        1行=会社×期×範囲（連結/単体）×指標（orders=受注高・backlog=繰越高・completed=完成高）
        build/orders_part.parquet   その内訳（建築・土木、事業別など。書類の表のとおり）
        public/data/orders_construction.parquet・orders_stats.json  画面用
  python scripts/orders.py check 会社名
      読み取りの候補を全部見る（直すときの確認用）

範囲（連結・単体）: 建設会社は「グループ各社で受注の数え方が違う」として単体だけを載せる会社が多い（鹿島・清水など）。
  どちらなのかを必ず持ち、混ぜない。
検算（check 列）: 「前期繰越＋当期受注＝当期完成＋次期繰越」が合う・同じ数字が別の表か本文にもある、のどちらか。
出典: EDINET（金融庁）。API キーは環境変数 EDINET_API_KEY。
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import io
import json
import re
import sys
import time
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import yuho  # noqa: E402
from common import BUILD, PUBLIC, log, now_jst, write_source_log  # noqa: E402

STATE = BUILD / "orders_state.json"
RAW = BUILD / "orders_raw.jsonl.gz"
SLOG = "orders_source_log.jsonl"
HALF_SINCE = dt.date(2024, 4, 1)     # 四半期報告書が無くなり、半期報告書に変わった日
KEEP_DAYS = 3652                     # EDINET で書類を見られるのは提出から10年。過ぎた書類はもう取れない
EXTRACT_VERSION = 1                  # fetch で取り出す中身を変えたら上げる（全部取り直し）
XBRLI = "http://www.xbrl.org/2003/instance"

# 受注の表が載る章: 2018年より前は「生産、受注及び販売の状況」、後は「経営者による…分析」の中
BLOCK_RE = re.compile(r"ProductionOrders|OrdersReceived|ManagementAnalysis|OverviewOfBusinessResults|AnalysisOfFinancialPosition")


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {"docs": {}}


def save_state(st: dict):
    BUILD.mkdir(parents=True, exist_ok=True)
    tmp = STATE.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, ensure_ascii=False, indent=0))
    tmp.replace(STATE)


def cmd_scan(a):
    started = now_jst()
    deadline = time.time() + a.minutes * 60
    st = load_state()
    tg = yuho.targets()
    day = (dt.date.fromisoformat(st["scanned_until"]) + dt.timedelta(days=1)) if st.get("scanned_until") else HALF_SINCE
    today = now_jst().date()
    found = days = back = 0
    err = None
    types, yuho.DOC_TYPES = yuho.DOC_TYPES, {"160"}
    try:
        while day < today and time.time() < deadline:
            try:
                found += yuho.scan_day(day, tg, st["docs"])
            except Exception as e:  # noqa: BLE001
                err = f"{day}: {e}"
                log(f"[scan] 失敗（続きは次回） {err}")
                break
            st["scanned_until"] = day.isoformat()
            days += 1
            day += dt.timedelta(days=1)
            time.sleep(0.3)
        if not err:
            back = scan_missing_fy(st, tg, deadline)
    finally:
        yuho.DOC_TYPES = types
        save_state(st)
    log(f"[scan] {days} 日分、半期報告書 {found} 件（累計 {len(st['docs']):,}）〜{st.get('scanned_until')}、足りない会社の有報 {back} 件")
    write_source_log({"run_id": started.isoformat(), "source": "edinet_orders_scan", "url": f"{yuho.API}/documents.json",
                      "started_at": started, "finished_at": now_jst(), "rows_in": found,
                      "status": "error" if err and not days else "ok", "message": err or f"days={days}"}, SLOG)


def scan_missing_fy(st: dict, tg: dict, deadline: float) -> int:
    """yuho.py の一覧に有報が1通も無い会社（あとから groups.json に足した橋梁メーカーなど）の有報を、過去へさかのぼって探す。
    数回の実行に分けて進み、足りない会社の顔ぶれが変わったら最初からやり直す"""
    have = {d.get("corp_no") for d in yuho.load_state().get("docs", {}).values()}
    lack = {e: t for e, t in tg.items() if t["corp_no"] and t["corp_no"] not in have}
    mark = sorted(lack)
    bf = st.get("missing_fy") or {}
    if bf.get("edinet") != mark:
        bf = st["missing_fy"] = {"edinet": mark, "back_to": now_jst().date().isoformat()}
    day, oldest = dt.date.fromisoformat(bf["back_to"]) - dt.timedelta(days=1), now_jst().date() - dt.timedelta(days=KEEP_DAYS)
    found = 0
    yuho.DOC_TYPES = {"120"}
    while lack and day >= oldest and time.time() < deadline:
        if day.weekday() < 5:
            try:
                found += yuho.scan_day(day, lack, st["docs"])
            except Exception as e:  # noqa: BLE001
                log(f"[scan] {day} 失敗（続きは次回） {e}")
                break
            time.sleep(0.3)
        bf["back_to"] = day.isoformat()
        day -= dt.timedelta(days=1)
    log(f"[scan] 有報の無い提出者 {len(lack)}: 〜{bf['back_to']} まで {found} 件")
    return found


def extract(zbytes: bytes) -> dict:
    from lxml import etree

    z = zipfile.ZipFile(io.BytesIO(zbytes))
    inst = [n for n in z.namelist() if "PublicDoc/" in n and n.endswith(".xbrl")]
    if not inst:
        raise ValueError("PublicDoc に .xbrl が無い")
    root = etree.fromstring(z.read(inst[0]), parser=etree.XMLParser(huge_tree=True, recover=True))
    out = {"text": {}, "facts": [], "other_blocks": []}
    for el in root:
        if not isinstance(el.tag, str) or "}" not in el.tag or el.tag.startswith(f"{{{XBRLI}}}") or not el.get("contextRef"):
            continue
        local = el.tag.split("}")[1]
        val = el.text or ""
        if el.get("unitRef"):
            if re.search(r"Order|Backlog|CarriedForward.*Construction", local):
                out["facts"].append({"el": local, "ctx": el.get("contextRef"), "v": val.strip()})
        elif local.endswith("TextBlock") and "受注" in val:
            if BLOCK_RE.search(local):
                out["text"][local] = yuho.slim_html(val)
            else:
                out["other_blocks"].append(local)   # 別の章に載せている会社を見つけるため、名前だけ残す
    return out


def raw_load() -> dict[str, dict]:
    if not RAW.exists():
        return {}
    with gzip.open(RAW, "rt", encoding="utf-8") as f:
        return {r["doc_id"]: r for r in map(json.loads, f)}


def raw_save(raw: dict[str, dict]):
    tmp = RAW.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8", compresslevel=6) as f:
        for k in sorted(raw):
            f.write(json.dumps(raw[k], ensure_ascii=False) + "\n")
    tmp.replace(RAW)


def expired(doc: dict, today: dt.date) -> bool:
    """EDINET の公開期間（10年）を過ぎた書類か。提出日が分からないものは過ぎていないとみなす"""
    d = (doc.get("submitted") or "")[:10]
    return bool(d) and dt.date.fromisoformat(d) < today - dt.timedelta(days=KEEP_DAYS)


def open_zip(b: bytes) -> bytes:
    """EDINET は書類が無いときも 200 で JSON を返す。zip でなければ、その中身を理由にして失敗させる"""
    if b[:2] != b"PK":
        raise ValueError(f"zip ではない応答: {b[:200].decode('utf-8', 'replace')}")
    return b


def cmd_fetch(a):
    started = now_jst()
    deadline = time.time() + a.minutes * 60
    raw = raw_load()
    docs = {**yuho.load_state().get("docs", {}), **load_state()["docs"]}
    todo = [k for k in docs if raw.get(k, {}).get("v") != EXTRACT_VERSION]
    gone = [k for k in todo if expired(docs[k], started.date())]
    if gone:
        log(f"[fetch] 公開期間（10年）を過ぎて取れない書類 {len(gone)} 件は飛ばす: "
            + "、".join(f"{docs[k].get('filer')} {docs[k].get('period_end')}" for k in gone))
        todo = [k for k in todo if k not in set(gone)]
    todo.sort(key=lambda k: docs[k].get("submitted") or "", reverse=True)   # 新しい書類から
    log(f"[fetch] 未読 {len(todo):,} 件（取得済み {len(raw):,}）")
    ok = ng = 0
    for k in todo:
        if time.time() > deadline:
            log("[fetch] 時間切れ。続きは次回")
            break
        try:
            x = extract(open_zip(yuho.api(f"documents/{k}", type=1)))
        except Exception as e:  # noqa: BLE001
            ng += 1
            log(f"[fetch] {k} {docs[k].get('filer')} 失敗: {e}")
            time.sleep(2)
            continue
        meta = {m: v for m, v in docs[k].items() if m != "error"}
        raw[k] = {"doc_id": k, "v": EXTRACT_VERSION, "fetched_at": now_jst().isoformat(), "meta": meta, **x}
        ok += 1
        if ok % 100 == 0:
            log(f"[fetch] {ok} 件（{docs[k].get('filer')} {docs[k].get('period_end')}）")
            raw_save(raw)
        time.sleep(0.7)
    raw_save(raw)
    log(f"[fetch] 取得 {ok} 件、失敗 {ng} 件、蓄積 {len(raw):,} 件")
    write_source_log({"run_id": started.isoformat(), "source": "edinet_orders", "url": f"{yuho.API}/documents",
                      "started_at": started, "finished_at": now_jst(), "rows_in": ok,
                      "status": "ok" if ok or not ng else "error", "message": f"ng={ng} left={len(todo) - ok - ng} expired={len(gone)}"}, SLOG)

# ---------- parse: 表を読む ----------
# 1つのマスは「列の見出し・行の見出し・表の前の小見出し」で意味が決まる。どこに書いてあるかは会社ごとに違うので、
# 指標（受注・繰越・完成）・期（当期・前期）・単位をそれぞれ 列 → 行 → 小見出し の順に探す。
NUM_RE = re.compile(r"^[\[(（]?[△▲\-−－ー]?\s*\d[\d,]*(?:\.\d+)?[\])）]?$")
RATIO_RE = re.compile(r"[%％]|比率|割合|構成比|増減|前期比|前年|同期比|比較|伸び率|対前|件数|戸数|棟数|区画|回転|施工高\b|うち施工")
UNIT_RE = re.compile(r"(百万円|千円|億円|万円)")
UNITS = {"百万円": 1e6, "千円": 1e3, "億円": 1e8, "万円": 1e4, "円": 1.0}
TOTAL_RE = re.compile(r"^(?:総?合計|総計|計|全社計|連結計|連結合計|合計金額|受注高合計|当社グループ合計|グループ計)$")
SUBTOTAL_RE = re.compile(r"計$")
DATE_RE = re.compile(r"(20\d\d|令和\s*(?:\d+|元)|平成\s*(?:\d+|元))\s*年\s*(\d{1,2})\s*月")
METRIC_RES = [   # 上から順に当てる
    ("begin", re.compile(r"前期繰越|前期末?手持|期首|前年度繰越|前(?:事業|連結会計)年度(?:末)?(?:より)?(?:の)?繰越|前(?:期|年度)より")),
    ("backlog", re.compile(r"次期繰越|翌期繰越|次年度繰越|次期への繰越|翌期へ|受注(?:工事)?残|契約残|期末(?:手持|繰越|受注)|手持(?:ち)?(?:工事|受注)?(?:残)?高|手持(?:ち)?工事|繰越(?:工事|受注)?高|繰越(?:工事|残)")),
    ("orders", re.compile(r"受注|契約(?:高|実績|金額)")),
    ("sales", re.compile(r"完成|売上|販売|生産|施工|引渡|仕入|外注")),
]


# 行の見出しが指標だと言えるもの（「製造・販売事業」「受注ソフト」などの事業名は指標ではない）
ROW_METRIC_RE = re.compile(r"(?:受注|売上|完成工事|施工|生産|販売|繰越|手持)(?:(?!事業).){0,6}(?:高|額|残|実績|収益)|^(?:受注|売上|受注残|完成工事)$")


def flat(s: str) -> str:
    return re.sub(r"\s+", "", yuho.nfkc(s))


def number(s: str) -> float | None:
    t = re.sub(r"[(（][^)）]*[%％][^)）]*[)）]$", "", flat(s))         # 102,921(1.8%減)
    t = re.sub(r"^[(（][\d,]+[)）](?=[△▲\-]?\d)", "", t)            # (前期末の額)為替を直した額
    t = re.sub(r"^[※*]\d*(?=\D)|百万円$|千円$|億円$", "", t)
    if not NUM_RE.match(t):
        return None
    neg = re.search(r"[△▲\-−－ー]", t)
    try:
        v = float(re.sub(r"[^\d.]", "", t))
    except ValueError:
        return None
    return -v if neg else v


def metric_of(t: str) -> str | None:
    for k, rx in METRIC_RES:
        if rx.search(t):
            return k
    return None


def dates_of(t: str) -> list[tuple[int, int]]:
    out = []
    for y, m in DATE_RE.findall(t):
        if not y.isdigit():
            n = 1 if "元" in y else int(re.sub(r"\D", "", y))
            y = n + (2018 if y.startswith("令和") else 1988)
        out.append((int(y), int(m)))
    return out


def period_of(t: str, end: dt.date) -> str | None:
    """見出しの文字から cur（この書類の期）か prev（1年前）。どちらでもなければ None（別の年なら 'other'）。"""
    ds = dates_of(t)
    if ds:
        y, m = max(ds)
        gap = (end.year - y) * 12 + end.month - m
        return "cur" if abs(gap) <= 1 else "prev" if abs(gap - 12) <= 1 else "other"
    if re.search(r"当(?:連結会計|事業|中間|期|年度|第)", t) and not re.search(r"当期(?:受注|完成|売上|施工)", t):
        return "cur"
    if re.search(r"前(?:連結会計|事業|中間|年度|第)|前期(?!繰越|末|比|首|受注|手持)", t):
        return "prev"
    return None


def term_no(t: str) -> int | None:
    m = re.search(r"第(\d+)期", t)
    return int(m.group(1)) if m else None


BLOCKS = ("p", "h1", "h2", "h3", "h4", "h5", "h6", "div", "li")


def tables(html: str):
    """章の中の表を、直前の文（前の表の後から）と一緒に順に返す。"""
    root = yuho.html_root(html)
    if root is None:
        return
    lines: list[str] = []
    seen_all = ""
    used = set()
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag == "table":
            if any(a in used for a in el.iterancestors()):
                continue
            g = yuho.grid(el)
            if el.find(".//table") is not None:
                # 並べるためだけの外側の表は飛ばす。マスの中（期の欄など）に小さい表が入っているだけなら外側を読む
                if sum(sum(number(c) is not None for c in r) >= 3 for r in g) < 3:
                    continue
                used.add(el)
            yield g, lines, seen_all
            lines = []
        elif el.tag in BLOCKS and not any(a.tag == "table" for a in el.iterancestors()):
            if any(isinstance(c.tag, str) and (c.tag in BLOCKS or c.tag == "table") for c in el.iterdescendants()):
                t = flat(el.text or "")
            else:
                t = flat(el.text_content())
            if t:
                lines = (lines + [t])[-14:]
                seen_all += t + "\n"


def caption_of(lines: list[str]) -> tuple[str | None, str]:
    """表の前の小見出しから指標。近い行から、短い行を先に見る。受注と売上の両方が書いてある行は決め手にしない。"""
    for limit in (70, 400):
        for t in reversed(lines):
            if len(t) > limit or t.startswith(("(注", "注")):
                continue
            hit = [k for k, rx in METRIC_RES if rx.search(t)]
            if "受注生産" in t and "orders" in hit and not re.search(r"受注(?:高|実績|の状況|工事)", t):
                continue
            if "orders" in hit and "sales" not in hit:
                return "orders", t
            if hit == ["sales"] or hit == ["backlog"]:
                return hit[0], t
    return None, ""


def read_table(g: list[list[str]], lines: list[str], end: dt.date) -> dict | None:
    """表1つ → {rows: [{metric, period, unit, labels, value, period_text}], ...}。受注に関係なければ None。"""
    width = max(map(len, g), default=0)
    # 「※2,242 301,713」（為替の調整額と本体が1マスに入る）は本体だけにする
    g = [[flat(re.sub(r"^\s*[※*]\s*[△▲\-]?[\d,]+\s+(?=[△▲\-]?\d)", "", yuho.nfkc(c))) for c in r] + [""] * (width - len(r)) for r in g]
    cap_metric, cap = caption_of(lines)
    said = re.search(r"単位[:：]?(百万円|千円|億円|万円)|[(（](百万円|千円|億円)[)）]", "".join(lines[-5:]))
    said = said and (said.group(1) or said.group(2))
    head: list[list[str]] = []
    body = []           # (その行に効く見出し行, 行)
    fresh = False
    # 数字が始まる列。それより左（期・区分）だけに文字がある行は見出しではなく「建設事業」などの段の名前
    first = min((next(i for i, c in enumerate(r) if number(c) is not None) for r in g if any(number(c) is not None for c in r)),
                default=0)
    for r in g:
        if any(number(c) is not None for c in r):
            body.append(([*head], r))
            fresh = True
        elif any(r[first:]) if not fresh else (len({c for c in r if c}) > 1
                                               and any(metric_of(c) or period_of(c, end) for c in r[first:])):
            head = [r] if fresh else [*head, r]
            fresh = False
    if not body:
        return None
    cells = []
    row_metric = None    # 「受注高」の段の下に「全社計」だけの行が続く表では、上の行の指標を引き継ぐ
    for hd, r in body:
        nums = [i for i, c in enumerate(r) if number(c) is not None]
        lab_n = nums[0]
        labels = []
        for c in r[:lab_n]:
            if c and c not in labels and not re.fullmatch(r"[-―－ー–—]+|\(?(?:百万|千|億)円\)?", c):
                labels.append(c)
        lab = "".join(labels)
        if re.search(r"増減|比較|伸び|割合|構成比|利益|損失|率", labels[-1] if labels else ""):
            continue
        said_row = next((c for c in reversed(labels) if ROW_METRIC_RE.search(c)), None)
        row_metric = metric_of(said_row) if said_row else row_metric
        for i in nums:
            col = []
            for h in hd:
                if h[i] and h[i] not in col:
                    col.append(h[i])
            coltext = "".join(col)
            if RATIO_RE.search(re.sub(r"[<＜].*?[>＞]", "", coltext)):
                continue
            # 数字の右に % が独立したマスで付く表（全部の列に同じ見出しが広がっている）
            if i + 1 < width and r[i + 1] in ("%", "％"):
                continue
            m = metric_of(re.sub(r"\((?:百万|千|億|万)?円\)", "", coltext))
            where = "col"
            if not m:
                m, where = row_metric, "row"
            if not m:
                m, where = (cap_metric, "cap")
            is_sum = bool(re.fullmatch(r"(?:合計|計)(?:\(.*\))?", re.sub(r"(?:受注|手持|繰越|金額)[^計]*?(?=合?計)", "", col[-1]))) if col else False
            if not m or (is_sum and any(metric_of(h[j]) in ("begin", "backlog") for h in hd for j in range(width))):
                continue     # 前期繰越＋当期受注 の「計」の列
            p = period_of(coltext, end) or period_of(lab, end)
            unit = next((u.group(1) for u in (UNIT_RE.search(x) for x in (coltext, "".join(r[:lab_n]), "".join("".join(h) for h in hd))) if u), None) or said
            cells.append({"metric": m, "where": where, "period": p, "term": term_no(coltext) or term_no(lab), "unit": unit,
                          "labels": labels, "col": coltext, "sum_col": is_sum, "value": number(r[i]), "ptext": coltext + lab})
    if not any(c["metric"] in ("orders", "backlog") for c in cells):
        return None
    # 官公庁・民間・計 のように列が内訳になっている表は、計の列だけを使う
    split = {(c["metric"], c["period"]) for c in cells if c["sum_col"]}
    cells = [c for c in cells if c["sum_col"] or (c["metric"], c["period"]) not in split]
    # 「第74期」「第75期」だけで日付の無い表: 大きいほうが当期
    terms = sorted({c["term"] for c in cells if c["term"]})
    for c in cells:
        if c["period"] is None and c["term"] and len(terms) >= 2:
            c["period"] = "cur" if c["term"] == terms[-1] else "prev" if c["term"] == terms[-2] else "other"
        elif c["period"] is None:
            ds = period_of("".join(x for x in lines[-3:] if len(x) < 60), end)
            c["period"] = ds or "cur"
    return {"cells": cells, "caption": cap, "carry": {"begin", "orders", "backlog"} <= {c["metric"] for c in cells}}


UNCONSOL_RE = re.compile(r"提出会社|個別|単体|単独|当社の(?:受注|事業|工事)")


def scope_of(t: dict, lines: list[str], seen: str, consolidated: bool, after_single: bool) -> str:
    if not consolidated:
        return "単体"
    txt = "".join(c["ptext"] for c in t["cells"])
    if "連結" in txt:
        return "連結"
    if re.search(r"[前当]事業年度", txt):
        return "単体"
    near = "".join(x for x in lines[-8:] if not x.startswith(("(注", "注")))
    if UNCONSOL_RE.search(near):
        return "単体"
    if "連結" in near[-150:]:
        return "連結"
    # 「なお、参考のため提出会社の事業の状況は次のとおり」より後の表は単体
    if re.search(r"(?:参考のため|参考までに|参考として|なお、).{0,12}(?:提出会社|当社)(?:単独|個別|単体)?の|提出会社(?:単独|個別)?の(?:事業|受注|状況)", seen):
        return "単体"
    return "単体" if t["carry"] or after_single else "連結"


# 表に無く本文にだけ書いてある会社（「当連結会計年度の受注高は436,098百万円」）。会社全体の数字だと分かる形だけを拾う
AMOUNT = r"((?:\d+兆)?(?:[\d,]+億)?(?:[\d,]+百万|[\d,]+千|[\d,]+万)?円)"
# 増減の説明をはさむ形もあるが、「受注高は…減の1,654億円余、売上高は…増の1,857億円」の売上高まで読み進めない。
# 「714億円を受注した前年同期を下回る505億円」の714億円は前の年の数字
PROSE = {"orders": re.compile(r"(?<!式)(?:新規)?受注(?:工事)?(?:高|額)(?:\(.{1,12}\))?(?:は、?|が|につきましては、?|については、?)?(?:、?(?:前(?:連結会計年度|期|年同期|年)比?[^。売完]{0,25}(?:増|減)(?:少|加)?の)?)" + AMOUNT + r"(?!を受注した)"),
         "backlog": re.compile(r"(?:受注残高?|(?:次期)?繰越(?:工事)?高|手持(?:ち)?工事高)(?:は、?|が)?(?:、?(?:前(?:連結会計年度|期|年同期|年)(?:末)?比?[^。売完]{0,25}(?:増|減)(?:少|加)?の)?)" + AMOUNT + r"(?!を受注した)")}
PROSE_NG = re.compile(r"単体|個別|提出会社|セグメント|事業(?:は|の|で|にお|部門)|部門|うち|公共工事|見通し|予想|計画|目標|四半期|総受注|持分")


def yen(s: str) -> float:
    v = 0.0
    for num, u in re.findall(r"([\d,]+)(兆|億|百万|万|千)?", s):
        n = float(num.replace(",", "") or 0)
        v += n * {"兆": 1e12, "億": 1e8, "百万": 1e6, "万": 1e4, "千": 1e3, "": 1.0}[u]
    return v


def prose(html: str) -> dict[str, float]:
    root = yuho.html_root(html)
    if root is None:
        return {}
    for t in root.xpath(".//table"):
        t.drop_tree()
    txt = flat(root.text_content())
    out = {}
    for m, rx in PROSE.items():
        found = list(rx.finditer(txt))
        hit = found[0] if found else None      # 会社全体の数字は、事業ごとの説明より先に出てきて、いちばん大きい
        if hit and max(yen(h.group(1)) for h in found if not PROSE_NG.search(txt[max(0, h.start() - 25):h.start()])
                       or h is hit) > yen(hit.group(1)):
            continue
        if hit and not PROSE_NG.search(txt[max(0, txt.rfind("。", 0, hit.start()) + 1, hit.start() - 60):hit.start()]):
            out[m] = yen(hit.group(1))
    return out


def pick_total(cells: list[dict]) -> tuple[dict | None, str]:
    """同じ指標・同じ期のマスから全体の合計を選ぶ。(マス, 決め方)"""
    cells = [c for c in cells if not re.search(r"うち|内、|\(内", "".join(c["labels"]))]
    if not cells:
        return None, ""
    last = lambda c: re.sub(r"\(.*?\)|[※*]\d*", "", c["labels"][-1]) if c["labels"] else ""  # noqa: E731
    grand = [c for c in cells if re.search(r"合計$|総計$|^連結計$|^全社計$", last(c))]
    if grand:
        return max(grand, key=lambda c: c["value"]), "合計"
    sub = [c for c in cells if SUBTOTAL_RE.search(last(c))]
    if sub:
        return max(sub, key=lambda c: c["value"]), "計"
    if len(cells) == 1:
        return cells[0], "1行"
    big = max(cells, key=lambda c: c["value"])
    rest = sum(c["value"] for c in cells) - big["value"]
    if len(cells) > 2 and abs(rest - big["value"]) <= max(5, big["value"] * 0.002):
        return big, "内訳の和と一致"
    return None, ""


def end_of(r: dict) -> dt.date:
    """その書類の数字の期末。半期報告書は書類一覧の期末が「通期の期末」なので、期首から6か月目の月末に直す"""
    end = dt.date.fromisoformat(yuho.period_end(r))
    start = r["meta"].get("period_start")
    if r["meta"].get("type") != "160" or not start:
        return end
    s = dt.date.fromisoformat(start)
    if (end - s).days < 200:
        return end
    m = s.month + 6
    return dt.date(s.year + (m - 1) // 12, (m - 1) % 12 + 1, 1) - dt.timedelta(days=1)


def read_doc(r: dict, revenue: float | None = None) -> list[dict]:
    """1つの書類から [{metric, period(cur/prev), scope, value(円), carry_ok, how, parts}]。"""
    end = end_of(r)
    out = []
    for name, h in r["text"].items():
        units = re.findall(r"[(（](百万円|千円|億円)[)）]|単位\s*[:：]?\s*(百万円|千円|億円)", flat(re.sub(r"<[^>]+>", "", h)))
        usual = max((a or b for a, b in units), key=[a or b for a, b in units].count) if units else None
        consolidated = "連結会計" in h or "連結累計" in h or "中間連結" in h
        single = False
        for no, (g, lines, seen) in enumerate(tables(h)):
            t = read_table(g, lines, end)
            if not t:
                continue
            for c in t["cells"]:
                c["unit"] = c["unit"] or usual
            scope = scope_of(t, lines, seen, consolidated, single)
            single = single or (consolidated and scope == "単体" and t["carry"])
            by: dict[tuple, list] = {}
            for c in t["cells"]:
                by.setdefault((c["metric"], c["period"]), []).append(c)
            tot = {}
            for k, cs in by.items():
                c, how = pick_total(cs)
                if c:
                    tot[k] = (c["value"] * UNITS.get(c["unit"] or "", 0), how, c, cs)
            # 合計の無い表（事業ごとの列だけ）は、売上高の行の和が決算の売上高と合うときだけ、受注高の行の和を使う
            sales = [c for c in by.get(("sales", "cur"), [])]
            if revenue and len(sales) > 1 and ("sales", "cur") not in tot \
                    and abs(sum(c["value"] * UNITS.get(c["unit"] or "", 0) for c in sales) / revenue - 1) < 0.02:
                for m in ("orders", "backlog"):
                    cs = by.get((m, "cur"), [])
                    if (m, "cur") not in tot and len(cs) == len(sales):
                        parts = [{**c, "labels": [re.sub(r"金額.*$", "", c["col"])]} if c["where"] == "row" else c for c in cs]
                        tot[(m, "cur")] = (sum(c["value"] * UNITS.get(c["unit"] or "", 0) for c in cs), "事業の合計", {**cs[0]}, parts)
            if consolidated and any(how == "事業の合計" for _, how, *_ in tot.values()):
                scope = "連結"      # 連結の売上高と合ったから使った表
            for (m, p), (v, how, c, cs) in tot.items():
                if m not in ("orders", "backlog", "sales") or p not in ("cur", "prev"):
                    continue
                ok = None
                if all((x, p) in tot for x in ("begin", "orders", "sales", "backlog")):
                    b, o, s_, n = (tot[(x, p)][0] for x in ("begin", "orders", "sales", "backlog"))
                    ok = abs(b + o - s_ - n) <= max(5e6, abs(n) * 0.005)
                out.append({"metric": m, "period": p, "scope": scope, "value": v, "carry_ok": ok, "how": how, "table": no,
                            "unit": c["unit"], "where": c["where"],
                            "parts": [("・".join(x["labels"]), x["value"] * UNITS.get(x["unit"] or "", 0)) for x in cs if x is not c]})
        for m, v in prose(h).items():
            out.append({"metric": m, "period": "cur", "scope": "連結" if consolidated else "単体", "value": v, "carry_ok": None,
                        "how": "本文", "table": 999, "unit": "", "where": "text", "parts": []})
    for f in r.get("facts", []):          # 「主要な経営指標等の推移」に受注高を載せている会社（XBRL の個別要素）
        if re.search(r"Orders? ?Received.*SummaryOfBusinessResults", f["el"]) and re.match(r"(CurrentYear|Prior1Year|Interim|Prior1Interim)", f["ctx"]):
            try:
                v = float(f["v"])
            except ValueError:
                continue
            out.append({"metric": "orders", "period": "prev" if f["ctx"].startswith("Prior1") else "cur",
                        "scope": "単体" if "NonConsolidated" in f["ctx"] else "連結", "value": v, "carry_ok": None,
                        "how": "指標の推移", "table": -1, "unit": "", "where": "xbrl", "parts": []})
    return out


# ---------- 書類をまたいで1つの数字に決める ----------
def choose(cands: list[dict], scope: str, revenue: float | None, floor: float | None) -> dict | None:
    """同じ書類・期・指標・範囲の候補から1つ。floor は「連結は単体より小さくならない」の下限。"""
    ok = [c for c in cands if c["value"] > 0 and (not revenue or c["metric"] != "orders" or 0.1 <= c["value"] / revenue <= 6)
          and (not revenue or c["metric"] != "backlog" or c["value"] / revenue <= 12)
          and (c["how"] != "本文" or ((not floor or c["value"] >= floor * 0.97)
                                     and (c["metric"] != "orders" or not revenue or 0.4 <= c["value"] / revenue <= 3)))]
    if not ok:
        return None
    if scope == "単体":     # 「前期繰越＋受注＝完成＋次期繰越」の表が本体。ほかは内訳の表なので、無いときだけ使う
        best = max(ok, key=lambda c: (c["carry_ok"] is not None, c["how"] == "指標の推移", c["how"] != "本文", c["value"]))
    else:                   # 連結は、一部の事業だけの表と全体の表があるので大きいほう
        best = max(ok, key=lambda c: (c["value"], c["how"] != "本文", bool(c["parts"])))
    same = [c for c in ok if c is not best and abs(c["value"] - best["value"]) <= best["value"] * 0.005 and c["table"] != best["table"]]
    if best["how"] == "本文" or not best["parts"]:
        best = next((c for c in same if c["parts"]), best)
    check = "繰越の計算と一致" if best["carry_ok"] or any(c["carry_ok"] for c in same) else "2か所で一致" if same else ""
    return {**best, "check": check}


def clean_part(label: str) -> str:
    t = re.sub(r"^(?:第\d+期|[前当](?:連結会計|事業)?年度|[前当]期)?(?:\(?自.*?至.*?日\)?)?・?", "", label)
    return re.sub(r"\((?:百万円|千円|億円)\)|[※*]\d*", "", t).strip("・")


def cmd_parse(a):
    import duckdb

    started = now_jst()
    raw = raw_load()
    con = duckdb.connect()
    fin, itm = PUBLIC / "data" / "financials_construction.parquet", PUBLIC / "data" / "financials_interim_construction.parquet"
    rev = {}
    if fin.exists():
        rev = {(c, "FY", str(p)[:7]): v for c, p, v in con.execute(
            f"SELECT corp_no, period_end, value FROM '{fin}' WHERE metric = 'revenue'").fetchall()}
    if itm.exists():
        rev |= {(c, "P6", str(p)[:7]): v for c, p, v in con.execute(
            f"SELECT corp_no, period_end, value FROM '{itm}' WHERE metric = 'revenue' AND period_type = 'P6'").fetchall()}
    got: dict[tuple, dict] = {}      # (法人, 期末, 種類, 範囲, 指標) → 行
    unread = []
    for r in sorted(raw.values(), key=lambda r: r["meta"].get("submitted") or ""):
        m = r["meta"]
        corp = m.get("corp_no")
        if not corp:
            continue
        end = end_of(r)
        kind = "P6" if m.get("type") == "160" else "FY"
        cells = read_doc(r, rev.get((corp, kind, end.isoformat()[:7])))
        n = 0
        for period, pe in (("cur", end), ("prev", back_year(end))):
            revenue = rev.get((corp, kind, pe.isoformat()[:7]))
            for metric in ("orders", "backlog"):
                single = None
                for scope in ("単体", "連結"):
                    c = choose([x for x in cells if (x["metric"], x["period"], x["scope"]) == (metric, period, scope)],
                               scope, revenue, single and single["value"])
                    if scope == "単体":
                        single = c
                    if not c:
                        continue
                    n += period == "cur"
                    key = (corp, pe, kind, scope, metric)
                    if period == "prev" and got.get(key, {}).get("own"):     # その期の書類そのものの数字を優先
                        continue
                    got[key] = {"own": period == "cur", "value": c["value"], "check": c["check"], "how": c["how"], "doc_id": r["doc_id"],
                                "filed_on": (m.get("submitted") or "")[:10], "filer": m.get("filer"),
                                "parts": [(clean_part(k), v) for k, v in c["parts"]]}
            # 同じ範囲（単体なら単体）の完成高・売上高。繰越の計算が合った表からだけ取る。「手持ち工事は何年分か」を出すのに使う
            for x in cells:
                if x["metric"] == "sales" and x["period"] == period and x["carry_ok"]:
                    key = (corp, pe, kind, x["scope"], "completed")
                    if (period == "cur" or not got.get(key, {}).get("own")) and (key not in got or got[key]["doc_id"] != r["doc_id"]
                                                                                    or got[key]["value"] < x["value"]):
                        got[key] = {"own": period == "cur", "value": x["value"], "check": "繰越の計算と一致", "how": x["how"],
                                    "doc_id": r["doc_id"], "filed_on": (m.get("submitted") or "")[:10], "filer": m.get("filer"), "parts": []}
        if not n:
            unread.append(f"{m.get('filer')} {end} {r['doc_id']}")
    fix_scopes(got)
    drop_strays(got)
    drop_halves(got)
    drop_jumps(got)
    partial = partial_corps(got, rev)
    rows, parts = [], []
    for (corp, pe, kind, scope, metric), x in got.items():
        rows.append([corp, pe, kind, metric, x["value"], scope, x["check"], x["how"], x["doc_id"], x["filed_on"] or None,
                     (corp, scope) in partial and metric != "completed"])
        parts += [[corp, pe, kind, metric, scope, i, k, v, x["doc_id"]] for i, (k, v) in enumerate(x["parts"]) if k]
    con.execute("CREATE TABLE o (corp_no VARCHAR, period_end DATE, period_type VARCHAR, metric VARCHAR, value DOUBLE, scope VARCHAR, "
                "\"check\" VARCHAR, how VARCHAR, doc_id VARCHAR, filed_on DATE, partial BOOLEAN)")
    con.execute("CREATE TABLE p (corp_no VARCHAR, period_end DATE, period_type VARCHAR, metric VARCHAR, scope VARCHAR, seq INTEGER, "
                "part VARCHAR, value DOUBLE, doc_id VARCHAR)")
    if rows:
        con.executemany(f"INSERT INTO o VALUES ({','.join('?' * 11)})", rows)
    if parts:
        con.executemany(f"INSERT INTO p VALUES ({','.join('?' * 9)})", parts)
    con.execute(f"COPY (SELECT * FROM o ORDER BY ALL) TO '{BUILD / 'orders.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY (SELECT * FROM p ORDER BY ALL) TO '{BUILD / 'orders_part.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
    pub = PUBLIC / "data"
    # 画面用: part が空の行が合計、ほかは内訳（合計に使った表の行。小計は除く）
    con.execute(f"""COPY (SELECT * EXCLUDE (seq) FROM (
          SELECT corp_no, period_end, period_type, metric, scope, '' AS part, value, "check", doc_id, filed_on, partial, -1 AS seq FROM o
          UNION ALL
          SELECT corp_no, period_end, period_type, metric, scope, part, max(value), '', any_value(doc_id), NULL, NULL, min(seq) FROM p
          WHERE NOT regexp_matches(part, '計$|うち|^内') AND value <> 0 GROUP BY ALL)
        ORDER BY corp_no, period_end, period_type, scope, metric, seq)
        TO '{pub / 'orders_construction.parquet'}' (FORMAT parquet, COMPRESSION zstd)""")
    q = lambda x: con.execute(x).fetchall()  # noqa: E731
    stats = {"built_at": now_jst().isoformat(), "docs": len(raw), "rows": len(rows),
             "companies": q("SELECT count(DISTINCT corp_no) FROM o")[0][0],
             "checked_rows": q("SELECT count(*) FROM o WHERE \"check\" <> ''")[0][0],
             "latest_filed": str(q("SELECT max(filed_on) FROM o")[0][0]),
             "scanned_until": load_state().get("scanned_until"),
             "docs_without_orders": len(unread)}
    (pub / "orders_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n")
    log(json.dumps(stats, ensure_ascii=False, indent=1))
    if a.verbose:
        log("受注高が読めなかった書類:\n  " + "\n  ".join(unread))
    write_source_log({"run_id": started.isoformat(), "source": "edinet_orders_parse", "url": "", "started_at": started,
                      "finished_at": now_jst(), "rows_in": len(rows), "status": "ok"}, SLOG)


def back_year(d: dt.date) -> dt.date:
    """1年前の月末"""
    first = dt.date(d.year - 1 + d.month // 12, d.month % 12 + 1, 1)
    return first - dt.timedelta(days=1)


def fix_scopes(got: dict):
    """「単体」と読んだ受注高が同じ期の連結より大きいことは無い。書類の注記の読み違いで、その表は連結なので付け替える"""
    for corp, pe, kind, scope, metric in list(got):
        if (scope, metric) != ("単体", "orders"):
            continue
        both = got.get((corp, pe, kind, "連結", "orders"))
        if both and got[(corp, pe, kind, "単体", "orders")]["value"] > both["value"] * 1.02:
            for m in ("orders", "backlog", "completed"):
                x = got.pop((corp, pe, kind, "単体", m), None)
                if x:
                    got[(corp, pe, kind, "連結", m)] = x


def drop_strays(got: dict):
    """毎年は連結を載せない会社の、ある年だけ文章にあった連結の数字を落とす（推移にも比較にも使えず、古い1点だけが残る）"""
    years: dict[tuple, list] = {}
    for k in got:
        if k[2] == "FY":
            years.setdefault((k[0], k[3], k[4]), []).append(k)
    for (corp, scope, metric), ks in years.items():
        if scope == "連結" and len(ks) == 1 and got[ks[0]]["how"] == "本文" and len(years.get((corp, "単体", metric), [])) >= 3:
            del got[ks[0]]


def drop_halves(got: dict):
    """半年分の受注高のうち、文章や1行から拾って検算できず、通期の0.2〜0.95倍に入らないもの（一部の事業や通期の数字）を落とす"""
    for key in [k for k in got if k[2] == "P6" and k[4] == "orders"]:
        corp, pe, _, scope, metric = key
        x = got[key]
        full = [y["value"] for k, y in got.items() if k[0] == corp and k[2:] == ("FY", scope, metric) and abs((k[1] - pe).days) < 380]
        if x["check"] and full:
            continue
        if not full or not min(full) * 0.25 <= x["value"] <= max(full) * 0.95:
            log(f"[parse] 半年分として合わないので外す: {x['filer']} {pe} {scope} {x['value']:,.0f}")
            del got[key]


def partial_corps(got: dict, rev: dict) -> set[tuple]:
    """(法人, 連結) のうち、受注高がいつも売上高の半分に届かない会社。注文住宅や工事だけなど、一部の事業の受注高しか公表していない"""
    ratio: dict[tuple, list] = {}
    for (corp, pe, kind, scope, metric), x in got.items():
        v = rev.get((corp, kind, pe.isoformat()[:7]))
        if (kind, scope, metric) == ("FY", "連結", "orders") and v:
            ratio.setdefault((corp, scope), []).append(x["value"] / v)
    return {k for k, xs in ratio.items() if sorted(xs)[len(xs) // 2] < 0.5}


def drop_jumps(got: dict):
    """単位の読み違い（千円と百万円など）を落とす: 同じ会社・範囲・指標で、ほかの期の中央値から30倍以上離れた値"""
    series: dict[tuple, list] = {}
    for (corp, pe, kind, scope, metric), x in got.items():
        series.setdefault((corp, kind, scope, metric), []).append(((corp, pe, kind, scope, metric), x["value"]))
    for xs in series.values():
        if len(xs) < 3:
            continue
        mid = sorted(v for _, v in xs)[len(xs) // 2]
        for k, v in xs:
            if v > mid * 30 or v < mid / 30:
                log(f"[parse] 桁が合わないので外す: {got[k]['filer']} {k[1]} {k[3]} {k[4]} {v:,.0f}（中央値 {mid:,.0f}）")
                del got[k]


def cmd_check(a):
    """会社名を指定して、書類ごとの読み取りの候補を全部見る（直すときの確認用）"""
    for r in raw_load().values():
        if a.q not in (r["meta"].get("filer") or "") and a.q != r["doc_id"]:
            continue
        print("==", r["meta"].get("filer"), end_of(r), r["doc_id"])
        for x in read_doc(r):
            print("  ", x["metric"], x["period"], x["scope"], f"{x['value'] / 1e8:,.1f}億", x["how"], x["carry_ok"], f"表{x['table']}",
                  [(clean_part(k), round(v / 1e8, 1)) for k, v in x["parts"]][:6])


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--minutes", type=float, default=30)
    s = sub.add_parser("fetch")
    s.add_argument("--minutes", type=float, default=150)
    s = sub.add_parser("parse")
    s.add_argument("-v", "--verbose", action="store_true")
    s = sub.add_parser("check")
    s.add_argument("q")
    a = ap.parse_args()
    {"scan": cmd_scan, "fetch": cmd_fetch, "parse": cmd_parse, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
