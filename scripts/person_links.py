"""人のつながりを、社内の役員の外へ広げる線（edges.py から呼ぶ。単独でも確認できる）

有報の役員の略歴・人事異動のお知らせ・ニュースの見出しから、次の線を作る（どれも公開資料の文字だけ。推定は C）。
  career_at     人 → 組織   略歴の勤め先・出身（銀行・省庁・他社・監査法人・大学…）。今も続く兼職は「兼職」と書く
  assoc_role    人 → 団体   業界団体などの役職（会長・理事など。略歴に書かれたもの）
  succeeded     人 → 人     後任（人事異動の「新しい職」と「前の職」が同じお知らせで一致 = B、有報の退任・新任が同じ役職 = C）
  mentioned_in  人 → ニュース 見出しに氏名（3文字以上）。その人の会社も見出しに出ていれば B、名前だけなら C（同姓同名の可能性）

組織の点の id は org:<正規化した名前>。建設関連の会社（companies_construction・辞書）に名寄せできたら法人番号の会社の点にする。
「(現 ○○)」があれば今の名前にまとめる（日本興業銀行 → みずほ銀行）。「同社」「同省」は直前の組織。

  python scripts/person_links.py check [氏名か社名の一部]
"""
from __future__ import annotations

import re
import sys
import unicodedata
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PUBLIC  # noqa: E402

DATA = PUBLIC / "data"
SRC_YUHO = "有価証券報告書「役員の状況」の略歴"

ERA = {"明治": 1867, "大正": 1911, "昭和": 1925, "平成": 1988, "令和": 2018}
DATE = re.compile(r"(?:(明治|大正|昭和|平成|令和)\s*(元|\d{1,2})|(\d{4}))\s*年\s*(\d{1,2})\s*月")
LEGAL = r"(?:株式会社|有限会社|合同会社|合資会社|合名会社|\(株\)|㈱)"
CORP_FORMS = ["一般社団法人", "公益社団法人", "一般財団法人", "公益財団法人", "社団法人", "財団法人", "独立行政法人", "国立研究開発法人",
              "国立大学法人", "学校法人", "地方独立行政法人", "特定非営利活動法人", "社会福祉法人", "医療法人", "弁護士法人", "税理士法人"]
FORMS = "|".join(CORP_FORMS)
NAMECH = r"[^\s、,，。()（）/]"
# 組織の書き方（長いものから）。1つの経歴の文に最初に出てくるものを、その経歴の勤め先とみなす
ORG_RES = [
    re.compile(rf"(?:{FORMS})\s*{NAMECH}{{2,30}}?(?=\s|$|[、,(（]|に|で|へ|入|常|理|会|監|顧|取|執|副|専|社)"),
    re.compile(rf"{LEGAL}\s*{NAMECH}{{1,25}}?(?=\s|$|[、,(（]|入社|に|で|へ|代表|取締|執行|常務|専務|社長|会長|顧問|監査|理事|副)"),
    re.compile(rf"{NAMECH}{{1,25}}?{LEGAL}"),
    re.compile(rf"{NAMECH}{{1,20}}?(?:銀行|信託銀行|信用金庫|信用組合|証券|生命保険|損害保険|海上火災保険)(?=\s|$|[、,(（]|入行|入社|に|で|へ|代表|取締|執行|常務|専務|頭取|社長|会長|顧問|監査|理事|副|支|本|営)"),
    re.compile(rf"{NAMECH}{{0,30}}?(?:監査法人|法律事務所|特許事務所|会計事務所|税理士事務所|会計士事務所|税理士法人|弁護士法人)"),
    re.compile(rf"(?:国土交通|建設|運輸|大蔵|財務|経済産業|通商産業|総務|自治|厚生労働|厚生|労働|農林水産|環境|文部科学|文部|外務|法務|防衛|内閣|警察|郵政|科学技術){{1}}(?:省|庁)"),
    re.compile(rf"{NAMECH}{{1,8}}?(?:庁|府|都庁|県庁|市役所|区役所|地方整備局|開発局|税務署|国税局|検察庁|裁判所)"),
    re.compile(rf"{NAMECH}{{1,20}}?(?:協会|連合会|協議会|工業会|団体連合会|商工会議所|同友会|研究所|研究機構|機構|公社|公団|事業団|センター)"),
    re.compile(rf"{NAMECH}{{1,15}}?(?:大学院|大学|高等専門学校)"),
]
SAME = re.compile(r"^(?:同社|同行|同省|同庁|同法人|同所|同協会|同会|同大学|同機構|同公団|同公社|同)")
SELF = re.compile(r"^(?:当社|当行|弊社)")
CURRENT = re.compile(r"現在に至る|現任|現職")
ROLE_WORDS = re.compile(r"(代表取締役[^\s、]*|取締役[^\s、]*|執行役員[^\s、]*|常務[^\s、]*|専務[^\s、]*|社長|会長|副会長|頭取|副頭取|顧問|相談役|監査役[^\s、]*|"
                        r"理事長|副理事長|専務理事|常務理事|理事|監事|評議員|局長|審議官|次官|部長|支店長|所長|教授|准教授|パートナー|弁護士|公認会計士|税理士|"
                        r"入社|入行|入省|入庁|入所|入会|退社|退任|退職|出向|転籍)")
