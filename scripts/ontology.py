"""オントロジー（会社・業界区分・テーマ・指標・期間・地域・業種・言い回しの辞書）を組み立てて確かめる。

元は ontology/*.yaml（人が直す）。ここから次を作る（直接は直さない）:
  public/data/ontology.json  … 検索窓（public/ontology.js）が読む
  public/data/groups.json    … 業界グループ（従来の形。scripts/news.py などが読む）
  scripts/physical_ai.json   … フィジカルAIの分野・段階・会社・事例（scripts/theme_deep.py が読む）
  scripts/news_themes.json   … ニュースのテーマ分け（従来の形。scripts/news.py が読む）

使い方:
  python scripts/ontology.py build          # YAML → 上の3ファイル
  python scripts/ontology.py check          # 法人番号の検査用数字・参照切れ・別名の衝突・正規表現を確かめる（作り直した結果が最新かも見る）
  python scripts/ontology.py test           # ontology/tests.yaml の質問を検索窓と同じ解釈エンジン（node）で読んで答え合わせ
  python scripts/ontology.py tag "見出し"   # 収集した文章にテーマ・会社・業種・地域の印を付けて見る
  python scripts/ontology.py relations [--master build/company.parquet]
                                            # 有報の役員を「人」に、関係会社を法人番号の親子に結んで public/data/relations.json を作る
                                            # （--master は全法人の企業マスタ。無ければ建設関連の会社だけで名寄せする）

収集スクリプトからは:
  from ontology import Ontology
  o = Ontology.load()
  o.tag("大林組、生成AIで施工計画")  # -> {"themes": ["ai"], "companies": ["7010401088742"], ...}
PyYAML は build/check/test のときだけ要る（収集スクリプトは作った JSON を読むので要らない）。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import tempfile
import unicodedata
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "ontology"
PUBLIC = ROOT / "public"
OUT = PUBLIC / "data" / "ontology.json"
GROUPS = PUBLIC / "data" / "groups.json"
NEWS_THEMES = ROOT / "scripts" / "news_themes.json"
PHYSICAL_AI = ROOT / "scripts" / "physical_ai.json"
FILES = ["companies", "themes", "metrics", "periods", "places", "trades", "occupations", "lexicon", "schema", "deep", "tech"]
GENERATED = "ontology/*.yaml から scripts/ontology.py build で作るファイル。直接直さず ontology/ を直す。"


# ---------------------------------------------------------------- 読み込みと組み立て

def read_sources() -> dict:
    import yaml

    return {f: yaml.safe_load((SRC / f"{f}.yaml").read_text(encoding="utf-8")) or {} for f in FILES}


def uniq(xs):
    out = []
    for x in xs:
        if x not in out:
            out.append(x)
    return out


def compile_ontology(src: dict) -> dict:
    comp = src["companies"]
    cats = comp["categories"]
    by_id = {c["id"]: c for c in cats}

    # 会社: 区分をまたいで1社1件にまとめる（別名などは足し合わせる）
    companies: dict[str, dict] = {}
    for c in cats:
        for m in c.get("members") or []:
            e = companies.setdefault(m["corp_no"], {"corp_no": m["corp_no"], "short": m["short"], "aliases": [],
                                                    "former_names": [], "aliases_en": [], "categories": []})
            for k in ("aliases", "former_names", "aliases_en"):
                e[k] = uniq(e[k] + list(m.get(k) or []))
            for k in ("parent", "parent_name", "note"):
                if m.get(k):
                    e[k] = m[k]
            e["categories"] = uniq(e["categories"] + [c["id"]])

    def members_of(cid: str, seen=()) -> list[str]:
        c = by_id[cid]
        out = [m["corp_no"] for m in c.get("members") or []]
        for sub in c.get("includes") or []:
            if sub not in seen:
                out += members_of(sub, seen + (cid,))
        return uniq(out)

    categories = []
    for c in cats:
        mem = members_of(c["id"])
        for corp in mem:  # includes で入った会社にも区分を付ける（「ゼネコン」に入る、など）
            companies[corp]["categories"] = uniq(companies[corp]["categories"] + [c["id"]])
        categories.append({"id": c["id"], "name": c["name"], "aliases": uniq(c.get("aliases") or []),
                           "includes": c.get("includes") or [], "members": mem})

    themes = [{"id": t["id"], "name": t["name"], "query_words": uniq(t.get("query_words") or []),
               "news_regex": t["news_regex"], "categories": t.get("categories") or [],
               "sources": t.get("sources") or [], "related": t.get("related") or []} for t in src["themes"]["themes"]]
    m = src["metrics"]
    p = src["periods"]
    pl = src["places"]
    lx = src["lexicon"]
    return {
        "_about": GENERATED + " 中身の説明は ontology/README.md。",
        "version": 1,
        "categories": categories,
        "companies": list(companies.values()),
        "themes": themes,
        "metrics": m["metrics"],
        "concepts": m["concepts"],
        "directions": m["directions"],
        "periods": {"fiscal_year_start_month": p["fiscal_year_start_month"], "types": p["types"],
                    "eras": p["eras"], "relative": p["relative"]},
        "places": {"prefectures": [{"name": n, "short": short_pref(n)} for n in pl["prefectures"]], "regions": pl["regions"]},
        "trades": src["trades"]["trades"],
        "occupations": src["occupations"]["occupations"],
        "workforce": {"measures": src["occupations"]["measures"], "default": src["occupations"]["default"],
                      "by_area_words": src["occupations"]["by_area_words"]},
        "intents": lx["intents"],
        "person_titles": lx.get("person_titles", []),
        "honorifics": lx.get("honorifics", []),
        "filler": uniq(lx["filler"]),
        "particles": lx["particles"],
        "deep": {"days": src["deep"].get("days", []), "weekly_summary_day": src["deep"].get("weekly_summary_day"),
                 "plan": src["deep"].get("deep", [])},
        "tech": {k: src["tech"].get(k) or [] for k in ("groups", "techs", "orgs")},
    }


def short_pref(n: str) -> str:
    return n if n == "北海道" else re.sub(r"[都府県]$", "", n)


def legacy_groups(o: dict) -> dict:
    """従来の groups.json の形（scripts/news.py・古い画面用）。"""
    comp = {c["corp_no"]: c for c in o["companies"]}
    groups = []
    for c in o["categories"]:
        members = []
        for corp in c["members"]:
            e = comp[corp]
            m = {"corp_no": corp, "short": e["short"], "aliases": uniq(e["aliases"] + e["former_names"])}
            if e["aliases_en"]:
                m["aliases_en"] = e["aliases_en"]
            if e.get("note"):
                m["note"] = e["note"]
            members.append(m)
        groups.append({"id": c["id"], "name": c["name"], "aliases": c["aliases"], "members": members})
    return {"_about": "業界グループの辞書。" + GENERATED, "groups": groups}


def legacy_news_themes(o: dict) -> dict:
    themes = []
    for t in o["themes"]:
        x = {"id": t["id"], "name": t["name"], "groups": t["categories"], "keywords": t["news_regex"]}
        if t["sources"]:
            x["sources"] = t["sources"]
        themes.append(x)
    return {"_about": "記事のテーマ分け。" + GENERATED + " keywords は見出しに当てる正規表現、groups はその業界区分の会社が見出しに出たらこのテーマ、sources は媒体ごとに必ず付けるテーマ。",
            "themes": themes}


def physical_ai() -> dict:
    """フィジカルAIの分野・段階・会社・事例（画面は読まないので ontology.json には入れない。scripts/theme_deep.py が読む）"""
    import yaml

    d = yaml.safe_load((SRC / "physical_ai.yaml").read_text(encoding="utf-8"))
    return {"_about": "フィジカルAIの整理の辞書。" + GENERATED, **d}


def dump(obj) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=1) + "\n"


def outputs() -> dict[Path, str]:
    o = compile_ontology(read_sources())
    return {OUT: dump(o), GROUPS: dump(legacy_groups(o)), NEWS_THEMES: dump(legacy_news_themes(o)),
            PHYSICAL_AI: dump(physical_ai())}


def cmd_build() -> None:
    for path, text in outputs().items():
        path.write_text(text, encoding="utf-8")
        print(f"wrote {path.relative_to(ROOT)} ({len(text.encode()):,} bytes)")


# ---------------------------------------------------------------- 確かめる

def corp_no_ok(s: str) -> bool:
    """法人番号の検査用数字（先頭1桁）。9 - (下から奇数桁×1 + 偶数桁×2 の和) mod 9。"""
    if not re.fullmatch(r"\d{13}", s or ""):
        return False
    body = s[1:]
    total = sum(int(d) * (1 if i % 2 == 0 else 2) for i, d in enumerate(reversed(body)))
    return int(s[0]) == 9 - total % 9


def nkey(s: str) -> str:
    """別名の衝突を見るための正規化（検索窓の norm とほぼ同じ: NFKC・小文字・ひらがな→カタカナ・空白除去）。"""
    t = unicodedata.normalize("NFKC", s or "").lower()
    t = "".join(chr(ord(c) + 0x60) if "ぁ" <= c <= "ゖ" else c for c in t)
    return re.sub(r"[\s　]+", "", re.sub(r"[‐‑‒–—―ー－-]", "ー", t))


def cmd_check() -> int:
    src = read_sources()
    o = compile_ontology(src)
    errors, warns = [], []

    # 1) 法人番号
    for c in o["companies"]:
        if not corp_no_ok(c["corp_no"]):
            errors.append(f"法人番号の検査用数字が合わない: {c['corp_no']} {c['short']}")
        if c.get("parent") and c["parent"] not in {x["corp_no"] for x in o["companies"]}:
            errors.append(f"親会社 {c['parent']} が companies.yaml に無い（{c['short']}）。無い会社は parent_name に名前で書く")
    names = company_names([c["corp_no"] for c in o["companies"]])
    if names is None:
        warns.append("public/data/companies_construction.parquet を読めないので、法人番号と社名の突き合わせを飛ばした（duckdb が要る）")
    else:
        for c in o["companies"]:
            n = names.get(c["corp_no"])
            if n is None:
                warns.append(f"{c['corp_no']} {c['short']} は建設関連の会社データに無い（閉鎖・合併していないか確かめる）")
            elif nkey(c["short"]).replace("hd", "")[:2] not in nkey(n) and not any(nkey(a)[:2] in nkey(n) for a in c["aliases"] + c["former_names"]):
                warns.append(f"{c['corp_no']} の登記上の商号は「{n}」。略称「{c['short']}」で合っているか確かめる")

    # 2) 参照切れ
    cat_ids = {c["id"] for c in o["categories"]}
    theme_ids = {t["id"] for t in o["themes"]}
    metric_ids = {m["id"] for m in o["metrics"]}
    for c in src["companies"]["categories"]:
        for sub in c.get("includes") or []:
            if sub not in cat_ids:
                errors.append(f"区分 {c['id']} の includes に無い区分: {sub}")
    for t in o["themes"]:
        for x in t["categories"]:
            if x not in cat_ids:
                errors.append(f"テーマ {t['id']} の categories に無い区分: {x}")
        for x in t["related"]:
            if x not in theme_ids:
                errors.append(f"テーマ {t['id']} の related に無いテーマ: {x}")
        try:
            re.compile(t["news_regex"])
        except re.error as e:
            errors.append(f"テーマ {t['id']} の news_regex が正規表現として読めない: {e}")
    pai = physical_ai()
    for k in ("fields", "stages", "players"):
        names = [x["name"] for x in pai[k]]
        for dup in {n for n in names if names.count(n) > 1}:
            errors.append(f"physical_ai.yaml の {k} で名前が重複: {dup}")
        for x in pai[k]:
            try:
                re.compile(x["regex"])
            except re.error as e:
                errors.append(f"physical_ai.yaml の {k}「{x['name']}」の regex が読めない: {e}")
    deep_days = o["deep"]["days"]
    for d in o["deep"]["plan"]:
        if d.get("theme") not in theme_ids:
            errors.append(f"deep.yaml に無いテーマ: {d.get('theme')}")
        if d.get("day") not in deep_days:
            errors.append(f"deep.yaml のテーマ {d.get('theme')} の曜日が読めない: {d.get('day')}")
        if "patents" in (d.get("extras") or []) and not d.get("patent_regex"):
            errors.append(f"deep.yaml のテーマ {d.get('theme')} は patents があるのに patent_regex が無い")
        try:
            re.compile(d.get("patent_regex") or "")
        except re.error as e:
            errors.append(f"deep.yaml のテーマ {d.get('theme')} の patent_regex が読めない: {e}")
    for dup in {d["theme"] for d in o["deep"]["plan"] if [x["theme"] for x in o["deep"]["plan"]].count(d["theme"]) > 1}:
        errors.append(f"deep.yaml でテーマが重複: {dup}")
    group_ids = {g["id"] for g in o["tech"]["groups"]}
    for t in o["tech"]["techs"]:
        if t["group"] not in group_ids:
            errors.append(f"tech.yaml の {t['id']} に無い束: {t['group']}")
        for k in ("match", "not"):
            try:
                re.compile(t.get(k) or "")
            except re.error as e:
                errors.append(f"tech.yaml の {t['id']} の {k} が読めない: {e}")
    for k in ("techs", "orgs"):
        ids = [x["id"] for x in o["tech"][k]]
        for dup in {i for i in ids if ids.count(i) > 1}:
            errors.append(f"tech.yaml の {k} で id が重複: {dup}")
    for c in o["concepts"]:
        for x in c["metrics"]:
            if x not in metric_ids:
                errors.append(f"concept {c['id']} に無い指標: {x}")
    for d in o["directions"]:
        if d.get("metric") and d["metric"] not in metric_ids:
            errors.append(f"directions に無い指標: {d['metric']}")
    prefs = {p["name"] for p in o["places"]["prefectures"]}
    if len(prefs) != 47:
        errors.append(f"都道府県が47ではない: {len(prefs)}")
    for r in o["places"]["regions"]:
        for x in r["prefectures"]:
            if x not in prefs:
                errors.append(f"地方 {r['id']} に無い都道府県: {x}")
    if sorted(t["code"] for t in o["trades"]) != list(range(1, 30)):
        errors.append("許可業種が1〜29そろっていない")
    occ_ids = [x["id"] for x in o["occupations"]]
    for dup in {x for x in occ_ids if occ_ids.count(x) > 1}:
        errors.append(f"職種の id が重複: {dup}")
    if o["workforce"]["default"] not in occ_ids:
        errors.append(f"occupations.yaml の default が職種に無い: {o['workforce']['default']}")
    for x in o["occupations"]:
        if x.get("trade") and x["trade"] not in range(1, 30):
            errors.append(f"職種 {x['id']} の trade が1〜29ではない: {x['trade']}")
        try:
            re.compile(x["ts"])
        except (re.error, KeyError) as e:
            errors.append(f"職種 {x['id']} の ts が読めない: {e}")
    for dup in {x for x in [c["id"] for c in o["categories"]] if [c["id"] for c in o["categories"]].count(x) > 1}:
        errors.append(f"区分の id が重複: {dup}")
    for dup in {x for x in theme_ids if [t["id"] for t in o["themes"]].count(x) > 1}:
        errors.append(f"テーマの id が重複: {dup}")

    # 3) 同じ呼び名が別の会社を指していないか（指していたらどちらとも決められない）
    owner: dict[str, set[str]] = {}
    for c in o["companies"]:
        for a in [c["short"], *c["aliases"], *c["former_names"], *c["aliases_en"]]:
            owner.setdefault(nkey(a), set()).add(c["corp_no"])
    for k, v in owner.items():
        if len(v) > 1:
            errors.append(f"呼び名「{k}」が複数の会社を指している: {sorted(v)}")
    # 種類をまたぐ同じ語は許す（「スーパーゼネコン」は区分でもテーマでもある）が、会社名と他の語の重なりは知らせる
    other: dict[str, list[str]] = {}
    for c in o["categories"]:
        for a in c["aliases"]:
            other.setdefault(nkey(a), []).append(f"区分:{c['id']}")
    for t in o["trades"]:
        for a in t["words"]:
            other.setdefault(nkey(a), []).append(f"業種:{t['name']}")
    for k in owner:
        if k in other:
            warns.append(f"会社の呼び名「{k}」が {other[k]} と同じ")

    # 4) 作ったファイルが最新か
    for path, text in outputs().items():
        if not path.exists() or path.read_text(encoding="utf-8") != text:
            errors.append(f"{path.relative_to(ROOT)} が ontology/*.yaml と合っていない → python scripts/ontology.py build")

    for w in warns:
        print("注意:", w)
    for e in errors:
        print("誤り:", e)
    print(f"会社 {len(o['companies'])}・区分 {len(o['categories'])}・テーマ {len(o['themes'])}・指標 {len(o['metrics'])}・"
          f"業種 {len(o['trades'])}・地方 {len(o['places']['regions'])}。誤り {len(errors)}・注意 {len(warns)}")
    return 1 if errors else 0


def company_names(corps: list[str]) -> dict[str, str] | None:
    f = PUBLIC / "data" / "companies_construction.parquet"
    try:
        import duckdb
    except ImportError:
        return None
    if not f.exists():
        return None
    rows = duckdb.sql(f"SELECT corp_no, name FROM '{f}' WHERE corp_no IN ({','.join(repr(c) for c in corps)})").fetchall()
    return dict(rows)


def cmd_test() -> int:
    import yaml

    cases = yaml.safe_load((SRC / "tests.yaml").read_text(encoding="utf-8"))
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump(cases, f, ensure_ascii=False)
    return subprocess.call(["node", str(ROOT / "tests" / "ontology.test.mjs"), f.name, str(OUT), str(RELATIONS)])


# ---------------------------------------------------------------- 収集スクリプト用

class Ontology:
    """作った ontology.json を読み、文章に印（テーマ・会社・業種・地域）を付ける。"""

    def __init__(self, data: dict):
        self.data = data
        self.theme_re = [(t["id"], re.compile(t["news_regex"])) for t in data["themes"]]
        self.cat_themes: dict[str, list[str]] = {}
        for t in data["themes"]:
            for c in t["categories"]:
                self.cat_themes.setdefault(c, []).append(t["id"])
        words = []  # (正規化した語, 種類, id)
        for c in data["companies"]:
            for a in [c["short"], *c["aliases"], *c["former_names"], *c["aliases_en"]]:
                words.append((nkey(a), "company", c["corp_no"]))
        for t in data["trades"]:
            for a in t["words"]:
                words.append((nkey(a), "trade", t["name"]))
        for p in data["places"]["prefectures"]:
            for a in uniq([p["name"], p["short"]]):
                words.append((nkey(a), "pref", p["name"]))
        for r in data["places"]["regions"]:
            for a in r["words"]:
                words.append((nkey(a), "region", r["id"]))
        self.words = sorted(words, key=lambda x: -len(x[0]))

    @classmethod
    def load(cls, path: Path = OUT) -> "Ontology":
        return cls(json.loads(path.read_text(encoding="utf-8")))

    def tag(self, text: str) -> dict:
        t = unicodedata.normalize("NFKC", text or "")
        k = nkey(t)
        out = {"themes": [], "companies": [], "trades": [], "prefectures": [], "regions": []}
        for word, kind, ident in self.words:
            if len(word) < 2 or word not in k:
                continue
            k = k.replace(word, "\0")
            key = {"company": "companies", "trade": "trades", "pref": "prefectures", "region": "regions"}[kind]
            if ident not in out[key]:
                out[key].append(ident)
        for tid, rx in self.theme_re:
            if rx.search(t):
                out["themes"].append(tid)
        comp = {c["corp_no"]: c for c in self.data["companies"]}
        for corp in out["companies"]:
            for cat in comp[corp]["categories"]:
                for tid in self.cat_themes.get(cat, []):
                    if tid not in out["themes"]:
                        out["themes"].append(tid)
        return out


# ---------------------------------------------------------------- 関係（人・親子会社）

RELATIONS = PUBLIC / "data" / "relations.json"
LEGAL_ABBR = [("(株)", "株式会社"), ("(有)", "有限会社"), ("(同)", "合同会社"), ("(資)", "合資会社"), ("(名)", "合名会社"),
              ("(一社)", "一般社団法人"), ("(一財)", "一般財団法人"), ("(社)", "社団法人"), ("(財)", "財団法人")]
LEGAL_WORDS = re.compile(r"株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人|社団法人|財団法人")
# 有報の「関係会社の状況」の区分 → 親子のどちら向きか（child: その会社が有報を出した会社の子、parent: 親）
AFFILIATE_DIR = {"連結子会社": "child", "非連結子会社": "child", "持分法適用関連会社": "child", "持分法適用の関連会社": "child",
                 "持分法適用非連結子会社": "child", "関連会社": "child", "親会社": "parent", "その他の関係会社": "parent"}


def houjin_key(name: str) -> str:
    """社名を国税庁の商号の書き方（英数字は全角、空白なし、(株)は株式会社）にそろえる。"""
    t = unicodedata.normalize("NFKC", name or "")
    t = re.sub(r"[\s　]+", "", t)
    for a, b in LEGAL_ABBR:
        t = t.replace(a, b)
    t = re.sub(r"[※\*]+\d*$|\(注\d*\)$", "", t)
    return "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" and c not in "()" else c for c in t).replace("(", "（").replace(")", "）")


def cmd_relations(master: Path | None) -> None:
    import duckdb

    data = PUBLIC / "data"
    o = json.loads(OUT.read_text(encoding="utf-8"))
    con = duckdb.connect()
    comp = data / "companies_construction.parquet"
    listed = dict(con.sql(f"SELECT corp_no, name FROM '{comp}' WHERE sec_code IS NOT NULL").fetchall())
    pref_of = dict(con.sql(f"SELECT corp_no, pref_name FROM '{comp}'").fetchall())

    # 1) 関係会社 → 法人番号（名前が全国で1社、または有報を出した会社と同じ都道府県で1社のときだけ結ぶ）
    aff = con.sql(f"""SELECT corp_no, period, name, category, ratio FROM '{data / "affiliate_construction.parquet"}'
                      WHERE change = '現在'""").fetchall()
    keys = sorted({houjin_key(n) for _, _, n, _, _ in aff if LEGAL_WORDS.search(houjin_key(n))})
    src = f"'{master}'" if master and Path(master).exists() else f"'{comp}'"
    where = "close_date IS NULL AND valid_to IS NULL" if src != f"'{comp}'" else "TRUE"
    con.execute("CREATE TEMP TABLE k (key VARCHAR)")
    con.executemany("INSERT INTO k VALUES (?)", [(x,) for x in keys])
    cand: dict[str, list[tuple[str, str]]] = {}
    for key, corp, pref in con.sql(f"""SELECT k.key, m.corp_no, m.pref_name FROM {src} m
                                       JOIN k ON replace(replace(m.name, ' ', ''), '　', '') = k.key WHERE {where}""").fetchall():
        cand.setdefault(key, []).append((corp, pref))
    links, matched = [], 0
    for corp, period, name, category, ratio in aff:
        d = AFFILIATE_DIR.get(category or "")
        if not d:
            continue
        cs = cand.get(houjin_key(name), [])
        other, method = None, None
        if len(cs) == 1:
            other, method = cs[0][0], "name_unique"
        elif len(cs) > 1:
            same = [c for c, p in cs if p == pref_of.get(corp)]
            if len(same) == 1:
                other, method = same[0], "name_same_pref"
        if other == corp:
            other = None
        matched += other is not None
        e = {"category": category, "ratio": ratio, "period": period, "method": method or "unmatched"}
        if d == "child":
            e |= {"parent": corp, "child": other, "child_name": name}
        else:
            e |= {"parent": other, "parent_name": name, "child": corp}
        links.append(e)
    # 辞書（companies.yaml）に人が書いた親会社
    for c in o["companies"]:
        if c.get("parent") or c.get("parent_name"):
            links.append({"parent": c.get("parent"), "parent_name": c.get("parent_name"), "child": c["corp_no"],
                          "child_name": c["short"], "category": "親会社（辞書）", "method": "curated"})

    # 2) 役員 → 人（person_id が同じなら同じ人。社外取締役の兼任がつながる）
    people: dict[str, dict] = {}
    for corp, period, title, name, pid, outside in con.sql(f"""
            SELECT corp_no, period, title, name, person_id, outside FROM '{data / "officer_construction.parquet"}'
            ORDER BY corp_no, period""").fetchall():
        p = people.setdefault(pid, {"id": pid, "name": re.sub(r"[\s　]+", "", name or ""), "roles": []})
        p["roles"].append({"corp_no": corp, "title": title, "period": period, "outside": bool(outside)})
    # 3) 経歴の代わりに出すリンク: 会社 → 最新の有報の書類番号と期、公式サイト（Gビズインフォ）
    sources = {c: {"doc": d, "period": p} for c, d, p in
               con.sql(f"SELECT DISTINCT corp_no, doc_id, period FROM '{data / 'officer_construction.parquet'}' ORDER BY 1").fetchall()}
    prof = data / "gbiz_profile_construction.parquet"
    if prof.exists():
        for c, u in con.sql(f"SELECT corp_no, url FROM '{prof}' WHERE url LIKE 'http%'").fetchall():
            if c in sources:
                sources[c]["site"] = u
    out = {"_about": "有報（役員・関係会社）と ontology/companies.yaml から scripts/ontology.py relations で作るファイル。直接直さない。"
                     " links: 親会社(parent)→子会社(child)。法人番号が分からない側は *_name だけ。method は名寄せの方法。"
                     " people: 役員を1人ずつにまとめたもの（役職と氏名だけ。id は同じ氏名の別の人を分ける番号つき）。"
                     " sources: 役員の経歴を見てもらう先（有報の書類番号・公式サイト）。",
           "links": links, "people": sorted(people.values(), key=lambda p: p["id"]), "sources": sources}
    RELATIONS.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    multi = sum(1 for p in people.values() if len({r["corp_no"] for r in p["roles"]}) > 1)
    print(f"wrote {RELATIONS.relative_to(ROOT)} ({RELATIONS.stat().st_size:,} bytes): 親子 {len(links)}件（法人番号まで結べた {matched}件）・"
          f"人 {len(people)}人（2社以上の役員 {multi}人）")


def main() -> int:
    cmd = sys.argv[1] if len(sys.argv) > 1 else ""
    if cmd == "build":
        cmd_build()
        return 0
    if cmd == "check":
        return cmd_check()
    if cmd == "test":
        return cmd_test()
    if cmd == "relations":
        m = sys.argv[sys.argv.index("--master") + 1] if "--master" in sys.argv else None
        cmd_relations(Path(m) if m else None)
        return 0
    if cmd == "tag":
        print(json.dumps(Ontology.load().tag(" ".join(sys.argv[2:])), ensure_ascii=False, indent=1))
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main())
