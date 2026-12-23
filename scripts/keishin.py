"""経審（経営事項審査）の点数を、公共工事の有資格業者名簿から会社ごとに集める。

取得元は scripts/keishin_sources.json。国の地方整備局などの「有資格業者索引名簿（工事）」には、会社（法人番号つき）ごと・工事の種類ごとに
等級・順位・総合点数・経営事項評価点数・技術評価点数が載る。福岡県の名簿には客観点数・主観点数・総合点数が載る。

  python scripts/keishin.py fetch [--minutes 40] [--only ktr] [--refetch]
      変わった名簿だけ取る（build/keishin_raw/、build/keishin_state.json）
  python scripts/keishin.py parse [--only ktr]
      名簿ごとに読み取り、履歴の表 build/keishin.parquet に足す（値が変わったら新しい行。消えた行も残す）
  python scripts/keishin.py publish
      画面用 public/data/keishin_construction.parquet（会社×工事の種類で代表の1行。順位・比較・検索用）、
      keishin_list_construction.parquet（名簿ごとの全部の行。企業カード用）、keishin_stats.json
  python scripts/keishin.py check <社名か法人番号>

点数の列: score = 経審の点数（国は「経営事項評価点数」、福岡県は「客観点数」）/ tech = 発注者が足す点（技術評価点数・主観点数）/ total = 合計。
total = score + tech にならない行・列の数が合わない行は読み取り違いとみなして捨て、割合が高い名簿は丸ごと使わない（前回の値を残す）。
個人情報: 名簿の代表者名・住所・電話は持たない。法人番号に結べない会社（個人事業主・共同企業体など）は件数だけ数える。
"""
from __future__ import annotations

import argparse
import datetime as dt
import email.utils
import hashlib
import html
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, ROOT, UA, log, now_jst, write_source_log  # noqa: E402
from ontology import LEGAL_WORDS, houjin_key  # noqa: E402

SOURCES = ROOT / "scripts" / "keishin_sources.json"
RAW = BUILD / "keishin_raw"
STATE = BUILD / "keishin_state.json"
TABLE = BUILD / "keishin.parquet"
KNOWN = BUILD / "keishin_known.parquet"  # 法人番号つきの名簿から: 社名・住所 → 法人番号（ほかの名簿の名寄せに使う）
DATA = PUBLIC / "data"
RECHECK_DAYS = 28   # ページに分かれた名簿（1局 約250ページ）は、更新日付が変わっていてもこの日数は取り直さない
MAX_BAD = 0.02      # 読み取り違いがこの割合を超えた名簿は使わない

# 国の名簿の工事の種類: (見出しに出る字, 画面での名前, 建設業許可の業種の略号)。PDF はこの並びで22列
MLIT = [
    ("一般土木", "一般土木工事", "土"), ("アスファルト", "アスファルト舗装工事", "舗"), ("鋼橋上部", "鋼橋上部工事", "鋼"), ("造園", "造園工事", "園"),
    ("建築", "建築工事", "建"), ("木造建築", "木造建築工事", "大"), ("電気", "電気設備工事", "電"), ("暖冷房", "暖冷房衛生設備工事", "管"),
    ("セメント", "セメント・コンクリート舗装工事", "舗"), ("プレストレスト", "プレストレスト・コンクリート工事", "土"), ("法面処理", "法面処理工事", "と"),
    ("塗装", "塗装工事", "塗"), ("維持", "維持修繕工事", "土"), ("しゅんせつ", "しゅんせつ工事", "しゅ"), ("グラウト", "グラウト工事", "と"),
    ("杭打", "杭打工事", "と"), ("さく井", "さく井工事", "井"), ("プレハブ", "プレハブ建築工事", "建"), ("機械設備", "機械設備工事", "機"),
    ("通信設備", "通信設備工事", "通"), ("受変電", "受変電設備工事", "電"), ("橋梁補修", "橋梁補修工事", "土"),
]
# 北海道開発局だけの区分
HKD = [("舗装", "アスファルト舗装工事", "舗"), ("PS", "プレストレスト・コンクリート工事", "土"), ("機械装置", "機械設備工事", "機"), ("管", "暖冷房衛生設備工事", "管"), ("防水", "防水工事", "防"), ("その他", "その他の工事", None)]
# 福岡県は建設業許可の29業種
PERMIT = {"土木一式": "土", "建築一式": "建", "大工": "大", "左官": "左", "とび": "と", "石": "石", "屋根": "屋", "電気": "電", "管": "管", "タイル": "タ", "鋼構造物": "鋼",
          "鉄筋": "筋", "舗装": "舗", "しゅんせつ": "しゅ", "板金": "板", "ガラス": "ガ", "塗装": "塗", "防水": "防", "内装仕上": "内", "機械器具": "機", "熱絶縁": "絶",
          "電気通信": "通", "造園": "園", "さく井": "井", "建具": "具", "水道施設": "水", "消防施設": "消", "清掃施設": "清", "解体": "解"}