ASSOC = re.compile(r"協会|連合会|協議会|工業会|団体連合会|商工会議所|同友会")


def to_ym(m: re.Match) -> str | None:
    era, ey, y, mo = m.groups()
    if y:
        yy = int(y)
    else:
        yy = ERA[era] + (1 if ey == "元" else int(ey))
    if not (1900 <= yy <= 2100 and 1 <= int(mo) <= 12):
        return None
    return f"{yy:04d}-{int(mo):02d}"


def norm(s: str) -> str:
    t = re.sub(r"[\s　]+", " ", unicodedata.normalize("NFKC", s or "")).strip()
    return re.sub(r"(有限責任|Japan|PwC|EY|KPMG|Deloitte) (?=\S)", r"\1", t)  # 「有限責任 あずさ監査法人」の空白


def org_kind(o: str) -> str:
    if re.search(r"省|庁|府|都庁|県庁|市役所|区役所|地方整備局|開発局|税務署|国税局|検察|裁判所", o) and not re.search(LEGAL, o):
        return "官公庁"
    if re.search(r"銀行|信用金庫|信用組合|証券|生命保険|損害保険|海上火災|信託|リース|ファイナンシャル|キャピタル", o):
        return "金融"
    if re.search(r"監査法人|会計事務所|会計士|税理士", o):
        return "会計"
    if re.search(r"法律事務所|弁護士|特許事務所", o):
        return "法律"
    if ASSOC.search(o) or re.search(r"一般社団法人|公益社団法人|一般財団法人|公益財団法人", o):
        return "団体"
    if re.search(r"大学|高等専門学校|研究所|研究機構|研究開発法人|学校法人", o):
        return "大学・研究"
    if re.search(r"機構|公社|公団|事業団|独立行政法人", o):
        return "公的機関"
    return "会社"


