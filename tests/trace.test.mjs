// つながりをたどる質問（public/views/trace-core.js）の答え合わせ。読み方（条件の並び）と、答えに入るはずの会社・入らないはずの会社
//   python scripts/trace_export.py && node tests/trace.test.mjs
// 読みを間違えた質問は、ここに足してから trace-core.js の言葉（RELS・FACTS）か ontology/tech.yaml を直す。
import { readFileSync } from 'node:fs'
import { prepare, parse, addPeople } from '../public/ontology.js'
import { index, plan, run, routes, say, looksLike, noData, explain } from '../public/views/trace-core.js'

const json = (f) => JSON.parse(readFileSync(new URL('../public/data/' + f, import.meta.url), 'utf8'))
const O = prepare(json('ontology.json')); addPeople(O, json('relations.json').people)
const G = index(json('views/trace.json'), O.data)
let bad = 0
const fail = (q, m) => { bad++; console.log(`✗ ${q}\n    ${m}`) }

// [質問, 読み方, 答えに入る会社, 入らない会社]。会社は日々の更新で変わりにくいものだけ
const SETS = [
  ['鹿島の子会社のうち処分を受けた会社', '鹿島建設の子会社＞処分を受けた', ['鹿島道路'], ['鹿島リース']],
  ['鹿島グループで処分を受けた会社', '鹿島建設のグループ（親・子・孫）＞処分を受けた', ['鹿島道路'], ['大林道路']],
  ['処分を受けていない鹿島の子会社', '処分を受けていない＞鹿島建設の子会社', ['鹿島リース'], ['鹿島道路']],
  ['鹿島と競合していて処分を受けた会社', '鹿島建設の入札の競争相手＞処分を受けた', ['五洋建設'], ['鹿島建設']],
  ['鹿島と大林組の共通の競合', '鹿島建設と大林組の入札の競争相手', ['戸田建設'], ['鹿島建設', '大林組']],
  ['子会社が処分を受けた上場企業', '子会社が「処分を受けた」＞上場している', ['鹿島建設'], ['鹿島道路']],
  ['子会社が鹿島と競合している会社', '子会社が「鹿島建設の入札の競争相手」', [], []],
  ['指名停止を受けた会社の親会社', '指名停止を受けた＞その会社の親会社', ['鹿島建設'], []],
  ['大林組の競合の大株主', '大林組の入札の競争相手＞その会社の大株主', [], ['大林組']],
  ['ドローンの特許を持ち国の表彰を受けた会社', 'ドローンの特許を持つ＞国の表彰・認定を受けた', ['大和ハウス'], []],
  ['ドローンとBIMの両方に取り組む会社', 'ドローンを手がける＞BIM/CIMを手がける', ['大林組'], []],
  ['フィジカルAIに強い会社', 'フィジカルAIを手がける', ['大成建設', '西松建設'], []],
  ['スーパーゼネコンでドローンに取り組む会社', 'スーパーゼネコン＞ドローンを手がける', ['大林組'], ['西松建設']],
  ['西松建設と組みそうなロボットの会社', '西松建設とロボットで組む候補', [], ['西松建設', 'ドーナッツロボティクス']],
  ['遠隔施工で鹿島と組むなら', '鹿島建設と遠隔施工・遠隔操作で組む候補', [], ['鹿島道路']],
  ['鹿島に似た会社', '鹿島建設に似た会社', ['大林組', '清水建設'], ['鹿島道路']],
  ['株木建設と次に競いそうな会社', '株木建設と次に競いそうな会社', [], ['株木建設']],
  ['鹿島とつながりの強い会社', '鹿島建設とつながりの強い会社', ['鹿島道路'], []],
  ['九州地方整備局の工事を受注していて表彰された福岡の会社', '九州地方整備局から公共工事を受注した＞国の表彰・認定を受けた＞本社が福岡県', [], []],
  ['大和ハウスの子会社で大阪にある会社', '大和ハウスの子会社＞本社が大阪府', ['デザインアーク'], []],
  ['フィジカルAIのコンソーシアム会員で鹿島と競合している会社', '国交省のフィジカルAIコンソーシアム会員＞鹿島建設の入札の競争相手', [], ['鹿島建設']],
  ['ヒューマノイドに取り組んでいる会社の協業先', '人型・四足歩行ロボットを手がける＞その会社の協業・提携の相手', [], []],
  ['2026年以降に処分を受けた、鹿島と5回以上競合した会社', '処分を受けた＞鹿島建設の5回以上の入札の競争相手', [], []],
]
for (const [q, want, ins, outs] of SETS) {
  if (!looksLike(q, parse(O, q), O.data.tech)) { fail(q, 'つながりの画面に行かない'); continue }
  const p = plan(G, q)
  if (p?.mode !== 'set') { fail(q, '読めない'); continue }
  const got = p.steps.map((s) => say(G, s)).join('＞')
  if (want && got !== want) fail(q, `期待 ${want}\n    実際 ${got}`)
  if (p.unread.length) fail(q, `読めない語: ${p.unread}`)
  const names = new Set(run(G, p).list.map(([i]) => G.name[i]))
  if (!names.size) fail(q, '答えが0社')
  for (const n of ins) if (!names.has(n)) fail(q, `${n} が入っていない`)
  for (const n of outs) if (names.has(n)) fail(q, `${n} が入っている`)
  for (const [i, x] of run(G, p).list.slice(0, 20)) for (const v of x.ev) for (const l of v.links || []) { const t = explain(G, l.e, l.from); if (/undefined|NaN|null/.test(JSON.stringify(t))) fail(q, `${G.name[i]} の説明が壊れている: ${JSON.stringify(t)}`) }
}
for (const q of ['鹿島と大和ハウスのつながり', '西松建設とソフトバンクの関係', '竹中工務店と清水建設の接点']) {
  const p = plan(G, q)
  if (p?.mode !== 'route') { fail(q, '道すじとして読めない'); continue }
  const r = routes(G, p.a, p.b)
  if (!r.found.length) fail(q, '道すじが無い')
  for (const f of r.found) { let at = p.a; for (const s of f.steps) { if (s.from !== at) fail(q, '道すじが途切れている'); at = s.to } if (at !== p.b) fail(q, '着いていない') }
}
// データが無いことを「0社」と言わない
if (!noData(G, plan(G, '福岡県の工事を受注していて補助金を受けた会社')).length && !run(G, plan(G, '福岡県の工事を受注していて補助金を受けた会社')).list.length) fail('福岡県の工事', 'データが無いことを知らせていない')
console.log(`${SETS.length + 4}問のうち ${bad}件が不一致`)
process.exit(bad ? 1 : 0)
