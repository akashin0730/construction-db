// 質問の振り分け（public/views/read.js）の答え合わせ。会社・比べる・地図・動きのどの画面か、今までの表と一覧（-）か
//   python scripts/views_export.py && node tests/views.test.mjs
import { readFileSync } from 'node:fs'
import { prepare, parse, addPeople } from '../public/ontology.js'
import { read, siblings } from '../public/views/read.js'

const json = (f) => JSON.parse(readFileSync(new URL('../public/data/' + f, import.meta.url), 'utf8'))
const O = prepare(json('ontology.json')), core = json('views/core.json')
addPeople(O, json('relations.json').people)
const themes = Object.fromEntries(O.data.themes.map((t) => [t.id, t.name]))

const show = (s) => !s ? '-' : s.v === 'story' ? 'story ' + core.co[s.co]
  : s.v === 'race' ? `race ${s.ids ? s.ids.map((c) => core.co[c]).join('+') : s.groups.join('+')}${s.co ? ' @' + core.co[s.co] : ''}${s.metric ? ' ' + s.metric : ''}`
  : s.v === 'map' ? `map ${s.city || s.pref} ${s.kind[0] === 't' ? core.t[+s.kind.slice(1)] : s.kind}${s.use != null ? ' ' + s.use : ''}`
  : s.v === 'trace' ? 'trace'
  : `news ${s.theme || s.word || core.co[s.co]}`

const CASES = [
  ['鹿島建設', 'story 鹿島建設'], ['積水ハウス 決算', 'story 積水ハウス'],
  ['スーパーゼネコン 比較', 'race super_general'], ['スーゼネの利益率', 'race super_general margin'], ['鹿島と大林組', 'race 鹿島建設+大林組'],
  ['鹿島の年収', 'race super_general @鹿島建設 avg_salary'], ['大和ハウスのライバル', 'race house_maker @大和ハウス'], ['サブコン ランキング', 'race subcon'],
  ['渋谷区の再開発', 'map 13113 p'], ['横浜のマンション', 'map 14100 p 0'], ['横浜市のマンション計画', 'map 14100 p 0'], ['港区', 'map 13103 p'],
  ['大阪の電気工事', 'map 27 電気工事業'], ['福岡の解体業者', 'map 40 解体工事業'], ['名古屋の塗装', 'map 23100 塗装工事業'], ['大阪市の解体業者', 'map 27100 解体工事業'],
  ['東京都の建設会社', 'map 13 a'], ['神戸市の建設会社', 'map 28100 a'], ['千葉市の物件', 'map 12100 p'],
  ['人手不足の動向', 'news shokunin'], ['フィジカルAI', 'news physical_ai'], ['大成建設のニュース', 'news 大成建設'], ['ゼネコン ニュース', 'news general'], ['万博のニュース', 'news 万博'], ['横浜市 ニュース', 'news 横浜市'],
  ['スーゼネの受注高', 'race super_general orders'],
  // つながりをたどる
  ['鹿島の子会社のうち処分を受けた会社', 'trace'], ['鹿島と大和ハウスのつながり', 'trace'], ['フィジカルAIに強い会社', 'trace'], ['鹿島に似た会社', 'trace'],
  ['西松建設と組みそうなロボットの会社', 'trace'], ['大林組の競合の大株主', 'trace'], ['ドローンの特許を持ち国の表彰を受けた会社', 'trace'],
  // 今までの表と一覧が答えるもの
  ['ドローンの特許', '-'], ['関西の工務店の補助金', '-'], ['鹿島の大株主', '-'], ['DX認定を受けた建設会社', '-'], ['大林組 入札', '-'], ['鹿島の人脈', '-'], ['鹿島のつながり', '-'], ['合併', '-'],
  ['受注高ランキング', '-'],
  ['鹿島 役員', '-'], ['鹿島の社長', '-'], ['鹿島 子会社', '-'], ['26年9月末のゼネコン決算', '-'], ['ゼネコン 中間決算', '-'], ['関西のサブコン', '-'], ['鹿島の行政処分', '-'], ['営業停止', '-'],
  ['優良工事表彰', '-'], ['北海道の工務店の倒産', '-'], ['増益のゼネコン', '-'], ['スーパーゼネコンのDX', '-'], ['積水ハウスのDX取り組み', '-'], ['海外の動向', '-'], ['平均年収ランキング', '-'], ['ああああ', '-'],
  ['大阪の塗装会社のニュース', '-'], ['東京の大工の人数', '-'], ['鹿島 自己資本利益率', '-'],
]
let bad = 0
const run = (q) => read(parse(O, q), q, core, themes, O.data.tech)
for (const [q, want] of CASES) {
  const got = show(run(q))
  if (got !== want) { bad++; console.log(`✗ ${q}\n    期待 ${want}\n    実際 ${got}`) }
}
// 下のボタン（同じ話題をほかの画面で）の質問が、本当にその画面に行くか
let links = 0
const starts = [...CASES.map(([q]) => q), ...Object.values(core.co), ...Object.values(core.prefs).flatMap((p) => [p + 'の建設会社', p + ' ニュース'])]
const seen = new Set()
for (const q of starts) {
  const s = run(q)
  if (!s) continue
  for (const [v, text] of Object.entries(siblings(s, core, themes))) {
    if (seen.has(text)) continue
    seen.add(text); links++
    const t = run(text)
    if (t?.v !== v) { bad++; if (bad < 40) console.log(`✗ 「${q}」の ${v} ボタン「${text}」が ${show(t)} になる`) }
  }
}
console.log(`${CASES.length}問とボタン${links}個のうち ${bad}件が不一致`)
process.exit(bad ? 1 : 0)