# 合併などで名前が変わった組織（略歴に「(現 ○○)」と書かれていないことが多いもの）→ 今の名前。点では今の名前にまとめ、元の名前は根拠に残す
LINEAGE = {
    "富士銀行": "株式会社みずほ銀行", "第一勧業銀行": "株式会社みずほ銀行", "日本興業銀行": "株式会社みずほ銀行", "みずほコーポレート銀行": "株式会社みずほ銀行",
    "三菱銀行": "株式会社三菱UFJ銀行", "東京銀行": "株式会社三菱UFJ銀行", "東京三菱銀行": "株式会社三菱UFJ銀行", "三和銀行": "株式会社三菱UFJ銀行",
    "東海銀行": "株式会社三菱UFJ銀行", "UFJ銀行": "株式会社三菱UFJ銀行", "三菱東京UFJ銀行": "株式会社三菱UFJ銀行",
    "住友銀行": "株式会社三井住友銀行", "さくら銀行": "株式会社三井住友銀行", "太陽神戸三井銀行": "株式会社三井住友銀行", "三井銀行": "株式会社三井住友銀行",
    "大和銀行": "株式会社りそな銀行", "あさひ銀行": "株式会社りそな銀行", "協和埼玉銀行": "株式会社りそな銀行",
    "住友信託銀行": "三井住友信託銀行株式会社", "中央三井信託銀行": "三井住友信託銀行株式会社", "三菱信託銀行": "三菱UFJ信託銀行株式会社",
    "等松・青木監査法人": "有限責任監査法人トーマツ", "監査法人トーマツ": "有限責任監査法人トーマツ", "トーマツ": "有限責任監査法人トーマツ",
    "新日本監査法人": "EY新日本有限責任監査法人", "新日本有限責任監査法人": "EY新日本有限責任監査法人", "太田昭和監査法人": "EY新日本有限責任監査法人",
    "センチュリー監査法人": "EY新日本有限責任監査法人", "朝日監査法人": "有限責任あずさ監査法人", "あずさ監査法人": "有限責任あずさ監査法人",
    "日本電信電話公社": "日本電信電話株式会社", "日本国有鉄道": "日本国有鉄道（国鉄）", "建設省": "国土交通省", "運輸省": "国土交通省",
    "国土庁": "国土交通省", "北海道開発庁": "国土交通省", "大蔵省": "財務省", "通商産業省": "経済産業省", "自治省": "総務省", "郵政省": "総務省",
    "厚生省": "厚生労働省", "労働省": "厚生労働省", "文部省": "文部科学省", "科学技術庁": "文部科学省", "環境庁": "環境省", "防衛庁": "防衛省",
    "日本道路公団": "高速道路会社（旧日本道路公団）", "住宅・都市整備公団": "独立行政法人都市再生機構", "都市基盤整備公団": "独立行政法人都市再生機構",
    "住宅金融公庫": "独立行政法人住宅金融支援機構",
}
LINEAGE_KEY = {}


def lineage(o: str) -> str:
    if not LINEAGE_KEY:
        LINEAGE_KEY.update({org_key(k): v for k, v in LINEAGE.items()})
    return LINEAGE_KEY.get(org_key(o), o)


def org_key(o: str) -> str:
    """同じ組織を1つにまとめる鍵（法人の種類の語・空白・記号を落とす）。"""
    t = norm(o)
    t = re.sub(LEGAL + "|" + FORMS, "", t)
    t = re.sub(r"[\s・\.,]|^有限責任|有限責任(?=監査法人)", "", t)
    return t


# 種類の語だけの名前（どの事務所か分からない）は点にしない
GENERIC = {"監査法人", "法律事務所", "特許事務所", "会計事務所", "税理士事務所", "会計士事務所", "税理士法人", "弁護士法人", "ホールディングス", "ジャパン",
           "グループ", "研究所", "センター", "協会", "大学", "大学院", "機構", "銀行", "証券", "事務所", "代表", "税理士法人代表"}


def clean_org(o: str) -> str:
    o = norm(o).replace("(株)", "株式会社").replace("㈱", "株式会社")
    o = re.sub(r"^(?:元|前|旧)\s*", "", o)
    # 「株式会社○○」の形は名前の後ろの職・部署まで拾いやすいので切る（「株式会社レノバ社外」「…東北福島支店長」）
    if re.match(LEGAL + "|" + FORMS, o):
        o = re.sub(r"(?<=.{4})(?:常勤|非常勤)?(?:社外)?(?:取締役|監査役|評議員|理事長?|会長|社長|顧問|入行|入社|入所|入省|就任|執行役員|代表|"
                   r"[^\s]{0,10}(?:支店|支社|営業所|本店|本部|事業部|研究所長)長?|社外|常勤|非常勤).*$", "", o)
    o = re.sub(r"(?<=.{3})(?:非常勤)?(?:講師|委員長?|理事長?|評議員|会長|顧問|参与|客員教授|教授|准教授|研究員|所長)$", "", o)
    # 省庁は部局まで書かれていても省庁にまとめる（国土交通省関東地方整備局 → 国土交通省）
    m = re.match(r"^(\S{1,8}?(?:省|庁))(?=\S)", o)
    if m and not re.search(LEGAL, o) and not o.startswith(m.group(1) + "舎"):
        o = m.group(1)
    return o.strip(" 、,")


