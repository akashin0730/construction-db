#!/usr/bin/env bash
# Releases から前回までの記録を取ってくる。「無い」と「取れなかった」を分けるためのもの。
#   scripts/release_download.sh [--optional | --new-ok] タグ 置き場 名前（* も可）...
# 取れなかっただけなのに「初回」として集め直すと、ためてきた記録を空に近いもので上書きしてしまう。だから既定では止まる。
#   終了コード 0: そろった（Releases 自体がまだ無い試運転も 0） / 1: 3回試しても取れない / 3: Releases に無い
#   --new-ok    無いのは構わない（これから初めて作るもの）。取れないときは止まる
#   --optional  無くても取れなくても続ける（無ければ一部を省くだけのもの）
# 置き場には全部取れてから移すので、途中までのファイルは混ざらない。
set -u
mode=need
case "$1" in --optional) mode=optional; shift ;; --new-ok) mode=new; shift ;; esac
tag="$1"; dir="$2"; shift 2
mkdir -p "$dir"
tmp=$(mktemp -d "$dir/.dl.XXXXXX") || exit 1

try() {  # 0: 取れた（missing は Releases に無いもの） / 1: 取れない / 2: Releases が無い
  local names n p hit args=()
  missing=()
  if ! names=$(gh release view "$tag" --json assets --jq '.assets[] | select(.state == "uploaded") | .name' 2>&1); then
    echo "$names" >&2
    grep -q "release not found" <<< "$names" && return 2
    return 1
  fi
  for p in "$@"; do
    hit=0
    while IFS= read -r n; do
      # 名前.new は入れ替えの途中で止まったもの。元の名前が無いときだけ使う
      if [[ "$n" == *.new ]] && grep -qxF -- "${n%.new}" <<< "$names"; then continue; fi
      # shellcheck disable=SC2053
      if [[ "${n%.new}" == $p ]]; then args+=(--pattern "$n"); hit=1; fi
    done <<< "$names"
    [ "$hit" = 1 ] || missing+=("$p")
  done
  [ ${#args[@]} = 0 ] && return 0
  gh release download "$tag" --dir "$tmp" --clobber "${args[@]}" || return 1
}

rc=1
for i in 1 2 3; do
  try "$@"; rc=$?
  [ "$rc" != 1 ] && break
  echo "::warning::Releases から $* を取れませんでした（${i}回目）。待ってやり直します"
  sleep $((i * 20))
done
if [ "$rc" = 2 ]; then echo "Releases（$tag）がまだ無いので、初回として始めます"; exit 0; fi
if [ "$rc" = 1 ]; then
  [ "$mode" = optional ] && { echo "::warning::$* なしで続けます"; exit 0; }
  echo "::error::$* を取れませんでした。ためた記録を上書きしないよう、ここで止めます"; exit 1
fi
for f in "$tmp"/*; do
  [ -f "$f" ] || continue
  name=$(basename "$f")
  mv -f "$f" "$dir/${name%.new}" || exit 1
done
rmdir "$tmp"
if [ ${#missing[@]} -gt 0 ]; then
  echo "Releases に無いもの: ${missing[*]}"
  [ "$mode" = need ] && { echo "::error::ためてきたはずの記録が Releases にありません: ${missing[*]}"; exit 3; }
fi
exit 0
