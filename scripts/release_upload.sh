#!/usr/bin/env bash
# Releases にファイルを1つずつ置く。GitHub が一時的に 500 や 502 を返しても、少し待って3回まで試す。
#   scripts/release_upload.sh タグ ファイル...
# 無いファイルは飛ばす。1つ失敗してもほかは置いてから、最後に失敗として終わる。
# gh release upload --clobber は古い版を消してから置くので、途中で止まると Releases から消えてしまう。
# そこで「名前.new で置く → 古い版を消す → 名前を戻す」の順にし、いつ止まっても新旧どちらかが必ず残るようにする。
# 名前.new だけが残ったときは scripts/release_download.sh がそれを使う。
set -u
tag="$1"; shift
fail=0
work=$(mktemp -d "${RUNNER_TEMP:-/tmp}/release.XXXXXX") || exit 1

swap() {  # 名前.new を 名前 に入れ替える。途中まで済んでいても、もう一度呼べば続きから進む
  local name="$1" list old new
  list=$(gh release view "$tag" --json assets --jq '.assets[] | select(.state == "uploaded") | [.name, .apiUrl] | @tsv') || return 1
  old=$(awk -F'\t' -v n="$name" '$1 == n {print $2}' <<< "$list")
  new=$(awk -F'\t' -v n="$name.new" '$1 == n {print $2}' <<< "$list")
  if [ -z "$new" ]; then [ -n "$old" ]; return; fi   # もう入れ替わっている
  if [ -n "$old" ]; then gh api -X DELETE "$old" >/dev/null || return 1; fi
  gh api -X PATCH "$new" -f name="$name" >/dev/null
}

for f in "$@"; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  ln -f "$f" "$work/$name.new" 2>/dev/null || cp "$f" "$work/$name.new" || { fail=1; continue; }
  put=0; ok=0
  for i in 1 2 3; do
    if [ "$put" = 0 ] && gh release upload "$tag" --clobber "$work/$name.new"; then put=1; fi
    if [ "$put" = 1 ] && swap "$name"; then ok=1; break; fi
    echo "::warning::$f を Releases に置けませんでした（${i}回目）。待ってやり直します"
    sleep $((i * 20))
  done
  [ "$ok" = 1 ] || { echo "::error::$f を Releases に置けませんでした（3回）"; fail=1; }
done
exit "$fail"
