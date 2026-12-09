// 建設業DB 検索画面。データは public/data/ の Parquet をブラウザで読み、すべて手元で検索する（サーバー不要）。
import { parquetReadObjects, compressors } from './vendor/hyparquet.min.js'

const DATA = 'data/'
const PAGE = 30

// 会社を開いたときに出す関連データ。corp_no 列を持つ Parquet を public/data/ に置き、ここに1行足せば画面に出る。
// ファイルがまだ無いものは黙って飛ばす（別の作業でデータが増えても画面を壊さない）。
const DETAIL_SOURCES = [
  { file: 'financials_construction.parquet', title: '決算（通期・EDINET）', render: renderFinancials },
  { file: 'license_construction.parquet', title: '建設業許可', render: renderTable },
  { file: 'event_construction.parquet', title: 'プレスリリース（各社サイト・PR TIMES）', render: renderTable },
  { file: 'news_construction.parquet', title: 'ニュース（業界紙・官公庁ほか。見出しとリンク）', render: renderTable },
]

const KIND = { '101': '国の機関', '201': '地方公共団体', '301': '株式会社', '302': '有限会社', '303': '合名会社',
  '304': '合資会社', '305': '合同会社', '399': 'その他の設立登記法人', '401': '外国会社等', '499': 'その他' }
const METRICS = [
  ['revenue', '売上高'], ['operating_income', '営業利益'], ['ordinary_income', '経常利益'], ['net_income', '純利益'],
  ['total_assets', '総資産'], ['equity', '純資産'], ['equity_ratio', '自己資本比率'], ['roe', 'ROE'],
  ['ocf', '営業CF'], ['capex', '設備投資'], ['eps', 'EPS'], ['dps', '配当'], ['employees', '従業員数'],
]
const LABELS = { permit_no: '許可番号', authority: '許可行政庁', trade: '業種', grade: '区分', expires_on: '有効期限',
  occurred_on: '日付', title: '見出し', url: 'URL', publisher: '発信元', event_type: '種類', holder_name: '名義' }
const HIDDEN = new Set(['corp_no', 'source', 'fetched_at', 'valid_from', 'valid_to', 'match_method', 'event_id'])

const $ = (id) => document.getElementById(id)
const app = $('app'), qInput = $('q'), statusEl = $('status'), resultsEl = $('results'), moreBtn = $('more')

let rows = []        // 会社の行
let hay = []         // 検索用に正規化した文字列（rows と同じ順）
let hits = [], shown = 0
const detailCache = new Map()  // file -> Map(corp_no -> rows[]) | null
let groups = []      // data/groups.json の業界グループ
let byCorp = new Map()  // corp_no -> 行番号
let nameKeys = null  // 社名から法人格を除いて正規化したもの（初回だけ作る）
let aliasIndex = []  // [正規化した別名, corp_no]（長い順）

// ---------- 文字の正規化 ----------
const toKata = (s) => s.replace(/[ぁ-ゖ]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0x60))
const norm = (s) => toKata((s || '').normalize('NFKC').toLowerCase())
  .replace(/[\s　]+/g, ' ')
  .replace(/[‐‑‒–—―ー－-]/g, 'ー')
const CORP_ABBR = [[/\(株\)|㈱/g, '株式会社'], [/\(有\)|㈲/g, '有限会社'], [/\(同\)/g, '合同会社'], [/\(資\)/g, '合資会社'], [/\(名\)/g, '合名会社']]
const CORP_WORDS = /株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人/g
function normQuery(s) {
  let t = (s || '').normalize('NFKC')
  for (const [re, w] of CORP_ABBR) t = t.replace(re, w)
  return norm(t)
}

// ---------- 読み込み ----------
async function readParquet(file) {
  const res = await fetch(DATA + file)
  if (!res.ok) throw new Error(`${file}: ${res.status}`)
  return parquetReadObjects({ file: await res.arrayBuffer(), compressors })
}

