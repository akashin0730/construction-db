// 小さなグラフ部品（ライブラリなし）。棒・縦棒は HTML、折れ線は SVG。
// 色は1系列なら --series-1、複数系列は決まった順（SERIES）で、順位ではなく会社に付ける。
// どの印にもマウスを乗せる（スマホは触る）と数値が出る（data-tip）。

export const SERIES = ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647']
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))

// ---------- ツールチップ（ページに1つ） ----------
let tip = null
export function ensureTip() {
  if (tip) return
  tip = document.createElement('div')
  tip.className = 'viz-tip'
  tip.hidden = true
  document.body.appendChild(tip)
  const show = (e) => {
    const t = e.target.closest?.('[data-tip]')
    if (!t) { tip.hidden = true; return }
    tip.innerHTML = t.dataset.tip
    tip.hidden = false
    const x = e.clientX ?? t.getBoundingClientRect().left, y = e.clientY ?? t.getBoundingClientRect().top
    const w = tip.offsetWidth, h = tip.offsetHeight
    tip.style.left = Math.max(8, Math.min(innerWidth - w - 8, x + 14)) + 'px'
    tip.style.top = (y - h - 12 < 8 ? y + 16 : y - h - 12) + 'px'
  }
  document.addEventListener('pointermove', show, { passive: true })
  document.addEventListener('pointerdown', show, { passive: true })
  document.addEventListener('scroll', () => { tip.hidden = true }, { passive: true })
}

// ---------- 横棒（ランキング） ----------
// items: [{ label, value, text?, sub?, key? }]。負の値があればゼロ線を真ん中寄りに置く
export function barChart(items, { title = '', note = '', fmt = (v) => v, color = SERIES[0], onClick = null } = {}) {
  ensureTip()
  const xs = items.filter((x) => x.value != null && isFinite(x.value))
  if (!xs.length) return ''
  const max = Math.max(0, ...xs.map((x) => x.value)), min = Math.min(0, ...xs.map((x) => x.value))
  const span = max - min || 1
  const zero = (-min / span) * 100
  const rows = xs.map((x) => {
    const w = Math.abs(x.value) / span * 100
    const left = x.value >= 0 ? zero : zero - w
    const text = x.text ?? fmt(x.value)
    const tipHtml = `<b>${esc(x.label)}</b><br>${esc(text)}${x.sub ? `<br><span>${esc(x.sub)}</span>` : ''}`
    return `<div class="bar-row" data-tip="${esc(tipHtml)}">
      <span class="bar-label">${x.key && onClick ? `<button type="button" class="link" data-corp="${esc(x.key)}">${esc(x.label)}</button>` : esc(x.label)}</span>
      <span class="bar-track"><span class="bar-fill${x.value < 0 ? ' neg' : ''}" style="left:${left}%;width:${Math.max(w, 0.6)}%;--c:${color}"></span>${min < 0 ? `<span class="bar-zero" style="left:${zero}%"></span>` : ''}</span>
      <span class="bar-value">${esc(text)}</span></div>`
  }).join('')
  return `<figure class="viz">${title ? `<figcaption>${esc(title)}${note ? ` <span class="meta">${esc(note)}</span>` : ''}</figcaption>` : ''}<div class="bars">${rows}</div></figure>`
}

// ---------- 縦棒（推移・件数） ----------
// items: [{ label, value, text? }]
export function columnChart(items, { title = '', note = '', fmt = (v) => v, color = SERIES[0], height = 140, labelEvery = 1, showValues = false } = {}) {
  ensureTip()
  if (!items.some((x) => x.value != null)) return ''
  const vals = items.map((x) => x.value ?? 0)
  const max = Math.max(0, ...vals), min = Math.min(0, ...vals)
  const span = max - min || 1
  const zero = (max / span) * 100  // 上からの位置
  const cols = items.map((x, i) => {
    const v = x.value
    const h = v == null ? 0 : Math.abs(v) / span * 100
    const top = v == null ? zero : v >= 0 ? zero - h : zero
    const text = v == null ? '—' : (x.text ?? fmt(v))
    return `<div class="col" data-tip="${esc(`<b>${esc(x.label)}</b><br>${esc(text)}`)}">
      <span class="col-plot">${v == null ? '' : `<span class="col-fill${v < 0 ? ' neg' : ''}" style="top:${top}%;height:${Math.max(h, 0.8)}%;--c:${color}"></span>`}
      ${showValues && v != null ? `<span class="col-val" style="top:calc(${v >= 0 ? top : top + h}% ${v >= 0 ? '- 16px' : '+ 2px'})">${esc(text)}</span>` : ''}</span>
      <span class="col-label">${i % labelEvery === 0 || i === items.length - 1 ? esc(x.label) : ''}</span></div>`
  }).join('')
  return `<figure class="viz">${title ? `<figcaption>${esc(title)}${note ? ` <span class="meta">${esc(note)}</span>` : ''}</figcaption>` : ''}
    <div class="cols${min < 0 ? ' has-neg' : ''}" style="--h:${height}px">${min < 0 ? `<span class="col-zero" style="top:calc(var(--h) * ${(zero / 100).toFixed(4)})"></span>` : ''}${cols}</div></figure>`
}

