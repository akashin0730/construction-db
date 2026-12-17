"""Gビズインフォ（経済産業省）から、会社ごとの「国とのかかわり」を取り込む。

  python scripts/gbiz.py fetch [--kinds subsidy,commendation,...]   一括ダウンロード（ZIP）→ build/gbiz_raw/
  python scripts/gbiz.py merge                                       履歴に重ねる → build/gbiz_<kind>.parquet（全法人。Releases）
  python scripts/gbiz.py publish                                     建設関連の会社だけ → public/data/gbiz_*_construction.parquet

取り込むもの（Gビズインフォの「データダウンロード」。情報種別ごとに全法人分の CSV が毎日作り直される）
  subsidy        補助金（jGrants・各省）           毎日
  commendation   表彰（優良工事表彰・えるぼし など）  毎日
  certification  届出・認定（DX認定・経営力向上計画・競争参加資格 など） 毎日
  procurement    国の調達（GEPS・各省の契約）        毎日
  workplace      職場情報（女性管理職・育休・勤続年数。しょくばらぼ） 毎日
  basic          基本情報（従業員数・事業概要・URL・設立年月日・全省庁統一資格） 週1
  office         事業所（日本年金機構の適用事業所と被保険者数）     月1（元は半年ごと）
  patent         特許・意匠・商標（特許庁）          月1（元は年1回）
  財務（有報の要約）は EDINET から company-analysis で取っているので取らない。

取り方
  - 1つの種類につき1日1回だけダウンロードする（APIを会社ごとに何十万回も呼ばない）。種類の間は数秒あける。
  - トークンは Actions のシークレット GBIZINFO_TOKEN。ログに出さない。

劣化させない仕組み（履歴）
  - 行ごとに中身（社名・住所を除く列）のハッシュ row_key を作り、first_seen（初めて見た日）と last_seen（最後に見た日）を持つ。
  - 元から消えた行も消さない（last_seen が古いまま残る）。中身が変わった行は新しい行として増える。

利用条件: 政府標準利用規約（第2.0版。CC BY 4.0 互換）。出典「Gビズインフォ」（経済産業省）と、加工した旨を画面に書く。
  https://help.info.gbiz.go.jp/hc/ja/articles/4795140981406 / API・データダウンロード利用規約 https://help.info.gbiz.go.jp/hc/ja/articles/4999421139102
"""
from __future__ import annotations

import argparse
import datetime as dt
import http.cookiejar
import json
import os
import re
import shutil
import sys
import time
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, UA, log, now_jst, sha256_file, write_source_log  # noqa: E402

RAW = BUILD / "gbiz_raw"
DATA = PUBLIC / "data"
TOP = "https://info.gbiz.go.jp/hojin/DownloadTop"
DL = "https://info.gbiz.go.jp/hojin/Download"
SOURCE = "Gビズインフォ（経済産業省）"
SOURCE_URL = "https://info.gbiz.go.jp/"
COMMON = ["corp_no", "name", "address"]

# 種類 → (ダウンロードの名前, CSV の列（左から順に。見出しの数が合わなければ止める）)
KINDS: dict[str, tuple[str, list[str]]] = {
    "certification": ("TodokedeNinteijoho", COMMON + ["date", "title", "target", "category", "agency"]),
    "commendation": ("Hyoshojoho", COMMON + ["date", "title", "target", "category", "agency", "note"]),
    "subsidy": ("Hojokinjoho", COMMON + ["date", "title", "amount", "target", "agency"]),
    "procurement": ("Chotatsujoho", COMMON + ["date", "title", "amount", "agency", "note"]),
    "workplace": ("Shokubajoho", COMMON + [
        "tenure_scope", "tenure_male", "tenure_female", "tenure_regular", "avg_age", "overtime_hours",
        "female_ratio_scope", "female_ratio", "female_managers", "managers", "female_officers", "officers",
        "leave_eligible_male", "leave_eligible_female", "leave_taken_male", "leave_taken_female"]),
    "basic": ("Kihonjoho", ["corp_no", "name", "kana", "name_en", "close_date", "close_cause", "address", "postal_code",
                            "pref_name", "pref_code", "city_name", "city_code", "street", "kind", "process", "correct", "status",
                            "representative", "capital", "employees", "employees_male", "employees_female", "business_summary",
                            "url", "founded_year", "industry", "established", "qualification_grade", "qualification_items", "updated"]),
    "office": ("Jigyousyojoho", COMMON + ["office_name", "office_kana", "office_address", "office_address_kana", "insured", "lost_date"]),
    "patent": ("Tokkyojoho", COMMON + ["ip_type", "reg_no", "filed", "fi_code", "fi_name", "fterm_theme", "design_code", "design_name",
                                       "tm_class", "tm_class_name", "title", "url"]),
}
DAILY = ["subsidy", "commendation", "certification", "procurement", "workplace"]
# 履歴の鍵に使わない列（会社の名前・住所が変わっただけで別の行にしない）
NOT_KEY = {"name", "address", "kana", "name_en"}
PATENTS_SHOWN = 40


