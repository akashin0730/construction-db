// 建設業DB 検索画面。データは public/data/ の Parquet をブラウザで読み、すべて手元で検索する（サーバー不要）。
import { parquetReadObjects, compressors } from './vendor/hyparquet.min.js'

const DATA = 'data/'
const PAGE = 30

// 会社を開いたときに出す関連データ。corp_no 列を持つ Parquet を public/data/ に置き、ここに1行足せば画面に出る。
// ファイルがまだ無いものは黙って飛ばす（別の作業でデータが増えても画面を壊さない）。
const DETAIL_SOURCES = [
  { file: 'financials_construction.parquet', title: '決算（通期・EDINET）', render: renderFinancials },
  { file: 'license_construction.parquet', title: '建設業許可', render: renderTable },
  { file: 'event_construction.parquet', title: 'ニュース・出来事', render: renderTable },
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

async function load() {
  const t0 = performance.now()
  fetch(DATA + 'stats.json').then((r) => r.ok ? r.json() : null).then(showStats).catch(() => {})
  rows = await readParquet('companies_construction.parquet')
  hay = rows.map((r) => norm([r.name, r.furigana, (r.pref_name || '') + (r.city_name || '') + (r.street || ''),
    r.corp_no, r.sec_code].join(' ')))
  statusEl.textContent = `${rows.length.toLocaleString()}社から検索できます`
  console.info(`loaded ${rows.length} rows in ${Math.round(performance.now() - t0)}ms`)
  const q = new URLSearchParams(location.search).get('q')
  if (q) { qInput.value = q; search(q, false) }
}

function showStats(s) {
  if (!s) return
  const d = (s.built_at || '').slice(0, 10)
  $('stats').textContent = `全法人 ${s.companies_total?.toLocaleString()}社のうち建設関連を表示・上場決算 ${s.financial_rows?.toLocaleString()}行・データ更新 ${d}`
}

// ---------- 検索 ----------
function search(raw, push = true) {
  const q = normQuery(raw).trim()
  if (push) history.pushState(null, '', q ? `?q=${encodeURIComponent(raw.trim())}` : './')
  app.classList.toggle('home', !q)
  resultsEl.innerHTML = ''
  moreBtn.hidden = true
  if (!q) { statusEl.textContent = `${rows.length.toLocaleString()}社から検索できます`; return }
  const t0 = performance.now()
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

// ---------- イベント ----------
$('search').addEventListener('submit', (e) => { e.preventDefault(); if (rows.length) search(qInput.value) })
moreBtn.addEventListener('click', renderMore)
window.addEventListener('popstate', () => {
  const q = new URLSearchParams(location.search).get('q') || ''
  qInput.value = q
  search(q, false)
})
load().catch((e) => { statusEl.textContent = '読み込みに失敗しました: ' + e.message; console.error(e) })
