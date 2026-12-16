// ウォッチリスト: 気になる会社・キーワード・地域を登録して、その新着（決算・落札・人事・処分・発表・ニュース・物件・廃業）だけを並べる。
// サーバーなし。登録内容はこのブラウザ（localStorage）に保存し、書き出し/読み込み・別の端末へのリンク・通知用の保存ができる。
// 新着の作り方は scripts/watch.py（毎朝の通知が使う）と揃えている。片方を変えたらもう片方も変えること。

const KEY = 'cdb_watch'            // { version, updated, items: [...] }
const SEEN = 'cdb_watch_seen'      // { at: ISO時刻, keys: [...] } 前回この画面を開いたときに見えていた新着のキー
const NEWS_NOW = 'cdb_watch_new'   // sessionStorage: 今回の「新」の印（同じタブで開き直しても消さない）
const REPO_FILE = 'https://github.com/akashin0730/construction-db/edit/main/public/watchlist.json'
export const KINDS = ['決算', '落札', '人事', '処分', '発表', 'ニュース', '物件', '廃業']
const KIND_COLOR = { 決算: '#047857', 落札: '#b45309', 人事: '#6a4ce2', 処分: '#b91c1c', 発表: '#1d4ed8', ニュース: '#0891b2', 物件: '#f47230', 廃業: '#64748b' }
const DAYS = [7, 30, 90]

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const toKata = (s) => s.replace(/[ぁ-ゖ]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0x60))
const norm = (s) => toKata(String(s || '').normalize('NFKC').toLowerCase())
const d10 = (d) => d instanceof Date ? d.toISOString().slice(0, 10) : String(d ?? '').slice(0, 10)
const oku = (v) => v == null ? '' : Math.abs(v) >= 1e8 ? `${(v / 1e8).toLocaleString(undefined, { maximumFractionDigits: 1 })}億円` : `${Math.round(v / 1e4).toLocaleString()}万円`
const WD = '日月火水木金土'
const dayLabel = (iso) => { const [y, m, d] = iso.split('-').map(Number); return `${m}月${d}日（${WD[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]}）` }
const today = () => new Date(Date.now() + 9 * 3600e3).toISOString().slice(0, 10)  // 日本の日付
const addDays = (iso, n) => new Date(Date.parse(iso + 'T00:00:00Z') + n * 864e5).toISOString().slice(0, 10)

// ---------- 登録内容 ----------
export const itemId = (x) => x.type === 'company' ? 'c:' + x.corp_no : x.type === 'keyword' ? 'k:' + norm(x.q) : 'r:' + x.pref + '|' + (x.city || '')
export const itemLabel = (x) => x.type === 'company' ? (x.name || x.corp_no) : x.type === 'keyword' ? `「${x.q}」` : (x.pref || '') + (x.city || '')
const clean = (items) => {
  const seen = new Set(), out = []
  for (const x of items || []) {
    if (!x || !['company', 'keyword', 'region'].includes(x.type)) continue
    if (x.type === 'company' && !/^\d{13}$/.test(String(x.corp_no || ''))) continue
    if (x.type === 'keyword' && !String(x.q || '').trim()) continue
    if (x.type === 'region' && !x.pref) continue
    const y = x.type === 'company' ? { type: 'company', corp_no: String(x.corp_no), name: x.name || '' }
      : x.type === 'keyword' ? { type: 'keyword', q: String(x.q).trim() } : { type: 'region', pref: x.pref, ...(x.city ? { city: x.city } : {}) }
    if (!seen.has(itemId(y))) { seen.add(itemId(y)); out.push(y) }
  }
  return out
}
let list = null
function read() {
  try { const j = JSON.parse(localStorage.getItem(KEY) || 'null'); if (j) return clean(j.items) } catch {}
  return null
}
export function items() { return (list ??= read() || []) }
function save(next) {
  list = clean(next)
  localStorage.setItem(KEY, JSON.stringify(doc()))
  listeners.forEach((f) => f())
}
const doc = () => ({ version: 1, updated: today(), items: items() })
const listeners = new Set()
export const onChange = (f) => listeners.add(f)
export const isWatched = (x) => items().some((y) => itemId(y) === itemId(x))
export function toggle(x) { isWatched(x) ? save(items().filter((y) => itemId(y) !== itemId(x))) : save([...items(), x]) }
export const add = (xs) => save([...items(), ...xs])