def find_org(t: str) -> tuple[str | None, int]:
    """文の中で最初に出てくる組織の名前と位置。"""
    best = None
    for rx in ORG_RES:
        m = rx.search(t)
        if m and (best is None or m.start() < best[1] or (m.start() == best[1] and len(m.group(0)) > len(best[0]))):
            best = (m.group(0), m.start())
    if not best:
        return None, -1
    tail = t[best[1] + len(best[0]):]
    ext = re.match(r"(?:連合会|協議会)", tail)  # 「日本港湾空港建設協会連合会」を「…協会」で切らない
    o = clean_org(best[0] + (ext.group(0) if ext else ""))
    # 「株式会社」だけ・短すぎる・役職の言葉だけのものは捨てる
    k = org_key(o)
    if len(k) < 2 or k in GENERIC or ROLE_WORDS.fullmatch(k) or re.fullmatch(r"(?:同|当|弊)?(?:社|行|省|庁)", k):
        return None, -1
    return o, best[1]


def parse_career(text: str) -> list[dict]:
    """略歴の文字 → [{ym, org, role, current, text}]。org=None は当社、'"' は直前と同じ。"""
    t = norm(text)
    # 「(~2023年7月)」「(2020年6月退任)」のような終わりの年月は、経歴の区切りと読まないように印に置き換える
    t = re.sub(r"[(（]\s*[~〜～]\s*" + DATE.pattern + r"\s*[)）]", lambda m: f" 〔終{to_ym(DATE.search(m.group(0))) or ''}〕", t)
    ms = [m for m in DATE.finditer(t)]
    out = []
    prev = None
    for i, m in enumerate(ms):
        body = t[m.end(): ms[i + 1].start() if i + 1 < len(ms) else len(t)].strip(" 、,")
        ym = to_ym(m)
        if not ym or not body:
            continue
        cur = bool(CURRENT.search(body))
        end = re.search(r"〔終(\d{4}-\d{2})〕", body)
        body = re.sub(r"\s*〔終[^〕]*〕", "", body)
        body2 = re.sub(r"\(?(?:現在に至る|現任|現職)\)?|\(注\)\d*|\(～?[^)]*退任\)|\(~[^)]*\)", "", body).strip()
        if SELF.match(body2):
            prev = None
            out.append({"ym": ym, "org": None, "role": body2[2:].strip()[:60], "current": cur, "text": body[:120]})
            continue
        if SAME.match(body2) and prev:
            out.append({"ym": ym, "org": prev, "role": SAME.sub("", body2).strip()[:60], "current": cur, "text": body[:120], "same": True,
                        "end": end.group(1) if end else None})
            continue
        # 「(現 ○○)」は今の名前を使う。括弧の中の注記（子会社名の説明など）は組織探しから外す
        now = re.search(r"\(\s*現\s*[:：]?\s*([^()]+?)\)", body2)
        head = re.sub(r"\([^()]*\)", " ", body2)
        org, pos = find_org(head)
        if not org:
            # 「当社」で始まらない・組織が見つからない文（資格の登録など）は人の経歴だけ。前の組織は引き継がない
            out.append({"ym": ym, "org": "", "role": head[:60], "current": cur, "text": body[:120]})
            continue
        if now:
            o2, _ = find_org(now.group(1))
            if o2 and org_kind(o2) == org_kind(org):
                org = o2
        role = head[pos + len(org):].strip() if org in head else head
        rm = ROLE_WORDS.search(head[pos:])
        prev = org
        out.append({"ym": ym, "org": org, "role": (rm.group(0) if rm else role)[:60], "current": cur, "text": body[:120], "end": end.group(1) if end else None})
    return out


