"""人（執行役員・部長・支店長など）を会社の公表資料から集める。

有報の「役員の状況」の表は取締役・監査役だけ。執行役員以下は次の2つから取る。
  1) 有報の「役員の状況」の注記にある執行役員の一覧（scripts/yuho.py parse が yuho_exec.parquet に出す）
  2) 各社サイトの「人事異動」「役員人事」「機構改革」のお知らせ（PDF/HTML）。
     プレスリリースの収集（scripts/press.py）が持っている見出しから人事のものを選び、本文を読んで
     「新しい職・氏名・前の職」の行だけを取り出す。本文そのものは公開ファイルに入れない。

  python scripts/people.py fetch [--minutes 60] [--refetch]
      人事のお知らせを取ってきて文字にする（build/jinji_text.jsonl.gz。Actions のキャッシュに置く。公開しない）
  python scripts/people.py parse
      文字から人の行を取り出す（build/jinji_people.parquet）
  python scripts/people.py publish
      画面用 public/data/people_construction.parquet（有報の執行役員＋人事異動）と people_stats.json
  python scripts/people.py check <会社名かURLの一部> [-n 40]
      読み取り結果を見る（直すときの確認用）

個人情報: 公表された氏名・役職・所属・日付だけを持つ（生年月日・住所・顔写真は持たない）。
robots.txt を守り、同じサイトへは間隔をあけて読む。403 などで断られたサイトは迂回しない。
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
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import BUILD, PUBLIC, UA, log, now_jst, write_source_log  # noqa: E402

ITEMS = BUILD / "press_items.parquet"
TEXT = BUILD / "jinji_text.jsonl.gz"
OUT = BUILD / "jinji_people.parquet"
SLOG = "people_source_log.jsonl"
FETCH_V = 2   # 取り方を変えたら上げる（古い版で取ったものを取り直す）

# 人事のお知らせの見出し（「主要株主の異動」「本社移転」などは除く）
JINJI_TITLE = re.compile(r"人事|役員の異動|役員異動|代表取締役の異動|執行役員の異動|役員体制|新役員|機構改革|組織改正|組織変更|組織改編|ライン長")
NOT_JINJI = re.compile(r"株主の異動|親会社|子会社の異動|特定子会社|監査法人|会計監査人|受賞|表彰|株式給付|自己株式|人事制度|人事評価|人事賃金")


RADICALS = str.maketrans("⺟⺠⻄⻑⻘⻝⻤⻁⻆⻣⻩⻫⻭⻯⻲", "母民西長青食鬼虎角骨黄斉歯竜亀")


def nfkc(s) -> str:
    """NFKC に加えて、PDF から出てくる部首の文字（⻑ など）を普通の漢字にする。"""
    return unicodedata.normalize("NFKC", s or "").translate(RADICALS)


# ---------- 取得 ----------
class Getter:
    """robots.txt を守り、同じサイトへは間隔をあけてバイト列で取る（PDF も読むため）。"""

    def __init__(self, interval: float = 4.0):
        import urllib.robotparser
        self.rp_cls = urllib.robotparser.RobotFileParser
        self.robots: dict[str, object] = {}
        self.last: dict[str, float] = {}
        self.delay: dict[str, float] = {}
        self.interval = interval
        self.refused: set[str] = set()   # 403 を返したサイト（その回はもう読まない）

    @staticmethod
    def host(url: str) -> str:
        p = urllib.parse.urlsplit(url)
        return f"{p.scheme}://{p.netloc}"

    def _raw(self, url: str) -> tuple[int, str, bytes, str]:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "ja,en;q=0.5"})
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, r.geturl(), r.read(20_000_000), r.headers.get("Content-Type") or ""
        except urllib.error.HTTPError as e:
            return e.code, url, b"", ""

    def allowed(self, url: str) -> bool:
        h = self.host(url)
        if h not in self.robots:
            rp = self.rp_cls()
            try:
                st, _, body, _ = self._raw(h + "/robots.txt")
                rp.parse(body.decode("utf-8", "replace").splitlines() if st == 200 else [])
            except Exception:  # noqa: BLE001
                rp.parse([])
            self.robots[h] = rp
            cd = rp.crawl_delay(UA) or rp.crawl_delay("*")
            self.delay[h] = max(self.interval, float(cd or 0))
        return self.robots[h].can_fetch(UA, url)

    def get(self, url: str) -> tuple[int | str, str, bytes, str]:
        h = self.host(url)
        if h in self.refused:
            return "refused", url, b"", ""
        if not self.allowed(url):
            return "robots", url, b"", ""
        gap = self.delay.get(h, self.interval) - (time.time() - self.last.get(h, 0))
        if gap > 0:
            time.sleep(gap)
        self.last[h] = time.time()
        try:
            st, final, body, ctype = self._raw(url)
        except Exception as e:  # noqa: BLE001
            return f"error: {str(e)[:80]}", url, b"", ""
        if st in (401, 403, 429):
            self.refused.add(h)
        return st, final, body, ctype


def pdf_lines(b: bytes) -> list[str]:
    """PDF の文字を行ごとに。表は行ごとにセルを「 | 」でつなぐ（列の並びを残すため）。"""
    import pdfplumber

    out = []
    with pdfplumber.open(io.BytesIO(b)) as pdf:
        for page in pdf.pages[:40]:
            tables = []
            try:
                for t in page.find_tables({"vertical_strategy": "lines", "horizontal_strategy": "lines"}):
                    tables.append(t.bbox)
                    for row in t.extract():
                        cells = [re.sub(r"\s+", " ", nfkc(c or "")).strip() for c in row]
                        if any(cells):
                            out.append(" | ".join(cells))
            except Exception:  # noqa: BLE001
                tables = []
            # 表の外の文字（表の中は上で読んだので除く）
            page2 = page
            for bb in tables:
                try:
                    page2 = page2.outside_bbox(bb)
                except Exception:  # noqa: BLE001
                    pass
            txt = page2.extract_text(layout=False, x_tolerance=1.5, y_tolerance=3) or ""
            out.extend(nfkc(x).rstrip() for x in txt.splitlines() if x.strip())
            out.append("<<page>>")
    return out


def html_lines(b: bytes, ctype: str) -> list[str]:
    import lxml.html

    m = re.search(r"charset=([\w-]+)", ctype or "") or re.search(rb'charset=["\']?([\w-]+)', b[:5000])
    cs = (m.group(1).decode() if isinstance(m.group(1), bytes) else m.group(1)) if m else "utf-8"
    try:
        s = b.decode(cs, "replace")
    except LookupError:
        s = b.decode("utf-8", "replace")
    root = lxml.html.fromstring(s)
    for bad in root.xpath("//script|//style|//noscript|//header|//footer|//nav"):
        bad.drop_tree()
    main = (root.xpath("//main") or root.xpath("//article") or root.xpath("//*[@id='main' or @id='contents' or @class='main']")
            or [root.body if root.body is not None else root])[0]
    out = []
    for el in main.iter():
        if not isinstance(el.tag, str):
            continue
        if el.tag == "tr":
            cells = [re.sub(r"\s+", " ", nfkc(c.text_content())).strip() for c in el if isinstance(c.tag, str) and c.tag in ("td", "th")]
            if any(cells):
                out.append(" | ".join(cells))
        elif el.tag in ("p", "li", "h1", "h2", "h3", "h4", "h5", "dt", "dd", "div", "span", "br") and not el.xpath("ancestor::table"):
            # 子に塊を持たない要素の文字だけ（二重に数えない）
            if el.tag in ("div", "span") and el.xpath("./p|./div|./table|./ul|./li|./dl"):
                continue
            t = nfkc(el.text_content())
            for x in t.splitlines():
                x = re.sub(r"[ \t　]+", " ", x).strip()
                if x:
                    out.append(x)
    # 連続する重複を除く
    res = []
    for x in out:
        if not res or res[-1] != x:
            res.append(x)
    return res


def pdf_links(b: bytes, base: str) -> list[str]:
    """お知らせのページから、本文の PDF（「詳細はPDF」「別紙」「人事異動」の添付）へのリンク。"""
    import lxml.html

    try:
        root = lxml.html.fromstring(b)
    except Exception:  # noqa: BLE001
        return []
    for bad in root.xpath("//header|//footer|//nav"):
        bad.drop_tree()
    out = []
    for a in root.xpath("//a[@href]"):
        href = urllib.parse.urljoin(base, a.get("href"))
        if not re.search(r"\.pdf(?:$|[?#])", href, re.I) or href in out:
            continue
        if re.search(r"adobe|acrobat|guide|privacy|policy", href + nfkc(a.text_content()), re.I):
            continue
        if urllib.parse.urlsplit(href).netloc != urllib.parse.urlsplit(base).netloc:
            continue
        out.append(href)
    return out[:4]


def text_load() -> dict[str, dict]:
    d = {}
    if TEXT.exists():
        with gzip.open(TEXT, "rt", encoding="utf-8") as f:
            for line in f:
                r = json.loads(line)
                d[r["url"]] = r
    return d


def text_save(d: dict[str, dict]):
    TEXT.parent.mkdir(parents=True, exist_ok=True)
    tmp = TEXT.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        for r in d.values():
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    tmp.replace(TEXT)


def jinji_items() -> list[dict]:
    import duckdb

    if not ITEMS.exists():
        log("press_items.parquet がありません")
        return []
    rows = duckdb.sql(f"SELECT corp_no, company, occurred_on, title, url FROM '{ITEMS}' "
                      "WHERE corp_no IS NOT NULL AND url IS NOT NULL ORDER BY occurred_on DESC").fetchall()
    out, seen = [], set()
    for corp, comp, d, title, url in rows:
        t = nfkc(title)
        if not JINJI_TITLE.search(t) or NOT_JINJI.search(t) or url in seen:
            continue
        seen.add(url)
        out.append({"corp_no": corp, "company": comp, "date": str(d) if d else None, "title": t, "url": url})
    return out


def cmd_fetch(a):
    started = now_jst()
    deadline = time.time() + a.minutes * 60
    items = jinji_items()
    have = text_load()
    todo = [x for x in items if a.refetch or x["url"] not in have or have[x["url"]].get("v", 1) < FETCH_V
            or have[x["url"]].get("status") not in (200, "robots") and have[x["url"]].get("tries", 0) < 3]
    if a.only:
        todo = [x for x in todo if a.only in x["company"]]
    log(f"[fetch] 人事のお知らせ {len(items)} 件（未取得 {len(todo)} 件）")
    g = Getter()
    ok = ng = 0
    for i, x in enumerate(todo):
        if time.time() > deadline:
            log("[fetch] 時間切れ。残りは次回")
            break
        st, final, body, ctype = g.get(x["url"])
        lines, kind = [], ""
        if st == 200 and body:
            try:
                if body[:5] == b"%PDF-" or "pdf" in ctype.lower():
                    lines, kind = pdf_lines(body), "pdf"
                else:
                    lines, kind = html_lines(body, ctype), "html"
                    # 本文が添付の PDF にあるページ（「詳細はPDFをご参照ください」）は PDF も読む
                    for pu in pdf_links(body, final):
                        st2, _, b2, ct2 = g.get(pu)
                        if st2 == 200 and b2[:5] == b"%PDF-":
                            lines += ["<<pdf>> " + pu] + pdf_lines(b2)
                            kind = "html+pdf"
            except Exception as e:  # noqa: BLE001
                st = f"error: parse {str(e)[:60]}"
        prev = have.get(x["url"], {})
        have[x["url"]] = {**x, "status": st, "final_url": final, "kind": kind, "lines": lines[:3000],
                          "fetched_at": now_jst().isoformat(), "v": FETCH_V, "tries": prev.get("tries", 0) + (0 if st == 200 else 1)}
        ok += st == 200
        ng += st != 200
        if (i + 1) % 25 == 0:
            log(f"[fetch] {i + 1}/{len(todo)} ok={ok} ng={ng}")
            text_save(have)
    text_save(have)
    if g.refused:
        print(f"::warning::断られたサイト（迂回しない）: {', '.join(sorted(g.refused))}")
    write_source_log({"run_id": started.isoformat(), "source": "jinji_fetch", "url": "", "started_at": started,
                      "finished_at": now_jst(), "rows_in": ok, "status": "ok" if ok or not ng else "error",
                      "message": f"ng={ng} refused={sorted(g.refused)}"}, SLOG)
    log(f"[fetch] ok={ok} ng={ng}")


# ---------- 読み取り: 「新しい職・氏名・前の職」 ----------
def yuho_mod():
    import yuho  # 執行役員の役位・氏名の読み方は有報と共通
    return yuho


SPACED = re.compile(r"(?<![^\s|])((?:[々぀-ヿ一-鿿] ){2,}[々぀-ヿ一-鿿])(?![^\s|])")
READING = re.compile(r"[(（][぀-ゟ゠-ヿ\s・]+[)）]")   # 氏名の読み（ふりがな）
MARKS = re.compile(r"^[\s▽▼■□◆◇●○・※*＊>＞〇]+")
JP = r"[々぀-ヿ一-鿿（）()]"


def tidy_line(x: str) -> str:
    """「取 締 役」「西 村 祐」のように1文字ずつ空いたものを詰める。"""
    return SPACED.sub(lambda m: m.group(1).replace(" ", ""), nfkc(x))


def tidy_post(x: str) -> str:
    x = MARKS.sub("", nfkc(x or "")).strip()
    x = re.sub(r"^(?:[\u3040-\u309f]+\s+)+", "", x)                  # 先頭のふりがな
    x = re.sub(r"^[(（]?(?:再任|重任)[)）]?\s*", "", x)
    if re.fullmatch(r"[-―‐－—ー\s]*", x):
        return ""
    x = re.sub(rf"(?<={JP}) (?={JP})", "", x)          # 折り返しで入った空白
    x = re.sub(r"\s*[▽▼■◆]\s*", " ", x)
    x = re.sub(r"\s+", " ", x).strip(" |")
    if re.fullmatch(r"[(（].*[)）]", x) and x.count("(") + x.count("（") == 1:
        x = x[1:-1].strip()
    return x


def split_name(cell: str) -> tuple[str, str]:
    """氏名の欄から (氏名, 前に付いた役位など)。「常務執行役員 伊藤 賢治」→ ("伊藤賢治", "常務執行役員")"""
    Y = yuho_mod()
    c = READING.sub("", MARKS.sub("", nfkc(cell))).strip()
    c = re.sub(r"^[(（](?:昇格|昇任|新任|再任|重任|退任|就任)[)）]\s*", "", c)
    toks = [t for t in c.split() if not re.fullmatch(r"[\u3040-\u309f]+", t)]   # ふりがなの語は除く
    if not toks or re.search(r"以上|出身|略歴|生年|所有|株式|氏名|記|各位|担当|部長|支店|本部|会社", toks[-1]):
        return "", ""
    if not toks:
        return "", ""
    for k in (2, 1, 3):
        if len(toks) >= k:
            name = "".join(toks[-k:])
            pre = " ".join(toks[:-k])
            if re.search(r"以上|出身|略歴|生年|氏名|各位", name):
                continue
            if Y.looks_name(name) and (k > 1 or len(name) >= 3 or not pre) and all(len(t) <= 4 for t in toks[-k:]):
                return name, pre
    return "", ""


HEAD_KEYS = {
    "name": re.compile(r"^氏名"),
    "cont": re.compile(r"継続"),
    "old": re.compile(r"^(?:旧|現|解かれる|異動前|前)"),
    "new": re.compile(r"^(?:新|異動後|役職|役位|職名|就任)"),
    "duty": re.compile(r"担当"),
}


def header_map(cells: list[str]) -> dict[str, int] | None:
    sq = [re.sub(r"[\s()（）<>＜＞〈〉【】\[\]]+", "", c) for c in cells]
    if not any(x.startswith("氏名") for x in sq):
        return None
    m = {}
    for i, x in enumerate(sq):
        for k, rx in HEAD_KEYS.items():
            if k not in m and rx.search(x):
                m[k] = i
                break
    return m if "name" in m and len(m) >= 2 else None


DATE_FULL = re.compile(r"((?:19|20)\d{2})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*(?:付|予定|開催予定の定時株主総会)")
DATE_MD = re.compile(r"(?:発令日\s*[:：]?\s*|(?<![\d年]))(\d{1,2})\s*月\s*(\d{1,2})\s*日\s*付")
DATE_HATSUREI = re.compile(r"(?:発令日|就任予定日|異動日)\s*[:：]?\s*(?:((?:19|20)\d{2})\s*年\s*)?(\d{1,2})\s*月\s*(\d{1,2})\s*日")


def effective_date(lines: list[str], announced: dt.date | None) -> dt.date | None:
    text = " ".join(lines[:400])
    for rx in (DATE_HATSUREI, DATE_FULL):
        m = rx.search(text)
        if m and m.group(1):
            try:
                return dt.date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
            except ValueError:
                pass
    m = DATE_HATSUREI.search(text) or DATE_MD.search(text)
    if m and announced:
        mo, d = (int(m.group(2)), int(m.group(3))) if m.re is DATE_HATSUREI else (int(m.group(1)), int(m.group(2)))
        y = announced.year + (1 if mo < announced.month - 3 else 0)
        try:
            return dt.date(y, mo, d)
        except ValueError:
            pass
    return announced


CONTEXT = re.compile(r"^(?:[(（]?\d+[)）.．]|[①-⑳]|[ア-ン][.．])?\s*(新任|退任|昇任|昇格|重任|就任|新任候補)(?:予定)?\s*(.{0,20}?)(?:候補者?)?(?:の件)?\s*$")


def parse_doc(r: dict) -> list[dict]:
    Y = yuho_mod()
    ann = dt.date.fromisoformat(r["date"]) if r.get("date") else None
    lines = [tidy_line(x) for x in r.get("lines", [])]
    eff = effective_date(lines, ann)
    rows: dict[tuple, dict] = {}

    def add(name, new, old, cont, how):
        # 「新しい職」の欄の頭に姓がずれて入った行（「加藤 執行役員 | 久典」）は、姓を氏名に戻す
        m = re.match(r"^\s*([\u4e00-\u9fff]{1,3})\s+((?:代表|取締|執行|監査|常務|専務|技術|社外|理事|退任|非常勤).*)$", nfkc(new or ""))
        if m and len(name) <= 3:
            name, new = m.group(1) + name, m.group(2)
        mc = re.fullmatch(r"\s*([\u4e00-\u9fff]{1,3})\s*", nfkc(cont or ""))
        if mc and len(name) <= 3:   # 姓が「継続する職」の列にずれた行
            name, cont = mc.group(1) + name, ""
        new, old, cont = tidy_post(new), tidy_post(old), tidy_post(cont)
        if not name or not (new or old) or re.search(r"以上|出身|略歴|氏名|社長|会長|顧問|異動|新任|退任|役員|監査|取締|理事|部長|相談", name):
            return
        if not yuho_mod().looks_name(name):
            return
        if re.search(r"[\u4e00-\u9fff]", name) and re.search(r"[\u3040-\u309f]", name):   # 「藤井ふじい孝たかし」（ふりがな混じり）
            return
            return
        if re.search(r"氏名|新職|旧職|役職", new + old) and len(new + old) < 8:
            return
        key = (name, new)
        rows[key] = {"name": name, "post_new": (f"{cont} {new}".strip() if cont and cont not in new else new)[:200],
                     "post_old": old[:200], "how": how}

    head = None
    ctx = None
    for x in lines:
        if x.startswith("<<"):
            if x.startswith("<<pdf>>"):
                head = None
            continue
        if " | " in x:
            cells = [c.strip() for c in x.split(" | ")]
            h = header_map(cells)
            if h:
                head = h
                continue
            if head and len(cells) > head["name"]:
                get = lambda k: cells[head[k]] if k in head and head[k] < len(cells) else ""  # noqa: E731
                name, pre = split_name(get("name"))
                if name:
                    new = get("new") or (ctx or "")
                    if "duty" in head and get("duty") and "new" in head:
                        new = f"{new} {get('duty')}"
                    add(name, new, get("old"), " ".join(z for z in (pre, get("cont")) if z), "table")
            continue
        # 表の外: 「(1) 新任取締役候補」の下に氏名だけが並ぶ書き方
        m = CONTEXT.match(re.sub(r"\s+", "", x))
        if m:
            what = m.group(2) or ""
            ctx = "退任" + (f"（{what}）" if what else "") if m.group(1) == "退任" else (what or m.group(1)) + ("（予定）" if "候補" in x or "予定" in x else "")
            continue
        name, pre = split_name(x)
        if ctx and name and not pre:
            add(name, ctx if not ctx.startswith("退任") else "退任", ctx[3:-1] if ctx.startswith("退任（") else "", "", "list")
            continue
        if not re.match(r"[぀-ヿ一-鿿]", x):
            ctx = None if len(x) > 30 else ctx
        # 体制の一覧: 「専務執行役員 仲田 裕一 渉外室、総務部…」
        mm = re.match(r"^[※*＊]?(" + Y.EXEC_TITLE + r"|(?:代表)?取締役(?:社長|会長|副社長|専務|常務)?|(?:常任|常勤)?監査役)\s+(.*)$", x)
        if mm:
            toks = mm.group(len(mm.groups())).split()
            nm, used = Y.name_from_tokens(toks)
            if nm:
                add(nm, f"{mm.group(1)} {' '.join(toks[used:])}", "", "", "roster")
    out = []
    for v in rows.values():
        out.append({"corp_no": r["corp_no"], "company": r["company"], "announced_on": ann, "effective_on": eff,
                    "doc_title": r["title"], "url": r["url"], **v})
    return out


def cmd_parse(a):
    import duckdb

    have = text_load()
    rows = []
    for r in have.values():
        if r.get("status") != 200:
            continue
        try:
            rows.extend(parse_doc(r))
        except Exception as e:  # noqa: BLE001
            log(f"[parse] 読めない: {r['url']}: {e}")
    con = duckdb.connect()
    cols = ["corp_no", "company", "announced_on", "effective_on", "name", "post_new", "post_old", "doc_title", "url", "how"]
    con.execute("CREATE TABLE j (corp_no VARCHAR, company VARCHAR, announced_on DATE, effective_on DATE, name VARCHAR, "
                "post_new VARCHAR, post_old VARCHAR, doc_title VARCHAR, url VARCHAR, how VARCHAR)")
    if rows:
        con.executemany(f"INSERT INTO j VALUES ({','.join('?' * len(cols))})", [[x.get(c) for c in cols] for x in rows])
    OUT.parent.mkdir(parents=True, exist_ok=True)
    con.execute(f"COPY j TO '{OUT}' (FORMAT parquet, COMPRESSION zstd)")
    pub = PUBLIC / "data"
    con.execute(f"""COPY (SELECT corp_no, announced_on, effective_on, name, post_new, post_old, doc_title, url FROM j
                          ORDER BY corp_no, effective_on DESC, url, name)
                    TO '{pub / "jinji_construction.parquet"}' (FORMAT parquet, COMPRESSION zstd)""")
    docs = sum(1 for r in have.values() if r.get("status") == 200)
    used = len({x["url"] for x in rows})
    stats = {"built_at": now_jst().isoformat(), "docs": len(have), "docs_ok": docs, "docs_with_people": used,
             "rows": len(rows), "companies": len({x["corp_no"] for x in rows}),
             "by_company": {c: n for c, n in con.sql("SELECT company, count(*) FROM j GROUP BY 1 ORDER BY 2 DESC").fetchall()},
             "refused_or_failed": sorted({r["company"] for r in have.values() if r.get("status") != 200})}
    (pub / "jinji_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1))
    log(json.dumps({k: v for k, v in stats.items() if k != "by_company"}, ensure_ascii=False))


def cmd_check(a):
    have = text_load()
    for r in have.values():
        if a.q not in r["company"] and a.q not in r["url"]:
            continue
        rs = parse_doc(r) if r.get("status") == 200 else []
        print("=" * 60, r["date"], r["title"], r["url"], r.get("status"), f"{len(rs)}人")
        for x in rs[: a.n]:
            print("  ", x["effective_on"], x["name"], "|", x["post_new"], "|", x["post_old"], "|", x["how"])


def cmd_dump(a):
    """確認用: 取ってきた文字を会社ごとに数件ずつファイルに書く。"""
    have = text_load()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    by = {}
    for r in have.values():
        by.setdefault(r["company"], []).append(r)
    summary = []
    for comp, rs in by.items():
        rs.sort(key=lambda r: r.get("date") or "", reverse=True)
        summary.append({"company": comp, "n": len(rs), "ok": sum(r["status"] == 200 for r in rs),
                        "status": sorted({str(r["status"]) for r in rs})})
        with open(out / f"{re.sub(r'[^0-9A-Za-zぁ-んァ-ヶ一-龥]', '_', comp)}.txt", "w", encoding="utf-8") as f:
            for r in [r for r in rs if r["status"] == 200][: a.n]:
                f.write(f"##### {r['date']} {r['title']} {r['url']} ({r['kind']})\n")
                f.write("\n".join(r["lines"][:400]) + "\n\n")
    (out / "_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("fetch")
    s.add_argument("--minutes", type=float, default=60)
    s.add_argument("--refetch", action="store_true")
    s.add_argument("--only", default="")
    s = sub.add_parser("dump")
    s.add_argument("out")
    s.add_argument("-n", type=int, default=4)
    sub.add_parser("parse")
    s = sub.add_parser("check")
    s.add_argument("q")
    s.add_argument("-n", type=int, default=40)
    a = ap.parse_args()
    {"fetch": cmd_fetch, "dump": cmd_dump, "parse": cmd_parse, "check": cmd_check}[a.cmd](a)


if __name__ == "__main__":
    main()