def kinds_for_today(today: dt.date) -> list[str]:
    ks = list(DAILY)
    if today.weekday() == 6:      # 日曜
        ks.append("basic")
    if today.day == 2:            # 毎月2日
        ks += ["office", "patent"]
    # Releases にまだ履歴が無い種類（初回）は曜日・日付に関係なく取る。build/release_assets.txt はワークフローが作る
    assets = BUILD / "release_assets.txt"
    if assets.exists():
        have = set(assets.read_text(encoding="utf-8").split())
        ks += [k for k in KINDS if k not in ks and f"gbiz_{k}.parquet" not in have]
    return ks


# ---------------------------------------------------------------- fetch
def fetch(kinds: list[str]) -> int:
    token = os.environ.get("GBIZINFO_TOKEN", "")
    if not token:
        log("GBIZINFO_TOKEN がありません（Actions のシークレットに入れてください）")
        return 2
    RAW.mkdir(parents=True, exist_ok=True)
    op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
    op.open(urllib.request.Request(TOP, headers={"User-Agent": UA}), timeout=60).read()
    bad = 0
    for k in kinds:
        name, _ = KINDS[k]
        form = {"downtype": "zip", "downfile": name, "meta": "", "downenc": "UTF-8", "isZip": "on", "apiToken": token}
        started = now_jst()
        p = RAW / f"{k}.zip"
        for i in range(3):
            try:
                with op.open(urllib.request.Request(DL, data=urllib.parse.urlencode(form).encode(), headers={"User-Agent": UA}), timeout=1800) as r, open(p, "wb") as w:
                    shutil.copyfileobj(r, w, 1 << 20)
                if not zipfile.is_zipfile(p):
                    head = p.read_bytes()[:300].decode("utf-8", "replace")
                    head = re.sub(r"<[^>]+>|\s+", " ", head)[:200]
                    raise RuntimeError(f"ZIP ではない応答（トークンが無効かもしれません）: {head}")
                break
            except Exception as e:  # noqa: BLE001
                log(f"{k}: {e}")
                if i == 2:
                    bad += 1
                    write_source_log({"run_id": started.isoformat(), "source": f"gbiz:{k}", "url": DL, "started_at": started.isoformat(),
                                      "finished_at": now_jst().isoformat(), "rows_in": 0, "sha256": None, "status": "error", "message": str(e)[:300]},
                                     "gbiz_source_log.jsonl")
                    p.unlink(missing_ok=True)
                time.sleep(30 * (i + 1))
        if p.exists():
            log(f"{k}: {p.stat().st_size:,} bytes")
            write_source_log({"run_id": started.isoformat(), "source": f"gbiz:{k}", "url": f"{DL}?downfile={name}", "started_at": started.isoformat(),
                              "finished_at": now_jst().isoformat(), "rows_in": None, "sha256": sha256_file(p), "status": "ok", "message": None},
                             "gbiz_source_log.jsonl")
        time.sleep(5)
    return 1 if bad == len(kinds) else 0


