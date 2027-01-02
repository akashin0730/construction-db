// 「つながりをたどる」の画面。質問の読み方 → 図 → 会社ごとの「なぜ」（出典つき）→ 次にたどる質問。中身の計算は trace-core.js
import { $, esc, link, load, detail } from './lib.js'
import { index, plan, run, relax, routes, explain, say, noData, isGuess, KINDS } from './trace-core.js'

const SHOW = 12
const COLOR = { c: '#14171c', o: '#14171c', a: '#9a4a06', t: '#00755c', p: '#b9460a', b: '#0b6f86' }
const TYPE = { c: '会社', o: '会社・大学など', a: '機関', t: '技術', p: '人', b: '物件' }
const fmt = (n) => n.toLocaleString()
let ready = null

const graph = (onto) => (ready ||= load('views/trace.json').then((d) => index(d, onto)).catch((e) => { ready = null; throw e }))

export default async function (el, s, { onto, core, alive }) {
  const G = await graph(onto)
  if (!alive()) return
  const p = plan(G, s.raw)
  if (!p) throw new Error('つながりの質問として読めない')      // 今までの表と一覧で答える（index.js）
  el.innerHTML = '<div class="trace"></div>'
  const box = $('.trace', el)
  p.mode === 'route' ? showRoute(G, p, box, core) : showSet(G, p, box, core)
}

const unread = (p) => p.unread.length ? `<p class="warn">「${p.unread.map(esc).join('」「')}」は条件として読めませんでした。答えには入っていません。</p>` : ''
const ask = (q, why) => `<button type="button" data-q="${esc(q)}">${why ? `<span>${esc(why)}</span>` : ''}<b>${esc(q)}</b></button>`
const GUESS = '<em class="guess">推定</em>'

// 会社の名前。決算などの画面がある会社はその画面へ、ほかは社名で検索
const nodeLink = (G, i) => {
  const n = G.name[i]
  return G.t[i] === 'c' || G.t[i] === 'a' ? `<button type="button" class="nm" data-q="${esc(G.t[i] === 'c' ? n : n + ' 入札')}">${esc(n)}</button>` : `<b class="nm">${esc(n)}</b>`
}
/** 線1本の説明。見出しがあれば出典つきで */
function lineHtml(G, l, me, withFrom = true) {
  const x = explain(G, l.e, l.from), far = G.E.a[l.e] === l.from ? G.E.b[l.e] : G.E.a[l.e]
  // 事実（処分・技術など）は相手が機関や技術、関係は相手が元の会社
  const who = l.from === me ? (['builds', 'designs', 'orders'].includes(x.rel) ? '' : G.name[far]) : withFrom ? `${G.name[l.from]}の${x.label}` : x.label
  const mid = l.mid != null && x.rel !== 'parent' ? `（${G.name[l.mid]}が両方の役員）` : ''
  const items = x.items.slice(0, 3).map((i) => `<li>${i.url ? `<a href="${link(i.url)}" target="_blank" rel="noopener">${esc(i.title)}</a>` : esc(i.title)}<small>${esc([i.date, i.by].filter(Boolean).join('　'))}</small></li>`).join('')
  return `<div class="ln"><p><b>${esc(who)}</b>${esc(mid)} ${esc(x.text)}${x.guess ? GUESS : ''}</p>${items ? `<ul>${items}</ul>` : `<small>${esc(x.src)}</small>`}</div>`
}

