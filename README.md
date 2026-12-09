# construction-db（建設業DB）

日本の建設業の公開データを、国税庁の**法人番号**で連結して毎日蓄積するデータベース。
企業マスタは全法人（約500万社）を持ち、画面では建設関連（建設業許可業者 約47万社が目安）を中心に使う。

## 仕組み
1. GitHub Actions（`.github/workflows/update-master.yml`）が平日の朝に法人番号の差分、毎月3日に全件を取り込む
2. `.github/workflows/update-license.yml` が毎日 1:00 JST に国交省の建設業許可を取り、法人番号に名寄せする（一覧の全件は毎月8日・23日、詳細ページは毎日少しずつ）
3. EDINET コードリストで法人番号と証券コードを結び、[company-analysis](https://github.com/akashin0730/company-analysis) の決算を取り込む
4. `scripts/build_db.py` が DuckDB ファイルとテーブルごとの Parquet を作る
5. 大きいファイルは **GitHub Releases**、画面用の小さいファイルだけ `public/data/` にコミット

## 保存先（GitHub の容量制約に合わせた設計）
| 置き場所 | 上限（GitHub の公式値） | 置くもの |
| --- | --- | --- |
| リポジトリ本体 | 1ファイル100MiB で拒否、全体は1GB以下推奨・5GB以下を強く推奨 | コード、画面用の小さいデータ（`public/data/`、合計 数十MB） |
| GitHub Pages | 公開サイト1GBまで、転送量は月100GB（目安）、デプロイ10分まで | 検索画面と建設関連会社の Parquet |
| GitHub Releases | 1ファイル2GiB未満・1リリース1000ファイルまで、合計容量と転送量の上限なし | 500万社の企業マスタ・履歴、DuckDB ファイル、月次スナップショット（`data-YYYYMM`） |

Releases の Parquet は DuckDB から URL で直接読める:
```sql
SELECT * FROM 'https://github.com/akashin0730/construction-db/releases/download/data-latest/company.parquet' LIMIT 10;
```
将来 Releases で足りなくなったら Cloudflare R2（無料枠10GB・転送無料）か Hugging Face Datasets に移す。

## 劣化させないルール
- 値は上書きしない。変わったら新しい行を足し、古い行に `valid_to` を入れる（履歴型）
- どの行も `source`（取得元）と `fetched_at`（取得日時）を持つ
- 取得のたびに `source_log` に件数とハッシュを残し、`public/data/stats.json` でソースごとの最終取得日を見る
- 月次スナップショットを Releases に残すので、過去のある時点の状態に戻れる

## データと出典
| テーブル | 中身 | 出典・利用条件 |
| --- | --- | --- |
| company | 法人番号・商号・所在地・閉鎖など（履歴付き） | [国税庁法人番号公表サイト](https://www.houjin-bangou.nta.go.jp/)（公共データ利用規約、出典記載で再配布可） |
| company_id / segment | EDINETコード・証券コード、建設業タグ | [EDINET](https://disclosure2.edinet-fsa.go.jp/) コードリスト |
| financials | 決算（期×指標、書類ID付き） | EDINET（company-analysis 経由） |
| license / license_trade | 建設業許可（1行=1許可、業種は29業種×一般/特定、履歴付き） | [建設業者・宅建業者等企業情報検索システム](https://etsuran2.mlit.go.jp/TAKKEN/)（国土交通省）を加工して作成。[公共データ利用規約1.0](https://www.mlit.go.jp/link.html) |
| license_detail | 許可の有効期間・資本金・兼業・ふりがな（詳細ページ、毎日少しずつ） | 同上 |
| license_match | 許可 → 法人番号の名寄せ結果と方法 | 本DBで作成（方法は下記） |
| segment（official / mlit_kyoka） | 名寄せできた許可業者に建設業タグ | 同上 |
| segment（inferred） | 商号のキーワードによる建設関連の推定 | 許可業者に入らない会社のための補助。誤りを含む |
| event | ニュース等 | これから |

## 建設業許可の取り方と名寄せ
- 取得元を選んだ理由: 国交省の検索システムは国交省ウェブサイトの利用規約（PDL1.0）で、出典と加工の記載で再配布できる。都道府県の許可業者名簿は東京都・大阪府などが公開・再配布を禁止しているので使わない
- 一覧は許可行政庁ごと（大臣1回＋知事47回）、業種は29業種×一般/特定で検索（5万件を超える組だけ行政庁ごとに分ける）。間隔2秒
- 詳細ページ（有効期限・資本金など）は1日4,000件まで。未取得 → 一覧で変化があった許可 → 確かめた日が古い許可、の順
- 個人情報: 代表者名は取らない。商号に法人の種類が無い許可は個人事業主とみなし、商号・番地・電話を持たず、都道府県・市区町村・業種だけ持つ（裾野の件数は数えられる）
- 名寄せ（`scripts/kyoka.py` の `MATCH_METHODS`）: 商号を正規化（NFKC、空白除去、(株)→株式会社 など）して法人番号の商号と完全一致する候補から、存続(+32)・郵便番号(+16)・市区町村(+8)・町名(+4)・都道府県(+2)の点数が最も高い1社を選ぶ。同点が複数なら `ambiguous` で決めない。商号だけの一致は全国で1社のときだけ
- 取得そのままの記録（一覧のスナップショット、詳細ページ本文から代表者名を除いたもの）は Releases の `kyoka-raw-YYYYMM` に残し、読み取り方を直したら作り直せるようにする

## 手元で動かす
```
pip install duckdb
python scripts/houjin.py full          # 全国の全件（zip 約260MB）
python scripts/edinet_link.py codes
python scripts/edinet_link.py financials --repo ../company-analysis
python scripts/kyoka.py list && python scripts/kyoka.py detail --limit 100 && python scripts/kyoka.py match
python scripts/build_db.py
```

## 今後
- gBizINFO（補助金・調達・届出認定）、e-Stat、特許庁 API（キー申請後）
- 経審、入札（官公需 API）、商号変更で名寄せできなかった許可の救済（ふりがな・郵便番号・法人番号の変更履歴）、ニュース見出し（RSS）、テーマ別の毎日収集
- 検索画面（検索窓・地図・決算比較）
