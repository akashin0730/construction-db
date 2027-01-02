import { $, $$, esc, link, load, norm, md, detail } from './lib.js'

const TRADE = new Set(['建設通信新聞', '日刊建設工業新聞'])
const STEADY = '日刊建設工業新聞'   // 割合は、26週を通して集めているこの1紙だけで数える（もう1紙は9月から）
const ROUTINE = /^移転|人事[／/異・]|^人事|叙位|訃報|週間|今週の|お知らせ|入札公告|開札|本紙|^\S{0,4}面$/
const monday = d => { const t = new Date(d + 'T00:00:00Z'); t.setUTCDate(t.getUTCDate() - (t.getUTCDay() + 6) % 7); return t.toISOString().slice(0, 10) }
const grams = s => { const t = norm(s).replace(/[^\p{L}\p{N}]/gu, ''), o = new Set(); for (let i = 0; i < t.length - 1; i++) o.add(t.slice(i, i + 2)); return o }
const wide = s => s.replace(/[!-~]/g, c => /[A-Za-z]/.test(c) ? c : String.fromCharCode(c.charCodeAt(0) + 0xfee0))

/** その週でいちばん多くの見出しと話題が重なる記事を一面にする。word（質問に出てきた言葉）を含む見出しがあれば、その中から選ぶ */
function edit(list, word) {
  const L = list.slice(0, 260).map(r => ({ r, g: grams(r[1]), n: 0, k: [] }))
  for (let i = 0; i < L.length; i++) for (let j = i + 1; j < L.length; j++) {
    let c = 0; for (const x of L[i].g) if (L[j].g.has(x)) c++
    const sim = c / (L[i].g.size + L[j].g.size - c || 1)
    if (sim > .2) { L[i].n += sim; L[j].n += sim; L[i].k.push(j); L[j].k.push(i) }
  }
  const lead = L.filter(x => !ROUTINE.test(x.r[1]) && x.r[1].length > 9), paper = lead.filter(x => TRADE.has(x.r[2])), said = word ? lead.filter(x => norm(x.r[1]).includes(word)) : [], ok = said.length ? said : paper.length ? paper : lead, top = (ok.length ? ok : L).reduce((a, b) => b.n > a.n ? b : a)
  const same = new Set(top.k), rest = L.filter((x, i) => x !== top && !same.has(i))
  return { top: top.r, same: top.k.map(i => L[i].r), rest: [...rest.filter(x => !ROUTINE.test(x.r[1])).sort((a, b) => b.n - a.n), ...rest.filter(x => ROUTINE.test(x.r[1]))].map(x => x.r).concat(list.slice(260)) }
}

