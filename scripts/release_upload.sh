#!/usr/bin/env bash
# Releases にファイルを1つずつ置く。GitHub が一時的に 502 などを返しても、少し待って3回まで試す。
#   scripts/release_upload.sh タグ ファイル...
# 無いファイルは飛ばす。1つ失敗してもほかは置いてから、最後に失敗として終わる。
# （--clobber は古い版を消してから置くので、途中で止まると最新版が Releases から消えたままになる。だから必ずやり直す）
set -u
tag="$1"; shift
fail=0
for f in "$@"; do
  [ -f "$f" ] || continue
  ok=0
  for i in 1 2 3; do
    if gh release upload "$tag" --clobber "$f"; then ok=1; break; fi
    echo "::warning::$f を Releases に置けませんでした（${i}回目）。待ってやり直します"
    sleep $((i * 20))
  done
  [ "$ok" = 1 ] || { echo "::error::$f を Releases に置けませんでした（3回）"; fail=1; }
done
exit "$fail"