# ---------------------------------------------------------------- merge
def merge() -> int:
    import duckdb

    today = now_jst().date().isoformat()
    con = duckdb.connect()
    con.execute("SET preserve_insertion_order = false")
    done = {}
    for k, (_, cols) in KINDS.items():
        z = RAW / f"{k}.zip"
        if not z.exists():
            continue
        tmp = RAW / k
        shutil.rmtree(tmp, ignore_errors=True)
        with zipfile.ZipFile(z) as zf:
            members = [m for m in zf.namelist() if m.lower().endswith(".csv")]
            zf.extractall(tmp, members)
        csvs = sorted(str(tmp / m) for m in members)
        hdr = con.execute(f"SELECT * FROM read_csv({csvs!r}, header=true, all_varchar=true, sample_size=1000) LIMIT 0").description
        if len(hdr) != len(cols):
            log(f"{k}: 列の数が変わりました（{len(hdr)} 列）。見出し: {[h[0] for h in hdr]}")
            return 1
        sel = ", ".join(f'NULLIF(TRIM("{h[0]}"), \'\') AS {c}' for h, c in zip(hdr, cols))
        keycols = [c for c in cols if c not in NOT_KEY]
        con.execute(f"""CREATE OR REPLACE TABLE today AS
            SELECT DISTINCT ON (row_key) *
            FROM (SELECT *, md5(concat_ws('|', {', '.join(f"coalesce({c}, '')" for c in keycols)})) AS row_key
                  FROM (SELECT {sel} FROM read_csv({csvs!r}, header=true, all_varchar=true, quote='"', escape='"', parallel=true)))""")
        n = con.execute("SELECT count(*) FROM today").fetchone()[0]
        out = BUILD / f"gbiz_{k}.parquet"
        if out.exists():
            con.execute(f"""CREATE OR REPLACE TABLE merged AS
                SELECT t.* EXCLUDE (row_key), t.row_key, coalesce(o.first_seen, DATE '{today}') first_seen, DATE '{today}' last_seen
                FROM today t LEFT JOIN '{out}' o USING (row_key)
                UNION ALL BY NAME
                SELECT o.* FROM '{out}' o ANTI JOIN today t USING (row_key)""")
        else:
            con.execute(f"CREATE OR REPLACE TABLE merged AS SELECT *, DATE '{today}' first_seen, DATE '{today}' last_seen FROM today")
        con.execute(f"COPY (SELECT * FROM merged ORDER BY corp_no) TO '{out}.tmp' (FORMAT parquet, COMPRESSION zstd)")
        os.replace(f"{out}.tmp", out)
        tot, gone = con.execute(f"SELECT count(*), count(*) FILTER (WHERE last_seen < DATE '{today}') FROM merged").fetchone()
        new = con.execute(f"SELECT count(*) FILTER (WHERE first_seen = DATE '{today}') FROM merged").fetchone()[0]
        done[k] = {"rows_today": n, "rows_history": tot, "new_today": new, "gone": gone}
        log(f"{k}: 今日 {n:,} 行 / 履歴 {tot:,} 行（今日はじめて {new:,}・元から消えた {gone:,}）→ {out.name} {out.stat().st_size:,} bytes")
        shutil.rmtree(tmp, ignore_errors=True)
    (BUILD / "gbiz_merge.json").write_text(json.dumps(done, ensure_ascii=False, indent=1), encoding="utf-8")
    return 0