PREFS = "北海道 青森県 岩手県 宮城県 秋田県 山形県 福島県 茨城県 栃木県 群馬県 埼玉県 千葉県 東京都 神奈川県 新潟県 富山県 石川県 福井県 山梨県 長野県 岐阜県 静岡県 愛知県 三重県 滋賀県 京都府 大阪府 兵庫県 奈良県 和歌山県 鳥取県 島根県 岡山県 広島県 山口県 徳島県 香川県 愛媛県 高知県 福岡県 佐賀県 長崎県 熊本県 大分県 宮崎県 鹿児島県 沖縄県".split()


def nfkc(s) -> str:
    return re.sub(r"\s+", "", unicodedata.normalize("NFKC", str(s or "")))


def load_sources(only: str | None = None) -> list[dict]:
    xs = json.loads(SOURCES.read_text(encoding="utf-8"))["sources"]
    return [s for s in xs if not only or s["id"] == only]


# ---------------------------------------------------------------- fetch
def request(url: str, method: str = "GET", timeout: int = 180) -> tuple[bytes, dict]:
    for i in range(3):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}, method=method), timeout=timeout) as r:
                return r.read(), {k.lower(): v for k, v in r.headers.items()}
        except urllib.error.HTTPError as e:
            if e.code in (403, 404):  # 断られた・無いものは繰り返さない
                raise
            err = e
        except Exception as e:  # noqa: BLE001
            err = e
        time.sleep(5 * (i + 1))
    raise err


def decode(b: bytes) -> str:
    try:
        return b.decode("utf-8")
    except UnicodeDecodeError:
        return b.decode("cp932", "replace")


def wareki(text: str) -> str | None:
    m = re.search(r"令和(\d+|元)年(\d+)月(\d+)日", nfkc(text))
    return dt.date(2018 + (1 if m[1] == "元" else int(m[1])), int(m[2]), int(m[3])).isoformat() if m else None


def http_day(h: dict) -> str | None:
    try:
        return email.utils.parsedate_to_datetime(h["last-modified"]).astimezone(dt.timezone(dt.timedelta(hours=9))).date().isoformat()
    except Exception:  # noqa: BLE001
        return None


def fetch_pdf(s: dict, st: dict, refetch: bool, deadline: float) -> str | None:
    _, h = request(s["url"], "HEAD")
    mark = h.get("etag") or h.get("last-modified") or h.get("content-length")
    if not refetch and mark and mark == st.get("mark"):
        return None
    body, h = request(s["url"])
    if body[:4] != b"%PDF":
        raise ValueError("PDF ではない")
    (RAW / f"{s['id']}.pdf").write_bytes(body)
    st.update(mark=mark, file_asof=http_day(h) or now_jst().date().isoformat(), file=f"{s['id']}.pdf", url=s["page"])
    return hashlib.sha256(body).hexdigest()[:20]


