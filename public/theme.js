// テーマ別の深掘り（data/themes.json。scripts/theme_deep.py が毎日作る）を画面に出す
// - deepPanel: テーマだけの質問（「フィジカルAI」「人手不足」「ハウスメーカー」など）の答えの上に出す1枚
// - todayPanel: トップの「今日の建設業」の上に出す「今日の深掘り」
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const q = (text, label, cls = '') => `<button type="button" class="bq ${cls}" data-q="${esc(text)}">${label}</button>`
const pct = (x) => x == null ? '' : `${x >= 0 ? '+' : ''}${Math.round(x * 100)}%`
const md = (iso) => { if (!iso) return ''; const [, m, d] = iso.split('-').map(Number); return `${m}/${d}` }
const yen = (v) => v == null ? '-' : Math.abs(v) >= 1e12 ? `${(v / 1e12).toFixed(2)}兆円` : Math.abs(v) >= 1e8 ? `${Math.round(v / 1e8).toLocaleString()}億円` : `${Math.round(v / 1e4).toLocaleString()}万円`
const statAmt = (v, unit) => unit === '百万円' ? yen(v * 1e6) : unit === '億円' ? yen(v * 1e8) : `${Math.round(v).toLocaleString()}${unit}`
const PT = { P3: '1Q', P6: '中間', P9: '3Q', FY: '通期' }

let cache = null
export function loadThemes(url) {
  if (!cache) cache = fetch(url).then((r) => r.ok ? r.json() : null).catch(() => null)
  return cache
}

function bars(vals, labels, cls = '') {
  const max = Math.max(1, ...vals)
  return `<div class="tbars ${cls}">${vals.map((v, i) => `<i style="height:${Math.max(2, Math.round(v / max * 100))}%" title="${esc(labels[i])}: ${v}"></i>`).join('')}</div>`
}

function box(title, sub, body) {
  return `<section class="bpanel"><header><h3>${title}</h3>${sub ? `<span>${sub}</span>` : ''}</header>${body}</section>`
}