export default async function (el, s, { core, themes, aliases, alive }) {
  const doc = await load('views/news.json'); if (!alive()) return
  const all = doc.rows.map(([d, t, m, u, tail, h, c]) => [d, t, m, doc.urls[u] + tail, h, c])
  const words = s.word ? norm(s.word).replace(/の/g, ' ').split(' ').filter(Boolean) : [], al = s.co ? aliases(s.co).map(norm) : []
  const hit = r => s.theme ? r[4].split(',').includes(s.theme) : s.co ? r[5].includes(s.co) || al.some(a => a.length > 2 && norm(r[1]).includes(a)) : words.every(w => norm(r[1]).includes(w))
  const topic = s.theme ? themes[s.theme] : s.co ? core.co[s.co] : s.word
  const by = new Map(), total = new Map(), mine = new Map()
  for (const r of all) {
    const w = monday(r[0]), h = hit(r)
    if (!by.has(w)) by.set(w, [])
    if (h) by.get(w).push(r)
    if (r[2] === STEADY) { total.set(w, (total.get(w) || 0) + 1); if (h) mine.set(w, (mine.get(w) || 0) + 1) }
  }
  const weeks = [...by.keys()].sort(), W = weeks.filter(w => by.get(w).length)
  if (!W.length) { el.innerHTML = `<section class="paper"><article class="sheet"><h1 class="none">「${esc(topic)}」の見出しは、直近26週にありません</h1><p>別の言葉でも聞けます。</p><p class="try">${['人手不足の動向', 'データセンター', 'フィジカルAI'].map(q => `<button type="button" data-q="${q}">${q}</button>`).join('')}</p>${detail('ほかの期間・海外も含めて探す')}</article></section>`; return }
  const share = w => total.get(w) ? (mine.get(w) || 0) / total.get(w) : 0, top = Math.max(...weeks.map(share), 1e-9)
  el.innerHTML = `<div class="scrub"><div class="sin"><p id="sl"></p><button type="button" id="pv" aria-label="前の週">←</button><div class="wk" id="wk">${weeks.map(w => `<button type="button" data-w="${w}" ${by.get(w).length ? '' : 'disabled'} aria-label="${md(w)}の週 ${by.get(w).length}本"><i style="height:${Math.max(4, share(w) / top * 100)}%"></i></button>`).join('')}</div><button type="button" id="nx" aria-label="次の週">→</button></div></div>
    <section class="paper"><div class="pages" id="pages" tabindex="0" aria-label="週ごとの紙面">${W.map(w => `<article class="sheet" data-w="${w}"></article>`).join('')}</div></section>`
  const box = $('#pages'), sheets = $$('.sheet', box); let cur = -1
  const a = (r, tag, cls = '') => `<${tag} class="${cls}"><a href="${link(r[3])}" target="_blank" rel="noopener">${esc(r[1])}</a></${tag}><p class="src">${md(r[0])}　${esc(r[2])}</p>`
  const fill = i => {
    const e = sheets[i]; if (!e || e.dataset.ok) return; e.dataset.ok = 1
    const L = by.get(W[i]), { top: t, same, rest } = edit(L, s.said && norm(s.said)), cos = new Map()
    for (const r of L) for (const c of r[5].split(/[,; |]/)) if (core.co[c] && c !== s.co) cos.set(c, (cos.get(c) || 0) + 1)
    const C = [...cos].sort((x, y) => y[1] - x[1]).slice(0, 5), big = rest.slice(0, 2), mid = rest.slice(2, 12), more = rest.slice(12, 60)
    e.innerHTML = `<header><b>建設週報</b><p>${esc(topic)}<br><span>${W[i].slice(0, 4)}年${md(W[i])}からの週</span> <span>${L.length}本</span></p></header>
      <div class="front"><h1><a href="${link(t[3])}" target="_blank" rel="noopener">${esc(wide(t[1].length > 46 ? t[1].slice(0, 45) + '…' : t[1]))}</a></h1>
      <div class="side"><p class="src">${md(t[0])}　${esc(t[2])}</p>${same.length ? `<p class="why">この週、いちばん多くの見出しが重なった話題。ほかに${same.length}本。</p>${same.slice(0, 3).map(r => a(r, 'h3')).join('')}` : big.map(r => a(r, 'h3')).join('')}</div></div>
      ${same.length && big.length ? `<div class="two">${big.map(r => `<div>${a(r, 'h2')}</div>`).join('')}</div>` : ''}
      ${C.length ? `<div class="cos"><p>この週よく出た会社</p>${C.map(([c, n]) => `<button type="button" data-q="${esc(core.co[c])}">${esc(core.co[c])} ${n}本</button>`).join('')}</div>` : ''}
      ${mid.length ? `<div class="cols">${mid.map(r => `<div>${a(r, 'h3')}</div>`).join('')}</div>` : ''}
      ${more.length ? `<details><summary>ほか${more.length}本${rest.length > 60 ? '（新しい順ではなく話題の重なり順）' : ''}</summary><div class="cols">${more.map(r => `<div>${a(r, 'h3')}</div>`).join('')}</div></details>` : ''}
      ${s.theme === 'physical_ai' ? `<p class="try"><button type="button" data-q="フィジカルAIの深掘り">分野・会社・国の動きのまとめを見る</button></p>` : ''}
      <footer>見出しとリンクだけを載せています。本文は各媒体で読めます。${detail('ほかの期間・海外の見出し・関係図を見る')}</footer>`
  }
  const set = i => {
    if (i === cur || !W[i]) return; cur = i; [i, i - 1, i + 1].forEach(fill)
    box.style.height = sheets[i].offsetHeight + 'px'
    $$('#wk button').forEach(b => b.classList.toggle('on', b.dataset.w === W[i]))
    $('#sl').textContent = `${md(W[i])}の週　${STEADY}の見出しの${(share(W[i]) * 100).toFixed(1)}%`
    $('#pv').disabled = i === 0; $('#nx').disabled = i === W.length - 1
  }
  const to = (i, smooth = true) => { if (!sheets[i]) return; fill(i); box.scrollTo({ left: sheets[i].offsetLeft - box.offsetLeft, behavior: smooth && !matchMedia('(prefers-reduced-motion:reduce)').matches ? 'smooth' : 'instant' }); if (!smooth) set(i) }
  box.onscroll = () => set(Math.round(box.scrollLeft / box.clientWidth))
  $('#wk').onclick = e => { const w = e.target.closest('button')?.dataset.w; if (w) to(W.indexOf(w)) }
  $('#pv').onclick = () => to(cur - 1); $('#nx').onclick = () => to(cur + 1)
  box.onkeydown = e => { if (e.key === 'ArrowLeft') { e.preventDefault(); to(cur - 1) } if (e.key === 'ArrowRight') { e.preventDefault(); to(cur + 1) } }
  let st = W.length - 1; while (st > 0 && by.get(W[st]).length < 8) st--
  if (by.get(W[st]).length < 8) st = W.length - 1
  to(st, false)
  const ro = new ResizeObserver(() => { box.style.height = sheets[cur].offsetHeight + 'px' }); sheets.forEach(k => ro.observe(k))
  let bw = box.clientWidth; const onr = () => { if (box.clientWidth !== bw) { bw = box.clientWidth; const k = cur; box.scrollTo({ left: k * bw, behavior: 'instant' }) } }
  addEventListener('resize', onr)
  return () => { ro.disconnect(); removeEventListener('resize', onr) }
}
