"""文章から受注高を拾う読み方（scripts/orders.py の prose）の答え合わせ。実際に読み違えた書き方を残す
  python tests/test_orders_prose.py
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
from orders import prose  # noqa: E402

CASES = [
    ("当連結会計年度の受注高は436,098百万円となりました。", {"orders": 436098e6}),
    ("受注高は前年同期に比べ326百万円増の7,941百万円となり、売上高は前年同期に比べ273百万円増の5,207百万円となりました。", {"orders": 7941e6}),
    # 前の年の数字を当期として読まない（宮地エンジニアリンググループ 2026年3月期）
    ("受注高につきましては714億円を受注した前年同期を大幅に下回る505億77百万円となりました。", {}),
    # 売上高を受注高として読まない（福田組 2020年12月期）
    ("受注高は前年同期比12.6%減の1,654億円余、売上高は同2.0%増の1,857億円余となりました。", {"orders": 1654e8}),
]


def main():
    for text, want in CASES:
        got = prose(f"<div>{text}</div>")
        assert got == want, f"{text}\n  期待 {want}\n  実際 {got}"
    print("ok")


if __name__ == "__main__":
    main()
