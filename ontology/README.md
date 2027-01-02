# オントロジー（建設業DBの「意味の辞書」）

DBに入っている数字や記事は、そのままでは「ただの文字」です。ここに **何が何で、何と何がつながっているか** を書いておくと、
検索窓と毎日の収集が同じ言葉で話せるようになります。

| ファイル | 書いてあること | 例 |
| --- | --- | --- |
| `companies.yaml` | 業界区分と、そこに入る会社（法人番号で指す）。略称・旧社名・英語名・親会社 | スーゼネ = スーパーゼネコン = 鹿島・大林・大成・清水・竹中。九電工 = クラフティア |
| `themes.yaml` | テーマ（話題）。検索窓での呼び方と、ニュース見出しに当てる規則 | 人手不足・一人親方・2024年問題 → 職人・担い手 |
| `metrics.yaml` | 指標（決算の数字）の呼び方、まとめて聞く言葉、良し悪しの言葉 | 業績 = 売上・営業利益・経常利益・純利益。「良かった」→ 伸びが大きい順 |
| `periods.yaml` | 期間の読み方 | 26年9月末 = 2026年9月期、上期 = 中間期、令和7年度 = 2025年度、今期 |
| `places.yaml` | 都道府県と地方 | 関西 = 大阪・京都・兵庫・奈良・和歌山・滋賀 |
| `trades.yaml` | 建設業許可の29業種と呼び方 | 解体業者 → 解体工事業の許可 |
| `lexicon.yaml` | 質問の目的と、意味の無い言い回し | 比較・ランキング → 比べる。「深掘りしたい」→ 深掘り |
| `schema.yaml` | データのつながり方（会社・役員・決算・許可・ニュース・プレスリリース・テーマ） | ニュース →(言及)→ 会社 →(属する)→ 業界区分 |
| `deep.yaml` | テーマ別の毎日の深掘り: 曜日ごとのテーマ、掘り起こす語、Google News の語、見る統計・DBのデータ | 金曜 = IT・DX と AI。「フィジカルAI 建設」「建設ロボット」で探し、特許・補助金も見る |
| `tests.yaml` | 質問と、正しい読み方の答え合わせ | 「26年9月末のゼネコン決算が良かった件」→ ゼネコン × 2026年9月 × 良い順 |

## 仕組み

```
ontology/*.yaml  ──(python scripts/ontology.py build)──▶  public/data/ontology.json  ──▶ 検索窓（public/ontology.js が質問を部品に分ける）
                                                    ├──▶  public/data/groups.json    ──▶ ニュースの会社紐付け（scripts/news.py）
                                                    └──▶  scripts/news_themes.json   ──▶ ニュースのテーマ分け（scripts/news.py）
```

- 人が直すのは `ontology/*.yaml` だけ。`ontology.json` / `groups.json` / `news_themes.json` は作られるファイルなので直接直さない
- 重いデータベース（グラフDBなど）は使わない。GitHub 上の文字のファイルなので、いつ誰が何を変えたかが履歴に残り、いつでも戻せる
- 会社は必ず **法人番号** で指す。社名が変わっても、合併で略称が変わっても、法人番号でつながり続ける（＝劣化しない）
- テーマの `id` は変えない。毎日の収集データにはこの id で印が付いていて、変えると過去のデータと話が合わなくなる

## 直し方

1. `ontology/*.yaml` を直す（うまく読めなかった質問は先に `tests.yaml` に足す）
2. `python scripts/ontology.py build` で作り直す
3. `python scripts/ontology.py check` で確かめる（法人番号の検査用数字、会社データとの突き合わせ、参照切れ、同じ呼び名が別の会社を指していないか）
4. `python scripts/ontology.py test` で質問の答え合わせ（node が要る）
5. コミット。GitHub Actions の「オントロジーの確認」が同じことを確かめる

## 毎日の収集から使う

新しく集めたデータには、同じオントロジーで印を付ける（テーマ・会社・業種・地域）。

```python
import sys; sys.path.insert(0, "scripts")
from ontology import Ontology
o = Ontology.load()
o.tag("大林組、生成AIで施工計画を自動化")
# {"themes": ["ai", "super_general"], "companies": ["7010401088742"], "trades": [], "prefectures": [], "regions": []}
```

確かめるだけなら `python scripts/ontology.py tag "見出し"`。

## 人と親子会社（relations.json）

有報（EDINET）の役員欄と「関係会社の状況」から、`python scripts/ontology.py relations --master <全法人の企業マスタ>` で `public/data/relations.json` を作る（毎朝の「有報の更新」が実行）。

- **人**: 役員を氏名＋生年月で1人にまとめる。社外取締役の兼任や、親会社と子会社の兼務がつながる。略歴に出てくる会社（前職・出身）も法人番号で結ぶ。検索窓で氏名を入れるとその人のページが出る
- **親子会社**: 関係会社の社名を国税庁の商号の書き方にそろえ、全国で1社（または有報を出した会社と同じ都道府県で1社）のときだけ法人番号に結ぶ。結べない会社（海外子会社・同名が多い会社）は名前だけ残す。企業カードの「グループ」と関係会社の表から、結べた会社へ移れる

## これから足すもの

- 業界区分の会社をさらに増やす（工務店の大手、非上場の有力ゼネコン）
- 法人番号の変更履歴（合併・商号変更）から旧社名を自動で足す
- まだDBに無い指標は `available: false` にしてある。データが入ったら外す

## 技術の辞書と「つながりをたどる」検索

`tech.yaml` は技術（建設ロボット・自動施工・ドローンなど）と、会社一覧に無い相手先（建機メーカー・スタートアップ・大学）の辞書です。
公開のたびに `scripts/trace_export.py` が特許・ニュース・発表・補助金・落札した工事の名前に当て、`edges.parquet` の線と合わせて `public/data/views/trace.json` を作ります。

- 画面は `public/views/trace.js`、質問の読み方とたどり方は `public/views/trace-core.js`。AIは使わず、線と規則だけで答えます。
- 「組む候補」「似た会社」「次に競いそうな会社」は推定です。画面でも推定と書き、理由の線を必ず添えます。
- 「次に競いそうな会社」は、`python scripts/trace_export.py backtest` で過去の入札を使って当たり具合を確かめられます（画面の数字もここから）。
- 言葉を足したら `python scripts/ontology.py build`、`python scripts/trace_export.py`、`node tests/trace.test.mjs`。