// このブラウザで初めて開いたとき: リポジトリの public/watchlist.json（通知に載せている内容）を初期値にする
export async function init(V) {
  const share = new URLSearchParams(location.search).get('watchlist')
  if (share) {
    try {
      const j = JSON.parse(decodeURIComponent(escape(atob(share.replace(/-/g, '+').replace(/_/g, '/')))))
      const inc = clean(j.items || j)
      if (inc.length) save([...items(), ...inc])
    } catch (e) { console.warn('watchlist link', e) }
    const u = new URL(location.href); u.searchParams.delete('watchlist'); history.replaceState(null, '', u.pathname + u.search.replace(/=(?=&|$)/g, ''))
  }
  if (read() === null) {
    const j = await fetch(`watchlist.json?v=${V}`).then((r) => r.ok ? r.json() : null).catch(() => null)
    list = clean(j?.items || [])
    if (list.length) localStorage.setItem(KEY, JSON.stringify(doc()))
  }
  listeners.forEach((f) => f())
}

// ---------- 新着を作る（scripts/watch.py と同じ規則） ----------
const cache = new Map()
function byCorpIndex(ctx, file, field = 'corp_no') {
  const k = file + '#' + field
  if (!cache.has(k)) cache.set(k, ctx.readParquet(file).then((rows) => {
    const m = new Map()
    for (const r of rows) { const c = r[field]; if (!c) continue; if (!m.has(c)) m.set(c, []); m.get(c).push(r) }
    return { rows, m }
  }).catch(() => ({ rows: [], m: new Map() })))
  return cache.get(k)
}
const tenders = (ctx) => (cache.get('tenders') ?? cache.set('tenders', byCorpIndex(ctx, 'tender_construction.parquet', 'tender_id')).get('tenders'))
const tDate = (t) => d10(t.contract_date || t.bid_date)

