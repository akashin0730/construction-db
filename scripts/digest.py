"""毎朝の「前回から増えたもの」（GitHub Issue で届ける）と、画面の NEW 印のもと（public/data/changes.json）を作る。

「新しい」は記事の日付ではなく、このDBに初めて入った時刻で決める（入札結果や処分は数週間遅れて公表されるため、
日付で切ると取りこぼす）。各データの行に鍵（URL・工事ID など）を付け、初めて見た時刻を状態ファイルに持つ。

  python scripts/digest.py track            # 状態を更新し public/data/changes.json を書く（データ更新のたび）
  python scripts/digest.py issue            # track に加え、前回の Issue から増えたものを build/digest.md に書く（毎朝）

状態ファイル（build/digest_state.json.gz）は Releases の data-latest に置く（.github/workflows/daily-digest.yml）。
初回（状態が無いとき）は、日付が直近2日のものだけを「新しい」とみなす。

  python scripts/digest.py rebuild --last-issue 2027-01-01T01:31:25Z
                                            # 状態ファイルが失われたとき、public/data の git の履歴から作り直す
"""
from __future__ import annotations

import argparse
import datetime as dt
import gzip
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import brief  # noqa: E402  名前の引き方・話題の計算を共有する
from common import JINJI_TITLE  # noqa: E402

ROOT = brief.ROOT
DATA = brief.DATA
JST = brief.JST
STATE = ROOT / "build" / "digest_state.json.gz"
CHANGES = DATA / "changes.json"
MD_OUT = ROOT / "build" / "digest.md"
SITE = "https://akashin0730.github.io/construction-db/"
MENTION = "@akashin0730"
KEEP_DAYS = 14          # changes.json に残す日数（画面の NEW 印はこの範囲で付く）
KIND_NAME = {"news": "ニュース", "overseas": "海外", "press": "各社の発表", "earnings": "決算", "bid": "国の工事の落札",
             "sanction": "行政処分", "jinji": "人事", "top": "トップ交代", "project": "物件", "closure": "廃業"}
# collect() が読むデータ（rebuild はこのファイルの履歴をたどる）
SOURCES = ["news.parquet", "event_construction.parquet", "tender_construction.parquet",
           "sanction_construction.parquet", "officer_change_construction.parquet", "project_construction.parquet",
           "closure_construction.parquet", "financials_construction.parquet", "financials_interim_construction.parquet"]
WD = "月火水木金土日"
# 各社の発表のうち、朝に読んでも得るものがない定型のお知らせ（brief.BORING に加えて）
DULL = re.compile(r"IRカレンダー|決算発表日程|決算説明会|マスコミ報道について|サイトをリニューアル|お問い合わせ窓口")


def h(key: str) -> str:
    return hashlib.sha1(key.encode()).hexdigest()[:12]


def now_jst() -> dt.datetime:
    return dt.datetime.now(JST).replace(second=0, microsecond=0)


def iso(d) -> str | None:
    return d.isoformat() if d else None


def site_q(q: str) -> str:
    from urllib.parse import quote
    return f"{SITE}?q={quote(q)}"