// ---------- 折れ線（複数社の推移） ----------
// series: [{ name, color, points: [{ x, y }] }]、xs: x の並び。描く先の幅に合わせて描き直す
export function lineChart(el, series, xs, { fmt = (v) => v, height = 230, zero = true } = {}) {
  ensureTip()
  const draw = () => {
    const W = Math.max(280, el.clientWidth), H = height
    const narrow = W < 520
    const m = { l: 8, r: narrow ? 8 : 112, t: 12, b: 26 }
    const all = series.flatMap((s) => s.points.map((p) => p.y)).filter((v) => v != null)
    if (!all.length) { el.innerHTML = ''; return }
    let lo = Math.min(...all), hi = Math.max(...all)
    if (lo > 0 && zero) lo = 0
    const step = niceStep((hi - lo) / 4)
    lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step
    const X = (i) => m.l + (xs.length === 1 ? (W - m.l - m.r) / 2 : i * (W - m.l - m.r) / (xs.length - 1))
    const Y = (v) => m.t + (hi - v) / (hi - lo || 1) * (H - m.t - m.b)
    let g = ''
    for (let v = lo; v <= hi + step / 2; v += step) {
      g += `<line class="grid" x1="${m.l}" x2="${W - m.r}" y1="${Y(v)}" y2="${Y(v)}"/><text class="axis" x="${m.l}" y="${Y(v) - 4}">${esc(fmt(v))}</text>`
    }
    const every = Math.max(1, Math.ceil(xs.length * 64 / (W - m.l - m.r)))
    xs.forEach((x, i) => { if (i % every && i !== xs.length - 1) return; if (i !== xs.length - 1 && xs.length - 1 - i < every) return; g += `<text class="axis" x="${X(i)}" y="${H - 8}" text-anchor="${i === 0 ? 'start' : i === xs.length - 1 ? 'end' : 'middle'}">${esc(x)}</text>` })
    // 線と、最後の点
    const ends = []
    for (const s of series) {
      const pts = xs.map((x, i) => { const p = s.points.find((q) => q.x === x); return p?.y == null ? null : [X(i), Y(p.y), p.y] })
      let d = '', pen = false
      for (const p of pts) { if (!p) { pen = false; continue } d += `${pen ? 'L' : 'M'}${p[0].toFixed(1)},${p[1].toFixed(1)}`; pen = true }
      g += `<path class="line" d="${d}" stroke="${s.color}"/>`
      const last = [...pts].reverse().find(Boolean)
      if (last) { g += `<circle class="end" cx="${last[0]}" cy="${last[1]}" r="4" fill="${s.color}"/>`; if (pts.at(-1)) ends.push({ s, y: last[1], x: last[0] }) }
    }
    // 右端の名前（重ならないようにずらす）
    if (!narrow) {
      ends.sort((a, b) => a.y - b.y)
      for (let i = 1; i < ends.length; i++) if (ends[i].y - ends[i - 1].y < 14) ends[i].y = ends[i - 1].y + 14
      for (const e of ends) g += `<text class="end-label" x="${W - m.r + 10}" y="${e.y + 4}">${esc(e.s.name)}</text>`
    }
    // 年ごとの当たり判定（その年の全社の値）
    xs.forEach((x, i) => {
      const w = xs.length === 1 ? W : (W - m.l - m.r) / (xs.length - 1)
      const rowsHtml = series.map((s) => [s, s.points.find((q) => q.x === x)?.y]).filter(([, v]) => v != null).sort((a, b) => b[1] - a[1])
        .map(([s, v]) => `<i style="background:${s.color}"></i>${esc(s.name)} <b>${esc(fmt(v))}</b>`).join('<br>')
      g += `<rect class="hit" x="${X(i) - w / 2}" y="0" width="${w}" height="${H}" data-tip="${esc(`<b>${esc(x)}</b><br>${rowsHtml}`)}"/>`
    })
    el.innerHTML = `<svg width="${W}" height="${H}" viewBox="0 0 ${W} ${H}" role="img">${g}</svg>`
  }
  draw()
  let t = 0
  const ro = new ResizeObserver(() => { clearTimeout(t); t = setTimeout(() => el.isConnected && draw(), 80) })
  ro.observe(el)
}