// ---------- 条件に合う会社 ----------
function showSet(G, p, box, core) {
  const { list, counts } = run(G, p), missing = noData(G, p), guess = p.steps.filter(isGuess)
  const time = p.since ? `<li class="t"><span>期間</span>${p.since.to ? p.since.from + '年' : p.since.from.replace('-', '年') + (p.since.from.length > 4 ? '月' : '年') + 'から'}（日付のある線だけに効きます）</li>` : ''
  const steps = p.steps.map((s, k) => `<li><span>${k ? (s.type === 'chain' || s.type === 'rel' && !s.of ? 'そこから' : s.or ? 'または' : 'そのうち') : 'まず'}</span><b>${esc(say(G, s))}</b><i>${missing.length ? 'データなし' : fmt(counts[k]) + '社'}</i></li>`).join('')
  const head = `<h1>${list.length ? `${guess.length ? `候補の上位${fmt(list.length)}社` : p.steps.some((s) => s.rel === 'near') && list.length >= 40 ? `つながりの強い上位${fmt(list.length)}社` : `${fmt(list.length)}社あります`}` : missing.length ? 'まだ答えられません' : '当てはまる会社はありません'}</h1>
    <ol class="steps2" aria-label="質問の読み方">${steps}${time}</ol>${unread(p)}`
  if (!list.length) {
    const r = missing.length ? [] : relax(G, p)
    box.innerHTML = `${head}${missing.length ? `<p class="warn">${missing.map(esc).join('、')}のデータは、このDBにまだ入っていません。0社という意味ではありません。</p>` : ''}
      ${r.length ? `<h2>条件を1つ外すと</h2><ul class="loose">${r.map((x) => `<li>「${esc(say(G, x.without))}」を外す <b>${fmt(x.n)}社</b><button type="button" data-k="${p.steps.indexOf(x.without)}">見る</button></li>`).join('')}</ul>` : ''}
      <p class="note">このDBに線が無いだけで、実際には関係があることもあります。</p>${foot(G)}`
    box.querySelectorAll('.loose [data-k]').forEach((b) => b.addEventListener('click', () => { showSet(G, { ...p, steps: p.steps.filter((_, j) => j !== +b.dataset.k) }, box, core); scrollTo({ top: 0 }) }))
    return
  }
  const weak = list.slice(0, SHOW).some(([, x]) => x.ev.some((v) => v.links?.some((l) => G.E.c[l.e] === 'C')))
  box.innerHTML = `${head}${guess.length ? `<p class="warn">${guessNote(G, guess[0].rel)}</p>` : ''}
    <div class="dia" id="dia"></div>
    <ol class="hits">${list.slice(0, SHOW).map(hit).join('')}</ol>
    ${list.length > SHOW ? `<button type="button" class="detail-link" id="mo">残り${fmt(Math.min(list.length, 200) - SHOW)}社も見る</button>` : ''}
    <h2>ここから、さらにたどる</h2><div class="ask">${nextAsk(G, p, list, core).map(([q, why]) => ask(q, why)).join('')}</div>
    <p class="note">${weak ? '「推定」は、見出しの言葉や略称から読み取った線です。' : ''}並び順は、線の多さ・新しさではなく「条件ごとの線の強さ（件数や割合）」の合計です。</p>${foot(G)}`
  function hit([i, x], k) {
    const pref = G.pref[i] >= 0 ? G.doc.prefs[G.pref[i]] : ''
    const ev = x.ev.map((v) => {
      const s = p.steps[v.s], head = p.steps.length > 1 && !isGuess(s) && !(s.type === 'rel' && s.of) ? `<h3>${esc(say(G, s))}</h3>` : ''
      const why = [v.why, ...(v.reasons || [])].filter(Boolean).map((w) => `<p class="why">${esc(w)}</p>`).join('')
      // もう1段たどった先は、間の会社がなぜ入ったかも1行で
      const links = (v.links || []).slice(0, 3).map((l) => lineHtml(G, l, i) + (v.prev ? back(l, v.prev) : '')).join('')
      const more = (v.links || []).length > 3 ? `<small>ほか${v.links.length - 3}本の線</small>` : ''
      return why || links ? `<div class="ev">${head}${why}${links}${more}</div>` : ''
    }).join('')
    return `<li><h2><span>${k + 1}</span>${nodeLink(G, i)}<small>${esc([pref, G.doc.attr.listed[i] === '1' ? '上場' : ''].filter(Boolean).join('・'))}</small></h2>${ev}</li>`
  }
  function back(l, prev) {
    const v = prev.get?.(l.from)?.ev?.find((v) => v.links?.length || v.why)
    if (!v) return ''
    const m = v.links?.[0]
    if (!m) return `<small class="via">${esc(G.name[l.from])}: ${esc(v.why)}</small>`
    const x = explain(G, m.e, m.from), far = G.E.a[m.e] === m.from ? G.E.b[m.e] : G.E.a[m.e]
    return `<small class="via">${esc(G.name[l.from])}は、${esc(m.from === l.from ? `${G.name[far]} ${x.items[0]?.title || x.text}` : `${G.name[m.from]}の${x.label} ${x.text}`)}</small>`
  }
  $('#mo', box)?.addEventListener('click', (e) => { $('.hits', box).insertAdjacentHTML('beforeend', list.slice(SHOW, 200).map((h, k) => hit(h, k + SHOW)).join('')); e.target.remove() })
  diagram(G, p, list, $('#dia', box))
}

function guessNote(G, rel) {
  const c = G.doc.check
  if (rel === 'nextRival') return `推定です。「同じ相手とよく競っているのに、まだ同じ入札で当たっていない会社」を出しています。${c ? `過去の入札で試すと、上位5社に挙げた会社の${Math.round(c.precision_at_5 * 100)}%と、その後に本当に競いました（同じ県の会社から適当に選ぶと${(c.same_pref * 100).toFixed(0)}%。${fmt(c.firms)}社で確認）。` : ''}`
  if (rel === 'candidate') return '推定です。必要な技術を持つこと、間に共通の相手がいることから出した候補で、提携の話があるという意味ではありません。'
  if (rel === 'similar') return '推定です。業界・技術・発注者・競争相手の重なりが大きい順です。会社の規模や業績は見ていません。'
  return ''
}

