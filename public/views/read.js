// 質問を、5つの画面（story=会社・race=比べる・map=地図・news=動き・trace=つながり）のどれで答えるか決める。
// 質問の部品分けは public/ontology.js の parse() に任せ、ここではその結果から選ぶ。
// 部品のどれかが画面で答えられないとき（役員・補助金・決算期の指定など）は null を返し、今までの表と一覧で答える。
import { otherThemes } from '../ontology.js'
import { looksLike } from './trace-core.js'

const METRICS = { revenue: 'revenue', operating_income: 'operating_income', net_income: 'net_income', operating_margin: 'margin', equity_ratio: 'equity_ratio', avg_salary: 'avg_salary', orders: 'orders' }
// 建物の使い道。番号は map.js の USE の並び
const USES = [[/マンション|共同住宅|住宅/, 0], [/オフィス|事務所/, 1], [/ホテル/, 2], [/学校|病院|老人ホーム/, 3], [/倉庫|物流|データセンター|工場/, 4]]
const BUILD = /再開発|物件|建設予定|建設計画|建つ|建物|ビル|マンション|共同住宅|オフィス|ホテル|老人ホーム|データセンター|物流施設|新築/g
const FIRMS = /建設会社|建設業者|建設業|建設|工事会社|会社|業者|許可/g
const MANY = 5   // 地図に出す物件がこれより少ない県は、今までの一覧で答える
const FILED = 30 // 建物とも会社とも書いていない質問（「港区」）は、届出を集めている県なら建物を見せる
const flat = s => s.normalize('NFKC').replace(/[\s　]+/g, '')

/** 残りの語を市区町村として読む。返り値: {pref, city}、読めない語が残れば null */
function place(P, core) {
  const pref = P.prefs.length === 1 ? Object.keys(core.prefs).find(k => core.prefs[k] === P.prefs[0].name) : null
  let city = null
  for (const word of P.rest) {
    const w = flat(word).replace(BUILD, '').replace(FIRMS, '').replace(/^の|の$/g, '')
    if (!w) continue
    const near = core.cities.filter(([c]) => !pref || c.startsWith(pref))
    const hit = near.find(([, n]) => n === w) || near.find(([, n]) => /[市区]$/.test(n) && n.slice(0, -1) === w && w.length > 1)
    if (!hit || city) return null
    city = hit[0]
  }
  return pref || city ? { pref: pref || city.slice(0, 2), city } : null
}

/** 会社・業界・テーマの名前そのもの（＋「ニュース」「比較」）。辞書にない会社や、名前の中に別の語がある会社（大栄環境）もここで決まる */
function named(raw, core, themes) {
  const m = flat(raw).replace(/株式会社|\(株\)/g, '').match(/^(.+?)(ニュース|比較|決算)?$/); if (!m) return null
  const [, name, tail] = m, s = { raw: raw.trim() }, is = n => flat(n) === name
  const co = Object.keys(core.co).find(c => is(core.co[c]))
  if (co && tail === 'ニュース') return { ...s, v: 'news', co }
  if (co && tail !== '比較') return { ...s, v: 'story', co }
  const g = core.groups.find(g => co ? g.m.includes(co) && g.m.length > 2 : is(g.n))
  if (g && tail !== 'ニュース') return { ...s, v: 'race', groups: [g.id], ...(co && { co }) }
  const theme = Object.keys(themes).find(t => is(themes[t]))
  return theme && theme !== 'overseas' && tail === 'ニュース' ? { ...s, v: 'news', theme } : null
}