def collect(D: brief.Data, data: Path = DATA) -> list[dict]:
    """今あるデータ全部を、鍵付きの項目にする（新旧の判定はあとで）。D は brief.Data（名前の引き方を借りる）。data は Parquet の置き場"""
    con = D.con

    def q(f, sql):
        if not (data / f).exists():
            return []
        return con.execute(sql.replace("{f}", f"'{data / f}'")).fetchall()

    items: list[dict] = []
    add = items.append
    for d, title, media, url, themes, corps, lang in q("news.parquet", "select date, title, media, url, coalesce(themes,''), coalesce(corp_nos,''), lang from {f}"):
        if not url:
            continue
        corps = [c for c in corps.split(",") if c]
        add({"kind": "news" if lang == "ja" else "overseas", "key": url, "date": d, "title": title, "url": url, "media": media,
             "corp_no": corps[0] if corps else None, "corps": corps, "themes": [t for t in themes.split(",") if t]})
    for d, title, url, pub, corp in q("event_construction.parquet", "select occurred_on, title, url, publisher, corp_no from {f}"):
        if url:
            add({"kind": "jinji" if re.search(JINJI_TITLE, title or "") else "press", "key": url, "date": d, "title": title, "url": url, "media": pub, "corp_no": corp})
    for tid, d, title, winner, corp, amt, bureau, n, src in q("tender_construction.parquet",
                                                              "select tender_id, contract_date, title, winner, winner_corp_no, contract_amount, bureau_name, n_bidders, source_url from {f}"):
        add({"kind": "bid", "key": f"bid|{tid}", "date": d, "title": title, "url": src, "media": bureau, "corp_no": corp, "who": winner, "amount": amt, "bidders": n})
    for kind, no, d, agency, corp, name, action, cause, src in q("sanction_construction.parquet",
                                                                 "select kind, no, date, agency, corp_no, name, action, cause, source_url from {f}"):
        add({"kind": "sanction", "key": f"sanc|{kind}|{no}|{d}|{name}", "date": d, "title": name, "url": src, "media": agency, "corp_no": corp,
             "action": action or kind, "cause": (cause or "")[:80]})
    for corp, period, name, before, after in q("officer_change_construction.parquet",
                                               "select corp_no, period, name, title_before, title_after from {f} where change <> '退任'"):
        top = re.compile(r"(?<![支副所店部])社長|会長")
        if top.search(after or "") and not top.search(before or ""):
            add({"kind": "top", "key": f"top|{corp}|{period}|{name}", "date": None, "period": period, "title": f"{name} が {after}", "url": None,
                 "corp_no": corp, "before": before})
    for pid, d, name, stage, pref, city, src_name, url, contractor, ccorp, owner in q("project_construction.parquet",
            "select project_id, date, name, stage, pref, city, source_name, source_url, contractor, contractor_corp_no, owner from {f}"):
        add({"kind": "project", "key": f"pj|{pid}", "date": d, "title": name, "url": url, "media": src_name, "corp_no": ccorp,
             "stage": stage, "place": " ".join(x for x in (pref, city) if x), "who": contractor, "owner": owner})
    for corp, name, pref, city, d, cause, trades, url in q("closure_construction.parquet",
                                                           "select corp_no, name, pref_name, city_name, date, cause, license_trades, source_url from {f}"):
        add({"kind": "closure", "key": f"cl|{corp}|{d}", "date": d, "title": name, "url": url, "corp_no": corp,
             "place": " ".join(x for x in (pref, city) if x), "cause": cause, "trades": trades})
    # 決算: 会社×期末（×中間・四半期の別）。値は前年同期と比べる
    fin = defaultdict(dict)
    for corp, pe, metric, v, filed in q("financials_construction.parquet",
                                        "select corp_no, period_end, metric, value, filed_on from {f} where metric in ('revenue','operating_income')"):
        fin[(corp, "FY")].setdefault(pe, {})[metric] = v
        fin[(corp, "FY")][pe]["filed"] = filed
    for corp, pe, pt, metric, v, filed in q("financials_interim_construction.parquet",
                                            "select corp_no, period_end, period_type, metric, value, filed_on from {f} where metric in ('revenue','operating_income')"):
        fin[(corp, pt)].setdefault(pe, {})[metric] = v
        fin[(corp, pt)][pe]["filed"] = filed
    label = {"FY": "通期", "P3": "第1四半期", "P6": "中間期", "P9": "第3四半期"}
    for (corp, pt), per in fin.items():
        for pe, v in per.items():
            # 前年同期: 1年前の±40日にある期（決算期の末日が月末で揺れるため）
            prev = next((per[p] for p in per if 325 <= (pe - p).days <= 405), None)
            add({"kind": "earnings", "key": f"fin|{corp}|{pt}|{pe}", "date": v.get("filed"), "period_end": pe, "title": f"{pe.year % 100}年{pe.month}月{label.get(pt, pt)}",
                 "url": None, "corp_no": corp, "op": v.get("operating_income"), "rev": v.get("revenue"),
                 "op_prev": (prev or {}).get("operating_income"), "rev_prev": (prev or {}).get("revenue")})
    return items


