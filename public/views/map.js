import { $, esc, link, load, norm, ymd, detail } from './lib.js'

const TILT = .72, U = 2000
const px = lon => ((lon + 180) / 360 * 512 - 440) * U, py = lat => ((1 - Math.asinh(Math.tan(lat * Math.PI / 180)) / Math.PI) / 2 * 512 - 200) * U
const USE = [['住まい', /共同住宅|長屋|寄宿|住宅|マンション/, '#e8590c'], ['オフィス・店', /事務所|店舗|オフィス|物販/, '#1f5fd0'], ['ホテル', /ホテル|宿泊|旅館/, '#b8327a'], ['学校・医療・福祉', /学校|病院|診療|老人|保育|福祉|大学|校舎/, '#0f8a6a'], ['倉庫・工場', /倉庫|工場|データセンター|物流/, '#8a6400'], ['そのほか', /./, '#5a6675']]
const useOf = p => { const t = (p.u || '') + ' ' + (p.k === '届出' ? '' : p.n); return USE.findIndex(u => u[1].test(/データセンター|物流/.test(t) ? 'データセンター' : t)) }
const path = r => { const p = new Path2D(); let x = 0, y = 0; for (let i = 0; i < r.length; i += 2) { x += r[i]; y += r[i + 1]; i ? p.lineTo(x, y) : p.moveTo(x, y) } return p }
const shade = (h, f) => '#' + [1, 3, 5].map(i => Math.round(Math.min(255, parseInt(h.slice(i, i + 2), 16) * f)).toString(16).padStart(2, '0')).join('')
const inside = (r, X, Y) => { let c = false, x = 0, y = 0; const P = []; for (let i = 0; i < r.length; i += 2) { x += r[i]; y += r[i + 1]; P.push([x, y]) } for (let i = 0, j = P.length - 1; i < P.length; j = i++) { const [a, b] = P[i], [d, e] = P[j]; if (b > Y !== e > Y && X < (d - a) * (Y - b) / (e - b) + a) c = !c } return c }