def fetch_html(s: dict, st: dict, refetch: bool, deadline: float) -> str | None:
    """工事区分・等級ごとの枠 → 五十音ごとのページ。1社の行には全部の工事の点数が載るので、読むときに重なりを除く。"""
    top = decode(request(s["index"])[0])
    asof = wareki(top[top.find("更新日付"):][:200])
    today = now_jst().date()
    if not refetch and st.get("asof") and (asof == st["asof"] or st["fetched_on"] > (today - dt.timedelta(days=RECHECK_DAYS)).isoformat()):
        return None
    kubun = [k for k in re.findall(r'value="\./frame/eq_saku(\w+)\.html"', top) if not k.startswith("3")]  # 31〜35 は測量・コンサル
    if not kubun:
        raise ValueError("工事区分の一覧が読めない")
    out, digest = RAW / s["id"], hashlib.sha256()
    out.mkdir(exist_ok=True)
    for p in out.iterdir():
        p.unlink()
    n = 0
    for k in kubun:
        side = decode(request(urllib.parse.urljoin(s["index"], f"frame_s/eq_saku{k}S.html"))[0])
        for page in dict.fromkeys(re.findall(r"frame_d/(eq_saku\w+\.html)", side)):
            if time.time() > deadline:
                raise TimeoutError("時間切れ。次回はじめから")
            time.sleep(0.7)
            body, _ = request(urllib.parse.urljoin(s["index"], f"frame_d/{page}"))
            (out / page).write_bytes(body)
            digest.update(body)
            n += 1
    log(f"[{s['id']}] {n}ページ")
    st.update(file_asof=asof or today.isoformat(), file=s["id"], url=s["index"])
    return digest.hexdigest()[:20]


def fetch_fukuoka(s: dict, st: dict, refetch: bool, deadline: float) -> str | None:
    page = decode(request(s["page"])[0])
    # ページのいちばん上にある【建設業者】の名簿が今年度のもの
    m = re.search(r'href="([^"]+\.xlsx)"[^>]*>\s*【建設業者】', page)
    if not m:
        raise ValueError("名簿の Excel が見つからない")
    url = urllib.parse.urljoin(s["page"], m[1])
    if not refetch and url == st.get("mark"):
        return None
    body, _ = request(url)
    (RAW / "fukuoka.xlsx").write_bytes(body)
    st.update(mark=url, file_asof=None, file="fukuoka.xlsx", url=s["page"])
    return hashlib.sha256(body).hexdigest()[:20]


def cmd_fetch(minutes: float, only: str | None, refetch: bool) -> None:
    state = json.loads(STATE.read_text(encoding="utf-8")) if STATE.exists() else {}
    RAW.mkdir(parents=True, exist_ok=True)
    deadline = time.time() + minutes * 60
    srcs = load_sources(only)

    def one(s: dict) -> dict | None:
        """1つの名簿。新しく取ったときだけ新しい状態を返す（前の実行で読み取れなかった名簿は、変わっていなくても取り直す）。"""
        st = dict(state.get(s["id"], {}))
        entry = {"source": f"keishin:{s['id']}", "url": s.get("url") or s.get("index") or s["page"], "fetched_at": now_jst().isoformat()}
        try:
            sha = {"pdf": fetch_pdf, "html": fetch_html, "fukuoka": fetch_fukuoka}[s["type"]](s, st, refetch or not st.get("parsed"), deadline)
            if sha:
                st.update(sha=sha, fetched_on=now_jst().date().isoformat(), parsed=False)
            log(f"[{s['id']}] {'取った' if sha else '変更なし'} {st.get('file_asof')}")
            write_source_log({**entry, "status": "ok", "sha256": st.get("sha")}, "keishin_source_log.jsonl")
            return st if sha else None
        except Exception as e:  # noqa: BLE001
            log(f"[{s['id']}] NG {e}")
            write_source_log({**entry, "status": "error", "error": str(e)[:200]}, "keishin_source_log.jsonl")
            return None

    # サイトが別々なので並べて取る（1つのサイトには1つずつ、間をあけて）
    with ThreadPoolExecutor(max_workers=len(srcs)) as pool:
        for s, st in zip(srcs, pool.map(one, srcs)):
            if st:
                state[s["id"]] = st
        STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- parse
