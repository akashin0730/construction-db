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

## これから足すもの

- 業界区分の会社を増やす（ハウスメーカー・サブコン・プラント・工務店の大手、地域の有力ゼネコン）
- 親会社・子会社を有報の「関係会社」から自動で足す（`parent`）
- 役員（有報）を「人」としてつなぐ（`schema.yaml` の person）
- 受注高など、まだDBに無い指標は `available: false` にしてある。データが入ったら外す