// ---------- 道すじ ----------
function showRoute(G, p, box, core) {
  const { direct, found } = routes(G, p.a, p.b), A = G.name[p.a], B = G.name[p.b], n = direct.length
  const step = (x) => {
    const v = explain(G, x.e, x.from)
    return `<li class="eg"><p><b>${esc(v.label)}</b> ${esc(v.text)}${v.guess ? GUESS : ''}</p>${v.items[0]?.url ? `<a href="${link(v.items[0].url)}" target="_blank" rel="noopener">${esc(v.items[0].title)}</a>` : `<small>${esc(v.src)}</small>`}</li><li class="nd" style="--c:${COLOR[G.t[x.to]]}"><small>${TYPE[G.t[x.to]]}</small>${nodeLink(G, x.to)}</li>`
  }
  const start = `<li class="nd" style="--c:${COLOR[G.t[p.a]]}"><small>${TYPE[G.t[p.a]]}</small>${nodeLink(G, p.a)}</li>`
  const best = found[0]?.steps.length
  box.innerHTML = `<h1>${esc(A)}と${esc(B)}は、${n ? '直接つながっています' : found.length ? `間に${best - 1}つおいて、つながります` : 'つながりが見つかりません'}</h1>${unread(p)}
    ${n ? `<div class="ev direct">${direct.map((e) => lineHtml(G, { e, from: p.a }, null, false)).join('')}</div>` : ''}
    ${found.length ? `<h2>${n ? '間に入る会社・技術をたどる道すじ' : '近い道すじ'}</h2><div class="routes">${found.map((f) => `<ol class="route">${start}${f.steps.map(step).join('')}</ol>`).join('')}</div>` : n ? '' : '<p class="note">4つ先までたどりました。このDBに線が無いだけで、実際には関係があることもあります。</p>'}
    <h2>ここから、さらにたどる</h2><div class="ask">${[G.t[p.a] === 'c' && G.t[p.b] === 'c' && [`${A}と${B}の共通の競合`, '両方と入札で競う会社'], G.t[p.a] === 'c' && [`${A}とつながりの強い会社`, '線の多い順に'], G.t[p.b] === 'c' && [`${B}とつながりの強い会社`, '線の多い順に'], G.t[p.a] === 'c' && [`${A}と組む候補`, '足りない技術を持つ会社']].filter(Boolean).map(([q, w]) => ask(q, w)).join('')}</div>
    <p class="note">近い順です。資本や協業は近く、同じ技術・同じ発注者というだけの線は遠く数えます。道すじがあることは、取引があるという意味ではありません。</p>${foot(G)}`
}

