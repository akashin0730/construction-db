// 質問の解釈エンジン。public/data/ontology.json（ontology/*.yaml から scripts/ontology.py build で作る）を使い、
// 「26年9月末のゼネコン決算が良かった件を深掘りしたい」のような文を
//   業界=ゼネコン / 期間=2026年9月 / 指標=業績 / 見方=良い順 / 目的=深掘り
// のような部品に分ける。画面（app.js）とテスト（tests/ontology.test.mjs）の両方がこれを使う。
// 語の当て方: 文の頭から、その位置で始まる一番長い辞書の語を取る（「中国地方」は地域、「中国」は海外テーマ）。

// ---------- 文字の正規化（1文字ずつ置き換えるので、元の文と位置がずれない） ----------
const DASH = /[‐‑‒–—―ー－-]/
function normChar(c) {
  if (c >= 'ぁ' && c <= 'ゖ') return String.fromCharCode(c.charCodeAt(0) + 0x60)
  if (DASH.test(c)) return 'ー'
  if (/\s/.test(c)) return ' '
  const l = c.toLowerCase()
  return l.length === 1 ? l : c
}
const normChars = (t) => Array.from({ length: t.length }, (_, i) => normChar(t[i])).join('')  // UTF-16 の位置を保つ
export const norm = (s) => normChars((s || '').normalize('NFKC')).replace(/ +/g, ' ').trim()
const key = (s) => norm(s).replace(/ /g, '')
const isHira = (s) => /^[ぁ-ゖー]+$/.test(s)
const isAsciiWord = (s) => /^[a-z0-9]+$/.test(s)
const asciiAlnum = (c) => !!c && /[a-z0-9]/i.test(c)

// 日本語の文字どうしの間の空白を詰める（音声入力は「積水 ハウス の 松村 常務」のように語ごとに空白を入れる）。英数字の間は残す
export const squeezeJa = (s) => (s || '').replace(/(?<=[^\x00-\x7F])[ \u3000]+(?=[^\x00-\x7F])/g, '')

export async function loadOntology(url) {
  const res = await fetch(url)
  if (!res.ok) throw new Error(`ontology.json: ${res.status}`)
  return prepare(await res.json())
}

// 辞書を引きやすい形にする: 正規化した語 → [{ type, ref }]
export function prepare(data) {
  const dict = new Map()
  const add = (word, type, ref, opts = {}) => {
    const k = key(word)
    if (!k) return
    if (!dict.has(k)) dict.set(k, { k, items: [], hiraOnly: false, ascii: isAsciiWord(k) })
    const e = dict.get(k)
    if (!e.items.some((x) => x.type === type && x.ref === ref)) e.items.push({ type, ref })
    if (opts.hiraOnly) e.hiraOnly = true
  }
  for (const c of data.companies) for (const w of [c.short, ...c.aliases, ...c.former_names, ...c.aliases_en]) add(w, 'company', c)
  for (const c of data.categories) for (const w of c.aliases) add(w, 'category', c)
  for (const t of data.themes) for (const w of t.query_words) add(w, 'theme', t)
  for (const m of data.metrics) for (const w of m.words) add(w, 'metric', m)
  for (const c of data.concepts) for (const w of c.words) add(w, 'concept', c)
  for (const d of data.directions) for (const w of d.words) add(w, 'direction', d)
  for (const p of data.periods.types) for (const w of p.words) add(w, 'ptype', p)
  for (const r of data.periods.relative) for (const w of r.words) add(w, 'relative', r)
  for (const r of data.places.regions) for (const w of r.words) add(w, 'region', r)
  for (const p of data.places.prefectures) for (const w of new Set([p.name, p.short])) add(w, 'pref', p)
  for (const t of data.trades) for (const w of t.words) add(w, 'trade', t)
  for (const o of data.occupations || []) for (const w of o.words) add(w, 'occupation', o)
  for (const m of data.workforce?.measures || []) for (const w of m.words) add(w, 'wmeasure', m)
  for (const w of data.workforce?.by_area_words || []) add(w, 'byarea', w)
  for (const i of data.intents) for (const w of i.words) add(w, 'intent', i)
  for (const t of data.person_titles || []) for (const w of t.words) add(w, 'ptitle', t)
  for (const w of data.honorifics || []) add(w, 'honorific', w, { hiraOnly: isHira(w) })
  for (const w of data.filler) add(w, 'filler', w, { hiraOnly: isHira(w) })
  // 頭の文字ごとに、長い語から並べる
  const byHead = new Map()
  for (const e of dict.values()) {
    const h = e.k[0]
    if (!byHead.has(h)) byHead.set(h, [])
    byHead.get(h).push(e)
  }
  for (const list of byHead.values()) list.sort((a, b) => b.k.length - a.k.length)
  const companyByCorp = new Map(data.companies.map((c) => [c.corp_no, c]))
  return { data, dict, byHead, companyByCorp, particles: new Set(data.particles) }
}

