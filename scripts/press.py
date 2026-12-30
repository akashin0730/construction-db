"""プレスリリースの収集（見出し・日付・URL だけ。本文は保存しない）。

  python scripts/press.py sites [--backfill] [--only obayashi,jgc] [--test]
      各社サイトのニュースリリース一覧（scripts/press_sources.json）を読む。
      --backfill は一覧ページにある年別ページ（過去分）もまだ読んでいない年をすべて読む。
      --test は保存せず、取り先ごとの件数・期間・見本を表示する。
  python scripts/press.py prtimes [--test]
      PR TIMES の新着（RSS と Google ニュース用サイトマップ）から、建設関連の会社のものだけを残す。
      規約（閲覧・引用の範囲）に合わせて、持つのは日付・見出し・URL・会社名だけ。
  python scripts/press.py publish
      画面用の public/data/event_construction.parquet と、DB 用の build/release/event_press.parquet を作る。

蓄積は build/press_items.parquet（1行=1リリース×1社。消さずに first_seen / last_seen を更新する）。
取得のたびに build/press_source_log.jsonl に件数を残す。robots.txt を守り、同じサイトへは間隔をあけて読む。
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, ROOT, UA, log, now_jst, write_source_log  # noqa: E402

SOURCES = ROOT / "scripts" / "press_sources.json"
ITEMS = BUILD / "press_items.parquet"
STATE = BUILD / "press_state.json"
SLOG = "press_source_log.jsonl"
MIN_INTERVAL = 3.0          # 同じサイトへの最短間隔（秒）。robots.txt の Crawl-delay が長ければそちらに従う
DATE_RE = re.compile(r"((?:19|20)\d{2})\s*[年./\-]\s*(\d{1,2})\s*[月./\-]\s*(\d{1,2})")
YEAR_TEXT = re.compile(r"^\s*((?:19|20)\d{2})\s*(?:年|年度)?\s*$")
NOISE = re.compile(r"^(?:NEW|New|new|\[?PDF\]?|pdf)\s*"
                   r"|\s*[\[(（]\s*(?:PDF|pdf)?[:：/\s]*(?:\d+(?:\.\d+)?\s*[KM]B)?\s*[\])）]?\s*$"
                   r"|\s+\d+(?:\.\d+)?\s*[KM]B\s*$")
MD_RE = re.compile(r"(?<![\d.年])(\d{1,2})(?:\.|月)(\d{1,2})(?![\d.])日?")
RUN_ID = uuid.uuid4().hex[:12]


def md_date(year: int, m: re.Match) -> dt.date | None:
    try:
        return dt.date(year, int(m.group(1)), int(m.group(2)))
    except ValueError:
        return None


# ---------- 取得（robots.txt・間隔・必要ならブラウザで開く） ----------
class Fetcher:
    def __init__(self, render: bool = True):
        self.robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self.last: dict[str, float] = {}
        self.delay: dict[str, float] = {}
        self._pw = self._browser = None
        self.error_page = ""       # 最後にエラーで返ってきたページの出だし
        self.can_render = render

    def _host(self, url: str) -> str:
        p = urllib.parse.urlsplit(url)
        return f"{p.scheme}://{p.netloc}"

    def allowed(self, url: str) -> bool:
        host = self._host(url)
        if host not in self.robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                st, _, body = self._get(host + "/robots.txt", wait=False)
                rp.parse(body.splitlines() if st == 200 else [])
            except Exception:  # noqa: BLE001  robots.txt が読めないときは「制限なし」と同じ扱い（標準の解釈）
                rp.parse([])
            self.robots[host] = rp
            cd = rp.crawl_delay(UA) or rp.crawl_delay("*")
            self.delay[host] = max(MIN_INTERVAL, float(cd or 0))
        return self.robots[host].can_fetch(UA, url)

    def _wait(self, url: str):
        host = self._host(url)
        gap = self.delay.get(host, MIN_INTERVAL) - (time.time() - self.last.get(host, 0))
        if gap > 0:
            time.sleep(gap)
        self.last[host] = time.time()

    def _get(self, url: str, wait: bool = True) -> tuple[int, str, str]:
        if wait:
            self._wait(url)
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.5",
                                                   "Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(req, timeout=40) as r:
                b = r.read(8_000_000)
                if r.headers.get("Content-Encoding") == "gzip":
                    b = gzip.decompress(b)
                return r.status, r.geturl(), decode(b, r.headers.get_content_charset())
        except urllib.error.HTTPError as e:
            self.error_page = page_head(decode(e.read(200_000), e.headers.get_content_charset()))
            return e.code, url, ""

    def get(self, url: str, render: bool = False) -> tuple[int | str, str, str]:
        if not self.allowed(url):
            return "robots", url, ""
        if render and self.can_render:
            return self._render(url)
        try:
            return self._get(url)
        except Exception as e:  # noqa: BLE001
            return f"error: {str(e)[:80]}", url, ""

    def _render(self, url: str) -> tuple[int | str, str, str]:
        if self._browser is None:
            from playwright.sync_api import sync_playwright
            self._pw = sync_playwright().start()
            self._browser = self._pw.chromium.launch()
            self._ctx = self._browser.new_context(user_agent=UA, locale="ja-JP")
            # 画像・フォント・動画は読まない（相手の負担を減らす）
            self._ctx.route("**/*", lambda r: r.abort() if r.request.resource_type in ("image", "media", "font")
                            else r.continue_())
        self._wait(url)
        page = self._ctx.new_page()
        try:
            resp = page.goto(url, wait_until="domcontentloaded", timeout=45000)
            try:
                page.wait_for_load_state("networkidle", timeout=15000)
            except Exception:  # noqa: BLE001
                pass
            st = resp.status if resp else "error"
            if isinstance(st, int) and st >= 400:
                self.error_page = page_head(page.content())
            return st, page.url, page.content()
        except Exception as e:  # noqa: BLE001
            return f"error: {str(e)[:80]}", url, ""
        finally:
            page.close()

    def close(self):
        if self._browser:
            self._browser.close()
            self._pw.stop()


def page_head(html: str) -> str:
    """読めなかったページの題と本文の出だし（メンテナンス・拒否・作り替えのどれかを、記録から見分けるため）。"""
    t = re.sub(r"(?is)<(script|style).*?</\1>|<!--.*?-->", " ", html or "")
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", t)).strip()[:200]


def is_pause(status, page: str) -> bool:
    """相手のサイトが休止を知らせているか（年末年始の休止・メンテナンス。5xx で、その旨が書いてあるときだけ）。"""
    return str(status).startswith("5") and bool(re.search(r"メンテナンス|休止|一時停止", page))


def decode(b: bytes, charset: str | None) -> str:
    if not charset:
        m = re.search(rb'charset=["\']?([\w-]+)', b[:5000])
        charset = m.group(1).decode() if m else "utf-8"
    try:
        return b.decode(charset, "replace")
    except LookupError:
        return b.decode("utf-8", "replace")


# ---------- 一覧ページから「日付つきのリンク」を拾う（サイトごとの作り込みをしない汎用の読み方） ----------
def clean(s: str) -> str:
    s = unicodedata.normalize("NFKC", s or "")
    s = re.sub(r"\s+", " ", s).strip()
    for _ in range(2):
        s = NOISE.sub("", s).strip()
    return s


def to_date(m: re.Match) -> dt.date | None:
    try:
        return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    except ValueError:
        return None


def same_site(a: str, b: str) -> bool:
    ha, hb = urllib.parse.urlsplit(a).hostname or "", urllib.parse.urlsplit(b).hostname or ""
    root = lambda h: ".".join(h.split(".")[-3:]) if h.endswith((".co.jp", ".or.jp", ".ne.jp")) else ".".join(h.split(".")[-2:])  # noqa: E731
    return root(ha) == root(hb)


def extract_items(html: str, page_url: str, include: str | None = None, md_year: int | None = None) -> list[dict]:
    """md_year: 「12.04」のように年の無い日付を使うサイト用（年別ページの年を渡す）。"""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    for t in soup(["script", "style", "noscript", "header", "footer", "nav", "select"]):
        t.decompose()
    today = now_jst().date()
    out, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("javascript:", "mailto:", "tel:", "#")):
            continue
        url = urllib.parse.urldefrag(urllib.parse.urljoin(page_url, href))[0]
        if url in seen or url.rstrip("/") == page_url.rstrip("/") or not same_site(url, page_url):
            continue
        if include and not re.search(include, url):
            continue
        # リンクから外側へ最大5段たどり、日付をちょうど1つ含む最小のまとまりを探す
        block, date = None, None
        node = a
        for _ in range(6):
            if node is None or node.name in ("body", "html", "[document]"):
                break
            text = node.get_text(" ", strip=True)
            tm = [t.get("datetime", "") for t in node.find_all("time")] if hasattr(node, "find_all") else []
            dates = {d for d in (to_date(m) for m in DATE_RE.finditer(text + " " + " ".join(tm))) if d}
            if not dates and md_year:
                dates = {d for d in (md_date(md_year, m) for m in MD_RE.finditer(text)) if d}
            if len(dates) > 1 or len(text) > 400:
                break
            if len(dates) == 1:
                block, date = node, dates.pop()
                break
            # <dt>日付</dt><dd><a>見出し</a></dd> のように、日付が手前の兄弟にある形
            prev = node.find_previous_sibling() if hasattr(node, "find_previous_sibling") else None
            if prev is not None:
                pt = prev.get_text(" ", strip=True)
                pd = {d for d in (to_date(m) for m in DATE_RE.finditer(pt)) if d}
                if len(pd) == 1 and len(pt) <= 40:
                    block, date = node, pd.pop()
                    break
            node = node.parent
        if block is None or not (dt.date(1990, 1, 1) <= date <= today + dt.timedelta(days=1)):
            continue
        # 見出し: リンクの中で日付を含まない一番長い文字のまとまり。短すぎればまとまり全体から
        def best(root):
            cands = [clean(e.get_text(" ", strip=True)) for e in [root, *root.find_all(True)]]
            cands = [c for c in cands if c and not DATE_RE.search(c) and not (md_year and MD_RE.search(c))]
            return max(cands, key=len) if cands else ""
        title = best(a)
        if len(title) < 6:
            title = best(block)
        if len(title) < 6 or len(title) > 300:
            continue
        # 分類（「プレスリリース」「IR」などの短い札）
        tags = [clean(e.get_text(" ", strip=True)) for e in block.find_all(True)]
        cat = next((t for t in tags if 1 < len(t) <= 14 and t != title and not DATE_RE.search(t)
                    and re.search(r"[^\d\s.:/\-]", t) and t not in title), None)
        seen.add(url)
        out.append({"occurred_on": date, "title": title, "url": url, "category": cat})
    return out


def find_year_pages(html: str, page_url: str) -> dict[int, str]:
    """一覧ページにある年別ページ（2016年 など）へのリンク。同じ階層の下にあるものだけ。"""
    from bs4 import BeautifulSoup
    soup = BeautifulSoup(html, "lxml")
    base_dir = urllib.parse.urlsplit(page_url).path.rsplit("/", 1)[0]
    out = {}
    for a in soup.find_all("a", href=True):
        m = YEAR_TEXT.match(a.get_text(" ", strip=True)) or YEAR_TEXT.match(a.get("title", "") or "")
        if not m:
            continue
        url = urllib.parse.urldefrag(urllib.parse.urljoin(page_url, a["href"].strip()))[0]
        path = urllib.parse.urlsplit(url).path + "?" + (urllib.parse.urlsplit(url).query or "")
        if same_site(url, page_url) and m.group(1) in path and path.startswith(base_dir.rsplit("/", 1)[0]):
            out.setdefault(int(m.group(1)), url)
    return out


# ---------- 蓄積 ----------
def event_id(url: str, corp_no: str | None) -> str:
    u = urllib.parse.urlsplit(url.strip())
    key = f"{u.netloc.lower()}{u.path.rstrip('/')}?{u.query}|{corp_no or ''}"
    return hashlib.sha1(key.encode()).hexdigest()[:16]


def load_items() -> dict[str, dict]:
    if not ITEMS.exists():
        return {}
    import duckdb
    rows = duckdb.sql(f"SELECT * FROM '{ITEMS}'").fetchall()
    cols = [d[0] for d in duckdb.sql(f"SELECT * FROM '{ITEMS}' LIMIT 0").description]
    return {r[0]: dict(zip(cols, r)) for r in rows}


COLS = ["event_id", "corp_no", "company", "event_type", "theme", "occurred_on", "title", "url", "category",
        "publisher", "match_method", "source", "first_seen", "last_seen"]


def save_items(items: dict[str, dict]):
    import duckdb
    BUILD.mkdir(parents=True, exist_ok=True)
    tmp = BUILD / "press_items.jsonl"
    with open(tmp, "w", encoding="utf-8") as f:
        for r in items.values():
            f.write(json.dumps({c: r.get(c) for c in COLS}, ensure_ascii=False, default=str) + "\n")
    types = {c: "VARCHAR" for c in COLS} | {"occurred_on": "DATE", "first_seen": "TIMESTAMP", "last_seen": "TIMESTAMP"}
    cols = ", ".join(f"{c}: '{t}'" for c, t in types.items())
    duckdb.sql(f"""COPY (SELECT * FROM read_json('{tmp}', format='newline_delimited', columns={{{cols}}})
                  ORDER BY occurred_on DESC, corp_no) TO '{ITEMS}' (FORMAT parquet, COMPRESSION zstd)""")
    tmp.unlink()


def upsert(items: dict, rows: list[dict], now: dt.datetime) -> int:
    new = 0
    for r in rows:
        eid = event_id(r["url"], r.get("corp_no"))
        if eid in items:
            items[eid]["last_seen"] = now
            # 見出しや日付の直しは上書きしない（最初に見た値を残す）。分類だけ空なら埋める
            if not items[eid].get("category") and r.get("category"):
                items[eid]["category"] = r["category"]
        else:
            items[eid] = {**r, "event_id": eid, "event_type": "press", "first_seen": now, "last_seen": now}
            new += 1
    return new


def load_state() -> dict:
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save_state(state: dict):
    BUILD.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=1, default=str))


# ---------- 各社サイト ----------
def cmd_sites(args):
    conf = json.loads(SOURCES.read_text())["sources"]
    only = set(args.only.split(",")) if args.only else None
    items, state = load_items(), load_state()
    f = Fetcher(render=not args.no_render)
    now = now_jst().replace(tzinfo=None)
    this_year = now.year
    summary = []
    try:
        for s in conf:
            if only and s["key"] not in only:
                continue
            if not s.get("enabled", True) and not (only and args.test):
                summary.append((s["key"], "skip", 0, 0, s.get("note", "")))
                continue
            st0 = state.setdefault("sites", {}).setdefault(s["key"], {})
            started = now_jst()
            got, used, status, html = [], None, None, ""
            f.error_page = ""
            md = s.get("md_dates")
            for u in s["urls"]:
                u = u.format(year=this_year)
                status, final, html = f.get(u, render=s.get("render", False))
                got = extract_items(html, final, s.get("include"), this_year if md else None) if html else []
                if len(got) < 3 and html and not s.get("render") and f.can_render:
                    status, final, html = f.get(u, render=True)      # 読めなければブラウザで開き直す
                    got = extract_items(html, final, s.get("include"), this_year if md else None) if html else []
                if len(got) >= 3:
                    used = final
                    break
            years = find_year_pages(html, used) if used else {}
            if s.get("years"):
                years = {y: s["years"].format(year=y) for y in range(int(s.get("since", 2010)), this_year + 1)}
            todo = []
            if used:
                # 毎日: 今年と去年の年別ページ（一覧に出ない分の取りこぼし防止）。--backfill: まだ読んでいない年すべて
                done = set(st0.get("years_done", []))
                for y, yu in sorted(years.items(), reverse=True):
                    if yu.rstrip("/") == used.rstrip("/"):
                        continue
                    if y >= this_year - 1 or (args.backfill and y not in done):
                        todo.append((y, yu))
            for y, yu in todo:
                st_y, fin_y, h_y = f.get(yu, render=s.get("render", False))
                rows_y = extract_items(h_y, fin_y, s.get("include"), y if md else None) if h_y else []
                if not rows_y and h_y and f.can_render and not s.get("render"):
                    st_y, fin_y, h_y = f.get(yu, render=True)
                    rows_y = extract_items(h_y, fin_y, s.get("include"), y if md else None) if h_y else []
                got += [r for r in rows_y if r["url"] not in {g["url"] for g in got}]
                if rows_y and y < this_year - 1:
                    st0.setdefault("years_done", []).append(y)
            rows = [{**r, "corp_no": s["corp_no"], "company": s["name"], "theme": s.get("theme"),
                     "publisher": "自社サイト", "match_method": "source_config", "source": f"site:{s['key']}"} for r in got]
            dates = sorted(r["occurred_on"] for r in rows)
            why = "" if rows else (f.error_page or page_head(html))
            if args.test:
                print(f"\n== {s['key']} {s['name']} status={status} used={used} 件数={len(rows)} "
                      f"期間={dates[0] if dates else '-'}〜{dates[-1] if dates else '-'} 年別={sorted(years)[:1] + sorted(years)[-1:]} ({len(years)}年) 読んだ年={[y for y, _ in todo]}")
                for r in sorted(rows, key=lambda r: r["occurred_on"], reverse=True)[:4]:
                    print(f"   {r['occurred_on']} [{r['category']}] {r['title'][:70]}  {r['url']}")
                continue
            new = upsert(items, rows, now)
            st0.update(last_status=str(status), last_url=used, last_count=len(rows), last_run=str(now))
            if rows:
                st0["last_ok"] = str(now)
            summary.append((s["key"], status, len(rows), new, ""))
            write_source_log({"run_id": RUN_ID, "source": f"press:site:{s['key']}", "url": used or s["urls"][0],
                              "started_at": started, "finished_at": now_jst(), "rows_in": len(rows),
                              "sha256": None, "status": "ok" if rows else "paused" if is_pause(status, why) else "error",
                              "message": f"new={new} status={status}" + (f" {why}" if why else "")}, file=SLOG)
            log(f"{s['key']}: {status} {len(rows)}件（新規 {new}）" + (f" 返ってきたページ: {why}" if why else ""))
    finally:
        f.close()
    if not args.test:
        save_items(items)
        save_state(state)
        # 0件の理由を分けて出す。サイトが断った・止まっていた（403/503 など）のに「作り替え」と出すと、
        # 直すべきでない読み方を直しに行ってしまうため。断られたサイトは迂回せず、そのまま毎日試すか止める。
        refused, robots, zero = [], [], []
        for k, st, n, _, _ in summary:
            if n or st == "skip":
                continue
            st = str(st)
            if st == "robots":
                robots.append(k)
            elif st in ("401", "403", "429", "500", "502", "503", "504"):
                refused.append(f"{k}({st})")
            else:
                zero.append(k)
        if refused:
            print(f"::warning::サイトがアクセスを断った・止まっていた取り先: {', '.join(refused)}"
                  "（403=収集サーバーからのアクセス拒否、502・503=相手のサーバーの不調・メンテナンス・混雑。読み方の問題ではない）")
        if robots:
            print(f"::warning::robots.txt で読むことが禁止された取り先: {', '.join(robots)}")
        if zero:
            print(f"::warning::ページは読めたが記事が取れなかった取り先: {', '.join(zero)}（サイトの作り替えの可能性）")


# ---------- PR TIMES（見出し・日付・URL・会社名だけ） ----------
PRT_URL = re.compile(r"https://prtimes\.jp/main/html/rd/p/(\d+)\.(\d+)\.html")
CORP_SUFFIX = re.compile(r"(株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人|公益社団法人|公益財団法人)")


def norm_name(s: str) -> str:
    """NFKC で揃えたうえ、国税庁の表記（英数字・記号は全角）に寄せる。"""
    s = unicodedata.normalize("NFKC", s or "").replace(" ", "").replace("　", "")
    s = s.replace("(株)", "株式会社").replace("(有)", "有限会社").replace("(同)", "合同会社")
    return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in s)


def name_index(names: set[str]) -> dict[str, list[tuple[str, bool]]]:
    """社名 → [(法人番号, 建設関連か)]。存続している会社だけ。
    建設関連 = 公的データ（建設業許可・EDINET の業種）で建設業と分かっている会社。社名キーワードの推定だけの会社
    （「〜ハウス」の出版社など）は入れない。"""
    import duckdb
    con = duckdb.connect()
    con.execute("CREATE TEMP TABLE q(n VARCHAR)")
    con.executemany("INSERT INTO q VALUES (?)", [(n,) for n in names])
    master = BUILD / "company_master.parquet"
    cons = PUBLIC / "data" / "companies_construction.parquet"
    rows = con.execute(f"""
        SELECT q.n, m.corp_no, m.corp_no IN (SELECT corp_no FROM '{cons}' WHERE official) AS is_con
        FROM q JOIN '{master}' m ON replace(replace(m.name, ' ', ''), '　', '') = q.n
        WHERE m.close_date IS NULL
    """).fetchall()
    out: dict[str, list] = {}
    for n, c, k in rows:
        out.setdefault(n, []).append((c, bool(k)))
    return out


def cmd_prtimes(args):
    f = Fetcher(render=False)
    items, state = load_items(), load_state()
    cache = state.setdefault("prtimes_company", {})        # PR TIMES の会社ID → 会社名
    started = now_jst()
    now = started.replace(tzinfo=None)
    found: dict[str, dict] = {}
    # 1) 全体の RSS（会社名つき）
    st, _, rdf = f.get("https://prtimes.jp/index.rdf")
    for it in re.findall(r"<item [^>]*>(.*?)</item>", rdf, re.S):
        g = lambda tag: (re.search(rf"<{tag}>(.*?)</{tag}>", it, re.S) or [None, ""])[1].strip()  # noqa: E731
        link, m = g("link"), PRT_URL.match(g("link"))
        if not m:
            continue
        cache[str(int(m.group(2)))] = unescape(g("dc:corp"))
        found[link] = {"title": unescape(g("title")), "url": link, "occurred_on": g("dc:date")[:10],
                       "company_id": str(int(m.group(2)))}
    n_rdf = len(found)
    # 2) Google ニュース用サイトマップ（直近の全リリース。会社名は無いので会社IDから引く）
    st2, _, sm = f.get("https://prtimes.jp/sitemap-news.xml")
    for u in re.findall(r"<url>(.*?)</url>", sm, re.S):
        loc = (re.search(r"<loc>(.*?)</loc>", u) or [None, ""])[1].strip()
        m = PRT_URL.match(loc)
        if not m or loc in found:
            continue
        title = (re.search(r"<news:title>(.*?)</news:title>", u, re.S) or [None, ""])[1]
        date = (re.search(r"<news:publication_date>(.*?)</news:publication_date>", u) or [None, ""])[1][:10]
        found[loc] = {"title": unescape(title.replace("<![CDATA[", "").replace("]]>", "")).strip(), "url": loc,
                      "occurred_on": date, "company_id": str(int(m.group(2)))}
    log(f"PR TIMES: RSS {n_rdf}件 / サイトマップ込み {len(found)}件")
    # 会社名が分からない会社IDは、会社ページの見出しから引く（初めて見た会社だけ。1日の上限あり）
    unknown = sorted({r["company_id"] for r in found.values()} - set(cache))
    for cid in unknown[: args.max_company_lookups]:
        st3, _, h = f.get(f"https://prtimes.jp/main/html/searchrlp/company_id/{cid}")
        m = re.search(r"""og:title['"]\s+content=["'](.*?)のプレスリリース""", h or "", re.S)
        if m:
            cache[cid] = unescape(m.group(1)).strip()
    # 社名 → 法人番号
    names = {norm_name(cache[r["company_id"]]) for r in found.values() if cache.get(r["company_id"])}
    idx = name_index(names) if names else {}
    rows = []
    for r in found.values():
        cname = cache.get(r["company_id"])
        cands = idx.get(norm_name(cname or ""), [])
        con = [c for c, k in cands if k]
        if len(con) == 1:
            corp, how = con[0], "exact_name" if len(cands) == 1 else "exact_name_construction"
        else:
            continue          # 建設関連の会社でない・同名が複数で決められない → 持たない
        state.setdefault("prtimes_corp", {})[corp] = r["company_id"]
        rows.append({"corp_no": corp, "company": cname, "theme": None, "occurred_on": r["occurred_on"],
                     "title": r["title"], "url": r["url"], "category": None, "publisher": "PR TIMES",
                     "match_method": how, "source": "prtimes"})
    if args.test:
        print(f"RSS {n_rdf} / 全体 {len(found)} / 会社ID未解決 {len(unknown)} / 建設関連 {len(rows)}")
        for r in rows[:30]:
            print(f"   {r['occurred_on']} {r['company']} {r['corp_no']} {r['title'][:60]}")
        return
    new = upsert(items, rows, now)
    save_items(items)
    save_state(state)
    write_source_log({"run_id": RUN_ID, "source": "press:prtimes", "url": "https://prtimes.jp/sitemap-news.xml",
                      "started_at": started, "finished_at": now_jst(), "rows_in": len(found), "sha256": None,
                      "status": "ok" if found else "error",
                      "message": f"construction={len(rows)} new={new} rss_status={st} sitemap_status={st2}"}, file=SLOG)
    log(f"PR TIMES: 建設関連 {len(rows)}件（新規 {new}）")


def unescape(s: str) -> str:
    import html
    return html.unescape(s or "")


# ---------- 画面用・DB 用 ----------
def cmd_publish(args):
    import duckdb
    if not ITEMS.exists():
        log("press_items.parquet が無い")
        return
    out = PUBLIC / "data" / "event_construction.parquet"
    out.parent.mkdir(parents=True, exist_ok=True)
    # 画面: 会社ごとに新しい順。列名は app.js の LABELS に合わせる（日付・見出し・URL・発信元・種類）
    duckdb.sql(f"""
        COPY (
          SELECT corp_no, occurred_on, title, url, publisher, coalesce(category, 'プレスリリース') AS event_type
          FROM '{ITEMS}' WHERE corp_no IS NOT NULL
          ORDER BY corp_no, occurred_on DESC, title
        ) TO '{out}' (FORMAT parquet, COMPRESSION zstd)
    """)
    # 画面用: 会社ごとのプレスリリースの取り先（自社サイトの一覧・PR TIMES の会社ページ・取れない理由）
    conf = json.loads(SOURCES.read_text())["sources"]
    prt = load_state().get("prtimes_corp", {})
    sites = {}
    for x in conf:
        sites[x["corp_no"]] = {"name": x["name"], "url": x["urls"][0].format(year=now_jst().year),
                               "enabled": x.get("enabled", True), "note": x.get("note")}
    for corp, cid in prt.items():
        sites.setdefault(corp, {})["prtimes"] = f"https://prtimes.jp/main/html/searchrlp/company_id/{cid}"
    (PUBLIC / "data" / "press_sites.json").write_text(json.dumps(sites, ensure_ascii=False, indent=0))
    rel = BUILD / "release"
    rel.mkdir(parents=True, exist_ok=True)
    # DB: sql/schema.sql の event と同じ列
    duckdb.sql(f"""
        COPY (
          SELECT event_id, corp_no, 'press' AS event_type, theme, occurred_on, title, url, publisher,
                 match_method, source, first_seen AS fetched_at
          FROM '{ITEMS}'
        ) TO '{rel / 'event_press.parquet'}' (FORMAT parquet, COMPRESSION zstd)
    """)
    n = duckdb.sql(f"SELECT count(*), count(DISTINCT corp_no), min(occurred_on), max(occurred_on) FROM '{ITEMS}'").fetchall()[0]
    log(f"プレスリリース {n[0]}件 / {n[1]}社 / {n[2]}〜{n[3]}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("sites")
    s.add_argument("--backfill", action="store_true")
    s.add_argument("--only")
    s.add_argument("--test", action="store_true")
    s.add_argument("--no-render", action="store_true")
    p = sub.add_parser("prtimes")
    p.add_argument("--test", action="store_true")
    p.add_argument("--max-company-lookups", type=int, default=300)
    sub.add_parser("publish")
    d = sub.add_parser("debug")
    d.add_argument("urls", nargs="+")
    d.add_argument("--render", action="store_true")
    a = ap.parse_args()
    {"sites": cmd_sites, "prtimes": cmd_prtimes, "publish": cmd_publish, "debug": cmd_debug}[a.cmd](a)



def cmd_debug(args):
    """取れないサイトを調べる: ページを開いて、ニュースらしいリンクと日付のまわりの HTML を出す。"""
    f = Fetcher(render=True)
    try:
        for u in args.urls:
            st, fin, h = f.get(u, render=args.render)
            print(f"\n######## {u} -> {st} {fin} len={len(h)}")
            links = sorted(set(re.findall(r'href=["\']([^"\']*(?:news|release|press|info|topics|ir)[^"\']*)["\']', h, re.I)))
            print("  links:", links[:40])
            for m in list(DATE_RE.finditer(h))[:3]:
                print("  ~", re.sub(r"\s+", " ", h[max(0, m.start() - 500): m.end() + 400]))
            m = re.search(r"<title>(.*?)</title>", h, re.S)
            print("  title:", m.group(1).strip()[:120] if m else None)
    finally:
        f.close()


if __name__ == "__main__":
    main()
