"""できた動画を YouTube に投稿する（標準ライブラリだけ）。公開範囲は radio/config.json。

環境変数 YT_CLIENT_ID / YT_CLIENT_SECRET / YT_REFRESH_TOKEN。
使い方: python radio/upload.py radio/out/2026-12-24   → 標準出力の最後の行に動画のURL
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent


def token() -> str:
    body = urllib.parse.urlencode({"client_id": os.environ["YT_CLIENT_ID"], "client_secret": os.environ["YT_CLIENT_SECRET"],
                                   "refresh_token": os.environ["YT_REFRESH_TOKEN"], "grant_type": "refresh_token"}).encode()
    try:
        return json.loads(urllib.request.urlopen("https://oauth2.googleapis.com/token", body, timeout=60).read())["access_token"]
    except urllib.error.HTTPError as e:
        sys.exit(f"YouTube の接続が切れています（{e.code} {json.loads(e.read() or b'{}').get('error')}）。リフレッシュトークンを取り直してください")


def main() -> None:
    out = Path(sys.argv[1])
    cfg = json.loads((HERE / "config.json").read_text())
    meta = json.loads((out / "plan.json").read_text())
    video = (out / "video.mp4").read_bytes()
    body = {"snippet": {"title": meta["video_title"][:100], "description": (out / "description.txt").read_text()[:4900], "tags": cfg["tags"],
                        "categoryId": cfg["category"], "defaultLanguage": "ja", "defaultAudioLanguage": "ja"},
            "status": {"privacyStatus": cfg["privacy"], "selfDeclaredMadeForKids": False}}
    auth = {"Authorization": f"Bearer {token()}"}
    start = urllib.request.Request("https://www.googleapis.com/upload/youtube/v3/videos?uploadType=resumable&part=snippet,status", json.dumps(body).encode(),
                                   {**auth, "Content-Type": "application/json; charset=UTF-8", "X-Upload-Content-Type": "video/mp4", "X-Upload-Content-Length": str(len(video))}, method="POST")
    try:
        where = urllib.request.urlopen(start, timeout=60).headers["Location"]
    except urllib.error.HTTPError as e:
        sys.exit(f"投稿を始められません（{e.code}）: {e.read().decode()[:800]}")
    # 送信は1回だけ。途中で切れたら、届いているかを聞いてから続きを送る（同じ動画を2本作らないため）
    sent = 0
    for i in range(5):
        try:
            head = {**auth, "Content-Type": "video/mp4"}
            if sent:
                head["Content-Range"] = f"bytes {sent}-{len(video) - 1}/{len(video)}"
            r = urllib.request.urlopen(urllib.request.Request(where, video[sent:], head, method="PUT"), timeout=600)
            break
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if isinstance(e, urllib.error.HTTPError) and e.code < 500:
                sys.exit(f"投稿に失敗（{e.code}）: {e.read().decode()[:800]}")
            time.sleep(10 * (i + 1))
            try:
                r = urllib.request.urlopen(urllib.request.Request(where, b"", {**auth, "Content-Range": f"bytes */{len(video)}"}, method="PUT"), timeout=60)
                break  # もう届いていた
            except urllib.error.HTTPError as h:
                rng = h.headers.get("Range") if h.code == 308 else None
                sent = int(rng.split("-")[1]) + 1 if rng else 0
            except (urllib.error.URLError, TimeoutError, ConnectionError):
                pass
    else:
        sys.exit("投稿に失敗: 5回送っても終わりませんでした")
    v = json.loads(r.read())
    got = v["status"]["privacyStatus"]
    if got != cfg["privacy"]:
        print(f"::warning::公開範囲が {cfg['privacy']} ではなく {got} になりました")
    print(f"https://youtu.be/{v['id']}")


if __name__ == "__main__":
    main()