export function legend(series) {
  return `<div class="legend">${series.map((s) => `<span><i style="background:${s.color}"></i>${esc(s.name)}</span>`).join('')}</div>`
}

function niceStep(x) {
  if (!(x > 0)) return 1
  const p = 10 ** Math.floor(Math.log10(x)), f = x / p
  return (f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10) * p
}

// ---------- 日本のタイル地図（都道府県ごとの件数） ----------
const TILES = {
  北海道: [11, 0], 青森県: [11, 2], 秋田県: [10, 3], 岩手県: [11, 3],
  石川県: [7, 4], 富山県: [8, 4], 新潟県: [9, 4], 山形県: [10, 4], 宮城県: [11, 4],
  福井県: [6, 5], 岐阜県: [7, 5], 長野県: [8, 5], 群馬県: [9, 5], 栃木県: [10, 5], 福島県: [11, 5],
  島根県: [2, 6], 鳥取県: [3, 6], 兵庫県: [4, 6], 京都府: [5, 6], 滋賀県: [6, 6], 愛知県: [7, 6], 山梨県: [8, 6], 埼玉県: [9, 6], 茨城県: [10, 6],
  山口県: [1, 7], 広島県: [2, 7], 岡山県: [3, 7], 大阪府: [4, 7], 奈良県: [5, 7], 三重県: [6, 7], 静岡県: [7, 7], 神奈川県: [8, 7], 東京都: [9, 7], 千葉県: [10, 7],
  佐賀県: [0, 8], 福岡県: [1, 8], 愛媛県: [2, 8], 香川県: [3, 8], 和歌山県: [4, 8],
  長崎県: [0, 9], 大分県: [1, 9], 高知県: [2, 9], 徳島県: [3, 9],
  熊本県: [0, 10], 宮崎県: [1, 10], 鹿児島県: [0, 11], 沖縄県: [3, 11],
}
const SEQ = ['#e8f1fc', '#cce3fd', '#9dc8f7', '#6aabf1', '#338ced', '#2370cd', '#1757ac', '#0e3d7e']
export function tileMap(counts, { title = '', note = '', selected = null, fmt = (n) => n.toLocaleString() + '社', relative = false } = {}) {
  // relative: 率のように最小〜最大の差を見せたい値（0 からではなく最小値から色を付ける）
  ensureTip()
  const vals = Object.values(counts).filter((v) => v != null && isFinite(v))
  const max = Math.max(relative ? -Infinity : 1, ...vals), min = relative ? Math.min(...vals) : 0
  const cell = (name) => {
    const [x, y] = TILES[name]
    const n = counts[name]
    const k = n == null || (!relative && !n) ? 0 : relative
      ? 1 + Math.min(SEQ.length - 2, Math.floor((n - min) / ((max - min) || 1) * (SEQ.length - 1)))
      : Math.min(SEQ.length - 1, 1 + Math.floor(Math.sqrt(n / max) * (SEQ.length - 1)))
    const dark = k >= 4
    const off = selected && !selected.has(name)
    return `<span class="tile${off ? ' off' : ''}" style="grid-column:${x + 1};grid-row:${y + 1};background:${off ? '' : SEQ[k]};color:${dark && !off ? '#fff' : ''}"
      data-tip="${esc(`<b>${esc(name)}</b><br>${n == null ? '—' : esc(fmt(n))}`)}">${esc(name.replace(/[都府県]$/, '').replace('北海道', '北海道'))}</span>`
  }
  return `<figure class="viz">${title ? `<figcaption>${esc(title)}${note ? ` <span class="meta">${esc(note)}</span>` : ''}</figcaption>` : ''}
    <div class="tilemap">${Object.keys(TILES).map(cell).join('')}</div>
    <div class="seq-legend"><span>${relative ? '低 ' + esc(fmt(min)) : '少'}</span>${SEQ.slice(1).map((c) => `<i style="background:${c}"></i>`).join('')}<span>${relative ? '高 ' + esc(fmt(max)) : `多（最大 ${esc(fmt(max))}）`}</span></div></figure>`
}

