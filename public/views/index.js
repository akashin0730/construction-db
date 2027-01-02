// 検索結果の5つの画面の出し入れ。質問がどの画面に合うかは read.js、画面の中身は story.js・race.js・map.js・news.js・trace.js。
// データ（data/views/。scripts/views_export.py が公開時に作る）が無いときは何も出さず、app.js の今までの結果に任せる。
import { parse } from '../ontology.js'
import { load } from './lib.js'
import { read, siblings } from './read.js'
import story from './story.js'
import race from './race.js'
import map from './map.js'
import news from './news.js'
import trace from './trace.js'

const VIEWS = { story, race, map, news, trace }
const TABS = {
  story: ['会社', '<path d="M5 21V4h9v17M14 9h5v12M8 8h3M8 12h3M8 16h3"/>'],
  race: ['比べる', '<path d="M4 6h15M4 12h10M4 18h6"/>'],
  map: ['地図', '<path d="M12 21s7-6 7-11a7 7 0 0 0-14 0c0 5 7 11 7 11z"/><circle cx="12" cy="10" r="2.5"/>'],
  news: ['動き', '<path d="M4 5h13v14H6a2 2 0 0 1-2-2zM17 9h3v8a2 2 0 0 1-2 2M7 9h7M7 13h7M7 16h4"/>'],
  trace: ['つながり', '<circle cx="5" cy="6" r="2.5"/><circle cx="19" cy="8" r="2.5"/><circle cx="11" cy="19" r="2.5"/><path d="M7.5 6.3l9 1.4M6 8.3l4 8.4M17.6 10.1l-5.2 6.8"/>'],
  detail: ['詳しく', '<path d="M4 5h16v14H4zM4 10h16M4 14.5h16M10 10v9"/>'],
}

/** ask(質問, 詳しく見るか) は app.js の検索。onto はオントロジー、skip(P, 質問) は今までの画面が専用に答える質問か */
export function setupViews({ onto, ask, skip }) {
  const themes = Object.fromEntries(onto.data.themes.map(t => [t.id, t.name]))
  const aliases = c => { const x = onto.companyByCorp.get(c); return x ? [x.short, ...(x.aliases || [])].filter(a => a.length > 1) : [] }
  const nav = Object.assign(document.createElement('nav'), { id: 'modes', hidden: true })
  nav.setAttribute('aria-label', '同じ話題の見方を変える')
  document.body.append(nav)
  let el = null, leave = null, token = 0

  function close() {
    token++
    leave?.(); leave = null
    el?.remove(); el = null
    nav.hidden = true
    delete document.body.dataset.v
    document.body.classList.remove('has-modes')
  }
  function tabs(s, core, now) {
    const to = siblings(s, core, themes)
    nav.innerHTML = Object.entries(TABS).filter(([k]) => to[k] || k === 'detail').map(([k, [name, icon]]) => `<button type="button" data-k="${k}"${k === now ? ' aria-current="page"' : ''}><svg viewBox="0 0 24 24" aria-hidden="true">${icon}</svg>${name}</button>`).join('')
    nav.onclick = e => { const k = e.target.closest('button')?.dataset.k; if (k && k !== now) k === 'detail' ? ask(s.raw, true) : ask(to[k]) }
    nav.hidden = false
    document.body.classList.add('has-modes')
  }
  /** 合う画面があれば出して true。detail なら画面は出さず、見方のボタンだけ置いて false */
  async function open(raw, detail) {
    close()
    const my = token, alive = () => my === token
    const P = parse(onto, raw)
    if (skip(P, raw)) return false
    let core
    try { core = await load('views/core.json') } catch { return !alive() }
    if (!alive()) return true
    const s = read(P, raw, core, themes, onto.data.tech)
    if (!s) return false
    if (detail) { tabs(s, core, 'detail'); return false }
    el = Object.assign(document.createElement('section'), { id: 'view', innerHTML: '<p class="wait">読み込んでいます</p>' })
    el.setAttribute('aria-label', TABS[s.v][0])
    document.getElementById('app').after(el)
    document.body.dataset.v = s.v
    scrollTo({ top: 0, behavior: 'instant' })
    tabs(s, core, s.v)
    el.onclick = e => {
      const b = e.target.closest('[data-q],[data-detail]')
      if (b) 'detail' in b.dataset ? ask(s.raw, true) : ask(b.dataset.q)
    }
    try {
      const off = await VIEWS[s.v](el, s, { core, themes, aliases, ask, alive, onto: onto.data, groupOf: c => core.groups.find(g => g.m.includes(c) && g.m.length > 2) })
      if (alive()) leave = off; else off?.()
    } catch (e) {
      console.warn(e)
      if (alive()) { close(); return false }
    }
    return true
  }
  return { open, close }
}
