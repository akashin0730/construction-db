"""収集の見張り。収集が止まった・壊れたことに気づけるようにする。

収集元ごとに次を見て、public/data/health.json（画面と毎朝の通知が読む）と
public/data/health_history.json（日ごとの件数・最新日付。急減の判定と画面の推移に使う）を書く。
異常があれば GitHub Issue（ラベル「収集の異常」）を1件開き、増えたらコメント、全部直ったら閉じる。

見るもの（scripts/health_sources.json に収集元ごとに書く）:
1. ワークフロー: 最後の実行が失敗 / cron から決まる間隔を過ぎても成功していない / 無効になっている（→異常）
2. 件数: 前の7日の最大より20%以上減った・0件・ファイルが無い（→異常）
3. 最新日付: 取れたデータのいちばん新しい日付が古すぎる（全体→異常、媒体・整備局ごと→注意）
4. 新着の勢い: 直近7日の新着が、その前4週の週平均の4分の1未満（→注意）
5. 取得記録: Releases の *_source_log.jsonl で、取りに行った収集元の最後が error（1回→注意、2回続けて→異常）

使い方:
  python scripts/health.py [--logs build] [--repo akashin0730/construction-db] [--issue] [--no-api]
  GH_TOKEN（Actions の GITHUB_TOKEN）があればワークフローの実行結果を GitHub API で見る。
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parent.parent
JST = dt.timezone(dt.timedelta(hours=9))
LABEL = "収集の異常"
MENTION = "@akashin0730"
HISTORY_DAYS = 120
DROP = 0.8          # 前の7日の最大の80%を下回ったら急減
RATE_LOW = 0.25     # 直近7日が前4週の週平均の25%を下回ったら勢いが落ちた

PAUSE_DAYS = 10       # 取得先の休止が、最後に取れた日からこの日数を超えたら異常にする


def now() -> dt.datetime:
    return dt.datetime.now(JST).replace(microsecond=0)


def to_date(v) -> dt.date | None:
    if v is None or v == "":
        return None
    if isinstance(v, dt.datetime):
        return v.astimezone(JST).date() if v.tzinfo else v.date()
    if isinstance(v, dt.date):
        return v
    s = str(v)
    try:
        d = dt.datetime.fromisoformat(s.replace("Z", "+00:00").replace(" ", "T", 1))
        return d.astimezone(JST).date() if d.tzinfo else d.date()
    except ValueError:
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", s)
        return dt.date(int(m[1]), int(m[2]), int(m[3])) if m else None


def jget(obj, key: str):
    for k in key.split("."):
        if isinstance(obj, list):
            k = int(k)
            obj = obj[k] if -len(obj) <= k < len(obj) else None
        elif isinstance(obj, dict):
            obj = obj.get(k)
        else:
            return None
    return obj


# ---------------- GitHub API ----------------

class GitHub:
    def __init__(self, repo: str, token: str | None):
        self.repo, self.token = repo, token

    def call(self, path: str, method: str = "GET", body: dict | None = None):
        url = path if path.startswith("http") else f"https://api.github.com/repos/{self.repo}/{path.lstrip('/')}"
        req = urllib.request.Request(url, method=method, data=json.dumps(body).encode() if body is not None else None)
        req.add_header("Accept", "application/vnd.github+json")
        req.add_header("X-GitHub-Api-Version", "2022-11-28")
        if self.token:
            req.add_header("Authorization", f"Bearer {self.token}")
        if body is not None:
            req.add_header("Content-Type", "application/json")
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read()
            return json.loads(raw) if raw else None


# ---------------- 1. ワークフロー ----------------

def cron_period_days(crons: list[str]) -> float:
    """cron の並びから「少なくともこの日数に1回は動くはず」を出す（毎日=1、平日だけ=3、毎月=31、毎週=7）"""
    best = 31.0
    for c in crons:
        f = c.split()
        if len(f) != 5:
            continue
        _, _, dom, mon, dow = f
        if dom == "*" and dow == "*":
            p = 1.0
        elif dom == "*":
            days = set()
            for part in dow.split(","):
                if "-" in part:
                    a, b = part.split("-")
                    days.update(range(int(a), int(b) + 1))
                elif part.isdigit():
                    days.add(int(part))
            p = 7.0 if len(days) <= 1 else (3.0 if len(days) < 7 else 1.0)
        else:
            p = 31.0
        if mon != "*":
            p = max(p, 92.0)
        best = min(best, p)
    return best


WORKFLOWS = ROOT / ".github" / "workflows"


def workflow_files(extra: dict[str, float] | None = None) -> list[dict]:
    """.github/workflows のうち schedule のあるもの（見張り自身は除く）と、extra に書いたもの（公開など cron の無いもの）"""
    extra = extra or {}
    out = []
    for p in sorted(WORKFLOWS.glob("*.yml")):
        text = p.read_text(encoding="utf-8")
        crons = re.findall(r"cron:\s*[\"']([^\"']+)[\"']", text)
        if (not crons and p.name not in extra) or p.name == "health.yml":
            continue
        name = re.search(r"^name:\s*(.+)$", text, re.M)
        out.append({"file": p.name, "name": name.group(1).strip() if name else p.name, "crons": crons,
                    "period_days": extra.get(p.name) or cron_period_days(crons)})
    return out


def check_workflows(gh: GitHub | None, t: dt.datetime, extra: dict[str, float] | None = None) -> dict[str, dict]:
    res = {}
    for w in workflow_files(extra):
        r = {"file": w["file"], "name": w["name"], "period_days": w["period_days"], "problems": []}
        res[w["file"]] = r
        if gh is None:
            continue
        try:
            meta = gh.call(f"actions/workflows/{w['file']}")
            r["state"] = meta.get("state")
            runs = gh.call(f"actions/workflows/{w['file']}/runs?branch=main&per_page=30").get("workflow_runs", [])
        except (urllib.error.URLError, OSError, ValueError) as e:
            r["problems"].append(("warn", f"実行結果を読めなかった（{e}）"))
            continue
        if r.get("state") and r["state"] != "active":
            r["problems"].append(("alert", f"ワークフローが止められている（{r['state']}）"))
        done = [x for x in runs if x.get("status") == "completed" and x.get("event") in ("schedule", "workflow_dispatch", "workflow_run", "push")
                and x.get("conclusion") not in ("cancelled", "skipped")]
        ok = [x for x in done if x.get("conclusion") == "success"]
        if done:
            last = done[0]
            r["last_run"] = {"at": last["created_at"], "conclusion": last["conclusion"], "url": last["html_url"]}
            fails = 0
            for x in done:
                if x["conclusion"] == "success":
                    break
                fails += 1
            r["fail_streak"] = fails
            if fails:
                r["problems"].append(("alert", f"最後の実行が失敗（{fails}回続けて）"))
        if ok:
            r["last_success"] = ok[0]["created_at"]
            age = (t - dt.datetime.fromisoformat(ok[0]["created_at"].replace("Z", "+00:00"))).total_seconds() / 86400
            limit = w["period_days"] * 1.5 + 0.5
            if age > limit:
                r["problems"].append(("alert", f"{age:.0f}日間 成功していない（ふだんは{fmt_period(w['period_days'])}）"))
        elif done:
            r["problems"].append(("alert", "成功した実行が見つからない"))
    return res


def fmt_period(p: float) -> str:
    return {1.0: "毎日", 3.0: "平日毎日", 7.0: "毎週", 31.0: "毎月"}.get(p, f"{p:.0f}日ごと")


# ---------------- 2〜4. データ ----------------

class Data:
    def __init__(self, data_dir: Path):
        self.dir = data_dir
        self.con = duckdb.connect()
        self._json: dict[str, object] = {}

    def path(self, name: str) -> Path:
        return self.dir / name

    def json(self, name: str):
        if name not in self._json:
            p = self.path(name)
            self._json[name] = json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
        return self._json[name]

    def q(self, sql: str, *params):
        return self.con.execute(sql, list(params)).fetchall()


def count_of(d: Data, spec: dict) -> int | None:
    if "parquet" in spec:
        p = d.path(spec["parquet"])
        return d.q(f"select count(*) from read_parquet('{p}')")[0][0] if p.exists() else None
    v = jget(d.json(spec["json"]), spec["key"])
    return int(v) if isinstance(v, (int, float)) else None


def latest_of(d: Data, spec: dict, today: dt.date) -> tuple[dt.date | None, dict[str, dt.date]]:
    """全体のいちばん新しい日付と、by ごとの日付（未来の日付＝予定は除く）"""
    if "parquet" in spec:
        p = d.path(spec["parquet"])
        if not p.exists():
            return None, {}
        col = spec["col"]
        whole = d.q(f'select max("{col}") from read_parquet(\'{p}\') where "{col}" <= ?', today)[0][0]
        by = {}
        if spec.get("by"):
            for k, v in d.q(f'select "{spec["by"]}", max("{col}") from read_parquet(\'{p}\') where "{col}" <= ? group by 1', today):
                if k is not None and v is not None:
                    by[str(k)] = to_date(v)
        return to_date(whole), by
    return to_date(jget(d.json(spec["json"]), spec["key"])), {}


def weekly(d: Data, spec: dict, today: dt.date) -> dict[str, tuple[int, float]]:
    """by ごと（と全体 "*"）の（直近7日の件数, その前4週の週平均）"""
    p = d.path(spec["parquet"])
    if not p.exists():
        return {}
    col, by = spec["col"], spec.get("by")
    w1, w5 = today - dt.timedelta(days=7), today - dt.timedelta(days=35)
    key = f'coalesce(cast("{by}" as varchar), \'?\')' if by else "'*'"
    rows = d.q(f"""select {key}, count(*) filter (where "{col}" > ?), count(*) filter (where "{col}" <= ? and "{col}" > ?)
                   from read_parquet('{p}') where "{col}" <= ? group by 1""", w1, w1, w5, today)
    out = {str(k): (int(a), b / 4) for k, a, b in rows}
    if by:
        tot = d.q(f"""select count(*) filter (where "{col}" > ?), count(*) filter (where "{col}" <= ? and "{col}" > ?)
                      from read_parquet('{p}') where "{col}" <= ?""", w1, w1, w5, today)[0]
        out["*"] = (int(tot[0]), tot[1] / 4)
    return out


# ---------------- 5. 取得記録 ----------------

def read_logs(log_dir: Path, name: str) -> list[dict]:
    p = log_dir / name
    if not p.exists():
        return []
    out = []
    for line in p.read_text(encoding="utf-8").splitlines():
        try:
            x = json.loads(line)
        except ValueError:
            continue
        at = x.get("started_at") or x.get("at") or x.get("finished_at")
        status = x.get("status") or ("ok" if x.get("ok") else "error" if "ok" in x else "ok")
        src = str(x.get("source") or "")
        if src == "bids" and x.get("url"):   # 入札結果は1行1ファイル。整備局（ホスト）ごとにまとめる
            host = (urllib.parse.urlparse(x["url"]).hostname or "").split(".")
            src = "bids:" + (host[1] if host[0] == "www" and len(host) > 1 else host[0])
        out.append({"source": src, "at": at, "status": status, "message": x.get("message") or x.get("error") or "",
                    "rows": x.get("rows_in", x.get("rows")), "url": x.get("url")})
    return out


def check_log(entries: list[dict], prefix: str, names: dict[str, str] | None = None) -> list[dict]:
    """収集元（source）ごとの最後の状態。最近の実行で取りに行っていないもの（止めた収集元）は見るだけ"""
    es = [e for e in entries if e["source"].startswith(prefix) and e["at"]]
    if not es:
        return []
    es.sort(key=lambda e: str(e["at"]))
    newest = to_date(es[-1]["at"])
    by: dict[str, list[dict]] = {}
    for e in es:
        by.setdefault(e["source"], []).append(e)
    out = []
    for src, L in sorted(by.items()):
        last = L[-1]
        streak = 0
        for e in reversed(L):
            if e["status"] == "ok":
                break
            streak += 1
        last_ok = next((e["at"] for e in reversed(L) if e["status"] == "ok"), None)
        stopped = newest and to_date(last["at"]) and (newest - to_date(last["at"])).days > 2
        # 取れてはいるが一覧から0件しか読めない（サイトの作りが変わった疑い）。前に1件以上読めていたときだけ
        empty = (last["status"] == "ok" and last.get("rows") == 0 and prefix.startswith("press")
                 and any((e.get("rows") or 0) > 0 for e in L[:-1]))
        name = (names or {}).get(src) or {"press:prtimes": "PR TIMES"}.get(src) or src
        out.append({"source": src, "name": name, "rows": last.get("rows"), "last_at": last["at"], "status": last["status"], "message": str(last["message"])[:120],
                    "error_streak": streak, "last_ok": last_ok, "stopped": bool(stopped), "empty": bool(empty)})
    return out


# ---------------- まとめ ----------------

def run_checks(cfg: dict, d: Data, logs_dir: Path, wf: dict[str, dict], hist: dict, t: dt.datetime) -> dict:
    today = t.date()
    days = sorted(k for k in hist.get("days", {}) if k < today.isoformat())[-7:]
    sources, alerts = [], []
    snap = {}

    def add(sid, name, group, level, reason, sub=None):
        alerts.append({"id": sid + (f":{sub}" if sub else ""), "name": name, "group": group, "level": level, "reason": reason})

    for s in cfg["sources"]:
        sid, name, group = s["id"], s["name"], s["group"]
        row = {"id": sid, "name": name, "group": group, "problems": [], "subs": []}
        # 1. ワークフロー
        w = wf.get(s.get("workflow") or "")
        if w:
            row["workflow"] = {k: w.get(k) for k in ("file", "name", "last_run", "last_success", "fail_streak", "state", "period_days")}
            for lv, msg in w["problems"]:
                row["problems"].append((lv, f"収集の実行: {msg}"))
        # 2. 件数
        if "count" in s:
            n = count_of(d, s["count"])
            row["count"] = n
            prev = [hist["days"][k]["counts"].get(sid) for k in days if sid in hist["days"][k].get("counts", {})]
            prev = [x for x in prev if isinstance(x, int)]
            if n is None:
                row["problems"].append(("alert", "データのファイルが無い"))
            elif n == 0:
                row["problems"].append(("alert", "件数が0"))
            elif prev and n < max(prev) * DROP:
                row["problems"].append(("alert", f"件数が急減（{max(prev):,}→{n:,}）"))
            if n is not None:
                snap.setdefault("counts", {})[sid] = n
        # 3. 最新日付
        if "fresh" in s:
            f = s["fresh"]
            whole, by = latest_of(d, f, today)
            row["latest"] = whole.isoformat() if whole else None
            if whole:
                snap.setdefault("latest", {})[sid] = whole.isoformat()
                age = (today - whole).days
                if f.get("max_age_days") is not None and age > f["max_age_days"]:
                    row["problems"].append(("alert", f"いちばん新しいデータが{age}日前（{whole:%m/%d}）"))
            elif d.path(f.get("parquet") or f.get("json")).exists():
                row["problems"].append(("alert", "日付が読めない"))
            labels, ages = f.get("labels", {}), f.get("ages", {})
            rate = weekly(d, s["rate"], today) if "rate" in s else {}
            for k, v in sorted(by.items(), key=lambda kv: kv[1], reverse=True):
                lim = ages.get(k, f.get("default_age"))
                sub = {"key": k, "name": labels.get(k, k), "latest": v.isoformat(), "max_age_days": lim, "problems": []}
                age = (today - v).days
                if lim is not None and age > lim:
                    sub["problems"].append(("warn", f"{age}日間 新しいものが無い（最後 {v:%m/%d}）"))
                if k in rate:
                    n7, avg = rate[k]
                    sub["week"], sub["week_avg"] = n7, round(avg, 1)
                    if avg >= s["rate"].get("min_weekly", 20) and n7 < avg * RATE_LOW:
                        sub["problems"].append(("warn", f"直近7日の新着が{n7}件（ふだん週{avg:.0f}件）"))
                row["subs"].append(sub)
            if "*" in rate:
                n7, avg = rate["*"]
                row["week"], row["week_avg"] = n7, round(avg, 1)
                if avg >= s["rate"].get("min_weekly", 20) and n7 < avg * RATE_LOW:
                    row["problems"].append(("alert", f"直近7日の新着が{n7}件（ふだん週{avg:.0f}件）"))
        # 5. 取得記録
        if "log" in s:
            names = {}
            nm = s["log"].get("names")   # 取得先 → 呼び名（例 scripts/press_sources.json の key → name）
            if nm and (ROOT / nm["file"]).exists():
                for v in json.loads((ROOT / nm["file"]).read_text(encoding="utf-8")).get("sources", []):
                    names[nm["pattern"].format(**{k: v.get(k) for k in ("key", "id")})] = v.get(nm.get("name", "name"))
            for k, v in s.get("fresh", {}).get("labels", {}).items():   # 整備局などの呼び名
                names.setdefault(f"{s['id']}:{k}", v)
            lg = check_log(read_logs(logs_dir, s["log"]["file"]), s["log"]["prefix"], names)
            row["log"] = lg
            for e in lg:
                if e["stopped"] or (e["status"] == "ok" and not e["empty"]):
                    continue
                if e["status"] == "paused":   # 取得先の予定された休止（年末年始のメンテナンスなど）。長引いたら異常にする
                    ok_at = to_date(e["last_ok"])
                    lv = "warn" if ok_at and (today - ok_at).days <= PAUSE_DAYS else "alert"
                    msg = f"取得先が休止中（終われば自動で再開）{e['message']}"
                elif e["empty"]:
                    lv, msg = "warn", "一覧ページから1件も読めない（サイトの作りが変わった疑い）"
                else:
                    lv = "alert" if e["error_streak"] >= 2 else "warn"
                    msg = f"取得エラー（{e['error_streak']}回続けて）{e['message']}".strip()
                hit = next((x for x in row["subs"] if e["source"].endswith(":" + x["key"])), None)
                if hit:
                    hit["problems"].append((lv, msg))
                else:
                    row["subs"].append({"key": e["source"], "name": e["name"], "latest": None, "problems": [(lv, msg)]})
        # まとめ
        for lv, msg in row["problems"]:
            add(sid, name, group, lv, msg)
        for sub in row["subs"]:
            for lv, msg in sub["problems"]:
                add(sid, f"{name}（{sub['name']}）", group, lv, msg, sub["key"])
        lvls = [lv for lv, _ in row["problems"]] + [lv for sub in row["subs"] for lv, _ in sub["problems"]]
        row["status"] = "alert" if "alert" in lvls else "warn" if "warn" in lvls else "ok"
        row["problems"] = [{"level": lv, "reason": m} for lv, m in row["problems"]]
        for sub in row["subs"]:
            sub["problems"] = [{"level": lv, "reason": m} for lv, m in sub["problems"]]
        sources.append(row)

    # どの収集元にも結びつけていないワークフロー（新しく足したもの）も見る
    used = {s.get("workflow") for s in cfg["sources"]}
    for f, w in wf.items():
        if f in used:
            continue
        row = {"id": "wf:" + f, "name": w["name"].replace("の更新", ""), "group": "その他", "subs": [],
               "workflow": {k: w.get(k) for k in ("file", "name", "last_run", "last_success", "fail_streak", "state", "period_days")},
               "problems": [{"level": lv, "reason": f"収集の実行: {m}"} for lv, m in w["problems"]]}
        row["status"] = "alert" if any(p["level"] == "alert" for p in row["problems"]) else "warn" if row["problems"] else "ok"
        for p in row["problems"]:
            add(row["id"], row["name"], row["group"], p["level"], p["reason"])
        sources.append(row)

    al = [a for a in alerts if a["level"] == "alert"]
    wn = [a for a in alerts if a["level"] == "warn"]
    if al:
        summary = "止まっている収集元: " + "、".join(f"{a['name']}（{a['reason']}）" for a in al[:5]) + (f" ほか{len(al) - 5}件" if len(al) > 5 else "")
    elif wn:
        summary = f"収集は動いています（注意 {len(wn)}件: " + "、".join(a["name"] for a in wn[:3]) + (" ほか" if len(wn) > 3 else "") + "）"
    else:
        summary = ""
    return {"checked_at": t.isoformat(), "status": "alert" if al else "warn" if wn else "ok", "summary": summary,
            "alerts": al + wn, "sources": sources, "snapshot": snap}


def update_history(hist: dict, res: dict, t: dt.datetime) -> dict:
    days = hist.setdefault("days", {})
    days[t.date().isoformat()] = {"checked_at": t.isoformat(), "status": res["status"], **res["snapshot"],
                                  "alerts": [a["id"] for a in res["alerts"] if a["level"] == "alert"]}
    for k in sorted(days)[:-HISTORY_DAYS]:
        del days[k]
    return hist


# ---------------- Issue ----------------

def issue_body(res: dict, site: str) -> str:
    al = [a for a in res["alerts"] if a["level"] == "alert"]
    wn = [a for a in res["alerts"] if a["level"] == "warn"]
    lines = [f"{MENTION} 収集の見張りが異常を見つけました（{res['checked_at'][:16].replace('T', ' ')} JST 時点）。", ""]
    lines += [f"- **{a['name']}**: {a['reason']}" for a in al]
    if wn:
        lines += ["", "<details><summary>注意（すぐには困らないもの）" + f" {len(wn)}件</summary>", ""]
        lines += [f"- {a['name']}: {a['reason']}" for a in wn[:40]]
        lines += ["", "</details>"]
    lines += [""] + ([f"収集元ごとの状況: {site}?q=収集の状況"] if site else []) + [
              "直ると自動で閉じます。", "", f"<!-- health-ids: {json.dumps(sorted(a['id'] for a in al))} -->"]
    return "\n".join(lines)


def sync_issue(gh: GitHub, res: dict, site: str) -> str:
    q = urllib.parse.quote(LABEL)
    try:
        gh.call("labels", "POST", {"name": LABEL, "color": "d73a4a", "description": "収集の見張り（scripts/health.py）が自動で開閉"})
    except urllib.error.HTTPError as e:
        if e.code != 422:   # 422 = もうある
            raise
    open_ = gh.call(f"issues?state=open&labels={q}&per_page=10") or []
    cur = open_[0] if open_ else None
    al = [a for a in res["alerts"] if a["level"] == "alert"]
    ids = sorted(a["id"] for a in al)
    if not al:
        if cur:
            gh.call(f"issues/{cur['number']}/comments", "POST", {"body": f"全部の収集元が元に戻りました（{res['checked_at'][:16].replace('T', ' ')} JST）。閉じます。"})
            gh.call(f"issues/{cur['number']}", "PATCH", {"state": "closed", "state_reason": "completed"})
            return f"closed #{cur['number']}"
        return "ok"
    body = issue_body(res, site)
    title = f"収集の異常: {al[0]['name']}" + (f" ほか{len(al) - 1}件" if len(al) > 1 else "")
    if not cur:
        new = gh.call("issues", "POST", {"title": title, "body": body, "labels": [LABEL]})
        return f"opened #{new['number']}"
    m = re.search(r"<!-- health-ids: (\[.*?\]) -->", cur.get("body") or "")
    before = set(json.loads(m.group(1))) if m else set()
    added, fixed = [a for a in al if a["id"] not in before], sorted(before - set(ids))
    gh.call(f"issues/{cur['number']}", "PATCH", {"title": title, "body": body})
    if added or fixed:
        msg = []
        if added:
            msg += [f"{MENTION} 新しい異常:"] + [f"- **{a['name']}**: {a['reason']}" for a in added]
        if fixed:
            msg += ["", "元に戻ったもの: " + "、".join(fixed)]
        gh.call(f"issues/{cur['number']}/comments", "POST", {"body": "\n".join(msg)})
    return f"updated #{cur['number']}"


def main():
    global WORKFLOWS
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default=str(ROOT / "scripts" / "health_sources.json"))
    ap.add_argument("--data", default=str(ROOT / "public" / "data"))
    ap.add_argument("--logs", default=str(ROOT / "build"), help="Releases から落とした *_source_log.jsonl の場所")
    ap.add_argument("--out", default=str(ROOT / "public" / "data" / "health.json"))
    ap.add_argument("--history", default=str(ROOT / "public" / "data" / "health_history.json"))
    ap.add_argument("--repo", default=os.environ.get("GITHUB_REPOSITORY", "akashin0730/construction-db"))
    ap.add_argument("--site", default="https://akashin0730.github.io/construction-db/", help="Issue に載せる画面の URL（空なら載せない）")
    ap.add_argument("--workflows", default=str(WORKFLOWS), help="見るワークフローの置き場（別のリポジトリを見るとき）")
    ap.add_argument("--issue", action="store_true", help="異常があれば Issue を開く・更新する・閉じる")
    ap.add_argument("--no-api", action="store_true", help="GitHub API を使わない（ワークフローは見ない）")
    args = ap.parse_args()

    WORKFLOWS = Path(args.workflows)
    t = now()
    token = os.environ.get("GH_TOKEN") or os.environ.get("GITHUB_TOKEN")
    gh = None if args.no_api else GitHub(args.repo, token)
    cfg = json.loads(Path(args.config).read_text(encoding="utf-8"))
    hp = Path(args.history)
    hist = json.loads(hp.read_text(encoding="utf-8")) if hp.exists() else {"days": {}}
    wf = check_workflows(gh, t, cfg.get("watch_workflows"))
    res = run_checks(cfg, Data(Path(args.data)), Path(args.logs), wf, hist, t)
    update_history(hist, res, t)
    snap = res.pop("snapshot")
    Path(args.out).write_text(json.dumps(res, ensure_ascii=False, indent=1, default=str) + "\n", encoding="utf-8")
    hp.write_text(json.dumps(hist, ensure_ascii=False, indent=0, sort_keys=True) + "\n", encoding="utf-8")
    print(f"status={res['status']} alerts={sum(a['level'] == 'alert' for a in res['alerts'])} warns={sum(a['level'] == 'warn' for a in res['alerts'])}")
    for a in res["alerts"]:
        print(f"  [{a['level']}] {a['name']}: {a['reason']}")
    if res["summary"]:
        print(res["summary"])
    if args.issue and gh:
        print("issue:", sync_issue(gh, res, args.site))
    del snap


if __name__ == "__main__":
    main()
