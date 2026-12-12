set -x
P="python scripts/estat.py"
$P search "職業（小分類）" --code 00200521 --year 2020 || true
$P search "職業（小分類） 都道府県" --code 00200521 --year 2020 || true
$P search "雇人のない業主 職業" --code 00200521 --year 2020 || true
$P search "建設業 事業所数 従業者数 都道府県" --code 00200553 || true
$P search "職種 建設" --code 00450091 || true