def corp_names(con) -> list[tuple[str, str]]:
    """建設関連の会社の名前 → 法人番号（辞書の略称・別名と上場会社の正式名）。長い名前から当てる。"""
    import json

    names = []
    o = DATA / "ontology.json"
    if o.exists():
        for c in json.loads(o.read_text(encoding="utf-8")).get("companies", []):
            for a in [c.get("name"), c.get("short"), *(c.get("aliases") or []), *(c.get("former_names") or [])]:
                if a and len(org_key(a)) >= 3:
                    names.append((org_key(a), c["corp_no"]))
    comp = DATA / "companies_construction.parquet"
    if comp.exists():
        for corp, n in con.execute(f"SELECT corp_no, name FROM '{comp}' WHERE sec_code IS NOT NULL").fetchall():
            if n and len(org_key(n)) >= 3:
                names.append((org_key(n), corp))
    return sorted(set(names), key=lambda x: -len(x[0]))


def person_id(name: str, birth_ym: str | None) -> str:
    return re.sub(r"[\s　]+", "", unicodedata.normalize("NFKC", name or "")) + "|" + (birth_ym or "")


def careers(con) -> list[dict]:
    p = DATA / "officer_construction.parquet"
    if not p.exists():
        return []
    names = corp_names(con)
    exact = {k: c for k, c in names}
    # 略歴の組織名を正式な社名のまま企業一覧（建設関連）で引く。同じ名前が1社だけのときに限る
    full = {}
    comp = DATA / "companies_construction.parquet"
    if comp.exists():
        for n, c in con.execute(f"""SELECT replace(replace(name, ' ', ''), '　', ''), any_value(corp_no)
                                    FROM '{comp}' GROUP BY 1 HAVING count(*) = 1""").fetchall():
            full[unicodedata.normalize("NFKC", n)] = c
    out = []
    seen = set()
    for corp, period, title, name, birth, outside, career in con.execute(
            f"SELECT corp_no, period, title, name, birth_ym, outside, career FROM '{p}' WHERE career IS NOT NULL ORDER BY corp_no, period DESC").fetchall():
        pid = person_id(name, birth)
        if pid in seen and False:
            continue
        rows = parse_career(career)
        # 同じ人・同じ組織は1本の線にまとめる（最初と最後の年月・役職の並び）
        by: dict[str, dict] = {}
        for r in rows:
            if not r["org"]:
                continue
            was = r["org"]
            r["org"] = lineage(r["org"])
            if r["org"] != was:
                r["text"] = f"{r['text']}（{was}は今の{r['org']}）"
            k = org_key(r["org"])
            c = exact.get(k)
            if not c and re.search(LEGAL, r["org"]):
                c = full.get(re.sub(r"\s", "", unicodedata.normalize("NFKC", r["org"])))
            if not c:  # 「清水建設」と「清水建設株式会社」のような違いは鍵でそろう。前方一致は4文字以上の社名だけ
                c = next((cc for kk, cc in names if len(kk) >= 4 and (k.startswith(kk) and len(k) - len(kk) <= 2)), None)
            if c == corp:
                continue
            x = by.setdefault(k, {"org": r["org"], "corp": c, "from": r["ym"], "to": r["ym"], "roles": [], "current": False, "text": []})
            x["to"] = max(x["to"], r.get("end") or r["ym"])
            x["current"] = x["current"] or r["current"]
            if r["role"] and r["role"] not in x["roles"]:
                x["roles"].append(r["role"])
            x["text"].append(f"{r['ym']} {r['text']}")
        for k, x in by.items():
            if (pid, k) in seen:
                continue
            seen.add((pid, k))
            kind = org_kind(x["org"])
            roles = "・".join(x["roles"])[:80]
            assoc = kind == "団体" and re.search(r"会長|理事|監事|委員|幹事|評議員|顧問", roles)
            rel = "assoc_role" if assoc else "career_at"
            out.append({"a": pid, "a_type": "person", "rel": rel, "b": x["corp"] or "org:" + k, "b_type": "company" if x["corp"] else "org",
                        "a_name": re.sub(r"[\s　]+", "", name), "b_name": x["org"], "valid_from": x["from"] + "-01",
                        "valid_to": None if x["current"] else x["to"] + "-01", "n": len(x["text"]),
                        "confidence": "B" if x["corp"] or kind != "会社" else "B",
                        "source": SRC_YUHO, "source_url": None,
                        "evidence": f"{kind}｜{'兼職（現在も）' if x['current'] else '経歴'}｜{roles}｜{period}期・{title}"[:240]})
    return out


