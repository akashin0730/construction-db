"""画面の読み込みを軽くするためのファイルを作る（公開時に pages.yml が動かす。生成物はコミットしない）。

  public/data/pack/companies_core.bin.gz   会社の一覧のうち検索と一覧に要る列（社名・都道府県・市区町村・許可業種など）
  public/data/pack/companies_extra.bin.gz  あとから読む列（番地・ふりがな・指定日）
  public/data/pack/<表>/<00-99>.parquet    会社を開いたときだけ読む大きい表を、法人番号の下2桁で100個に分けたもの
  public/index.html の <script id="files">  データごとの中身のハッシュ。中身が変わらないファイルは端末に残したものを使う（public/store.js）

元の Parquet はそのまま残す（このスクリプトが失敗したとき・古いブラウザのときは画面がそちらを読む）。

  python scripts/pack_site.py
"""
import gzip
import hashlib
import json
import re
import shutil
import struct
from pathlib import Path

import duckdb

PUBLIC = Path(__file__).resolve().parent.parent / "public"
DATA = PUBLIC / "data"
PACK = DATA / "pack"
SHARDED = ["license_construction", "gbiz_profile_construction", "gbiz_patent_construction", "gbiz_procurement_construction", "keishin_list_construction"]


def text_col(values):
    """改行区切りの文字列。空は値なし。"""
    return "\n".join("" if v is None else re.sub(r"[\r\n]+", " ", str(v)) for v in values).encode()


def dict_col(values):
    """同じ値が多い列: 値の一覧 + 番号（下位バイトの並び・上位バイトの並び）。"""
    ids, names = {}, []
    idx = []
    for v in values:
        v = v or ""
        if v not in ids:
            ids[v] = len(names)
            names.append(v)
        idx.append(ids[v])
    assert len(names) < 65536
    return names, bytes(i & 255 for i in idx) + bytes(i >> 8 for i in idx)


def check_digit(body):
    """法人番号の先頭の1桁（検査用数字）。残り12桁から決まるので送らない。"""
    return 9 - sum(int(c) * (1 if i % 2 == 0 else 2) for i, c in enumerate(reversed(body))) % 9


def corp_col(values):
    """法人番号: 上6桁は値の一覧、下6桁は3バイト。"""
    for v in values:
        assert len(v) == 13 and int(v[0]) == check_digit(v[1:]), f"法人番号の形が違う: {v}"
    names, idx = dict_col([v[1:7] for v in values])
    low = [int(v[7:]) for v in values]
    return names, idx + bytes(x >> 16 for x in low) + bytes(x >> 8 & 255 for x in low) + bytes(x & 255 for x in low)


def write_pack(path, n, cols):
    """[ヘッダの長さ 4バイト][ヘッダ JSON][列の中身…] を gzip。ヘッダに列ごとの種類と長さ。"""
    head, body = [], []
    for name, kind, values in cols:
        entry = {"name": name, "type": kind}
        if kind == "text":
            data = text_col(values)
        else:
            entry["dict"], data = (corp_col if kind == "corp" else dict_col)(values)
        entry["len"] = len(data)
        head.append(entry)
        body.append(data)
    h = json.dumps({"n": n, "cols": head}, ensure_ascii=False, separators=(",", ":")).encode()
    path.write_bytes(gzip.compress(struct.pack("<I", len(h)) + h + b"".join(body), 9, mtime=0))
    print(f"{path.name}: {n:,}社 {path.stat().st_size / 1e6:.1f}MB")


def companies(con):
    cur = con.execute(f"""SELECT corp_no, name, pref_name, city_name, kind, segments, sec_code, official, kyoka_trades,
        capital_thousand_yen, street, furigana, assignment_date FROM '{DATA / "companies_construction.parquet"}'""")
    names = [d[0] for d in cur.description]
    c = dict(zip(names, zip(*cur.fetchall())))
    n = len(c["corp_no"])
    c["official"] = ["1" if v else "" for v in c["official"]]
    write_pack(PACK / "companies_core.bin.gz", n, [
        ("corp_no", "corp", c["corp_no"]), ("name", "text", c["name"]),
        *((k, "dict", c[k]) for k in ("pref_name", "city_name", "kind", "segments", "official")),
        ("sec_code", "text", c["sec_code"]), ("kyoka_trades", "text", c["kyoka_trades"]),
        ("capital_thousand_yen", "text", c["capital_thousand_yen"])])
    write_pack(PACK / "companies_extra.bin.gz", n, [
        ("street", "text", c["street"]), ("furigana", "text", c["furigana"]),
        ("assignment_date", "text", c["assignment_date"])])


def shards(con):
    done = []
    for name in SHARDED:
        src = DATA / f"{name}.parquet"
        if not src.exists():
            continue
        out = PACK / name
        out.mkdir()
        con.execute(f"CREATE OR REPLACE TEMP TABLE t AS SELECT *, right(corp_no, 2) AS _s, row_number() OVER () AS _n FROM '{src}'")
        for i in range(100):
            con.execute(f"COPY (SELECT * EXCLUDE (_s, _n) FROM t WHERE _s = '{i:02d}' ORDER BY _n) "
                        f"TO '{out / f'{i:02d}.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
        done.append(name + ".parquet")
    return done


def main():
    shutil.rmtree(PACK, ignore_errors=True)
    PACK.mkdir(parents=True)
    con = duckdb.connect()
    companies(con)
    sharded = shards(con)
    files = [*DATA.glob("*.parquet"), *DATA.glob("*.json"), *(DATA / "views").glob("*.json"), *PACK.glob("*.gz")]
    hashes = {p.relative_to(DATA).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()[:20] for p in sorted(files)}
    # 県・会社ごとに分けたもの（views_export.py・views_geo.py）は数が多いので、フォルダごとに1つの版にする
    dirs = {}
    for name in ("views", "geo"):
        h = hashlib.sha256()
        for p in sorted((DATA / name).rglob("*.json")):
            h.update(p.relative_to(DATA).as_posix().encode() + p.read_bytes())
        dirs[name] = h.hexdigest()[:12]
    index = PUBLIC / "index.html"
    html = index.read_text(encoding="utf-8")
    body = json.dumps({"hash": hashes, "sharded": sharded, "dirs": dirs}, separators=(",", ":"))
    new, k = re.subn(r'(<script type="application/json" id="files">).*?(</script>)', lambda m: m[1] + body + m[2], html, flags=re.S)
    assert k == 1, "index.html に <script id=files> が無い"
    index.write_text(new, encoding="utf-8")
    print(f"ハッシュ {len(hashes)}件・分割 {len(sharded)}表")


if __name__ == "__main__":
    main()
