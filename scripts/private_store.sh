#!/usr/bin/env bash
# 公開しない取得記録（役員の略歴・個人の大株主・人事異動のお知らせの本文など）を、Actions のキャッシュに暗号化して置く。
# このリポジトリは公開なので、Releases にもコミットにも入れない。キャッシュは読める人がいるため、中身は必ず暗号化する。
#   scripts/private_store.sh open  名前   build/private/名前.enc を build/名前 に戻す（無ければ何もしない）
#   scripts/private_store.sh seal  名前   build/名前 を build/private/名前.enc にする
# 鍵は Secrets の EDINET_API_KEY から作る。鍵が変わると戻せないが、そのときは元のサイトから取り直す。
set -euo pipefail
cmd="$1"; name="$2"
enc="build/private/$name.enc"
: "${EDINET_API_KEY:?EDINET_API_KEY がない（暗号化できないので止める）}"
PRIVATE_STORE_KEY="$(printf 'construction-db private store:%s' "$EDINET_API_KEY" | sha256sum | cut -d' ' -f1)"
export PRIVATE_STORE_KEY
ssl() { openssl enc -aes-256-cbc -pbkdf2 -iter 200000 -pass env:PRIVATE_STORE_KEY "$@"; }
mkdir -p build/private
case "$cmd" in
  open)
    [ -f "$enc" ] || { echo "$name: 前回の記録なし"; exit 0; }
    if ssl -d -in "$enc" -out "build/$name.tmp" && gzip -t "build/$name.tmp"; then
      mv "build/$name.tmp" "build/$name"; echo "$name: 前回の記録を戻した"
    else
      rm -f "build/$name.tmp"; echo "::warning::$name を戻せない（鍵が変わった可能性）。取り直す"
    fi ;;
  seal)
    [ -f "build/$name" ] || { echo "$name: 置くものがない"; exit 0; }
    ssl -salt -in "build/$name" -out "$enc"; echo "$name: 暗号化した" ;;
  *) echo "使い方: private_store.sh open|seal 名前"; exit 2 ;;
esac