// 有報の役員（data/relations.json の people）を「人」として辞書に足す。氏名は3文字以上だけ（短い名前は普通の語と紛れる）
export function addPeople(O, people) {
  for (const p of people) {
    const k = key(p.name)
    if ([...k].length < 3) continue
    if (!O.dict.has(k)) {
      const e = { k, items: [], hiraOnly: false, ascii: false }
      O.dict.set(k, e)
      if (!O.byHead.has(k[0])) O.byHead.set(k[0], [])
      const list = O.byHead.get(k[0])
      list.push(e)
      list.sort((a, b) => b.k.length - a.k.length)
    }
    O.dict.get(k).items.push({ type: 'person', ref: p })
  }
}

// ---------- 期間 ----------
const KANSUJI = { 元: 1, 一: 1, 二: 2, 三: 3, 四: 4, 五: 5, 六: 6, 七: 7, 八: 8, 九: 9, 十: 10 }
const num = (s) => KANSUJI[s] ?? Number(s)

// 文中の年月の書き方を探す。返り値: { spans: [[start,end]], year, month, fiscalYear }
function findDates(O, t) {
  const out = { spans: [] }
  const eras = O.data.periods.eras.map((e) => e.name).join('|')
  const yearOf = (era, y) => {
    if (era) return O.data.periods.eras.find((e) => e.name === era).offset + num(y)
    const n = Number(y)
    return n < 100 ? 2000 + n : n
  }
  const pats = [
    // 26年9月末 / 2026年9月期 / 令和8年3月期
    [new RegExp(`(${eras})?(20\\d{2}|\\d{1,2}|元)\\s*年\\s*(\\d{1,2})\\s*月(?:末|期末|期|決算)?`), (m) => { out.year = yearOf(m[1], m[2]); out.month = Number(m[3]) }],
    // 2026/9, 2026-09
    [/(20\d{2})[\/.-](\d{1,2})(?!\d)/, (m) => { out.year = Number(m[1]); out.month = Number(m[2]) }],
    // 26年度 / 令和7年度 / FY2026
    [new RegExp(`(${eras})?(20\\d{2}|\\d{1,2}|元)\\s*年度`), (m) => { out.fiscalYear = yearOf(m[1], m[2]) }],
    [/FY\s?(20)?(\d{2})(?!\d)/i, (m) => { out.fiscalYear = 2000 + Number(m[2]) }],
    // 2026年 / 26年（月も年度も無いとき。年度とみなす）
    [new RegExp(`(${eras})?(20\\d{2}|\\d{2}|元)\\s*年(?![度\\d]|問題)`), (m) => { out.fiscalYear = yearOf(m[1], m[2]) }],
  ]
  for (const [re, set] of pats) {
    const m = t.match(re)
    if (!m) continue
    set(m)
    out.spans.push([m.index, m.index + m[0].length])
    break
  }
  return out
}

function fiscalYearOf(O, d) {
  const start = O.data.periods.fiscal_year_start_month
  return d.getMonth() + 1 >= start ? d.getFullYear() : d.getFullYear() - 1
}

function crossesTitle(O, n, i, L) {
  for (let j = i + 1; j < i + L; j++) {
    for (const e of O.byHead.get(n[j]) || []) {
      if (j + e.k.length > i + L && n.slice(j, j + e.k.length) === e.k && e.items.some((x) => x.type === 'ptitle')) return true
    }
  }
  return false
}

