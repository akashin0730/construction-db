"""役員の後任の線（edges.py から呼ぶ。単独でも確認できる）

  succeeded     人 → 人     後任（有報の役員の表で、同じ期に同じ役職を退任した人と就いた人 = C。推定）

個人の情報は役職と氏名だけを扱う。略歴の勤め先・兼職、部長などの人事異動、見出しに出た氏名は線にしない
（経歴は会社の有報と公式サイトで見てもらう）。

  python scripts/person_links.py check [氏名の一部]
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from common import PUBLIC  # noqa: E402

DATA = PUBLIC / "data"


def successions(con) -> list[dict]:
    """後任: 有報の退任と新任が同じ役職（C）。"""
    out = []
    off = DATA / "officer_construction.parquet"
    oid = {}
    if off.exists():
        for corp, name, i in con.execute(f"SELECT DISTINCT corp_no, name, person_id FROM '{off}'").fetchall():
            oid[(corp, re.sub(r"[\s　]+", "", name))] = i
    pid = lambda corp, n: oid.get((corp, n)) or f"s|{corp}|{n}"  # noqa: E731  画面の人の id（app.js loadStaff と同じ）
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


def all_edges(con) -> list[dict]:
    return successions(con)


def main() -> int:
    import duckdb

    q = sys.argv[2] if len(sys.argv) > 2 else None
    es = all_edges(duckdb.connect())
    print("後任の線:", len(es))
    for e in es:
        if q and (q in e["a_name"] or q in e["b_name"]):
            print(e["a_name"], "→", e["b_name"], e["valid_from"], e["evidence"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