/** P: parse() の結果、raw: 質問そのまま、core: data/views/core.json */
export function read(P, raw, core, themes = {}, tech = null) {
  const direct = named(raw, core, themes)
  if (direct) return direct
  // 条件を2つ以上重ねる・何段もたどる・2社の間・推定の質問
  if (tech && looksLike(raw, P, tech)) { const co = P.companies.map(c => c.corp_no); return { v: 'trace', raw: raw.trim(), ...(co.length === 1 && core.co[co[0]] && { co: co[0] }) } }
  const q = flat(raw), has = i => P.intents.includes(i), only = (...ok) => P.intents.every(i => ok.includes(i))
  if (P.people.length || P.occupations.length || P.wmeasures.length && !P.companies.length || P.regions.length || P.titles?.length) return null
  if (P.period || P.direction || P.concepts?.length) return null
  if (P.metrics.some(m => !METRICS[m.id])) return null
  const s = { raw: raw.trim(), metric: METRICS[P.metrics[0]?.id] }
  const extra = otherThemes(P), wantsNews = has('news'), placed = P.prefs.length || P.rest.length

  // 会社
  const cos = P.companies.map(c => c.corp_no)
  if (cos.some(c => !core.co[c])) return null
  if (cos.length > 1) return !P.rest.length && !extra.length && !P.prefs.length && !P.trades.length && only('financials', 'compare') ? { ...s, v: 'race', ids: cos } : null
  if (cos.length) {
    const co = cos[0]
    if (P.trades.length || P.prefs.length || P.rest.length || extra.length) return null
    if (wantsNews) return only('news') && !s.metric ? { ...s, v: 'news', co } : null
    if (has('projects')) return null
    const g = core.groups.find(g => g.m.includes(co) && g.m.length > 2)
    if (s.metric || has('compare') || /ライバル|競合/.test(q)) return g && only('financials', 'compare', 'deals') ? { ...s, v: 'race', groups: [g.id], co } : null
    return only('financials') ? { ...s, v: 'story', co } : null
  }
  // 業界どうし・業界の中の比較
  const groups = P.categories.map(c => c.id).filter(id => core.groups.some(g => g.id === id))
  if (groups.length && !wantsNews) return !placed && !extra.length && !P.trades.length && only('financials', 'compare') ? { ...s, v: 'race', groups } : null
  // 話題
  if (wantsNews) {
    if (!only('news') || s.metric || P.trades.length) return null
    const theme = (extra[0] || P.themes[0])?.id
    if (theme && !placed && P.themes.length === 1) return theme === 'overseas' ? null : { ...s, v: 'news', theme, said: saidWord(P) }
    const word = [...P.prefs.map(p => p.name.replace(/[都府県]$/, '')), ...P.rest].join(' ').trim()
    return word && !theme ? { ...s, v: 'news', word } : null
  }
  // 地域
  if (placed && !P.themes.length && !s.metric && only('projects', 'list')) {
    const at = place(P, core); if (!at || P.trades.length > 1) return null
    if (P.trades.length) { const t = core.t.indexOf(P.trades[0].name); return t < 0 || has('projects') ? null : { ...s, v: 'map', ...at, kind: 't' + t } }
    const build = has('projects') || q.search(BUILD) >= 0
    if (build && !(core.projects[at.pref] >= MANY)) return null
    const firms = !build && (/会社|業者|建設業|許可/.test(q) || !(core.projects[at.pref] >= FILED))
    return { ...s, v: 'map', ...at, kind: firms ? 'a' : 'p', use: USES.find(([re]) => re.test(q))?.[1] }
  }
  // テーマだけの質問（BIM、人手不足）。海外は日本語の見出しが少ないので今までの一覧で
  if (P.themes.length === 1 && !placed && !P.trades.length && !P.intents.length && P.themes[0].id !== 'overseas') return { ...s, v: 'news', theme: P.themes[0].id, said: saidWord(P) }
  return null
}
const saidWord = P => P.matches.find(m => m.items.some(x => x.type === 'theme'))?.word

/** 同じ話題をほかの画面で見る質問。{画面: 質問} */
export function siblings(s, core, themes) {
  const o = { [s.v]: s.raw }, co = s.co || s.ids?.[0]
  if (co) {
    const n = core.co[co]
    o.story ||= n
    if (core.groups.some(g => g.m.includes(co) && g.m.length > 2)) o.race ||= n + ' 比較'
    o.news ||= n + ' ニュース'
    o.trace ||= n + 'とつながりの強い会社'
  } else if (s.v === 'race') {
    const g = core.groups.find(g => g.id === s.groups[0]), id = themes[g.id] ? g.id : 'general'
    o.news = themes[id] + ' ニュース'
  } else if (s.v === 'map') {
    const city = s.city && core.cities.find(([c]) => c === s.city)[1]
    o.news = (city || core.prefs[s.pref]) + ' ニュース'
  } else if (s.theme === 'physical_ai') o.trace = 'フィジカルAIに強い会社'
  else if (s.theme && core.groups.some(g => g.id === s.theme)) o.race = core.groups.find(g => g.id === s.theme).n + ' 比較'
  else if (s.word) {
    const pref = Object.keys(core.prefs).find(k => core.prefs[k] === s.word || core.prefs[k].slice(0, -1) === s.word), city = core.cities.find(([, n]) => n === s.word)
    const k = pref || city?.[0].slice(0, 2)
    if (k) o.map = (pref ? core.prefs[k] : core.prefs[k] + city[1]) + (core.projects[k] >= MANY ? 'の再開発' : 'の建設会社')
  }
  return o
}
