"""国土交通省「ネガティブ情報等検索サイト」から、建設業者の監督処分と指名停止を集める。

  https://www.mlit.go.jp/nega-inf/  （建設業者 = 国交大臣・都道府県知事の監督処分 / 指名停止 = 国交省の各機関の指名停止）
  一覧ページ（1ページ10件）に 事業者名（法人番号）・所在地・処分日・処分した者・処分の種類 が出る。
  各行の「詳細・概要」ページに 根拠法令・処分の内容・処分の原因となった事実 が出る。

  python scripts/nega.py fetch [--minutes 60]
      一覧を全部見て、まだ持っていない行の詳細ページを取る（build/nega_state.json に追記。一度取った詳細は取り直さない）
  python scripts/nega.py publish
      画面用 public/data/sanction_construction.parquet と nega_stats.json を作る

方針: 法人番号のある事業者（会社）だけを載せる。個人事業者の処分は載せない。
確からしさ: 法人番号がサイトに出ているので A。処分は「その時点で公表された事実」で、のちの取消・訴訟の結果は反映しない。
出典: 国土交通省 ネガティブ情報等検索サイト（利用規約: 出典を書けば加工・転載可）。
"""
from __future__ import annotations

import argparse
import html as H
import json
import re
import sys
import time
import unicodedata
import urllib.parse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, http_get, log, now_jst, write_source_log  # noqa: E402

BASE = "https://www.mlit.go.jp/nega-inf/cgi-bin/search.cgi"
STATE = BUILD / "nega_state.json"
KINDS = {"kensetugyousya": "監督処分", "shimeiteishi": "指名停止"}


def dec(b: bytes) -> str:
    for e in ("utf-8", "cp932"):
        try:
            return b.decode(e)
        except UnicodeDecodeError:
            pass
    return b.decode("utf-8", "replace")


def text(s: str) -> str:
    return unicodedata.normalize("NFKC", re.sub(r"\s+", " ", H.unescape(re.sub(r"<br\s*/?>", "\n", re.sub(r"<[^>]+>", " ", s or ""))))).strip()


def ymd(s: str) -> str | None:
    m = re.search(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}-{int(m.group(3)):02d}" if m else None


def get(url: str) -> str:
    return dec(http_get(url, timeout=60, retries=3))


def list_rows(field: str, page_html: str) -> list[dict]:
    """一覧の表の行。列の並びは分野で違うので、見出し（th の class と文字）で読む。"""
    t = re.search(r"<table.*?</table>", page_html, re.S)
    if not t:
        return []
    rows = re.findall(r"<tr>(.*?)</tr>", t.group(0), re.S)
    heads = [text(h) for h in re.findall(r"<th[^>]*>(.*?)</th>", rows[0], re.S)] if rows else []
    out = []
    for r in rows[1:]:
        cells = re.findall(r"<td[^>]*>(.*?)</td>", r, re.S)
        if len(cells) != len(heads):
            continue
        row = {}
        for h, c in zip(heads, cells):
            if h.startswith("事業者名") or h.startswith("商号"):
                m = re.search(r"[（(](\d{13})[）)]", text(c))
                row["corp_no"] = m.group(1) if m else None
                row["name"] = text(re.sub(r"<span>.*?</span>", "", c, flags=re.S))
            elif "住所" in h or "所在地" in h:
                row["address"] = text(c)
            elif "年月日" in h:
                row["date"] = ymd(text(c))
            elif "行った者" in h:
                row["agency"] = text(c)
            elif "種類" in h or h == "処分の内容":
                row["action"] = text(c)
            elif "詳細" in h or h == "処分内容":
                m = re.search(r'href="(search\.cgi\?[^"]*?no=(\d+))"', c)
                if m:
                    row["no"] = m.group(2)
                    row["detail_url"] = urllib.parse.urljoin(BASE, H.unescape(m.group(1)))
                p = re.search(r'class="details" href="([^"]+)"', c)
                if p:
                    row["press_url"] = H.unescape(p.group(1))
        if row.get("no"):
            row["field"] = field
            out.append(row)
    return out