def track(D: brief.Data, state: dict, at: dt.datetime) -> list[dict]:
    """各項目に first_seen（このDBに初めて入った時刻）を付ける。状態を更新して項目を返す"""
    items = collect(D)
    mark(items, state, at)
    return items


def mark(items: list[dict], state: dict, at: dt.datetime) -> None:
    """at の時点のデータ items で状態を更新する"""
    seen: dict = state.setdefault("seen", {})
    boot = not seen
    stamp = at.isoformat()
    edge = at.date() - dt.timedelta(days=2)
    live = set()
    for it in items:
        k = h(it["key"])
        live.add(k)
        if k not in seen:
            d = it.get("date")
            # 初回は日付が直近のものだけ「新しい」（全部を新しいとすると何万件も出る）
            # 決算は過去分をさかのぼって取り込むことがある（決算短信の約10年分など）。提出から2週間より前のものは「新しい」にしない
            old = it["kind"] == "earnings" and isinstance(d, dt.date) and d < at.date() - dt.timedelta(days=14)
            seen[k] = "" if old else stamp if not boot else (f"{d.isoformat()}T00:00:00+09:00" if isinstance(d, dt.date) and d >= edge else "")
        it["first_seen"] = seen[k]
    # データから消えた鍵は忘れる（状態ファイルを太らせない）
    for k in [k for k in seen if k not in live]:
        del seen[k]
    state["updated_at"] = stamp
    if boot:
        state.setdefault("last_issue_at", f"{edge.isoformat()}T00:00:00+09:00")


def rebuild(D: brief.Data, at: dt.datetime, last_issue: str | None) -> dict:
    """失われた状態を、public/data の git の履歴から作り直す（コミットの時刻＝DBに入った時刻とみなす）。
    履歴は KEEP_DAYS より1日長く要る（浅い clone なら先に git fetch --shallow-since する）"""
    def git(*a):
        return subprocess.run(["git", "-C", str(ROOT), *a], check=True, capture_output=True).stdout

    since = (at - dt.timedelta(days=KEEP_DAYS + 1)).isoformat()
    paths = [f"public/data/{f}" for f in SOURCES]
    log = git("log", "--first-parent", "--reverse", f"--since={since}", "--format=%H %cI", "--", *paths).decode().split("\n")
    commits = [x.split() for x in log if x]
    if not commits:
        raise SystemExit("git の履歴に public/data の更新が見つかりません（浅い clone のままではないか）")
    state: dict = {}
    blobs: dict[str, str] = {}
    with tempfile.TemporaryDirectory() as tmp:
        for sha, when in commits:
            now = {}
            for line in git("ls-tree", sha, "--", *paths).decode().splitlines():
                meta, path = line.split("\t")
                now[Path(path).name] = meta.split()[2]
            for f in SOURCES:
                if now.get(f) == blobs.get(f):
                    continue
                if f in now:
                    (Path(tmp) / f).write_bytes(git("cat-file", "blob", now[f]))
                else:
                    (Path(tmp) / f).unlink(missing_ok=True)
            blobs = now
            mark(collect(D, Path(tmp)), state, dt.datetime.fromisoformat(when).astimezone(JST))
    if last_issue:
        state["last_issue_at"] = dt.datetime.fromisoformat(last_issue).astimezone(JST).isoformat()
    print(f"履歴 {len(commits)}回分（{commits[0][1]} から）で記録を作り直しました: 鍵 {len(state['seen']):,}件・前回の Issue {state['last_issue_at']}")
    return state