export function deepPanel(d, ask, site = './') {
  const n = d.news
  const el = document.createElement('article')
  el.className = 'answer tdeep'
  const weeks = n.weeks.map((w) => w[1] + w[2])
  const share = n.share28 == null ? '' : `<span>業界紙の記事に占める割合 <b>${(n.share28 * 100).toFixed(1)}%</b>${n.share_before ? `（その前 ${(n.share_before * 100).toFixed(1)}%）` : ''}</span>`
  const parts = []
  parts.push(`<p class="eyebrow">テーマの深掘り（毎週${esc(d.day)}曜に掘り下げ・${esc(md(d.asof))}時点）</p>
    <h2>${esc(d.name)}</h2>
    <p class="tkpi"><span>見出し 直近7日 <b>${n.n7}</b>件（前の7日 ${n.prev7}）</span><span>28日 <b>${n.n28}</b>件</span><span>DBに計 <b>${n.total.toLocaleString()}</b>件</span>${share}</p>`)
  const top = []
  top.push(box('見出しの件数', '週ごと・直近26週（海外の媒体を含む）', bars(weeks, n.weeks.map((w) => w[0])) + `<p class="meta">${esc(md(n.weeks[0][0]))}〜</p>`))
  if (d.insights?.length) top.push(box('読みどころ', 'DBの数字から言えること', `<ul class="tins">${d.insights.map((x) => `<li>${esc(x)}</li>`).join('')}</ul>`))
  parts.push(`<div class="bcols">${top.join('')}</div>`)
  const mid = []
  if (d.companies?.length) {
    mid.push(box('よく出る会社', '直近30日の見出し（件数・その前30日）', `<div class="bchips">${d.companies.map((c) => q(`${c.name} ${d.query}`, `${esc(c.name)}<em>${c.n}${c.prev ? '' : '・新'}</em>`, 'chipq soft')).join('')}</div>`))
  }
  if (d.words?.length) mid.push(box('増えた言葉', '直近14日の見出しで、その前の半年より目立つ言葉', `<div class="bchips">${d.words.map((w) => q(w.word, `${esc(w.word)}<em>${w.n}${w.new ? '・新' : ''}</em>`, 'chipq')).join('')}</div>`))
  const ex = d.extras || {}
  if (ex.earnings) {
    const e = ex.earnings
    mid.push(box('直近の決算', `営業利益が前年同期より増えた会社 ${e.op_up}/${e.n}社`, `<table class="ttab"><tr><th>会社</th><th>期</th><th>売上高</th><th>営業利益</th></tr>${e.companies.slice(0, 8).map((c) =>
      `<tr><td>${q(c.name + 'の決算', esc(c.name), 'co')}</td><td>${esc(c.period_end.slice(2, 7).replace('-', '/'))} ${esc(PT[c.period_type] || c.period_type)}</td><td>${yen(c.revenue)} <small class="${(c.revenue_yoy ?? 0) >= 0 ? 'up' : 'down'}">${pct(c.revenue_yoy)}</small></td><td>${yen(c.operating_income)} <small class="${(c.operating_income_yoy ?? 0) >= 0 ? 'up' : 'down'}">${pct(c.operating_income_yoy)}</small></td></tr>`).join('')}</table>`))
  }
  if (ex.bids) {
    const b = ex.bids
    mid.push(box('国・自治体の落札', `直近90日 ${b.n}件・計 ${yen(b.amount)}`, `<ul class="blist small">${b.top.slice(0, 4).map((x) => `<li><span class="bh-meta"><b class="amt">${yen(x.amount)}</b>${esc(x.agency || '')}・${esc(md(x.date))}</span><span class="btitle">${esc(x.title)}</span><span class="bh-tags">${q(x.company + 'の入札', esc(x.company), 'co')}</span></li>`).join('')}</ul>`))
  }
  if (ex.projects) mid.push(box('動き出した物件', `直近60日 ${ex.projects.n}件`, `<ul class="blist small">${ex.projects.items.slice(0, 4).map((x) => `<li><span class="bh-meta"><span class="stage">${esc(x.stage || '')}</span>${esc(x.place || '')}</span>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>` : esc(x.name)}<span class="bh-tags">${x.company ? q(x.company + 'の物件', '施工 ' + esc(x.company), 'co') : ''}</span></li>`).join('')}</ul>`))
  if (ex.patents) {
    const p = ex.patents
    const ys = p.years.filter((y) => y[0] <= Number(d.asof.slice(0, 4)))
    mid.push(box('特許（出願年ごと）', `このテーマ ${p.total.toLocaleString()}件・建設関連の会社（Gビズインフォ）`, bars(ys.map((y) => y[1]), ys.map((y) => `${y[0]}年`), 'short') + `<p class="meta">${ys[0]?.[0]}〜${ys.at(-1)?.[0]}年。${esc(p.note)}</p>` +
      (p.top?.length ? `<p class="bnote">建設会社で多い</p><div class="bchips">${p.top.slice(0, 8).map((x) => q(x.name + 'の特許', `${esc(x.name)}<em>${x.n}</em>`, 'chipq soft')).join('')}</div>` : '')))
  }
  if (ex.subsidies) mid.push(box('補助金', `直近2年 ${ex.subsidies.n}件・計 ${yen(ex.subsidies.amount)}`, `<ul class="blist small">${ex.subsidies.items.slice(0, 4).map((x) => `<li><span class="bh-meta">${esc(x.agency || '')}・${esc(md(x.date))}${x.amount ? `・${yen(x.amount)}` : ''}</span><span class="btitle">${esc(x.title)}</span><span class="bh-tags">${x.company ? q(x.company + 'の補助金', esc(x.company), 'co') : ''}</span></li>`).join('')}</ul>`))
  if (ex.countries) {
    const c = ex.countries.countries
    mid.push(box('国・地域', '見出しに出た回数（直近90日・その前90日）', `<div class="bchips">${c.map((x) => q(`${x.name}の建設`, `${esc(x.name)}<em>${x.n}${x.prev ? '' : '・新'}</em>`, 'chipq soft')).join('')}</div>`))
  }
  if (ex.closures) {
    const m = ex.closures.months
    mid.push(box('廃業', '月ごとの廃業（うち建設業許可あり）', bars(m.map((x) => x[2]), m.map((x) => `${x[0]} 許可あり`), 'short') + `<p class="meta">${esc(m[0]?.[0] || '')}〜${esc(m.at(-1)?.[0] || '')}・最新月 ${m.at(-1)?.[1]?.toLocaleString()}社（許可あり ${m.at(-1)?.[2]?.toLocaleString()}社）</p>`))
  }
  if (ex.workforce) {
    const c = ex.workforce.census
    mid.push(box('職人の人数', '国勢調査（建設・採掘従事者）', bars(c.map((x) => x[1]), c.map((x) => `${x[0]}年 ${x[1].toLocaleString()}人`), 'short') + `<p class="meta">${c[0][0]}年 ${c[0][1].toLocaleString()}人 → ${c.at(-1)[0]}年 ${c.at(-1)[1].toLocaleString()}人。雇人のない業主（一人親方に近い）${c.at(-1)[2].toLocaleString()}人</p>`))
  }
  if (ex.sanctions) mid.push(box('処分・指名停止', `直近90日 ${ex.sanctions.n}件`, `<ul class="blist small">${ex.sanctions.items.slice(0, 4).map((x) => `<li><span class="bh-meta"><span class="stage warn">${esc(x.action || '')}</span>${esc(x.agency || '')}・${esc(md(x.date))}</span>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.name)}</a>` : esc(x.name)}<span class="bcause">${esc(x.cause || '')}</span></li>`).join('')}</ul>`))
  for (const s of d.stats || []) {
    const main = s.lines[0]
    if (!main) continue
    mid.push(box(esc(s.name), `${esc(s.latest || '')}・<a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.source)}</a>`, bars(main.points.map((p) => p[1]), main.points.map((p) => `${p[0]} ${statAmt(p[1], s.unit)}`), 'short') +
      `<table class="ttab">${s.lines.slice(0, 8).map((ln) => `<tr><td>${esc(ln.label)}</td><td>${statAmt(ln.last[1], s.unit)}</td><td class="${(ln.yoy ?? 0) >= 0 ? 'up' : 'down'}">${pct(ln.yoy)}</td></tr>`).join('')}</table><p class="meta">${esc(main.label)}の直近3年（月ごと）。表は最新月と前年同月比</p>`))
  }
  if (mid.length) parts.push(`<div class="bgrid">${mid.join('')}</div>`)
  const heads = [...(d.headlines || []).slice(0, 6), ...(d.overseas || []).slice(0, 3)]
  const cols = []
  if (heads.length) cols.push(box('最新の見出し', '業界紙・専門誌・海外', `<ul class="blist">${heads.map((h) => `<li><span class="bh-meta">${esc(h.media)}・${esc(md(h.date))}</span><a href="${esc(h.url)}" target="_blank" rel="noopener">${esc(h.title)}</a></li>`).join('')}</ul>`))
  if (d.press?.length) cols.push(box('各社の発表', '各社サイト・PR TIMES', `<ul class="blist">${d.press.slice(0, 6).map((p) => `<li><span class="bh-meta">${esc(p.company || p.media || '')}・${esc(md(p.date))}</span><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.title)}</a></li>`).join('')}</ul>`))
  if (cols.length) parts.push(`<div class="bcols">${cols.join('')}</div>`)
  parts.push(`<p class="meta">毎週${esc(d.day)}曜に、このテーマの過去の記事を業界紙・海外誌から掘り起こし、まとめを記録しています（<a href="${esc(site)}reports/themes/" target="_blank" rel="noopener">日ごとの記録</a>）。</p>`)
  el.innerHTML = parts.join('')
  el.querySelectorAll('[data-q]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.q)))
  return el
}