def successions(con) -> list[dict]:
    """後任: 同じお知らせで、ある人の「前の職」と別の人の「新しい職」が同じ（B）。有報の退任と新任が同じ役職（C）。"""
    out = []
    j = DATA / "jinji_construction.parquet"
    off = DATA / "officer_construction.parquet"
    oid = {}
    if off.exists():
        for corp, name, birth in con.execute(f"SELECT DISTINCT corp_no, name, birth_ym FROM '{off}'").fetchall():
            oid[(corp, re.sub(r"[\s　]+", "", name))] = person_id(name, birth)
    pid = lambda corp, n: oid.get((corp, n)) or f"s|{corp}|{n}"  # noqa: E731  画面の人の id（app.js loadStaff と同じ）
    k = lambda s: re.sub(r"[\s　※*()（）\d]+|兼.*$", "", norm(s or ""))  # noqa: E731
    if j.exists():
        rows = con.execute(f"SELECT corp_no, name, post_new, post_old, coalesce(effective_on, announced_on), url, doc_title FROM '{j}'").fetchall()
        by = {}
        for corp, name, pn, po, d, url, dt in rows:
            by.setdefault((corp, url), []).append((re.sub(r"[\s　]+", "", name or ""), pn or "", po or "", d, dt))
        seen = set()
        for (corp, url), xs in by.items():
            new = {}
            for n, pn, po, d, dt in xs:
                if len(k(pn)) >= 4:
                    new.setdefault(k(pn), []).append((n, pn, d))
            for n, pn, po, d, dt in xs:
                if len(k(po)) < 4:
                    continue
                for m, pn2, d2 in new.get(k(po), []):
                    if m == n or len(new[k(po)]) > 1:
                        continue
                    key = (corp, n, m, k(po))
                    if key in seen:
                        continue
                    seen.add(key)
                    out.append({"a": pid(corp, m), "a_type": "person", "rel": "succeeded", "b": pid(corp, n), "b_type": "person",
                                "a_name": m, "b_name": n, "valid_from": d2, "valid_to": None, "n": 1, "confidence": "B",
                                "source": "各社の人事異動のお知らせ", "source_url": url,
                                "evidence": f"{corp}｜{po}｜{n}の前の職に{m}が就く（{dt or ''}）"[:240]})
    oc = DATA / "officer_change_construction.parquet"
    if oc.exists():
        # 有報の役員: 同じ期に、同じ役職（社長・会長など1人だけの職）を退任した人と新任・役職変更で就いた人
        TOP = re.compile(r"^(代表取締役社長|代表取締役会長|取締役社長|取締役会長|代表取締役副社長|常勤監査役|監査等委員会委員長)")
        ch = con.execute(f"SELECT corp_no, period, change, name, title_before, title_after FROM '{oc}'").fetchall()
        by = {}
        for corp, period, c, name, tb, ta in ch:
            by.setdefault((corp, period), []).append((c, re.sub(r"[\s　]+", "", name or ""), tb or "", ta or ""))
        for (corp, period), xs in by.items():
            left = {}
            for c, n, tb, ta in xs:
                m = TOP.match(tb)
                if m and (c == "退任" or (c == "役職変更" and not ta.startswith(m.group(1)))):
                    left.setdefault(m.group(1), []).append(n)
            for c, n, tb, ta in xs:
                m = TOP.match(ta)
                if not m or c not in ("新任", "役職変更") or tb.startswith(m.group(1)):
                    continue
                prev = left.get(m.group(1), [])
                if len(prev) == 1 and prev[0] != n:
                    out.append({"a": pid(corp, n), "a_type": "person", "rel": "succeeded", "b": pid(corp, prev[0]), "b_type": "person",
                                "a_name": n, "b_name": prev[0], "valid_from": f"{period}-01", "valid_to": None, "n": 1, "confidence": "C",
                                "source": "有価証券報告書「役員の状況」（前の期との比べ）", "source_url": None,
                                "evidence": f"{corp}｜{m.group(1)}｜{period}期に{prev[0]}が外れ{n}が就いた（推定）"})
    return out


