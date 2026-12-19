UA="Mozilla/5.0 (compatible; construction-db/1.0; +https://github.com/akashin0730/construction-db)"
while read u; do
  [ -z "$u" ] && continue
  r=$(curl -s -L -A "$UA" -m 25 -D /tmp/h -o /tmp/b -w '%{http_code} %{content_type} %{size_download}' "$u")
  items=$(grep -o -E '<item[ >]|<entry[ >]' /tmp/b | wc -l)
  tot=$(grep -i x-wp-total /tmp/h | tr -d '\r' | tr '\n' ' ')
  first=$(grep -o -E '<title>[^<]{0,60}' /tmp/b | sed -n 2p)
  echo "$r items=$items $tot | $u | $first"
done < probe-tmp/urls.txt