async function companyEvents(ctx, corp, since) {
  const out = []
  const pick = async (file, field) => ((await byCorpIndex(ctx, file)).m.get(corp) || []).filter((r) => d10(r[field]) >= since)
  // 決算: 提出日ごとに売上高・営業利益と前の期からの増減
  for (const [file, fixed] of [['financials_construction.parquet', 'FY'], ['financials_interim_construction.parquet', null]]) {
    const all = ((await byCorpIndex(ctx, file)).m.get(corp) || []).filter((r) => r.metric === 'revenue' || r.metric === 'operating_income')
    const series = new Map()
    for (const r of all) { const k = (fixed || r.period_type) + '|' + r.metric; if (!series.has(k)) series.set(k, []); series.get(k).push(r) }
    const prev = new Map()
    for (const xs of series.values()) { xs.sort((a, b) => d10(a.period_end).localeCompare(d10(b.period_end))); xs.forEach((r, i) => prev.set(r, xs[i - 1]?.value)) }
    const docs = new Map()
    for (const r of all) {
      if (d10(r.filed_on) < since) continue
      const k = r.doc_id + '|' + d10(r.period_end)
      if (!docs.has(k)) docs.set(k, { pt: fixed || r.period_type, end: d10(r.period_end), filed: d10(r.filed_on), m: {} })
      const o = docs.get(k); o.m[r.metric] = [Number(r.value), prev.get(r)]; if (d10(r.filed_on) > o.filed) o.filed = d10(r.filed_on)
    }
    for (const o of docs.values()) {
      const name = { FY: '通期', P6: '中間期', P3: '第1四半期', P9: '第3四半期' }[o.pt] || '途中'
      const parts = [['revenue', '売上高'], ['operating_income', '営業利益']].filter(([m]) => o.m[m]).map(([m, lab]) => {
        const [v, v0] = o.m[m]
        return `${lab} ${oku(v)}${v0 > 0 ? `（前年比${v / v0 - 1 >= 0 ? '+' : ''}${((v / v0 - 1) * 100).toFixed(1)}%）` : ''}`
      })
      out.push({ kind: '決算', date: o.filed, title: `${o.end.slice(0, 7)}期 ${name}の決算${parts.length ? ': ' + parts.join('・') : ''}`, url: null, ask: `${ctx.qName(corp)}の決算` })
    }
  }
  const T = await tenders(ctx)
  for (const b of ((await byCorpIndex(ctx, 'bidder_construction.parquet')).m.get(corp) || [])) {
    if (!b.won) continue
    const t = T.m.get(b.tender_id)?.[0]
    if (!t || tDate(t) < since) continue
    out.push({ kind: '落札', date: tDate(t), title: `${t.title}（${t.office || ''}${b.amount ? '・' + oku(Number(b.amount)) : ''}）`, url: t.source_url })
  }
  const jinji = new Map()
  for (const r of await pick('jinji_construction.parquet', 'announced_on')) {
    const k = d10(r.announced_on) + '|' + r.url
    if (!jinji.has(k)) jinji.set(k, { kind: '人事', date: d10(r.announced_on), t: r.doc_title, url: r.url, n: 0 })
    jinji.get(k).n++
  }
  for (const j of jinji.values()) out.push({ kind: '人事', date: j.date, title: `${j.t}（${j.n}人）`, url: j.url, ask: `${ctx.qName(corp)}の人事異動` })
  for (const r of await pick('sanction_construction.parquet', 'date')) out.push({ kind: '処分', date: d10(r.date), title: `${r.agency || ''} ${r.kind || ''}: ${r.action || ''}`, url: null, ask: `${ctx.qName(corp)}の処分` })
  for (const r of await pick('event_construction.parquet', 'occurred_on')) out.push({ kind: '発表', date: d10(r.occurred_on), title: r.title, url: r.url })
  for (const r of await pick('news_construction.parquet', 'occurred_on')) out.push({ kind: 'ニュース', date: d10(r.occurred_on), title: r.title, src: r.publisher, url: r.url })
  for (const r of await pick('project_party_construction.parquet', 'date')) out.push({ kind: '物件', date: d10(r.date), title: `${r.project_name}（${r.role}・${r.stage || ''}）`, url: r.source_url })
  for (const r of await pick('closure_construction.parquet', 'date')) out.push({ kind: '廃業', date: d10(r.date), title: `登記の閉鎖: ${r.cause}${r.successor_name ? `（承継: ${r.successor_name}）` : ''}`, url: r.source_url })
  return out
}

async function keywordEvents(ctx, q, since) {
  const n = norm(q), out = []
  if (!n) return out
  const hit = (s) => norm(s).includes(n)
  for (const r of await ctx.loadNews()) if (d10(r.date) >= since && hit(r.title)) out.push({ kind: 'ニュース', date: d10(r.date), title: r.title, src: r.media, url: r.url })
  for (const r of (await byCorpIndex(ctx, 'event_construction.parquet')).rows) if (d10(r.occurred_on) >= since && hit(r.title)) out.push({ kind: '発表', date: d10(r.occurred_on), title: r.title, url: r.url, corp: r.corp_no })
  for (const r of await ctx.loadProjects()) if (d10(r.date) >= since && hit(r.name)) out.push({ kind: '物件', date: d10(r.date), title: `${r.name}（${r.stage || ''}）`, url: r.source_url })
  for (const t of (await tenders(ctx)).rows) if (tDate(t) >= since && hit(t.title)) out.push({ kind: '落札', date: tDate(t), title: `${t.title}（${t.winner || ''}）`, url: t.source_url, corp: t.winner_corp_no })
  return out
}

