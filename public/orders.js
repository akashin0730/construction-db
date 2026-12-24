// 受注高・繰越高（手持ち工事）。データは data/orders_construction.parquet（scripts/orders.py。有報・半期報告書から）。
// 連結（グループ全体）を載せる会社と、単体（提出会社だけ）を載せる会社があるので、必ずどちらかを持ち、比べるときはそろえる。
import { columnChart, SERIES } from './charts.js'

export const ORDER_METRICS = new Set(['orders', 'backlog'])
export const ORDERS_FILE = 'orders_construction.parquet'
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const ymd = (d) => d instanceof Date ? d.toISOString().slice(0, 10) : String(d ?? '').slice(0, 10)
const totals = (list) => (list || []).filter((x) => !x.part)

/** 何社かを比べるときの範囲。全員がそろいやすいほう（同数なら連結） */
export function commonScope(index, corps, metric = 'orders') {
  const n = (scope) => corps.filter((c) => totals(index?.get(c)).some((x) => x.metric === metric && x.scope === scope && x.period_type === 'FY')).length
  return n('単体') > n('連結') ? '単体' : '連結'
}

/**
 * 受注高・繰越高を、決算の行（metric・value・period_end・period_type）と同じ形で返す。
 * scopes の範囲が無い会社はもう片方で出す（行の scope で見分ける）。fin は同じ会社の決算の行で、決算の無い期は返さない（最新の期がずれないように）
 */
export function asMetrics(list, fin, scopes = {}) {
  const key = (x) => ymd(x.period_end).slice(0, 7) + (x.period_type || 'FY'), known = new Set((fin || []).map(key))
  const xs = totals(list).filter((x) => !known.size || known.has(key(x))), out = []
  for (const metric of ORDER_METRICS) {
    const mine = xs.filter((x) => x.metric === metric)
    const want = scopes[metric] || '連結'
    const latest = mine.filter((x) => x.period_type === 'FY').map((x) => ymd(x.period_end)).sort().at(-1)
    // 途中の年だけ別の範囲が混ざると伸びを読み違えるので、会社ごとにどちらか1つに決める
    const has = mine.some((x) => x.scope === want && (!latest || ymd(x.period_end) === latest))
    const use = has ? want : want === '連結' ? '単体' : '連結'
    out.push(...mine.filter((x) => x.scope === use))
  }
  return out
}

/** その会社・その期の数字が連結か単体か。注文住宅だけなど一部の事業しか公表しない会社は、そう付ける */
export const scopeAt = (list, metric, date) => {
  const x = list.find((x) => x.metric === metric && x.scope && ymd(x.period_end) === date)
  return x ? x.scope + (x.partial ? '・一部事業' : '') : ''
}

const yoy = (a, b) => a == null || !(b > 0) ? null : (a - b) / b
const signed = (g) => g == null ? '' : `<span class="${g >= 0 ? 'up' : 'down'}">${g >= 0 ? '+' : ''}${(g * 100).toFixed(1)}%</span>`
const SCOPE_NOTE = { 連結: 'グループ全体', 単体: '提出会社だけ（子会社を含まない）' }

