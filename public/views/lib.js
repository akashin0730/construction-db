import { readJson, viewUrl } from '../store.js'

export const $ = (s, el = document) => el.querySelector(s)
export const $$ = (s, el = document) => [...el.querySelectorAll(s)]
export const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c])
export const link = u => /^https?:\/\//.test(u || '') ? esc(u) : '#'
const cache = {}
/** public/data/ の JSON。大きい1枚もの（views/news.json など）は端末に残し、県や会社ごとに分けたものは版つきの URL で読む */
export const load = f => cache[f] ||= (f.split('/').length > 2 || f.startsWith('geo/') ? fetch(viewUrl(f)).then(r => r.ok ? r.json() : null) : readJson(f))
  .then(x => { if (!x) throw new Error(f + ' を読めません'); return x }).catch(e => { delete cache[f]; throw e })
/** 見出しや名前を突き合わせるための形 */
export const norm = s => String(s || '').normalize('NFKC').toLowerCase().replace(/\s+/g, ' ').trim()
/** 円 → 「2,408億円」「3兆673億円」 */
export function yen(v) {
  if (v == null) return '不明'
  const m = v < 0 ? '−' : '', a = Math.abs(v), oku = Math.round(a / 1e8)
  if (oku >= 1e4) { const r = oku % 1e4; return `${m}${Math.floor(oku / 1e4)}兆${r ? r.toLocaleString() + '億' : ''}円` }
  if (a >= 1e9) return `${m}${oku.toLocaleString()}億円`
  if (a >= 1e8) return `${m}${(a / 1e8).toFixed(1)}億円`
  return `${m}${Math.round(a / 1e4).toLocaleString()}万円`
}
export const pct = (v, d = 1) => (v * 100).toFixed(d) + '%'
export const ymd = d => { const [y, m, x] = d.split('-'); return `${+y}年${+m}月${x ? +x + '日' : ''}` }
export const md = d => { const [, m, x] = d.split('-'); return `${+m}月${+x}日` }
export const term = p => `${+p.slice(0, 4)}年${+p.slice(5, 7)}月期`
/** 画面のおわりに置く、今までの表・一覧・関係図への入口 */
export const detail = label => `<button type="button" class="detail-link" data-detail>${label}</button>`
