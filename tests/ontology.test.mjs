// 検索窓の解釈エンジン（public/ontology.js）の答え合わせ。python scripts/ontology.py test から呼ぶ
//   node tests/ontology.test.mjs <cases.json> <public/data/ontology.json>
import { readFileSync } from 'node:fs'
import { existsSync } from 'node:fs'
import { prepare, parse, describe, addPeople } from '../public/ontology.js'

const [casesFile, ontoFile, relFile] = process.argv.slice(2)
const { today, cases } = JSON.parse(readFileSync(casesFile, 'utf8'))
const O = prepare(JSON.parse(readFileSync(ontoFile, 'utf8')))
if (relFile && existsSync(relFile)) addPeople(O, JSON.parse(readFileSync(relFile, 'utf8')).people)
const now = new Date(today + 'T12:00:00+09:00')

const view = (P) => ({
  people: [...new Set(P.people.map((p) => p.name))],
  companies: P.companies.map((c) => c.short),
  categories: P.categories.map((c) => c.id),
  themes: P.themes.map((t) => t.id),
  metrics: P.metrics.map((m) => m.id),
  trades: P.trades.map((t) => t.abbr),
  occupations: P.occupations.map((o) => o.id),
  wmeasures: P.wmeasures.map((m) => m.id),
  regions: P.regions.map((r) => r.id),
  prefs: P.prefs.map((p) => p.name),
  intents: P.intents,
  titles: (P.titles || []).map((t) => t.id),
  honorific: P.honorific,
  period: P.period,
  direction: P.direction,
  sortMetric: P.sortMetric,
  rest: P.rest,
})
const eq = (a, b) => JSON.stringify(a) === JSON.stringify(b)

let fail = 0
for (const { q, expect } of cases) {
  const P = parse(O, q, now)
  const v = view(P)
  const bad = []
  for (const [k, want] of Object.entries(expect)) {
    const got = v[k]
    if (k === 'intents') { if (!want.every((x) => got.includes(x))) bad.push(`${k}: ${JSON.stringify(got)} に ${JSON.stringify(want)} が無い`) }
    else if (k === 'period' && want) { if (!got || !Object.entries(want).every(([kk, vv]) => got[kk] === vv)) bad.push(`period: ${JSON.stringify(got)} ≠ ${JSON.stringify(want)}`) }
    else if (k === 'themes' && want.length) { if (!want.every((x) => got.includes(x))) bad.push(`themes: ${JSON.stringify(got)} に ${JSON.stringify(want)} が無い`) }
    else if (!eq(got ?? null, want)) bad.push(`${k}: ${JSON.stringify(got)} ≠ ${JSON.stringify(want)}`)
  }
  if (bad.length) { fail++; console.log(`✗ ${q}\n   ${bad.join('\n   ')}\n   解釈: ${describe(O, P)}`) }
  else console.log(`✓ ${q}\n   ${describe(O, P)}`)
}
console.log(`\n${cases.length - fail}/${cases.length} 件 OK`)
process.exit(fail ? 1 : 0)
