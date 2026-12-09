#!/usr/bin/env python3
"""建設業許可（国土交通省「建設業者・宅建業者等企業情報検索システム」）→ 許可の履歴と法人番号への名寄せ

出典: 「建設業者・宅建業者等企業情報検索システム」（国土交通省） https://etsuran2.mlit.go.jp/TAKKEN/
  国土交通省ウェブサイトのコンテンツは公共データ利用規約（第1.0版）（https://www.mlit.go.jp/link.html）。
  出典と「加工して作成」を書けば再配布・商用利用ができる。検索システムの掲載は月2回更新。
  ※ 都道府県の許可業者名簿（東京都・大阪府など）は再配布禁止のものがあるので使わない。

使い方:
  python scripts/kyoka.py list            # 一覧（許可行政庁ごと48回）と業種（29業種×一般・特定）を取り、履歴に積む
  python scripts/kyoka.py detail --limit 4000   # 詳細（有効期間・資本金・ふりがな等）を古い順に少しずつ取る
  python scripts/kyoka.py match           # 法人番号に名寄せする（build/company_master.parquet が要る）

出力（build/）:
  kyoka_license_history.parquet  1行=1許可×有効期間（履歴型。変わったら新しい行、消えたら valid_to を入れる）
  kyoka_detail_history.parquet   詳細ページの読み取り結果（履歴型）
  kyoka_match.parquet            許可 → 法人番号 の対応と名寄せ方法（毎回作り直す導出データ）
  kyoka_raw/                     取得したそのままの記録（一覧のスナップショット、詳細ページの本文）。Releases に月ごとに置く

個人情報の扱い:
  代表者名は取らない。商号に法人の種類が無い許可（個人事業主）は、商号・番地・電話番号を持たず、
  都道府県・市区町村・業種・許可日だけを持つ。個人事業主の詳細ページは取らない。

アクセスの仕方:
  リクエストの間を既定2秒あけ、混み合いのページが返ったら10,20,40,80秒待って送り直す。
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import http.cookiejar
import json
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.request
from html import unescape
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, UA, log, now_jst, sha256_file, write_source_log  # noqa: E402

BASE = "https://etsuran2.mlit.go.jp/TAKKEN"
SOURCE = "mlit_etsuran"
LOG_FILE = "kyoka_source_log.jsonl"   # 企業マスタの更新と同時に動いても混ざらないよう別ファイル
RAW = BUILD / "kyoka_raw"
DISPLAY_MAX = 50000                   # 1回の検索で返る上限

PREFS = ["北海道", "青森県", "岩手県", "宮城県", "秋田県", "山形県", "福島県", "茨城県", "栃木県", "群馬県", "埼玉県",
         "千葉県", "東京都", "神奈川県", "新潟県", "富山県", "石川県", "福井県", "山梨県", "長野県", "岐阜県", "静岡県",
         "愛知県", "三重県", "滋賀県", "京都府", "大阪府", "兵庫県", "奈良県", "和歌山県", "鳥取県", "島根県", "岡山県",
         "広島県", "山口県", "徳島県", "香川県", "愛媛県", "高知県", "福岡県", "佐賀県", "長崎県", "熊本県", "大分県",
         "宮崎県", "鹿児島県", "沖縄県"]

# 建設業法 別表第一の29業種。(検索の業種コード, 略号, 業種名)。詳細ページの表もこの順
TRADES = [
    (1, "土", "土木工事業"), (2, "建", "建築工事業"), (3, "大", "大工工事業"), (4, "左", "左官工事業"),
    (5, "と", "とび・土工工事業"), (6, "石", "石工事業"), (7, "屋", "屋根工事業"), (8, "電", "電気工事業"),
    (9, "管", "管工事業"), (10, "タ", "タイル・れんが・ブロック工事業"), (11, "鋼", "鋼構造物工事業"),
    (12, "筋", "鉄筋工事業"), (13, "舗", "舗装工事業"), (14, "しゅ", "しゅんせつ工事業"), (15, "板", "板金工事業"),
    (16, "ガ", "ガラス工事業"), (17, "塗", "塗装工事業"), (18, "防", "防水工事業"), (19, "内", "内装仕上工事業"),
    (20, "機", "機械器具設置工事業"), (21, "絶", "熱絶縁工事業"), (22, "通", "電気通信工事業"), (23, "園", "造園工事業"),
    (24, "井", "さく井工事業"), (25, "具", "建具工事業"), (26, "水", "水道施設工事業"), (27, "消", "消防施設工事業"),
    (28, "清", "清掃施設工事業"), (29, "解", "解体工事業"),
]
GRADES = [(1, "一般"), (2, "特定")]

# 商号にこれが無ければ個人事業主とみなす（詳細ページを取れば「法人・個人区分」で確かめられる）
CORP_MARKERS = ["株式会社", "有限会社", "合同会社", "合資会社", "合名会社", "相互会社", "法人", "組合", "公社", "会社",
                "機構", "協会", "連合会", "事業団", "(株)", "(有)", "(同)", "(資)", "(名)", "(医)", "(社)", "(財)",
                "(一社)", "(一財)", "(公社)", "(公財)", "(企)", "(協)", "(事)", "(独)", "Co.", "Ltd", "LTD", "Inc", "INC",
                "Corp", "CORP", "K.K", "LLC", "GmbH", "S.A", "B.V"]
# 略記 → 登記上の表記（法人番号の商号に合わせる）
ABBREV = {"(株)": "株式会社", "(有)": "有限会社", "(同)": "合同会社", "(資)": "合資会社", "(名)": "合名会社",
          "(医)": "医療法人", "(一社)": "一般社団法人", "(一財)": "一般財団法人", "(公社)": "公益社団法人",
          "(公財)": "公益財団法人", "(企)": "企業組合", "(協)": "協同組合", "(独)": "独立行政法人",
          "(社)": "社団法人", "(財)": "財団法人", "(事)": "事業協同組合"}


# ---------------------------------------------------------------- 文字の正規化

def nk(s: str | None) -> str:
    """NFKC にして空白を詰める（表示用）。"""
    if not s:
        return ""
    return re.sub(r"\s+", " ", unicodedata.normalize("NFKC", s)).strip()


def name_key(s: str | None) -> str:
    """名寄せ用の商号キー: NFKC、空白除去、略記（(株)など）を登記の表記に、英字を大文字に。"""
    t = unicodedata.normalize("NFKC", s or "")
    t = re.sub(r"\s+", "", t)
    for a, b in ABBREV.items():
        t = t.replace(a, b)
    t = t.replace("‐", "-").replace("−", "-").replace("―", "-").replace("–", "-")
    return t.upper()


def is_individual(name: str) -> bool:
    t = nk(name)
    return not any(m in t for m in CORP_MARKERS)


def split_address(addr: str, cities: dict[str, list[str]]) -> tuple[str | None, str | None, str]:
    """所在地を (都道府県, 市区町村, 残り) に分ける。市区町村は法人番号マスタにある名前の最長一致。"""
    a = nk(addr).replace(" ", "")
    pref = next((p for p in PREFS if a.startswith(p)), None)
    if not pref:
        return None, None, a
    rest = a[len(pref):]
    city = next((c for c in cities.get(pref, []) if rest.startswith(c)), None)
    if city is None:
        m = re.match(r"(.+?郡.+?[町村]|.+?市.+?区|.+?[市区町村])", rest)
        city = m.group(1) if m else None
    return pref, city, rest[len(city):] if city else rest


def town_key(street: str | None) -> str:
    """番地より前の町名（「多賀町２－１０－７」「多賀町2丁目10番7号」→「多賀町」）。"""
    t = nk(street).replace(" ", "")
    t = re.sub(r"^(大字|字)", "", t)
    return re.split(r"[0-9]|[一二三四五六七八九十]+(?:丁目|番)", t)[0][:20]


def wareki(s: str) -> str | None:
    """'R08/09/01' や 'R08年09月01日' を ISO 日付に。"""
    m = re.search(r"([RHS])\s*(\d{1,2})\D+(\d{1,2})\D+(\d{1,2})", s or "")
    if not m:
        return None
    base = {"R": 2018, "H": 1988, "S": 1925}[m.group(1)]
    try:
        return dt.date(base + int(m.group(2)), int(m.group(3)), int(m.group(4))).isoformat()
    except ValueError:
        return None


# ---------------------------------------------------------------- 取得

class Etsuran:
    """検索システムへのアクセス。クッキーと前の検索のフォームを保つ。"""

    MARK = re.compile(r'id="resultCount"[^>]*value="(\d+)"')

    def __init__(self, interval: float = 2.0):
        self.interval = interval
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))
        self.opener.addheaders = [("User-Agent", UA), ("Referer", f"{BASE}/kensetuKensaku.do")]
        self.hidden: dict[str, str] = {}
        self.requests = 0

    def _open(self, url: str, form: dict | None) -> str:
        time.sleep(self.interval)
        self.requests += 1
        data = urllib.parse.urlencode(form, encoding="cp932").encode("ascii") if form is not None else None
        with self.opener.open(url, data=data, timeout=300) as r:
            return r.read().decode("cp932", "replace")

    def _retry(self, url: str, form: dict | None, ok) -> str:
        for i in range(5):
            try:
                body = self._open(url, form)
                if ok(body):
                    return body
                log(f"  検索結果でないページ（{i + 1}回目）: {re.sub(r'<[^>]+>|\\s+', ' ', body)[:120]}")
            except Exception as e:  # noqa: BLE001
                log(f"  失敗（{i + 1}回目）: {e}")
            time.sleep(10 * 2 ** i)
        raise RuntimeError(f"{url}: 応答が得られない {form}")

    def search(self, conditions: dict, disp: int = DISPLAY_MAX) -> tuple[int, str]:
        if self.requests == 0:
            self._open(f"{BASE}/kensetuKensaku.do?outPutKbn=1", None)   # 検索画面を開いてセッションを作る
        form = {"CMD": "search", "caller": "KS", "rdoSelect": "1", "rdoSelectJoken": "1", "rdoSelectSort": "1",
                "sortValue": "2", "comNameKanaOnly": "", "comNameKanjiOnly": "", "licenseNoFrom": "",
                "licenseNoTo": "", "keyWord": "", "dispCount": str(disp), "dispPage": "1",
                "licenseNoKbn": "", "kenCode": "", "choice": "", "gyosyu": "", "gyosyuType": ""} | conditions
        body = self._retry(f"{BASE}/kensetuKensaku.do", form, lambda b: self.MARK.search(b) is not None)
        self.hidden = dict(re.findall(r'<input[^>]*name="([^"]+)"[^>]*type="hidden"[^>]*value="([^"]*)"', body))
        return int(self.MARK.search(body).group(1)), body

    def detail(self, license_code: str) -> str:
        if not self.hidden:
            self.search({"licenseNoKbn": "00"}, disp=10)
        form = self.hidden | {"sv_licenseNo": license_code, "CMD": ""}
        return self._retry(f"{BASE}/ksGaiyo.do", form, lambda b: "re_summ" in b)


ROW = re.compile(r"<tr>\s*<td.*?</tr>", re.S)
CELL = re.compile(r"<td[^>]*>(.*?)</td>", re.S)
CODE = re.compile(r"js_ShowDetail\('(\d{8})'\)")


def cell_text(fragment: str) -> str:
    return nk(unescape(re.sub(r"<[^>]+>", " ", fragment)))


def parse_list(body: str, expected: int) -> list[dict]:
    out = []
    for row in ROW.findall(body):
        code = CODE.search(row)
        cells = [cell_text(c) for c in CELL.findall(row)]
        if code is None or len(cells) < 7:
            raise ValueError(f"一覧の行の形が想定と違う: {row[:300]!r}")
        _, authority, number, name, _rep, _office, address = cells[:7]   # 代表者名は使わない
        m = re.search(r"(\d+)", number)
        out.append({"license_code": code.group(1), "authority": authority,
                    "license_number": int(m.group(1)) if m else None, "name": name, "address": address})
    if len(out) != expected:
        raise RuntimeError(f"一覧の行数 {len(out)} が検索結果の件数 {expected} と合わない")
    return out


def authority_searches() -> list[dict]:
    return [{"licenseNoKbn": "00"}] + [{"licenseNoKbn": "01", "kenCode": f"{i:02d}"} for i in range(1, 48)]


def cmd_list(interval: float) -> None:
    import duckdb

    started = now_jst()
    today = started.date().isoformat()
    s = Etsuran(interval)
    rows: dict[str, dict] = {}
    for cond in authority_searches():
        n, body = s.search(cond)
        if n >= DISPLAY_MAX:
            raise RuntimeError(f"{cond}: {n} 件。{DISPLAY_MAX} 件を超えるので分けて検索する必要がある")
        for r in parse_list(body, n):
            rows[r["license_code"]] = r
        log(f"一覧 {cond}: {n:,} 件（累計 {len(rows):,}）")

    trades: dict[str, dict[int, int]] = {}
    for tcode, _abbr, tname in TRADES:
        for gcode, gname in GRADES:
            cond = {"gyosyu": str(tcode), "gyosyuType": str(gcode)}
            n, body = s.search(cond, disp=10)
            searches = [{}] if n < DISPLAY_MAX else authority_searches()
            got = 0
            for extra in searches:
                n2, body = s.search(cond | extra)
                for code in CODE.findall(body):
                    trades.setdefault(code, {})[tcode] = max(gcode, trades.get(code, {}).get(tcode, 0))
                got += n2
            log(f"業種 {tname} {gname}: {got:,} 件（検索 {len(searches)} 回）")

    cities = city_index()
    recs = []
    for code, r in rows.items():
        indiv = is_individual(r["name"])
        pref, city, rest = split_address(r["address"], cities)
        t = trades.get(code, {})
        recs.append({
            "license_code": code,
            "authority_code": code[:2],
            "license_kind": "大臣" if code.startswith("00") else "知事",
            "authority": r["authority"],
            "license_number": r["license_number"],
            "is_individual": indiv,
            "name": None if indiv else r["name"],
            "name_key": None if indiv else name_key(r["name"]),
            "pref_name": pref,
            "city_name": city,
            "address": None if indiv else nk(r["address"]),
            "town": None if indiv else town_key(rest),
            "trades": ",".join(f"{c:02d}:{g}" for c, g in sorted(t.items())),
            "trade_count": len(t),
            "has_tokutei": any(g == 2 for g in t.values()),
        })
    missing = sum(1 for r in recs if not r["trades"])
    log(f"許可 {len(recs):,} 件（個人 {sum(r['is_individual'] for r in recs):,}、業種なし {missing:,}）, "
        f"リクエスト {s.requests} 回, {now_jst() - started}")
    if missing > len(recs) * 0.02:
        raise RuntimeError(f"業種が取れていない許可が多すぎる（{missing}）。検索の形が変わった可能性")

    RAW.mkdir(parents=True, exist_ok=True)
    snap = RAW / f"kyoka_list_{started:%Y%m%d}.parquet"
    con = duckdb.connect()
    jl = BUILD / "kyoka_list.jsonl"
    jl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    con.execute(f"""COPY (SELECT *, '{SOURCE}_{started:%Y%m%d}' AS source, TIMESTAMP '{started:%Y-%m-%d %H:%M:%S}' AS fetched_at
                    FROM read_json('{jl}', format='newline_delimited') ORDER BY license_code)
                    TO '{snap}' (FORMAT parquet, COMPRESSION zstd)""")
    jl.unlink()
    new = merge_history(snap, BUILD / "kyoka_license_history.parquet", "license_code", today,
                        ["authority", "license_number", "is_individual", "name", "pref_name", "city_name",
                         "address", "trades"])
    write_source_log({"run_id": started.isoformat(), "source": f"{SOURCE}_list", "url": BASE, "started_at": started,
                      "finished_at": now_jst(), "rows_in": len(recs), "rows_new": new, "sha256": sha256_file(snap),
                      "status": "ok"}, LOG_FILE)


def merge_history(snapshot: Path, history: Path, key: str, today: str, attrs: list[str], full: bool = True) -> int:
    """スナップショットを履歴に積む。値が変わった行は古い行に valid_to を入れて新しい行を足す（上書きしない）。
    full=True のときは、スナップショットに無い（消えた）許可の行にも valid_to を入れる。"""
    import duckdb

    con = duckdb.connect()
    con.execute(f"CREATE TABLE s AS SELECT *, md5(concat_ws('|', {', '.join(f'coalesce(CAST({a} AS VARCHAR), chr(0))' for a in attrs)})) AS row_hash FROM '{snapshot}'")
    if history.exists():
        con.execute(f"CREATE TABLE h AS SELECT * FROM '{history}'")
    else:
        con.execute("CREATE TABLE h AS SELECT *, DATE '1900-01-01' AS valid_from, CAST(NULL AS DATE) AS valid_to FROM s LIMIT 0")
    con.execute(f"""CREATE TABLE changed AS SELECT s.* FROM s LEFT JOIN h ON h.{key} = s.{key} AND h.valid_to IS NULL
                    WHERE h.{key} IS NULL OR h.row_hash <> s.row_hash""")
    con.execute(f"""UPDATE h SET valid_to = DATE '{today}' WHERE valid_to IS NULL AND valid_from < DATE '{today}'
                    AND {key} IN (SELECT {key} FROM changed)""")
    if full:
        con.execute(f"""UPDATE h SET valid_to = DATE '{today}' WHERE valid_to IS NULL AND valid_from < DATE '{today}'
                        AND {key} NOT IN (SELECT {key} FROM s)""")
    # 同じ日に2回取り込んだときは、その日の行を置き換える
    con.execute(f"DELETE FROM h WHERE valid_from = DATE '{today}' AND {key} IN (SELECT {key} FROM changed)")
    con.execute(f"INSERT INTO h BY NAME SELECT *, DATE '{today}' AS valid_from, CAST(NULL AS DATE) AS valid_to FROM changed")
    n = con.execute("SELECT count(*) FROM changed").fetchone()[0]
    tmp = history.with_suffix(".tmp.parquet")
    con.execute(f"COPY (SELECT * FROM h ORDER BY {key}, valid_from) TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)")
    tmp.replace(history)
    log(f"{history.name}: 新規・変更 {n:,} 行")
    return n


# ---------------------------------------------------------------- 詳細ページ

def _th_td(html: str) -> dict[str, str]:
    out = {}
    for th, td in re.findall(r"<th[^>]*>(.*?)</th>\s*<td[^>]*>(.*?)</td>", html, re.S):
        out[cell_text(th).replace(" ", "")] = td
    return out


def parse_detail(html: str) -> dict:
    kv = _th_td(html)
    name_td = kv.get("商号又は名称", "")
    kana = re.search(r'<p class="phonetic">(.*?)</p>', name_td, re.S)
    name = cell_text(re.sub(r'<p class="phonetic">.*?</p>', "", name_td, flags=re.S))
    addr_parts = [cell_text(p) for p in re.split(r"<br\s*/?>", kv.get("主たる営業所の所在地", ""))]
    post = next((p.replace("〒", "") for p in addr_parts if p.startswith("〒")), None)
    addr = "".join(p for p in addr_parts if p and not p.startswith("〒"))
    kubun = cell_text(kv.get("法人・個人区分", ""))
    cap = re.sub(r"[^\d]", "", cell_text(kv.get("資本金額", "")))
    period = cell_text(kv.get("許可の有効期間", ""))
    pf = re.search(r"(.+?)から(.+?)まで", period)
    # 最初の「許可を受けた建設業の種類」表（上段は保有している全ての業種）
    t = re.search(r'<table class="re_summ_3">(.*?)</table>', html, re.S)
    trades = ""
    if t:
        rows = re.findall(r"<tr[^>]*>(.*?)</tr>", t.group(1), re.S)
        if len(rows) >= 2:
            vals = [cell_text(c) for c in CELL.findall(rows[1])]
            if len(vals) == len(TRADES):
                trades = ",".join(f"{c:02d}:{v}" for (c, _, _), v in zip(TRADES, vals) if v in ("1", "2"))
    dates = [wareki(d) for d in re.findall(r"gyousyu_submit\('([^']+)'\)", html)]
    return {
        "permit_label": cell_text(kv.get("許可番号", "")),
        "name": name, "furigana": cell_text(kana.group(1)) if kana else None,
        "post_code": post, "address": nk(addr), "phone": cell_text(kv.get("電話番号", "")) or None,
        "corp_or_individual": kubun or None,
        "capital_thousand_yen": int(cap) if cap else None,
        "side_business": cell_text(kv.get("建設業以外の兼業の有無", "")) or None,
        "permit_dates": ",".join(d for d in dates if d),
        "valid_from_permit": wareki(pf.group(1)) if pf else None,
        "expires_on": wareki(pf.group(2)) if pf else None,
        "permit_conditions": cell_text(kv.get("許可条件", "")) or None,
        "trades": trades,
    }


def sanitize_detail(html: str) -> str:
    """保存する本文: 画面の中身だけにし、代表者の氏名の行を落とす。"""
    i, j = html.find("<!-- input -->"), html.find("<!-- /contents -->")
    body = html[i:j] if i >= 0 and j > i else html
    return re.sub(r"<tr>\s*<th>代表者の氏名</th>.*?</tr>", "", body, flags=re.S)


def cmd_detail(limit: int, interval: float, max_minutes: float) -> None:
    import duckdb

    started = now_jst()
    today = started.date().isoformat()
    lic = BUILD / "kyoka_license_history.parquet"
    if not lic.exists():
        raise SystemExit("先に `kyoka.py list` を実行してください")
    det = BUILD / "kyoka_detail_history.parquet"
    con = duckdb.connect()
    last = f"(SELECT license_code, max(fetched_at) AS fa FROM '{det}' GROUP BY 1)" if det.exists() else \
        "(SELECT NULL::VARCHAR AS license_code, NULL::TIMESTAMP AS fa WHERE false)"
    # 順番: 詳細が無い → 一覧で変化があった → 詳細の取得が古い
    todo = [r[0] for r in con.execute(f"""
        SELECT l.license_code FROM '{lic}' l LEFT JOIN {last} d USING (license_code)
        WHERE l.valid_to IS NULL AND NOT l.is_individual
        ORDER BY (d.fa IS NOT NULL), (d.fa IS NOT NULL AND d.fa >= l.valid_from), d.fa, l.license_code
        LIMIT {int(limit)}""").fetchall()]
    log(f"詳細を取る: {len(todo):,} 件")
    s = Etsuran(interval)
    RAW.mkdir(parents=True, exist_ok=True)
    raw_path = RAW / f"kyoka_detail_{started:%Y%m%d}.jsonl.gz"
    recs = []
    fails = 0
    deadline = time.time() + max_minutes * 60
    with gzip.open(raw_path, "at", encoding="utf-8") as raw:
        for i, code in enumerate(todo):
            if time.time() > deadline:
                log(f"時間切れ: {i:,} 件で止める")
                break
            try:
                html = s.detail(code)
            except Exception as e:  # noqa: BLE001
                fails += 1
                log(f"{code}: {e}")
                if fails >= 20 and fails > len(recs):
                    raise RuntimeError("詳細の取得失敗が続くので止める") from e
                continue
            body = sanitize_detail(html)
            ts = now_jst()
            rec = parse_detail(body)
            if rec["permit_label"] == "":
                log(f"{code}: 詳細ページの形が想定と違う")
                continue
            if rec["corp_or_individual"] == "個人":   # 個人事業主は都道府県・市区町村・業種・日付だけ残す
                rec.update({"name": None, "furigana": None, "phone": None, "post_code": None,
                            "address": nk(rec["address"])[:8]})
            else:
                raw.write(json.dumps({"license_code": code, "fetched_at": ts.isoformat(), "html": body},
                                     ensure_ascii=False) + "\n")
            recs.append({"license_code": code, **rec, "source": f"{SOURCE}_detail_{started:%Y%m%d}",
                         "fetched_at": ts.strftime("%Y-%m-%d %H:%M:%S")})
            if (i + 1) % 200 == 0:
                log(f"  {i + 1:,} / {len(todo):,}")
    if not recs:
        raise RuntimeError("詳細が1件も取れなかった")
    jl = BUILD / "kyoka_detail.jsonl"
    jl.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in recs), encoding="utf-8")
    snap = BUILD / "kyoka_detail_snapshot.parquet"
    con.execute(f"""COPY (SELECT * REPLACE (CAST(fetched_at AS TIMESTAMP) AS fetched_at,
                                            CAST(capital_thousand_yen AS BIGINT) AS capital_thousand_yen)
                          FROM read_json('{jl}', format='newline_delimited', columns={{
                            license_code:'VARCHAR', permit_label:'VARCHAR', name:'VARCHAR', furigana:'VARCHAR',
                            post_code:'VARCHAR', address:'VARCHAR', phone:'VARCHAR', corp_or_individual:'VARCHAR',
                            capital_thousand_yen:'BIGINT', side_business:'VARCHAR', permit_dates:'VARCHAR',
                            valid_from_permit:'DATE', expires_on:'DATE', permit_conditions:'VARCHAR', trades:'VARCHAR',
                            source:'VARCHAR', fetched_at:'VARCHAR'}}))
                    TO '{snap}' (FORMAT parquet)""")
    jl.unlink()
    new = merge_history(snap, det, "license_code", today,
                        ["permit_label", "name", "furigana", "post_code", "address", "phone", "corp_or_individual",
                         "capital_thousand_yen", "side_business", "permit_dates", "expires_on", "permit_conditions",
                         "trades"], full=False)
    # 変わっていない行も「いつ確かめたか」が分かるよう、最新行の fetched_at を進める
    con.execute(f"CREATE TABLE h AS SELECT * FROM '{det}'")
    con.execute(f"""UPDATE h SET fetched_at = s.fetched_at, source = s.source FROM '{snap}' s
                    WHERE h.license_code = s.license_code AND h.valid_to IS NULL""")
    tmp = det.with_suffix(".tmp.parquet")
    con.execute(f"COPY (SELECT * FROM h ORDER BY license_code, valid_from) TO '{tmp}' (FORMAT parquet, COMPRESSION zstd)")
    tmp.replace(det)
    snap.unlink()
    log(f"詳細 {len(recs):,} 件（変化 {new:,}）, リクエスト {s.requests} 回, {now_jst() - started}")
    write_source_log({"run_id": started.isoformat(), "source": f"{SOURCE}_detail", "url": BASE, "started_at": started,
                      "finished_at": now_jst(), "rows_in": len(recs), "rows_new": new,
                      "sha256": sha256_file(raw_path), "status": "ok"}, LOG_FILE)


# ---------------------------------------------------------------- 名寄せ

def city_index() -> dict[str, list[str]]:
    """都道府県 → 市区町村名（長い順）。法人番号マスタから作る。無ければ空。"""
    import duckdb

    m = BUILD / "company_master.parquet"
    if not m.exists():
        return {}
    out: dict[str, list[str]] = {}
    for p, c in duckdb.connect().execute(
            f"SELECT DISTINCT pref_name, city_name FROM '{m}' WHERE city_name IS NOT NULL AND city_name <> ''").fetchall():
        out.setdefault(p, []).append(nk(c).replace(" ", ""))
    for v in out.values():
        v.sort(key=len, reverse=True)
    return out


MATCH_METHODS = """
名寄せの方法（kyoka_match.method）。許可の商号を正規化したキー（name_key）が法人番号の商号と一致する候補から、
次の点数がいちばん高い1社を選ぶ。最高点が複数社で並んだら決めない（corp_no は NULL、method='ambiguous'）。
  +32 存続している（閉鎖されていない）
  +16 郵便番号が一致（詳細ページを取った許可だけ）
  + 8 市区町村が一致
  + 4 町名（番地より前）も一致
  + 2 都道府県が一致