# ---------------------------------------------------------------- publish
def publish() -> int:
    """建設関連の会社（companies_construction.parquet）の分だけを画面用に。履歴ファイルが無い種類は前回のまま。"""
    import duckdb

    con = duckdb.connect()
    comp = DATA / "companies_construction.parquet"
    con.execute(f"CREATE TABLE cc AS SELECT corp_no FROM '{comp}'")
    src = lambda k: BUILD / f"gbiz_{k}.parquet"  # noqa: E731
    have = lambda k: src(k).exists()  # noqa: E731
    stats_p = DATA / "gbiz_stats.json"
    stats = json.loads(stats_p.read_text(encoding="utf-8")) if stats_p.exists() else {}
    stats.setdefault("kinds", {})
    amt = "TRY_CAST(replace(amount, ',', '') AS DOUBLE)"
    d = lambda c: f"TRY_CAST(left({c}, 10) AS DATE)"  # noqa: E731
    # 1件ずつの出来事（補助金・表彰・届出認定・調達）
    queries = {
        "subsidy": f"SELECT corp_no, {d('date')} date, title, {amt} amount, target, agency, last_seen < max(last_seen) OVER () AS gone FROM '{src('subsidy')}'",
        "commendation": f"SELECT corp_no, {d('date')} date, title, target, category, agency, note, last_seen < max(last_seen) OVER () AS gone FROM '{src('commendation')}'",
        "certification": f"SELECT corp_no, {d('date')} date, title, target, category, agency, last_seen < max(last_seen) OVER () AS gone FROM '{src('certification')}'",
        "procurement": f"SELECT corp_no, {d('date')} date, title, {amt} amount, agency, note, last_seen < max(last_seen) OVER () AS gone FROM '{src('procurement')}'",
    }
    for k, q in queries.items():
        if not have(k):
            continue
        out = DATA / f"gbiz_{k}_construction.parquet"
        con.execute(f"""COPY (SELECT x.* FROM ({q}) x SEMI JOIN cc USING (corp_no) ORDER BY corp_no, date DESC NULLS LAST, title)
                        TO '{out}' (FORMAT parquet, COMPRESSION zstd)""")
        n, c = con.execute(f"SELECT count(*), count(DISTINCT corp_no) FROM '{out}'").fetchone()
        stats["kinds"][k] = {"rows": n, "companies": c, "all_rows": con.execute(f"SELECT count(*) FROM '{src(k)}'").fetchone()[0], "updated": now_jst().isoformat()}
        log(f"{out.name}: {n:,} 行・{c:,} 社（{out.stat().st_size:,} bytes）")
    # 特許・意匠・商標: 1件の権利 = 1行（分類の行をまとめる）。画面には種類ごとに新しい40件まで、件数は横顔（profile）に全部
    if have("patent"):
        out = DATA / "gbiz_patent_construction.parquet"
        con.execute(f"""CREATE TABLE pat AS
            SELECT corp_no, ip_type, reg_no, {d('any_value(filed)')} filed, any_value(title) title,
                   string_agg(DISTINCT coalesce(fi_name, design_name, tm_class_name), '・') field, any_value(url) url
            FROM '{src('patent')}' p SEMI JOIN cc USING (corp_no) GROUP BY corp_no, ip_type, reg_no""")
        con.execute(f"""COPY (SELECT * EXCLUDE (rn) FROM (SELECT *, row_number() OVER (PARTITION BY corp_no, ip_type ORDER BY filed DESC NULLS LAST, reg_no DESC) rn FROM pat)
                        WHERE rn <= {PATENTS_SHOWN} ORDER BY corp_no, filed DESC NULLS LAST) TO '{out}' (FORMAT parquet, COMPRESSION zstd)""")
        con.execute("""CREATE TABLE pc AS SELECT corp_no, count(*) FILTER (WHERE ip_type = '特許') patents, count(*) FILTER (WHERE ip_type = '意匠') designs,
                       count(*) FILTER (WHERE ip_type = '商標') trademarks, max(filed) FILTER (WHERE ip_type = '特許') last_patent_filed FROM pat GROUP BY corp_no""")
        n, c = con.execute("SELECT count(*), count(DISTINCT corp_no) FROM pat").fetchone()
        by = dict(con.execute("SELECT ip_type, count(*) FROM pat GROUP BY 1").fetchall())
        stats["kinds"]["patent"] = {"rows": n, "companies": c, "by_type": by, "shown_per_type": PATENTS_SHOWN, "updated": now_jst().isoformat()}
        log(f"{out.name}: {n:,} 件・{c:,} 社（画面には種類ごとに{PATENTS_SHOWN}件まで。{out.stat().st_size:,} bytes）{by}")
    # 会社の横顔: 基本情報（いちばん新しい行）＋職場情報＋事業所（被保険者数の合計・事業所の数）
    if have("basic") or have("workplace") or have("office"):
        out = DATA / "gbiz_profile_construction.parquet"
        prev = out if out.exists() else None
        con.execute("CREATE TABLE prof (corp_no VARCHAR)")
        cols = []
        if have("basic"):
            con.execute(f"""CREATE TABLE b AS SELECT corp_no, arg_max(COLUMNS(* EXCLUDE (corp_no)), last_seen) FROM (
                SELECT corp_no, TRY_CAST(employees AS BIGINT) employees, TRY_CAST(employees_male AS BIGINT) employees_male,
                       TRY_CAST(employees_female AS BIGINT) employees_female, business_summary, url, founded_year,
                       {d('established')} established, qualification_grade, qualification_items, industry, representative, last_seen
                FROM '{src('basic')}' SEMI JOIN cc USING (corp_no)) GROUP BY corp_no""")
            cols.append("b")
        if have("workplace"):
            con.execute(f"""CREATE TABLE w AS SELECT corp_no, arg_max(COLUMNS(* EXCLUDE (corp_no)), last_seen) FROM (
                SELECT corp_no, TRY_CAST(tenure_regular AS DOUBLE) tenure_regular, TRY_CAST(tenure_male AS DOUBLE) tenure_male,
                       TRY_CAST(tenure_female AS DOUBLE) tenure_female, TRY_CAST(avg_age AS DOUBLE) wp_avg_age,
                       TRY_CAST(overtime_hours AS DOUBLE) overtime_hours, TRY_CAST(female_ratio AS DOUBLE) female_ratio,
                       TRY_CAST(female_managers AS BIGINT) female_managers, TRY_CAST(managers AS BIGINT) managers,
                       TRY_CAST(female_officers AS BIGINT) female_officers, TRY_CAST(officers AS BIGINT) officers,
                       TRY_CAST(leave_eligible_male AS BIGINT) leave_eligible_male, TRY_CAST(leave_taken_male AS BIGINT) leave_taken_male,
                       TRY_CAST(leave_eligible_female AS BIGINT) leave_eligible_female, TRY_CAST(leave_taken_female AS BIGINT) leave_taken_female,
                       last_seen
                FROM '{src('workplace')}' SEMI JOIN cc USING (corp_no)) GROUP BY corp_no""")
            cols.append("w")
        if have("office"):
            # いちばん新しいダウンロードに載っている事業所だけ数える（全喪＝社会保険の適用をやめた事業所は除く）
            con.execute(f"""CREATE TABLE o AS SELECT corp_no, count(*) offices, sum(TRY_CAST(insured AS BIGINT)) insured
                FROM '{src('office')}' SEMI JOIN cc USING (corp_no)
                WHERE last_seen = (SELECT max(last_seen) FROM '{src('office')}') AND lost_date IS NULL GROUP BY corp_no""")
            cols.append("o")
        if have("patent"):
            cols.append("pc")
        # 今回取らなかった種類の列は前回のファイルから引き継ぐ
        groups = {"b": ["employees", "employees_male", "employees_female", "business_summary", "url", "founded_year", "established",
                        "qualification_grade", "qualification_items", "industry", "representative"],
                  "w": ["tenure_regular", "tenure_male", "tenure_female", "wp_avg_age", "overtime_hours", "female_ratio", "female_managers",
                        "managers", "female_officers", "officers", "leave_eligible_male", "leave_taken_male", "leave_eligible_female", "leave_taken_female"],
                  "o": ["offices", "insured"],
                  "pc": ["patents", "designs", "trademarks", "last_patent_filed"]}
        prev_cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{prev}'").fetchall()} if prev else set()
        for g in groups:
            if g not in cols and prev and set(groups[g]) <= prev_cols:
                con.execute(f"CREATE TABLE {g} AS SELECT corp_no, {', '.join(groups[g])} FROM '{prev}'")
                cols.append(g)
        ids = " UNION ".join(f"SELECT corp_no FROM {g}" for g in cols)
        sel = ", ".join(f"{g}.{c}" for g in cols for c in groups[g])
        joins = " ".join(f"LEFT JOIN {g} USING (corp_no)" for g in cols)
        # 何か1つでも値がある会社だけ（基本情報には全法人の行があり、ほとんどが空）
        some = " OR ".join(f"{g}.{c} IS NOT NULL" for g in cols for c in groups[g])
        con.execute(f"COPY (SELECT ids.corp_no, {sel} FROM ({ids}) ids {joins} WHERE {some} ORDER BY corp_no) TO '{out}.tmp' (FORMAT parquet, COMPRESSION zstd)")
        os.replace(f"{out}.tmp", out)
        n = con.execute(f"SELECT count(*) FROM '{out}'").fetchone()[0]
        stats["kinds"]["profile"] = {"rows": n, "parts": cols, "updated": now_jst().isoformat()}
        log(f"{out.name}: {n:,} 社（{out.stat().st_size:,} bytes）")
    stats["updated"] = now_jst().isoformat()
    stats["source"] = SOURCE
    stats["source_url"] = SOURCE_URL
    stats["license"] = "政府標準利用規約（第2.0版）。「Gビズインフォ」（経済産業省）のデータを加工して作成"
    stats_p.write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["fetch", "merge", "publish"])
    ap.add_argument("--kinds", help="カンマ区切り（auto = 曜日・日付で決める。all = 全部）", default="auto")
    a = ap.parse_args()
    if a.cmd == "fetch":
        ks = list(KINDS) if a.kinds == "all" else kinds_for_today(now_jst().date()) if a.kinds == "auto" else a.kinds.split(",")
        log(f"取る種類: {ks}")
        return fetch(ks)
    if a.cmd == "merge":
        return merge()
    return publish()


if __name__ == "__main__":
    sys.exit(main())