# 読み取りの形: (法人番号, 照合用の手がかり, 工事の種類, 業種の略号, score, tech, total, 等級, 順位)
def cell_points(v: list[str], total_first: bool):
    """1つの欄 [等級, 順位, (枝番), 点数3つ] → (score, tech, total, 等級, 順位)。合計が合わなければ None。
    順位は「94-01」（同じ順位の枝番）や「特-08」（特例）のことがあり、枝番は別の語に分かれる。"""
    if len(v) not in (5, 6) or not all(re.fullmatch(r"\d+", x) for x in v[-3:]):
        return None
    a, b, c = map(int, v[-3:])
    score, tech, total = (b, c, a) if total_first else (a, b, c)
    return (score, tech, total, v[0], int(v[1]) if v[1].isdigit() else None) if score + tech == total else None


def read_pdf(path: Path):
    import pymupdf
    rows, bad, asof = [], 0, None
    for page in pymupdf.open(path):
        # 横向きに回してあるページは、見えている向きの座標に直す
        words = [(pymupdf.Rect(w[:4]) * page.rotation_matrix, nfkc(w[4])) for w in page.get_text("words")]
        words = [((r.x0 + r.x1) / 2, (r.y0 + r.y1) / 2, t) for r, t in words if t]
        head = sorted((x, y) for x, y, t in words if t == "等級")
        if len(head) != len(MLIT):
            if head:
                raise ValueError(f"{page.number + 1}ページ目の工事の種類が {len(head)}列（{len(MLIT)}列のはず）")
            continue
        asof = asof or wareki("".join(t for _, _, t in words if "現在" in t))
        cols = [x for x, _ in head]
        half = (cols[-1] - cols[0]) / (len(cols) - 1) / 2
        bottom = max(y for x, y, t in words if t == "技術") + 3
        left = cols[0] - half
        foot = min((y for _, y, t in words if y > bottom and re.match(r"注\)?1", t)), default=1e9) - 3
        cells = []
        for x, y, t in words:
            if bottom < y < foot and x > left:
                i = min(range(len(cols)), key=lambda j: abs(cols[j] - x))
                if abs(cols[i] - x) <= half:
                    cells.append((y, i, t))
        # 等級の印（A〜D・○）がある高さが、1社の行の始まり
        starts = []
        for y in sorted(y for y, _, t in cells if re.fullmatch(r"[A-D○]", t)):
            if not starts or y - starts[-1] > 12:
                starts.append(y)
        for k, y0 in enumerate(starts):
            y1 = starts[k + 1] if k + 1 < len(starts) else 1e9
            who = [t for y, x, t in sorted((y, x, t) for x, y, t in words if x < left and y0 - 4 <= y < min(y1 - 4, foot))]
            corp = next((t for t in who if re.fullmatch(r"\d{13}", t)), None)
            hint = ("name", *who[:2], address(who[1:])) if len(who) > 1 else None  # 社名は2行に分かれることがある
            by = {}
            for y, i, t in sorted(cells):
                if y0 - 4 <= y < y1 - 4:
                    by.setdefault(i, []).append(t)
            for i, v in by.items():
                p = cell_points(v, total_first=True)
                if p:
                    rows.append((corp, hint, MLIT[i][1], MLIT[i][2], *p))
                else:
                    bad += 1
    return rows, bad, asof


def header_trades(names: list[str]) -> list[tuple]:
    out = []
    for n in names:
        # 長い字が当たるものを優先（「木造建築」と「建築」）
        hit = sorted((t for t in MLIT + HKD if nfkc(t[0]) in n), key=lambda t: -len(t[0]))
        if not hit:
            raise ValueError(f"知らない工事の種類: {n}")
        out.append(hit[0])
    return out