async function regionEvents(ctx, pref, city, since) {
  const out = [], c = city || ''
  for (const r of await ctx.loadProjects()) if (r.pref === pref && (r.city || '').includes(c) && d10(r.date) >= since) out.push({ kind: '物件', date: d10(r.date), title: `${r.name}（${r.city || ''}・${r.stage || ''}）`, url: r.source_url })
  for (const t of (await tenders(ctx)).rows) if (t.pref === pref && (t.place || '').includes(c) && tDate(t) >= since) out.push({ kind: '落札', date: tDate(t), title: `${t.title}（${t.winner || ''}${t.contract_amount ? '・' + oku(Number(t.contract_amount)) : ''}）`, url: t.source_url, corp: t.winner_corp_no })
  for (const r of (await byCorpIndex(ctx, 'sanction_construction.parquet')).rows) {
    const a = r.address || ''
    if (a.startsWith(pref) && a.includes(c) && d10(r.date) >= since) out.push({ kind: '処分', date: d10(r.date), title: `${r.name}: ${r.action || ''}（${r.agency || ''}）`, url: null, corp: r.corp_no })
  }
  const byDay = new Map()
  for (const r of await ctx.loadClosures()) if (r.pref_name === pref && (r.city_name || '').includes(c) && d10(r.date) >= since) byDay.set(d10(r.date), (byDay.get(d10(r.date)) || 0) + 1)
  for (const [d, n] of byDay) out.push({ kind: '廃業', date: d, title: `${pref}${c}で廃業・解散など ${n}社（登記の閉鎖）`, url: null, ask: `${pref}${c}の廃業` })
  return out
}

const rowKey = (e) => e.kind + '|' + e.date + '|' + (e.url || e.title)  // 画面の1行（同じ記事は対象が違っても1行）
// すべてのウォッチ対象の新着（since 以降）。キーは既読の判定に使う
export async function events(ctx, since) {
  const out = []
  await Promise.all(items().map(async (x) => {
    const es = x.type === 'company' ? await companyEvents(ctx, x.corp_no, since)
      : x.type === 'keyword' ? await keywordEvents(ctx, x.q, since) : await regionEvents(ctx, x.pref, x.city, since)
    for (const e of es) out.push({ ...e, watch: itemId(x), label: itemLabel(x), wtype: x.type, key: itemId(x) + '|' + e.kind + '|' + e.date + '|' + (e.url || e.title) })
  }))
  const uniq = new Map(out.map((e) => [e.key, e]))
  return [...uniq.values()].sort((a, b) => b.date.localeCompare(a.date) || KINDS.indexOf(a.kind) - KINDS.indexOf(b.kind))
}

// ---------- 既読（前回この画面を開いてから増えたもの） ----------
function seenState() { try { return JSON.parse(localStorage.getItem(SEEN) || 'null') } catch { return null } }
export async function unseenCount(ctx) {
  if (!items().length) return 0
  const s = seenState()
  if (!s) return 0
  const seen = new Set(s.keys), base = new Set(s.items || [])
  return new Set((await events(ctx, addDays(today(), -90))).filter((e) => base.has(e.watch) && !seen.has(e.key)).map(rowKey)).size
}
// 画面を開いたとき: 前回の既読と比べて「新」を決め、今見えているものを既読にする。
// 前回より後に足したウォッチ対象は、最初は印を付けない（過去の分が全部「新」になってしまうため）
function markSeen(evs) {
  const s = seenState()
  let sess = null
  try { sess = JSON.parse(sessionStorage.getItem(NEWS_NOW) || 'null') } catch {}
  if (!sess) {
    const seen = new Set(s?.keys || []), base = new Set(s?.items || [])
    sess = { prevAt: s?.at || null, keys: s ? evs.filter((e) => base.has(e.watch) && !seen.has(e.key)).map((e) => e.key) : [] }
    sessionStorage.setItem(NEWS_NOW, JSON.stringify(sess))
  }
  localStorage.setItem(SEEN, JSON.stringify({ at: new Date().toISOString(), items: items().map(itemId), keys: evs.map((e) => e.key).slice(0, 8000) }))
  return { fresh: new Set(sess.keys), prevAt: sess.prevAt }
}