// ---------- 解釈 ----------
export function parse(O, raw, today = new Date()) {
  const t = squeezeJa((raw || '').normalize('NFKC'))
  const n = normChars(t)  // t と同じ長さ
  const used = new Array(t.length).fill(false)
  const matches = []
  const dates = findDates(O, t)
  for (const [s, e] of dates.spans) for (let i = s; i < e; i++) used[i] = true

  for (let i = 0; i < n.length;) {
    if (used[i] || n[i] === ' ') { i++; continue }
    let hit = null
    for (const e of O.byHead.get(n[i]) || []) {
      const L = e.k.length
      if (n.slice(i, i + L) !== e.k) continue
      if (used.slice(i, i + L).some(Boolean)) continue
      if (e.hiraOnly && !isHira(t.slice(i, i + L))) continue
      if (e.ascii && L <= 4 && (asciiAlnum(t[i - 1]) || asciiAlnum(t[i + L]))) continue  // 「IT」「AI」は英単語の途中では取らない
      // 「大阪市」「福岡市」は市の名前。県の短い呼び名（大阪・福岡）としては取らない（残りの語として住所の絞り込みに使う）
      if (t[i + L] === '市' && e.items.every((x) => x.type === 'pref') && !/[都道府県]$/.test(e.k)) continue
      // 「田中部長」の「中部」は地域ではない: 語の途中から人の役職（部長・支店長）が始まり語の外まで続くなら取らない
      if (!e.items.some((x) => x.type === 'ptitle') && crossesTitle(O, n, i, L)) continue
      hit = e
      break
    }
    if (!hit) { i++; continue }
    const L = hit.k.length
    for (let j = i; j < i + L; j++) used[j] = true
    matches.push({ word: t.slice(i, i + L), start: i, end: i + L, items: hit.items })
    i += L
  }

  const P = { raw, text: t, matches, companies: [], categories: [], themes: [], metrics: [], concepts: [], directions: [],
    regions: [], prefs: [], trades: [], occupations: [], wmeasures: [], byArea: false, intents: [], period: null, rest: [] }
  const push = (arr, x) => { if (!arr.includes(x)) arr.push(x) }
  const ptypes = [], rel = []
  P.people = []  // 人（有報の役員。addPeople で辞書に足したとき）
  P.titles = []  // 人の役職（常務・社長など）
  P.honorific = false  // 「さん」「氏」

  for (const m of matches) for (const { type, ref } of m.items) {
    if (type === 'company') push(P.companies, ref)
    else if (type === 'category') push(P.categories, ref)
    else if (type === 'theme') push(P.themes, ref)
    else if (type === 'metric') push(P.metrics, ref)
    else if (type === 'concept') push(P.concepts, ref)
    else if (type === 'direction') push(P.directions, ref)
    else if (type === 'region') push(P.regions, ref)
    else if (type === 'pref') push(P.prefs, ref)
    else if (type === 'trade') push(P.trades, ref)
    else if (type === 'occupation') push(P.occupations, ref)
    else if (type === 'wmeasure') push(P.wmeasures, ref)
    else if (type === 'byarea') P.byArea = true
    else if (type === 'intent') push(P.intents, ref.id)
    else if (type === 'ptitle') push(P.titles, ref)
    else if (type === 'honorific') P.honorific = true
    else if (type === 'person') push(P.people, ref)
    else if (type === 'ptype') push(ptypes, ref.id)
    else if (type === 'relative') push(rel, ref.id)
  }

  // 期間
  const per = {}
  if (dates.year) { per.year = dates.year; per.month = dates.month }
  if (dates.fiscalYear) per.fiscalYear = dates.fiscalYear
  if (ptypes.length) per.type = ptypes[0]
  if (!per.year && !per.fiscalYear) {
    if (rel.includes('current_fy')) per.fiscalYear = fiscalYearOf(O, today)
    else if (rel.includes('previous_fy')) per.fiscalYear = fiscalYearOf(O, today) - 1
  }
  if (Object.keys(per).length) P.period = per
  if (P.period || ptypes.length) push(P.intents, 'financials')
  if (P.metrics.length || P.concepts.length || P.directions.length) push(P.intents, 'financials')
  // 決算の話で「直近」「最新」だけ（種類も年も無い）: 通期に限らず、いちばん新しい決算（四半期・中間期を含む）
  if (rel.includes('latest') && !P.period && P.intents.includes('financials')) P.period = { latest: true }

  // 並べ方: 指標の指定 > 「増収」など指標つきの良し悪し > 良し悪しだけなら営業利益
  const dir = P.directions[0]
  P.direction = dir?.direction || null
  P.sortMetric = P.metrics.find((m) => m.available !== false)?.id || dir?.metric || (dir ? 'operating_income' : null)

  // 地域 → 都道府県の集合
  const prefSet = new Set(P.prefs.map((p) => p.name))
  for (const r of P.regions) for (const p of r.prefectures) prefSet.add(p)
  P.prefSet = prefSet.size ? prefSet : null

  // 残り（どの辞書にも当たらなかった部分）。ひらがなの助詞と記号で区切り、1文字は捨てる
  let rest = ''
  for (let i = 0; i < t.length; i++) {
    const c = t[i]
    rest += used[i] || /[\s、。・,.!?！？「」『』()（）【】]/.test(c) || O.particles.has(c) ? ' ' : c
  }
  P.rest = rest.split(' ').filter((x) => [...x].length >= 2)
  return P
}

