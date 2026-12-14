#!/usr/bin/env bash
# 画面用データのコミット（つながりの線 edges.parquet を、ほかの更新と取り合わないように作り直してから）。
#   scripts/commit_data.sh "コミットの見出し" 自分が作ったファイル...
# いくつかの更新（入札結果・処分・株主）が同時に動くので、毎回いちばん新しいブランチに自分のファイルを置き直し、
# edges.py をその場で作り直してからコミットする（先に入ったほかの更新の線を消さない）。
set -euo pipefail
msg="$1"; shift
br="${GITHUB_REF_NAME:-$(git rev-parse --abbrev-ref HEAD)}"
keep=$(mktemp -d)
for f in "$@"; do [ -f "$f" ] && cp "$f" "$keep/"; done
git config user.name "github-actions[bot]"
git config user.email "41898282+github-actions[bot]@users.noreply.github.com"
for i in 1 2 3 4 5; do
  git fetch -q origin "$br"
  git reset -q --hard "origin/$br"
  for f in "$@"; do [ -f "$keep/$(basename "$f")" ] && cp "$keep/$(basename "$f")" "$f"; done
  python scripts/edges.py --master build/company.parquet
  git add "$@" public/data/edges.parquet public/data/edges_stats.json
  if git diff --cached --quiet; then echo "変更なし"; exit 0; fi
  git commit -q -m "$msg $(TZ=Asia/Tokyo date +%Y-%m-%d)"
  git push -q origin "HEAD:$br" && exit 0
  sleep $((10 * i))
done
exit 1
