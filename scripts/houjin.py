#!/usr/bin/env python3
"""国税庁 法人番号公表サイトの全件・差分データ → 企業マスタ（Parquet）

出典: 国税庁法人番号公表サイト https://www.houjin-bangou.nta.go.jp/
  全件: https://www.houjin-bangou.nta.go.jp/download/zenken/  （毎月末時点、CSV Unicode 全国 zip 約260MB）
  差分: https://www.houjin-bangou.nta.go.jp/download/sabun/   （毎営業日）
  利用規約: 公共データ利用規約（第1.0版）準拠、出典の記載で商用・再配布可。登録・アプリID 不要。

使い方:
  python scripts/houjin.py full                 # 全国の全件を取得して build/company_master.parquet を作り直す
  python scripts/houjin.py full --zip FILE.zip  # 手元の zip から作る（ダウンロードしない）
  python scripts/houjin.py diff                 # 直近の差分を取得して build/company_history.parquet に積む

CSV（Unicode 版、ヘッダーなし・30列）の列は COLUMNS の順。
同じ法人番号の新しい行が来たら、古い行の valid_to を埋めて新しい行を足す（上書きしない）。
"""
from __future__ import annotations

import argparse
import html
import http.cookiejar
import io
import re
import sys
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, UA, log, now_jst, sha256_file, write_source_log  # noqa: E402

BASE = "https://www.houjin-bangou.nta.go.jp"
TOKEN_NAME = "jp.go.nta.houjin_bangou.framework.web.common.CNSFWTokenProcessor.request.token"

COLUMNS = [
    "sequence_number", "corp_no", "process", "correct", "update_date", "change_date", "name",
    "name_image_id", "kind", "pref_name", "city_name", "street", "address_image_id", "pref_code",
    "city_code", "post_code", "address_outside", "address_outside_image_id", "close_date",
    "close_cause", "successor_corp_no", "change_cause", "assignment_date", "latest", "en_name",
    "en_pref_name", "en_city_name", "en_address_outside", "furigana", "hihyoji",
]


class Session:
    """クッキーを保つだけの小さな HTTP クライアント（ダウンロード画面のトークンに必要）。"""

    def __init__(self):
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.opener.addheaders = [("User-Agent", UA)]

    def get(self, url: str) -> str:
        with self.opener.open(url, timeout=120) as r:
            return r.read().decode("utf-8", "replace")

    def post_to_file(self, url: str, data: dict, out: Path) -> None:
        body = urllib.parse.urlencode(data).encode()
        with self.opener.open(urllib.request.Request(url, data=body), timeout=1800) as r, open(out, "wb") as f:
            ctype = r.headers.get("Content-Type", "")
            first = r.read(1 << 16)
            if b"PK" != first[:2]:
                raise RuntimeError(f"zip ではない応答（{ctype}）: {first[:300]!r}")
            f.write(first)
            while chunk := r.read(1 << 20):
                f.write(chunk)


def find_download(page: str, section_hint: str, region: str) -> tuple[str, list[str]]:
    """ダウンロード画面の HTML から、トークンと「CSV形式・Unicode」の対象ファイル番号を探す。

    画面の作りが変わったときに気づけるよう、見つからなければ候補を出して止める。
    """
    m = re.search(r'name="' + re.escape(TOKEN_NAME) + r'"\s+value="([^"]+)"', page) or \
        re.search(r'value="([^"]+)"\s+name="' + re.escape(TOKEN_NAME) + r'"', page)
    if not m:
        raise RuntimeError("トークンが見つからない。ダウンロード画面の作りが変わった可能性")
    token = html.unescape(m.group(1))
    start = page.find(f'id="{section_hint}"')
    if start < 0:
        m2 = re.search(r"<h2[^>]*>[^<]*CSV[^<]*Unicode", page)
        start = m2.start() if m2 else -1
    if start < 0:
        raise RuntimeError(f"「{section_hint}」の区画が見つからない")
    nxt = page.find("<h2", start + 1)
    block = page[start: nxt if nxt > 0 else len(page)]
    nos = []
    for row in re.findall(r"<tr.*?</tr>", block, flags=re.S):
        text = re.sub(r"<[^>]+>", " ", row)
        if region in text:
            nos += re.findall(r"doDownload\((\d+)\)", row)
    nos = list(dict.fromkeys(nos))  # 同じ番号が表の中に2回出る（PC用・スマホ用）
    if not nos:
        cand = re.findall(r"doDownload\((\d+)\)", block)[:10]
        i = block.find(region) if region else 0
        log("---- 画面の該当部分 ----\n" + block[max(0, i - 1500): i + 1500] + "\n----")
        raise RuntimeError(f"{region} のファイル番号が見つからない（区画内の候補: {cand}）")
    return token, nos


def download(kind: str, region: str, out_dir: Path) -> list[Path]:
    s = Session()
    url = f"{BASE}/download/{kind}/"
    page = s.get(url)
    token, nos = find_download(page, "csv-unicode", region)
    if kind == "sabun":
        nos = nos[:1]  # 画面の先頭が最新日の差分
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for no in nos:
        p = out_dir / f"{kind}_{no}.zip"
        log(f"download {kind} file {no} → {p}")
        s.post_to_file(f"{BASE}/download/{kind}/index.html",
                       {TOKEN_NAME: token, "event": "download", "selDlFileNo": no}, p)
        paths.append(p)
    return paths


