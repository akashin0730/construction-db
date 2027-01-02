"""建設業ニュースの収集: 業界紙・官公庁・海外媒体の RSS（毎日）と、過去分（WordPress の公開API）。

本文は保存しない。1記事 = 見出し・日付・URL・媒体名。見出しから関連企業（法人番号）とテーマを付ける。

  python scripts/news.py daily                 # 各媒体の RSS を取る
  python scripts/news.py backfill [--source decn] [--max-pages N]   # 過去分（WordPress 公開API がある媒体）
  python scripts/news.py deep [--theme ai]     # テーマの深掘り: 公開APIの検索で、そのテーマの過去の見出しを掘り起こす
                                               （--theme を省くと今日の曜日のテーマ。ontology/deep.yaml）
  python scripts/news.py gaps                  # 見出しがほとんど無い会社・語を検索して埋める（scripts/coverage.py が選ぶ）
  python scripts/news.py build                 # 名寄せ・テーマ付けして Parquet を作る

置き場所:
  build/news_raw.jsonl          取得した記事（追記。Releases の data-latest に news_raw.jsonl.gz として置く）
  build/news_articles.parquet   1行=1記事（テーマ・関連企業つき。Releases）
  public/data/news.parquet      画面用: 全記事（検索窓のニュース欄）
  public/data/news_construction.parquet  画面用: 1行=1記事×1社（会社の詳細に出す）
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import html
import json
import re
import time
import unicodedata
import urllib.parse
import xml.etree.ElementTree as ET
from email.utils import parsedate_to_datetime
import datetime as dt

from common import BUILD, PUBLIC, ROOT, JST, http_get, log, now_jst, write_source_log

SCRIPTS = ROOT / "scripts"
RAW = BUILD / "news_raw.jsonl"
RAW_GZ = BUILD / "news_raw.jsonl.gz"


def load_sources() -> dict:
    return json.loads((SCRIPTS / "news_sources.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- 記事の形

# 文字化け（UTF-8 を cp1252 として読んで二重に符号化したもの。例: SnÃ¸hetta）を部分ごとに戻す
MOJIBAKE = re.compile("[\u00c2-\u00f4][\u0080-\u00bf\u0152\u0153\u0160\u0161\u0178\u017d\u017e\u0192\u02c6\u02dc\u2013-\u203a\u20ac\u2122]{1,3}")


def _unmojibake(m: re.Match) -> str:
    try:
        return m.group(0).encode("cp1252").decode("utf-8")
    except UnicodeError:
        return m.group(0)


def clean(s: str | None) -> str:
    s = html.unescape(re.sub(r"<[^>]+>", "", s or ""))
    s = MOJIBAKE.sub(_unmojibake, s)
    return re.sub(r"\s+", " ", s).strip()


def canon_url(u: str) -> str:
    """同じ記事を1つにまとめるための URL（utm などを外す）。"""
    p = urllib.parse.urlsplit(u.strip())
    q = [(k, v) for k, v in urllib.parse.parse_qsl(p.query, keep_blank_values=True)
         if not k.lower().startswith(("utm_", "n_cid", "fbclid", "gclid", "rss"))]
    return urllib.parse.urlunsplit((p.scheme.lower() or "https", p.netloc.lower(), p.path, urllib.parse.urlencode(q), ""))


def parse_date(s: str | None) -> str | None:
    """RSS / Atom / WordPress の日付を JST の ISO 文字列に。"""
    if not s:
        return None
    s = s.strip()
    try:
        d = parsedate_to_datetime(s)
    except (TypeError, ValueError, IndexError):
        try:
            d = dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
        except ValueError:
            return None
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    if d.year < 1995:  # 日付の入っていない記事（1970-01-01 など）
        return None
    return d.astimezone(JST).replace(microsecond=0).isoformat()


def article(src: dict, url: str, title: str, published: str | None, via: str) -> dict | None:
    title = clean(title)
    if not url or not title:
        return None
    url = canon_url(html.unescape(url))
    return {"id": hashlib.sha1(url.encode()).hexdigest()[:16], "url": url, "title": title,
            "published_at": published, "source": src["id"], "media": src["media"], "kind": src["kind"],
            "lang": src["lang"], "via": via, "fetched_at": now_jst().isoformat()}


def local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def parse_feed(body: bytes) -> list[tuple[str, str, str | None]]:
    """RSS 2.0 / RSS 1.0(RDF) / Atom をまとめて読む。→ [(url, title, date)]"""
    m = re.match(rb'<\?xml[^>]*encoding=["\']([\w-]+)["\']', body.lstrip())
    enc = (m.group(1).decode() if m else "utf-8").lower()
    if enc not in ("utf-8", "utf8"):  # ElementTree は Shift_JIS などを読めないので先に文字列にする（国交省）
        body = re.sub(rb"^\s*<\?xml[^>]*\?>", b"", body).decode(enc, "replace").encode("utf-8")
    root = ET.fromstring(body)
    out = []
    for el in root.iter():
        if local(el.tag) not in ("item", "entry"):
            continue
        f: dict[str, str] = {}
        for c in el:
            n = local(c.tag)
            if n == "link":
                f.setdefault("link", (c.text or "").strip() or c.get("href", ""))
            elif n in ("title", "pubdate", "date", "published", "updated", "guid"):
                f.setdefault(n, (c.text or "").strip())
        url = f.get("link") or (f.get("guid") if (f.get("guid") or "").startswith("http") else "")
        if not url and el.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about"):
            url = el.get("{http://www.w3.org/1999/02/22-rdf-syntax-ns#}about")
        date = f.get("pubdate") or f.get("date") or f.get("published") or f.get("updated")
        out.append((url, f.get("title", ""), parse_date(date)))
    return out


def keep(src: dict, title: str, filters: dict) -> bool:
    flt = src.get("filter")
    return not flt or re.search(filters[flt], unicodedata.normalize("NFKC", title)) is not None


_seen: set[str] | None = None


def append_raw(rows: list[dict]) -> int:
    """まだ持っていない記事だけ追記する。→ 追記した件数"""
    global _seen
    BUILD.mkdir(parents=True, exist_ok=True)
    if _seen is None:
        _seen = set()
        if RAW.exists():
            with open(RAW, encoding="utf-8") as f:
                _seen = {json.loads(line)["id"] for line in f if line.strip()}
    n = 0
    with open(RAW, "a", encoding="utf-8") as f:
        for r in rows:
            if r["id"] in _seen:
                continue
            _seen.add(r["id"])
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
            n += 1
    return n


def restore_raw() -> None:
    """Releases から落とした news_raw.jsonl.gz を作業用の news_raw.jsonl に戻す。"""
    if RAW_GZ.exists() and not RAW.exists():
        RAW.write_bytes(gzip.decompress(RAW_GZ.read_bytes()))


# ---------------------------------------------------------------- 取得

def wp_page(src: dict, url: str, page: int, filters: dict, search: str | None = None, via: str = "wp_rest") -> tuple[list[dict], int]:
    """WordPress 公開API の1ページ（100件）。search を渡すとその語の検索結果。→ (残す記事, APIが返した件数)"""
    sq = f"&search={urllib.parse.quote(search)}" if search else ""
    body = http_get(f"{url}?per_page=100&page={page}&orderby=date&order=desc&_fields=id,date_gmt,date,link,title{sq}", timeout=90)
    posts = json.loads(body)
    rows = []
    for p in posts:
        d = parse_date(p["date_gmt"] + "Z") if p.get("date_gmt") else parse_date(p.get("date"))
        a = article(src, p.get("link", ""), (p.get("title") or {}).get("rendered", ""), d, via)
        if a and keep(src, a["title"], filters):
            rows.append(a)
    return rows, len(posts)


def cmd_daily(max_wp_pages: int = 10) -> None:
    """毎日: WordPress の媒体は公開APIで既知の記事に当たるまで、それ以外は RSS。"""
    restore_raw()
    cfg = load_sources()
    total = 0
    for src in cfg["sources"]:
        t0, new, how = now_jst(), 0, "rss"
        try:
            bf = src.get("backfill") or {}
            if bf.get("type") == "wp_rest":
                how = "wp_rest"
                for page in range(1, max_wp_pages + 1):
                    rows, got = wp_page(src, bf["url"], page, cfg["filters"])
                    added = append_raw(rows)
                    new += added
                    if got < 100 or added == 0:
                        break
                    time.sleep(2)
            else:
                items = parse_feed(http_get(src["feed"], timeout=60))
                new = append_raw([a for u, t, d in items if keep(src, clean(t), cfg["filters"])
                                  and (a := article(src, u, t, d, "rss"))])
            total += new
            log(f"{src['id']}: 新規 {new} 件（{how}）")
            write_source_log({"source": f"news_{src['id']}", "url": src["feed"], "started_at": t0,
                              "finished_at": now_jst(), "status": "ok", "rows": new, "via": how}, "news_source_log.jsonl")
        except Exception as e:  # noqa: BLE001  1媒体の失敗で全体を止めない
            log(f"::warning::{src['id']}: {e}")
            write_source_log({"source": f"news_{src['id']}", "url": src["feed"], "started_at": t0,
                              "finished_at": now_jst(), "status": "error", "message": str(e)[:300]}, "news_source_log.jsonl")
        time.sleep(1)
    log(f"合計 新規 {total} 件")


def cmd_backfill(only: str | None, max_pages: int, interval: float) -> None:
    """WordPress の公開API（/wp-json/wp/v2/posts）で過去記事の見出しを新しい順に最後までたどる。"""
    restore_raw()
    cfg = load_sources()
    for src in cfg["sources"]:
        bf = src.get("backfill")
        if not bf or (only and src["id"] != only) or bf["type"] != "wp_rest" or (bf.get("deep_only") and not only):
            continue
        t0, n, page = now_jst(), 0, 1
        while page <= max_pages:
            try:
                rows, got = wp_page(src, bf["url"], page, cfg["filters"])
            except Exception as e:  # noqa: BLE001  最後のページの先は 400 が返る
                log(f"{src['id']} page {page}: {e}")
                break
            n += append_raw(rows)
            if page % 10 == 0 or got < 100:
                log(f"{src['id']}: page {page} まで 新規 {n} 件（このページの最古 {rows[-1]['published_at'] if rows else '-'}）")
            if got < 100:
                break
            page += 1
            time.sleep(interval)
        log(f"{src['id']}: 過去分 新規 {n} 件")
        write_source_log({"source": f"news_{src['id']}_backfill", "url": bf["url"], "started_at": t0,
                          "finished_at": now_jst(), "status": "ok", "rows": n, "pages": page}, "news_source_log.jsonl")


def deep_plan(theme: str | None) -> list[dict]:
    """ontology/deep.yaml から、指定テーマ（なければ今日の曜日のテーマ）の深掘り計画"""
    import theme_deep  # scripts/ にある（python scripts/news.py で動かすので読める）
    return [theme_deep.plan_of(theme)] if theme else theme_deep.today_plans()


def cmd_deep(theme: str | None, max_pages: int, interval: float) -> None:
    """テーマの深掘り: WordPress の公開APIがある媒体を、テーマの語で検索して過去の見出しを掘り起こす。
    日本語の媒体には全部の語、英語の媒体には英字だけの語を使う。1語あたり max_pages ページ（1ページ100件）まで。"""
    restore_raw()
    cfg = load_sources()
    plans = deep_plan(theme)
    if not plans:
        log("今日は深掘りするテーマが無い（週のまとめの日）")
        return
    for plan in plans:
        words = plan.get("search") or []
        log(f"深掘り: {plan['theme']}（{len(words)} 語）")
        for src in cfg["sources"]:
            bf = src.get("backfill") or {}
            if bf.get("type") != "wp_rest":
                continue
            ws = words if src["lang"] == "ja" else [w for w in words if re.fullmatch(r"[A-Za-z0-9 .\-]+", w)]
            t0, n, calls = now_jst(), 0, 0
            for w in ws:
                for page in range(1, max_pages + 1):
                    try:
                        rows, got = wp_page(src, bf["url"], page, cfg["filters"], search=w, via=f"deep:{plan['theme']}")
                    except Exception as e:  # noqa: BLE001  検索結果の最後のページの先は 400
                        if page == 1:
                            log(f"::warning::{src['id']} 「{w}」: {e}")
                        break
                    calls += 1
                    n += append_raw(rows)
                    time.sleep(interval)
                    if got < 100:
                        break
            log(f"  {src['id']}: {len(ws)} 語・{calls} 回 → 新規 {n} 件")
            write_source_log({"source": f"news_{src['id']}_deep", "url": bf["url"], "started_at": t0, "finished_at": now_jst(),
                              "status": "ok", "rows": n, "theme": plan["theme"], "words": len(ws)}, "news_source_log.jsonl")


def cmd_gaps(interval: float, limit: int) -> None:
    """取れていない情報の穴埋め: 見出しがほとんど無い会社・語（scripts/coverage.py）を、公開APIがある媒体で検索する。
    検索は本文にも当たるので、見出しにその名前が出ている記事だけを足す。1語あたり1ページ（新しい順に100件）。"""
    import coverage
    restore_raw()
    cfg = load_sources()
    terms = coverage.search_terms(limit=limit)
    found = {x["term"]: [0, 0, 0] for x in terms}   # 検索で出た数・見出しに名前があった数・新しく足した数
    for src in cfg["sources"]:
        bf = src.get("backfill") or {}
        if bf.get("type") != "wp_rest":
            continue
        t0, n, errors, msg = now_jst(), 0, 0, ""
        ts = terms if src["lang"] == "ja" else [x for x in terms if x["term"].isascii()]
        for x in ts:
            try:
                got, _ = wp_page(src, bf["url"], 1, cfg["filters"], search=x["term"], via="gaps")
                hit = [a for a in got if re.search(x["regex"], unicodedata.normalize("NFKC", a["title"]))]
                add = append_raw(hit)
                n += add
                found[x["term"]] = [p + q for p, q in zip(found[x["term"]], (len(got), len(hit), add))]
            except Exception as e:  # noqa: BLE001  1語の失敗で全体を止めない
                errors, msg = errors + 1, str(e)[:300]
                log(f"::warning::{src['id']} 「{x['term']}」: {e}")
            time.sleep(interval)
        write_source_log({"source": f"news_{src['id']}_gaps", "url": bf["url"], "started_at": t0, "finished_at": now_jst(),
                          "status": "error" if ts and errors == len(ts) else "ok", "message": msg, "rows": n, "words": len(ts)}, "news_source_log.jsonl")
    log("穴埋めの検索（検索で出た数→見出しに名前→新しく足した）: " + "、".join(f"{k} {a}→{b}→{c}" for k, (a, b, c) in found.items()))


# ---------------------------------------------------------------- 名寄せとテーマ

CORP_WORDS = re.compile(r"株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人|\(株\)|\(有\)|㈱|㈲")
# 会社名として短すぎる・一般語と紛れるもの（見出しに出ても会社とは限らない）
# 「地名や一般語＋業種語」だけの商号（東京建設、日本工業 など）は見出しの一般語と紛れるので使わない
GENERIC = re.compile(
    r"^(日本|全国|東日本|西日本|東北|関東|関西|中部|北陸|近畿|中国|四国|九州|北海道|沖縄|首都|中央|第一|総合|国際|"
    r"[^\W\d_]{1,3}?[都道府県市])?"
    r"(建設|工業|工務店|興業|産業|開発|技研|技建|設備|電気|電設|工事|土木|建築|住宅|ホーム|ハウス|サービス|システム|"
    r"エンジニアリング|コンサルタント|不動産|総合|企画|管理|技術|設計|リフォーム|塗装|解体|運輸|商事|商会|組|協会|連合会|"
    r"共同|木造|空調|衛生|給排水|水道|舗装|防水|内装|外装|鉄骨|鉄筋|基礎|型枠|足場|造園|緑化|環境|安全|品質|防災|耐震|免震|"
    r"ICT|IT|DX|BIM|AI|IoT|ロボット|ドローン|デジタル|情報|通信|機械|重機|リース|レンタル|測量|調査|地質|"
    r"マンション|ビル|都市|インフラ|道路|橋梁|トンネル|港湾|河川|土地|資材|建材|木材|コンクリート|生コン|セメント|"
    r"再生|新築|改修|修繕|保全|維持|点検|施工|現場|職人|人材|未来|創造|サポート|ソリューション|テクノ|プランニング|ワークス|キャリア|マスター|新棟|新築工事)+$")
PREFS = "北海道 青森 岩手 宮城 秋田 山形 福島 茨城 栃木 群馬 埼玉 千葉 東京 神奈川 新潟 富山 石川 福井 山梨 長野 岐阜 静岡 愛知 三重 " \
        "滋賀 京都 大阪 兵庫 奈良 和歌山 鳥取 島根 岡山 広島 山口 徳島 香川 愛媛 高知 福岡 佐賀 長崎 熊本 大分 宮崎 鹿児島 沖縄".split()
# 登記の商号でも、ふつうの言葉と同じもの（英単語だけ・短いカタカナ語だけ）は、上場会社（LIXIL・アズビルなど）でなければ
# 見出しの会社と見なさない（「Best」「Center」「オフィス」「センター」「ショベル」などが記事の中の一般語に当たっていた）
COMMON_WORD = re.compile(r"[A-Za-z][A-Za-z.&'\-]*|[ァ-ヶー]{2,5}")
# 実在する商号だが、見出しではふつうの言葉・役所・催し・別の会社の一部として出るもの（見出しを見て確かめたもの。
# 怪しい名前は scripts/coverage.py の「見出しに多いのに業界区分に無い名前」に毎日出る）
NOT_COMPANY = set("""まちづくり リニューアル ハウスメーカー モデルハウス ガイドライン レジリエンス 住宅企業 スマートハウス プロポーザル スポーツ施設
ふれあい 道路整備 プライムライフ シンクタンク ワンストップ まちなみ ハイウェイテクノ 省エネ住宅 あんしん 高齢者住宅 住宅販売 ユナイテッド
建築研究所 タスクフォース リフォーム市場 ウェルビーイング 住宅ポイント DC建設 建築文化 テクノストラクチャー 産業振興 グッドデザイン ならでは
土地活用 優良建設 ふるさと ライブネット アップデート リアルタイム おかざき スペース エコソリューション シティ開発 アイデンティ センチュリー""".split())
SHORT_BOUND = "、。・／/「」『』（）()〔〕【】 　,:：ら が は の と や も へ に を で JV"


def build_matcher():
    """見出し→法人番号。辞書は (1) groups.json の略称・別名 (2) 画面用の建設関連会社の商号（法人格を除いて4文字以上・同名が1社だけ）。"""
    import ahocorasick
    import duckdb

    groups = json.loads((PUBLIC / "data" / "groups.json").read_text(encoding="utf-8"))["groups"]
    alias: dict[str, set[str]] = {}
    group_of: dict[str, set[str]] = {}
    for g in groups:
        for m in g["members"]:
            group_of.setdefault(m["corp_no"], set()).add(g["id"])
            for a in [m["short"], *m.get("aliases", []), *m.get("aliases_en", [])]:
                alias.setdefault(unicodedata.normalize("NFKC", a), set()).add(m["corp_no"])
    rows = duckdb.sql(f"""
        SELECT corp_no, name, coalesce(official, false) AS official, sec_code IS NOT NULL AS listed
        FROM '{PUBLIC / "data" / "companies_construction.parquet"}'""").fetchall()
    by_name: dict[str, list[tuple[str, bool, bool]]] = {}
    for corp, name, official, listed in rows:
        k = CORP_WORDS.sub("", unicodedata.normalize("NFKC", name or "")).replace(" ", "").strip()
        if len(k) >= 4 and k not in NOT_COMPANY and not GENERIC.match(k) and not any(GENERIC.match(k[len(p):]) for p in PREFS if k.startswith(p)) \
                and (listed or not COMMON_WORD.fullmatch(k)):
            by_name.setdefault(k, []).append((corp, official, listed))
    A = ahocorasick.Automaton()
    for k, lst in by_name.items():
        if len(lst) == 1:
            A.add_word(k, (k, lst[0][0], False, False))
        else:  # 同名が複数: 上場1社だけ、または許可・EDINET の会社が1社だけなら採る
            for pick in ([c for c, _, li in lst if li], [c for c, o, _ in lst if o]):
                if len(pick) == 1:
                    A.add_word(k, (k, pick[0], False, False))
                    break
    for a, corps in alias.items():
        if len(corps) == 1:
            A.add_word(a, (a, next(iter(corps)), len(a) <= 3, True))
    A.make_automaton()
    return A, group_of


def script(c: str) -> str:
    """文字の種類（語の切れ目の判定用）。ひらがな・記号は空文字。"""
    if "\u30a1" <= c <= "\u30ff" and c != "・":   # 中黒は区切り（「人事異動・テノックス」）
        return "kata"
    if "\u4e00" <= c <= "\u9fff" or c in "々〆":
        return "kanji"
    if c.isascii() and c.isalnum():
        return "latin"
    return ""


def match_companies(A, title: str, dict_only: bool = False) -> list[tuple[str, str]]:
    """見出し→[(法人番号, 当たった語)]。dict_only は辞書（groups.json）の会社だけ（英語の見出し用。登記の商号は英単語と紛れる）"""
    t = unicodedata.normalize("NFKC", title)
    found = []
    for end, (word, corp, short, from_dict) in A.iter_long(t):
        if dict_only and not from_dict:
            continue
        start = end - len(word) + 1
        if short:  # 「鹿島」「大林」のような短い別名は、前後が区切りのときだけ
            before = t[start - 1] if start > 0 else " "
            after = t[end + 1] if end + 1 < len(t) else " "
            if before not in SHORT_BOUND or after not in SHORT_BOUND + "社":
                continue
        if end + 1 < len(t) and t[end + 1] in "業協局":  # 「東京建設業協会」の「東京建設」、「関東整備局」の「関東整備」など
            continue
        if start > 0 and script(t[start - 1]) and script(t[start - 1]) == script(t[start]):
            continue  # 語の途中（「スタジアム建設」の「アム建設」、「エムオーテック」の「オーテック」）
        if corp not in [c for c, _ in found]:
            found.append((corp, word))
    return found


def cmd_build() -> None:
    import duckdb

    restore_raw()
    if not RAW.exists():
        raise SystemExit("build/news_raw.jsonl がない")
    themes = json.loads((SCRIPTS / "news_themes.json").read_text(encoding="utf-8"))["themes"]
    pats = [(t, re.compile(t["keywords"])) for t in themes]
    A, group_of = build_matcher()

    # 同じ URL は1つに（最初に見た日付を優先し、日付が無ければ後から埋める）
    arts: dict[str, dict] = {}
    with open(RAW, encoding="utf-8") as f:
        for line in f:
            a = json.loads(line)
            old = arts.get(a["id"])
            if old is None:
                arts[a["id"]] = a
            elif not old.get("published_at") and a.get("published_at"):
                old["published_at"] = a["published_at"]
    out, links = [], []
    for a in arts.values():
        a["title"] = clean(a["title"])
        title = unicodedata.normalize("NFKC", a["title"])
        comps = match_companies(A, a["title"], dict_only=a.get("lang") != "ja")
        grp = set().union(*[group_of.get(c, set()) for c, _ in comps]) if comps else set()
        tags = [t["id"] for t, p in pats
                if p.search(title) or a["source"] in t.get("sources", []) or grp & set(t.get("groups", []))]
        a["themes"] = ",".join(tags)
        a["corp_nos"] = ",".join(c for c, _ in comps)
        a["date"] = (a.get("published_at") or a["fetched_at"])[:10]
        out.append(a)
        for c, w in comps:
            links.append({"corp_no": c, "id": a["id"], "matched": w})
    log(f"記事 {len(out):,} 件、会社との紐付け {len(links):,} 件")

    con = duckdb.connect()
    tmp = BUILD / "news_articles.jsonl"
    with open(tmp, "w", encoding="utf-8") as f:
        for a in out:
            f.write(json.dumps(a, ensure_ascii=False) + "\n")
    tmpl = BUILD / "news_company.jsonl"
    with open(tmpl, "w", encoding="utf-8") as f:
        for x in links:
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    cols = ("{'id':'VARCHAR','url':'VARCHAR','title':'VARCHAR','published_at':'TIMESTAMPTZ','date':'DATE','source':'VARCHAR',"
            "'media':'VARCHAR','kind':'VARCHAR','lang':'VARCHAR','via':'VARCHAR','fetched_at':'TIMESTAMPTZ',"
            "'themes':'VARCHAR','corp_nos':'VARCHAR'}")
    con.execute(f"CREATE TABLE a AS SELECT * FROM read_json('{tmp}', format='newline_delimited', columns={cols})")
    con.execute(f"CREATE TABLE l AS SELECT * FROM read_json('{tmpl}', format='newline_delimited', "
                "columns={'corp_no':'VARCHAR','id':'VARCHAR','matched':'VARCHAR'})")
    con.execute(f"COPY (SELECT * FROM a ORDER BY date DESC, published_at DESC) TO '{BUILD / 'news_articles.parquet'}' "
                "(FORMAT parquet, COMPRESSION zstd)")
    con.execute(f"COPY l TO '{BUILD / 'news_company.parquet'}' (FORMAT parquet, COMPRESSION zstd)")
    (PUBLIC / "data").mkdir(parents=True, exist_ok=True)
    con.execute(f"""COPY (SELECT date, title, media, url, themes, corp_nos, lang FROM a ORDER BY date DESC, published_at DESC)
                    TO '{PUBLIC / 'data' / 'news.parquet'}' (FORMAT parquet, COMPRESSION zstd)""")
    con.execute(f"""COPY (SELECT l.corp_no, a.date AS occurred_on, a.title, a.media AS publisher, a.url
                          FROM l JOIN a USING (id) ORDER BY l.corp_no, a.date DESC)
                    TO '{PUBLIC / 'data' / 'news_construction.parquet'}' (FORMAT parquet, COMPRESSION zstd)""")
    stats = {
        "built_at": now_jst().isoformat(),
        "articles": len(out),
        "company_links": len(links),
        "by_media": dict(con.execute("SELECT media, count(*) FROM a GROUP BY 1 ORDER BY 2 DESC").fetchall()),
        "oldest": str(con.execute("SELECT min(date) FROM a").fetchone()[0]),
        "by_theme": dict(con.execute("SELECT t, count(*) FROM (SELECT unnest(string_split(themes, ',')) t FROM a) "
                                     "WHERE t <> '' GROUP BY 1 ORDER BY 2 DESC").fetchall()),
        "by_year": {str(y): n for y, n in con.execute("SELECT year(date), count(*) FROM a GROUP BY 1 ORDER BY 1").fetchall()},
    }
    (PUBLIC / "data" / "news_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1), encoding="utf-8")
    log(json.dumps(stats, ensure_ascii=False, indent=1))
    RAW_GZ.write_bytes(gzip.compress(RAW.read_bytes()))


def main(argv=None):
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("daily")
    b = sub.add_parser("backfill")
    b.add_argument("--source")
    b.add_argument("--max-pages", type=int, default=500)
    b.add_argument("--interval", type=float, default=3.0)
    d = sub.add_parser("deep")
    d.add_argument("--theme")
    d.add_argument("--max-pages", type=int, default=5)
    d.add_argument("--interval", type=float, default=2.0)
    g = sub.add_parser("gaps")
    g.add_argument("--interval", type=float, default=2.0)
    g.add_argument("--limit", type=int, default=12, help="探す名前の数")
    sub.add_parser("build")
    a = ap.parse_args(argv)
    if a.cmd == "daily":
        cmd_daily()
    elif a.cmd == "backfill":
        cmd_backfill(a.source, a.max_pages, a.interval)
    elif a.cmd == "deep":
        cmd_deep(a.theme, a.max_pages, a.interval)
    elif a.cmd == "gaps":
        cmd_gaps(a.interval, a.limit)
    else:
        cmd_build()


if __name__ == "__main__":
    main()