let ready = null  // 会社データの読み込みが終わると解決する
async function load() {
  const t0 = performance.now()
  fetch(DATA + 'stats.json').then((r) => r.ok ? r.json() : null).then(showStats).catch(() => {})
  // 1) 小さい辞書を先に読む（業界比較はこれだけで答えられる）
  try { groups = (await (await fetch(DATA + 'groups.json')).json()).groups || [] } catch { groups = [] }
  const al = new Map()
  for (const g of groups) for (const m of g.members) for (const a of [m.short, ...(m.aliases || [])]) al.set(norm(a), m.corp_no)
  aliasIndex = [...al].sort((a, b) => b[0].length - a[0].length)
  detailIndex('financials_construction.parquet')
  // 2) 34万社の会社データ（約9MB）は裏で読む
  setLoading(true)
  ready = readParquet('companies_construction.parquet').then((list) => {
    rows = list
    hay = rows.map((r) => norm([r.name, r.furigana, (r.pref_name || '') + (r.city_name || '') + (r.street || ''),
      r.corp_no, r.sec_code].join(' ')))
    rows.forEach((r, i) => byCorp.set(r.corp_no, i))
    setLoading(false)
    console.info(`loaded ${rows.length} rows in ${Math.round(performance.now() - t0)}ms`)
  })
  const q = new URLSearchParams(location.search).get('q')
  const rep = location.hash.match(/^#report=(.+)$/)
  if (rep) { await fetch('reports/index.json').then((r) => r.ok ? r.json() : null).then((j) => { REPORTS = j?.reports || REPORTS }).catch(() => {}); showReport(decodeURIComponent(rep[1])) }
  else if (q) { qInput.value = q; search(q, false) }
  await ready
}

function setLoading(on) {
  document.body.classList.toggle('loading', on)
  const el = $('loadnote')
  if (el) el.textContent = on ? '会社データを読み込み中です（初回は数秒〜十数秒）。業界の比較はすぐ使えます。' : `${rows.length.toLocaleString()}社のデータを読み込みました`
}

function showStats(s) {
  if (!s) return
  const d = (s.built_at || '').slice(0, 10)
  $('stats').textContent = `全法人 ${s.companies_total?.toLocaleString()}社のうち建設関連を表示・上場決算 ${s.financial_rows?.toLocaleString()}行・データ更新 ${d}`
}

// ---------- 検索 ----------
function search(raw, push = true, plain = false) {
  const q = normQuery(raw).trim()
  if (push) history.pushState(null, '', q ? `?q=${encodeURIComponent(raw.trim())}` : './')
  app.classList.toggle('home', !q)
  resultsEl.innerHTML = ''
  moreBtn.hidden = true
  showNews(raw)
  if (!q) { statusEl.textContent = ''; return }
  const t0 = performance.now()
  if (!plain && answer(q, raw)) return
  if (!rows.length) {
    statusEl.textContent = '会社データを読み込み中です。終わりしだい結果を出します…'
    ready?.then(() => { if (normQuery(qInput.value).trim() === q) search(raw, false, plain) })
    return
  }
  const digits = q.replace(/[^0-9]/g, '')
  if (/^[0-9 ー]+$/.test(q) && digits.length === 13) {
    hits = rows.flatMap((r, i) => r.corp_no === digits ? [i] : [])
  } else {
    const tokens = q.split(' ').filter(Boolean)
    const nameQ = q.replace(CORP_WORDS, '').replace(/ /g, '')
    const scored = []
    for (let i = 0; i < hay.length; i++) {
      const h = hay[i]
      if (!tokens.every((t) => h.includes(t))) continue
      scored.push([score(rows[i], nameQ, tokens), i])
    }
    scored.sort((a, b) => b[0] - a[0] || rows[a[1]].name.length - rows[b[1]].name.length)
    hits = scored.map((x) => x[1])
  }
  const ms = Math.round(performance.now() - t0)
  statusEl.textContent = hits.length ? `${hits.length.toLocaleString()}件（${ms}ミリ秒）` : '見つかりませんでした。建設関連以外の会社はまだ検索できません。'
  shown = 0
  renderMore()
  {
    const top = hits.slice(0, 15).map((i) => companyText(rows[i])).join('\n')
    resultsEl.prepend(aiBox(raw.trim(), top ? '検索窓の社名検索で当たった会社（上位）:\n' + top : '', !hits.length && raw.trim().length >= 4))
  }
}

function score(r, nameQ, tokens) {
  const name = norm(r.name).replace(CORP_WORDS, '').replace(/ /g, '')
  let s = 0
  if (name === nameQ) s += 100
  else if (name.startsWith(nameQ)) s += 50
  else if (name.includes(nameQ)) s += 25
  if (r.sec_code && tokens.includes(norm(r.sec_code))) s += 100
  if (r.sec_code) s += 15
  if (r.official) s += 10
  return s
}

// ---------- 質問の解釈（辞書ベース。AI回答を入れるまでのつなぎ） ----------
// norm() 後の文字列に当てる（ひらがなはカタカナになっている）
const COMPARE_WORDS = /比較|クラベ|比ベ|ランキング|一覧|決算|業績|売上|ナラベ|並ベ|vs/g
function answer(q, raw) {
  const flat = q.replace(/ /g, '')
  const rest = flat.replace(COMPARE_WORDS, '')
  // 1) 業界グループ（例: スーゼネ比較）
  for (const g of groups) {
    for (const a of g.aliases) {
      const na = norm(a)
      if (rest === na || flat === na) return showCompare(g.name, g.members), true
    }
  }
  // 2) 会社を2社以上並べたら比較（例: 鹿島 大林 比較）
  const found = []
  let left = flat
  for (const [a, corp] of aliasIndex) {
    if (left.includes(a)) { left = left.replace(a, ' '); if (!found.includes(corp)) found.push(corp) }
  }
  if (found.length >= 2) {
    const members = found.map((c) => ({ corp_no: c, short: memberShort(c) }))
    return showCompare(members.map((m) => m.short).join('・'), members), true
  }
  // 3) 会社名＋テーマ（例: 積水ハウスのDX取り組み）
  const ct = splitCompanyTopic(raw)
  if (ct) return showCompanyTopic(ct.idx, ct.topic, ct.others), true
  return false
}

function memberShort(corp) {
  for (const g of groups) for (const m of g.members) if (m.corp_no === corp) return m.short
  const i = byCorp.get(corp)
  return i == null ? corp : rows[i].name.replace(CORP_WORDS, '')
}

function splitCompanyTopic(raw) {
  const text = normQueryRaw(raw)
  const flatRaw = text.replace(/\s+/g, '')
  const flat = norm(flatRaw)
  // 辞書の別名が先頭にある（例: 積水ハウスのDX取り組み）
  for (const [a, corp] of aliasIndex) {
    const next = flat.slice(a.length)
    if (flat.startsWith(a) && next && byCorp.has(corp) && (a.length >= 3 || next.startsWith('ノ'))) {
      let k = 1
      while (k <= flatRaw.length && norm(flatRaw.slice(0, k)) !== a) k++
      const topic = flatRaw.slice(k).replace(/^の/, '')
      if (topic) return { idx: byCorp.get(corp), topic, others: 0 }
    }
  }
  // 「〇〇の△△」「〇〇 △△」: 前半が社名と完全一致する会社
  const m = text.match(/^(.+?)(?:の|\s)(.+)$/)
  if (!m) return null
  const name = norm(m[1]).replace(CORP_WORDS, '').replace(/ /g, '')
  if (name.length < 2) return null
  nameKeys ??= rows.map((r) => norm(r.name).replace(CORP_WORDS, '').replace(/ /g, ''))
  const exact = []
  for (let i = 0; i < nameKeys.length; i++) if (nameKeys[i] === name) exact.push(i)
  if (!exact.length) return null
  const rank = (i) => (rows[i].sec_code ? 2 : 0) + (rows[i].official ? 1 : 0)
  exact.sort((a, b) => rank(b) - rank(a))
  return { idx: exact[0], topic: m[2].trim(), others: exact.length - 1 }
}

function normQueryRaw(s) {
  let t = (s || '').normalize('NFKC').trim()
  for (const [re, w] of CORP_ABBR) t = t.replace(re, w)
  return t
}

async function showCompare(title, members) {
  hits = []
  const fin = await detailIndex('financials_construction.parquet')
  const cols = members.map((m) => {
    const i = byCorp.get(m.corp_no)
    const list = fin?.get(m.corp_no) || []
    const periods = [...new Set(list.map((x) => fmtDate(x.period_end)))].sort()
    const latest = periods.at(-1)
    const v = (metric, p = latest) => list.find((x) => x.metric === metric && fmtDate(x.period_end) === p)?.value
    return { m, r: i == null ? null : rows[i], list, periods, latest, v }
  })
  statusEl.textContent = `${title}の比較（${members.length}社・最新の通期決算）`
  const rev = (c) => c.v('revenue') ?? -1
  cols.sort((a, b) => rev(b) - rev(a))
  const opm = (c) => c.v('revenue') && c.v('operating_income') != null ? c.v('operating_income') / c.v('revenue') : null
  const lines = [
    ['決算期', (c) => c.latest ? c.latest.slice(0, 7) : '—'],
    ['売上高', (c) => fmtValue('revenue', c.v('revenue'))],
    ['営業利益', (c) => fmtValue('operating_income', c.v('operating_income'))],
    ['営業利益率', (c) => opm(c) == null ? '' : (opm(c) * 100).toFixed(1) + '%'],
    ['経常利益', (c) => fmtValue('ordinary_income', c.v('ordinary_income'))],
    ['純利益', (c) => fmtValue('net_income', c.v('net_income'))],
    ['総資産', (c) => fmtValue('total_assets', c.v('total_assets'))],
    ['自己資本比率', (c) => fmtValue('equity_ratio', c.v('equity_ratio'))],
    ['ROE', (c) => fmtValue('roe', c.v('roe'))],
    ['1株配当', (c) => fmtValue('dps', c.v('dps'))],
  ]
  const head = `<tr><th></th>${cols.map((c) => `<th><button type="button" class="link" data-corp="${esc(c.m.corp_no)}">${esc(c.m.short)}</button></th>`).join('')}</tr>`
  const body = lines.map(([label, f]) => `<tr><td>${label}</td>${cols.map((c) => `<td>${c.list.length ? f(c) : ''}</td>`).join('')}</tr>`).join('')
  // 売上高の推移（直近5期）
  const years = [...new Set(cols.flatMap((c) => c.periods.map((p) => p.slice(0, 4))))].sort().slice(-5)
  const byYear = (c, y) => { const p = [...c.periods].reverse().find((p) => p.startsWith(y)); return p ? c.v('revenue', p) : null }
  const trend = `<tr><th>売上高</th>${years.map((y) => `<th>${y}年</th>`).join('')}</tr>` +
    cols.filter((c) => c.list.length).map((c) => `<tr><td>${esc(c.m.short)}</td>${years.map((y) => `<td>${fmtValue('revenue', byYear(c, y))}</td>`).join('')}</tr>`).join('')
  const notes = cols.filter((c) => !c.list.length).map((c) => `${esc(c.m.short)}: ${esc(c.m.note || '決算データなし')}`)
  resultsEl.innerHTML = `<article class="answer">
    <h2>${esc(title)}の比較</h2>
    <div class="table-wrap"><table><thead>${head}</thead><tbody>${body}</tbody></table></div>
    <h3>売上高の推移</h3>
    <div class="table-wrap"><table>${trend}</table></div>
    ${notes.length ? `<p class="meta">${notes.join('<br>')}</p>` : ''}
    <p class="meta">出典: EDINET 有価証券報告書（連結・通期）。会社名を押すと詳細。</p>
    <p class="meta"><button type="button" class="link plain">「${esc(qInput.value)}」を社名で探す</button></p>
  </article>`
  resultsEl.querySelector('.plain')?.addEventListener('click', () => search(qInput.value, false, true))
  const ctx = [`業界グループ: ${title}`, '会社: ' + cols.map((c) => `${c.m.short}（法人番号${c.m.corp_no}${c.r?.sec_code ? '・証券コード' + c.r.sec_code : ''}${c.list.length ? '' : '・' + (c.m.note || '決算データなし')}）`).join('、'),
    ...cols.filter((c) => c.list.length).map((c) => finText(c.m.short, c.list))].join('\n')
  resultsEl.append(aiBox(qInput.value, ctx, false))
  resultsEl.querySelectorAll('button[data-corp]').forEach((b) => b.addEventListener('click', () => {
    const r = rows[byCorp.get(b.dataset.corp)]
    if (r) { qInput.value = r.name; search(r.name) }
  }))
}

// 「プレスリリース」「ニュースリリース」「お知らせ」など、その会社の発表そのものを聞く語
const PRESS_WORDS = /プレスリリース|ニュースリリース|リリース|プレス|発表|お知らせ|press|release/i
let pressSites = null  // data/press_sites.json: corp_no -> { name, url, enabled, note, prtimes }
const loadPressSites = () => (pressSites ??= fetch(DATA + 'press_sites.json').then((r) => r.ok ? r.json() : {}).catch(() => ({})))

function showCompanyTopic(idx, topic, others) {
  const r = rows[idx]
  hits = [idx]
  statusEl.textContent = `${r.name} × 「${topic}」`
  resultsEl.innerHTML = ''
  if (PRESS_WORDS.test(topic) && topic.replace(PRESS_WORDS, '').replace(/[のをが\s一覧最新]/g, '') === '') {
    return showCompanyPress(r, others)
  }
  const q = `${r.name.replace(CORP_WORDS, '')} ${topic}`
  const box = document.createElement('article')
  box.className = 'answer'
  box.innerHTML = `<h2>${esc(r.name)}の「${esc(topic)}」</h2>

    <p class="topic-links">
      <a href="https://www.google.com/search?q=${encodeURIComponent(q)}" target="_blank" rel="noopener">Web検索</a>
      <a href="https://news.google.com/search?q=${encodeURIComponent(q)}&hl=ja&gl=JP&ceid=JP:ja" target="_blank" rel="noopener">ニュース</a>
      <a href="https://prtimes.jp/main/action.php?run=html&page=searchkey&search_word=${encodeURIComponent(r.name + ' ' + topic)}" target="_blank" rel="noopener">プレスリリース</a>
      <a href="https://www.google.com/search?q=${encodeURIComponent(q + ' 統合報告書 OR 有価証券報告書 filetype:pdf')}" target="_blank" rel="noopener">IR資料</a>
    </p>
    <p class="meta"><button type="button" class="link plain">「${esc(qInput.value)}」を社名で探す</button></p>
    ${others ? `<p class="meta">同じ名前の会社が他に${others}社あります。違う会社なら社名と所在地で検索してください。</p>` : ''}`
  resultsEl.appendChild(box)
  detailIndex('financials_construction.parquet').then((fin) => {
    const ctx = [companyText(r), finText(r.name, fin?.get(r.corp_no) || [])].join('\n')
    box.after(aiBox(qInput.value, ctx, true))
  })
  box.querySelector('.plain').addEventListener('click', () => search(qInput.value, false, true))
  const item = resultItem(r)
  resultsEl.appendChild(item)
  item.querySelector('h2 button').click()
}

function renderMore() {
  const frag = document.createDocumentFragment()
  for (const i of hits.slice(shown, shown + PAGE)) frag.appendChild(resultItem(rows[i]))
  resultsEl.appendChild(frag)
  shown = Math.min(shown + PAGE, hits.length)
  moreBtn.hidden = shown >= hits.length
  if (hits.length === 1 && shown === 1) resultsEl.querySelector('.result h2 button')?.click()
}

// ---------- 表示 ----------
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const fmtDate = (d) => d instanceof Date ? d.toISOString().slice(0, 10) : (d ?? '')

function resultItem(r) {
  const el = document.createElement('article')
  el.className = 'result'
  const addr = `${r.pref_name || ''}${r.city_name || ''}${r.street || ''}`
  const chips = []
  if (r.sec_code) chips.push(`<span class="chip strong">上場 ${esc(r.sec_code)}</span>`)
  chips.push(r.official ? '<span class="chip">建設業（EDINET）</span>' : '<span class="chip">建設関連（推定）</span>')
  el.innerHTML = `
    <h2><button type="button">${esc(r.name)}</button></h2>
    <div class="meta">${chips.join('')} ${esc(addr)}<br>法人番号 ${esc(r.corp_no)}${r.furigana ? ' ・ ' + esc(r.furigana) : ''}</div>
    <div class="detail" hidden></div>`
  el.querySelector('h2 button').addEventListener('click', () => toggleDetail(el, r))
  return el
}

async function toggleDetail(el, r) {
  const box = el.querySelector('.detail')
  if (!box.hidden) { box.hidden = true; return }
  box.hidden = false
  if (box.dataset.done) return
  box.dataset.done = '1'
  const addr = `${r.pref_name || ''}${r.city_name || ''}${r.street || ''}`
  const links = [
    [`https://www.houjin-bangou.nta.go.jp/henkorireki-johoto.html?selHouzinNo=${r.corp_no}`, '国税庁 法人番号'],
    [`https://info.gbiz.go.jp/hojin/ichiran?hojinBango=${r.corp_no}`, 'gBizINFO'],
    [`https://www.google.com/maps/search/${encodeURIComponent(addr)}`, '地図'],
    [`https://www.google.com/search?q=${encodeURIComponent(r.name + ' ' + (r.city_name || ''))}`, 'Web検索'],
  ]
  if (r.sec_code) links.push([`https://kabutan.jp/stock/?code=${r.sec_code}`, '株価'])
  box.innerHTML = `
    <dl>
      <dt>法人種別</dt><dd>${esc(KIND[r.kind] || r.kind || '')}</dd>
      <dt>法人番号指定日</dt><dd>${esc(fmtDate(r.assignment_date))}</dd>
      <dt>タグ</dt><dd>${esc((r.segments || '').replace('listed_construction', '上場建設').replace('construction', '建設関連'))}</dd>
    </dl>
    <p>${links.map(([u, t]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${t}</a>`).join('')}</p>
    <div class="sections">読み込み中…</div>`
  const parts = []
  for (const src of DETAIL_SOURCES) {
    const idx = await detailIndex(src.file)
    const list = idx?.get(r.corp_no)
    if (list?.length) parts.push(`<h3>${esc(src.title)}</h3>${src.render(list)}`)
  }
  box.querySelector('.sections').innerHTML = parts.join('') || ''
}

async function detailIndex(file) {
  if (!detailCache.has(file)) {
    detailCache.set(file, readParquet(file).then((list) => {
      const m = new Map()
      for (const x of list) { if (!m.has(x.corp_no)) m.set(x.corp_no, []); m.get(x.corp_no).push(x) }
      return m
    }).catch(() => null))
  }
  return detailCache.get(file)
}

function fmtValue(metric, v) {
  if (v == null) return ''
  if (metric === 'equity_ratio' || metric === 'roe') return (v * 100).toFixed(1) + '%'
  if (metric === 'eps' || metric === 'dps') return v.toLocaleString(undefined, { maximumFractionDigits: 2 }) + '円'
  if (metric === 'employees') return v.toLocaleString() + '人'
  return (v / 1e8).toLocaleString(undefined, { maximumFractionDigits: 1 }) + '億'
}

function renderFinancials(list) {
  const periods = [...new Set(list.map((x) => fmtDate(x.period_end)))].sort().reverse().slice(0, 6)
  const val = new Map(list.map((x) => [x.metric + '|' + fmtDate(x.period_end), x.value]))
  const metrics = METRICS.filter(([m]) => periods.some((p) => val.has(m + '|' + p)))
  return `<div class="table-wrap"><table><thead><tr><th></th>${periods.map((p) => `<th>${p.slice(0, 7)}</th>`).join('')}</tr></thead><tbody>
    ${metrics.map(([m, label]) => `<tr><td>${label}</td>${periods.map((p) => `<td>${fmtValue(m, val.get(m + '|' + p))}</td>`).join('')}</tr>`).join('')}
  </tbody></table></div>`
}

function renderTable(list) {
  const cols = Object.keys(list[0]).filter((c) => !HIDDEN.has(c))
  const cell = (c, v) => c === 'url' && v ? `<a href="${esc(v)}" target="_blank" rel="noopener">開く</a>` : esc(fmtDate(v))
  return `<div class="table-wrap"><table><thead><tr>${cols.map((c) => `<th>${esc(LABELS[c] || c)}</th>`).join('')}</tr></thead><tbody>
    ${list.slice(0, 100).map((x) => `<tr>${cols.map((c) => `<td>${cell(c, x[c])}</td>`).join('')}</tr>`).join('')}
  </tbody></table></div>`
}

// ---------- AIに聞く ----------
let ASK = null  // { url }（data/ask.json。無ければAIは出さない）
fetch('ask.json').then((r) => r.ok ? r.json() : null).then((j) => { if (j?.url) ASK = j }).catch(() => {})

function companyText(r) {
  return `${r.name}（法人番号${r.corp_no}${r.sec_code ? '・証券コード' + r.sec_code : ''}）${r.pref_name || ''}${r.city_name || ''}${r.street || ''}` +
    ` 法人種別:${KIND[r.kind] || r.kind || ''} 指定日:${fmtDate(r.assignment_date)} 分類:${r.official ? '建設業（EDINET）' : '建設関連（商号から推定）'}`
}
function finText(name, list) {
  if (!list.length) return ''
  const periods = [...new Set(list.map((x) => fmtDate(x.period_end)))].sort().slice(-6)
  const lines = periods.map((p) => p.slice(0, 7) + '期: ' + METRICS.map(([m, label]) => {
    const x = list.find((y) => y.metric === m && fmtDate(y.period_end) === p)
    return x ? `${label} ${fmtValue(m, x.value)}` : ''
  }).filter(Boolean).join(' / '))
  return `【${name} 通期決算（EDINET・連結）】\n` + lines.join('\n')
}

function aiBox(q, context, auto) {
  const el = document.createElement('section')
  el.className = 'ai'
  const report = findReports(q)
  if (report.length) {
    el.innerHTML += `<div class="ai-head"><strong>レポート</strong> <span class="meta">これまでに作った深掘りレポート</span></div>
      <ul class="reports">${report.slice(0, 5).map((r) => `<li><a href="#report=${encodeURIComponent(r.id)}">${esc(r.title)}</a> <span class="meta">${esc(r.date || '')}</span></li>`).join('')}</ul>`
  }
  // 課金なし: 自分の Claude（claude.ai）に DB のデータ付きで質問を渡す
  const prompt = claudePrompt(q, context)
  el.innerHTML += `<div class="ai-actions"><a class="ai-go" href="https://claude.ai/new?q=${encodeURIComponent(prompt)}" target="_blank" rel="noopener">Claudeで深掘りする</a>
    <button type="button" class="ai-copy">質問文をコピー</button>
    <p class="meta ai-note">DBのデータを添えて Claude を開きます（追加料金なし）</p></div>`
  const copy = async () => { try { await navigator.clipboard.writeText(prompt); return true } catch { return false } }
  el.querySelector('.ai-copy').addEventListener('click', async (e) => {
    e.target.textContent = (await copy()) ? 'コピーしました。Claudeに貼り付けてください' : 'コピーできませんでした'
  })
  el.querySelector('a.ai-go').addEventListener('click', () => {
    copy().then((ok) => { if (ok) el.querySelector('.ai-note').textContent = '質問をコピーしました。Claudeの入力欄が空なら貼り付けてください' })
  })
  if (ASK) {
    const box = document.createElement('div')
    box.innerHTML = `<div class="ai-head"><strong>AIの回答</strong> <span class="meta">API で回答（1回 約15〜25円）</span></div>
      <div class="ai-body"></div><div class="ai-actions"><button type="button" class="ai-go">AIに聞く</button></div>`
    box.querySelector('.ai-go').addEventListener('click', () => runAsk(box, q, context))
    if (auto && localStorage.getItem('askPassword')) queueMicrotask(() => runAsk(box, q, context))
    el.appendChild(box)
  }
  return el
}

function claudePrompt(q, context) {
  const ctx = context.length > 2000 ? context.slice(0, 2000) + '\n（以下略）' : context
  return `あなたは日本の建設業界に詳しいアナリストです。次の質問に、Webも調べて深掘りして答えてください。結論を先に、見出しと箇条書き、比較は表で。数字には時点を、情報には出典URLを付けてください。\n\n質問: ${q}` +
    (ctx ? `\n\n参考: 建設業DB（国税庁法人番号・EDINET決算）のデータ\n${ctx}` : '')
}

// ---------- レポート（public/reports/。毎日のテーマ収集で増やす） ----------
let REPORTS = []
fetch('reports/index.json').then((r) => r.ok ? r.json() : null).then((j) => { REPORTS = j?.reports || [] }).catch(() => {})
function findReports(q) {
  const t = norm(q).split(' ').filter(Boolean)
  if (!t.length) return []
  return REPORTS.map((r) => {
    const h = norm([r.title, ...(r.keywords || [])].join(' '))
    const flat = norm(q).replace(/ /g, '')
    const kw = (r.keywords || []).map(norm)
    const score = kw.filter((k) => flat.includes(k)).length + t.filter((x) => h.includes(x)).length
    return [score, r]
  }).filter((x) => x[0] >= Math.max(1, Math.min(2, (x[1].keywords || []).length))).sort((a, b) => b[0] - a[0]).map((x) => x[1])
}
async function showReport(id) {
  const r = REPORTS.find((x) => x.id === id) || { id, title: id }
  app.classList.remove('home')
  hits = []; moreBtn.hidden = true
  statusEl.textContent = 'レポート'
  const res = await fetch(`reports/${encodeURIComponent(id)}.md`)
  const text = res.ok ? await res.text() : '見つかりませんでした。'
  resultsEl.innerHTML = `<article class="answer ai-body"><p class="meta">${esc(r.date || '')}</p>${md(text)}</article>`
}
window.addEventListener('hashchange', () => { const m = location.hash.match(/^#report=(.+)$/); if (m) showReport(decodeURIComponent(m[1])) })

async function runAsk(el, q, context) {
  const body = el.querySelector('.ai-body'), actions = el.querySelector('.ai-actions')
  let pw = localStorage.getItem('askPassword')
  if (!pw) {
    actions.innerHTML = `<form class="ai-pw"><input type="password" placeholder="合言葉" aria-label="合言葉"><button>使う</button></form>`
    actions.querySelector('form').addEventListener('submit', (e) => {
      e.preventDefault()
      const v = actions.querySelector('input').value.trim()
      if (v) { localStorage.setItem('askPassword', v); runAsk(el, q, context) }
    })
    actions.querySelector('input').focus()
    return
  }
  actions.innerHTML = '<span class="meta ai-status">考えています…</span>'
  const status = actions.querySelector('.ai-status')
  let text = '', sources = []
  try {
    const res = await fetch(ASK.url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Ask-Password': pw }, body: JSON.stringify({ q, context }) })
    if (res.status === 401) { localStorage.removeItem('askPassword'); actions.innerHTML = '<span class="meta">合言葉が違います。</span> <button type="button" class="ai-go">もう一度</button>'; actions.querySelector('.ai-go').onclick = () => runAsk(el, q, context); return }
    if (!res.ok || !res.body) throw new Error(`${res.status}`)
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
    let buf = ''
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buf += value
      let nl
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl); buf = buf.slice(nl + 1)
        if (!line) continue
        const ev = JSON.parse(line)
        if (ev.t === 'text') { text += ev.v; body.innerHTML = md(text); status.textContent = '書いています…' }
        else if (ev.t === 'status') status.textContent = ev.v
        else if (ev.t === 'sources') sources = ev.v
        else if (ev.t === 'error') throw new Error(ev.v)
        else if (ev.t === 'done') {
          const yen = Math.round((ev.v.input_tokens * 4 + ev.v.output_tokens * 20) / 1e6 * 155 + ev.v.web_searches * 0.01 * 155)
          status.textContent = `完了（Web検索 ${ev.v.web_searches}回・約${yen}円）`
        }
      }
    }
    if (sources.length) body.insertAdjacentHTML('beforeend', `<h4>出典</h4><ol class="sources">${sources.map((s) => `<li><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a></li>`).join('')}</ol>`)
  } catch (e) {
    status.textContent = 'AIの回答に失敗しました: ' + e.message
  }
}

// 最小限の Markdown（見出し・箇条書き・表・太字・リンク）。先に HTML をエスケープする
function md(src) {
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
  const out = [], lines = src.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i]
    if (/^\s*\|.*\|\s*$/.test(l)) {
      const tbl = []
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) tbl.push(lines[i++])
      i--
      const cells = (x) => x.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
      const rowsT = tbl.filter((x) => !/^\s*\|[\s:|-]+\|\s*$/.test(x)).map(cells)
      out.push(`<div class="table-wrap"><table>${rowsT.map((r, k) => `<tr>${r.map((c) => k ? `<td>${inline(c)}</td>` : `<th>${inline(c)}</th>`).join('')}</tr>`).join('')}</table></div>`)
    } else if (/^#{1,4} /.test(l)) {
      const n = Math.min(l.match(/^#+/)[0].length + 2, 5)
      out.push(`<h${n}>${inline(l.replace(/^#+ /, ''))}</h${n}>`)
    } else if (/^\s*([-*]|\d+\.) /.test(l)) {
      const items = []
      while (i < lines.length && /^\s*([-*]|\d+\.) /.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.) /, ''))
      i--
      out.push(`<ul>${items.map((x) => `<li>${inline(x)}</li>`).join('')}</ul>`)
    } else if (l.trim()) out.push(`<p>${inline(l)}</p>`)
  }
  return out.join('')
}