// 「今日の建設業」に出す「今日の深掘り」。日曜は全テーマの1週間
export function todayPanel(doc, ask) {
  if (!doc?.themes) return null
  const el = document.createElement('section')
  el.className = 'tday'
  const ids = doc.today?.length ? doc.today : null
  const ths = ids ? ids.map((id) => doc.themes[id]).filter(Boolean) : Object.values(doc.themes).sort((a, b) => b.news.n7 - a.news.n7)
  const rot = (doc.rotation || []).filter((r) => r.themes.length).map((r) => `<span class="${r.day === doc.weekday ? 'on' : ''}">${esc(r.day)} ${r.themes.map((t) => esc(t.name.replace(/・.*$/, ''))).join('・')}</span>`).join('')
  const card = (d) => `<button type="button" class="tcard" data-q="${esc(d.name)}の深掘り"><span class="bc-eyebrow">${esc(d.name)}</span>
    <span class="bc-big">${d.news.n7}<small>件／7日</small></span>
    <span class="bc-sub">${esc(d.insights?.[0] || (d.companies?.length ? 'よく出る会社: ' + d.companies.slice(0, 3).map((c) => c.name).join('、') : ''))}</span>
    <span class="bc-go">深掘りを見る →</span></button>`
  el.innerHTML = `<header><h3>${ids ? `今日の深掘り（${esc(doc.weekday)}曜）` : '週のまとめ（テーマ別の1週間）'}</h3><p class="trot">${rot}</p></header>
    <div class="tcards">${(ids ? ths : ths.slice(0, 6)).map(card).join('')}</div>`
  el.querySelectorAll('[data-q]').forEach((b) => b.addEventListener('click', () => ask(b.dataset.q)))
  return el
}