method は一致した要素をつないだもの（例: name+pref+city+town）。name だけの一致は全国で1社のときに限る。
"""


def cmd_match() -> None:
    import duckdb

    started = now_jst()
    lic = BUILD / "kyoka_license_history.parquet"
    master = BUILD / "company_master.parquet"
    if not lic.exists() or not master.exists():
        raise SystemExit("kyoka_license_history.parquet と company_master.parquet が要ります")
    det = BUILD / "kyoka_detail_history.parquet"
    con = duckdb.connect()
    con.create_function("name_key", name_key, ["VARCHAR"], "VARCHAR")
    con.create_function("town_key", town_key, ["VARCHAR"], "VARCHAR")
    con.create_function("nk", lambda s: nk(s).replace(" ", ""), ["VARCHAR"], "VARCHAR")
    post = f"(SELECT license_code, replace(post_code, '-', '') AS post FROM '{det}' WHERE valid_to IS NULL)" if det.exists() \
        else "(SELECT NULL::VARCHAR AS license_code, NULL::VARCHAR AS post WHERE false)"
    con.execute(f"""CREATE TABLE l AS SELECT l.license_code, l.name_key, l.pref_name, nk(l.city_name) AS city,
                           l.town, p.post FROM '{lic}' l LEFT JOIN {post} p USING (license_code)
                    WHERE l.valid_to IS NULL AND NOT l.is_individual AND l.name_key IS NOT NULL""")
    keys = con.execute("SELECT count(DISTINCT name_key) FROM l").fetchone()[0]
    log(f"名寄せ: 許可 {con.execute('SELECT count(*) FROM l').fetchone()[0]:,} 件, 商号キー {keys:,} 種類")
    con.execute(f"""CREATE TABLE c AS
        WITH m AS (SELECT * FROM '{master}' WHERE name IS NOT NULL)
        SELECT corp_no, name_key(name) AS name_key, pref_name, nk(city_name) AS city, town_key(street) AS town,
               replace(post_code, '-', '') AS post, close_date IS NULL AS open
        FROM m WHERE hihyoji IS DISTINCT FROM '1'""")
    con.execute("CREATE TABLE c2 AS SELECT * FROM c WHERE name_key IN (SELECT name_key FROM l)")
    con.execute("""CREATE TABLE cand AS
        SELECT l.license_code, c.corp_no,
               (CASE WHEN c.open THEN 32 ELSE 0 END) + (CASE WHEN l.post IS NOT NULL AND l.post = c.post THEN 16 ELSE 0 END)
             + (CASE WHEN l.city = c.city THEN 8 ELSE 0 END)
             + (CASE WHEN l.city = c.city AND l.town <> '' AND l.town = c.town THEN 4 ELSE 0 END)
             + (CASE WHEN l.pref_name = c.pref_name THEN 2 ELSE 0 END) AS score,
               count(*) OVER (PARTITION BY l.license_code) AS n_candidates
        FROM l JOIN c2 c USING (name_key)""")
    con.execute("CREATE TABLE cand2 AS SELECT *, max(score) OVER (PARTITION BY license_code) AS top FROM cand")
    con.execute("""CREATE TABLE best AS
        SELECT license_code, any_value(n_candidates) AS n_candidates, max(score) AS score,
               count(*) FILTER (WHERE score = top) AS n_top
        FROM cand2 GROUP BY license_code""")
    con.execute(f"""CREATE TABLE result AS
        SELECT b.license_code,
               CASE WHEN b.n_top = 1 AND (b.score % 32 > 0 OR b.n_candidates = 1) THEN c.corp_no END AS corp_no,
               CASE WHEN b.n_top > 1 THEN 'ambiguous'
                    WHEN b.score % 32 = 0 AND b.n_candidates > 1 THEN 'ambiguous'
                    ELSE concat_ws('+', 'name',
                        CASE WHEN b.score & 2 > 0 THEN 'pref' END, CASE WHEN b.score & 8 > 0 THEN 'city' END,
                        CASE WHEN b.score & 4 > 0 THEN 'town' END, CASE WHEN b.score & 16 > 0 THEN 'post' END,
                        CASE WHEN b.score < 32 THEN 'closed' END) END AS method,
               b.score, b.n_candidates, b.n_top
        FROM best b LEFT JOIN cand c ON c.license_code = b.license_code AND c.score = b.score AND b.n_top = 1""")
    con.execute(f"""COPY (
        SELECT l.license_code, r.corp_no, coalesce(r.method, 'no_candidate') AS method, r.score,
               coalesce(r.n_candidates, 0) AS n_candidates, '{SOURCE}_match' AS source,
               TIMESTAMP '{started:%Y-%m-%d %H:%M:%S}' AS matched_at
        FROM l LEFT JOIN result r USING (license_code) ORDER BY license_code)
        TO '{BUILD / "kyoka_match.parquet"}' (FORMAT parquet, COMPRESSION zstd)""")
    summary = con.execute(f"""SELECT method, count(*) FROM '{BUILD / "kyoka_match.parquet"}' GROUP BY 1 ORDER BY 2 DESC""").fetchall()
    total = sum(n for _, n in summary)
    matched = sum(n for m, n in summary if m not in ("ambiguous", "no_candidate"))
    log(f"名寄せ結果: {matched:,} / {total:,}（{matched / max(total, 1):.1%}）")
    for m, n in summary:
        log(f"  {m}: {n:,}")
    write_source_log({"run_id": started.isoformat(), "source": f"{SOURCE}_match", "url": None, "started_at": started,
                      "finished_at": now_jst(), "rows_in": total, "rows_new": matched, "status": "ok",
                      "message": json.dumps(dict(summary), ensure_ascii=False)}, LOG_FILE)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("list")
    p.add_argument("--interval", type=float, default=2.0)
    p = sub.add_parser("detail")
    p.add_argument("--limit", type=int, default=4000)
    p.add_argument("--interval", type=float, default=2.0)
    p.add_argument("--max-minutes", type=float, default=270)
    sub.add_parser("match")
    a = ap.parse_args(argv)
    BUILD.mkdir(parents=True, exist_ok=True)
    started = now_jst()
    try:
        if a.cmd == "list":
            cmd_list(a.interval)
        elif a.cmd == "detail":
            cmd_detail(a.limit, a.interval, a.max_minutes)
        else:
            cmd_match()
    except Exception as e:  # noqa: BLE001
        write_source_log({"run_id": started.isoformat(), "source": f"{SOURCE}_{a.cmd}", "url": BASE,
                          "started_at": started, "finished_at": now_jst(), "status": "error",
                          "message": str(e)[:500]}, LOG_FILE)
        raise


if __name__ == "__main__":
    main()