def detail(page_html: str) -> dict:
    """詳細ページの dt/dd（根拠法令・処分の内容・原因となった事実・許可番号・期間など）。"""
    d = {}
    for dt_, dd in re.findall(r'<dt class="title">(.*?)</dt>\s*<dd class="text">(.*?)</dd>', page_html, re.S):
        d[text(dt_)] = text(dd)[:3000]
    return d


def cmd_fetch(minutes: float) -> None:
    started = now_jst()
    deadline = time.time() + minutes * 60
    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"rows": {}}
    rows = st["rows"]
    new = 0
    for field in KINDS:
        first = get(f"{BASE}?jigyoubunya={field}&EID=search&page=1")
        m = re.search(r'href="(search\.cgi\?[^"]*?)page=(\d+)">最後へ', first)
        last = int(m.group(2)) if m else 1
        q = H.unescape(m.group(1)) if m else f"search.cgi?jigyoubunya={field}&EID=search&"
        log(f"[{field}] 一覧 {last} ページ")
        seen_known = 0
        for page in range(1, last + 1):
            html = first if page == 1 else get(urllib.parse.urljoin(BASE, f"{q}page={page}"))
            got = list_rows(field, html)
            if page == 1 and not got:
                log(f"[{field}] 一覧の表が読めない（様式が変わった？）")
            for r in got:
                key = f"{field}:{r['no']}"
                if key in rows:
                    seen_known += 1
                    continue
                rows[key] = {**r, "first_seen": started.date().isoformat()}
                new += 1
            # 新しい順に並ぶので、既知の行が3ページ続いたら残りは取得済み（初回・欠けがあるときは最後まで）
            if seen_known >= 30 and st.get("complete", {}).get(field):
                break
            time.sleep(1)
        else:
            st.setdefault("complete", {})[field] = True
    log(f"一覧から新しい行 {new} 件（合計 {len(rows)}）")
    todo = [k for k, r in rows.items() if "detail" not in r and r.get("corp_no")]
    todo.sort(key=lambda k: rows[k].get("date") or "", reverse=True)
    n = 0
    for k in todo:
        if time.time() > deadline:
            log(f"時間切れ。詳細の残り {len(todo) - n} 件は次回")
            break
        try:
            rows[k]["detail"] = detail(get(rows[k]["detail_url"]))
        except Exception as e:  # noqa: BLE001
            log(f"詳細 NG {k}: {e}")
            continue
        n += 1
        if n % 100 == 0:
            log(f"詳細 {n}/{len(todo)}")
            STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
        time.sleep(1)
    STATE.write_text(json.dumps(st, ensure_ascii=False), encoding="utf-8")
    log(f"詳細を取った {n} 件")
    write_source_log({"run_id": started.isoformat(), "source": "mlit_nega_inf", "url": BASE, "started_at": started,
                      "finished_at": now_jst(), "rows_in": new, "status": "ok", "message": f"details={n}"}, "nega_source_log.jsonl")


def period(d: dict, action: str) -> tuple[str | None, str | None]:
    """営業停止・指名停止の期間（「令和8年12月1日から…」「2026年12月1日～2027年1月31日」）。"""
    s = " ".join(v for k, v in d.items() if "期間" in k or "処分の内容" in k or "措置" in k)
    s = re.sub(r"\s+", "", s)
    # 「令和8年12月7日から同年12月29日まで」: 同年・同月を前の日付の年・月に置き換える
    s = re.sub(r"((?:令和|平成)(?:\d+|元)年|\d{4}年)(\d{1,2})月(\d{1,2})日(から|～|~|-|より)同年", lambda m: f"{m.group(1)}{m.group(2)}月{m.group(3)}日{m.group(4)}{m.group(1)}", s)
    s = re.sub(r"((?:令和|平成)(?:\d+|元)年|\d{4}年)(\d{1,2})月(\d{1,2})日(から|～|~|-|より)同月", lambda m: f"{m.group(1)}{m.group(2)}月{m.group(3)}日{m.group(4)}{m.group(1)}{m.group(2)}月", s)
    ds = re.findall(r"(\d{4})年(\d{1,2})月(\d{1,2})日", s)
    if not ds:
        wa = re.findall(r"令和\s*(\d+|元)年\s*(\d{1,2})月\s*(\d{1,2})日", s)
        ds = [(str(2018 + (1 if y == "元" else int(y))), mo, da) for y, mo, da in wa]
    ds = [f"{y}-{int(mo):02d}-{int(da):02d}" for y, mo, da in ds]
    if ("停止" in action) and len(ds) >= 2:
        return ds[0], ds[1]
    return (ds[0], None) if ("停止" in action and ds) else (None, None)


