"""e-Stat API（政府統計の総合窓口）から建設業に関わる統計を取る。

アプリケーションIDは環境変数 ESTAT_APP_ID（GitHub Actions のシークレット）。
  python scripts/estat.py search "<語>" [--code 統計コード] [--year 2020]
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(__file__))
from common import http_get, log  # noqa: E402

API = "https://api.e-stat.go.jp/rest/3.0/app/json/"


def app_id() -> str:
    v = os.environ.get("ESTAT_APP_ID", "").strip()
    if not v:
        sys.exit("ESTAT_APP_ID が空です（Actions のシークレットに登録してください）")
    return v


def call(method: str, **params) -> dict:
    q = {"appId": app_id(), "lang": "J", **{k: v for k, v in params.items() if v not in (None, "")}}
    url = API + method + "?" + urllib.parse.urlencode(q)
    return json.loads(http_get(url, timeout=180))


def as_list(x):
    if x is None:
        return []
    return x if isinstance(x, list) else [x]


def txt(x):
    return x.get("$", "") if isinstance(x, dict) else (x or "")


def search(word: str, code: str | None, year: str | None, limit: int = 60):
    d = call("getStatsList", searchWord=word, statsCode=code, surveyYears=year, limit=limit)
    res = d["GET_STATS_LIST"]
    st = res["RESULT"]
    if str(st.get("STATUS")) != "0":
        log(f"status {st}")
    tables = as_list(res.get("DATALIST_INF", {}).get("TABLE_INF"))
    print(f"## search word={word} code={code} year={year} hits={res.get('DATALIST_INF', {}).get('NUMBER')}")
    for t in tables:
        print("\t".join([t.get("@id", ""), txt(t.get("STAT_NAME")), str(t.get("SURVEY_DATE", "")),
                         txt(t.get("STATISTICS_NAME"))[:60], txt(t.get("TITLE"))[:120], str(t.get("OVERALL_TOTAL_NUMBER", ""))]))


def meta(table_id: str):
    d = call("getMetaInfo", statsDataId=table_id)
    res = d["GET_META_INFO"]
    for obj in as_list(res["METADATA_INF"]["CLASS_INF"]["CLASS_OBJ"]):
        cls = as_list(obj.get("CLASS"))
        print(f"## {obj['@id']} {obj.get('@name')} ({len(cls)})")
        for c in cls[:400]:
            print(f"  {c.get('@code')}\t{c.get('@name')}\t{c.get('@level', '')}\t{c.get('@unit', '')}")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("search"); s.add_argument("word"); s.add_argument("--code"); s.add_argument("--year"); s.add_argument("--limit", type=int, default=60)
    m = sub.add_parser("meta"); m.add_argument("table_id")
    a = ap.parse_args()
    if a.cmd == "search":
        search(a.word, a.code, a.year, a.limit)
    elif a.cmd == "meta":
        meta(a.table_id)


if __name__ == "__main__":
    main()