// ---------- イベント ----------
$('search').addEventListener('submit', (e) => { e.preventDefault(); qInput.blur(); search(qInput.value) })
document.querySelectorAll('.examples button').forEach((b) => b.addEventListener('click', () => { qInput.value = b.textContent; search(b.textContent) }))
moreBtn.addEventListener('click', renderMore)
window.addEventListener('popstate', () => {
  const q = new URLSearchParams(location.search).get('q') || ''
  qInput.value = q
  search(q, false)
})
load().catch((e) => { statusEl.textContent = '読み込みに失敗しました: ' + e.message; console.error(e) })

// ---------- ニュース（public/data/news.parquet。scripts/news.py が1日3回更新） ----------
// 質問の中のテーマ語・会社の別名・残りの語で見出しを絞る。テーマは scripts/news_themes.json の id
const NEWS_THEMES = [
  ['super_general', 'スーパーゼネコン', ['スーパーゼネコン', 'スーゼネ', 'スパゼネ', '大手ゼネコン', '5大ゼネコン', '五大ゼネコン']],
  ['general', 'ゼネコン', ['準大手', '中堅ゼネコン', 'ゼネコン', 'マリコン']],
  ['house_maker', 'ハウスメーカー・住宅', ['ハウスメーカー', '住宅メーカー', 'ハウメ']],
  ['subcon', 'サブコン・設備', ['サブコン', '設備工事', '設備会社']],
  ['plant', 'プラント', ['プラント', 'エンジニアリング会社']],
  ['koumuten', '工務店・地域建設業', ['工務店', '地場ゼネコン', '地域建設業']],
  ['shokunin', '職人・担い手', ['職人', '担い手', '人手不足', '人材不足', '一人親方', '技能者', '技能労働者', '外国人材', '働き方改革', '2024年問題']],
  ['ai', 'AI・ロボット', ['フィジカルAI', '生成AI', 'AI', '人工知能', 'ロボット', 'ドローン', '自動化']],
  ['it_dx', 'IT・DX', ['DX', 'IT', 'デジタル', 'BIM', 'CIM', 'ICT']],
  ['overseas', '海外', ['海外', '世界', '外国', '米国', 'アメリカ', 'グローバル']],
  ['bankruptcy', '倒産', ['倒産', '破産', '民事再生', '経営破綻']],
  ['public_works', '公共工事・入札', ['公共工事', '入札', '落札', '発注']],
  ['safety', '事故・安全', ['事故', '労災', '労働災害', '安全']],
  ['environment', '脱炭素・環境', ['脱炭素', 'カーボンニュートラル', 'カーボン', 'ZEB', 'ZEH', 'GX', '環境']],
  ['policy', '制度・行政', ['建設業法', '国交省', '国土交通省', '制度', '法改正']],
  ['orders_results', '受注・業績', ['受注', '業績', 'M&A', '買収']],
].map(([id, name, words]) => ({ id, name, words: words.map(norm).sort((a, b) => b.length - a.length) }))
const NEWS_FILLER = /ニュース|最新|動向|トレンド|取リ組ミ|取組ミ?|ニツイテ|ニ関スル|関連|情報|記事|教エテ|知リタイ|トハ|ドウナッテル|状況|事例|最近|比較|クラベ|一覧|ランキング|決算|業績比較/g
const newsEl = (() => { const el = document.createElement('section'); el.id = 'news'; el.hidden = true; moreBtn.after(el); return el })()
let newsRows = null
let newsToken = 0
const loadNews = () => (newsRows ??= readParquet('news.parquet').then((list) => list.map((x) => ({ ...x, h: norm(x.title) }))).catch(() => []))

