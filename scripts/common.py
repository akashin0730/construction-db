"""共通処理: 保存先・HTTP・取得ログ。"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD = ROOT / "build"          # Git には入れない作業場所（.gitignore）
PUBLIC = ROOT / "public"        # GitHub Pages に載せる小さいファイル
UA = os.environ.get("CDB_USER_AGENT", "construction-db/0.1 (+https://github.com/akashin0730/construction-db)")

JST = dt.timezone(dt.timedelta(hours=9))


def now_jst() -> dt.datetime:
    return dt.datetime.now(JST).replace(microsecond=0)


def log(*a):
    print(*a, file=sys.stderr, flush=True)


def http_get(url: str, headers: dict | None = None, timeout: int = 120, retries: int = 3) -> bytes:
    h = {"User-Agent": UA}
    h.update(headers or {})
    for i in range(retries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=h), timeout=timeout) as r:
                return r.read()
        except Exception as e:  # noqa: BLE001
            if i == retries - 1:
                raise
            log(f"retry {i + 1}: {url}: {e}")
            time.sleep(5 * (i + 1))
    raise RuntimeError("unreachable")


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def write_source_log(entry: dict, file: str = "source_log.jsonl"):
    """build/source_log.jsonl（または別ワークフロー用の file）に1行追記する。DB 構築時に source_log テーブルへ入れる。"""
    BUILD.mkdir(parents=True, exist_ok=True)
    with open(BUILD / file, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
