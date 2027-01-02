# construction-db（建設業DB）

日本の建設業の公開データを、国税庁の**法人番号**で連結して毎日蓄積するデータベース。
企業マスタは全法人（約500万社）を持ち、画面では建設関連（建設業許可業者 約47万社が目安）を中心に使う。

## 仕組み
1. GitHub Actions（`.github/workflows/update-master.yml`）が平日の朝に法人番号の差分、毎月3日に全件を取り込む
2. `.github/workflows/update-license.yml` が毎日 1:00 JST に国交省の建設業許可を取り、法人番号に名寄せする（一覧の全件は毎月8日・23日、詳細ページは毎日少しずつ）
3. `.github/workflows/update-press.yml` が毎日 6:30 JST に各社サイトのニュースリリース、6:30 と 18:30 に PR TIMES の新着を取り、法人番号に紐付ける（見出し・日付・URL だけ）
4. EDINET コードリストで法人番号と証券コードを結び、[company-analysis](https://github.com/akashin0730/company-analysis) の決算を取り込む
5. `.github/workflows/update-yuho.yml` が毎日 8:20 JST に EDINET の有価証券報告書から役員・関係会社・沿革・セグメントを取り出す
6. `scripts/build_db.py` が DuckDB ファイルとテーブルごとの Parquet を作る
7. 大きいファイルは **GitHub Releases**、画面用の小さいファイルだけ `public/data/` にコミット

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
- 収集の見張り（`scripts/health.py`、`.github/workflows/health.yml`）: 毎朝7:30・夕方19:30と、収集のワークフローが終わるたびに、収集元ごとに「実行の失敗・ふだんの間隔を過ぎても成功していない」「件数の急減（前の7日の最大の8割未満）」「いちばん新しいデータの古さ（媒体・整備局ごとも）」「新着の勢い」「取得先ごとのエラー（Releases の `*_source_log.jsonl`）」を見る。異常は GitHub Issue（ラベル「収集の異常」）を1件開いて知らせ、直ったら自動で閉じる。結果は `public/data/health.json`（毎朝の通知も読む）と `health_history.json`（日ごとの件数）に残し、検索画面で「収集の状況」と聞くと一覧が出る。収集元を足したら `scripts/health_sources.json` に1件足す（cron のあるワークフローは自動で見る）。答え合わせは `python tests/test_health.py`
- DB を作るたびに `scripts/verify.py` が健全性を確かめる（法人番号の検査用数字、1社に最新行が1つ、会社数の急減、証券コードの重複、差分の抜けた日、決算の鮮度）。崩れていれば公開を止め、結果は Releases の `verify.json` に残す

## データと出典
| テーブル | 中身 | 出典・利用条件 |
| --- | --- | --- |
| company | 法人番号・商号・所在地・閉鎖など（履歴付き） | [国税庁法人番号公表サイト](https://www.houjin-bangou.nta.go.jp/)（公共データ利用規約、出典記載で再配布可） |
| company_id / segment | EDINETコード・証券コード、建設業タグ | [EDINET](https://disclosure2.edinet-fsa.go.jp/) コードリスト |
| financials | 決算（期×指標、書類ID付き） | EDINET（company-analysis 経由）＋決算短信（東証 上場会社情報サービス。第1・第3四半期など EDINET に無い期だけ） |
| forecast（画面のみ） | 通期の業績予想と修正の履歴 | 決算短信・業績予想の修正のお知らせ（同上） |
| license / license_trade | 建設業許可（1行=1許可、業種は29業種×一般/特定、履歴付き） | [建設業者・宅建業者等企業情報検索システム](https://etsuran2.mlit.go.jp/TAKKEN/)（国土交通省）を加工して作成。[公共データ利用規約1.0](https://www.mlit.go.jp/link.html) |
| license_detail | 許可の有効期間・資本金・兼業・ふりがな（詳細ページ、毎日少しずつ） | 同上 |
| license_match | 許可 → 法人番号の名寄せ結果と方法 | 本DBで作成（方法は下記） |
| segment（official / mlit_kyoka） | 名寄せできた許可業者に建設業タグ | 同上 |
| segment（inferred） | 商号のキーワードによる建設関連の推定 | 許可業者に入らない会社のための補助。誤りを含む |
| yuho_doc / yuho_officer / yuho_officer_change | 有報の役員の状況（役職・氏名・社外だけ。生年月・略歴などは公開しない）と、前の期との差（新任・退任・役職変更） | [EDINET](https://disclosure2.edinet-fsa.go.jp/)（金融庁）の有価証券報告書 XBRL |
| yuho_exec | 取締役を兼ねない執行役員（役位・氏名・担当。新しい2期分）。有報「役員の状況」の注記の一覧から（注記に氏名を載せない会社は無い） | 同上 |
| yuho_affiliate / yuho_affiliate_change | 関係会社の状況（区分・名称・住所・資本金・事業・議決権割合・関係内容）と、前の期との差（加わった・外れた） | 同上 |
| orders / orders_part | 受注高・繰越高（手持ち工事）・同じ範囲の完成高と内訳。連結（グループ全体）と単体（提出会社だけ）を必ず分けて持つ。通期と中間期 | [EDINET](https://disclosure2.edinet-fsa.go.jp/)（金融庁）の有価証券報告書・半期報告書 |
| yuho_history / yuho_segment | 沿革（年月・出来事）、セグメント（名称・売上・利益・資産・従業員数） | 同上 |
| event（event_type=press） | プレスリリースの日付・見出し・URL（本文は持たない） | 各社サイトのニュースリリース一覧（`scripts/press_sources.json`）、[PR TIMES](https://prtimes.jp/)（見出しとリンクのみ。規約上、閲覧・引用の範囲で使う） |
| stat_value | 政府統計（職人の人数・一人親方・年齢・女性、職種別賃金、建設業の事業所数）。long 形式（dataset・表ID・地域・次元・値） | [e-Stat](https://www.e-stat.go.jp/) API: 総務省「国勢調査」（2020年抽出詳細集計、1985〜2020年の時系列）、「経済センサス‐活動調査」（2021年）、厚生労働省「賃金構造基本統計調査」（2020年〜）。政府標準利用規約に沿い出典を明記して加工 |
| gbiz_<種類> | 国とのかかわり: 補助金・表彰・届出認定・国との契約・職場情報・基本情報（従業員数・事業概要）・事業所（社会保険の被保険者数）・特許/意匠/商標。全法人。行ごとに first_seen / last_seen の履歴 | 「Gビズインフォ」（経済産業省）の一括ダウンロード。政府標準利用規約（第2.0版）に沿い出典を明記して加工（Releases の `gbiz_*.parquet`。DuckDB には入れず、Parquet を直接読む） |
| keishin | 経審（経営事項審査）の点数。名簿×会社×工事の種類で1行（経審の点数・発注者が足す点・合計・等級・順位）、first_seen / last_seen の履歴 | 国土交通省の各地方整備局・北海道開発局・官庁営繕部の有資格業者名簿（[公共データ利用規約1.0](https://www.mlit.go.jp/link.html)）と[福岡県の名簿](https://www.pref.fukuoka.lg.jp/contents/kensetunyuusatumeibo.html)（商用も含め二次利用可と明記）を加工して作成（Releases の `keishin.parquet`） |

## 建設業許可の取り方と名寄せ
- 取得元を選んだ理由: 国交省の検索システムは国交省ウェブサイトの利用規約（PDL1.0）で、出典と加工の記載で再配布できる。都道府県の許可業者名簿は東京都・大阪府などが公開・再配布を禁止しているので使わない
- 一覧は許可行政庁ごと（大臣1回＋知事47回）、業種は29業種×一般/特定で検索（5万件を超える組だけ行政庁ごとに分ける）。間隔2秒
- 詳細ページ（有効期限・資本金など）は1日4,000件まで。未取得 → 一覧で変化があった許可 → 確かめた日が古い許可、の順
- 個人情報: 代表者名は取らない。商号に法人の種類が無い許可は個人事業主とみなし、商号・番地・電話を持たず、都道府県・市区町村・業種だけ持つ（裾野の件数は数えられる）
- 名寄せ（`scripts/kyoka.py` の `MATCH_METHODS`）: 商号を正規化（NFKC、空白除去、(株)→株式会社 など）して法人番号の商号と完全一致する候補から、存続(+32)・郵便番号(+16)・市区町村(+8)・町名(+4)・都道府県(+2)の点数が最も高い1社を選ぶ。同点が複数なら `ambiguous` で決めない。商号だけの一致は全国で1社のときだけ
- 取得そのままの記録（一覧のスナップショット、詳細ページ本文から代表者名を除いたもの）は Releases の `kyoka-raw-YYYYMM` に残し、読み取り方を直したら作り直せるようにする

## ニュースの取り方（scripts/news.py）

- 取るのは **見出し・日付・URL・媒体名だけ**。本文は保存しない（各媒体の規約は「リンクは原則自由、本文の転載は不可」）。
- 取得元は `scripts/news_sources.json`：日刊建設工業新聞・建設通信新聞（WordPress 公開API）、日経クロステック・国交省・厚労省・東京商工リサーチ（RSS、建設関係の語でしぼる）、ENR・Construction Dive・Global Construction Review・Construction News（海外）。
- 過去分: 日刊建設工業新聞は2013年〜、Global Construction Review は2014年〜、建設通信新聞は公開APIにある直近約3か月。手動実行で `backfill=true` にすると最後までたどり直す。
- Google News は規約で自動取得と再表示が禁止されているため、この公開リポジトリでは使わない。企業自身のプレスリリースは別の仕組み（press）で取る。
- 見出しから関連企業を法人番号に紐付ける（groups.json の略称と、建設関連会社の商号。同名が複数ある会社・「東京建設」のような一般語と紛れる商号は使わない）。テーマは `scripts/news_themes.json`（スーパーゼネコン、ハウスメーカー、サブコン、プラント、工務店、職人・担い手、IT・DX、AI・ロボット、海外、倒産など16種）。
- 1日3回（7時・13時・19時）`ニュースの更新` が動き、Releases の data-latest に `news_raw.jsonl.gz`（全記事の元）・`news_articles.parquet`・`news_company.parquet` を、画面用に `public/data/news.parquet`・`news_construction.parquet`・`news_stats.json` を置く。

## 個人の情報の扱い

- **公開するのは役職と氏名だけ**（有報の取締役・監査役・執行役員）。生年月・略歴・任期・所有株式数、個人の大株主、部長などの人事異動は、画面にも公開ファイル（`public/data/`・Releases）にも出さない
- 経歴は、会社の有報（EDINET の書類）と公式サイトへのリンクで見てもらう（`relations.json` の `sources`）。人事異動は、各社のお知らせの見出しとリンクだけ
- 同じ氏名の別の人は `person_id`（氏名＋番号）で分ける。番号を付けるときに生年月を使うが、生年月は出さない
- 取得したままの記録（有報の文章・大株主の表・人事のお知らせの本文）は、Actions のキャッシュに暗号化して置く（`scripts/private_store.sh`。鍵は Secrets の `EDINET_API_KEY` から作る）。キャッシュが消えたら元のサイトから取り直し、件数がそろうまで公開ファイルは前回のまま残す（`common.guard_docs`）
- `scripts/people.py fetch` は各社の人事のお知らせの本文を記録として読む。robots.txt を守り、同じサイトへは4秒以上あける。403 を返すサイトは迂回しない

## 受注高の取り方（scripts/orders.py、update-orders.yml が毎日 10:40 JST）
- 対象は有報と同じ会社。有報の書類番号は `yuho_state.json` を使い、半期報告書（書類種別 160、2024年4月以降）は `scan` で自分で探す
- `fetch` で「受注」を含む章だけを Releases の `orders_raw.jsonl.gz` に貯め、`parse` で表と文章から数字を読む。読み方を直したら parse だけやり直せばよい
- 受注高に共通のタグは無く、表の形が会社ごとに違う。「前期繰越＋受注＝完成＋次期繰越」が合うか、書類の2か所で同じ数字なら `check` に印が付く。ほかの期の中央値から30倍以上離れた値は載せない
- 連結を載せる会社と単体だけの会社がある。比べる画面では範囲をそろえ、そろわない会社には「連結」「単体」と付ける
- 確認: `python scripts/orders.py check 鹿島`（書類ごとの読み取り候補）、`parse -v`（読めなかった書類）。件数は `public/data/orders_stats.json`

## 有報（役員・組織の変遷）の取り方（scripts/yuho.py）
- 対象: EDINET コードリストで業種が「建設業」の提出者と、`public/data/groups.json` の会社（ハウスメーカーなど業種が建設業以外の会社も）。有報を出していれば非上場も含む
- `scan`: EDINET API の書類一覧を1日ずつ見て対象の有報（書類種別 120）を `yuho_state.json` に覚える。新しい日を先に、残り時間で過去へさかのぼる。API で見られるのは約10年前まで（2016年6月は 404、2019年は可）
- `fetch`: 有報の XBRL（zip）から、役員の状況・関係会社の状況・沿革・事業の内容・従業員の状況の文章と、役員の個別要素（氏名・役職・生年月日・略歴・任期・株数）、セグメントの数値と会社独自の日本語ラベルだけを取り、`yuho_raw.jsonl.gz` に貯める（公開しない。上の「個人の情報の扱い」）
- `parse`: `yuho_raw.jsonl.gz` から表を作る。読み方を直したときは parse だけやり直せばよい（EDINET に取りに行かない）
- 役員: 株主総会の前に出た有報は「総会で選ぶ予定の役員（議案）」も載るので、そちら（総会後の顔ぶれ）を使う。変遷は同じ会社の1つ前の期の有報と氏名（空白・括弧を除く）で比べる
- 執行役員: 役員の表は取締役・監査役だけなので、注記の「取締役を兼務しない執行役員」の一覧（表・「氏名（役位：担当）」・「役位 氏名 担当」の並び）も読む → `public/data/exec_construction.parquet`
- 確認: `python scripts/yuho.py check 鹿島` で取得済みの書類の読み取り結果を見る。件数と読めなかった書類の数は `public/data/yuho_stats.json`

## プレスリリースの取り方
- 取り先は `scripts/press_sources.json`（1社1行。法人番号・一覧ページの URL・JavaScript で一覧を出すサイトかどうか）。会社を足すときはここに1行足す
- 一覧ページの「日付つきのリンク」を汎用の読み方で拾うので、サイトごとの作り込みはしない。読めないサイトは `python scripts/press.py debug --render <URL>` で中身を見て、URL や `md_dates` などの設定で合わせる
- robots.txt を守り、同じサイトへは3秒以上（Crawl-delay の指定があればそれ以上）あけて読む。サーバー側で拒否しているサイト（鹿島・積水ハウス・ミサワ・関電工・きんでん）は取らない（`enabled: false` と理由）
- 過去分: 各社サイトの年別ページ（サイトによって2000年前後〜）を、手動実行の `backfill=true` でまだ読んでいない年すべて読む。毎日は今年と去年の年別ページだけ
- PR TIMES: Google ニュース用サイトマップ（直近の全リリース）と RSS から、社名が法人番号の建設関連の会社に一意に一致したものだけ残す。社名は RSS と会社ページの見出しから引き、`press_state.json` に覚える
- TDnet（適時開示）は robots.txt で全面的にクロールを断っているので取らない（公式の TDnet API は有料）
- 蓄積は Releases の `press_items.parquet`（1行=1リリース×1社。消さずに `first_seen` / `last_seen` を更新）、DB には `event_press.parquet` として入る。画面用は `public/data/event_construction.parquet`

## 政府統計の取り方（scripts/estat.py）
- e-Stat API（アプリケーションIDは Actions のシークレット `ESTAT_APP_ID`）。`.github/workflows/update-estat.yml` が毎月6日 3:00 JST に取り直す（統計は年1回程度の更新）
- 職種（大工・とび職・左官・配管工…）と各統計のコードの対応は `ontology/occupations.yaml`。検索窓の「大工の人数 都道府県別」「とび職の年収」「大阪の左官の高齢化」「一人親方」「建設業の事業所数」もこの辞書で読む
- 「一人親方」は国勢調査の「雇人のない業主」で近似（定義は一致しない）。賃金は雇われて働く一般労働者（企業規模10人以上）の値で一人親方を含まない
- 時系列（1985〜2020年）は職業分類が2000年・2010年に変わるので名前で合わせている（`ts` の正規表現）。合わせた名前は実行ログに出る
- 新しい調査（2025年国勢調査など）が出たら `scripts/estat.py` の表IDを足す。表は `python scripts/estat.py search "<語>" --code <統計コード>` と `meta <表ID>` で探す
- 蓄積は Releases の `estat_values.parquet`（DB の `stat_value`）、画面用は `public/data/workforce.json`

## Gビズインフォの取り方（scripts/gbiz.py）
- 経済産業省 Gビズインフォの「データダウンロード」（全法人分の CSV の ZIP。情報の種類ごとに毎日作り直される）を、1種類につき1日1回だけ取る。API を会社ごとに呼ばない。トークンは Actions のシークレット `GBIZINFO_TOKEN`
- `.github/workflows/update-gbiz.yml`（毎日 5:40 JST）: 補助金・表彰・届出認定・国との契約・職場情報は毎日、基本情報は日曜、事業所と特許は毎月2日（元データの更新が半年・年1回のため）。Releases に履歴が無い種類は初回に全部取る
- 履歴: 行の中身（社名・住所を除く）のハッシュを鍵に first_seen / last_seen を持ち、元から消えた行も消さない（Releases の `gbiz_<種類>.parquet`）
- 画面用は建設関連の会社の分だけ: `public/data/gbiz_{subsidy,commendation,certification,procurement,patent,profile}_construction.parquet` と `gbiz_stats.json`。特許は種類ごとに新しい40件まで（件数は profile に全部）
- 線（edges.parquet）: 会社 → 国の機関の `commended_by`（表彰）・`subsidized_by`（補助金。合計1千万円以上か3件以上）・`procured_by`（契約。合計1億円以上か3件以上）
- 注意: 補助金の金額は出典ごとに単位・意味が違うことがある（jGrants の一部は千円単位らしい値）。建設関連の会社には電気通信工事の許可を持つ IT・電機の大手も入るので、国との契約には IT システムの契約も多い

## 決算短信の取り方（scripts/tanshin.py）
- 2024年4月に四半期報告書がなくなり、第1・第3四半期の数字は決算短信にしか出ない。TDnet・eir-parts は robots.txt で全面禁止なので使わず、
  東証の「上場会社情報サービス」（www2.jpx.co.jp/tseHpFront。robots.txt なし、「情報の利用を制限しておりません」と明記）から取る。
- 会社ごとの「決算情報」の一覧（約10年分）から、決算短信と業績予想の修正の XBRL（zip）を読み、1枚目のサマリーの数字だけ持つ（文章・PDFは持たない）。
- 対象は画面の会社一覧で証券コードのある会社。建設業と業界グループの会社は約10年分、ほかは2023年4月以降。1回ごとに1.5秒待つ。
- 毎日 18:40 JST（update-tanshin.yml）。次の短信が出るころ（前の短信から75日）の会社は毎日、ほかは14日ごとに一覧を見直す。
- EDINET の数字がある期・指標は EDINET を優先（重なる320件で差なしを確認）。純資産（equity）は短信の NetAssets を使う。
- 読んだ数字は Releases の tanshin_facts.parquet に要素名・コンテキストのまま残す（読み直しは `tanshin.py parse` だけで可）。

## 経審の点数の取り方（scripts/keishin.py）
- 経審の結果を公表している CIIC のサイトは、二次配布を控えるよう求めていると紹介されているので使わない。代わりに、発注者が公表している有資格業者名簿に載る経審の点数を使う（取得元は `scripts/keishin_sources.json`。東北は名簿が見つからず、中国は自動取得を拒むので入れていない）。
- 国の名簿の「経営事項評価点数」は国の工事の区分ごとの点数、福岡県の「客観点数」は建設業許可の業種ごとの点数。どちらも経審の通知書の P 点と一致しないことがあり、申請した時点のもの。福岡県の工事の種類には「（福岡県）」を付けて混ぜない。
- 北海道開発局は点数の出し方がほかの局と違う（同じ会社・工事でも約3割で数字が変わる）ので、会社ごとの代表の点数にはほかの局に無いときだけ使う。ほかの局どうしはほぼ一致する。
- 名寄せ: 名簿に法人番号があればそれを使う。無い名簿は、許可番号か、商号と所在地で決める。1社に決まらないものは入れず、件数だけ `keishin_stats.json` に残す。代表者名・住所は保存しない。
- 「経審の点数＋技術の点数＝総合点数」が合わない行は捨て、2%を超えたらその名簿は前回の値のままにする。
- 毎週土曜 3:10 JST（update-keishin.yml）。名簿が更新されていなければ取り直さない。読み取り方を直したら、手動実行で refetch を true にする（手元に名簿があれば `parse --force`）。

## フィジカルAI（ロボット・自動施工・遠隔施工・ドローン・3Dプリンター）
- テーマ `physical_ai`（`ontology/themes.yaml`）。範囲は国交省「建設分野におけるフィジカルAI戦略（中間とりまとめ）」に合わせ、現場で機械やロボットが動くもの。文章や図面だけのAIはテーマ `ai` だけに入る（`ai` は両方を含む）
- `ontology/physical_ai.yaml`: 作業の分野（国交省の重点8分野＋建築の仕上げ・3Dプリンター・測量・住宅）、段階（出資・実証・使用・研究・制度）、追いかける国内外の会社、国の活用事例23件。会社や言葉はここに足し、`python scripts/ontology.py build` を動かす
- `scripts/physical_ai.py members`（`update-physical-ai.yml`、毎週月曜 4:20 JST）: 国交省のコンソーシアムの会員名簿（PDF、公共データ利用規約1.0）を法人番号に結び、`public/data/physical_ai_members.json` に置く。名簿から消えた会員も `last_seen` を残して消さない。同名が複数で1社に決まらない会員には法人番号を付けない
- 論文: `scripts/papers.py`（`update-papers.yml`、毎週水曜 4:40 JST）が Crossref の公開APIから、建設の自動化の専門誌・国際会議（Automation in Construction、Construction Robotics、ISARC）と題名の検索で集める。題名・誌名・日付・DOI・引用数だけで、著者名と要旨は持たない
- 専門媒体は `scripts/news_sources.json`。使わないと決めた媒体と理由は同じファイルの `_skipped`
- 毎週木曜に深掘りし、画面では「フィジカルAIの深掘り」で一枚にまとめて見せる（`scripts/theme_deep.py` の `ex_physical_ai`）。件数は見出しの言葉から機械的に分けたもので、技術の導入件数ではない

## オントロジー（意味の辞書）
- `ontology/*.yaml` に、業界区分と会社（法人番号）・略称と旧社名・テーマ・指標・期間・地域・建設業許可の業種・質問の言い回し・データのつながり方を書いている。詳しくは [ontology/README.md](ontology/README.md)
- `python scripts/ontology.py build` で検索窓用の `public/data/ontology.json` と、従来の `public/data/groups.json`・`scripts/news_themes.json` を作る（この2つは直接直さない）
- 検索窓は `public/ontology.js` で質問を部品（業界・会社・テーマ・指標・期間・良し悪し・地域・業種）に分け、比較表・業種×地域の絞り込み・関連ニュースを出す。読み方は画面に「こう読みました」と出る
- 収集スクリプトは `scripts/ontology.py` の `Ontology.tag()` で同じ辞書の印（テーマ・会社・業種・地域）を付けられる

## 毎朝の変化（通知。scripts/digest.py）

- 毎朝 7:50 JST に `.github/workflows/daily-digest.yml` が、前回から**このDBに新しく入ったもの**（決算・国の工事の落札・行政処分・人事・トップ交代・各社の発表・ニュース・物件・海外・許可を持っていた会社の廃業）と、伸びている話題（`brief.py` と同じ計算）をまとめた Issue を1件作る（ラベル「毎朝の変化」、前日分は閉じる）。本文に `@akashin0730` を入れるので、GitHub アプリの通知とメールで届く。収集の見張り（`public/data/health.json`）に異常があれば冒頭に1行、ウォッチリスト（`scripts/watch.py`）があれば「ウォッチ中」を先頭に載せる
- 「新しい」は記事の日付ではなく、DBに初めて入った時刻で決める（入札結果・処分は数週間遅れて公表されるため）。各行に鍵（URL・工事ID など）を付け、初めて見た時刻を `digest_state.json.gz` に持つ。データ更新のたびに記録だけ更新し（Issue は作らない）、直近14日の分を `changes.json` に書く。どちらも Releases の data-latest に置き、検索画面の公開時に `changes.json` を `public/data/` へ取ってくる
- 画面: 「今日の建設業」に「前回見てから増えたもの」（種類ごとの件数と一覧）を出し、一覧の見出しに NEW 印を付ける。前回見た時刻はブラウザの localStorage（`cdb_last_seen`）
- 手動: Actions の「毎朝の変化」を Run workflow（`since` に時刻を入れるとそこからの分）。手元では `python scripts/digest.py issue` で `build/digest.md` を見られる

## 検索画面
https://akashin0730.github.io/construction-db/

- トップは検索窓と収録件数（`data/counts.json`）だけ。業界のまとめは `今日の建設業`、関係図の入口は `つながりから探る` と検索すると開く（トップの一番下にもリンク。中身は `scripts/brief.py` が作る `data/brief.json`）
- 検索窓ひとつ。社名（ひらがな・カタカナの読みも可）、法人番号13桁、証券コード、所在地を空白区切りで組み合わせて検索できる（例: `大阪 塗装`、`(株)ノバック`、`1812`）
- `public/` がそのままサイトになる（`.github/workflows/pages.yml`。main への push と毎日のデータ更新のあとに公開し直す）
- データは `public/data/` の Parquet をブラウザが読み、検索はすべて手元で行う（サーバーなし。Parquet の読み込みは同梱の [hyparquet](https://github.com/hyparam/hyparquet)、MIT）
- 読み込みを軽くする仕組み: 公開時に `scripts/pack_site.py` が、会社の一覧を軽い形（`public/data/pack/`。社名などを先に、番地・ふりがなを後から読む）に直し、大きい表（許可・特許など）を法人番号の下2桁で100個に分け、データごとの中身のハッシュを `index.html` に書く。`public/store.js` はこのハッシュで版を見分け、一度読んだファイルを端末（Cache Storage）に残して、中身が変わるまで取り直さない。作れなかったとき・古いブラウザでは元の Parquet を読む。`companies_construction.parquet` の列を画面で使い始めるときは、`pack_site.py` と `store.js` の `Company` にも足す
- 会社を開くと関連データを出す。**データを足すとき**は、`corp_no` 列を持つ Parquet を `public/data/` に置き、`public/app.js` の `DETAIL_SOURCES` に1行足す。`license_construction.parquet`（建設業許可）と `event_construction.parquet`（ニュース等）は置けば自動で出る
- `?q=鹿島建設` のように URL で検索結果を共有できる

### ウォッチリスト（`?watch`、`public/watch.js`・`scripts/watch.py`）
- 気になる**会社・キーワード・地域**を登録すると、その新着（決算・落札・人事・処分・発表・ニュース・物件・廃業）だけを日付順に並べる。前回この画面を開いてから増えたものに「新」の印、画面上の「ウォッチ」に件数
- 登録は会社カード・関係図の「ウォッチする」か、ウォッチ画面の入力欄から。中身はブラウザ（localStorage の `cdb_watch`・既読は `cdb_watch_seen`）に保存。書き出し/読み込み、別の端末で開くリンク（`?watch&watchlist=...`）がある
- **毎朝の通知に載せる**: 画面の「毎朝の通知にも載せる」で内容をコピーし、`public/watchlist.json` に貼って保存する。通知は `scripts/watch.py` の `watch_events(since)` で同じ規則の新着を作る（`python scripts/watch.py --since 2026-12-15` で Markdown）。新しいブラウザで初めて開いたときもこのファイルが初期値になる
- 新着の規則を変えるときは `public/watch.js` と `scripts/watch.py` の両方を直す

### 4つの結果画面（`public/views/`）
質問に合う画面があれば、表や一覧の代わりにそれを出す。下のボタンで同じ話題をほかの画面に切り替えられ、「詳しく」（URL の `&detail`）で今までの表・一覧・関係図になる。
| 画面 | 質問の例 | 中身 |
| --- | --- | --- |
| 会社（`story.js`） | `鹿島建設` | 決算・事業・会社予想・社長・処分・新しい動きを、縦にめくって読む。文は数字から規則で作る |
| 比べる（`race.js`） | `スーゼネの利益率`、`鹿島と大林組` | 年度を動かすと入れ替わる順位と、二社の対戦 |
| 地図（`map.js`） | `渋谷区の再開発`、`大阪の電気工事` | 建つ予定の建物（高さ）か、許可業者の数が柱で立つ |
| 動き（`news.js`） | `人手不足の動向`、`大成建設のニュース` | 直近26週の日本語の見出しを、1週間1枚の紙面で |

- 振り分けは `public/views/read.js`。質問の部品（`public/ontology.js`）を全部使い切れるときだけ画面で答え、役員・補助金・決算期の指定などは今までの表に任せる。直したら `python scripts/views_export.py && node tests/views.test.mjs`
- データは公開時に `scripts/views_export.py` が `public/data/views/` に作る（コミットしない。無ければ今までの表で答える）。手元で見るときも先に1回動かす
- 市区町村の形・鉄道・駅は `public/data/geo/`（変わらないのでコミット済み。作り直しは `scripts/views_geo.py`）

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
- **主要企業の深掘り**: `ontology/company_deep.yaml` の計画で、業界区分の会社と区分の無い建設会社（有報提出・Gビズインフォの業種が建設業）の約230社を、月〜土に1日6〜8社（週約44社）深掘りする（`python scripts/company_deep.py plan`、update-themes.yml）。決算・予想・関係会社・人事に変化があった会社が先（前回から7日以上）、次にまだ見ていない会社（売上の大きい順）、次に前回が古い会社（21日以上）。レポートは「よく聞かれること（DBの答え）」・注目点・業績/予想の修正/3か月ごと・財務とCF・セグメント・同業比較・M&A・株主・人事・発表・ニュースとテーマ・知財と補助金・物件と入札（発注者・競合）・処分歴・役員の経歴・働く人・許可。日付つきの版を `public/reports/companies/<法人番号>/YYYY-MM-DD.md` に残し、最新版 `company-<法人番号>.md` には前回から変わったことを書く。一覧と予定は `company-deep.md`（検索窓で「深掘り 一覧」）。全社を作り直すときは `company_deep.py all`、計画外の会社は `company_deep.py add 住友林業`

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
python scripts/kyoka.py list && python scripts/kyoka.py detail --limit 100 && python scripts/kyoka.py match
python scripts/build_db.py
```

## 今後
- 特許庁 API（キー申請後。いまは Gビズインフォ経由の特許・意匠・商標の登録だけ）
- 経審の点数を載せる県の名簿（利用条件を確かめてから）、入札（官公需 API）、商号変更で名寄せできなかった許可の救済（ふりがな・郵便番号・法人番号の変更履歴）、ニュース見出し（RSS）、テーマ別の毎日収集
- 検索画面の拡張（地図・決算比較などは必要になったら）
