// トップページの「今日の建設業」。data/brief.json（scripts/brief.py が公開のたびに作る）を描く。
// 押せるところはすべて検索窓への質問（ask）か、出典へのリンク。brief.json が無いときは何も出さない。

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const WD = '日月火水木金土'
const md = (iso) => { if (!iso) return ''; const [, m, d] = iso.split('-').map(Number); return `${m}/${d}` }
const dayLabel = (iso) => { const [y, m, d] = iso.split('-').map(Number); return `${m}月${d}日（${WD[new Date(Date.UTC(y, m - 1, d)).getUTCDay()]}）` }
const ago = (iso, asof) => { const n = Math.round((new Date(asof) - new Date(iso)) / 864e5); return n <= 0 ? '今日' : n === 1 ? '昨日' : `${n}日前` }
const q = (text, label, cls = '') => `<button type="button" class="bq ${cls}" data-q="${esc(text)}">${label}</button>`
const out = (url, label) => `<a href="${esc(url)}" target="_blank" rel="noopener">${label}</a>`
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

// root: brief.json 全体。上に業界タブ（全体・スーパーゼネコン…）を出し、押すとその業界の版に描き直す
export function renderBrief(el, root, ask) {
  if (!el || !root) return
  const tabs = [{ id: 'all', short: '全体' }, ...(root.segments || [])]
  el.innerHTML = `<nav class="btabs" role="tablist" aria-label="業界で絞る">${tabs.map((t, i) => `<button type="button" role="tab" data-seg="${esc(t.id)}" aria-selected="${i === 0}">${esc(t.short)}</button>`).join('')}</nav><div class="bbody"></div>`
  el.hidden = false
  const body = el.querySelector('.bbody')
  const show = (id) => {
    const seg = (root.segments || []).find((s) => s.id === id) || null
    el.querySelectorAll('[data-seg]').forEach((t) => t.setAttribute('aria-selected', String(t.dataset.seg === id)))
    body.innerHTML = renderBody(seg ? { ...seg, asof: root.asof } : root, seg)
    body.querySelectorAll('[data-q]').forEach((x) => x.addEventListener('click', () => ask(x.dataset.q)))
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
  if (b.jinji?.length) more.push(panel('人事', '各社の人事異動のお知らせ', `<ul class="blist small">${b.jinji.slice(0, 4).map((x) => `<li><span class="bh-meta">${coBtn(x.company)}<span>${esc(md(x.date))}・${x.people}人${x.effective ? `・${esc(md(x.effective))}付` : ''}</span></span>${out(x.url, esc(x.title))}</li>`).join('')}</ul>`))
  if (b.overseas?.length) more.push(panel('海外', 'ENR・Construction Dive ほか', `<ul class="blist small" lang="en">${b.overseas.slice(0, 4).map((x) => `<li><span class="bh-meta">${esc(x.media)}・${esc(md(x.date))}</span>${out(x.url, esc(x.title))}</li>`).join('')}</ul>`,
    `<p class="bmore">${q('海外の建設ロボット', '海外の動きを見る →')}</p>`))
  if (more.length) parts.push(`<div class="bgrid">${more.join('')}</div>`)

  return parts.join('')
}
