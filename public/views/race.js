import { $, $$, esc, load, yen, pct, detail } from './lib.js'

const M = {
  revenue: ['売上高', yen, ''], operating_income: ['営業利益', yen, ''], orders: ['受注高', yen, ''], net_income: ['純利益', yen, ''],
  margin: ['営業利益率', v => pct(v), '営業利益 ÷ 売上高'], equity_ratio: ['自己資本比率', v => pct(v), '自己資本 ÷ 総資産'], avg_salary: ['平均年収', v => Math.round(v / 1e4).toLocaleString() + '万円', '有価証券報告書の提出会社だけの平均。持株会社は人数が少なく、高く出ることがあります'],
}
const COLORS = ['#1f5fd0', '#e8590c', '#0f8a6a', '#b8327a', '#8a6400', '#5b46c9', '#1b7f95', '#c0392b', '#4c6b1f', '#7a4a2b', '#3d4f66', '#a0467f']
const ROW = 50, SHOW = 10

export default async function (el, s, { core, ask, alive }) {
  const race = await load('views/race.json'); if (!alive()) return
  const gs = (s.groups || []).map(id => core.groups.find(g => g.id === id))
  const ids = s.ids || [...new Set(gs.flatMap(g => g.m))], title = gs.map(g => g.n).join('・')
  // 受注高は連結（グループ全体）と単体（提出会社だけ）のどちらかしか無い会社がある。並べる会社でいちばんそろうほうを使い、無い会社だけもう片方で出す
  const OR = ['orders_c', 'orders_s'], newest = (c, k) => Object.keys(race[c] || {}).filter(y => OR.some(o => race[c][y][o] != null)).slice(-1).some(y => race[c][y][k] != null)
  const most = ids.filter(c => newest(c, 'orders_s')).length > ids.filter(c => newest(c, 'orders_c')).length ? 1 : 0
  const orderKey = c => newest(c, OR[most]) ? OR[most] : OR[1 - most]
  const val = (c, y, m) => { const r = race[c]?.[y]; if (!r) return null; if (m === 'orders') return r[orderKey(c)] ?? null; if (m === 'margin') return r.revenue > 0 && r.operating_income != null ? r.operating_income / r.revenue : null; return r[m] ?? null }
  const has = ids.filter(c => Object.keys(race[c] || {}).length), none = ids.filter(c => !has.includes(c))
  const years = [...new Set(has.flatMap(c => Object.keys(race[c]).map(Number)))].sort().filter(y => has.filter(c => val(c, y, 'revenue') != null).length >= Math.max(1, has.length * .6))
  const color = c => COLORS[ids.indexOf(c) % COLORS.length], name = c => core.co[c]
  if (!years.length) { el.innerHTML = `<section class="race"><h1>${esc(title)}は決算データがありません</h1>${detail('今までの表と一覧で見る')}</section>`; return }
  let m = s.metric || 'revenue', y = years.at(-1), timer = null, duo = null

  el.innerHTML = `<section class="race"><h1 id="rh"></h1><p class="def" id="rd"></p>
    <div class="chips" role="group" aria-label="比べるもの">${Object.entries(M).map(([k, v]) => `<button type="button" data-m="${k}">${v[0]}</button>`).join('')}</div>
    <div class="track" id="track"><b class="year" id="ry" aria-hidden="true"></b>${has.map(c => `<button type="button" class="run${c === s.co ? ' me' : ''}" data-c="${c}"><span>${esc(name(c))}</span><i style="background:${color(c)}"></i><b></b></button>`).join('')}</div>
    <div class="play"><button type="button" id="pp" aria-label="年を動かす"></button><input type="range" id="yr" min="0" max="${years.length - 1}" value="${years.length - 1}" aria-label="年度"><span id="yl"></span></div>
    <p class="note">${none.length ? `${none.map(name).map(esc).join('、')}は決算の推移がDBにないため入っていません。` : ''}年度は4月から翌年3月までに終わる決算でそろえています（12月期はその年の年度）。</p></section>
    <section class="duel" id="duel"></section><section class="race tail">${detail('決算の比較表で細かく見る')}</section>`

  const track = $('#track'), runs = $$('.run', track)
  function draw() {
    const [label, fmt, def] = M[m]
    const L = has.map(c => [c, val(c, y, m)]).filter(r => r[1] != null).sort((a, b) => b[1] - a[1]), top = Math.max(...L.map(r => Math.abs(r[1])), 1e-9)
    const shown = L.slice(0, SHOW); if (s.co && !shown.some(r => r[0] === s.co)) { const me = L.find(r => r[0] === s.co); if (me) shown[SHOW - 1] = me }
    track.style.height = Math.max(1, Math.min(SHOW, has.length)) * ROW + 'px'
    runs.forEach(b => {
      const i = shown.findIndex(r => r[0] === b.dataset.c)
      b.style.transform = `translateY(${(i < 0 ? SHOW : i) * ROW}px)`; b.style.opacity = i < 0 ? 0 : 1; b.tabIndex = i < 0 ? -1 : 0; b.style.pointerEvents = i < 0 ? 'none' : ''
      if (i < 0) return
      const v = shown[i][1], rank = L.findIndex(r => r[0] === b.dataset.c) + 1
      $('i', b).style.width = Math.max(.6, Math.abs(v) / top * 100) + '%'; b.classList.toggle('neg', v < 0)
      $('span', b).textContent = `${rank}　${name(b.dataset.c)}`; $('b', b).textContent = m === 'margin' ? `${yen(val(b.dataset.c, y, 'operating_income'))}　${fmt(v)}` : fmt(v)
    })
    const me = s.co && L.findIndex(r => r[0] === s.co), first = L[0]
    $('#rh').textContent = !first ? `${y}年度の${label}は公開データなし` : s.co && me >= 0 ? `${name(s.co)}の${label}は${L.length}社中${me + 1}位` : `${label}の首位は${name(first[0])}`
    const other = m === 'orders' ? L.map(r => r[0]).filter(c => orderKey(c) !== OR[most]).map(name) : []
    const some = m === 'orders' ? L.map(r => r[0]).filter(c => race[c]?.[y]?.orders_part).map(name) : []
    const scope = m !== 'orders' ? def : ['連結（グループ全体）', '単体（提出会社だけ）'][most] + (other.length ? `。${other.join('、')}だけ${['単体', '連結'][most]}` : '') + (some.length ? `。${some.join('、')}は一部の事業だけの受注高` : '')
    $('#rd').textContent = `${title ? title + '　' : ''}${y}年度${scope ? '　' + scope : ''}${L.length > SHOW ? `　上位${SHOW}社を表示` : ''}`
    $('#ry').textContent = y; $('#yl').textContent = y + '年度'; $('#yr').value = years.indexOf(y)
    $$('.chips button', el).forEach(b => b.setAttribute('aria-pressed', b.dataset.m === m))
    $('#pp').textContent = timer ? '止める' : '動かす'
  }
  const stop = () => { clearInterval(timer); timer = null }
  $('#pp').onclick = () => {
    if (timer) { stop(); return draw() }
    if (y === years.at(-1)) y = years[0]
    timer = setInterval(() => { const i = years.indexOf(y); if (i >= years.length - 1) stop(); else y = years[i + 1]; draw() }, 1100); draw()
  }
  $('#yr').oninput = e => { stop(); y = years[+e.target.value]; draw() }
  $('.chips', el).onclick = e => { const k = e.target.closest('button')?.dataset.m; if (k) { m = k; draw() } }
  track.onclick = e => { const c = e.target.closest('.run')?.dataset.c; if (c) ask(name(c)) }

  // 二社の対戦
  const Y = years.at(-1), rk = has.filter(c => val(c, Y, 'revenue') != null).sort((a, b) => val(b, Y, 'revenue') - val(a, Y, 'revenue'))
  if (rk.length > 1) {
    const i = s.co ? rk.indexOf(s.co) : -1
    duo = s.ids ? [ids.find(c => rk.includes(c)), ids.filter(c => rk.includes(c))[1]] : i > 0 ? [s.co, rk[i - 1]] : [rk[0], rk[1]]
    const y5 = years.at(-6)
    const EV = [['売上高', c => val(c, Y, 'revenue'), yen], ['営業利益', c => val(c, Y, 'operating_income'), yen], ['受注高', c => duo.every(d => orderKey(d) === orderKey(duo[0])) ? val(c, Y, 'orders') : null, yen, () => orderKey(duo[0]) !== orderKey(duo[1]) ? '連結と単体で範囲が違うので比べません' : orderKey(duo[0]) === 'orders_c' ? '連結' : '単体（提出会社だけ）'], ['売上の伸び', c => { const a = y5 && val(c, y5, 'revenue'), b = val(c, Y, 'revenue'); return a > 0 && b ? b / a - 1 : null }, v => (v >= 0 ? '+' : '−') + pct(Math.abs(v), 0), `${y5}年度から${Y}年度`],
      ['営業利益率', c => val(c, Y, 'margin'), v => pct(v), '営業利益 ÷ 売上高'], ['自己資本比率', c => val(c, Y, 'equity_ratio'), v => pct(v), '自己資本 ÷ 総資産'], ['平均年収', c => val(c, Y, 'avg_salary'), M.avg_salary[1], '提出会社のみ']]
    const duel = () => {
      const [a, b] = duo; let wa = 0, wb = 0
      const rows = EV.map(([n, f, fmt, say]) => {
        const d = typeof say === 'function' ? say() : say
        const p = f(a), q = f(b); if (p == null || q == null) return `<li class="na"><p>${n}</p><span>片方のデータがありません</span></li>`
        const x = Math.max(p, 0), z = Math.max(q, 0), sh = x + z ? Math.min(92, Math.max(8, x / (x + z) * 100)) : 50, fp = fmt(p), fq = fmt(q), w = fp === fq ? 0 : p > q ? 1 : 2
        if (w === 1) wa++; if (w === 2) wb++
        return `<li><p>${n}${d ? `<small>${d}</small>` : ''}</p><div class="tug"><b class="${w === 1 ? 'w' : ''}">${fp}</b><b class="${w === 2 ? 'w' : ''}">${fq}</b><i style="width:${sh}%;background:${color(a)}"></i><i style="background:${color(b)}"></i></div></li>`
      })
      const sel = k => `<select data-k="${k}" id="duo${k}" aria-label="${k ? '右' : '左'}の会社">${rk.map(c => `<option value="${c}"${c === duo[k] ? ' selected' : ''}>${esc(name(c))}</option>`).join('')}</select>`
      $('#duel').innerHTML = `<div class="in"><h2>二社を対戦させる</h2><div class="vs"><div style="background:${color(a)}">${sel(0)}<b>${wa}</b></div><div style="background:${color(b)}">${sel(1)}<b>${wb}</b></div></div><ul>${rows.join('')}</ul><p class="note">数字が大きい方を1勝と数えた目安で、会社の良し悪しを決めるものではありません。${Y}年度の決算です。</p></div>`
      $$('select', el).forEach(x => x.onchange = () => { const k = +x.dataset.k; if (duo[1 - k] === x.value) duo[1 - k] = duo[k]; duo[k] = x.value; duel(); $('#duo' + k).focus() })
    }
    duel()
    if (s.ids) $('.duel', el).after($('.race', el)) // 会社を並べて聞かれたら対戦が先
  } else $('#duel').remove()
  draw()
  return stop
}
