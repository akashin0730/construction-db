// テーマ別の深掘り（data/themes.json。scripts/theme_deep.py が毎日作る）を画面に出す
// - deepPanel: テーマだけの質問（「フィジカルAI」「人手不足」「ハウスメーカー」など）の答えの上に出す1枚
// - todayPanel: トップの「今日の建設業」の上に出す「今日の深掘り」
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const q = (text, label, cls = '') => `<button type="button" class="bq ${cls}" data-q="${esc(text)}">${label}</button>`
const pct = (x) => x == null ? '' : `${x >= 0 ? '+' : ''}${Math.round(x * 100)}%`
const md = (iso) => { if (!iso) return ''; const [, m, d] = iso.split('-').map(Number); return `${m}/${d}` }
const yen = (v) => v == null ? '-' : Math.abs(v) >= 1e12 ? `${(v / 1e12).toFixed(2)}兆円` : Math.abs(v) >= 1e8 ? `${Math.round(v / 1e8).toLocaleString()}億円` : `${Math.round(v / 1e4).toLocaleString()}万円`
const statAmt = (v, unit) => unit === '百万円' ? yen(v * 1e6) : unit === '億円' ? yen(v * 1e8) : unit === '％' || unit.includes('=100') ? `${v.toFixed(1)}${unit}` : `${Math.round(v).toLocaleString()}${unit}`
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

