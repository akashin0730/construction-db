// 「今日の建設業」（質問「今日の建設業」「つながりから探る」で開く。トップには出さない）。data/brief.json（scripts/brief.py が公開のたびに作る）を描く。
// 押せるところはすべて検索窓への質問（ask）か、出典へのリンク。brief.json が無いときは何も出さない。

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const WD = '日月火水木金土'
const md = (iso) => { if (!iso) return ''; const [, m, d] = iso.split('-').map(Number); return `${m}/${d}` }
const dayLabel = (iso) => { const [y, m, d] = iso.split('-').map(Number); return `${m}月${d}日（${WD[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]}）` }
const ago = (iso, asof) => { const n = Math.round((new Date(asof) - new Date(iso)) / 864e5); return n <= 0 ? '今日' : n === 1 ? '昨日' : `${n}日前` }
const q = (text, label, cls = '') => `<button type="button" class="bq ${cls}" data-q="${esc(text)}">${label}</button>`
// 前回見てから増えたもの（data/changes.json。scripts/digest.py が「DBに初めて入った時刻」を付ける）。その URL に NEW 印
let NEWURL = new Set()
const badge = (url) => NEWURL.has(url) ? '<em class="bnew" title="前回見たときから増えたもの">NEW</em>' : ''
const out = (url, label) => `${badge(url)}<a href="${esc(url)}" target="_blank" rel="noopener">${label}</a>`
const coBtn = (c, what = '') => c?.name ? q(c.name + what, esc(c.name), 'co') : ''

const ICON = {
  up: '<path d="M4 17l6-6 4 4 6-7M14 8h6v6"/>',
  down: '<path d="M4 7l6 6 4-4 6 7M14 16h6v-6"/>',
  hot: '<path d="M12 3c1 3.5 5 5.5 5 10a5 5 0 0 1-10 0c0-2 1-3.5 2-4.5.3 1.6 1.2 2.6 2.3 3C11 9 11 6 12 3z"/>',
  neutral: '<path d="M3 21h18M5 21V10l7-5 7 5v11M9 21v-6h6v6"/>',
}

function card(c, i) {
  return `<button type="button" class="bcard tone-${esc(c.tone)}${i === 0 ? ' lead' : ''}" data-q="${esc(c.q)}">
    <span class="bc-eyebrow"><svg viewBox="0 0 24 24" aria-hidden="true">${ICON[c.tone] || ICON.neutral}</svg>${esc(c.eyebrow)}</span>
    <span class="bc-big">${esc(c.big)}${c.unit ? `<small>${esc(c.unit)}</small>` : ''}</span>
    <span class="bc-title">${esc(c.title)}</span>
    <span class="bc-sub">${esc(c.sub)}</span>
    <span class="bc-go">${esc(c.q)} →</span>
  </button>`
}

function headline(h, asof) {
  const tags = [...(h.companies || []).map((c) => coBtn(c, 'のニュース')), ...(h.themes || []).map((t) => `<span class="btag">${esc(t)}</span>`)].join('')
  return `<li><span class="bh-meta">${esc(h.media)}・${esc(ago(h.date, asof))}</span>${out(h.url, esc(h.title))}${tags ? `<span class="bh-tags">${tags}</span>` : ''}</li>`
}

function pressItem(p, asof) {
  return `<li><span class="bh-meta">${p.company ? coBtn(p.company, p.company.known ? 'のプレスリリース' : '') : ''}<span>${esc(ago(p.date, asof))}${p.media === 'PR TIMES' ? '・PR TIMES' : ''}</span></span>${out(p.url, esc(p.title))}</li>`
}

function panel(title, sub, body, more = '') {
  return `<section class="bpanel"><header><h3>${title}</h3>${sub ? `<span>${sub}</span>` : ''}</header>${body}${more}</section>`
}

// 業界タブから「もっと見る」で開く質問（業界の決算比較）
const COMPARE_Q = { super: 'スーパーゼネコンの比較', general: '準大手ゼネコンの比較', house: 'ハウスメーカーの比較', plant: 'プラント・エンジニアリングの比較', subcon: 'サブコンの比較', other: '道路舗装会社の比較' }

