"""国交省「建設分野のフィジカルAI活用推進コンソーシアム」の会員名簿を取り、法人番号に名寄せして貯める。

名簿は国交省のページ（下の PAGE）にある PDF。更新されると URL が変わるので、毎回ページからリンクを探す。
  python scripts/physical_ai.py members [--pdf 手元のPDF]   # build/company_master.parquet（Releases）と pdftotext（poppler）が要る

置き場所: public/data/physical_ai_members.json
  members の1件 = 会員1者（name, corp_no, machine_pt=建設機械PT, work_pt=人力作業支援PT, first_seen, last_seen）。
  名簿から消えても消さない（last_seen が古いまま残る）。人の名前は名簿に無く、持たない。
出典: 国土交通省（公共データ利用規約1.0）を加工して作成。
"""
from __future__ import annotations

import argparse
import html
import json
import re
import subprocess
import tempfile
import unicodedata
import urllib.parse
from pathlib import Path

from common import BUILD, PUBLIC, http_get, log, now_jst, write_source_log

PAGE = "https://www.mlit.go.jp/tec/constplan/sosei_constplan_tk_000036_00001.html"
OUT = PUBLIC / "data" / "physical_ai_members.json"
SLOG = "physical_ai_source_log.jsonl"
WORD = re.compile(r'<word xMin="([\d.]+)" yMin="([\d.]+)" xMax="([\d.]+)" yMax="[\d.]+">(.*?)</word>')


def find_pdf(page: str) -> tuple[str, str]:
    """ページから「会員名簿」の PDF の（URL, リンクの文字）"""
    hits = [(urllib.parse.urljoin(PAGE, u), html.unescape(re.sub(r"<[^>]+>", "", t)).strip())
            for u, t in re.findall(r'<a[^>]+href="([^"]+\.pdf)"[^>]*>(.*?)</a>', page, re.S) if "会員名簿" in t]
    if not hits:
        raise SystemExit("会員名簿へのリンクが見つからない（ページの作り替えの可能性）")
    return hits[-1]


def parse_bbox(doc: str) -> tuple[str | None, int | None, list[dict]]:
    """pdftotext -bbox の出力 → (名簿の日付, 会員の総数（非公表を含む）, 会員)。○ がどちらの列かは横の位置で決める"""
    rows: list[dict] = []
    asof = total = None
    for pg in doc.split("<page ")[1:]:
        words = [(float(x), float(y), html.unescape(t)) for x, y, _, t in WORD.findall(pg)]
        lines: list[tuple[float, list]] = []
        for x, y, t in sorted(words, key=lambda w: (w[1], w[0])):
            if lines and abs(lines[-1][0] - y) < 4:
                lines[-1][1].append((x, t))
            else:
                lines.append((y, [(x, t)]))
        for _, ws in lines:
            ws.sort()
            flat = unicodedata.normalize("NFKC", "".join(t for _, t in ws))
            if m := re.search(r"令和(\d+)年(\d+)月(\d+)日時点", flat):
                asof = f"{2018 + int(m[1])}-{int(m[2]):02d}-{int(m[3]):02d}"
            if m := re.search(r"非公表含め(\d+)者", flat):
                total = int(m[1])
            if not re.fullmatch(r"\d{1,4}", ws[0][1]) or ws[0][0] > 90 or len(ws) < 2:
                continue
            marks = [x for x, t in ws[1:] if t == "○"]
            name = " ".join(t for _, t in ws[1:] if t != "○").strip()
            rows.append({"no": int(ws[0][1]), "name": name, "machine_pt": any(x < 455 for x in marks), "work_pt": any(x >= 455 for x in marks)})
    return asof, total, rows


def key(s: str) -> str:
    return re.sub(r"[\s　]", "", unicodedata.normalize("NFKC", s)).replace("(株)", "株式会社").lower()


