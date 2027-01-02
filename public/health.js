// 収集の状況（収集元ごとの鮮度・件数の推移・異常）。scripts/health.py が書く health.json / health_history.json を読む。
// 見張りは公開とは別に動くので、まず GitHub の生ファイル（いちばん新しい）を読み、読めなければ公開中のファイルを読む。
const RAW = 'https://raw.githubusercontent.com/akashin0730/construction-db/main/public/data/'
const ISSUES = 'https://github.com/akashin0730/construction-db/issues?q=is%3Aissue+label%3A%E5%8F%8E%E9%9B%86%E3%81%AE%E7%95%B0%E5%B8%B8'
export const HEALTH_Q = /収集の?(状況|状態|異常|見張り)|データの?鮮度|更新(の)?状況|取れて(い)?ない|止まって(い)?る収集|(情報|データ)の?(抜け|穴)/
const GAP_Q = /取れて(い)?ない|抜け|穴/

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const LV = { ok: ['正常', 'ok'], warn: ['注意', 'warn'], alert: ['異常', 'alert'] }

async function getJson(name) {
  for (const u of [`${RAW}${name}?t=${Date.now() / 60000 | 0}`, `data/${name}`]) {
    try { const r = await fetch(u, { cache: 'no-store' }); if (r.ok) return await r.json() } catch {}
  }
  return null
}
// 取れていない情報の点検（scripts/coverage.py が毎朝書く coverage.json）
const GAP_ST = { todo: ['これから足す', 'warn'], auto: ['毎朝、自動で探しています', 'ok'], wait: ['返事・申請待ち', 'warn'], limit: ['今は取れない', 'alert'] }
function gapsHtml(c, open) {
  if (!c) return ''
  const item = (g) => {
    const n = g.area === '情報の種類' ? '' : ` <span class="meta">${g.missing.toLocaleString()}${g.total ? ` / ${g.total.toLocaleString()}` : ''}件${g.before != null && g.before !== g.missing ? `（前回 ${g.before.toLocaleString()}）` : ''}</span>`
    return `<li>${dot(GAP_ST[g.state][1])}<b>${esc(g.title)}</b>${n}<div class="meta">${esc(g.how)}</div>${g.items.length ? `<details class="hsubs"><summary>中身を見る</summary><p class="meta">${g.items.map(esc).join('、')}${g.missing > g.items.length ? ' ほか' : ''}</p></details>` : ''}</li>`
  }
  const body = Object.entries(GAP_ST).map(([k, [name]]) => {
    const L = c.gaps.filter((g) => g.state === k && g.missing)
    return L.length ? `<h3>${name}（${L.length}）</h3><ul class="hgaps">${L.map(item).join('')}</ul>` : ''
  }).join('')
  const done = c.done?.length ? `<p class="meta">最近足したもの: ${c.done.slice(-8).map((d) => `${esc(d.title)}${d.on ? `（${esc(d.on)}）` : ''}`).join('、')}</p>` : ''
  return `<details class="hgapbox"${open ? ' open' : ''}><summary>まだ取れていない情報（${c.gaps.filter((g) => g.missing).length}項目）</summary>
    <p class="meta">DBの中身を毎朝点検し、足せるものから足しています。確認 ${when(c.checked_at, new Date())}</p>${body}${done}</details>`
}

let cache = null
export function loadHealth() { return (cache ??= Promise.all([getJson('health.json'), getJson('health_history.json'), getJson('coverage.json')])) }

// 日時を「12/16 19:30」「3日前」のように
function when(iso, today) {
  if (!iso) return '—'
  const d = new Date(/T|\s/.test(iso) ? iso.replace(' ', 'T') : iso + 'T00:00:00+09:00')
  if (isNaN(d)) return esc(iso)
  const j = new Date(d.getTime() + 9 * 3600e3)
  const md = `${j.getUTCMonth() + 1}/${j.getUTCDate()}`
  const hm = /T|\s/.test(iso) ? ` ${j.getUTCHours()}:${String(j.getUTCMinutes()).padStart(2, '0')}` : ''
  const days = Math.floor((today - d) / 86400e3)
  return `${md}${hm}${days >= 2 ? `<small>（${days}日前）</small>` : ''}`
}

function spark(vals) {
  const v = vals.filter((x) => x != null)
  if (v.length < 2) return ''
  const W = 96, H = 22, lo = Math.min(...v), hi = Math.max(...v), r = hi - lo || 1
  const pts = vals.map((x, i) => x == null ? null : `${(i / (vals.length - 1) * W).toFixed(1)},${(H - 2 - (x - lo) / r * (H - 4)).toFixed(1)}`).filter(Boolean)
  const drop = v[v.length - 1] < Math.max(...v) * 0.8
  return `<svg class="hspark${drop ? ' drop' : ''}" viewBox="0 0 ${W} ${H}" width="${W}" height="${H}" aria-hidden="true"><polyline points="${pts.join(' ')}" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linejoin="round"/></svg>`
}

const dot = (st) => `<span class="hdot ${LV[st]?.[1] || 'ok'}" aria-hidden="true"></span>`
const reasons = (ps) => ps.map((p) => `<span class="hreason ${p.level}">${esc(p.reason)}</span>`).join('')

// 「今日の建設業」の「毎日自動で更新」の横に出す小さな札（押すと収集の状況）
export async function healthBadge(stripEl, ask) {
  if (!stripEl) return
  const [h] = await loadHealth()
  if (!h) return
  const al = h.alerts.filter((a) => a.level === 'alert').length
  const txt = h.status === 'alert' ? `${al}件の収集が止まっています` : h.status === 'warn' ? '収集は正常（注意あり）' : '収集は正常'
  const b = document.createElement('button')
  b.type = 'button'
  b.className = `hbadge ${h.status}`
  b.innerHTML = `${dot(h.status)}${esc(txt)}`
  b.title = h.summary || '収集元ごとの最新の取得日と件数の推移'
  b.addEventListener('click', () => ask('収集の状況'))
  const sched = stripEl.querySelector('.sched')
  if (sched) sched.after(b); else stripEl.prepend(b)
  if (h.status !== 'ok') sched?.querySelector('.live')?.classList.add(h.status)
}