async function showNews(raw) {
  const my = ++newsToken
  newsEl.hidden = true
  newsEl.innerHTML = ''
  let flat = normQuery(raw).replace(/ /g, '')
  if (!flat) return
  const themes = [], said = []  // said: 質問に出てきたテーマ語（見出しに含むものを上に出す）
  for (const t of NEWS_THEMES) {
    const ws = t.words.filter((x) => flat.includes(x))
    if (!ws.length) continue
    themes.push(t)
    for (const w of ws) { said.push(w); flat = flat.split(w).join(' ') }
  }
  const corps = []
  for (const [a, corp] of aliasIndex) if (a.length >= 2 && flat.includes(a)) { corps.push([a, corp]); flat = flat.split(a).join(' ') }
  const tokens = flat.replace(NEWS_FILLER, ' ').split(/[ ノハガヲニトデモヤ、。・]+/).filter((t) => t.length >= 2)
  if (!themes.length && !corps.length && !tokens.length) return
  const list = await loadNews()
  if (my !== newsToken || !list.length) return
  const hit = list.filter((x) => {
    if (themes.length && !themes.every((t) => (x.themes || '').split(',').includes(t.id))) return false
    if (corps.length && !corps.some(([a, c]) => (x.corp_nos || '').includes(c) || x.h.includes(a))) return false
    return tokens.every((t) => x.h.includes(t))
  })
  if (!hit.length) return
  if (said.length) {
    // 並びは日付の新しい順のまま、質問のテーマ語（長い語ほど優先。例: フィジカルAI > AI）を見出しに含むものを先に
    const top = (x) => Math.max(0, ...said.filter((w) => x.h.includes(w)).map((w) => w.length))
    hit.sort((a, b) => top(b) - top(a))
  }
  const label = [...themes.map((t) => t.name), ...corps.map(([a]) => a), ...tokens].join(' × ')
  const themeName = Object.fromEntries(NEWS_THEMES.map((t) => [t.id, t.name]))
  let n = 0
  const item = (x) => `<li><span class="meta">${esc(fmtDate(x.date))} ${esc(x.media)}</span>
    <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>
    ${(x.themes || '').split(',').filter((t) => themeName[t]).map((t) => `<span class="chip">${esc(themeName[t])}</span>`).join('')}</li>`
  newsEl.innerHTML = `<div class="ai-head"><strong>関連ニュース</strong> <span class="meta">${esc(label)}：${hit.length.toLocaleString()}件${said.length ? '（質問の語を含む見出しが先、あとは新しい順）' : '（新しい順）'}</span></div>
    <ul class="news-list"></ul><button type="button" class="news-more link">もっと見る</button>
    <p class="meta">業界紙・官公庁・海外媒体の見出しとリンクです（本文は各媒体のサイトで）。</p>`
  const ul = newsEl.querySelector('ul'), more = newsEl.querySelector('.news-more')
  const page = () => { ul.insertAdjacentHTML('beforeend', hit.slice(n, n + 20).map(item).join('')); n += 20; more.hidden = n >= hit.length }
  more.addEventListener('click', page)
  page()
  newsEl.hidden = false
}