// ---------- 点の地図（物件など） ----------
// 国土地理院の淡色地図タイルの上に点を打つ（ライブラリなし。すべての点が入る縮尺で1枚に描く）。
// points: [{ lat, lon, tip, color?, key? }]。点を押すと onPick(key) を呼べるように data-key を付ける
export function pointMap(points, { title = '', note = '', height = 380, maxZoom = 15 } = {}) {
  ensureTip()
  const ps = points.filter((p) => p.lat != null && p.lon != null && isFinite(p.lat) && isFinite(p.lon))
  if (!ps.length) return ''
  const W = 760, H = height
  const X = (lon, z) => ((lon + 180) / 360) * 256 * 2 ** z
  const Y = (lat, z) => { const s = Math.sin(lat * Math.PI / 180); return (0.5 - Math.log((1 + s) / (1 - s)) / (4 * Math.PI)) * 256 * 2 ** z }
  // 離れた点（東京都の島・海外など）で全体が小さくならないように、点が多いときは端の数%を除いた範囲に合わせる
  const q = (xs, f) => { const v = xs.slice().sort((a, b) => a - b); return v[Math.min(v.length - 1, Math.max(0, Math.round(f * (v.length - 1))))] }
  const lons = ps.map((p) => p.lon), lats = ps.map((p) => p.lat)
  const cut = ps.length >= 20 ? 0.03 : 0
  const [w0, e0, s0, n0] = [q(lons, cut), q(lons, 1 - cut), q(lats, cut), q(lats, 1 - cut)]
  let z = maxZoom
  while (z > 4 && (X(e0, z) - X(w0, z) > W - 60 || Y(s0, z) - Y(n0, z) > H - 60)) z--
  const cx = (X(w0, z) + X(e0, z)) / 2, cy = (Y(s0, z) + Y(n0, z)) / 2
  const ox = cx - W / 2, oy = cy - H / 2
  const tiles = []
  for (let tx = Math.floor(ox / 256); tx <= Math.floor((ox + W) / 256); tx++)
    for (let ty = Math.floor(oy / 256); ty <= Math.floor((oy + H) / 256); ty++)
      if (ty >= 0 && ty < 2 ** z) tiles.push(`<image href="https://cyberjapandata.gsi.go.jp/xyz/pale/${z}/${((tx % 2 ** z) + 2 ** z) % 2 ** z}/${ty}.png" x="${tx * 256 - ox}" y="${ty * 256 - oy}" width="256" height="256"/>`)
  // 同じ場所の点はずらさず重ねる（数を tip に出す）
  const inView = (p) => { const x = X(p.lon, z) - ox, y = Y(p.lat, z) - oy; return x >= 0 && x <= W && y >= 0 && y <= H }
  const outside = ps.filter((p) => !inView(p)).length
  const dots = ps.map((p) => `<circle cx="${(X(p.lon, z) - ox).toFixed(1)}" cy="${(Y(p.lat, z) - oy).toFixed(1)}" r="${p.r || 6}" fill="${p.color || SERIES[0]}" fill-opacity=".85" stroke="#fff" stroke-width="1.5"
      ${p.key != null ? `data-key="${esc(p.key)}" tabindex="0" role="button"` : ''} data-tip="${esc(p.tip || '')}"/>`).join('')
  return `<figure class="viz pmap">${title ? `<figcaption>${esc(title)}${note ? ` <span class="meta">${esc(note)}</span>` : ''}</figcaption>` : ''}
    <svg viewBox="0 0 ${W} ${H}" role="img" aria-label="${esc(title || '地図')}" style="width:100%;height:auto;background:#eef2f5;border-radius:8px">${tiles.join('')}${dots}</svg>
    <p class="meta"><a href="https://maps.gsi.go.jp/development/ichiran.html" target="_blank" rel="noopener">地理院タイル</a>（淡色地図）。位置は住所（丁目まで）か市区町村の代表点で、建物の正確な場所ではありません。${outside ? `離れた場所の${outside}件は図の外です。` : ''}</p></figure>`
}
