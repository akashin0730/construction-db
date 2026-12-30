"""取りに行けなかったときの扱い（scripts/orders.py・tanshin.py・press.py）の答え合わせ。通信はしない
  python tests/test_fetch_failures.py
"""
from __future__ import annotations

import datetime as dt
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import orders  # noqa: E402
import press  # noqa: E402
import tanshin  # noqa: E402

REAL = tanshin.Client


def test_orders():
    today = dt.date(2026, 12, 29)
    assert orders.expired({"submitted": "2016-12-22 16:17"}, today)          # 10年を過ぎた
    assert not orders.expired({"submitted": "2017-01-26 11:18"}, today)
    assert not orders.expired({}, today)
    try:
        orders.open_zip(b'{"metadata":{"status":"404"}}')
        raise SystemExit("zip でない応答を通した")
    except ValueError as e:
        assert "404" in str(e)


def run(state: dict, codes: list[str], answer) -> tuple[dict, list[str], bool]:
    """answer(code) が一覧を返すか、例外を投げる。戻り値は（保存された状態、見に行った会社、失敗で終わったか）"""
    asked = []

    class Fake:
        calls = 0

        def earnings(self, code):
            asked.append(code)
            return answer(code)

    tanshin.STATE.write_text(json.dumps(state))
    tanshin.Client = Fake
    tanshin.targets = lambda: [{"corp_no": c, "name": c, "code": c, "deep": True} for c in codes]
    failed = False
    try:
        tanshin.cmd_fetch(1)
    except SystemExit:
        failed = True
    return json.loads(tanshin.STATE.read_text()), asked, failed


def test_tanshin():
    tmp = Path(tempfile.mkdtemp())
    tanshin.BUILD, tanshin.STATE, tanshin.FACTS = tmp, tmp / "s.json", tmp / "f.parquet"
    tanshin.write_source_log = lambda *a, **k: None
    now = tanshin.now_jst()
    old = (now - dt.timedelta(days=1)).isoformat()
    known = {"done": ["/a.zip"], "last_doc": "2026-01-01", "checked": old}

    def down(code):
        raise RuntimeError("だめ")

    # 東証側が全部だめなら、「見た」ことにせず失敗で終わる
    st, _, failed = run({"1111": known}, ["1111", "2222"], down)
    assert failed and st == {"1111": known}, st
    # 一部だけだめなら記録して続け、だめだった会社は同じ日でもまた見に行く
    st, asked, failed = run({"1111": known, "3333": known}, ["1111", "3333"], lambda c: down(c) if c == "1111" else [])
    assert not failed and st["1111"]["error"] and set(asked) == {"1111", "3333"}
    assert run(st, ["1111", "3333"], lambda c: [])[1] == ["1111"]
    # 東証に無い会社（一度も取れていない）は毎日は見に行かない
    never = {"done": [], "error": "だめ", "checked": old}
    assert run({"9999": never}, ["9999"], down)[1:] == ([], False)
    assert run({"9999": {**never, "checked": (now - dt.timedelta(days=20)).isoformat()}, "1111": known},
               ["9999", "1111"], lambda c: down(c) if c == "9999" else [])[1] == ["1111", "9999"]
    # メンテナンス中は失敗にせず、状態も変えない
    def maintenance(code):
        raise tanshin.Maintenance("メンテナンス中")
    assert run({"1111": known}, ["1111"], maintenance)[::2] == ({"1111": known}, False)
    # 本物のお知らせページの形で見分ける
    class Res:
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def read(self): return "<title>東証 : メンテナンスによるサーバ一時停止のお知らせ</title>".encode()
    c = REAL.__new__(REAL)
    c.calls, c.op, tanshin.WAIT = 0, type("O", (), {"open": lambda *a, **k: Res()})(), 0
    try:
        c._req("x")
        raise SystemExit("メンテナンスを見分けられない")
    except tanshin.Maintenance:
        pass


def test_press():
    page = press.page_head("<title>年末年始のサイト休止のお知らせ</title><style>x</style><p>サイト休止期間 2026年12月25日（金）～</p>")
    assert page == "年末年始のサイト休止のお知らせ サイト休止期間 2026年12月25日（金）～"
    assert press.is_pause(503, page) and press.is_pause(502, "ただいま緊急メンテナンス中です")
    assert not press.is_pause(503, "Service Unavailable") and not press.is_pause(403, page) and not press.is_pause(200, page)


if __name__ == "__main__":
    test_orders()
    test_tanshin()
    test_press()
    print("ok")