/** 会社カードの「受注」タブ。fmt は金額の書き方 */
export function renderOrders(list, fmt) {
  const xs = totals(list), at = (x) => ymd(x.period_end)
  const get = (scope, type, metric, d) => xs.find((x) => x.scope === scope && x.period_type === type && x.metric === metric && at(x) === d)
  const block = (scope, type) => {
    const ds = [...new Set(xs.filter((x) => x.scope === scope && x.period_type === type && x.metric !== 'completed').map(at))].sort()
    if (!ds.length) return ''
    const before = (d) => ds.find((e) => e.slice(0, 7) === `${+d.slice(0, 4) - 1}${d.slice(4, 7)}`)
    const v = (metric, d) => d && get(scope, type, metric, d)?.value
    const show = ds.slice(-6).reverse()
    const row = (label, f) => { const cells = show.map(f); return cells.some(Boolean) ? `<tr><td>${label}</td>${cells.map((c) => `<td>${c || ''}</td>`).join('')}</tr>` : '' }
    const chart = (metric, title, color) => ds.filter((d) => v(metric, d) != null).length > 2
      ? columnChart(ds.slice(-10).map((d) => ({ label: d.slice(2, 4) + '/' + d.slice(5, 7), value: v(metric, d) })), { title, note: scope, fmt, color }) : ''
    const years = (d) => { const b = v('backlog', d), c = v('completed', d); return type === 'FY' && b && c ? (b / c).toFixed(1) + '年分' : '' }
    const ratio = (d) => { const o = v('orders', d), c = v('completed', d); return o && c ? (o / c * 100).toFixed(0) + '%' : '' }
    return `<h4>${scope}${type === 'P6' ? '・中間期（半年分）' : ''} <span class="meta">${SCOPE_NOTE[scope]}</span></h4>
      ${type === 'FY' ? `<div class="viz-grid">${chart('orders', '受注高の推移', SERIES[0])}${chart('backlog', '繰越高（手持ち工事）の推移', SERIES[2])}</div>` : ''}
      <div class="table-wrap"><table><thead><tr><th></th>${show.map((d) => `<th>${d.slice(0, 7)}</th>`).join('')}</tr></thead><tbody>
        ${row('受注高', (d) => v('orders', d) == null ? '' : fmt(v('orders', d)))}
        ${row('　前年同期比', (d) => signed(yoy(v('orders', d), v('orders', before(d)))))}
        ${row('繰越高（手持ち工事）', (d) => v('backlog', d) == null ? '' : fmt(v('backlog', d)))}
        ${row('　前年同期比', (d) => signed(yoy(v('backlog', d), v('backlog', before(d)))))}
        ${row('完成高（同じ範囲の売上）', (d) => v('completed', d) == null ? '' : fmt(v('completed', d)))}
        ${row('受注高 ÷ 完成高', ratio)}
        ${row('手持ち工事は何年分か（繰越高 ÷ 1年の完成高）', years)}
      </tbody></table></div>`
  }
  // 内訳: 最新の期を1つ。受注高と繰越高を横に並べる
  const parts = (list || []).filter((x) => x.part && x.period_type === 'FY')
  const last = parts.map(at).sort().at(-1)
  const tables = ['連結', '単体'].map((scope) => {
    const ps = parts.filter((x) => at(x) === last && x.scope === scope), names = [...new Set(ps.map((x) => x.part))]
    if (names.length < 2) return ''
    const old = `${+last.slice(0, 4) - 1}${last.slice(4, 7)}`
    const val = (n, m, d) => parts.find((x) => at(x).slice(0, 7) === d && x.scope === scope && x.part === n && x.metric === m)?.value
    const ms = [['orders', '受注高'], ['backlog', '繰越高']].filter(([m]) => ps.some((x) => x.metric === m))
    return `<h4>${scope}の内訳 <span class="meta">${last.slice(0, 7)}期</span></h4><div class="table-wrap"><table><thead><tr><th></th>${ms.map(([, l]) => `<th>${l}</th><th>前期比</th>`).join('')}</tr></thead><tbody>
      ${names.map((n) => `<tr><td>${esc(n)}</td>${ms.map(([m]) => { const a = val(n, m, last.slice(0, 7)); return `<td>${a == null ? '' : fmt(a)}</td><td>${signed(yoy(a, val(n, m, old)))}</td>` }).join('')}</tr>`).join('')}
    </tbody></table></div>`
  }).join('')
  const some = xs.some((x) => x.partial) ? '<p class="meta">この会社の受注高は売上高の半分に届きません。注文住宅や工事など、一部の事業の受注だけを公表しているとみられます。</p>' : ''
  return `${some}${block('連結', 'FY')}${block('単体', 'FY')}${block('連結', 'P6')}${block('単体', 'P6')}${tables}
    <p class="meta">出典: EDINET（有価証券報告書・半期報告書の「生産、受注及び販売の実績」）。受注の数え方は会社ごとに違い、連結の受注高を公表しない会社もあります（その場合は単体だけ）。${tables ? '内訳は書類の表のとおりで、大きい区分とその中の細かい区分が両方並ぶことがあります。' : ''}</p>`
}