// フィジカルAIだけの部分（ontology/physical_ai.yaml の分野・段階・会社と、国交省のコンソーシアムの会員）
function physicalAI(p) {
  const a = (h) => `<a href="${esc(h.url)}" target="_blank" rel="noopener">${esc(h.title)}</a>`
  const li = (h) => `<li><span class="bh-meta">${esc(h.media)}・${esc(h.date.replaceAll('-', '/'))}</span>${a(h)}</li>`
  const out = []
  const fs = [...p.fields].sort((x, y) => y.y1 - x.y1)
  out.push(box('どの作業で進んでいるか', '直近1年の見出しと発表の件数（その前の1年）。◎は国交省の重点8分野', `<table class="ttab">${fs.map((f) =>
    `<tr><td>${f.mlit ? '◎ ' : ''}${esc(f.name)}</td><td>${f.y1}</td><td>（${f.y2}）</td></tr>`).join('')}</table><p class="meta"><a href="${esc(p.strategy.url)}" target="_blank" rel="noopener">国交省「${esc(p.strategy.name)}」</a></p>`))
  out.push(box('どの段階か', '直近1年。見出しの言葉から分けたもの', p.stages.filter((s) => s.y1).map((s) =>
    `<details><summary>${esc(s.name)} <b>${s.y1}</b>件</summary><ul class="blist small">${s.latest.map(li).join('')}</ul></details>`).join('')))
  const who = (jp) => p.players.filter((x) => (x.country === '日本') === jp && x.total)
  const table = (L) => `<table class="ttab">${L.map((x) => `<tr><td>${x.latest ? `<a href="${esc(x.latest.url)}" target="_blank" rel="noopener" title="${esc(x.latest.title)}">${esc(x.name)}</a>` : esc(x.name)}<br><small>${x.country === '日本' ? '' : esc(x.country) + '・'}${esc(x.does)}</small></td><td>${x.y1}</td><td>（計 ${x.total}）</td></tr>`).join('')}</table>`
  const part = (L) => table(L.slice(0, 8)) + (L.length > 8 ? `<details><summary>ほか ${L.length - 8}社</summary>${table(L.slice(8))}</details>` : '')
  const none = p.players.filter((x) => !x.total).map((x) => x.name)
  out.push(box('ロボット・建機の会社（国内）', '直近1年の件数（全期間）。名前から最新の記事へ', part(who(true))))
  out.push(box('ロボット・建機の会社（海外）', '直近1年の件数（全期間）。名前から最新の記事へ', part(who(false)) + (none.length ? `<p class="meta">追いかけているが、まだ見出しに出ていない会社: ${none.map(esc).join('、')}</p>` : '')))
  const m = p.members
  if (m) {
    const name = (x) => x[1] ? q(x[0].replace(/^(株式会社|一般社団法人|一般財団法人)|株式会社$/g, ''), esc(x[0]), 'co') : esc(x[0])
    const row = (L) => `<p class="tmem">${L.map(name).join('、')}</p>`
    const g = [['建設機械チーム', m.list.filter((x) => x[2])], ['人力作業の支援チーム', m.list.filter((x) => x[3])], ['一般会員', m.list.filter((x) => !x[2] && !x[3])]]
    out.push(box('国のコンソーシアムの会員', `国交省・${esc(m.asof.replaceAll('-', '/'))}時点 ${m.total}者（公表 ${m.listed}者）`, (m.new.length ? `<p class="bnote">新しく入った: ${m.new.map(esc).join('、')}</p>` : '') +
      g.map(([t, L]) => `<details><summary>${t} <b>${L.length}</b>者</summary>${row(L)}</details>`).join('') + `<p class="meta">出典: <a href="${esc(m.url)}" target="_blank" rel="noopener">国土交通省の会員名簿</a>を加工</p>`))
  }
  const c = p.cases
  out.push(box('国の現場での活用事例', `国交省のまとめ ${c.items.length}件（${esc(c.date.replaceAll('-', '/'))}）`, `<ul class="blist small">${c.items.slice(0, 5).map((x) => `<li><span class="bh-meta">${esc(x[0])}・${esc(x[2])}</span><span class="btitle">${esc(x[3])}</span></li>`).join('')}</ul>
    <details><summary>ほか ${c.items.length - 5}件</summary><ul class="blist small">${c.items.slice(5).map((x) => `<li><span class="bh-meta">${esc(x[0])}・${esc(x[2])}</span><span class="btitle">${esc(x[3])}</span></li>`).join('')}</ul></details><p class="meta">出典: <a href="${esc(c.url)}" target="_blank" rel="noopener">${esc(c.source)}</a></p>`))
  return out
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
  if (ex.physical_ai) mid.unshift(...physicalAI(ex.physical_ai))
  if (ex.papers) {
    const p = ex.papers
    const li = (x) => `<li><span class="bh-meta">${esc(x.journal)}・${esc(x.date.slice(0, 7).replace('-', '/'))}${x.cited ? `・引用 ${x.cited.toLocaleString()}` : ''}</span><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a></li>`
    mid.push(box('論文', `世界の建設ロボット・自動化の論文 計 ${p.n.toLocaleString()}件（年ごと）`, bars(p.years.map((y) => y[1]), p.years.map((y) => `${y[0]}年`), 'short') + `<p class="meta">${p.years[0][0]}〜${p.years.at(-1)[0]}年。出典: <a href="https://www.crossref.org/" target="_blank" rel="noopener">Crossref</a></p>
      <ul class="blist small">${p.latest.slice(0, 4).map(li).join('')}</ul><details><summary>この3年でよく引用された論文</summary><ul class="blist small">${p.cited.map(li).join('')}</ul></details>`))
  }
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
      `<table class="ttab">${s.lines.slice(0, 9).map((ln) => `<tr><td>${esc(ln.label)}</td><td>${statAmt(ln.last[1], s.unit)}</td><td class="${(ln.diff ?? ln.yoy ?? 0) >= 0 ? 'up' : 'down'}">${'diff' in ln ? (ln.diff == null ? '' : `${ln.diff >= 0 ? '+' : ''}${ln.diff.toFixed(1)}pt`) : pct(ln.yoy)}</td></tr>`).join('')}</table><p class="meta">${esc(main.label)}の直近3年（月ごと）。表は最新月と${'diff' in main ? '前年同月との差（ポイント）' : '前年同月比'}</p>`))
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
