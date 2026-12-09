# construction-db（建設業DB）

日本の建設業の公開データを、国税庁の**法人番号**で連結して毎日蓄積するデータベース。
企業マスタは全法人（約500万社）を持ち、画面では建設関連（建設業許可業者 約47万社が目安）を中心に使う。

## 仕組み
1. GitHub Actions（`.github/workflows/update-master.yml`）が平日の朝に法人番号の差分、毎月3日に全件を取り込む
2. EDINET コードリストで法人番号と証券コードを結び、[company-analysis](https://github.com/akashin0730/company-analysis) の決算を取り込む
3. `scripts/build_db.py` が DuckDB ファイルとテーブルごとの Parquet を作る
4. 大きいファイルは **GitHub Releases**、画面用の小さいファイルだけ `public/data/` にコミット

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
- 法人番号の差分は「全件の時点より後で、まだ取り込んでいない日」を全部取りにいく。実行が止まった日や祝日をはさんでも次の実行で取り戻す
- DB を作るたびに `scripts/verify.py` が健全性を確かめる（法人番号の検査用数字、1社に最新行が1つ、会社数の急減、証券コードの重複、差分の抜けた日、決算の鮮度）。崩れていれば公開を止め、結果は Releases の `verify.json` に残す

## データと出典
| テーブル | 中身 | 出典・利用条件 |
| --- | --- | --- |
| company | 法人番号・商号・所在地・閉鎖など（履歴付き） | [国税庁法人番号公表サイト](https://www.houjin-bangou.nta.go.jp/)（公共データ利用規約、出典記載で再配布可） |
| company_id / segment | EDINETコード・証券コード、建設業タグ | [EDINET](https://disclosure2.edinet-fsa.go.jp/) コードリスト |
| financials | 決算（期×指標、書類ID付き） | EDINET（company-analysis 経由） |
| segment（inferred） | 商号のキーワードによる建設関連の推定 | 建設業許可の名簿が使えるまでのつなぎ。誤りを含む |
| license / event | 建設業許可・ニュース等 | これから |

※ 都道府県の建設業許可業者名簿は、自治体によっては再配布・公開が禁止されている（例: 東京都）。公開できるソースを確認してから取り込む。

## 検索画面
https://akashin0730.github.io/construction-db/

- 検索窓ひとつ。社名（ひらがな・カタカナの読みも可）、法人番号13桁、証券コード、所在地を空白区切りで組み合わせて検索できる（例: `大阪 塗装`、`(株)ノバック`、`1812`）
- `public/` がそのままサイトになる（`.github/workflows/pages.yml`。main への push と毎日のデータ更新のあとに公開し直す）
- データは `public/data/` の Parquet をブラウザが読み、検索はすべて手元で行う（サーバーなし。Parquet の読み込みは同梱の [hyparquet](https://github.com/hyparam/hyparquet)、MIT）
- 会社を開くと関連データを出す。**データを足すとき**は、`corp_no` 列を持つ Parquet を `public/data/` に置き、`public/app.js` の `DETAIL_SOURCES` に1行足す。`license_construction.parquet`（建設業許可）と `event_construction.parquet`（ニュース等）は置けば自動で出る
- `?q=鹿島建設` のように URL で検索結果を共有できる

### 質問の解釈（検索窓に何を入れるか）
| 入れたもの | 出るもの |
| --- | --- |
| `スーゼネ比較`、`ハウスメーカー`、`サブコン`、`プラント` など | 業界グループの決算比較表（`public/data/groups.json` の辞書。別名や会社を足せば増える） |
| `鹿島 大林 比較` | 名前の挙がった会社どうしの比較 |
| `積水ハウスのDX取り組み`、`大和ハウス DX` | その会社の情報＋テーマの調べ先＋AIの深掘り回答 |
| 社名・読み・法人番号・住所 | 会社の一覧（従来どおり） |

### 課金なしの深掘り
- **Claudeで深掘りする**: 質問と DB の該当データを添えて claude.ai を開く（自分の Claude プランの範囲で答える。API 料金なし）
- **レポート**: `public/reports/<id>.md` を置き `reports/index.json` に `{"id","title","date","keywords"}` を足すと、keywords を含む質問でレポートへのリンクが出る。毎日のテーマ収集で増やしていく

### AI回答（`worker/`、任意・API課金あり）
検索画面は質問と DB の該当データを Cloudflare Workers の中継サーバーに送り、Claude（Opus 5.5、Web検索つき）が回答を返す。
API キーは Workers の Secret にだけ置く。合言葉（`ASK_PASSWORD`）を知っている人しか使えない。1回あたり約15〜25円。

準備（初回のみ）:
1. Anthropic Console でAPIキーを作り、クレジットを入れ、月の上限額を決める
2. Cloudflare の無料アカウントを作り、Workers を一度開いて workers.dev のサブドメインを決める。API トークン（テンプレート「Edit Cloudflare Workers」）とアカウントIDを控える
3. このリポジトリの Settings → Secrets and variables → Actions に `ANTHROPIC_API_KEY`、`CLOUDFLARE_API_TOKEN`、`CLOUDFLARE_ACCOUNT_ID`、`ASK_PASSWORD` を登録
4. Actions の「AI回答サーバーの公開」を実行 → `public/ask.json` に URL が入り、画面に「AIの回答」が出る

## 手元で動かす
```
pip install duckdb
python scripts/houjin.py full          # 全国の全件（zip 約260MB）
python scripts/edinet_link.py codes
python scripts/edinet_link.py financials --repo ../company-analysis
python scripts/build_db.py
```

## 今後
- gBizINFO（補助金・調達・届出認定）、e-Stat、特許庁 API（キー申請後）
- 建設業許可・経審、入札（官公需 API）、ニュース見出し（RSS）、テーマ別の毎日収集
- 検索画面の拡張（地図・決算比較などは必要になったら）