// 聞き方の例（収録データの帯の下に小さく出す）
const EXAMPLES = ['大成建設のつながり', 'スーパーゼネコンの営業利益率ランキング', '清水建設の役員の変遷', '首都圏の電気工事会社', 'フィジカルAI', '東京都の物件', '鹿島の社長', '大阪府の解体工事業者']

const man = (n) => n >= 10000 ? `${(n / 10000).toFixed(n >= 1e6 ? 0 : 1).replace(/\.0$/, '')}<small>万</small>` : n.toLocaleString()
const hm = (iso) => { const m = String(iso || '').match(/T(\d{2}):(\d{2})/); return m ? `${Number(m[1])}:${m[2]}` : '' }

// 収録件数と更新のタイミング
function renderStrip(el, root, ask) {
  if (!el) return
  const k = root.kpis || []
  const sch = root.schedule || []
  el.innerHTML = `${k.length ? `<ul class="kpis" aria-label="収録データ">${k.map((x) => `<li><b>${man(x.n)}</b><span>${esc(x.label)}</span><small>${esc(x.sub)}</small></li>`).join('')}</ul>` : ''}
    <details class="sched"><summary><span class="live" aria-hidden="true"></span>毎日自動で更新・最終 ${esc(md(root.asof))} ${esc(hm(root.built_at))}<span class="sched-short">${sch.filter((x) => /ニュース|プレス|物件|処分|入札/.test(x.name)).map((x) => `${esc(x.name.replace(/（.*$/, '').replace('国の公共工事の入札結果とつながり', '入札').replace('監督処分・指名停止', '処分').replace('民間などの建設物件', '物件').replace('プレスリリース', 'リリース'))} ${esc(x.when.map((w) => w.replace(/\s*JST.*$/, '')).join('・'))}`).join(' ／ ')}</span></summary>
      <table><tbody>${sch.map((x) => `<tr><th>${esc(x.name)}</th><td>${x.when.map(esc).join('<br>')}</td></tr>`).join('')}</tbody></table></details>
    <p class="exq"><span>聞き方の例</span>${EXAMPLES.map((e) => q(e, esc(e), 'exchip')).join('')}</p>`
  el.hidden = false
  el.querySelectorAll('[data-q]').forEach((x) => x.addEventListener('click', () => ask(x.dataset.q)))
}

// 小さな折れ線（テーマの12週）
function spark(vals, hot) {
  const w = 96, h = 26, max = Math.max(...vals, 1)
  const pts = vals.map((v, i) => `${(i / (vals.length - 1) * w).toFixed(1)},${(h - 2 - v / max * (h - 4)).toFixed(1)}`).join(' ')
  const last = pts.split(' ').at(-1).split(',')
  return `<svg class="spark${hot ? ' hot' : ''}" viewBox="0 0 ${w} ${h}" aria-hidden="true"><polyline points="${pts}" fill="none" stroke-width="1.8" stroke-linejoin="round" stroke-linecap="round"/><circle cx="${last[0]}" cy="${last[1]}" r="2.6"/></svg>`
}