export default async function (el, s, { core, ask, aliases, alive }) {
  const isP = s.kind === 'p', ti = s.kind[0] === 't' ? +s.kind.slice(1) : -1
  const [A, J, D] = await Promise.all([load(`geo/${s.pref}.json`), load('geo/japan.json'), load(isP ? 'views/projects.json' : `views/area/${s.pref}.json`)]); if (!alive()) return
  if (!isP) for (const m of A.m) Object.assign(m, D.m[m.c])   // 形に、業種ごとの会社の数を合わせる
  const cityN = s.city && core.cities.find(x => x[0] === s.city)?.[1], mine = m => m.c === s.city || !!cityN && m.n.startsWith(cityN) && /市.+区$/.test(m.n), at = cityN || A.pref, trade = ti >= 0 ? core.t[ti] : null, many = !!s.city && A.m.filter(mine).length > 1
  // 政令市は区ごとに分かれているので、市の名前でまとめて数える
  let pts, unit, use = s.use ?? -1, sel = null
  if (isP) {
    const al = s.co ? aliases(s.co).map(norm) : null
    pts = D.filter(p => s.co ? p.cc === s.co || al.some(a => norm(p.ct || p.n).includes(a)) : p.pref === A.pref && (!cityN || (p.city || '').includes(cityN)))
      .map(p => ({ x: px(p.lon), y: py(p.lat), h: p.h || (p.f ? p.f * 3.5 : 0), w: p.m ? Math.min(15, 3 + Math.sqrt(p.m) / 28) : 4, u: useOf(p), p }))
  } else {
    const n = m => ti >= 0 ? m.k[ti] : m.t, top = Math.max(...A.m.filter(m => !many || mine(m)).map(n), 1)
    pts = A.m.filter(m => n(m) && (!many || mine(m))).map(m => ({ x: m.x, y: m.y, h: n(m) / top * (innerWidth < 900 ? 105 : 170), w: 8, u: 0, m, n: n(m) })); unit = top
  }
  const G = A.m.map(m => ({ m, p: m.g.map(path) })), O = Object.entries(J).filter(([p]) => p !== s.pref).flatMap(([, g]) => g.map(path)), R = A.r.map(path)

  el.innerHTML = `<div class="mapv"><canvas id="cv" tabindex="0" aria-label="${esc(at)}の地図"></canvas><div class="zoom"><button type="button" id="zi" aria-label="近づく">＋</button><button type="button" id="zo" aria-label="離れる">−</button></div><section class="panel" id="panel"><button type="button" class="grip" id="grip" aria-expanded="false" aria-label="一覧を広げる"></button><div class="pin" id="pin"></div></section></div>`
  const cv = $('#cv'), cx = cv.getContext('2d'), panel = $('#panel'), css = getComputedStyle(el), pal = n => css.getPropertyValue(n).trim()
  let w, h, z, ox, oy, raf = 0, hits = []
  const desk = () => innerWidth >= 900
  const vis = () => pts.filter(p => use < 0 || p.u === use)
  function fit(B, pad = 40) {
    const L = desk() ? 400 : 0, bot = desk() ? 40 : h * .44, tp = isP ? 150 : desk() ? 140 : 100
    z = Math.min((w - L - pad * 2) / (B[2] - B[0]), (h - bot - tp) / ((B[3] - B[1]) * TILT), .6)
    ox = L + (w - L) / 2 - (B[0] + B[2]) / 2 * z; oy = tp + (h - bot - tp) / 2 - (B[1] + B[3]) / 2 * z * TILT
  }
  const bounds = r => { let x = 0, y = 0, o = [1e9, 1e9, -1e9, -1e9]; for (let i = 0; i < r.length; i += 2) { x += r[i]; y += r[i + 1]; o = [Math.min(o[0], x), Math.min(o[1], y), Math.max(o[2], x), Math.max(o[3], y)] } return o }
  function start() {
    if (cityN) return fit(A.m.filter(mine).flatMap(m => m.g).map(bounds).reduce((a, b) => many ? [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[2], b[2]), Math.max(a[3], b[3])] : b[2] - b[0] > a[2] - a[0] ? b : a))
    const q = (k, W) => { const L = (isP && pts.length > 3 ? pts : A.m.map(m => ({ x: m.x, y: m.y, n: m.t }))).map(p => [p[k], p.n || 1]).sort((a, b) => a[0] - b[0]), t = L.reduce((a, b) => a + b[1], 0); let c = 0; for (const [v, n] of L) if ((c += n) >= t * W) return v }
    const e = isP ? .03 : .015, B = [q('x', e), q('y', e), q('x', 1 - e), q('y', 1 - e)], g = Math.max(B[2] - B[0], B[3] - B[1], 60) * .08; fit([B[0] - g, B[1] - g, B[2] + g, B[3] + g], 24)
  }
  function draw() {
    raf = 0; const d = Math.min(devicePixelRatio || 1, 2), c = pal
    cx.setTransform(d, 0, 0, d, 0, 0); cx.fillStyle = c('--sea'); cx.fillRect(0, 0, w, h)
    cx.setTransform(d * z, 0, 0, d * z * TILT, d * ox, d * oy); cx.lineJoin = 'round'
    cx.fillStyle = c('--land2'); O.forEach(p => cx.fill(p))
    for (const g of G) {
      const on = s.city ? mine(g.m) : true, k = !isP && (ti >= 0 ? g.m.k[ti] : g.m.t) / unit
      cx.fillStyle = sel?.m === g.m ? c('--pick') : on ? c('--land') : c('--land1'); g.p.forEach(p => cx.fill(p))
      if (k > .02) { cx.globalAlpha = Math.min(.42, k * .42 + .04); cx.fillStyle = '#e8590c'; g.p.forEach(p => cx.fill(p)); cx.globalAlpha = 1 }
    }
    cx.lineWidth = 1 / z; cx.strokeStyle = c('--edge'); G.forEach(g => g.p.forEach(p => cx.stroke(p)))
    if (z > .03) { cx.lineWidth = 1.4 / z; cx.strokeStyle = c('--rail'); R.forEach(p => cx.stroke(p)) }
    cx.setTransform(d, 0, 0, d, 0, 0)
    const S = p => [p.x * z + ox, p.y * z * TILT + oy], boxes = [], font = c('--sans')
    const label = (t, x, y, col, size, force) => { cx.font = `700 ${size}px ${font}`; const W = cx.measureText(t).width, b = [x - W / 2 - 3, y - size, x + W / 2 + 3, y + 4]; if (!force && boxes.some(o => b[0] < o[2] && b[2] > o[0] && b[1] < o[3] && b[3] > o[1])) return; boxes.push(b); cx.textAlign = 'center'; cx.lineWidth = 3.5; cx.strokeStyle = c('--halo'); cx.strokeText(t, x, y); cx.fillStyle = col; cx.fillText(t, x, y) }
    const on = p => { const [x, y] = S(p); return x > -40 && x < w + 40 && y > -20 && y < h + 220 }
    const V = vis().filter(on).sort((a, b) => a.y - b.y), kH = isP ? Math.min(1.1, .24 + z * 3) : 1
    hits = []
    for (const p of V) {
      const [x, y] = S(p), H = Math.max(isP ? 3 : 2, p.h * kH), r = p.w * (isP ? Math.min(1.5, .42 + z * 4) : 1), me = p === sel, col = me ? '#111111' : isP ? USE[p.u][2] : '#e8590c', e = r * .45
      if (isP && !p.h) { cx.beginPath(); cx.ellipse(x, y, me ? 8 : 5.5, me ? 6 : 4, 0, 0, 7); cx.fillStyle = col; cx.fill(); cx.lineWidth = 1.5; cx.strokeStyle = c('--halo'); cx.stroke(); hits.push([p, x - 8, y - 8, x + 8, y + 8]); continue }
      cx.fillStyle = shade(col, me ? 3 : .7); cx.beginPath(); cx.moveTo(x, y + e); cx.lineTo(x + r, y); cx.lineTo(x + r, y - H); cx.lineTo(x, y - H + e); cx.fill()
      cx.fillStyle = col; cx.beginPath(); cx.moveTo(x, y + e); cx.lineTo(x - r, y); cx.lineTo(x - r, y - H); cx.lineTo(x, y - H + e); cx.fill()
      cx.fillStyle = shade(col, 1.5); cx.beginPath(); cx.moveTo(x, y - H + e); cx.lineTo(x + r, y - H); cx.lineTo(x, y - H - e); cx.lineTo(x - r, y - H); cx.fill()
      hits.push([p, x - r - 4, y - H - e - 4, x + r + 4, y + e + 4])
    }
    const lab = [...V].sort((a, b) => (b === sel) - (a === sel) || b.h - a.h).slice(0, isP ? 5 : 9)
    for (const p of lab) { if (isP && !p.h) continue; const [x, y] = S(p), H = p.h * kH; label(isP ? `${Math.round(p.h)}m` : `${p.m.n} ${p.n.toLocaleString()}`, x, y - H - 9, c('--ink'), 13, p === sel) }
    if (isP && z > .045) A.s.slice(0, z > .12 ? 80 : 24).forEach(([n, X, Y]) => { const [x, y] = S({ x: X, y: Y }); if (x > 0 && x < w && y > 0 && y < h) label(n, x, y + 14, c('--mut'), 11) })
    if (z > .02 && isP && !cityN) A.m.forEach(m => { const [x, y] = S(m); if (x > 0 && x < w && y > 0 && y < h) label(m.n, x, y, c('--mut'), 12) })
  }
  const paint = () => raf ||= requestAnimationFrame(draw)
  function size(first) { const b = cv.parentNode.getBoundingClientRect(), d = Math.min(devicePixelRatio || 1, 2); w = b.width; h = b.height; cv.width = w * d; cv.height = h * d; if (first) start(); paint() }

  const cap = p => p.m ? `${Math.round(p.m).toLocaleString()}㎡` : ''
  const card = p => `<div class="card"><p class="tag" style="--c:${USE[p.u][2]}">${USE[p.u][0]}　${esc(p.p.s || p.p.k)}</p><h2>${esc(p.p.n)}</h2><p class="big">${[p.p.h && `高さ${Math.round(p.p.h)}m`, p.p.f && `${+p.p.f}階`, cap(p.p)].filter(Boolean).join('　') || '規模は見出しに記載なし'}</p>
    <dl>${[['場所', p.p.ad || [p.p.pref, p.p.city].filter(Boolean).join('')], ['使い道', p.p.u], ['建築主', p.p.o], ['設計', p.p.ds], ['施工', p.p.ct], ['着工予定', p.p.a && ymd(p.p.a)], ['届出・報道', ymd(p.p.d)]].filter(r => r[1]).map(r => `<div><dt>${r[0]}</dt><dd>${esc(r[1])}</dd></div>`).join('')}</dl>
    <p class="srcs"><a href="${link(p.p.su)}" target="_blank" rel="noopener">${esc(p.p.sn)}</a>${p.p.cf === 'C' ? '　見出しからの読み取りで、位置は市区町村の代表点です' : ''}</p></div>`
  const muni = m => { const t = ti >= 0 ? m.top[ti] || [] : [...new Set(Object.values(m.top).flat())].sort((a, b) => (D.f[b][1] || 0) - (D.f[a][1] || 0)).slice(0, 6); return `<div class="card"><h2>${esc(m.n)}　${(ti >= 0 ? m.k[ti] : m.t).toLocaleString()}社</h2><p>${trade ? esc(trade) + 'の許可がある会社。' : '建設業許可がある会社。'}資本金が分かる会社を大きい順に並べました。</p><ol class="firms">${t.map(i => `<li><b>${esc(D.f[i][0])}</b><span>${D.f[i][1] ? '資本金' + (D.f[i][1] >= 1e5 ? (D.f[i][1] / 1e5).toLocaleString(undefined, { maximumFractionDigits: 1 }) + '億円' : Math.round(D.f[i][1] / 10).toLocaleString() + '万円') : '資本金は不明'}</span></li>`).join('')}</ol></div>` }
  function side() {
    let H
    if (isP) {
      const V = vis(), hi = [...V].filter(p => p.h).sort((a, b) => b.h - a.h), U2 = USE.map((u, i) => [u, i, pts.filter(p => p.u === i).length]).filter(x => x[2])
      H = `<h1>${s.co ? esc(core.co[s.co]) + 'の物件' : esc(at)}${pts.length ? `${s.co ? '、' : 'に、'}${pts.length}件` : `${s.co ? '' : 'の物件'}はまだありません`}</h1><p>${hi.length ? `柱の高さが建物の高さです。いちばん高いのは${Math.round(hi[0].h)}m。` : ''}${pts.some(p => !p.h) ? '丸は報道の見出しから拾った物件で、高さは分かりません。' : ''}</p>
      ${pts.length ? `<div class="chips"><button type="button" data-u="-1" aria-pressed="${use < 0}">すべて</button>${U2.map(([u, i, n]) => `<button type="button" data-u="${i}" aria-pressed="${use === i}"><i style="background:${u[2]}"></i>${u[0]} ${n}</button>`).join('')}</div>` : '<p>届出を集めているのは東京・横浜・千葉で、ほかは報道の見出しから拾っています。</p>'}
      <ul class="rows">${[...V].sort((a, b) => b.h - a.h || b.p.d.localeCompare(a.p.d)).slice(0, 40).map(p => `<li><button type="button" data-i="${pts.indexOf(p)}"><i style="background:${USE[p.u][2]}"></i><b>${esc(p.p.n)}</b><span>${p.h ? Math.round(p.h) + 'm' : esc(p.p.s || '')}</span></button></li>`).join('')}</ul>`
    } else {
      const sum = pts.reduce((a, p) => a + p.n, 0), C = {}; for (const p of pts) { const k = !many && p.m.n.match(/^(.+?市).+区$/)?.[1] || p.m.n; C[k] = (C[k] || 0) + p.n }
      const L = Object.entries(C).sort((a, b) => b[1] - a[1]), V = [...pts].sort((a, b) => b.n - a.n)
      H = `<h1>${esc(many ? cityN : A.pref)}の${esc(trade || '建設会社')}、${sum.toLocaleString()}社</h1><p>${Math.round(L[0][1] / sum * 100)}%が${esc(L[0][0])}に集まっています。柱の高さが会社の数です。</p><ul class="rows">${V.slice(0, 40).map(p => `<li><button type="button" data-i="${pts.indexOf(p)}"><b>${esc(p.m.n)}</b><em><i style="width:${p.n / V[0].n * 100}%"></i></em><span>${p.n.toLocaleString()}社</span></button></li>`).join('')}</ul>`
    }
    const sw = isP ? `<button type="button" class="sw" id="sw">${esc(A.pref)}の建設会社の数を見る</button>` : core.projects[s.pref] >= 5 ? `<button type="button" class="sw" id="sw">${esc(at)}に建つ建物を見る</button>` : ''
    $('#pin').innerHTML = (sel ? `<button type="button" class="back" id="bk">一覧に戻る</button>${sel.p ? card(sel) : muni(sel.m)}` : H + sw) + detail(isP ? '届出と報道の一覧で見る' : '会社の一覧で見る') + '<p class="cred">地図は国土数値情報（国土交通省）の行政区域・鉄道・駅別乗降客数を加工。建物は東京都・都内の区市（CC BY）・横浜市・千葉市の標識設置届と、業界紙・各社発表の見出し。許可業者は国土交通省と国税庁の公表情報から。</p>'
    panel.scrollTop = 0; $('#pin').scrollTop = 0
  }
  const pick = p => { sel = p; side(); if (p && !desk()) { open(false); const x = p.x * z + ox, y = p.y * z * TILT + oy; if (y > h * .5 || y < 100 || x < 20 || x > w - 20) { ox += w / 2 - x; oy += h * .38 - y } } paint() }
  const open = v => { panel.classList.toggle('open', v); $('#grip').setAttribute('aria-expanded', v); $('#grip').setAttribute('aria-label', v ? '一覧をたたむ' : '一覧を広げる') }
  $('#grip').onclick = () => open(!panel.classList.contains('open'))
  $('#pin').onclick = e => {
    const b = e.target.closest('button'); if (!b) return
    if (b.id === 'bk') pick(null)
    else if (b.id === 'sw') ask(isP ? A.pref + 'の建設会社' : A.pref + (cityN || '') + 'の再開発')
    else if (b.dataset.u) { use = +b.dataset.u; side(); paint() } else if (b.dataset.i) pick(pts[+b.dataset.i])
  }
  // 動かす・広げる
  const zoom = (f, x, y) => { const n = Math.min(3, Math.max(.004, z * f)); f = n / z; ox = x - (x - ox) * f; oy = y - (y - oy) * f; z = n; paint() }
  const P = new Map(); let moved = 0
  cv.onpointerdown = e => { cv.setPointerCapture(e.pointerId); P.set(e.pointerId, [e.offsetX, e.offsetY]); if (P.size === 1) moved = 0 }
  cv.onpointermove = e => {
    const o = P.get(e.pointerId); if (!o) return; const n = [e.offsetX, e.offsetY]
    if (P.size === 1) { ox += n[0] - o[0]; oy += n[1] - o[1]; moved += Math.abs(n[0] - o[0]) + Math.abs(n[1] - o[1]); paint() }
    else { const t = [...P].find(([k]) => k !== e.pointerId)[1], a = Math.hypot(o[0] - t[0], o[1] - t[1]), b = Math.hypot(n[0] - t[0], n[1] - t[1]); moved = 99; if (a > 10) zoom(b / a, (n[0] + t[0]) / 2, (n[1] + t[1]) / 2) }
    P.set(e.pointerId, n)
  }
  cv.onpointerup = e => {
    P.delete(e.pointerId); if (moved > 8 || P.size) return
    const x = e.offsetX, y = e.offsetY, t = [...hits].reverse().find(b => x >= b[1] && x <= b[3] && y >= b[2] && y <= b[4])
    if (t) return pick(t[0])
    if (!isP) { const X = (x - ox) / z, Y = (y - oy) / z / TILT, m = A.m.find(m => m.g.some(r => inside(r, X, Y))), p = m && pts.find(p => p.m === m); if (p) return pick(p) }
    if (sel) pick(null)
  }
  cv.onpointercancel = e => P.delete(e.pointerId)
  cv.addEventListener('wheel', e => { e.preventDefault(); zoom(Math.exp(-e.deltaY * .0016), e.offsetX, e.offsetY) }, { passive: false })
  cv.onkeydown = e => { const k = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key]; if (k) { e.preventDefault(); ox += k[0]; oy += k[1]; paint() } if (e.key === '+') zoom(1.4, w / 2, h / 2); if (e.key === '-') zoom(.7, w / 2, h / 2) }
  $('#zi').onclick = () => zoom(1.6, desk() ? w / 2 + 200 : w / 2, h * .36); $('#zo').onclick = () => zoom(1 / 1.6, desk() ? w / 2 + 200 : w / 2, h * .36)
  if (!isP && s.city && !many) sel = pts.find(p => mine(p.m)) || null
  side(); size(true)
  const ro = new ResizeObserver(() => size(false)); ro.observe(cv.parentNode)
  return () => { ro.disconnect(); cancelAnimationFrame(raf) }
}
