"""共通処理: 保存先・HTTP・取得ログ。"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"          # Git には入れない作業場所（.gitignore）
PUBLIC = ROOT / "public"        # GitHub Pages に載せる小さいファイル
UA = os.environ.get("CDB_USER_AGENT", "construction-db/0.1 (+https://github.com/akashin0730/construction-db)")

JST = dt.timezone(dt.timedelta(hours=9))


def now_jst() -> dt.datetime:
    return dt.datetime.now(JST).replace(microsecond=0)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def http_get(url: str, headers: dict | None = None, timeout: int = 120, retries: int = 3) -> bytes:
    h = {"User-Agent": UA}
    h.update(headers or {})
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == retries - 1:
                raise
            log(f"retry {i + 1}: {url}: {e}")
            time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


# 各社の発表のうち人事のお知らせ（見出しとリンクだけを使う。だれがどの職に就いたかは会社のページで見てもらう）
JINJI_TITLE = "人事異動|役員人事|役員等?の異動|代表取締役の異動|執行役員の異動|人事のお知らせ|人事について|役員体制|機構改革"
EDINET_PDF = "https://disclosure2dl.edinet-fsa.go.jp/searchdocument/pdf/{}.pdf"   # 有報そのもの（書類番号で開く）


def guard_docs(n: int, stats: Path, share: float = 0.9) -> None:
    """非公開の取得記録（キャッシュ）が消えて取り直している途中のときは、少ない件数で公開ファイルを上書きしない。

    前回の件数（stats の docs）の share に届かなければ、ここで終わる（次の実行が続きを取り、そろったら公開に進む）。
    """
    try:
        before = json.loads(stats.read_text(encoding="utf-8")).get("docs") or 0
    except (OSError, ValueError):
        return
    if n < before * share:
        raise SystemExit(f"取得済みの有報が {n:,} 件しかない（前回 {before:,} 件）。公開ファイルは前回のまま残す")


def write_source_log(entry: dict, file: str = "source_log.jsonl"):
    """build/source_log.jsonl（または別ワークフロー用の file）に1行追記する。DB 構築時に source_log テーブルへ入れる。"""
    BUILD.mkdir(parents=True, exist_ok=True)
    with open(BUILD / file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")


def fix_shifted_fy(con, table: str) -> int:
    """決算期を変えた会社（3月→12月など）で、後の年の有報の「過去5年」から来た行の期末がずれていることがある
    （例: 住友林業の 2017年3月期の数字が 2016-12-31 として入る）。通期（table は corp_no, period_end, metric,
    value, doc_id, filed_on を持つ通期だけの表）について、同じ会社の 6か月以内の別の期末に同じ値が2指標以上あり、
    その期末のほうが決算期の近くで出た書類なら、ずれた書類の行をそちらの期末へ移す（そちらに既にある指標は捨てる）。
    移した書類の組の数を返す。"""
    con.execute(f"""
        CREATE OR REPLACE TEMP TABLE _shift AS
        WITH g AS (
          SELECT corp_no, period_end, doc_id, min(filed_on - period_end) AS lag_days
          FROM {table} WHERE doc_id IS NOT NULL AND filed_on IS NOT NULL GROUP BY ALL),
        m AS (
          SELECT a.corp_no, a.period_end AS pe, a.doc_id, b.period_end AS to_pe, count(*) AS same
          FROM {table} a JOIN {table} b
            ON a.corp_no = b.corp_no AND a.metric = b.metric AND a.period_end <> b.period_end
           AND b.period_end BETWEEN a.period_end - INTERVAL 6 MONTH AND a.period_end + INTERVAL 6 MONTH
           AND a.value = b.value AND a.value <> 0
          WHERE a.doc_id IS NOT NULL
          GROUP BY ALL HAVING count(*) >= 2)
        SELECT m.corp_no, m.pe, m.doc_id, arg_max(m.to_pe, m.same) AS to_pe
        FROM m JOIN g ga ON ga.corp_no = m.corp_no AND ga.period_end = m.pe AND ga.doc_id = m.doc_id
        WHERE ga.lag_days > 365 AND EXISTS (
          SELECT 1 FROM g gb WHERE gb.corp_no = m.corp_no AND gb.period_end = m.to_pe AND gb.lag_days BETWEEN 0 AND 365)
        GROUP BY ALL
    """)
    n = con.execute("SELECT count(*) FROM _shift").fetchone()[0]
    if n:
        con.execute(f"""
            CREATE OR REPLACE TEMP TABLE _moved AS
            SELECT t.* REPLACE (s.to_pe AS period_end)
            FROM {table} t JOIN _shift s ON t.corp_no = s.corp_no AND t.period_end = s.pe AND t.doc_id = s.doc_id
            WHERE NOT EXISTS (SELECT 1 FROM {table} x WHERE x.corp_no = t.corp_no AND x.period_end = s.to_pe
                              AND x.metric = t.metric)
        """)
        con.execute(f"""DELETE FROM {table} t USING _shift s
                        WHERE t.corp_no = s.corp_no AND t.period_end = s.pe AND t.doc_id = s.doc_id""")
        con.execute(f"INSERT INTO {table} SELECT * FROM _moved")
    return n