// つながりから探る: 関係図（中心を切り替えられる）＋テーマの12週・入札で競り合う会社・トップの交代
function renderExplore(el, b, seg, root, ask, graph) {
  if (!el) return
  const parts = []
  const opts = b.graph || []
  parts.push(`<div class="xhead"><h2>つながりから探る</h2><p>点を押すと、その会社・人・工事・テーマを中心にたどれます</p></div>`)
  if (opts.length && graph) parts.push(`<div class="xfocus" role="tablist" aria-label="図の中心">${opts.map((o, i) => `<button type="button" role="tab" data-focus="${esc(o.focus.join(','))}" aria-selected="${i === 0}">${esc(o.label)}</button>`).join('')}</div><div id="homegraph" class="homegraph"><p class="meta xwait">関係図を準備しています</p></div>`)
  const cols = []
  const tt = root.theme_trend || []
  if (tt.length) cols.push(panel('テーマで俯瞰', '業界紙の見出しに占める割合・直近12週', `<div class="ttiles">${tt.slice(0, 12).map((t) => `<button type="button" class="ttile" data-q="${esc(t.q)}のつながり">
      <span class="tt-name">${esc(t.name)}</span>${spark(t.weeks, (t.ratio || 0) >= 1.3)}<span class="tt-num"><b>${t.week}</b>本/週${t.ratio ? `<em class="${t.ratio >= 1.3 ? 'hot' : t.ratio < 0.8 ? 'cool' : ''}">×${t.ratio.toFixed(1)}</em>` : ''}</span></button>`).join('')}</div>`))
  if (b.rivals?.length) cols.push(panel('入札で競り合う会社', '国の工事で同じ入札に参加した回数（直近1年）', `<ol class="rivals">${b.rivals.map((r) => `<li>
      ${q(r.a_name + 'の入札', esc(r.a_name), 'co')}<span class="vs"><b>${r.n}</b>回</span>${q(r.b_name + 'の入札', esc(r.b_name), 'co')}
      <span class="wins">落札 ${r.a_won}対${r.b_won}</span></li>`).join('')}</ol>`))
  if (b.top_changes?.length) cols.push(panel('トップが替わった会社', '有報で新たに社長・会長に就いた人（直近1年）', `<ul class="tops">${b.top_changes.map((x) => `<li>
      ${q(x.company + 'の' + x.name, `<b>${esc(x.name)}</b>`, 'person')}<span class="meta">${esc(x.company)}・${esc(String(x.period).replace('-', '/'))}期</span>
      <span class="ttl">${esc(String(x.title || '').slice(0, 26))}${x.before ? `<small>前: ${esc(String(x.before).slice(0, 22))}</small>` : ''}</span></li>`).join('')}</ul>`))
  if (cols.length) parts.push(`<div class="xcols">${cols.join('')}</div>`)
  el.innerHTML = parts.join('')
  el.hidden = false
  el.querySelectorAll('[data-q]').forEach((x) => x.addEventListener('click', () => ask(x.dataset.q)))
  const slot = el.querySelector('#homegraph')
  const pick = (btn) => {
    el.querySelectorAll('[data-focus]').forEach((t) => t.setAttribute('aria-selected', String(t === btn)))
    graph(btn.dataset.focus.split(','), slot)
  }
  el.querySelectorAll('[data-focus]').forEach((t) => t.addEventListener('click', () => pick(t)))
  const first = el.querySelector('[data-focus]')
  if (first && graph) pick(first)
}

// 「前回見た時刻」は localStorage（cdb_last_seen）。同じタブで開き直しても印が消えないよう、
// このタブで最初に読んだ値を sessionStorage に持ち、ページを離れるときに今の版の時刻で上書きする
const LS = 'cdb_last_seen'
function sinceMark(changes) {
  if (!changes?.items?.length) return null
  let prev = null
  try {
    prev = sessionStorage.getItem(LS) ?? localStorage.getItem(LS) ?? ''
    sessionStorage.setItem(LS, prev)
    const save = () => { try { localStorage.setItem(LS, changes.built_at.slice(0, 16)) } catch { /* 保存できない環境 */ } }
    addEventListener('pagehide', save)
    document.addEventListener('visibilitychange', () => { if (document.visibilityState === 'hidden') save() })
  } catch { /* プライベートモードなど */ }
  // 初めての人は「この24時間に入ったもの」
  const first = !prev
  if (first) prev = new Date(new Date(changes.built_at).getTime() - 864e5 + 9 * 36e5).toISOString().slice(0, 16)
  const items = changes.items.filter((x) => x.seen > prev)
  NEWURL = new Set(items.map((x) => x.url).filter(Boolean))
  return { prev, first, items, kinds: changes.kinds || {} }
}