def write_changes(D: brief.Data, items: list[dict], at: dt.datetime):
    """画面の NEW 印・「前回見てから増えたもの」用。直近 KEEP_DAYS 日に入ったものだけ"""
    lo = (at - dt.timedelta(days=KEEP_DAYS)).isoformat()
    rows = [it for it in items if it["first_seen"] and it["first_seen"] >= lo]
    D.load_names({it["corp_no"] for it in rows if it.get("corp_no")})
    rows.sort(key=lambda it: it["first_seen"], reverse=True)
    per = Counter()
    out = []
    for it in rows:
        if it["kind"] == "closure" and not it.get("trades"):
            continue  # 許可を持たない会社の清算は数が多すぎるので件数だけ
        if it["kind"] == "press" and dull_press(it):
            continue
        per[it["kind"]] += 1
        if per[it["kind"]] > 400:
            continue
        out.append({"kind": it["kind"], "seen": it["first_seen"][:16], "date": iso(it.get("date")) if isinstance(it.get("date"), dt.date) else None,
                    "title": it["title"], "url": it.get("url"), "company": D.name(it.get("corp_no")), "q": ask_q(D, it),
                    **({"known": 1} if any(c in D.short for c in (it.get("corps") or [it.get("corp_no")])) else {})})
    counts = defaultdict(Counter)
    for it in rows:
        counts[it["first_seen"][:10]][it["kind"]] += 1
    doc = {"built_at": at.isoformat(), "keep_days": KEEP_DAYS, "kinds": KIND_NAME,
           "by_day": {d: dict(c) for d, c in sorted(counts.items(), reverse=True)}, "items": out}
    CHANGES.write_text(json.dumps(doc, ensure_ascii=False, separators=(",", ":"), default=str), encoding="utf-8")
    return doc


def dull_press(it) -> bool:
    """朝に読んでも得るものがない発表（IRの定型文、PR TIMES の建設と無関係なもの）"""
    t = it["title"] or ""
    return bool(brief.BORING.search(t) or DULL.search(t) or (it.get("media") == "PR TIMES" and not brief.CONSTRUCTION.search(t)))


def ask_q(D, it) -> str | None:
    """検索窓に入れる質問（押すとその会社のその種類が出る）"""
    n = D.name(it.get("corp_no"))
    if not n:
        return None
    return n + {"news": "のニュース", "press": "のプレスリリース", "bid": "の入札", "earnings": "の決算", "jinji": "の人事", "top": "の役員の変遷",
                "sanction": "の処分", "project": "の物件"}.get(it["kind"], "")


# ---------------------------------------------------------------- Issue の本文

def link(title: str, url: str | None) -> str:
    t = re.sub(r"\s+", " ", str(title or "")).strip()
    t = re.sub(r"\s*[［\[][\d.,]+\s*[KMG]?B[］\]]|\s*PDF$", "", t).strip()  # 「［551.1KB］ PDF」など
    t = t.replace("[", "［").replace("]", "］")
    return f"[{t}]({url})" if url else t


def md_date(d) -> str:
    return f"{d.month}/{d.day}" if isinstance(d, dt.date) else ""