def match(rows: list[dict]) -> None:
    """社名が完全に一致し、存続しているのが全国で1社のとき（同名が複数なら、業界の辞書にある1社、
    上場の1社、建設関連の公的データにある1社の順で決まるとき）だけ法人番号を付ける。
    「株式会社ウエスコ岡山支社」のように支社が付くものは、付いたままでは当たらないので外して探す。"""
    import duckdb

    def forms(name: str) -> set[str]:
        """国税庁の表記は英数字・記号が全角。半角の登録もあるので両方で探す"""
        n = re.sub(r"[\s　]", "", unicodedata.normalize("NFKC", name))
        n = re.sub(r"(?<=.)(?:\([^)]*\)|[^社]{2,4}支[社店])$", "", n)
        return {n, "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in n)}

    con = duckdb.connect()
    con.execute("create temp table q(i integer, n varchar)")
    con.executemany("insert into q values (?, ?)", [(i, f.lower()) for i, r in enumerate(rows) for f in forms(r["name"])])
    got = con.execute(f"""
        select q.i, m.corp_no, coalesce(c.official, false), c.sec_code is not null
        from '{BUILD / "company_master.parquet"}' m
        join q on lower(replace(replace(m.name, ' ', ''), '　', '')) = q.n
        left join '{PUBLIC / "data" / "companies_construction.parquet"}' c on c.corp_no = m.corp_no
        where m.close_date is null""").fetchall()
    known = {c["corp_no"] for c in json.loads((PUBLIC / "data" / "ontology.json").read_text(encoding="utf-8"))["companies"]}
    by: dict[int, list[tuple]] = {}
    for i, corp, off, listed in got:
        by.setdefault(i, []).append((corp, corp in known, listed, off))
    for i, r in enumerate(rows):
        c = by.get(i, [])
        picks = [[x[0] for x in c]] + [[x[0] for x in c if x[k]] for k in (1, 2, 3)]
        r["corp_no"] = next((p[0] for p in picks if len(p) == 1), None)


def merge(old: dict, rows: list[dict], asof: str) -> list[dict]:
    prev = {key(m["name"]): m for m in old.get("members", [])}
    for r in rows:
        p = prev.pop(key(r["name"]), None)
        r["first_seen"] = p["first_seen"] if p else asof
        r["last_seen"] = asof
        r["corp_no"] = r.get("corp_no") or (p or {}).get("corp_no")
    return rows + list(prev.values())


def cmd_members(pdf: str | None) -> None:
    t0 = now_jst()
    log_row = {"source": "mlit_physical_ai_members", "url": PAGE, "started_at": t0}
    try:
        url = None
        if not pdf:
            url, _ = find_pdf(http_get(PAGE, timeout=60).decode("utf-8", "replace"))
        with tempfile.TemporaryDirectory() as d:
            p = Path(pdf) if pdf else Path(d) / "m.pdf"
            if not pdf:
                p.write_bytes(http_get(url, timeout=90))
            doc = subprocess.run(["pdftotext", "-bbox", str(p), "-"], capture_output=True, check=True).stdout.decode("utf-8", "replace")
        asof, total, rows = parse_bbox(doc)
        old = json.loads(OUT.read_text(encoding="utf-8")) if OUT.exists() else {}
        # 番号が1から続いていない・急に減ったときは読み違い。前の名簿を残す
        if not asof or [r["no"] for r in rows] != list(range(1, len(rows) + 1)) or len(rows) < 0.7 * (old.get("listed") or 100):
            raise ValueError(f"名簿の読み取りが怪しい（日付 {asof}・{len(rows)}者・前回 {old.get('listed')}者）。前の名簿を残す")
        if asof < (old.get("asof") or ""):
            raise ValueError(f"名簿の日付が前回より古い（{asof} < {old['asof']}）")
        match(rows)
        members = merge(old, rows, asof)
        out = {"_about": "国交省「建設分野のフィジカルAI活用推進コンソーシアム」の会員名簿。国土交通省の資料を加工して作成（scripts/physical_ai.py）",
               "asof": asof, "total": total, "listed": len(rows), "source": url or old.get("source"), "page": PAGE, "members": members}
        OUT.write_text(json.dumps(out, ensure_ascii=False, indent=0) + "\n", encoding="utf-8")
        n = sum(1 for r in rows if r["corp_no"])
        log(f"会員名簿 {asof}: 公表 {len(rows)}者（非公表を含め {total}者）・法人番号が付いた {n}者・建設機械PT {sum(r['machine_pt'] for r in rows)}・人力作業支援PT {sum(r['work_pt'] for r in rows)}")
        write_source_log({**log_row, "finished_at": now_jst(), "status": "ok", "rows": len(rows)}, SLOG)
    except Exception as e:
        write_source_log({**log_row, "finished_at": now_jst(), "status": "error", "message": str(e)[:300]}, SLOG)
        raise


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    s = ap.add_subparsers(dest="cmd", required=True).add_parser("members")
    s.add_argument("--pdf")
    cmd_members(ap.parse_args().pdf)