def cmd_publish() -> None:
    import duckdb

    st = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {"rows": {}}
    out = []
    for k, r in st["rows"].items():
        if not r.get("corp_no"):
            continue  # 個人事業者は載せない
        d = r.get("detail") or {}
        law = next((v for kk, v in d.items() if "根拠" in kk), None)
        cause = next((v for kk, v in d.items() if "原因" in kk or "理由" in kk or "事実" in kk), None)
        content = next((v for kk, v in d.items() if kk.startswith("処分の内容") or kk.startswith("措置")), None)
        p0, p1 = period(d, r.get("action") or "")
        out.append({"kind": KINDS[r["field"]], "no": int(r["no"]), "date": r.get("date"), "agency": r.get("agency"),
                    "corp_no": r["corp_no"], "name": r.get("name"), "address": r.get("address"), "action": r.get("action"),
                    "law": law, "cause": (cause or "")[:1200] or None, "content": (content or "")[:600] or None,
                    "period_from": p0, "period_to": p1, "permit": d.get("許可番号"),
                    "source_url": r.get("detail_url"), "press_url": r.get("press_url")})
    con = duckdb.connect()
    cols = {"kind": "VARCHAR", "no": "INTEGER", "date": "DATE", "agency": "VARCHAR", "corp_no": "VARCHAR", "name": "VARCHAR",
            "address": "VARCHAR", "action": "VARCHAR", "law": "VARCHAR", "cause": "VARCHAR", "content": "VARCHAR",
            "period_from": "DATE", "period_to": "DATE", "permit": "VARCHAR", "source_url": "VARCHAR", "press_url": "VARCHAR"}
    con.execute(f"CREATE TABLE s ({', '.join(f'{c} {t}' for c, t in cols.items())})")
    if out:
        con.executemany(f"INSERT INTO s VALUES ({','.join('?' * len(cols))})", [[r[c] for c in cols] for r in out])
    dst = PUBLIC / "data" / "sanction_construction.parquet"
    con.execute(f"COPY (SELECT * FROM s ORDER BY date DESC, kind, no) TO '{dst}' (FORMAT parquet, COMPRESSION zstd)")
    q = lambda s: con.execute(s).fetchall()  # noqa: E731
    stats = {"built_at": now_jst().isoformat(), "rows": len(out), "companies": q("SELECT count(DISTINCT corp_no) FROM s")[0][0],
             "by_kind_action": {f"{a}/{b}": n for a, b, n in q("SELECT kind, action, count(*) FROM s GROUP BY ALL ORDER BY 3 DESC")},
             "date_range": [str(x) for x in q("SELECT min(date), max(date) FROM s")[0]],
             "with_detail": q("SELECT count(*) FROM s WHERE law IS NOT NULL OR cause IS NOT NULL")[0][0],
             "skipped_individuals": sum(1 for r in st["rows"].values() if not r.get("corp_no")),
             "source": "国土交通省 ネガティブ情報等検索サイト https://www.mlit.go.jp/nega-inf/"}
    (PUBLIC / "data" / "nega_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    log(json.dumps(stats, ensure_ascii=False, indent=1))
    for r in q("SELECT kind, date, agency, name, action, period_from, period_to, left(cause, 80) FROM s ORDER BY date DESC LIMIT 8"):
        log(f"  {r}")


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch")
    f.add_argument("--minutes", type=float, default=60)
    sub.add_parser("publish")
    a = ap.parse_args()
    if a.cmd == "fetch":
        cmd_fetch(a.minutes)
    else:
        cmd_publish()


if __name__ == "__main__":
    main()