const ORDER = ['earnings', 'bid', 'sanction', 'jinji', 'top', 'press', 'news', 'project', 'overseas', 'closure']
function renderSince(m) {
  if (!m) return ''
  if (!m.items.length) return `<p class="bsince none">前回（${esc(md(m.prev.slice(0, 10)))} ${esc(hm(m.prev))}）から新しく入ったものはまだありません</p>`
  const by = {}
  for (const x of m.items) (by[x.kind] ||= []).push(x)
  for (const k in by) by[k].sort((a, b) => (b.known || 0) - (a.known || 0))  // 主な会社（辞書の会社）を先に
  const kinds = ORDER.filter((k) => by[k])
  const unit = (k) => k === 'news' || k === 'overseas' ? '本' : k === 'earnings' || k === 'jinji' || k === 'closure' ? '社' : '件'
  const row = (x) => `<li>${x.company ? (x.q ? q(x.q, esc(x.company), 'co') : `<span class="btag">${esc(x.company)}</span>`) : ''}${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>` : `<span>${esc(x.title)}</span>`}</li>`
  return `<details class="bsince"><summary><em class="bnew">NEW</em><span>${m.first ? 'この24時間' : `前回（${esc(md(m.prev.slice(0, 10)))} ${esc(hm(m.prev))}）見てから`}増えたもの</span>
      <span class="bs-counts">${kinds.map((k) => `<span>${esc(m.kinds[k] || k)} <b>${by[k].length.toLocaleString()}</b>${unit(k)}</span>`).join('')}</span></summary>
    <div class="bs-body">${kinds.map((k) => `<section><h4>${esc(m.kinds[k] || k)}</h4><ul class="blist small">${by[k].slice(0, 8).map(row).join('')}</ul>${by[k].length > 8 ? `<p class="meta">ほか ${by[k].length - 8}件</p>` : ''}</section>`).join('')}</div></details>`
}

// root: brief.json 全体。上に業界タブ（全体・スーパーゼネコン…）を出し、押すとその業界の版に描き直す
// opts.strip: 収録データの帯を出す場所、opts.explore: 「つながりから探る」の場所、opts.graph(focus, slot): 関係図を描く（app.js）
export function renderBrief(el, root, ask, opts = {}) {
  if (!el || !root) return
  const since = sinceMark(opts.changes)
  renderStrip(opts.strip, root, ask)
  const tabs = [{ id: 'all', short: '全体' }, ...(root.segments || [])]
  el.innerHTML = `<nav class="btabs" role="tablist" aria-label="業界で絞る">${tabs.map((t, i) => `<button type="button" role="tab" data-seg="${esc(t.id)}" aria-selected="${i === 0}">${esc(t.short)}</button>`).join('')}</nav><div class="bbody"></div>`
  el.hidden = false
  const body = el.querySelector('.bbody')
  const show = (id) => {
    const seg = (root.segments || []).find((s) => s.id === id) || null
    el.querySelectorAll('[data-seg]').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.seg === id)))
    const b = seg ? { ...seg, asof: root.asof } : root
    body.innerHTML = (seg ? '' : renderSince(since)) + renderBody(b, seg)
    body.querySelectorAll('[data-q]').forEach((x) => x.addEventListener('click', () => ask(x.dataset.q)))
    renderExplore(opts.explore, b, seg, root, ask, opts.graph)
  }
  el.querySelectorAll('[data-seg]').forEach((t) => t.addEventListener('click', () => show(t.dataset.seg)))
  show('all')
}

function renderBody(b, seg) {
  const p = b.pulse || {}
  const asof = p.news_latest_day || b.asof
  const pulse = (seg ? [
    `<b>${p.members}</b>社`,
    p.news_week ? `ニュース <b>${p.news_week.toLocaleString()}</b>本（7日）` : '',
    p.press_week ? `各社の発表 <b>${p.press_week.toLocaleString()}</b>件（7日）` : '',
  ] : [
    p.news_day ? `ニュース <b>${p.news_day.toLocaleString()}</b>本（${md(p.news_latest_day)}）` : '',
    p.press_week ? `各社の発表 <b>${p.press_week.toLocaleString()}</b>件（7日）` : '',
    p.projects_week ? `物件の動き <b>${p.projects_week.toLocaleString()}</b>件（7日）` : '',
  ]).filter(Boolean).join('<i></i>')

  const parts = []
  parts.push(`<div class="bhead"><h2><span class="live" aria-hidden="true"></span>${esc(dayLabel(b.asof))}の${esc(seg ? seg.name.replace(/（.*$/, '') : '建設業')}</h2><p class="bpulse">${pulse}</p></div>`)
  if (seg?.name.includes('（')) parts.push(`<p class="bsegnote">${esc(seg.name.replace(/^.*?（/, '').replace(/）$/, ''))}</p>`)
  if (b.cards?.length) parts.push(`<div class="bcards">${b.cards.map(card).join('')}</div>`)
  if (seg && b.members?.length) parts.push(`<div class="bmembers"><span>顔ぶれ（この7日の記事・発表が多い順）</span>${b.members.map((m) => q(m.name, `${esc(m.name)}${m.week ? `<em>${m.week}</em>` : ''}`, 'mem')).join('')}</div>`)

  // 最新の見出しと各社の発表
  const cols = []
  if (b.headlines?.length) cols.push(panel('最新ニュース', seg ? '業界紙・専門メディアの見出し（直近14日）' : '業界紙・専門メディアの見出し', `<ul class="blist">${b.headlines.slice(0, 8).map((h) => headline(h, asof)).join('')}</ul>`,
    seg ? '' : `<p class="bmore">${q('建設業の最新ニュース', 'ニュースをもっと見る →')}</p>`))
  if (b.press?.length) cols.push(panel('各社の発表', seg ? '各社サイト・PR TIMES（直近45日）' : '各社サイト・PR TIMES', `<ul class="blist">${b.press.slice(0, 8).map((x) => pressItem(x, asof)).join('')}</ul>`))
  if (cols.length) parts.push(`<div class="bcols">${cols.join('')}</div>`)

  // 動き（話題の会社・伸びている言葉・決算）
  const trio = []
  if (b.rising_companies?.length) {
    const max = Math.max(...b.rising_companies.map((x) => x.ratio))
    trio.push(panel('話題の会社', 'この7日の記事・発表 ÷ 普段の週（直近12週）', `<ol class="brank">${b.rising_companies.slice(0, 6).map((x) => `<li>
      ${q(x.name + 'のニュース', esc(x.name), 'co')}<span class="bar"><i style="width:${Math.round(x.ratio / max * 100)}%"></i></span><b>×${(x.week / Math.max(x.base_week, 0.5)).toFixed(1)}</b><small>${x.week}件／普段${x.base_week}</small>
      ${x.examples?.[0] ? `<span class="ex1">${esc(x.examples[0].title)}</span>` : ''}</li>`).join('')}</ol>`))
  }
  if (b.rising_words?.length || b.rising_themes?.length) {
    const words = (b.rising_words || []).slice(0, 6).map((w) => q(w.word, `${esc(w.word)}<em>×${w.ratio.toFixed(1)}</em>`, 'chipq')).join('')
    const th = (b.rising_themes || []).filter((t) => t.ratio >= 1.2).slice(0, 4).map((t) => q(t.q, `${esc(t.name)}<em>×${t.ratio.toFixed(1)}</em>`, 'chipq soft')).join('')
    trio.push(panel('伸びている言葉', '業界紙の見出しに占める割合 ÷ 普段（直近12週）', `<div class="bchips">${words}</div>${th ? `<p class="bnote">テーマ</p><div class="bchips">${th}</div>` : ''}`))
  }
  const e = b.earnings
  if (e?.up?.length) {
    const row = (x) => `<li>${q(x.name + 'の決算', esc(x.name), 'co')}<span class="amt">${esc(x.now_label)}</span><span class="${x.yoy >= 0 ? 'up' : 'down'}">${x.yoy == null ? '' : (x.yoy >= 0 ? '+' : '') + Math.round(x.yoy * 100) + '%'}</span></li>`
    trio.push(panel(`決算 ${esc(e.label)}`, `営業利益（前年同期比）・${e.companies}社中 増益${e.up_count}社`, `<p class="bnote">増益の額が大きい順</p><ol class="bearn">${e.up.slice(0, 4).map(row).join('')}</ol>
      ${e.down?.length ? `<p class="bnote">減益の率が大きい順</p><ol class="bearn">${e.down.slice(0, 3).map(row).join('')}</ol>` : ''}`,
    `<p class="bmore">${seg ? q(COMPARE_Q[seg.id] || seg.short + 'の比較', 'この業界の決算を比べる →') : q('準大手ゼネコンの決算', '業界ごとに比べる →')}</p>`))
  }
  if (trio.length) parts.push(`<div class="btrio">${trio.join('')}</div>`)

  // 現場の動き（物件・落札・処分・人事・海外）
  const more = []
  if (b.projects?.length) more.push(panel('動き出した物件', '受注・落札・着工・届出', `<ul class="blist small">${b.projects.slice(0, 5).map((x) => `<li><span class="bh-meta"><span class="stage">${esc(x.stage)}</span>${esc(x.place || '')}${x.place ? '・' : ''}${esc(md(x.date))}</span>${out(x.url, esc(x.headline || x.name))}${x.contractor_corp_no ? `<span class="bh-tags">${q(x.contractor_name + 'の物件', '施工 ' + esc(x.contractor_name), 'co')}</span>` : ''}</li>`).join('')}</ul>`,
    seg ? '' : `<p class="bmore">${q('東京都の物件', '地図で見る →')}</p>`))
  if (b.bids?.length) more.push(panel('国の工事 大型落札', `直近60日の契約（${md(b.bids_through)}まで）`, `<ul class="blist small">${b.bids.slice(0, 4).map((x) => `<li><span class="bh-meta"><b class="amt">${esc(x.amount_label)}</b>${esc(x.bureau)}・${esc(md(x.date))}</span><span class="btitle">${esc(x.title)}</span><span class="bh-tags">${x.company ? q(x.company.name + 'の入札', esc(x.company.name), 'co') : `<span class="btag">${esc(x.winner)}</span>`}</span></li>`).join('')}</ul>`))
  if (b.sanctions?.items?.length) {
    const s = b.sanctions
    more.push(panel('行政処分', `${md(s.through)}までの30日で${s.count}件`, `<p class="bact">${Object.entries(s.by_action).map(([k, n]) => `<span><b>${n}</b>${esc(k)}</span>`).join('')}</p>
      <ul class="blist small">${s.items.slice(0, 3).map((x) => `<li><span class="bh-meta"><span class="stage warn">${esc(x.action)}</span>${esc(x.agency)}・${esc(md(x.date))}</span>${out(x.url, esc(x.name))}<span class="bcause">${esc(x.cause)}</span></li>`).join('')}</ul>`,
    seg ? '' : `<p class="bmore">${q('行政処分', '処分をもっと見る →')}</p>`))
  }
  const g = b.gov
  if (g && (g.awards?.length || g.contracts?.length)) {
    more.push(panel('国から', '表彰・国との大きな契約・DX認定（Gビズインフォ）', `
      ${g.contracts?.length ? `<p class="bnote">国との大きな契約（直近90日）</p><ul class="blist small">${g.contracts.slice(0, 3).map((x) => `<li><span class="bh-meta"><b class="amt">${esc(x.amount_label)}</b>${esc(x.agency)}・${esc(md(x.date))}</span><span class="btitle">${esc(x.title)}</span><span class="bh-tags">${coBtn(x.company, 'の国の調達')}</span></li>`).join('')}</ul>` : ''}
      ${g.awards?.length ? `<p class="bnote">表彰</p><ul class="blist small">${g.awards.slice(0, 3).map((x) => `<li><span class="bh-meta">${esc(x.agency)}・${esc(x.date.slice(0, 7).replace('-', '/'))}</span><span class="btitle">${esc(x.title)}${x.target ? `「${esc(x.target.slice(0, 40))}」` : ''}</span><span class="bh-tags">${coBtn(x.company, 'の表彰')}</span></li>`).join('')}</ul>` : ''}
      ${g.dx_new?.length ? `<p class="bnote">DX認定 ${g.dx_total}社（${esc(md(g.dx_last))}に認定: ${g.dx_new.slice(0, 4).map((c) => coBtn(c, 'のDX認定')).join('')}）</p>` : ''}`,
    `<p class="bmore">${q('優良工事表彰', '表彰をもっと見る →')} ${q('DX認定を受けた建設会社', 'DX認定 →')}</p>`))
  }
  if (b.jinji?.length) more.push(panel('人事', '各社の人事異動のお知らせ', `<ul class="blist small">${b.jinji.slice(0, 4).map((x) => `<li><span class="bh-meta">${coBtn(x.company)}<span>${esc(md(x.date))}・${x.people}人${x.effective ? `・${esc(md(x.effective))}付` : ''}</span></span>${out(x.url, esc(x.title))}</li>`).join('')}</ul>`))
  if (b.overseas?.length) more.push(panel('海外', 'ENR・Construction Dive ほか', `<ul class="blist small" lang="en">${b.overseas.slice(0, 4).map((x) => `<li><span class="bh-meta">${esc(x.media)}・${esc(md(x.date))}</span>${out(x.url, esc(x.title))}</li>`).join('')}</ul>`,
    `<p class="bmore">${q('海外の建設ロボット', '海外の動きを見る →')}</p>`))
  if (more.length) parts.push(`<div class="bgrid">${more.join('')}</div>`)

  return parts.join('')
}