export async function showHealth(el, raw = '') {
  el.innerHTML = '<p class="meta">収集の状況を読み込み中…</p>'
  const [h, hist, cov] = await loadHealth()
  const gapFirst = GAP_Q.test(raw)
  if (!h) { el.innerHTML = '<p class="meta">収集の見張りの記録がまだありません（毎朝 7:30 に作られます）。</p>'; return }
  const today = new Date()
  const days = Object.keys(hist?.days || {}).sort().slice(-30)
  const series = (id) => days.map((d) => hist.days[d].counts?.[id] ?? null)
  const al = h.alerts.filter((a) => a.level === 'alert'), wn = h.alerts.filter((a) => a.level === 'warn')
  const head = h.status === 'ok' ? 'すべての収集元が動いています' : h.status === 'warn' ? `収集は動いています。注意が${wn.length}件あります` : `${al.length}件の収集が止まっているか、壊れています`
  const groups = new Map()
  for (const s of h.sources) { if (!groups.has(s.group)) groups.set(s.group, []); groups.get(s.group).push(s) }
  const subDot = (x) => dot(x.problems.some((p) => p.level === 'alert') ? 'alert' : x.problems.length ? 'warn' : 'ok')
  const row = (s) => {
    const w = s.workflow || {}
    const lr = w.last_run
    const run = lr ? `<a href="${esc(lr.url)}" target="_blank" rel="noopener">${when(lr.at, today)}</a>${lr.conclusion !== 'success' ? ' <span class="hreason alert">失敗</span>' : ''}` : '—'
    const week = s.week != null ? `${s.week.toLocaleString()}<small> / 週平均${Math.round(s.week_avg).toLocaleString()}</small>` : '—'
    const subs = s.subs || [], logs = s.log || []
    const nSub = subs.filter((x) => x.problems.length).length
    const detail = subs.length || logs.length ? `<details class="hsubs"><summary>${subs.length ? `${subs.length}の媒体・取得元` : ''}${subs.length && logs.length ? '・' : ''}${logs.length ? `取得先${logs.length}か所の記録` : ''}${nSub ? `（${nSub}件 注意）` : ''}</summary>
      ${subs.length ? `<ul>${subs.map((x) => `<li>${subDot(x)}<b>${esc(x.name)}</b> <span class="meta">最新 ${when(x.latest, today)}${x.week != null ? `・直近7日 ${x.week}件` : ''}</span>${reasons(x.problems)}</li>`).join('')}</ul>` : ''}
      ${logs.length ? `<p class="meta hlogh">取得先ごとの最後の取得</p><ul class="hlogs">${logs.map((e) => `<li>${dot(e.stopped ? 'ok' : e.status === 'ok' ? (e.empty ? 'warn' : 'ok') : e.status === 'paused' ? 'warn' : e.error_streak >= 2 ? 'alert' : 'warn')}${esc(e.name)} <span class="meta">${when(e.last_at, today)}${e.rows != null ? `・${Number(e.rows).toLocaleString()}件` : ''}${e.status !== 'ok' ? (e.stopped ? '・エラーのため取得を止めています' : e.status === 'paused' ? `・休止中 ${esc(e.message)}` : `・エラー ${esc(e.message)}`) : ''}</span></li>`).join('')}</ul>` : ''}
    </details>` : ''
    return `<tr class="${s.status}"><th>${dot(s.status)}${esc(s.name)}${(s.problems || []).length ? `<div>${reasons(s.problems)}</div>` : ''}${detail}</th>
      <td class="num">${s.count != null ? s.count.toLocaleString() : '—'}${spark(series(s.id))}</td>
      <td>${when(s.latest, today)}</td><td class="num">${week}</td><td>${run}</td></tr>`
  }
  el.innerHTML = `<section class="health">
    ${gapFirst ? gapsHtml(cov, true) : ''}
    <header class="hhead ${h.status}">${dot(h.status)}<div><h2>${esc(head)}</h2>
      <p class="meta">見張りの確認 ${when(h.checked_at, today)}・毎朝7:30と夕方19:30、収集が終わるたびに確認。止まると <a href="${ISSUES}" target="_blank" rel="noopener">GitHub の Issue「収集の異常」</a> で知らせます。</p></div></header>
    ${al.length ? `<ul class="halerts">${al.map((a) => `<li><b>${esc(a.name)}</b>: ${esc(a.reason)}</li>`).join('')}</ul>` : ''}
    <div class="table-wrap"><table class="htable"><thead><tr><th>収集元</th><th>件数（30日の推移）</th><th>最新のデータ</th><th>直近7日の新着</th><th>最後の収集</th></tr></thead>
    <tbody>${[...groups].map(([g, L]) => `<tr class="hgroup"><td colspan="5">${esc(g)}</td></tr>${L.map(row).join('')}`).join('')}</tbody></table></div>
    <p class="meta">判定: 収集の実行が失敗した・ふだんの間隔を過ぎても成功していない・件数が前の7日の最大より2割以上減った・いちばん新しいデータが古すぎる・取得先が2回続けてエラー → 異常。媒体や整備局ごとの遅れ、新着が普段の4分の1未満、1回だけのエラー → 注意。</p>
    ${gapFirst ? '' : gapsHtml(cov, false)}
  </section>`
}
