P="python scripts/estat.py"
for t in 0003464348 0003464389 0004005689 0003426315 0003445758; do echo "=== META $t"; $P meta $t || true; done
$P search "従業上の地位，職業（小分類）別就業者数" --code 00200521 --year 2015 || true
$P search "時系列 職業（小分類）" --code 00200521 || true