def csv_members(zips: list[Path]) -> list[tuple[Path, str]]:
    out = []
    for z in zips:
        with zipfile.ZipFile(z) as zf:
            out += [(z, n) for n in zf.namelist() if n.lower().endswith(".csv")]
    return out


def to_parquet(zips: list[Path], out: Path, source: str) -> int:
    """zip 内の CSV を DuckDB で読み、型をそろえて Parquet に書く。"""
    import duckdb

    tmp = BUILD / "tmp_csv"
    tmp.mkdir(parents=True, exist_ok=True)
    files = []
    for z, name in csv_members(zips):
        p = tmp / Path(name).name
        with zipfile.ZipFile(z) as zf, zf.open(name) as src, open(p, "wb") as dst:
            while chunk := src.read(1 << 20):
                dst.write(chunk)
        files.append(str(p))
    if not files:
        raise RuntimeError("zip に CSV が入っていない")
    con = duckdb.connect()
    cols = ", ".join(f"'{c}': 'VARCHAR'" for c in COLUMNS)
    fetched = now_jst().isoformat()
    con.execute(f"""
        CREATE TABLE raw AS SELECT * FROM read_csv({files!r}, header=false, columns={{{cols}}},
            quote='"', escape='"', encoding='utf-8', strict_mode=false)
    """)
    con.execute(f"""
        COPY (
          SELECT corp_no, name, furigana, en_name, kind, pref_code, city_code, pref_name, city_name, street,
                 post_code,
                 TRY_CAST(assignment_date AS DATE) AS assignment_date,
                 TRY_CAST(change_date AS DATE) AS change_date,
                 TRY_CAST(close_date AS DATE) AS close_date,
                 NULLIF(close_cause, '') AS close_cause,
                 NULLIF(successor_corp_no, '') AS successor_corp_no,
                 process, TRY_CAST(update_date AS DATE) AS update_date, hihyoji,
                 '{source}' AS source, TIMESTAMP '{fetched[:19]}' AS fetched_at
          FROM raw
          WHERE latest = '1' OR latest IS NULL
          ORDER BY pref_code, city_code, corp_no
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd, ROW_GROUP_SIZE 200000)
    """)
    n = con.execute(f"SELECT count(*) FROM '{out}'").fetchone()[0]
    for f in files:
        Path(f).unlink()
    return n


def merge_history(diff_parquet: Path, history: Path, master: Path):
    """差分を履歴に積む。同じ法人番号の前の行は valid_to を埋める（消さない）。"""
    import duckdb

    con = duckdb.connect()
    if history.exists():
        con.execute(f"CREATE TABLE h AS SELECT * FROM '{history}'")
    else:
        con.execute(f"""CREATE TABLE h AS SELECT *, COALESCE(update_date, assignment_date) AS valid_from, CAST(NULL AS DATE) AS valid_to
                        FROM '{master}'""")
    con.execute(f"""CREATE TABLE d AS SELECT *, COALESCE(update_date, current_date) AS valid_from,
                    CAST(NULL AS DATE) AS valid_to FROM '{diff_parquet}'""")
    con.execute("""UPDATE h SET valid_to = d.valid_from FROM d
                   WHERE h.corp_no = d.corp_no AND h.valid_to IS NULL AND h.valid_from < d.valid_from""")
    con.execute("""INSERT INTO h SELECT d.* FROM d ANTI JOIN h
                   ON h.corp_no = d.corp_no AND h.valid_from = d.valid_from""")
    tmp = history.with_suffix(".tmp.parquet")
    con.execute(f"COPY h TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)")
    tmp.replace(history)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["full", "diff"])
    ap.add_argument("--zip", nargs="*", help="ダウンロードせず手元の zip を使う")
    ap.add_argument("--region", default="全国")
    a = ap.parse_args(argv)

    started = now_jst()
    BUILD.mkdir(parents=True, exist_ok=True)
    src = f"nta_{'zenken' if a.mode == 'full' else 'sabun'}_{started:%Y%m%d}"
    try:
        zips = [Path(z) for z in a.zip] if a.zip else download(
            "zenken" if a.mode == "full" else "sabun", a.region if a.mode == "full" else "", BUILD / "dl")
        if a.mode == "full":
            out = BUILD / "company_master.parquet"
            n = to_parquet(zips, out, src)
            hist = BUILD / "company_history.parquet"
            if hist.exists():  # 月次の全件も履歴に重ねる（変わった会社だけ新しい行になる）
                merge_history(out, hist, out)
        else:
            out = BUILD / "company_diff.parquet"
            n = to_parquet(zips, out, src)
            if (BUILD / "company_master.parquet").exists():
                merge_history(out, BUILD / "company_history.parquet", BUILD / "company_master.parquet")
        log(f"{out}: {n:,} 行")
        write_source_log({"run_id": started.isoformat(), "source": src, "url": BASE, "started_at": started,
                          "finished_at": now_jst(), "rows_in": n, "sha256": sha256_file(out), "status": "ok"})
    except Exception as e:  # noqa: BLE001
        write_source_log({"run_id": started.isoformat(), "source": src, "url": BASE, "started_at": started,
                          "finished_at": now_jst(), "status": "error", "message": str(e)[:500]})
        raise


if __name__ == "__main__":
    main()