def render(D: brief.Data, items: list[dict], since: str, at: dt.datetime, extra: dict) -> tuple[str, str, dict]:
    new = [it for it in items if it["first_seen"] and it["first_seen"] > since]
    D.load_names({it["corp_no"] for it in new if it.get("corp_no")})
    by = defaultdict(list)
    for it in new:
        by[it["kind"]].append(it)
    known = set(D.short)
    by["press"] = [it for it in by["press"] if not dull_press(it)]
    # 決算は、新しく入った期のうちその会社の最新の期だけ（中間期の届出には前年同期の数字も入っているため）
    latest_pe: dict = {}
    for it in items:
        if it["kind"] == "earnings" and (it["corp_no"] not in latest_pe or it["period_end"] > latest_pe[it["corp_no"]]):
            latest_pe[it["corp_no"]] = it["period_end"]
    by["earnings"] = ern = [it for it in by["earnings"] if it["period_end"] == latest_pe[it["corp_no"]] and it.get("op") is not None]
    lines: list[str] = []
    w = lines.append

    def name(it):
        return D.name(it.get("corp_no")) or it.get("who") or ""

    def more(n, shown, q=None):
        if n > shown:
            w(f"- …ほか {n - shown}件" + (f"（[検索画面で]({site_q(q)})）" if q else ""))

    since_dt = dt.datetime.fromisoformat(since) if since else None
    head = f"{at.month}月{at.day}日（{WD[at.weekday()]}）朝の建設業"
    w(f"{MENTION} {head}。前回（{since_dt.month}/{since_dt.day} {since_dt.hour}:{since_dt.minute:02d}）から増えたもの" if since_dt else f"{MENTION} {head}")
    w("")
    hl = extra.get("health") or {}
    if hl.get("status") in ("warn", "alert") and hl.get("summary"):
        w(f"> ⚠️ {hl['summary']}")
        w("")
    if (extra.get("coverage") or {}).get("summary"):  # 取れていない情報の点検（scripts/coverage.py）
        w(f"> 🔍 [{extra['coverage']['summary']}]({site_q('取れていない情報')})")
        w("")
    # ひと目で
    closures_lic = [it for it in by["closure"] if it.get("trades")]
    counts = [(k, len(by[k])) for k in ("news", "press", "earnings", "bid", "sanction", "jinji", "top", "project", "overseas") if by[k]]
    summary = "・".join(f"{KIND_NAME[k]} {n}{'社' if k == 'earnings' else '件' if k != 'news' else '本'}" for k, n in counts)
    if by["closure"]:
        summary += f"・廃業 {len(by['closure'])}社（うち許可あり{len(closures_lic)}）"
    w(f"**ひと目で** {summary or '新しいデータはありませんでした'}")
    w("")

    # ウォッチ中（ウォッチリストのスレッドの scripts/watch.py があれば）
    watch = extra.get("watch") or []
    if watch:
        w(f"### ⭐ ウォッチ中（{len(watch)}件）")
        for e in watch[:12]:
            w(f"- **{e.get('watch')}** [{e.get('kind')}] {link(e.get('title'), e.get('url'))}" + (f" {e['date'][5:].replace('-', '/')}" if e.get("date") else ""))
        more(len(watch), 12)
        w("")

    ern.sort(key=lambda it: (it["corp_no"] in known, abs(it.get("rev") or 0)), reverse=True)
    if ern:
        up = sum(1 for it in ern if it.get("op_prev") is not None and it["op"] > it["op_prev"])
        dn = sum(1 for it in ern if it.get("op_prev") is not None and it["op"] < it["op_prev"])
        w(f"### 📊 決算（{len(ern)}社・増益{up}・減益{dn}）")
        for it in ern[:8]:
            op, pv = it["op"], it.get("op_prev")
            yoy = f"、前年同期 {brief.oku(pv)}（{brief.pct((op - pv) / abs(pv))}）" if pv else ""
            rv = f"／売上 {brief.oku(it['rev'])}" if it.get("rev") else ""
            w(f"- **{name(it)}** {it['title']} 営業利益 {brief.oku(op)}{yoy}{rv}")
        more(len(ern), 8)
        w("")

    # 話題（ニュースの件数の伸び。brief と同じ計算）
    hot = extra.get("brief") or {}
    rc, rt, rw = hot.get("rising_companies") or [], hot.get("rising_themes") or [], hot.get("rising_words") or []
    if rc or rt or rw:
        w("### 🔥 伸びている話題（この7日 ÷ 普段の週）")
        for x in rc[:3]:
            ex = (x.get("examples") or [{}])[0]
            w(f"- **{x['name']}** {x['week']}件（普段 週{x['base_week']}件）" + (f" — {link(ex.get('title'), ex.get('url'))}" if ex else ""))
        if rt:
            w("- テーマ: " + "、".join(f"{t['name']} ×{t['ratio']:.1f}" for t in rt[:4]))
        if rw:
            w("- 言葉: " + "、".join(f"{x['word']} ×{x['ratio']:.1f}" for x in rw[:5]))
        w("")

    # ニュース: 会社・テーマが付いたもの、辞書の会社を先に。媒体が偏らないよう交互に
    news = sorted(by["news"], key=lambda it: (any(c in known for c in it.get("corps", [])), bool(it.get("themes")), it["date"]), reverse=True)
    if news:
        by_media = defaultdict(list)
        for it in news:
            by_media[it["media"]].append(it)
        pick = []
        while len(pick) < 10 and any(by_media.values()):
            for m in list(by_media):
                if by_media[m] and len(pick) < 10:
                    pick.append(by_media[m].pop(0))
        w(f"### 📰 ニュース（{len(news)}本から）")
        for it in pick:
            co = next((D.name(c) for c in it.get("corps", []) if c in known), None)
            w(f"- {link(it['title'], it['url'])} — {it['media']}" + (f"・{co}" if co else ""))
        more(len(news), len(pick), "建設業の最新ニュース")
        w("")

    press = list(by["press"])
    press.sort(key=lambda it: (it["corp_no"] in known, it["date"]), reverse=True)
    if press:
        w(f"### 🏢 各社の発表（{len(by['press'])}件から）")
        per = Counter()
        shown = 0
        for it in press:
            if per[it["corp_no"]] >= 2 or shown >= 8:
                continue
            per[it["corp_no"]] += 1
            shown += 1
            w(f"- **{name(it)}** {link(it['title'], it['url'])}" + (" (PR TIMES)" if it.get("media") == "PR TIMES" else ""))
        more(len(by["press"]), shown)
        w("")

    bids = sorted([it for it in by["bid"] if it.get("amount")], key=lambda it: -it["amount"])
    if bids:
        total = sum(it["amount"] for it in bids)
        w(f"### 🏗 国の工事の落札（{len(by['bid'])}件・計{brief.oku(total)}）")
        for it in bids[:6]:
            w(f"- **{brief.oku(it['amount'])}** {name(it)}「{it['title']}」 {it.get('media') or ''}・{md_date(it['date'])}契約" + (f"・{it['bidders']}者" if it.get("bidders") else ""))
        more(len(bids), 6)
        w("")

    if by["sanction"]:
        sanc = sorted(by["sanction"], key=lambda it: (it["action"] in ("営業停止", "許可取消"), it["date"] or dt.date.min), reverse=True)
        w(f"### ⚠️ 行政処分（{len(sanc)}件：" + "・".join(f"{k}{n}" for k, n in Counter(it["action"] for it in sanc).most_common()) + "）")
        for it in sanc[:6]:
            w(f"- {it['action']} {link(it['title'], it['url'])}（{it['media']}・{md_date(it['date'])}）{it['cause'][:50]}")
        more(len(sanc), 6, "行政処分")
        w("")

    if by["jinji"] or by["top"]:
        w("### 👔 人事・トップ交代")
        for it in sorted(by["top"], key=lambda it: it["corp_no"] in known, reverse=True)[:5]:
            w(f"- **{name(it)}** {it['title']}（有報 {it['period']}期" + (f"、前: {it['before']}" if it.get("before") else "") + "）")
        for it in sorted(by["jinji"], key=lambda it: it["date"], reverse=True)[:6]:
            w(f"- **{name(it)}** {link(it['title'], it['url'])}（{md_date(it['date'])}）")
        w("")

    if by["project"]:
        rank = {"受注": 0, "落札": 0, "着工": 1, "計画（届出）": 2, "竣工": 2, "上棟": 2, "計画": 3}
        pj = sorted(by["project"], key=lambda it: (rank.get(it.get("stage"), 4), not it.get("corp_no")))
        w(f"### 📍 物件の動き（{len(pj)}件）")
        for it in pj[:6]:
            who = name(it)
            w(f"- [{it.get('stage') or ''}] {link(it['title'], it['url'])}" + (f"（{it['place']}）" if it.get("place") else "") + (f" 施工 {who}" if who else ""))
        more(len(pj), 6, "東京都の物件")
        w("")

    if by["overseas"]:
        w(f"### 🌏 海外（{len(by['overseas'])}本から）")
        for it in sorted(by["overseas"], key=lambda it: (it["media"] != "Global Construction Review", it["date"]), reverse=True)[:4]:
            w(f"- {link(it['title'], it['url'])} — {it['media']}")
        w("")

    if closures_lic:
        w(f"### 🚪 廃業（建設業許可を持っていた会社 {len(closures_lic)}社）")
        for it in closures_lic[:6]:
            w(f"- {it['title']}（{it.get('place') or ''}・{it.get('cause') or ''}・許可 {it.get('trades')}）")
        more(len(closures_lic), 6, "廃業")
        w("")

    if extra.get("deep"):  # テーマ別の深掘り（scripts/theme_deep.py。曜日ごとのテーマ）
        w(extra["deep"])
        w("")

    w(f"[検索画面で見る]({site_q('今日の建設業')}) ・ 画面の NEW 印は前回見たときから増えたもの")
    w("")
    w("<sub>このお知らせは毎朝 7:50 ごろ自動で届きます（.github/workflows/daily-digest.yml）。出典は各リンク先。前日分の Issue は自動で閉じます。</sub>")
    title = f"毎朝の変化 {at.month}/{at.day}（{WD[at.weekday()]}）" + ("　" + "・".join(f"{KIND_NAME[k]}{n}" for k, n in counts[:4]) if counts else "")
    stats = {k: len(v) for k, v in by.items()}
    return title, "\n".join(lines), stats