// 「積水ハウス プレスリリース」: DB に入っているその会社のプレスリリースを新しい順に出し、
// 入っていなければ理由と、会社の公式ページ・PR TIMES の会社ページへのリンクを出す
async function showCompanyPress(r, others) {
  const [ev, sites] = await Promise.all([detailIndex('event_construction.parquet'), loadPressSites()])
  const list = (ev?.get(r.corp_no) || []).slice().sort((a, b) => String(b.occurred_on).localeCompare(String(a.occurred_on)))
  const site = sites[r.corp_no] || {}
  const short = r.name.replace(CORP_WORDS, '')
  const links = [
    site.url ? `<a href="${esc(site.url)}" target="_blank" rel="noopener">${esc(short)}の公式ニュースリリース</a>` : '',
    `<a href="${esc(site.prtimes || 'https://prtimes.jp/main/action.php?run=html&page=searchkey&search_word=' + encodeURIComponent(r.name))}" target="_blank" rel="noopener">PR TIMES${site.prtimes ? 'の' + esc(short) + 'のページ' : 'で「' + esc(r.name) + '」を探す'}</a>`,
  ].filter(Boolean).join('')
  let note = ''
  if (!list.length) {
    note = site.enabled === false
      ? `この会社の公式サイトは自動収集を受け付けていないため（${esc(site.note || '')}）、このDBには PR TIMES で配信された分だけが入ります。まだ1件もありません。`
      : site.url ? 'このDBにはまだ入っていません（毎朝6:30に更新）。' : 'この会社は公式サイトのプレスリリースをまだ収集対象にしていません。PR TIMES で配信されたものは毎日入ります。'
  } else if (site.enabled === false) {
    note = `公式サイトは自動収集を受け付けていないため、PR TIMES で配信された分だけです（${esc(site.note || '')}）。`
  }
  const SRC = { '自社サイト': '公式', 'PR TIMES': 'PR TIMES' }
  const box = document.createElement('article')
  box.className = 'answer'
  box.innerHTML = `<h2>${esc(r.name)}のプレスリリース${list.length ? `（${list.length}件）` : ''}</h2>
    ${note ? `<p class="meta">${note}</p>` : ''}
    ${list.length ? `<ul class="press-list">${list.slice(0, 100).map((x) => `<li><span class="meta">${esc(fmtDate(x.occurred_on))}</span>
      ${x.event_type && x.event_type !== 'プレスリリース' ? `<span class="chip">${esc(x.event_type)}</span>` : ''}
      <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>
      <span class="meta">${esc(SRC[x.publisher] || x.publisher || '')}</span></li>`).join('')}</ul>
      ${list.length > 100 ? `<p class="meta">新しい100件を表示（全${list.length}件）</p>` : ''}` : ''}
    <p class="topic-links">${links}</p>
    <p class="meta"><button type="button" class="link plain">「${esc(qInput.value)}」を社名で探す</button></p>
    ${others ? `<p class="meta">同じ名前の会社が他に${others}社あります。違う会社なら社名と所在地で検索してください。</p>` : ''}`
  resultsEl.appendChild(box)
  box.querySelector('.plain').addEventListener('click', () => search(qInput.value, false, true))
}