def read_html(folder: Path):
    seen, rows, bad = set(), [], 0
    for path in sorted(folder.glob("*.html")):
        t = decode(path.read_bytes())
        trs = re.findall(r"<tr[^>]*>(.*?)</tr>", t, re.S | re.I)
        trades = None
        for tr in trs:
            tds = re.findall(r"<td[^>]*>(.*?)(?=</td>|<td|$)", tr, re.S | re.I)
            if trades is None:
                names = [nfkc(html.unescape(re.sub(r"<[^>]+>", "", td))) for td in tds]
                at = next((i for i, n in enumerate(names) if "一般土木" in n and "商号" not in n), None)
                if at is not None:
                    trades = header_trades(names[at:])
                continue
            if len(tds) != len(trades) + 1:
                continue
            who = [html.unescape(re.sub(r"<[^>]+>", "", x)).strip() for x in re.split(r"<br\s*/?>", tds[0], flags=re.I)]
            if not who[0] or nfkc(who[0]).startswith("商号") or tr in seen:
                continue
            seen.add(tr)
            corp = next((nfkc(x) for x in who if re.fullmatch(r"\d{13}", nfkc(x))), None)
            for (_, name, abbr), td in zip(trades, tds[1:]):
                v = [nfkc(html.unescape(re.sub(r"<[^>]+>", "", x))) for x in re.split(r"<br\s*/?>", td, flags=re.I)]
                v = [x for x in v if x]
                if not v:
                    continue
                p = cell_points(v, total_first=False)
                if p:
                    rows.append((corp, ("name", who[0], address(who[1:])), name, abbr, *p))
                else:
                    bad += 1
    return rows, bad, None


def read_fukuoka(path: Path):
    import openpyxl
    sheet = openpyxl.load_workbook(path, read_only=True, data_only=True).worksheets[0]
    head, rows, bad, asof = None, [], 0, None
    for r in sheet.iter_rows(values_only=True):
        if head is None:
            for c in r:
                m = re.fullmatch(r"(\d{4})/(\d\d)/(\d\d)作成", str(c or ""))
                if m:
                    asof = "-".join(m.groups())
            if r[0] == "許可番号":
                head = {n: i for i, n in enumerate(r)}
            continue
        if not r[0]:
            continue
        g = lambda k: r[head[k]]  # noqa: E731
        trade = nfkc(g("工事業種名"))
        abbr = next((a for k, a in sorted(PERMIT.items(), key=lambda x: -len(x[0])) if trade.startswith(k)), None)
        try:
            score, tech, total = (int(g(k)) for k in ("客観点数", "主観点数", "総合点数"))
        except (TypeError, ValueError):
            bad += 1
            continue
        if score + tech != total or not abbr:
            bad += 1
            continue
        name = trade + ("" if trade.endswith("工事") else "工事") + "（福岡県）"  # 国の工事の区分とは分け方も計算も違うので混ぜない
        rows.append((None, ("permit", nfkc(r[0]), g("業者名称＿漢字"), str(g("本店住所") or "")), name, abbr, score, tech, total, nfkc(g("等級コード")) or None, None))
    return rows, bad, asof


def address(lines) -> str:
    """名簿の1社の欄から住所だけを取る（代表者名は持たない）。"""
    xs = [nfkc(x) for x in lines]
    at = next((i for i, x in enumerate(xs) if x.startswith(tuple(PREFS))), None)
    return "" if at is None else "".join(x for x in xs[at:] if not re.fullmatch(r"\d{13}|\d\d-\d{5}", x))


def spot(street) -> str:
    """番地をくらべる形に（「３丁目２５番１８号」「３－２５－１８」→「3-25-18」）。"""
    t = re.sub(r"(\d)(?:丁目|番地?の?|号|ノ|の|[-ー‐−–—―])(?=\d)", r"\1-", nfkc(street))
    return re.sub(r"(\d)(番地|番|号|丁目)", r"\1", t)


def pref_of(addr: str) -> str:
    return next((p for p in PREFS if addr.startswith(p)), "")