// 業界区分に付いているテーマか（「スーパーゼネコン」は区分でもテーマでもある）
export function themeOfCategory(theme, cats) {
  return cats.some((c) => theme.id === c.id || theme.categories.includes(c.id) || c.includes.some((s) => theme.categories.includes(s)))
}

// 業界区分そのものを指すテーマと、決算の話のときの「受注・業績」を除いたテーマ（＝質問が別の話題を含むか）
export function otherThemes(P) {
  return P.themes.filter((t) => !themeOfCategory(t, P.categories) && !(t.id === 'orders_results' && P.intents.includes('financials')))
}

export function periodLabel(p) {
  if (!p) return ''
  const type = { P6: '中間期', P3: '第1四半期', P9: '第3四半期', FY: '通期' }[p.type] || ''
  if (p.year) return `${p.year}年${p.month}月期${type ? ' ' + type : ''}`
  if (p.fiscalYear) return `${p.fiscalYear}年度${type ? ' ' + type : ''}`
  if (p.latest) return '直近の決算（四半期・中間期を含む）'
  return type ? `最新の${type}` : ''
}

// 解釈を人が読める1行に（画面の「こう読みました」と、AIに渡す文脈に使う）
export function describe(O, P) {
  const parts = []
  if (P.people.length) parts.push('人: ' + [...new Set(P.people.map((p) => p.name))].join('・'))
  if (P.companies.length) parts.push('会社: ' + P.companies.map((c) => c.short).join('・'))
  if (P.categories.length) parts.push('業界: ' + P.categories.map((c) => `${c.name}（${c.members.length}社）`).join('・'))
  const themes = otherThemes(P)
  if (themes.length) parts.push('テーマ: ' + themes.map((t) => t.name).join('・'))
  if (P.trades.length) parts.push('業種: ' + P.trades.map((t) => t.name).join('・'))
  if (P.occupations.length) parts.push('職種: ' + P.occupations.map((o) => o.name).join('・'))
  if (P.wmeasures.length) parts.push('統計: ' + P.wmeasures.map((m) => m.name).join('・') + (P.byArea ? '（地域別）' : ''))
  if (P.regions.length || P.prefs.length) parts.push('地域: ' + [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・'))
  if (P.period) parts.push('期間: ' + periodLabel(P.period))
  const ms = [...P.metrics.map((m) => m.name + (m.available === false ? '（データ未収録）' : '')), ...P.concepts.map((c) => c.name)]
  if (ms.length) parts.push('指標: ' + [...new Set(ms)].join('・'))
  if (P.direction) parts.push(`見方: ${metricName(O, P.sortMetric)}が${P.direction === 'up' ? '良い' : '悪い'}順`)
  const intents = P.intents.filter((i) => !['financials', 'compare'].includes(i)).map((i) => O.data.intents.find((x) => x.id === i)?.name).filter(Boolean)
  if (intents.length) parts.push('目的: ' + intents.join('・'))
  if (P.rest.length) parts.push('その他の語: ' + P.rest.join(' '))
  return parts.join(' / ')
}

export const metricName = (O, id) => O.data.metrics.find((m) => m.id === id)?.name || id