// ---------- 画面 ----------
const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.5l2.6 5.3 5.9.9-4.3 4.1 1 5.8L12 16.9l-5.2 2.7 1-5.8-4.3-4.1 5.9-.9z"/></svg>'
export const starIcon = STAR

export function watchButton(x, small = false) {
  const on = isWatched(x)
  return `<button type="button" class="wbtn${on ? ' on' : ''}${small ? ' small' : ''}" data-watch='${esc(JSON.stringify(x))}' aria-pressed="${on}">${STAR}<span>${on ? 'ウォッチ中' : 'ウォッチする'}</span></button>`
}
export function bindWatchButtons(root) {
  root.querySelectorAll('.wbtn[data-watch]').forEach((b) => {
    if (b._bound) return
    b._bound = true
    b.addEventListener('click', () => {
      const x = JSON.parse(b.dataset.watch)
      toggle(x)
      const on = isWatched(x)
      b.classList.toggle('on', on); b.setAttribute('aria-pressed', String(on)); b.querySelector('span').textContent = on ? 'ウォッチ中' : 'ウォッチする'
    })
  })
}

const QUICK = [
  { label: 'スーパーゼネコン5社', items: (ctx) => ctx.categoryMembers('super_general') },
  { label: 'フィジカルAI', items: () => [{ type: 'keyword', q: 'フィジカルAI' }] },
  { label: '人手不足', items: () => [{ type: 'keyword', q: '人手不足' }] },
  { label: '東京都', items: () => [{ type: 'region', pref: '東京都' }] },
]

const ago = (iso) => {
  if (!iso) return ''
  const t = new Date(iso), j = new Date(t.getTime() + 9 * 3600e3)
  return `${j.getUTCMonth() + 1}/${j.getUTCDate()} ${j.getUTCHours()}:${String(j.getUTCMinutes()).padStart(2, '0')}`
}

