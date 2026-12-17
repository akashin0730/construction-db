"""つながり（線）を全部、同じ1つの形にそろえる → public/data/edges.parquet

どのデータから来た線も、次の列を持つ（ontology/schema.yaml の relations と ontology/README.md「線の共通の形」）。
  a, a_type, rel, b, b_type   どこから・どこへ・何の線か（会社は法人番号、人は 氏名|生年月（執行役員・部長は s|法人番号|氏名）、
                              発注者は局の id、略歴の組織は org:正規化した名前、ニュースは URL）
  a_name, b_name              画面に出す名前（法人番号が閉鎖済みで会社一覧にない側のため）
  valid_from, valid_to        いつからいつまで（合併は合併日。受注・JV・競合はデータで見えた最初と最後の契約日）
  n, amount                   回数・金額の合計（受注した工事の件数と契約額など）
  confidence                  A = 公式の番号で一致 / B = 名前で1社に名寄せ / C = 推定（略称・文字一致）
  source, source_url          出典（名前とURL）
  evidence                    根拠の文字（元の社名・JV名など）

  python scripts/edges.py [--master build/company.parquet]

線を上書きしない・消さない作りの元データ（法人番号の履歴、有報、入札結果）から毎回作り直すので、このファイルは直接直さない。
誤った名寄せは元の辞書（ontology/*.yaml）や名寄せの規則を直して作り直す。
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PUBLIC, log, now_jst  # noqa: E402

DATA = PUBLIC / "data"
OUT = DATA / "edges.parquet"
COLS = {"a": "VARCHAR", "a_type": "VARCHAR", "rel": "VARCHAR", "b": "VARCHAR", "b_type": "VARCHAR", "a_name": "VARCHAR", "b_name": "VARCHAR",
        "valid_from": "DATE", "valid_to": "DATE", "n": "INTEGER", "amount": "DOUBLE", "confidence": "VARCHAR",
        "source": "VARCHAR", "source_url": "VARCHAR", "evidence": "VARCHAR"}
WORST = lambda xs: max((x for x in xs if x), default=None)  # noqa: E731  A < B < C（文字の大きい方が弱い）


def mergers(con, master: Path | None) -> list[dict]:
    """国税庁の法人番号: 合併で閉鎖した会社 → 合併先（承継先法人番号）。建設関連の会社が片方にあるものだけ。"""
    if not master or not master.exists():
        log("企業マスタなし: 合併の線は前回のものを使う")
        if OUT.exists():
            return [dict(zip(COLS, r)) for r in con.execute(f"SELECT {', '.join(COLS)} FROM '{OUT}' WHERE rel = 'merged_into'").fetchall()]
        return []
    comp = DATA / "companies_construction.parquet"
    rows = con.execute(f"""
        SELECT m.corp_no, m.name, m.successor_corp_no, s.name, m.close_date
        FROM '{master}' m LEFT JOIN '{master}' s ON s.corp_no = m.successor_corp_no AND s.valid_to IS NULL
        WHERE m.valid_to IS NULL AND m.close_cause = '11' AND m.successor_corp_no IS NOT NULL
          AND (m.successor_corp_no IN (SELECT corp_no FROM '{comp}') OR m.corp_no IN (SELECT corp_no FROM '{comp}'))""").fetchall()
    return [{"a": a, "a_type": "company", "rel": "merged_into", "b": b, "b_type": "company", "a_name": an, "b_name": bn,
             "valid_from": d, "valid_to": d, "n": 1, "confidence": "A", "source": "国税庁 法人番号公表サイト（閉鎖事由: 合併・承継先法人番号）",
             "source_url": f"https://www.houjin-bangou.nta.go.jp/henkorireki-johoto.html?selHouzinNo={a}", "evidence": an} for a, an, b, bn, d in rows]


BID_SETS = [  # (工事, 入札した会社, JV の構成員, 出典の名前)。国（整備局）と自治体で同じ形
    ("tender_construction.parquet", "bidder_construction.parquet", "jv_member_construction.parquet", "国土交通省 各地方整備局「入札結果データ」"),
    ("tender_local.parquet", "bidder_local.parquet", "jv_member_local.parquet", None),  # 出典は自治体ごと（tender_local.source_name）
]


def bids(con) -> list[dict]:
    out = []
    for tn, bn, jn, src in BID_SETS:
        t, b, j = DATA / tn, DATA / bn, DATA / jn
        if not (t.exists() and b.exists()):
            continue
        cols = {d[0] for d in con.execute(f"SELECT * FROM '{t}' LIMIT 0").description}
        agency = "t.bureau, t.bureau_name" if "bureau" in cols else "t.agency, t.agency_name"
        srcname = f"'{src}'" if src else "string_agg(DISTINCT t.source_name, '・')"
        cdate = "t.contract_date" if src else "coalesce(t.contract_date, t.bid_date)"
        # 受注: 会社 → 発注者（地方整備局・自治体）。落札した工事の件数・契約額の合計
        for corp, ag, aname, n, amt, d0, d1, confs, url, sname in con.execute(f"""
                SELECT x.corp_no, {agency}, count(*), sum(x.amount), min({cdate}), max({cdate}),
                       list(DISTINCT x.confidence), any_value(t.source_url), {srcname}
                FROM '{b}' x JOIN '{t}' t USING (tender_id) WHERE x.won AND x.corp_no IS NOT NULL GROUP BY ALL""").fetchall():
            out.append({"a": corp, "a_type": "company", "rel": "won_from", "b": ag, "b_type": "agency", "b_name": aname, "valid_from": d0, "valid_to": d1,
                        "n": n, "amount": amt, "confidence": WORST(confs), "source": sname, "source_url": url})
        # JV の構成員 → 落札した JV では一緒に受注、入札だけなら一緒に入札（どちらも「JVを組んだ」）
        if j.exists():
            for a, b2, n, d0, d1, ev, sname in con.execute(f"""
                    WITH m AS (SELECT DISTINCT tender_id, jv_name, corp_no FROM '{j}' WHERE corp_no IS NOT NULL)
                    SELECT m1.corp_no, m2.corp_no, count(DISTINCT m1.tender_id), min({cdate}), max({cdate}), any_value(m1.jv_name), {srcname}
                    FROM m m1 JOIN m m2 ON m1.tender_id = m2.tender_id AND m1.jv_name = m2.jv_name AND m1.corp_no < m2.corp_no
                    JOIN '{t}' t ON t.tender_id = m1.tender_id GROUP BY m1.corp_no, m2.corp_no""").fetchall():
                out.append({"a": a, "a_type": "company", "rel": "jv_with", "b": b2, "b_type": "company", "valid_from": d0, "valid_to": d1, "n": n,
                            "confidence": "C", "source": sname, "evidence": ev})
        # 競合: 同じ工事に入札した会社どうし（2回以上）。入札した全社が載っている発注者だけで起きる
        for a, b2, n, wa, wb, d0, d1, ca, cb, sname in con.execute(f"""
                WITH x AS (SELECT DISTINCT tender_id, corp_no, won, confidence FROM '{b}' WHERE corp_no IS NOT NULL)
                SELECT x1.corp_no, x2.corp_no, count(*), sum(x1.won::INT), sum(x2.won::INT), min({cdate}), max({cdate}),
                       max(x1.confidence), max(x2.confidence), {srcname}
                FROM x x1 JOIN x x2 ON x1.tender_id = x2.tender_id AND x1.corp_no < x2.corp_no JOIN '{t}' t ON t.tender_id = x1.tender_id
                GROUP BY x1.corp_no, x2.corp_no HAVING count(*) >= 2""").fetchall():
            out.append({"a": a, "a_type": "company", "rel": "bid_against", "b": b2, "b_type": "company", "valid_from": d0, "valid_to": d1, "n": n,
                        "confidence": WORST([ca, cb]), "source": sname, "evidence": f"同じ工事に{n}回入札（落札 {wa}回 対 {wb}回）"})
    # 国と自治体の両方で競った会社どうしは2本になる → 1本にまとめる（回数は足す）
    merged, rest = {}, []
    for e in out:
        if e["rel"] != "bid_against":
            rest.append(e)
            continue
        k = (e["a"], e["b"])
        if k in merged:
            m = merged[k]
            m["n"] += e["n"]
            m["valid_from"] = min(m["valid_from"], e["valid_from"]) if m["valid_from"] and e["valid_from"] else m["valid_from"] or e["valid_from"]
            m["valid_to"] = max(m["valid_to"], e["valid_to"]) if m["valid_to"] and e["valid_to"] else m["valid_to"] or e["valid_to"]
            m["source"] = f"{m['source']}・{e['source']}"
            m["evidence"] = f"{m['evidence']}／{e['evidence']}"
        else:
            merged[k] = e
    return rest + list(merged.values())


def yuho(con) -> list[dict]:
    """有報から作った親子会社・役員（relations.json）を同じ形にする。"""
    p = DATA / "relations.json"
    if not p.exists():
        return []
    r = json.loads(p.read_text(encoding="utf-8"))
    out = []
    for l in r["links"]:
        if not (l.get("parent") and l.get("child")):
            continue
        conf = {"curated": "A", "name_unique": "B", "name_same_pref": "B"}.get(l.get("method"), "C")
        out.append({"a": l["parent"], "a_type": "company", "rel": "parent_of", "b": l["child"], "b_type": "company", "b_name": l.get("child_name"),
                    "valid_to": None, "n": 1, "amount": l.get("ratio"), "confidence": conf,
                    "source": "有価証券報告書「関係会社の状況」" if conf != "A" else "ontology/companies.yaml", "evidence": f"{l.get('category')}・{l.get('period') or ''}"})
    for pe in r["people"]:
        for x in pe["roles"]:
            out.append({"a": pe["id"], "a_type": "person", "rel": "officer_of", "b": x["corp_no"], "b_type": "company", "a_name": pe["name"],
                        "n": 1, "confidence": "B", "source": "有価証券報告書「役員の状況」", "evidence": f"{x.get('title') or ''}・{x.get('period') or ''}"})
    return out


BUREAU_ID = {"北海道開発局": "hkd", "東北地方整備局": "thr", "関東地方整備局": "ktr", "北陸地方整備局": "hrr", "中部地方整備局": "cbr",
             "近畿地方整備局": "kkr", "中国地方整備局": "cgr", "四国地方整備局": "skr", "九州地方整備局": "qsr", "沖縄総合事務局": "ogb"}


def sanctions(con) -> list[dict]:
    """国交省ネガティブ情報: 会社 → 処分した機関（監督処分・指名停止）。1件の処分 = 1本の線。"""
    p = DATA / "sanction_construction.parquet"
    if not p.exists():
        return []
    out = []
    for corp, name, agency, kind, action, d, p1, law, cause, url in con.execute(
            f"SELECT corp_no, name, agency, kind, action, date, period_to, law, cause, source_url FROM '{p}'").fetchall():
        out.append({"a": corp, "a_type": "company", "rel": "sanctioned_by", "b": BUREAU_ID.get(agency, agency), "b_type": "agency",
                    "a_name": name, "b_name": agency, "valid_from": d, "valid_to": p1, "n": 1, "confidence": "A",
                    "source": f"国土交通省 ネガティブ情報等検索サイト（{kind}）", "source_url": url,
                    "evidence": f"{action}・{law or ''}・{(cause or '')[:120]}"})
    return out


def holders(con) -> list[dict]:
    """有報の大株主（信託口などは除く）と政策保有株式（特定投資株式）。"""
    out = []
    sh, ch = DATA / "shareholder_construction.parquet", DATA / "crossholding_construction.parquet"
    if sh.exists():
        for corp, period, rank, name, ratio, holder, conf in con.execute(
                f"SELECT corp_no, period, rank, name, ratio, holder_corp_no, confidence FROM '{sh}' "
                f"WHERE holder_corp_no IS NOT NULL AND holder_corp_no <> corp_no QUALIFY row_number() OVER (PARTITION BY corp_no, holder_corp_no ORDER BY period DESC) = 1").fetchall():
            out.append({"a": holder, "a_type": "company", "rel": "shareholder_of", "b": corp, "b_type": "company", "a_name": name,
                        "valid_from": f"{period}-01" if period else None, "n": rank, "amount": ratio, "confidence": conf,
                        "source": "有価証券報告書「大株主の状況」", "evidence": f"{rank}位・{ratio}%（{period}期末）"})
    if ch.exists():
        for corp, period, name, shares, amount, purpose, mutual, issuer, conf in con.execute(
                f"SELECT corp_no, period, name, shares, amount, purpose, mutual, issuer_corp_no, confidence FROM '{ch}' "
                f"WHERE issuer_corp_no IS NOT NULL AND issuer_corp_no <> corp_no QUALIFY row_number() OVER (PARTITION BY corp_no, issuer_corp_no ORDER BY period DESC, amount DESC NULLS LAST) = 1").fetchall():
            out.append({"a": corp, "a_type": "company", "rel": "holds_shares_of", "b": issuer, "b_type": "company", "b_name": name,
                        "valid_from": f"{period}-01" if period else None, "n": int(shares) if shares else None, "amount": amount, "confidence": conf,
                        "source": "有価証券報告書「株式の保有状況（特定投資株式）」",
                        "evidence": f"{'相手も当社株を保有・' if mutual else ''}{(purpose or '')[:120]}"})
    return out


ROLE_REL = {"施工": "builds", "設計": "designs", "施主": "orders"}


def projects(con) -> list[dict]:
    """民間などの建設物件（scripts/projects.py）: 会社 → 物件（施工・設計・施主）と、施工会社 → 施主（同じ物件で何件）。"""
    pj, pp = DATA / "project_construction.parquet", DATA / "project_party_construction.parquet"
    if not (pj.exists() and pp.exists()):
        return []
    out = []
    cols = {r[0] for r in con.execute(f"DESCRIBE SELECT * FROM '{pp}'").fetchall()}
    pn = "party_name" if "party_name" in cols else "NULL"  # 古い形のファイル（会社の名前の列がない）でも動くように
    for corp, pname, pid, role, name, stage, d, conf, src, url, kind in con.execute(
            f"SELECT corp_no, {pn}, project_id, role, project_name, stage, date, confidence, source_name, source_url, kind FROM '{pp}'").fetchall():
        out.append({"a": corp, "a_type": "company", "rel": ROLE_REL.get(role, role), "b": pid, "b_type": "project", "a_name": pname, "b_name": name,
                    "valid_from": d, "valid_to": d, "n": 1, "confidence": conf, "source": src, "source_url": url, "evidence": f"{kind}・{stage}"})
    for a, b, n, d0, d1, confs, ev in con.execute(f"""
            WITH c AS (SELECT DISTINCT project_id, corp_no, confidence, date, project_name FROM '{pp}' WHERE role = '施工'),
                 o AS (SELECT DISTINCT project_id, corp_no, confidence FROM '{pp}' WHERE role = '施主')
            SELECT c.corp_no, o.corp_no, count(DISTINCT c.project_id), min(c.date), max(c.date), list(DISTINCT c.confidence) || list(DISTINCT o.confidence),
                   string_agg(DISTINCT c.project_name, '・')
            FROM c JOIN o USING (project_id) WHERE c.corp_no <> o.corp_no GROUP BY ALL""").fetchall():
        out.append({"a": a, "a_type": "company", "rel": "built_for", "b": b, "b_type": "company", "valid_from": d0, "valid_to": d1, "n": n,
                    "confidence": WORST(confs), "source": "標識設置届・業界紙/各社リリースの見出し（scripts/projects.py）", "evidence": (ev or "")[:200]})
    return out


def people(con) -> list[dict]:
    """人のつながりを社内の外へ（scripts/person_links.py）: 略歴の勤め先・兼職・団体の役職、後任、見出しに出る人。"""
    from person_links import all_edges

    return all_edges(con)


def gbiz(con) -> list[dict]:
    """Gビズインフォ（scripts/gbiz.py）: 会社 → 国の機関。補助金を受けた・表彰された・国の調達を受注した（機関ごとに件数・金額の合計）。"""
    out = []
    # 図が重くならないように、補助金は合計1千万円以上か3件以上、調達は合計1億円以上か3件以上の機関だけ線にする（表彰は全部）
    spec = [("subsidy", "subsidized_by", "補助金", "amount", "sum(amount) >= 1e7 OR count(*) >= 3"),
            ("commendation", "commended_by", "表彰", "NULL", "true"),
            ("procurement", "procured_by", "調達", "amount", "sum(amount) >= 1e8 OR count(*) >= 3")]
    for k, rel, label, amt, keep in spec:
        p = DATA / f"gbiz_{k}_construction.parquet"
        if not p.exists():
            continue
        for corp, agency, n, total, d0, d1, ev in con.execute(f"""
                SELECT corp_no, agency, count(*), sum({amt}), min(date), max(date),
                       string_agg(title, '・' ORDER BY date DESC NULLS LAST)
                FROM '{p}' WHERE agency IS NOT NULL AND NOT gone GROUP BY 1, 2 HAVING {keep}""").fetchall():
            out.append({"a": corp, "a_type": "company", "rel": rel, "b": "gov:" + agency, "b_type": "agency", "b_name": agency,
                        "valid_from": d0, "valid_to": d1, "n": n, "amount": total, "confidence": "A",
                        "source": f"Gビズインフォ（経済産業省）{label}情報", "source_url": "https://info.gbiz.go.jp/", "evidence": (ev or "")[:200]})
    return out


def main() -> int:
    import duckdb

    ap = argparse.ArgumentParser()
    ap.add_argument("--master", type=Path)
    a = ap.parse_args()
    con = duckdb.connect()
    parts = {"合併": mergers(con, a.master), "入札": bids(con), "有報": yuho(con), "処分": sanctions(con), "株主": holders(con), "物件": projects(con), "人": people(con), "国": gbiz(con)}
    rows = [x for v in parts.values() for x in v]
    con.execute(f"CREATE TABLE e ({', '.join(f'{k} {v}' for k, v in COLS.items())})")
    con.executemany(f"INSERT INTO e VALUES ({', '.join('?' * len(COLS))})", [[x.get(k) for k in COLS] for x in rows])
    con.execute(f"COPY (SELECT * FROM e ORDER BY rel, a, b) TO '{OUT}' (FORMAT parquet, COMPRESSION zstd)")
    by = dict(con.execute("SELECT rel, count(*) FROM e GROUP BY 1 ORDER BY 1").fetchall())
    stats = {"updated": now_jst().isoformat(), "edges": len(rows), "by_rel": by,
             "by_confidence": dict(con.execute("SELECT coalesce(confidence, '-'), count(*) FROM e GROUP BY 1 ORDER BY 1").fetchall())}
    (DATA / "edges_stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    log(f"wrote {OUT.name} ({OUT.stat().st_size:,} bytes): {json.dumps(stats, ensure_ascii=False)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