def load_state(p: Path) -> dict:
    try:
        return json.loads(gzip.decompress(p.read_bytes()))
    except (OSError, ValueError):
        return {}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode", choices=["track", "issue", "rebuild"])
    ap.add_argument("--state", default=str(STATE))
    ap.add_argument("--asof", help="この日までのデータで（既定: 今日 JST）")
    ap.add_argument("--since", help="この時刻より後に入ったものを Issue に（既定: 前回の Issue の時刻）")
    ap.add_argument("--last-issue", help="rebuild: 前回の Issue を作った時刻")
    a = ap.parse_args()
    at = now_jst()
    asof = dt.date.fromisoformat(a.asof) if a.asof else at.date()
    D = brief.Data(asof)
    sp = Path(a.state)
    if a.mode == "rebuild":
        state = rebuild(D, at, a.last_issue)
    else:
        state = load_state(sp)
    items = track(D, state, at)
    doc = write_changes(D, items, at)
    print(f"digest track: 鍵 {len(state['seen']):,}件・直近{KEEP_DAYS}日の新着 {len(doc['items'])}件 " + json.dumps(next(iter(doc["by_day"].items()), None), ensure_ascii=False))
    if a.mode == "issue":
        since = a.since or state.get("last_issue_at") or ""
        extra = {}
        try:
            extra["brief"] = brief.section(D, None)
        except Exception as e:  # noqa: BLE001  話題が作れなくても本文は出す
            print("::warning::話題の計算に失敗", e)
        try:
            extra["health"] = json.loads((DATA / "health.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        try:
            extra["coverage"] = json.loads((DATA / "coverage.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        try:
            import watch  # ウォッチリスト（scripts/watch.py）。無ければ飛ばす
            since_d = dt.date.fromisoformat(since[:10]) if since else asof - dt.timedelta(days=1)
            extra["watch"] = watch.watch_events(since_d)
        except Exception as e:  # noqa: BLE001
            print("ウォッチリストなし:", type(e).__name__, e)
        try:
            import theme_deep
            extra["deep"] = theme_deep.cmd_issue(asof)
        except Exception as e:  # noqa: BLE001  深掘りが作れなくても本文は出す
            print("::warning::テーマの深掘りの計算に失敗", type(e).__name__, e)
        title, body, stats = render(D, items, since, at, extra)
        MD_OUT.parent.mkdir(exist_ok=True)
        MD_OUT.write_text(body, encoding="utf-8")
        (MD_OUT.parent / "digest_title.txt").write_text(title, encoding="utf-8")
        state["last_issue_at"] = at.isoformat()
        print(title, stats)
    sp.parent.mkdir(exist_ok=True)
    sp.write_bytes(gzip.compress(json.dumps(state, separators=(",", ":")).encode()))


if __name__ == "__main__":
    main()