export async function renderWatch(el, ctx) {
  const st = { days: 30, kind: null, watch: null, onlyNew: false }
  el.innerHTML = `<article class="answer watch">
    <p class="eyebrow">ウォッチリスト</p>
    <h2>気になる会社・キーワード・地域の新着<span class="meta w-since"></span></h2>
    <form class="w-add" autocomplete="off"><input type="search" placeholder="会社名・キーワード・都道府県や市区町村を入れて追加" aria-label="ウォッチに追加する会社・キーワード・地域"><ul class="w-sugg" role="listbox" hidden></ul></form>
    <div class="w-items"></div>
    <div class="w-bar"></div>
    <div class="w-feed"><p class="meta">読み込み中…</p></div>
    <details class="w-io"><summary>書き出し・読み込み・別の端末・毎朝の通知</summary>
      <p class="meta">登録内容はこのブラウザだけに保存しています。別の端末やブラウザで使うとき、毎朝の通知にも載せたいときは下から。</p>
      <p class="w-io-btns">
        <button type="button" data-io="export">ファイルに書き出す</button>
        <label class="w-file">ファイルから読み込む<input type="file" accept="application/json,.json" hidden></label>
        <button type="button" data-io="link">別の端末で開くリンクをコピー</button>
        <button type="button" data-io="notify">毎朝の通知にも載せる</button>
      </p>
      <p class="meta w-io-note" aria-live="polite"></p>
    </details>
  </article>`
  const $ = (s) => el.querySelector(s)
  const input = $('.w-add input'), sugg = $('.w-sugg'), note = $('.w-io-note')

  // 追加の候補: 会社（社名・別名）・地域（都道府県・市区町村）・キーワード
  let places = null
  const placeList = () => (places ??= (() => {
    const s = new Set(), { rows } = ctx.getRows()
    for (const r of rows) if (r.pref_name && r.city_name) s.add(r.pref_name + '|' + r.city_name)
    return [...ctx.prefectures.map((p) => ({ pref: p })), ...[...s].map((x) => ({ pref: x.split('|')[0], city: x.split('|')[1] }))]
  })())
  const suggest = () => {
    const v = input.value.trim(), n = norm(v).replace(/株式会社|\(株\)|㈱/g, '')
    if (!n) { sugg.hidden = true; return }
    const cands = []
    // 地域は名前がぴったりなら会社より先に出す（「港区」で港区という社名の会社より地域の港区）
    const regs = placeList().filter((p) => norm(p.city || p.pref).startsWith(n) || norm(p.pref + (p.city || '')).startsWith(n)).slice(0, 4).map((p) => ({ type: 'region', ...p }))
    const exact = regs.filter((r) => norm(r.city || r.pref) === n || norm(r.pref + (r.city || '')) === n)
    cands.push(...exact)
    for (const c of ctx.findCompanies(v, 6)) cands.push({ type: 'company', corp_no: c.corp_no, name: c.name, sub: c.sub })
    cands.push(...regs.filter((r) => !exact.includes(r)))
    cands.push({ type: 'keyword', q: v })
    sugg.innerHTML = cands.map((c, i) => `<li><button type="button" data-i="${i}"${isWatched(c) ? ' disabled' : ''}><span class="w-t">${c.type === 'company' ? '会社' : c.type === 'region' ? '地域' : 'キーワード'}</span>${esc(itemLabel(c))}${c.sub ? `<small>${esc(c.sub)}</small>` : ''}${isWatched(c) ? '<small>登録済み</small>' : ''}</button></li>`).join('')
    sugg.hidden = false
    sugg.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => { const { sub, ...x } = cands[b.dataset.i]; add([x]); input.value = ''; sugg.hidden = true; refresh() }))
  }
  input.addEventListener('input', suggest)
  input.addEventListener('focus', () => { if (input.value) suggest() })
  $('.w-add').addEventListener('submit', (e) => { e.preventDefault(); sugg.querySelector('button:not([disabled])')?.click() })
  el.addEventListener('click', (e) => { if (!e.target.closest('.w-add')) sugg.hidden = true })
  input.addEventListener('blur', () => setTimeout(() => { if (!el.querySelector('.w-add:focus-within')) sugg.hidden = true }, 200))

  // 書き出し・読み込み
  const json = () => JSON.stringify(doc(), null, 1)
  $('[data-io=export]').addEventListener('click', () => {
    const a = document.createElement('a')
    a.href = URL.createObjectURL(new Blob([json()], { type: 'application/json' }))
    a.download = 'watchlist.json'; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000)
  })
  $('.w-file input').addEventListener('change', async (e) => {
    const f = e.target.files[0]; if (!f) return
    try { const j = JSON.parse(await f.text()); const inc = clean(j.items || j); add(inc); note.textContent = `${inc.length}件を読み込みました（重なるものは1つにまとめました）。`; refresh() }
    catch { note.textContent = '読み込めませんでした（書き出したファイルを選んでください）。' }
    e.target.value = ''
  })
  const copy = async (text) => {
    try { await Promise.race([navigator.clipboard.writeText(text), new Promise((_, ng) => setTimeout(ng, 1500))]); return true } catch { return false }
  }
  $('[data-io=link]').addEventListener('click', async () => {
    const b64 = btoa(unescape(encodeURIComponent(JSON.stringify({ items: items() })))).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
    const url = `${location.origin}${location.pathname}?watch&watchlist=${b64}`
    note.innerHTML = (await copy(url) ? 'リンクをコピーしました。別の端末で開くと、この登録内容が足されます。' : '下のリンクを別の端末で開いてください。') + `<br><input class="w-url" readonly value="${esc(url)}">`
  })
  $('[data-io=notify]').addEventListener('click', async () => {
    const ok = await copy(json() + '\n')
    note.innerHTML = `${ok ? '登録内容をコピーしました。' : '下の内容をコピーしてください。'}開いた GitHub の画面で中身をすべて消して貼り付け、「Commit changes」を押すと、翌朝の通知から「ウォッチ中」の新着が載ります。<a href="${REPO_FILE}" target="_blank" rel="noopener">GitHub の編集画面を開く</a>${ok ? '' : `<textarea class="w-url" readonly>${esc(json())}</textarea>`}`
    window.open(REPO_FILE, '_blank', 'noopener')
  })

  let evs = [], fresh = new Set()
  const renderItems = () => {
    const xs = items()
    const cnt = new Map(), nw = new Map()
    for (const e of evs) { if (e.date < addDays(today(), -st.days)) continue; cnt.set(e.watch, (cnt.get(e.watch) || 0) + 1); if (fresh.has(e.key)) nw.set(e.watch, (nw.get(e.watch) || 0) + 1) }
    $('.w-items').innerHTML = xs.length ? xs.map((x) => {
      const id = itemId(x)
      return `<span class="w-item${st.watch === id ? ' sel' : ''}" data-t="${x.type}"><button type="button" class="w-pick" data-id="${esc(id)}" aria-pressed="${st.watch === id}"><i>${x.type === 'company' ? '会社' : x.type === 'region' ? '地域' : '語'}</i>${esc(itemLabel(x))}<small>${cnt.get(id) || 0}</small>${nw.get(id) ? `<b class="w-new">新${nw.get(id)}</b>` : ''}</button><button type="button" class="w-del" data-id="${esc(id)}" aria-label="${esc(itemLabel(x))}をウォッチから外す">×</button></span>`
    }).join('') : `<div class="w-empty"><p>まだ何も登録していません。上の欄に社名・キーワード・地域を入れるか、会社カードの「ウォッチする」を押してください。</p>
      <p class="w-quick"><span>すぐ始める</span>${QUICK.map((q, i) => `<button type="button" data-q="${i}">＋ ${esc(q.label)}</button>`).join('')}</p></div>`
    el.querySelectorAll('.w-pick').forEach((b) => b.addEventListener('click', () => { st.watch = st.watch === b.dataset.id ? null : b.dataset.id; draw() }))
    el.querySelectorAll('.w-del').forEach((b) => b.addEventListener('click', () => { save(items().filter((y) => itemId(y) !== b.dataset.id)); if (st.watch === b.dataset.id) st.watch = null; refresh() }))
    el.querySelectorAll('[data-q]').forEach((b) => b.addEventListener('click', () => { add(QUICK[b.dataset.q].items(ctx)); refresh() }))
  }
  const draw = () => {
    renderItems()
    const since = addDays(today(), -st.days)
    // 同じ記事が複数のウォッチ対象に当たったら1行にまとめ、対象名を並べる
    const merged = new Map()
    for (const e of evs) {
      if (e.date < since || (st.watch && e.watch !== st.watch)) continue
      const k = rowKey(e)
      const m = merged.get(k)
      if (m) { if (!m.whos.some((w) => w.watch === e.watch)) m.whos.push(e); m.fresh ||= fresh.has(e.key) } else merged.set(k, { ...e, whos: [e], fresh: fresh.has(e.key) })
    }
    const inWin = [...merged.values()]
    const kc = new Map(); for (const e of inWin) kc.set(e.kind, (kc.get(e.kind) || 0) + 1)
    const nFresh = inWin.filter((e) => e.fresh).length
    $('.w-bar').innerHTML = items().length ? `<div class="w-kinds" role="group" aria-label="種類で絞る"><button type="button" data-k="" aria-pressed="${!st.kind}">すべて<small>${inWin.length}</small></button>${KINDS.filter((k) => kc.get(k)).map((k) => `<button type="button" data-k="${k}" aria-pressed="${st.kind === k}" style="--kc:${KIND_COLOR[k]}">${k}<small>${kc.get(k)}</small></button>`).join('')}</div>
      <div class="w-opts"><span role="group" aria-label="期間">${DAYS.map((d) => `<button type="button" data-d="${d}" aria-pressed="${st.days === d}">${d}日</button>`).join('')}</span>${nFresh ? `<label><input type="checkbox" class="w-onlynew"${st.onlyNew ? ' checked' : ''}> 新着だけ（${nFresh}件）</label>` : ''}</div>` : ''
    el.querySelectorAll('[data-k]').forEach((b) => b.addEventListener('click', () => { st.kind = b.dataset.k || null; draw() }))
    el.querySelectorAll('[data-d]').forEach((b) => b.addEventListener('click', () => { st.days = Number(b.dataset.d); draw() }))
    el.querySelector('.w-onlynew')?.addEventListener('change', (e) => { st.onlyNew = e.target.checked; draw() })
    const show = inWin.filter((e) => (!st.kind || e.kind === st.kind) && (!st.onlyNew || e.fresh))
    if (!items().length) { $('.w-feed').innerHTML = ''; return }
    if (!show.length) { $('.w-feed').innerHTML = `<p class="meta w-none">直近${st.days}日の新着はありません。${st.days < 90 ? '期間を広げるか、' : ''}ウォッチする対象を足してみてください。</p>`; return }
    const days = new Map(); for (const e of show.slice(0, 400)) { if (!days.has(e.date)) days.set(e.date, []); days.get(e.date).push(e) }
    $('.w-feed').innerHTML = [...days].map(([d, es]) => `<section><h3>${esc(dayLabel(d))}</h3><ul>${es.map((e) => `<li class="${e.fresh ? 'fresh' : ''}">
        ${e.fresh ? '<b class="w-new">新</b>' : ''}<span class="w-kind" style="--kc:${KIND_COLOR[e.kind]}">${e.kind}</span>
        <span class="w-whos">${e.whos.map((w) => `<button type="button" class="w-who link" data-ask="${esc(w.wtype === 'company' ? w.label : w.wtype === 'keyword' ? w.label.slice(1, -1) : w.label + 'の物件')}">${esc(w.label)}</button>`).join('<i>・</i>')}</span>
        <span class="w-title">${e.url ? `<a href="${esc(e.url)}" target="_blank" rel="noopener">${esc(e.title)}</a>` : esc(e.title)}${e.src ? `<small>${esc(e.src)}</small>` : ''}${e.ask ? ` <button type="button" class="link w-more" data-ask="${esc(e.ask)}">詳しく</button>` : ''}</span></li>`).join('')}</ul></section>`).join('')
      + (show.length > 400 ? `<p class="meta">ほか${show.length - 400}件。種類や対象で絞ってください。</p>` : '')
    el.querySelectorAll('[data-ask]').forEach((b) => b.addEventListener('click', () => ctx.ask(b.dataset.ask)))
  }
  const refresh = async () => {
    renderItems()
    if (!items().length) { draw(); return }
    $('.w-feed').innerHTML = '<p class="meta">新着を集めています…</p>'
    await ctx.ready
    evs = await events(ctx, addDays(today(), -90))
    const m = markSeen(evs)
    fresh = m.fresh
    $('.w-since').textContent = m.prevAt ? `前回 ${ago(m.prevAt)} に見てから 新着${new Set(evs.filter((e) => fresh.has(e.key)).map(rowKey)).size}件` : '次に開いたときから、増えたものに「新」の印が付きます'
    draw()
  }
  await refresh()
}