def news_mentions(con) -> list[dict]:
    """見出しに氏名が出てくるニュース。氏名は3文字以上。その人の会社も見出しに付いていれば B、名前だけなら C。"""
    nw = DATA / "news.parquet"
    if not nw.exists():
        return []
    people = {}  # 名前 → [(id, {会社})]
    off, ex, jj = DATA / "officer_construction.parquet", DATA / "exec_construction.parquet", DATA / "jinji_construction.parquet"
    oid = {}
    if off.exists():
        for corp, name, birth in con.execute(f"SELECT DISTINCT corp_no, name, birth_ym FROM '{off}'").fetchall():
            n = re.sub(r"[\s　]+", "", name)
            oid[(corp, n)] = person_id(name, birth)
            people.setdefault(n, {}).setdefault(person_id(name, birth), set()).add(corp)
    for f in (ex, jj):
        if f.exists():
            for corp, name in con.execute(f"SELECT DISTINCT corp_no, name FROM '{f}'").fetchall():
                n = re.sub(r"[\s　]+", "", name or "")
                if not re.fullmatch(r"[一-龥々ヶヵ]{3,6}|[一-龥々]{1,4}[ぁ-んァ-ヶー]{1,4}[一-龥々]*", n) or re.search(r"[県市町村区都府道省庁局会社部課]$", n):
                    continue
                i = oid.get((corp, n)) or f"s|{corp}|{n}"
                people.setdefault(n, {}).setdefault(i, set()).add(corp)
    names = [n for n in people if len(n) >= 3]
    if not names:
        return []
    rx = re.compile("|".join(map(re.escape, sorted(names, key=len, reverse=True))))
    out = []
    for date, title, media, url, corps in con.execute(f"SELECT date, title, media, url, corp_nos FROM '{nw}'").fetchall():
        cs = set(re.split(r"[ ,;|]+", corps or "")) - {""}
        for m in set(rx.findall(title or "")):
            ids = people[m]
            for i, pc in ids.items():
                hit = bool(pc & cs)
                if not hit and (len(ids) > 1 or len(m) < 4):
                    continue  # 会社が見出しにない短い名前・同じ名前が2人以上は付けない
                out.append({"a": i, "a_type": "person", "rel": "mentioned_in", "b": url, "b_type": "news", "a_name": m, "b_name": title,
                            "valid_from": date, "valid_to": date, "n": 1, "confidence": "B" if hit else "C", "source": media or "ニュース",
                            "source_url": url, "evidence": "見出しに氏名と会社" if hit else "見出しに同じ氏名（同姓同名の可能性・推定）"})
    return out


def all_edges(con) -> list[dict]:
    return careers(con) + successions(con) + news_mentions(con)


def main() -> int:
    import collections

    import duckdb

    con = duckdb.connect()
    q = sys.argv[2] if len(sys.argv) > 2 else None
    es = all_edges(con)
    print("線:", dict(collections.Counter(e["rel"] for e in es)), " 確からしさ:", dict(collections.Counter(e["confidence"] for e in es)))
    orgs = collections.Counter(e["b_name"] for e in es if e["rel"] in ("career_at", "assoc_role"))
    print("よく出る組織:", orgs.most_common(40))
    kinds = collections.Counter(e["evidence"].split("｜")[0] for e in es if e["rel"] in ("career_at", "assoc_role"))
    print("組織の種類:", dict(kinds))
    if q:
        for e in es:
            if q in (e["a_name"] or "") or q in (e["b_name"] or ""):
                print(e["rel"], e["a_name"], "→", e["b_name"], e["valid_from"], e["valid_to"], e["confidence"], e["evidence"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