// ---------- 図 ----------
// 上位の会社まで、どの線を通って来たかを左から右へ。列 = たどった段、右端 = 事実（技術・処分した機関など）
function diagram(G, p, list, el) {
  const small = innerWidth < 700, top = list.slice(0, small ? 6 : 8), col = new Map(), edges = new Map()
  const last = p.steps.reduce((n, s) => n + (s.type === 'chain' || s.type === 'rel' && !s.of ? 1 : 0), 0) + 1
  const put = (i, c) => { if (!col.has(i)) col.set(i, c) }
  const line = (a, b, e, extra) => { const k = a + '|' + b; if (!edges.has(k)) edges.set(k, { a, b, e, extra }) }
  top.forEach(([i]) => put(i, last))
  const walk = (i, x, c, n) => {
    for (const v of x.ev) for (const l of (v.links || []).slice(0, n)) {
      const far = G.E.a[l.e] === l.from ? G.E.b[l.e] : G.E.a[l.e]
      if (l.from === i) { if (c === last && G.t[far] !== 'b') { put(far, last + 1); line(i, far, l.e) } continue }
      if (c - 1 < 0) continue
      put(l.from, c - 1); line(l.from, i, l.e)
      const q = v.prev?.get?.(l.from)
      if (q && c > 1) walk(l.from, q, c - 1, 1)
    }
  }
  top.forEach(([i, x]) => walk(i, x, last, 2))
  for (const s of p.steps) if (isGuess(s) && s.of) for (const o of s.of) { put(o, 0); top.forEach(([i, x]) => { if (!x.ev.some((v) => v.links?.some((l) => l.from !== i))) line(o, i, null) }); for (const [i, c] of [...col]) if (c === last - 1 && i !== o && last === 1) { col.set(i, 0.5); const e = G.adj[o].find((e) => G.E.a[e] === i || G.E.b[e] === i); if (e != null) line(o, i, e) } }
  const at = [...new Set(col.values())].sort((a, b) => a - b)
  if (at.length < 2 || !edges.size) return el.remove()
  const C = at.map((c) => [...col].filter(([, v]) => v === c).map(([i]) => i))
  // 交わりを減らす: 左の列の並びの平均で並べ替え
  const rank = new Map(C.flatMap((l) => l.map((i, k) => [i, k / l.length])))
  for (let r = 0; r < 4; r++) for (const l of C) {
    if (l.includes(top[0][0])) continue
    const m = new Map(l.map((i) => { const ys = [...edges.values()].flatMap((e) => e.a === i ? [rank.get(e.b)] : e.b === i ? [rank.get(e.a)] : []); return [i, ys.length ? ys.reduce((a, b) => a + b) / ys.length : 1] }))
    l.sort((a, b) => m.get(a) - m.get(b)); l.forEach((i, k) => rank.set(i, k / l.length))
  }
  const CAP = small ? 9 : 12, rows = Math.max(...C.map((l) => Math.min(CAP, l.length))), H = rows * (small ? 50 : 46) + 16, W = el.clientWidth, cw = W / C.length, nw = Math.min(small ? cw - 14 : cw * 0.62, 190), pos = new Map()
  C.forEach((l, c) => l.slice(0, CAP).forEach((i, k, a) => pos.set(i, [c * cw + (c ? (c === C.length - 1 ? cw - nw : (cw - nw) / 2) : 0), (k + 0.5) * H / a.length])))
  const svg = [...edges.values()].filter((e) => pos.has(e.a) && pos.has(e.b)).map(({ a, b, e }) => {
    const [[xa, y1], [xb, y2]] = [pos.get(a), pos.get(b)], x1 = xa + nw, mx = (x1 + xb) / 2
    return `<path d="M${x1} ${y1}C${mx} ${y1} ${mx} ${y2} ${xb} ${y2}"${e == null || G.E.c[e] === 'C' ? ' stroke-dasharray="4 4"' : ''}><title>${esc(e == null ? '推定' : `${KINDS[G.E.rel[e]].name} ${explain(G, e, a).text}`)}</title></path>`
  }).join('')
  el.style.height = H + 'px'
  el.innerHTML = `<svg viewBox="0 0 ${W} ${H}" aria-hidden="true">${svg}</svg>${[...pos].map(([i, [x, y]]) => `<span style="left:${x}px;top:${y}px;width:${nw}px;--c:${COLOR[G.t[i]]}"${col.get(i) === last ? ' class="on"' : ''} title="${esc(G.name[i])}">${esc(G.name[i])}</span>`).join('')}`
  el.setAttribute('role', 'img')
  el.setAttribute('aria-label', `上位${top.length}社までの線のつながり図。中身は下の一覧にあります`)
}

// ---------- 次の質問 ----------
function nextAsk(G, p, list, core) {
  const first = list.find(([i]) => G.t[i] === 'c'), out = [], n = first && G.name[first[0]], s0 = p.steps[0]
  const base = s0.of?.length === 1 && G.t[s0.of[0]] === 'c' ? G.name[s0.of[0]] : null
  const tech = p.steps.find((s) => s.type === 'tech' || s.tech), word = tech && say(G, { type: 'tech', ids: tech.ids || tech.tech }).replace('を手がける', '')
  if (n && base && n !== base) out.push([`${base}と${n}のつながり`, '2社の間をたどる'])
  if (n) out.push([`${n}とつながりの強い会社`, '線の多い順に'], [`${n}に似た会社`, '業界・技術・相手の重なりから'])
  if (word && n) out.push([`${n}と${word}で組む候補`, '間に共通の相手がいる会社'])
  if (word && !p.steps.some((s) => s.fact === 'won')) out.push([`${word}に強くて公共工事を受注している会社`, '国と自治体の入札結果と重ねる'])
  if (base && !p.steps.some((s) => s.fact === 'sanction')) out.push([`${base}と競合していて処分を受けた会社`, '入札の相手と行政処分を重ねる'])
  if (base && s0.rel !== 'nextRival') out.push([`${base}と次に競いそうな会社`, 'まだ当たっていない相手を推定'])
  return out.slice(0, 6)
}
const foot = (G) => `<p class="note">線のもと: 有価証券報告書、国と自治体の入札結果、国土交通省のネガティブ情報とフィジカルAIコンソーシアムの会員名簿、Gビズインフォ（経済産業省）、法人番号公表サイト、標識設置届、業界紙と各社の見出し。特許は2014〜2023年の出願で、会社ごとに新しい40件までを技術に分けています。役員は役職と氏名だけを使っています。</p>${detail('今までの表・関係図で見る')}`