class Matcher:
    """法人番号の無い名簿を法人番号に結ぶ: 許可番号 → 法人番号つきの名簿（四国・近畿・九州）に同じ社名と住所の会社 → 商号と所在地（同名が残れば決めない）。"""

    def __init__(self, con):
        comp = DATA / "companies_construction.parquet"
        self.names, self.permits = {}, {}
        for corp, name, pref, lic, city, street in con.sql(f"SELECT corp_no, name, pref_name, kyoka_expires IS NOT NULL, city_name, street FROM '{comp}'").fetchall():
            self.names.setdefault(re.sub(r"[\s　]+", "", name or ""), []).append((corp, pref, lic, nfkc(city), spot(street)))
        for corp, no, auth in con.sql(f"SELECT corp_no, permit_no, authority FROM '{DATA / 'license_construction.parquet'}'").fetchall():
            m = re.match(r"(大臣|知事)許可 第0*(\d+)号", no or "")
            if m:
                self.permits["00-" + m[2] if m[1] == "大臣" else f"{auth}-{m[2]}"] = corp
        self.known, seen = {}, {}
        if KNOWN.exists():
            for name, addr, corp in con.sql(f"SELECT name, addr, corp_no FROM '{KNOWN}'").fetchall():
                self.known[(name, spot(addr))] = corp
                seen.setdefault((name, pref_of(addr)), set()).add(corp)
        self.known.update({k: next(iter(v)) for k, v in seen.items() if len(v) == 1})
        self.corp_name = {c[0]: n for n, cs in self.names.items() for c in cs}

    def find(self, hint) -> str | None:
        if not hint:
            return None
        if hint[0] == "permit":
            code, no = hint[1].split("-")
            corp = self.permits.get(f"{'00' if code == '00' else PREFS[int(code) - 1]}-{no.lstrip('0')}")
            # 許可番号が当たっても、社名がまったく違えば（番号の付け替え）使わない
            if corp and self.same(corp, hint[2]):
                return corp
        addr, names = nfkc(hint[-1]), hint[2:-1] if hint[0] == "permit" else hint[1:-1]
        keys = list(dict.fromkeys([houjin_key(names[0]), houjin_key("".join(names))]))
        for name in keys:
            corp = self.known.get((name, spot(addr))) or self.known.get((name, pref_of(addr)))
            if corp:
                return corp
        for name in keys:
            near = [c for c in self.names.get(name, []) if c[1] and c[1] in addr]
            city = [c for c in near if c[3] and c[3] in addr]
            # 都道府県で1社 → 市区町村で1社 → 番地まで同じ → 建設業許可がある、の順
            for xs in (near, city, [c for c in city if c[4] and c[4] in spot(addr)], [c for c in near if c[2]]):
                if len(xs) == 1:
                    return xs[0][0]
        return None

    def same(self, corp, name) -> bool:
        a, b = (LEGAL_WORDS.sub("", x) for x in (self.corp_name.get(corp, ""), houjin_key(name)))
        return bool(a and b) and (a == b or a in b or b in a)


COLS = "list_id VARCHAR, corp_no VARCHAR, trade VARCHAR, trade_abbr VARCHAR, score INTEGER, tech INTEGER, total INTEGER, grade VARCHAR, rank INTEGER, as_of DATE, first_seen DATE, last_seen DATE, confidence VARCHAR"


def bulk(con, table: str, rows) -> None:
    """たくさんの行を入れる（1行ずつの INSERT は遅いので JSON ファイルを経由する）。"""
    names = [r[0] for r in con.execute(f"DESCRIBE {table}").fetchall()]
    tmp = BUILD / "keishin_bulk.json"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(dict(zip(names, r)), ensure_ascii=False) + "\n")
    types = ", ".join(f"{r[0]}: '{r[1]}'" for r in con.execute(f"DESCRIBE {table}").fetchall())
    con.execute(f"INSERT INTO {table} SELECT {', '.join(names)} FROM read_json('{tmp}', format='newline_delimited', columns={{{types}}})")
    tmp.unlink()


def save_known(con, pairs: set) -> None:
    con.execute("CREATE OR REPLACE TEMP TABLE kn (name VARCHAR, addr VARCHAR, corp_no VARCHAR)")
    if KNOWN.exists():
        con.execute(f"INSERT INTO kn SELECT * FROM '{KNOWN}'")
    bulk(con, "kn", sorted(pairs))
    con.execute(f"COPY (SELECT DISTINCT * FROM kn ORDER BY ALL) TO '{KNOWN}' (FORMAT parquet, COMPRESSION zstd)")


