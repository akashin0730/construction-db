#!/usr/bin/env python3
"""有価証券報告書・半期報告書（EDINET）から、建設会社の受注高・繰越高（手持ち工事）を取り出す。

  python scripts/orders.py scan [--minutes 30]
      書類一覧から半期報告書（書類種別 160。2024年4月以降）を探して build/orders_state.json に覚える。
      有報（120）は scripts/yuho.py が見つけたもの（build/yuho_state.json）をそのまま使う。
  python scripts/orders.py fetch [--minutes 150]
      まだ読んでいない書類の XBRL から、受注の表が載る章だけを build/orders_raw.jsonl.gz に足す（取得そのままの記録）。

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
from common import BUILD, log, now_jst, write_source_log  # noqa: E402

STATE = BUILD / "orders_state.json"
RAW = BUILD / "orders_raw.jsonl.gz"
SLOG = "orders_source_log.jsonl"
HALF_SINCE = dt.date(2024, 4, 1)     # 四半期報告書が無くなり、半期報告書に変わった日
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
    found = days = 0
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
    finally:
        yuho.DOC_TYPES = types
        save_state(st)
    log(f"[scan] {days} 日分、半期報告書 {found} 件（累計 {len(st['docs']):,}）〜{st.get('scanned_until')}")
    write_source_log({"run_id": started.isoformat(), "source": "edinet_orders_scan", "url": f"{yuho.API}/documents.json",
                      "started_at": started, "finished_at": now_jst(), "rows_in": found,
                      "status": "error" if err and not days else "ok", "message": err or f"days={days}"}, SLOG)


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


def cmd_fetch(a):
    started = now_jst()
    deadline = time.time() + a.minutes * 60
    raw = raw_load()
    docs = {**yuho.load_state().get("docs", {}), **load_state()["docs"]}
    todo = [k for k in docs if raw.get(k, {}).get("v") != EXTRACT_VERSION]
    todo.sort(key=lambda k: docs[k].get("submitted") or "", reverse=True)   # 新しい書類から
    log(f"[fetch] 未読 {len(todo):,} 件（取得済み {len(raw):,}）")
    ok = ng = 0
    for k in todo:
        if time.time() > deadline:
            log("[fetch] 時間切れ。続きは次回")
            break
        try:
            x = extract(yuho.api(f"documents/{k}", type=1))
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
                      "status": "ok" if ok or not ng else "error", "message": f"ng={ng} left={len(todo) - ok - ng}"}, SLOG)


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan")
    s.add_argument("--minutes", type=float, default=30)
    s = sub.add_parser("fetch")
    s.add_argument("--minutes", type=float, default=150)
    a = ap.parse_args()
    {"scan": cmd_scan, "fetch": cmd_fetch}[a.cmd](a)


if __name__ == "__main__":
    main()