def cmd_parse(only: str | None, force: bool) -> None:
    import duckdb
    con = duckdb.connect()
    state = json.loads(STATE.read_text(encoding="utf-8"))
    con.execute(f"CREATE TABLE h ({COLS})")
    if TABLE.exists():
        con.execute(f"INSERT INTO h SELECT * FROM '{TABLE}'")
    match, today = None, now_jst().date().isoformat()
    for s in sorted(load_sources(only), key=lambda s: not s.get("numbered")):  # 法人番号つきの名簿を先に
        st = state.get(s["id"])
        if not st or (st.get("parsed") and not force) or not (RAW / st["file"]).exists():
            continue
        t0 = time.time()
        try:
            rows, bad, asof = {"pdf": read_pdf, "html": read_html, "fukuoka": read_fukuoka}[s["type"]](RAW / st["file"])
            if not rows or bad > MAX_BAD * (len(rows) + bad):
                raise ValueError(f"読み取り違いが多い（{bad}/{len(rows) + bad}）")
        except Exception as e:  # noqa: BLE001
            log(f"[{s['id']}] 読み取り NG（前回の値を残す）: {e}")
            write_source_log({"source": f"keishin:{s['id']}", "url": st["url"], "fetched_at": now_jst().isoformat(), "status": "error", "error": f"parse: {e}"[:200]}, "keishin_source_log.jsonl")
            continue
        asof = asof or st["file_asof"]
        if s.get("numbered"):
            save_known(con, {(houjin_key(h[1]), h[-1], c) for c, h, *_ in rows if c and h and h[-1]})
            match = None
        match, memo, best, lost = match or Matcher(con), {}, {}, set()
        for corp, hint, trade, abbr, score, tech, total, grade, rank in rows:
            conf = "A"
            if not corp:
                if hint not in memo:
                    memo[hint] = match.find(hint)
                corp, conf = memo[hint], "B"
            if not corp:
                lost.add(hint)
                continue
            # 同じ会社・工事が2行あれば（本店と支店など）点数の高いほう
            k = (corp, trade)
            if k not in best or best[k][1] < score:
                best[k] = (abbr, score, tech, total, grade if grade != "○" else None, rank, conf)
        con.execute("CREATE OR REPLACE TEMP TABLE n AS SELECT * EXCLUDE (first_seen, last_seen, confidence), confidence FROM h LIMIT 0")
        bulk(con, "n", [(s["id"], c, t, *v[:6], asof, v[6]) for (c, t), v in best.items()])
        # 前と同じ値なら last_seen だけ、違えば新しい行（順位は毎月動くので、順位だけの違いは上書きする）
        same = "h.list_id=n.list_id AND h.corp_no=n.corp_no AND h.trade=n.trade AND h.score=n.score AND h.tech=n.tech AND h.grade IS NOT DISTINCT FROM n.grade AND h.last_seen=(SELECT max(last_seen) FROM h x WHERE x.list_id=n.list_id AND x.corp_no=n.corp_no AND x.trade=n.trade)"
        con.execute(f"CREATE OR REPLACE TEMP TABLE keep AS SELECT n.*, h.first_seen AS fs FROM n JOIN h ON {same}")
        con.execute(f"DELETE FROM h USING keep k WHERE h.list_id=k.list_id AND h.corp_no=k.corp_no AND h.trade=k.trade AND h.first_seen=k.fs AND h.score=k.score AND h.tech=k.tech AND h.grade IS NOT DISTINCT FROM k.grade")
        con.execute("INSERT INTO h SELECT n.list_id,n.corp_no,n.trade,n.trade_abbr,n.score,n.tech,n.total,n.grade,n.rank,n.as_of,coalesce(k.fs, ?::DATE),?::DATE,n.confidence FROM n LEFT JOIN keep k USING (list_id,corp_no,trade)", [today, today])
        firms = len({c for c, _ in best})
        st.update(parsed=True, parsed_on=today, asof=asof, firms=firms, unmatched=len(lost), rows=len(best), bad=bad)
        log(f"[{s['id']}] {asof} 会社{firms:,} 行{len(best):,} 結べない{len(lost):,} 読み取り違い{bad} {time.time() - t0:.0f}秒")
    con.execute(f"COPY (SELECT * FROM h ORDER BY list_id, corp_no, trade, first_seen) TO '{TABLE}' (FORMAT parquet, COMPRESSION zstd)")
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1), encoding="utf-8")


# ---------------------------------------------------------------- publish
def cmd_publish() -> None:
    import duckdb
    con = duckdb.connect()
    state = json.loads(STATE.read_text(encoding="utf-8"))
    src = {s["id"]: s for s in load_sources()}
    con.execute("CREATE TABLE s (list_id VARCHAR, list_name VARCHAR, kind VARCHAR, url VARCHAR, cur DATE, pri INTEGER)")
    con.executemany("INSERT INTO s VALUES (?,?,?,?,?,?)", [
        (k, v["name"], "客観点数" if v["type"] == "fukuoka" else "経営事項評価点数", state[k]["url"], state[k]["parsed_on"], i) for i, (k, v) in enumerate(src.items()) if state.get(k, {}).get("parsed_on")])
    # いまの名簿に載っている行だけ（最後に読んだときに見えた行）。画面の会社一覧にある会社だけ
    con.execute(f"""CREATE TABLE now AS SELECT h.*, s.list_name, s.kind, s.url, s.pri FROM '{TABLE}' h JOIN s USING (list_id)
        WHERE h.last_seen = s.cur AND h.corp_no IN (SELECT corp_no FROM '{DATA / "companies_construction.parquet"}')""")
    out = "corp_no, trade, trade_abbr, score, tech, total, grade, rank, kind, list_name, as_of, url"
    # 代表の点数にする順。北海道開発局は点数の出し方がほかの局と違う（3社に1社ほどで数字が変わる。電気は平均62点高い）ので、ほかに無いときだけ使う
    first = "list_id = 'hkd', as_of DESC, pri"
    con.execute(f"COPY (SELECT {out} FROM now ORDER BY corp_no, trade, {first}) TO '{DATA / 'keishin_list_construction.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"""COPY (SELECT corp_no, trade, trade_abbr, score, total, grade, kind, list_name, as_of FROM now
        QUALIFY row_number() OVER (PARTITION BY corp_no, trade ORDER BY {first}) = 1 ORDER BY corp_no, score DESC)
        TO '{DATA / 'keishin_construction.parquet'}' (FORMAT parquet, COMPRESSION zstd)""")
    rows, firms = con.execute("SELECT count(*), count(DISTINCT corp_no) FROM now").fetchone()
    lists = {k: {"name": src[k]["name"], **{x: st.get(x) for x in ("asof", "fetched_on", "firms", "rows", "unmatched", "bad")}} for k, st in state.items() if k in src and st.get("parsed_on")}
    stats = {"rows": rows, "companies": firms, "latest": max(v["asof"] for v in lists.values()), "updated": now_jst().isoformat(), "lists": lists}
    (DATA / "keishin_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"publish 会社{firms:,} 行{rows:,}")


def cmd_check(word: str) -> None:
    import duckdb
    print(duckdb.sql(f"""SELECT c.name, k.* EXCLUDE (corp_no, trade_abbr, url) FROM '{DATA / 'keishin_list_construction.parquet'}' k JOIN '{DATA / 'companies_construction.parquet'}' c USING (corp_no)
        WHERE c.corp_no = '{re.sub(r"[^0-9]", "", word) or 0}' OR contains(c.name, '{word.replace("'", "")}') ORDER BY 1, trade, as_of DESC LIMIT 200""").df().to_string())


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("fetch")
    p.add_argument("--minutes", type=float, default=40)
    p.add_argument("--only")
    p.add_argument("--refetch", action="store_true")
    p = sub.add_parser("parse")
    p.add_argument("--only")
    p.add_argument("--force", action="store_true", help="読み終えた名簿も読み直す（読み方を直したとき）")
    sub.add_parser("publish")
    sub.add_parser("check").add_argument("word")
    a = ap.parse_args()
    if a.cmd == "fetch":
        cmd_fetch(a.minutes, a.only, a.refetch)
    elif a.cmd == "parse":
        cmd_parse(a.only, a.force)
    elif a.cmd == "publish":
        cmd_publish()
    else:
        cmd_check(a.word)


if __name__ == "__main__":
    main()
