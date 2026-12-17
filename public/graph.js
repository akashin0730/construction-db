// 関係図（ネットワーク図）。検索した会社・人・業界区分・テーマを真ん中に置き、DBにあるつながりを点と線で見せる。
// 点を押すとその点が真ん中になり、その先のつながりが開く（たどれる）。ライブラリなし（SVG と簡単な力学配置）。
//
// つながりの出どころ（すべて public/data/ にあるもの。新しいデータは作らない）
//   親子会社       relations.json の links（有報の関係会社を商号で法人番号に名寄せしたもの）
//   役員・兼任     relations.json の people（氏名＋生年月で同一人物にまとめた取締役・監査役）
//   略歴の会社     relations.json の people[].career_corps（略歴に出てくる会社）
//   執行役員       exec_construction.parquet・jinji_construction.parquet（app.js の loadStaff）
//   ニュース       news.parquet の corp_nos（同じ見出しに一緒に出た会社）と themes（テーマ）
//   業界区分       ontology.json の categories
//   セグメント     segment_construction.parquet（最新の期）
//   合併・受注・JV・競合・大株主・政策保有株  edges.parquet（scripts/edges.py が出典・日付・確からしさをそろえた線。確からしさ C は「推定」と書く）
//   人の外へのつながり  edges.parquet の career_at / assoc_role（有報の略歴の勤め先・兼職・団体の役職 → 組織の点 o:）、
//                  succeeded（後任）、mentioned_in（見出しに氏名）。scripts/person_links.py が作る
//   処分（監督処分・指名停止）  sanction_construction.parquet（国交省ネガティブ情報。1件の処分を1つの点にして、会社・処分した機関・同じ日の同じ処分の会社とつなぐ）
//
// 図のほかに「示唆」（つながりから読めること）と「次に聞くこと」（押すとその質問で検索）も作る。

import { ensureTip } from './charts.js'

const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))

export const TYPES = {
  company: { name: '会社', color: '#257de0' },
  category: { name: '業界区分', color: '#6a4ce2' },
  person: { name: '人', color: '#f47230' },
  theme: { name: 'テーマ', color: '#00a383' },
  segment: { name: '事業', color: '#8a99ad' },
  agency: { name: '発注者・行政', color: '#b45309' },
  news: { name: 'ニュース', color: '#64748b' },
  event: { name: '処分', color: '#dc2626' },
  project: { name: '物件', color: '#0891b2' },
  org: { name: '組織（出身・兼職先）', color: '#a16207' },
}
// 線の種類（凡例と線の見た目）
export const EDGES = {
  parent: { name: '親子会社', color: '#1e293b', dash: '' },
  officer: { name: '役員', color: '#f47230', dash: '' },
  exec: { name: '執行役員', color: '#f4a274', dash: '' },
  career: { name: '略歴', color: '#f47230', dash: '3 4' },
  news: { name: 'ニュースで同時に', color: '#257de0', dash: '5 4' },
  theme: { name: 'テーマ', color: '#00a383', dash: '2 3' },
  member: { name: '業界区分', color: '#6a4ce2', dash: '' },
  segment: { name: '事業', color: '#b6c2d1', dash: '' },
  merged: { name: '合併', color: '#7c3aed', dash: '' },
  won: { name: '公共工事を受注', color: '#b45309', dash: '' },
  jv: { name: 'JV（推定）', color: '#0e7490', dash: '4 3' },
  rival: { name: '同じ入札で競合', color: '#94a3b8', dash: '1 3' },
  colleague: { name: '同じ会社の役員', color: '#f4a274', dash: '2 3' },
  sameseg: { name: '同じ名前の事業', color: '#b6c2d1', dash: '3 3' },
  peer: { name: '同じ会社の経歴・同年代（推定）', color: '#f47230', dash: '1 4' },
  headline: { name: 'ニュースの見出し', color: '#64748b', dash: '' },
  similar: { name: '似たニュース', color: '#64748b', dash: '2 3' },
  holder: { name: '大株主', color: '#0f766e', dash: '' },
  xhold: { name: '政策保有株（持ち合い）', color: '#14b8a6', dash: '6 3' },
  sanction: { name: '処分・指名停止', color: '#dc2626', dash: '' },
  build: { name: '施工した物件', color: '#0891b2', dash: '' },
  design: { name: '設計した物件', color: '#06b6d4', dash: '4 2' },
  order: { name: '施主の物件', color: '#155e75', dash: '2 2' },
  client: { name: '施主から受注（同じ物件）', color: '#0891b2', dash: '6 3' },
  workedat: { name: '略歴の勤め先・出身', color: '#a16207', dash: '3 4' },
  concurrent: { name: '今の兼職', color: '#a16207', dash: '' },
  assoc: { name: '団体の役職', color: '#ca8a04', dash: '' },
  alumni: { name: '同じ出身の役員がいる', color: '#a16207', dash: '1 3' },
  succession: { name: '前任・後任', color: '#f47230', dash: '6 2' },
  mention: { name: '見出しに名前', color: '#64748b', dash: '2 2' },
  award: { name: '国の表彰', color: '#ca8a04', dash: '' },
  subsidy: { name: '国の補助金', color: '#65a30d', dash: '4 3' },
  procure: { name: '国との契約', color: '#b45309', dash: '2 3' },
}

// 質問に合わせて最初に見せる線（レンズ）。ほかの線は図の上のボタンで足せる
export const LENSES = {
  people: { name: '人のつながり', kinds: ['officer', 'exec', 'career', 'colleague', 'peer', 'workedat', 'concurrent', 'assoc', 'alumni', 'succession', 'mention'] },
  deals: { name: '取引・入札', kinds: ['won', 'rival', 'jv'] },
  capital: { name: '資本・グループ', kinds: ['parent', 'merged', 'holder', 'xhold'] },
  risk: { name: '処分', kinds: ['sanction'] },
  projects: { name: '建設物件', kinds: ['build', 'design', 'order', 'client'] },
  topics: { name: 'ニュース・テーマ', kinds: ['news', 'theme', 'headline', 'similar'] },
  business: { name: '業界・事業', kinds: ['member', 'segment', 'sameseg'] },
  gov: { name: '国（表彰・補助金・契約）', kinds: ['award', 'subsidy', 'procure'] },
}
// 点の種類ごとの、最初に見せる線
export function defaultKinds(type) {
  const L = (...ids) => new Set(ids.flatMap((i) => LENSES[i].kinds))
  if (type === 'p' || type === 'o') return L('people')
  if (type === 'a') return L('deals', 'risk', 'gov')
  if (type === 'e') return L('risk')
  if (type === 'g') return L('business', 'topics')
  if (type === 't' || type === 'n') return L('topics')
  if (type === 's') return L('business')
  if (type === 'b') return L('projects')
  return new Set(['parent', 'merged', 'holder', 'won', 'rival', 'officer', 'sanction', 'client', 'award'])  // 会社: 資本・大株主・取引・今の役員・処分・施主・国の表彰
}

// ---------- 索引（初回だけ作る） ----------
// ctx: app.js から渡す道具 { onto, rel, loadNews, loadStaff, detailIndex, corpName(c) -> 名前|null, corpInfo(c), search(q) }
let IDX = null
export function graphIndex(ctx) {
  IDX ??= (async () => {
    const [news, staff, segs, fins, lines, sanctions] = await Promise.all([
      ctx.loadNews().catch(() => []), ctx.loadStaff().catch(() => null),
      ctx.detailIndex('segment_construction.parquet'), ctx.detailIndex('financials_construction.parquet'), ctx.loadEdges().catch(() => []), (ctx.loadSanctions?.() || Promise.resolve([])).catch(() => [])])
    const sureMemo = new Map()
    const sure = (c) => { if (!sureMemo.has(c)) sureMemo.set(c, ctx.isListed(c) || SURE_NAME.test(ctx.corpName(c) || '')); return sureMemo.get(c) }
    const inc = (m, a, b, n = 1) => { if (!m.has(a)) m.set(a, new Map()); const x = m.get(a); x.set(b, (x.get(b) || 0) + n) }
    const coNews = new Map(), corpTheme = new Map(), themeCorp = new Map(), themeTheme = new Map(), newsCount = new Map(), themeCount = new Map()
    const coNewsHead = new Map()  // 'a|b' -> 直近の見出し
    // ニュースを点にする: 見出しの番号 i → { title, date, cs, ts }。会社・テーマごとの見出し（新しい順）
    const items = [], newsOfCorp = new Map(), newsOfTheme = new Map()
    const push2 = (m, k, i) => { if (!m.has(k)) m.set(k, []); m.get(k).push(i) }
    for (const x of news) {
      // 見出しの会社の印は社名の文字で付けているので、普通の言葉と同じ社名（「スコープ」など）は当て違いが混じる。確かな会社だけ使う
      const cs = [...new Set(String(x.corp_nos || '').split(/[ ,;|]+/).filter((c) => c && sure(c)))]
      const ts = [...new Set(String(x.themes || '').split(/[ ,;|]+/).filter(Boolean))]
      const i = items.length
      items.push({ title: x.title, date: x.date, media: x.media, url: x.url, cs, ts })
      for (const c of cs) push2(newsOfCorp, c, i)
      for (const t of ts) push2(newsOfTheme, t, i)
      for (const c of cs) newsCount.set(c, (newsCount.get(c) || 0) + 1)
      for (const t of ts) themeCount.set(t, (themeCount.get(t) || 0) + 1)
      for (const a of cs) for (const b of cs) if (a !== b) {
        inc(coNews, a, b)
        const k = a + '|' + b
        if (!coNewsHead.has(k)) coNewsHead.set(k, x)
      }
      for (const c of cs) for (const t of ts) { inc(corpTheme, c, t); inc(themeCorp, t, c) }
      for (const a of ts) for (const b of ts) if (a !== b) inc(themeTheme, a, b)
    }
    // 取締役・監査役: 会社ごとに、その会社の最新の期にいる人
    const latestOfCorp = new Map()
    for (const p of ctx.rel.people) for (const r of p.roles) if (!(latestOfCorp.get(r.corp_no) >= r.period)) latestOfCorp.set(r.corp_no, r.period)
    const officersOf = new Map(), careerOf = new Map(), persons = new Map()
    for (const p of ctx.rel.people) {
      persons.set(p.id, p)
      for (const r of p.roles) {
        if (!officersOf.has(r.corp_no)) officersOf.set(r.corp_no, [])
        officersOf.get(r.corp_no).push({ p, r, now: r.period === latestOfCorp.get(r.corp_no) })
      }
      for (const c of p.career_corps || []) { if (!careerOf.has(c)) careerOf.set(c, []); careerOf.get(c).push(p) }
    }
    // 執行役員・部長（取締役を兼ねない人）
    const execsOf = new Map()
    for (const p of staff?.people || []) {
      persons.set(p.id, p)
      if (!p.now) continue
      const c = p.roles[0].corp_no
      if (!execsOf.has(c)) execsOf.set(c, [])
      execsOf.get(c).push(p)
    }
    const catsOf = new Map()
    for (const g of ctx.onto?.data.categories || []) for (const c of g.members) { if (!catsOf.has(c)) catsOf.set(c, []); catsOf.get(c).push(g) }
    // 出典・日付・確からしさをそろえた線（合併・国の工事の受注・JV・競合）
    const lineOf = new Map(), nameOf = new Map(), agencyName = new Map(), projName = new Map()
    const push = (k, x) => { if (!lineOf.has(k)) lineOf.set(k, []); lineOf.get(k).push(x) }
    for (const e of lines) {
      if (!['merged_into', 'won_from', 'jv_with', 'bid_against', 'shareholder_of', 'holds_shares_of', 'builds', 'designs', 'orders', 'built_for', ...GOV_RELS].includes(e.rel)) continue
      if (e.b_type === 'project') projName.set(e.b, e.b_name)
      if (e.a_name) nameOf.set(e.a, e.a_name.replace(CORP_WORDS, '').trim())
      if (e.b_name && e.b_type === 'company') nameOf.set(e.b, e.b_name.replace(CORP_WORDS, '').trim())
      if (e.b_type === 'agency') agencyName.set(e.b, e.b_name)
      push(e.a, { e, other: e.b, dir: 1 }); push(e.b, { e, other: e.a, dir: -1 })
    }
    // 人の外へのつながり（略歴の組織・兼職・団体・後任・見出し）。人 → 線、組織（会社の点にできたものは会社）→ 人
    const personLines = new Map(), orgPeople = new Map(), orgInfo = new Map()
    const urlItem = new Map(items.map((x, i) => [x.url, i]))
    const nid = (t, k) => (t === 'org' ? 'o:' + k.slice(4) : t === 'company' ? 'c:' + k : t === 'news' ? (urlItem.has(k) ? 'n:' + urlItem.get(k) : null) : 'p:' + k)
    for (const e of lines) {
      if (!['career_at', 'assoc_role', 'succeeded', 'mentioned_in'].includes(e.rel)) continue
      const [kind, now, roles] = String(e.evidence || '').split('｜')
      const x = { e, to: nid(e.b_type, e.b), kind, now: /現在/.test(now || ''), roles: roles || '' }
      if (!x.to) continue
      for (const [id, nm] of [[e.a, e.a_name], ...(e.rel === 'succeeded' ? [[e.b, e.b_name]] : [])]) {
        if (!persons.has(id)) {
          // 人事異動だけに出る人（今は一覧にいない人など）も、点として押せるように
          const corp = id.startsWith('s|') ? id.split('|')[1] : String(e.evidence || '').split('｜')[0]
          persons.set(id, { id, name: nm, birth_ym: '', roles: /^\d{13}$/.test(corp) ? [{ corp_no: corp, title: '' }] : [], career_corps: [], staff: true })
        }
      }
      push2(personLines, e.a, x)
      if (e.rel === 'succeeded') push2(personLines, e.b, { e, to: 'p:' + e.a, back: true })
      if (e.rel === 'career_at' || e.rel === 'assoc_role') {
        push2(orgPeople, x.to, { p: e.a, x })
        if (x.to[0] === 'o') orgInfo.set(x.to.slice(2), { name: e.b_name, kind })
      }
    }
    // 処分（監督処分・指名停止）: 会社ごと・機関ごと・同じ日の同じ機関（同じ事件で複数社が処分されることが多い）
    const sanctionsOf = new Map(), sanctionsBy = new Map(), sameCase = new Map()
    sanctions.forEach((x, i) => {
      x.ag = AGENCY_ID[x.agency] || x.agency
      x.d = ymd(x.date)
      if (!agencyName.has(x.ag)) agencyName.set(x.ag, x.agency)
      if (x.name && !nameOf.has(x.corp_no)) nameOf.set(x.corp_no, x.name.replace(CORP_WORDS, '').trim())
      for (const [m, k] of [[sanctionsOf, x.corp_no], [sanctionsBy, x.ag], [sameCase, x.ag + '|' + x.d + '|' + x.kind]]) { if (!m.has(k)) m.set(k, []); m.get(k).push(i) }
    })
    for (const m of [sanctionsOf, sanctionsBy]) for (const v of m.values()) v.sort((a, b) => sanctions[b].d.localeCompare(sanctions[a].d))
    // 子会社など会社一覧にない会社の名前（有報の関係会社に書かれた社名）
    for (const l of ctx.rel.links || []) {
      if (l.child && l.child_name && !nameOf.has(l.child)) nameOf.set(l.child, l.child_name.replace(/\(株\)|（株）|株式会社/g, '').trim())
      if (l.parent && l.parent_name && !nameOf.has(l.parent)) nameOf.set(l.parent, l.parent_name.replace(/\(株\)|（株）|株式会社/g, '').trim())
    }
    // 事業（セグメント）の名前 → その名前の事業を持つ会社（「土木事業」から同じ事業の会社へ広げる）
    const segName = (x) => String(x || '').replace(/[（(].*?[)）]/g, '').replace(/事業|部門|関連|セグメント/g, '').trim()
    const corpsBySeg = new Map()
    for (const [c, list] of segs || []) {
      for (const x of latest(list, 'period')) { const k = segName(x.segment); if (k.length < 2) continue; if (!corpsBySeg.has(k)) corpsBySeg.set(k, []); corpsBySeg.get(k).push({ c, seg: x.segment, revenue: x.revenue }) }
    }
    // 略歴・役職に出てくる会社 → その会社に関わった人（人どうしの推定のつながりに使う）
    const peopleByCorp = new Map()
    for (const q of ctx.rel.people) {
      if (!q.birth_ym) continue
      for (const c of new Set([...q.roles.map((r) => r.corp_no), ...(q.career_corps || [])])) { if (!peopleByCorp.has(c)) peopleByCorp.set(c, []); peopleByCorp.get(c).push(q) }
    }
    const dkey = (i) => String(items[i].date instanceof Date ? items[i].date.toISOString() : items[i].date)
    for (const m of [newsOfCorp, newsOfTheme]) for (const v of m.values()) v.sort((a, b) => dkey(b).localeCompare(dkey(a)))
    return { personLines, orgPeople, orgInfo, projName, sanctions, sanctionsOf, sanctionsBy, sameCase, items, newsOfCorp, newsOfTheme, dkey, peopleByCorp, lineOf, nameOf, agencyName, segName, corpsBySeg, coNews, coNewsHead, corpTheme, themeCorp, themeTheme, newsCount, themeCount, officersOf, careerOf, execsOf, persons, catsOf, segs, fins, total: news.length }
  })()
  return IDX
}

const CORP_WORDS = /株式会社|有限会社|合同会社|合資会社|合名会社|\(株\)|（株）|㈱/g
// 処分した機関の名前 → 入札結果の発注者と同じ点にする id
const AGENCY_ID = { 北海道開発局: 'hkd', 東北地方整備局: 'thr', 関東地方整備局: 'ktr', 北陸地方整備局: 'hrr', 中部地方整備局: 'cbr', 近畿地方整備局: 'kkr', 中国地方整備局: 'cgr', 四国地方整備局: 'skr', 九州地方整備局: 'qsr', 沖縄総合事務局: 'ogb' }
// 処分の点の名前（「指名停止 2026-11」）
export const evLabel = (x) => x ? `${x.action || x.kind} ${String(x.d || '').slice(0, 7)}` : ''
const ym = (d) => d == null ? '' : (d instanceof Date ? d.toISOString() : String(d)).slice(0, 7).replace('-', '年') + '月'
const span = (e) => { const a = ym(e.valid_from), b = ym(e.valid_to); return !a ? '' : a === b || !b ? a : `${a}〜${b}` }
const guess = (e) => e.confidence === 'C' ? '（推定）' : ''

// 上場していない会社でも、建設会社らしい社名ならニュースの印を信じる（鴻池組・〇〇建設など）
const SURE_NAME = /建設|組$|工務店|工業|土木|電設|設備|ハウス|ホーム|住宅|道路|舗装|技研|エンジニアリング|ゼネコン/

// 役職の重み（多いときに上の人から出す）
const titleRank = (t) => { t = String(t || ''); return /会長|社長|CEO/.test(t) && !/副/.test(t) ? 0 : /副社長/.test(t) ? 1 : /専務/.test(t) ? 2 : /常務/.test(t) ? 3 : /代表/.test(t) ? 1 : /社外/.test(t) ? 6 : /監査/.test(t) ? 7 : 4 }
const top = (m, n) => m ? [...m].sort((a, b) => b[1] - a[1]).slice(0, n) : []
// 業界そのもののテーマ（スーパーゼネコン・ハウスメーカーなど）。会社の「話題の偏り」には使わない
const INDUSTRY = new Set(['super_general', 'general', 'house_maker', 'subcon', 'plant', 'koumuten'])
const themeName = (ctx, id) => ctx.onto?.data.themes.find((t) => t.id === id)?.name || id
const catOf = (ctx, id) => ctx.onto?.data.categories.find((g) => g.id === id)
// 質問に書く区分の名前（「ゼネコン（大手・準大手）」の括弧は外す。括弧の中が別の区分に読まれるため）
const catQ = (g) => g.name.replace(/[（(].*?[)）]/g, '')

// ---------- 点のつながり ----------
// 返り値: [{ id, type, label, kind, w, note }]（w は線の太さ・強さ、note は線の説明）
function neighbors(ctx, I, id, full = true) {
  const [type, key] = [id.slice(0, 1), id.slice(2)]
  const out = []
  const add = (nid, ntype, label, kind, w = 1, note = '') => { if (label && nid !== id) out.push({ id: nid, type: ntype, label, kind, w, note }) }
  const co = (c) => ctx.corpName(c) || I.nameOf.get(c)
  const lines = (k, rel) => (I.lineOf.get(k) || []).filter((x) => x.e.rel === rel)
  if (type === 'c') {
    const c = key
    for (const g of I.catsOf.get(c) || []) add('g:' + g.id, 'category', g.name, 'member', 1, `${g.name}に入る`)
    for (const l of ctx.rel.parents.get(c) || []) if (l.parent) add('c:' + l.parent, 'company', co(l.parent), 'parent', 2, `${co(l.parent)}の${l.category}${l.ratio != null ? `（${l.ratio}%）` : ''}`)
    const kids = (ctx.rel.children.get(c) || []).filter((l) => l.child).sort((a, b) => (b.ratio ?? 0) - (a.ratio ?? 0))
    for (const l of kids.slice(0, full ? 10 : 4)) add('c:' + l.child, 'company', co(l.child) || l.child_name, 'parent', 2, `${l.category}${l.ratio != null ? `（${l.ratio}%）` : ''}`)
    // グループ会社（同じ親会社の子会社どうし）。親から先へも、横へもたどれるように
    for (const l of ctx.rel.parents.get(c) || []) {
      if (!l.parent) continue
      const sib = (ctx.rel.children.get(l.parent) || []).filter((x) => x.child && x.child !== c).sort((a, b) => (b.ratio ?? 0) - (a.ratio ?? 0))
      for (const x of sib.slice(0, full ? 6 : 2)) add('c:' + x.child, 'company', co(x.child), 'parent', 1, `${co(l.parent)}のグループ会社`)
    }
    const offs = (I.officersOf.get(c) || []).filter((x) => x.now)
    // 他社ともつながる人（兼任・略歴）を先に、次に役職の高い順
    const linked = (p) => new Set([...p.roles.map((r) => r.corp_no), ...(p.career_corps || [])].filter((x) => x !== c && co(x))).size
    offs.sort((a, b) => linked(b.p) - linked(a.p) || titleRank(a.r.title) - titleRank(b.r.title))
    for (const { p, r } of offs.slice(0, full ? 9 : 3)) add('p:' + p.id, 'person', p.name, 'officer', 1.4, `${r.title}${r.outside ? '（社外）' : ''}`)
    const ex = [...(I.execsOf.get(c) || [])].sort((a, b) => titleRank(a.roles[0].title) - titleRank(b.roles[0].title))
    for (const p of ex.slice(0, full ? 4 : 0)) add('p:' + p.id, 'person', p.name, 'exec', 1, p.roles[0].title)
    for (const p of (I.careerOf.get(c) || []).slice(0, full ? 5 : 2)) add('p:' + p.id, 'person', p.name, 'career', 1, `略歴に${co(c)}`)
    // 役員の出身・兼職先（銀行・省庁・他社など。2人以上か今の兼職を先に）
    for (const o of corpOrigins(ctx, I, c).slice(0, full ? 6 : 2)) add(o.id, o.id[0] === 'c' ? 'company' : 'org', o.label, 'alumni', Math.min(4, 1 + o.n), o.note)
    // 略歴にこの会社が出てくる、ほかの会社の役員（この会社の出身者・ここで兼職する人）
    for (const m of orgMembers(I, 'c:' + c).filter((m) => !(I.persons.get(m.p)?.roles || []).some((r) => r.corp_no === c)).slice(0, full ? 5 : 2))
      add('p:' + m.p, 'person', I.persons.get(m.p)?.name, m.kind, 1, m.note)
    for (const { e, other, dir } of lines(c, 'merged_into').slice(0, full ? 8 : 3))
      add('c:' + other, 'company', co(other), 'merged', 2, dir > 0 ? `${ym(e.valid_from)}に${co(other)}へ合併` : `${ym(e.valid_from)}に合併して承継`)
    // 大株主（信託口などを除いた会社の株主）と、政策保有株式（取引先などの株を持ち合う）
    for (const { e, other, dir } of lines(c, 'shareholder_of').sort((a, b) => (b.e.amount ?? 0) - (a.e.amount ?? 0)).slice(0, full ? 8 : 3))
      add('c:' + other, 'company', co(other), 'holder', Math.min(4, 1 + (e.amount || 0) / 5), dir < 0 ? `大株主 ${e.evidence}` : `${co(other)}の大株主（${e.evidence}）`)
    for (const { e, other, dir } of lines(c, 'holds_shares_of').sort((a, b) => (b.e.amount ?? 0) - (a.e.amount ?? 0)).slice(0, full ? 8 : 3))
      add('c:' + other, 'company', co(other), 'xhold', Math.min(3, 1 + Math.log10(1 + (e.amount || 0)) / 1.5),
        `${dir > 0 ? `${co(other)}の株を保有` : `${co(other)}がこの会社の株を保有`}${e.amount != null ? `（${Math.round(e.amount).toLocaleString()}百万円）` : ''}${/相手も/.test(e.evidence || '') ? '・持ち合い' : ''}`)
    for (const i of (I.sanctionsOf.get(c) || []).slice(0, full ? 8 : 3)) {
      const x = I.sanctions[i]
      add('e:' + i, 'event', evLabel(x), 'sanction', 2, `${x.agency}・${x.kind}${x.law ? '・' + x.law : ''}`)
    }
    for (const { e, other } of lines(c, 'won_from').sort((a, b) => b.e.n - a.e.n))
      add('a:' + other, 'agency', e.b_name, 'won', Math.min(4, 1 + e.n / 3), `落札${e.n}件・${oku(e.amount || 0)}${span(e) ? `（${span(e)}）` : ''}${guess(e)}`)
    // 国（Gビズインフォ）: 表彰した機関・補助金を出した機関・契約した機関
    for (const [rel, kind, verb] of GOV_LINES)
      for (const { e, other } of lines(c, rel).sort((a, b) => b.e.n - a.e.n || (b.e.amount || 0) - (a.e.amount || 0)).slice(0, full ? 6 : 2))
        add('a:' + other, 'agency', e.b_name, kind, Math.min(3, 1 + e.n / 4), govNote(e, verb))
    for (const { e, other } of lines(c, 'jv_with').sort((a, b) => b.e.n - a.e.n).slice(0, full ? 6 : 2))
      add('c:' + other, 'company', co(other), 'jv', 1.5, `JV ${e.n}件${span(e) ? `（${span(e)}）` : ''}${guess(e)}`)
    for (const { e, other } of lines(c, 'bid_against').sort((a, b) => b.e.n - a.e.n).slice(0, full ? 6 : 2))
      add('c:' + other, 'company', co(other), 'rival', Math.min(3, 1 + e.n / 4), `${e.evidence}${span(e) ? '・' + span(e) : ''}${guess(e)}`)
    // 建設物件（条例の届出・業界紙/リリースの見出し）: 施工・設計・施主した物件（新しい順）と、施主⇔施工の取引
    for (const [rel, kind, verb] of [['builds', 'build', '施工'], ['designs', 'design', '設計'], ['orders', 'order', '施主']])
      for (const { e } of lines(c, rel).sort((a, b) => String(b.e.valid_from).localeCompare(String(a.e.valid_from))).slice(0, full ? 6 : 2))
        add('b:' + e.b, 'project', short(e.b_name), kind, 1.3, `${verb}・${e.evidence || ''}${e.valid_from ? '・' + ymd(e.valid_from) : ''}${guess(e)}`)
    for (const { e, other, dir } of lines(c, 'built_for').sort((a, b) => b.e.n - a.e.n).slice(0, full ? 6 : 2))
      add('c:' + other, 'company', co(other), 'client', Math.min(4, 1 + e.n / 2), `${dir > 0 ? `${co(other) || ''}の物件を${e.n}件施工` : `この会社の物件を${e.n}件施工`}${guess(e)}`)
    for (const [o, n] of top(I.coNews.get(c), full ? 7 : 3)) if (co(o)) add('c:' + o, 'company', co(o), 'news', Math.min(4, 1 + n / 3), `ニュースで同時に${n}件`)
    for (const [t, n] of top(I.corpTheme.get(c), full ? 4 : 2)) add('t:' + t, 'theme', themeName(ctx, t), 'theme', Math.min(3, 1 + n / 10), `ニュース${n}件`)
    for (const i of (I.newsOfCorp.get(c) || []).slice(0, full ? 5 : 2)) add('n:' + i, 'news', short(I.items[i].title), 'headline', 1, `${ymd(I.items[i].date)} ${I.items[i].media || ''}`)
    if (full) {
      const segs = latest(I.segs?.get(c), 'period')
      for (const s of segs.slice(0, 6)) add('s:' + c + '|' + s.segment, 'segment', s.segment, 'segment', 1, s.revenue ? `売上 ${oku(s.revenue)}` : '')
    }
  } else if (type === 'p') {
    const p = I.persons.get(key)
    if (p) {
      for (const r of p.roles) add('c:' + r.corp_no, 'company', co(r.corp_no), p.staff ? 'exec' : 'officer', 1.6, `${r.title || ''}${r.outside ? '（社外）' : ''}・${r.period || ''}`)
      for (const h of p.history || []) add('c:' + h.corp_no, 'company', co(h.corp_no), 'exec', 1, `${h.title || ''}・${h.when || ''}`)
      for (const c of p.career_corps || []) add('c:' + c, 'company', co(c), 'career', 1, '略歴に出てくる会社')
      // 同じ会社の役員（他社ともつながる人を先に）。人から人へたどれるように
      const mine = new Set(p.roles.map((r) => r.corp_no))
      const linked = (q) => new Set([...q.roles.map((r) => r.corp_no), ...(q.career_corps || [])].filter((x) => !mine.has(x))).size
      for (const c of [...mine].slice(0, 3)) {
        const cols = [...(I.officersOf.get(c) || []).filter((x) => x.now && x.p.id !== key).map((x) => ({ q: x.p, t: x.r.title })),
          ...(I.execsOf.get(c) || []).filter((q) => q.id !== key).map((q) => ({ q, t: q.roles[0].title }))]
        cols.sort((a, b) => linked(b.q) - linked(a.q) || titleRank(a.t) - titleRank(b.t))
        for (const { q, t } of cols.slice(0, full ? 6 : 2)) add('p:' + q.id, 'person', q.name, 'colleague', 1, `${co(c)}の${t || '役員'}`)
      }
      for (const x of peers(ctx, I, p).slice(0, full ? 6 : 2)) add('p:' + x.q.id, 'person', x.q.name, 'peer', x.w, x.note)
      // 社外へ: 略歴の勤め先・出身（銀行・省庁・他社…）、今の兼職、団体の役職、前任・後任、名前が出た見出し
      for (const x of personOut(I, key).slice(0, full ? 14 : 4)) add(x.id, x.type, x.label, x.kind, x.w, x.note)
    }
  } else if (type === 'o') {
    // 組織（略歴に出てくる銀行・省庁・監査法人・他社・団体）: そこを経た人と、その人たちが今いる会社
    const ps = orgMembers(I, id)
    for (const m of ps.slice(0, full ? 14 : 4)) add('p:' + m.p, 'person', I.persons.get(m.p)?.name, m.kind, m.now ? 2 : 1, m.note)
    for (const [c, n] of top(alumniCorps(I, id), full ? 10 : 3)) if (co(c)) add('c:' + c, 'company', co(c), 'alumni', Math.min(4, 1 + n), `${I.orgInfo.get(key)?.name || ''}を経た役員が${n}人`)
  } else if (type === 'g') {
    const g = catOf(ctx, key)
    if (g) {
      for (const c of g.members) add('c:' + c, 'company', co(c), 'member', 1, g.name)
      const sum = new Map()
      for (const c of g.members) for (const [t, n] of I.corpTheme.get(c) || []) sum.set(t, (sum.get(t) || 0) + n)
      for (const [t, n] of top(new Map([...sum].filter(([t]) => t !== key)), 4)) add('t:' + t, 'theme', themeName(ctx, t), 'theme', Math.min(3, 1 + n / 20), `ニュース${n}件`)
    }
  } else if (type === 't') {
    for (const [c, n] of top(I.themeCorp.get(key), full ? 16 : 6)) if (co(c)) add('c:' + c, 'company', co(c), 'theme', Math.min(4, 1 + n / 4), `このテーマのニュース${n}件`)
    for (const [t, n] of top(I.themeTheme.get(key), 4)) add('t:' + t, 'theme', themeName(ctx, t), 'theme', 1, `同じ記事に${n}件`)
    for (const i of (I.newsOfTheme.get(key) || []).slice(0, full ? 6 : 2)) add('n:' + i, 'news', short(I.items[i].title), 'headline', 1, `${ymd(I.items[i].date)} ${I.items[i].media || ''}`)
  } else if (type === 'n') {
    // ニュース: 出てくる会社・テーマと、過去の似たニュース（同じ会社かテーマを持ち、見出しの言葉が近いもの）
    const x = I.items[+key]
    if (x) {
      for (const c of x.cs) if (co(c)) add('c:' + c, 'company', co(c), 'headline', 2, '見出しに出てくる会社')
      for (const t of x.ts) add('t:' + t, 'theme', themeName(ctx, t), 'headline', 1.5, 'このニュースのテーマ')
      for (const s of similarNews(I, +key).slice(0, full ? 8 : 3)) add('n:' + s.i, 'news', short(I.items[s.i].title), 'similar', Math.min(3, 0.8 + s.score * 6), `${ymd(I.items[s.i].date)}・${s.why}`)
    }
  } else if (type === 'a') {
    // 発注者（地方整備局）: 落札の多い会社から
    for (const { e, other } of lines(key, 'won_from').sort((a, b) => b.e.n - a.e.n).slice(0, full ? 16 : 6))
      add('c:' + other, 'company', co(other), 'won', Math.min(4, 1 + e.n / 3), `落札${e.n}件・${oku(e.amount || 0)}${guess(e)}`)
    for (const i of (I.sanctionsBy.get(key) || []).slice(0, full ? 12 : 4)) {
      const x = I.sanctions[i]
      add('e:' + i, 'event', evLabel(x), 'sanction', 1.5, `${x.name}・${x.d}`)
    }
    for (const [rel, kind, verb] of GOV_LINES)
      for (const { e, other } of lines(key, rel).sort((a, b) => b.e.n - a.e.n || (b.e.amount || 0) - (a.e.amount || 0)).slice(0, full ? 10 : 4))
        if (co(other)) add('c:' + other, 'company', co(other), kind, Math.min(3, 1 + e.n / 4), govNote(e, verb))
  } else if (type === 'e') {
    // 処分: 処分された会社・処分した機関・同じ日に同じ機関から同じ処分を受けた会社（同じ事件のことが多い）・その会社のほかの処分
    const x = I.sanctions[+key]
    if (x) {
      add('c:' + x.corp_no, 'company', co(x.corp_no) || x.name, 'sanction', 3, `${x.action}を受けた会社`)
      add('a:' + x.ag, 'agency', x.agency, 'sanction', 2, `${x.kind}をした機関`)
      for (const j of (I.sameCase.get(x.ag + '|' + x.d + '|' + x.kind) || []).filter((j) => j !== +key).slice(0, full ? 10 : 4))
        add('c:' + I.sanctions[j].corp_no, 'company', co(I.sanctions[j].corp_no) || I.sanctions[j].name, 'sanction', 1.5, `同じ日に同じ機関から${I.sanctions[j].action}`)
      for (const j of (I.sanctionsOf.get(x.corp_no) || []).filter((j) => j !== +key).slice(0, full ? 6 : 2))
        add('e:' + j, 'event', evLabel(I.sanctions[j]), 'sanction', 1, `この会社のほかの処分（${I.sanctions[j].agency}）`)
    }
  } else if (type === 'b') {
    // 物件: 施主・設計・施工の会社
    const ROLE = { builds: ['build', '施工'], designs: ['design', '設計'], orders: ['order', '施主'] }
    for (const { e, other } of I.lineOf.get(key) || []) {
      const r = ROLE[e.rel]; if (!r) continue
      add('c:' + other, 'company', co(other) || (e.a_name || '').replace(CORP_WORDS, '').trim(), r[0], 2, `${r[1]}${guess(e)}`)
    }
  } else if (type === 's') {
    const [c, seg] = [key.split('|')[0], key.split('|').slice(1).join('|')]
    add('c:' + c, 'company', co(c), 'segment', 2, '')
    // 同じ名前の事業を持つほかの会社（売上の大きい順）
    for (const x of (I.corpsBySeg.get(I.segName(seg)) || []).filter((x) => x.c !== c && co(x.c)).sort((a, b) => (b.revenue ?? 0) - (a.revenue ?? 0)).slice(0, full ? 10 : 4))
      add('c:' + x.c, 'company', co(x.c), 'sameseg', 1, `${x.seg}${x.revenue ? ` 売上 ${oku(x.revenue)}` : ''}`)
  }
  // 同じ点が2回出たら最初のものだけ
  const seen = new Set()
  return out.filter((x) => !seen.has(x.id) && seen.add(x.id))
}

// Gビズインフォの線（scripts/edges.py の gbiz）: [線の種類, 図の線, 言い方]
const GOV_RELS = ['commended_by', 'subsidized_by', 'procured_by']
const GOV_LINES = [['commended_by', 'award', '表彰'], ['subsidized_by', 'subsidy', '補助金'], ['procured_by', 'procure', '契約']]
const govNote = (e, verb) => `${verb}${e.n}件${e.amount ? '・' + (e.amount >= 1e8 ? (e.amount / 1e8).toFixed(1) + '億円' : Math.round(e.amount / 1e4).toLocaleString() + '万円') : ''}${e.valid_to ? '（最近 ' + String(e.valid_to instanceof Date ? e.valid_to.toISOString() : e.valid_to).slice(0, 7) + '）' : ''}${e.evidence ? '・' + String(e.evidence).slice(0, 40) : ''}`
const short = (t) => { t = String(t || ''); return t.length > 26 ? t.slice(0, 25) + '…' : t }
const ymd = (d) => d == null ? '' : (d instanceof Date ? d.toISOString() : String(d)).slice(0, 10)
// 見出しを2文字ずつに分けた集合（似ている度合いを測る）。助詞・記号は除く
const grams = (t) => { const s = String(t || '').replace(/[\s\p{P}\p{S}・／]|[のにをはがとでへもや]/gu, ''); const g = new Set(); for (let i = 0; i < s.length - 1; i++) g.add(s.slice(i, i + 2)); return g }
// 過去の似たニュース: 同じ会社かテーマを持つ、それより前の見出しから、言葉の重なり（Jaccard）が大きいもの
function similarNews(I, i) {
  const x = I.items[i]; if (!x) return []
  x.g ??= grams(x.title)
  const d0 = I.dkey(i), cand = new Map()
  for (const c of x.cs) for (const j of (I.newsOfCorp.get(c) || []).slice(0, 400)) cand.set(j, '同じ会社')
  for (const t of x.ts) for (const j of (I.newsOfTheme.get(t) || []).slice(0, 400)) if (!cand.has(j)) cand.set(j, '同じテーマ')
  const out = []
  for (const [j, why] of cand) {
    if (j === i || I.dkey(j) > d0) continue
    const y = I.items[j]; y.g ??= grams(y.title)
    let inter = 0; for (const a of x.g) if (y.g.has(a)) inter++
    const score = inter / (x.g.size + y.g.size - inter || 1)
    if (score >= 0.12 && y.title !== x.title) out.push({ i: j, score, why: `${why}・言葉が${Math.round(score * 100)}%重なる` })
  }
  return out.sort((a, b) => b.score - a.score)
}

// 人から社外へ: 略歴の組織・兼職・団体、前任・後任、見出し。返り値 [{id,type,label,kind,w,note}]
function personOut(I, key) {
  const out = []
  const nameOfNode = (x) => x.to[0] === 'o' ? I.orgInfo.get(x.to.slice(2))?.name : x.to[0] === 'p' ? I.persons.get(x.to.slice(2))?.name : x.e.b_name
  for (const x of I.personLines.get(key) || []) {
    const e = x.e
    if (e.rel === 'career_at' || e.rel === 'assoc_role') {
      const kind = e.rel === 'assoc_role' ? 'assoc' : x.now ? 'concurrent' : 'workedat'
      out.push({ id: x.to, type: x.to[0] === 'c' ? 'company' : 'org', label: shortOrg(e.b_name), kind, w: x.now ? 2 : 1.2,
        note: `${span(e)}${x.roles ? '・' + x.roles.slice(0, 40) : ''}（${x.now ? '今も兼職' : '有報の略歴'}）`, rank: x.now ? 0 : e.rel === 'assoc_role' ? 1 : 2, d: String(e.valid_from || '') })
    } else if (e.rel === 'succeeded') {
      const what = String(e.evidence || '').split('｜')[1] || ''
      out.push({ id: x.to, type: 'person', label: nameOfNode(x) || (x.back ? e.a_name : e.b_name), kind: 'succession', w: 1.6,
        note: `${x.back ? '後任' : '前任'}（${what}・${ym(e.valid_from)}）${guess(e)}`, rank: 0.5, d: String(e.valid_from || '') })
    } else if (e.rel === 'mentioned_in') {
      out.push({ id: x.to, type: 'news', label: short(e.b_name), kind: 'mention', w: 1, note: `${ymd(e.valid_from)} ${e.source || ''}${guess(e)}`, rank: 3, d: String(e.valid_from || '') })
    }
  }
  return out.sort((a, b) => a.rank - b.rank || b.d.localeCompare(a.d))
}
const shortOrg = (n) => String(n || '').replace(/株式会社|有限会社|合同会社|一般社団法人|公益社団法人|一般財団法人|公益財団法人|独立行政法人|国立研究開発法人|国立大学法人|学校法人|\(株\)/g, '').trim()
// 組織の点（o:… か c:…）を略歴に持つ人。今の兼職を先に
function orgMembers(I, id) {
  return (I.orgPeople.get(id) || []).map(({ p, x }) => ({ p, now: x.now, kind: x.e.rel === 'assoc_role' ? 'assoc' : x.now ? 'concurrent' : 'workedat',
    note: `${span(x.e)}${x.roles ? '・' + x.roles.slice(0, 30) : ''}（${x.now ? '今も兼職' : '有報の略歴'}）` }))
    .filter((m) => I.persons.get(m.p)).sort((a, b) => (b.now - a.now))
}
// 組織を経た人たちが今いる会社 → 人数
function alumniCorps(I, id) {
  const m = new Map()
  for (const x of orgMembers(I, id)) for (const c of new Set((I.persons.get(x.p)?.roles || []).map((r) => r.corp_no))) if ('c:' + c !== id) m.set(c, (m.get(c) || 0) + 1)
  return m
}
// 会社の今の役員の出身・兼職先（組織 → 人数）。ほかの会社とつながる組織（その組織を経た役員がほかの会社にもいる）を先に
function corpOrigins(ctx, I, c) {
  const m = new Map()
  for (const { p } of (I.officersOf.get(c) || []).filter((x) => x.now)) {
    for (const x of I.personLines.get(p.id) || []) {
      if (!['career_at', 'assoc_role'].includes(x.e.rel) || x.to === 'c:' + c) continue
      const o = m.get(x.to) || { id: x.to, label: shortOrg(x.e.b_name), n: 0, now: 0, who: [] }
      o.n++; if (x.now) o.now++; o.who.push(p.name)
      m.set(x.to, o)
    }
  }
  return [...m.values()].map((o) => ({ ...o, reach: alumniCorps(I, o.id).size, note: `役員の${o.who.slice(0, 2).join('・')}${o.n > 2 ? `ほか${o.n - 2}人` : ''}が${o.now ? '兼職・' : ''}経歴に持つ` }))
    .sort((a, b) => (b.reach > 1) - (a.reach > 1) || b.n - a.n || b.reach - a.reach)
}

// 人どうしの推定のつながり: 略歴・役職に同じ会社が出てきて、生まれ年が5年以内（同年代）。
// 強さ w は 同じ会社の数 × 年の近さ。今どちらも同じ会社の役員なら「同じ会社の役員」の線があるので除く
function peers(ctx, I, p) {
  if (!p?.birth_ym || !p.roles) return []
  const y = +p.birth_ym.slice(0, 4)
  const mine = new Set([...p.roles.map((r) => r.corp_no), ...(p.career_corps || [])])
  const nowCorps = new Set(p.roles.map((r) => r.corp_no))
  const cand = new Map()
  for (const c of mine) for (const q of I.peopleByCorp.get(c) || []) {
    if (q.id === p.id) continue
    const d = Math.abs(+q.birth_ym.slice(0, 4) - y)
    if (d > 5) continue
    const qNow = new Set(q.roles.map((r) => r.corp_no))
    if (nowCorps.has(c) && qNow.has(c)) continue
    if (!cand.has(q.id)) cand.set(q.id, { q, d, corps: [] })
    cand.get(q.id).corps.push(c)
  }
  const co = (c) => ctx.corpName(c) || I.nameOf.get(c) || ''
  return [...cand.values()].map((x) => ({ ...x, w: Math.min(3, x.corps.length * (1 - x.d / 6) * 1.5 + 0.5),
    note: `${x.corps.map(co).filter(Boolean).slice(0, 2).join('・')}に経歴・生まれ年の差${x.d}年（推定）` }))
    .sort((a, b) => b.w - a.w)
}

function latest(list, col) {
  if (!list?.length) return []
  const p = list.reduce((m, x) => String(x[col]) > m ? String(x[col]) : m, '')
  return list.filter((x) => String(x[col]) === p).sort((a, b) => (b.revenue ?? 0) - (a.revenue ?? 0))
}
const oku = (v) => { const o = v / 1e8; return Math.abs(o) >= 10000 ? `${(o / 10000).toFixed(2)}兆円` : `${Math.round(o).toLocaleString()}億円` }

// 図にのせた点どうしの、ほかのつながり（例: 中心の2社が同じ人を役員に持つ、子会社どうしがニュースで一緒に出る）
function crossEdges(ctx, I, nodes, edges) {
  const has = (a, b) => edges.some((e) => (e.a === a && e.b === b) || (e.a === b && e.b === a))
  const ids = [...nodes.keys()]
  const corps = ids.filter((x) => x[0] === 'c').map((x) => x.slice(2))
  const cs = new Set(corps)
  const add = (a, b, kind, w, note) => { if (nodes.has(a) && nodes.has(b) && a !== b && !has(a, b)) edges.push({ a, b, kind, w, note }) }
  for (const c of corps) {
    for (const l of ctx.rel.children.get(c) || []) if (l.child && cs.has(l.child)) add('c:' + c, 'c:' + l.child, 'parent', 2, `${l.category}${l.ratio != null ? `（${l.ratio}%）` : ''}`)
    for (const [o, n] of I.coNews.get(c) || []) if (cs.has(o) && n >= 2 && c < o) add('c:' + c, 'c:' + o, 'news', Math.min(4, 1 + n / 3), `ニュースで同時に${n}件`)
    for (const g of I.catsOf.get(c) || []) add('g:' + g.id, 'c:' + c, 'member', 1, g.name)
    // テーマと会社の線は、その会社で多いテーマ2つまで（全部引くと図が線で埋まる）
    for (const [t, n] of top(I.corpTheme.get(c), 2)) if (n >= 5) add('t:' + t, 'c:' + c, 'theme', Math.min(3, 1 + n / 10), `ニュース${n}件`)
  }
  for (const id of ids) if (id[0] === 'p') {
    const p = I.persons.get(id.slice(2))
    for (const r of p?.roles || []) add(id, 'c:' + r.corp_no, p.staff ? 'exec' : 'officer', 1.4, r.title || '')
    for (const c of p?.career_corps || []) add(id, 'c:' + c, 'career', 1, '略歴に出てくる会社')
    for (const x of personOut(I, id.slice(2))) if (x.type !== 'news') add(id, x.id, x.kind, x.w, x.note)
  }
}

// 中心（focus: ['c:法人番号' ...]）から図を組み立てる
export async function buildGraph(ctx, focus, opt = {}) {
  const I = await graphIndex(ctx)
  const max = opt.max || 64
  // opt.kinds: 見せる線の種類（Set）。null なら全部。見せなかった線の種類と数は G.more に入れる（「＋ほかのつながり」ボタン用）
  const kinds = opt.kinds || null
  const more = new Map()
  const nbrs = (id, full) => neighbors(ctx, I, id, full).filter((n) => {
    if (!kinds || kinds.has(n.kind)) return true
    if (focus.includes(id)) more.set(n.kind, (more.get(n.kind) || 0) + 1)
    return false
  })
  const nodes = new Map(), edges = []
  const label = (id) => {
    const [t, k] = [id[0], id.slice(2)]
    if (t === 'c') return ctx.corpName(k) || I.nameOf.get(k) || k
    if (t === 'a') return I.agencyName.get(k)
    if (t === 'e') return evLabel(I.sanctions[+k])
    if (t === 'n') return short(I.items[+k]?.title)
    if (t === 'p') return I.persons.get(k)?.name
    if (t === 'g') return catOf(ctx, k)?.name
    if (t === 't') return themeName(ctx, k)
    if (t === 's') return k.split('|')[1]
    if (t === 'b') return short(I.projName.get(k))
    if (t === 'o') return shortOrg(I.orgInfo.get(k)?.name)
  }
  const TYPE_OF = { c: 'company', p: 'person', g: 'category', t: 'theme', s: 'segment', a: 'agency', n: 'news', e: 'event', b: 'project', o: 'org' }
  for (const f of focus) { const l = label(f); if (l) nodes.set(f, { id: f, type: TYPE_OF[f[0]], label: l, level: 0 }) }
  if (!nodes.size) return null
  const many = nodes.size > 1
  // スマホは線の種類ごとに3つまで（子会社ばかりにならないように）
  const perKind = opt.small ? 3 : many ? 5 : 99
  for (const f of [...nodes.keys()]) {
    const k = new Map()
    for (const n of nbrs(f, !many || nodes.size <= 2)) {
      k.set(n.kind, (k.get(n.kind) || 0) + 1)
      if (k.get(n.kind) > perKind && !nodes.has(n.id)) continue
      if (nodes.size >= max && !nodes.has(n.id)) continue
      if (!nodes.has(n.id)) nodes.set(n.id, { id: n.id, type: n.type, label: n.label, level: 1 })
      edges.push({ a: f, b: n.id, kind: n.kind, w: n.w, note: n.note })
    }
  }
  // 真ん中が1点で、つながりが少ないとき（人・子会社・発注者・事業など）は、その先（2段目）も出して行き止まりにしない
  if (!many && (focus[0][0] === 'p' || focus[0][0] === 'o' || nodes.size < 14)) {
    for (const id of [...nodes.keys()].filter((x) => x !== focus[0] && (x[0] === 'c' || x[0] === 'p' || x[0] === 'o'))) {
      for (const n of nbrs(id, false)) {
        if (nodes.size >= 40) break
        if (n.type === 'segment' || n.kind === 'news' || n.kind === 'member') continue
        if (!nodes.has(n.id)) nodes.set(n.id, { id: n.id, type: n.type, label: n.label, level: 2 })
        edges.push({ a: id, b: n.id, kind: n.kind, w: n.w, note: n.note })
      }
    }
  }
  crossEdges(ctx, I, nodes, edges)
  if (kinds) for (let i = edges.length - 1; i >= 0; i--) if (!kinds.has(edges[i].kind)) edges.splice(i, 1)
  // 同じ2点の線は1本だけ（先に引いたもの＝中心から見たつながりを残す）
  const seenE = new Set()
  for (let i = 0; i < edges.length; i++) {
    const k = [edges[i].a, edges[i].b].sort().join('~')
    if (seenE.has(k)) edges.splice(i--, 1); else seenE.add(k)
  }
  for (const e of edges) { nodes.get(e.a).deg = (nodes.get(e.a).deg || 0) + 1; nodes.get(e.b).deg = (nodes.get(e.b).deg || 0) + 1 }
  // 線が残らなかった点は外す（線の種類で絞ったとき）
  const used = new Set(edges.flatMap((e) => [e.a, e.b]))
  const keep = [...nodes.values()].filter((n) => n.level === 0 || used.has(n.id))
  return { focus: keep.filter((n) => n.level === 0).map((n) => n.id), nodes: keep, edges, I, more, kinds }
}

// ---------- 示唆と次の質問 ----------
// 図のつながりから読めることを文にする（数字は件数・比率を添える）。q は「次に聞くこと」の質問
export function insights(ctx, G) {
  const { I } = G
  const co = (c) => ctx.corpName(c) || I.nameOf.get(c)
  const lines = (k, rel) => (I.lineOf.get(k) || []).filter((x) => x.e.rel === rel)
  const qn = (c) => ctx.shortName(c)
  const per = [], perN = []
  for (const f of G.focus) {
    const out = [], next = []
    per.push(out); perN.push(next)
    const [t, k] = [f[0], f.slice(2)]
    if (t === 'c') {
      const name = co(k)
      const par = (ctx.rel.parents.get(k) || []).filter((l) => l.parent)
      for (const l of par) {
        out.push({ k: 'parent', text: `${name}は${co(l.parent)}の${l.category}${l.ratio != null ? `（議決権${l.ratio}%）` : ''}。`, go: 'c:' + l.parent })
        // 親会社が建設関連の会社データに無い（社名が引けず法人番号になる）ときは、検索しても出ないので次の質問にしない
        if (!/^\d+$/.test(qn(l.parent))) next.push({ q: `${qn(l.parent)}の関係会社`, why: `親会社 ${co(l.parent)} のグループ全体` })
      }
      const kids = ctx.rel.children.get(k) || []
      if (kids.length) {
        const by = new Map(); for (const l of kids) by.set(l.category, (by.get(l.category) || 0) + 1)
        const named = kids.filter((l) => l.child).length
        out.push({ k: 'parent', text: `${name}の関係会社は${kids.length}社（${[...by].map(([c, n]) => `${c}${n}社`).join('・')}）。うち${named}社は法人番号で特定でき、図にたどれます。` })
        next.push({ q: `${qn(k)}の子会社`, why: `関係会社${kids.length}社の一覧と出入り` })
      }
      // 兼任（ほかの上場会社の役員も務める人）と、役員の略歴に多い会社
      const offs = (I.officersOf.get(k) || []).filter((x) => x.now)
      const inter = offs.filter(({ p }) => p.roles.some((r) => r.corp_no !== k))
      for (const { p, r } of inter.slice(0, 3)) {
        const others = [...new Set(p.roles.filter((x) => x.corp_no !== k).map((x) => x.corp_no))]
        out.push({ k: 'officer', text: `${p.name}（${r.title}）は${others.map(co).join('・')}の役員も務めています（兼任）。`, go: 'p:' + p.id })
        next.push({ q: p.name, why: `${name}と${co(others[0])}をつなぐ人` })
      }
      const origin = new Map()
      for (const { p } of offs) for (const c of p.career_corps || []) if (c !== k && co(c)) origin.set(c, (origin.get(c) || 0) + 1)
      const [o1] = top(origin, 1)
      if (o1) out.push({ k: 'career', text: `${name}の今の役員${offs.length}人のうち${o1[1]}人の略歴に${co(o1[0])}が出てきます。`, go: 'c:' + o1[0] })
      const ori = corpOrigins(ctx, I, k).filter((o) => o.reach > 0)
      if (ori.length) out.push({ k: 'alumni', text: `役員の出身・兼職先で、ほかの会社ともつながる組織: ${ori.slice(0, 4).map((o) => `${o.label}（ほかに${o.reach}社）`).join('・')}。`, go: ori[0].id })
      const execs = I.execsOf.get(k) || []
      if (offs.length || execs.length) next.push({ q: `${qn(k)}の役員`, why: `取締役・監査役${offs.length}人${execs.length ? `、執行役員など${execs.length}人` : ''}` })
      // ニュースで一緒に出る会社
      const pals = top(I.coNews.get(k), 3).filter(([c]) => co(c))
      if (pals.length) {
        const h = I.coNewsHead.get(k + '|' + pals[0][0])
        out.push({ k: 'news', text: `${name}とニュースで一緒に名前が出るのは${pals.map(([c, n]) => `${co(c)}（${n}件）`).join('・')}。${h ? `直近は「${h.title}」。` : ''}`, go: 'c:' + pals[0][0] })
        if (ctx.isListed(pals[0][0]) && ctx.isListed(k)) next.push({ q: `${qn(k)}と${qn(pals[0][0])}の比較`, why: `ニュースで${pals[0][1]}件一緒に出る相手と決算を並べる` })
      }
      // 公共工事（国の地方整備局・自治体の入札結果）: どこから何件取っているか、よく競う相手、合併の履歴
      const won = lines(k, 'won_from').sort((a, b) => b.e.n - a.e.n)
      if (won.length) {
        const n = won.reduce((s, x) => s + x.e.n, 0), amt = won.reduce((s, x) => s + (x.e.amount || 0), 0)
        const ds = (f) => won.map((x) => x.e[f]).filter(Boolean).map((d) => (d instanceof Date ? d.toISOString() : String(d)))
        const all = { valid_from: ds('valid_from').sort()[0], valid_to: ds('valid_to').sort().at(-1) }
        out.push({ k: 'won', text: `${name}は公共工事を${won.map((x) => `${x.e.b_name}から${x.e.n}件`).join('・')}落札（合計 ${oku(amt)}${span(all) ? '、' + span(all) : ''}）。`, go: 'a:' + won[0].other })
      }
      // 建設物件: 施工・設計・施主の件数と、よく組む施主・施工会社
      const pj = { builds: lines(k, 'builds'), designs: lines(k, 'designs'), orders: lines(k, 'orders') }
      const npj = pj.builds.length + pj.designs.length + pj.orders.length
      if (npj) {
        const last = [...pj.builds, ...pj.designs, ...pj.orders].sort((a, b) => String(b.e.valid_from).localeCompare(String(a.e.valid_from)))[0]
        out.push({ k: 'build', text: `${name}が関わる建設物件は${npj}件（施工${pj.builds.length}・設計${pj.designs.length}・施主${pj.orders.length}。条例の届出と業界紙・リリースの見出しから）。直近は「${short(last.e.b_name)}」（${ymd(last.e.valid_from)}・${last.e.evidence || ''}）。`, go: 'b:' + last.e.b })
        next.push({ q: `${qn(k)}の物件`, why: `施工・設計・施主の物件${npj}件を地図と一覧で` })
      }
      const cl = lines(k, 'built_for').sort((a, b) => b.e.n - a.e.n).filter((x) => co(x.other))
      const asC = cl.filter((x) => x.dir > 0), asO = cl.filter((x) => x.dir < 0)
      if (asC.length) out.push({ k: 'client', text: `${name}が施工した物件の施主は${asC.slice(0, 3).map((x) => `${co(x.other)}（${x.e.n}件）`).join('・')}${guess(asC[0].e)}。`, go: 'c:' + asC[0].other })
      if (asO.length) out.push({ k: 'client', text: `${name}の物件を施工したのは${asO.slice(0, 3).map((x) => `${co(x.other)}（${x.e.n}件）`).join('・')}${guess(asO[0].e)}。`, go: 'c:' + asO[0].other })
      const riv = lines(k, 'bid_against').sort((a, b) => b.e.n - a.e.n).filter((x) => co(x.other))
      if (riv.length) out.push({ k: 'rival', text: `同じ入札でよく競う相手は${riv.slice(0, 3).map((x) => `${co(x.other)}（${x.e.n}回）`).join('・')}。`, go: 'c:' + riv[0].other })
      const mg = lines(k, 'merged_into')
      const into = mg.filter((x) => x.dir < 0), outOf = mg.filter((x) => x.dir > 0)
      if (into.length) out.push({ k: 'merged', text: `${name}はこれまでに${into.length}社を合併しています（直近は${ym(into.sort((a, b) => String(b.e.valid_from).localeCompare(String(a.e.valid_from)))[0].e.valid_from)}の${co(into[0].other)}）。`, go: 'c:' + into[0].other })
      for (const x of outOf.slice(0, 1)) out.push({ k: 'merged', text: `${name}は${ym(x.e.valid_from)}に${co(x.other)}へ合併し、法人としては閉鎖されています。`, go: 'c:' + x.other })
      // 大株主・政策保有株（持ち合い）
      const hs = lines(k, 'shareholder_of').filter((x) => x.dir < 0 && co(x.other)).sort((a, b) => (b.e.amount ?? 0) - (a.e.amount ?? 0))
      if (hs.length) out.push({ k: 'holder', text: `${name}の大株主（信託銀行の信託口などを除く会社）: ${hs.slice(0, 4).map((x) => `${co(x.other)} ${x.e.amount}%`).join('・')}（有報の大株主の状況）。`, go: 'c:' + hs[0].other })
      const holds = lines(k, 'shareholder_of').filter((x) => x.dir > 0)
      if (holds.length) out.push({ k: 'holder', text: `${name}は${holds.slice(0, 3).map((x) => `${co(x.other)}（${x.e.amount}%）`).join('・')}の大株主です。`, go: 'c:' + holds[0].other })
      const xh = lines(k, 'holds_shares_of').filter((x) => x.dir > 0).sort((a, b) => (b.e.amount ?? 0) - (a.e.amount ?? 0))
      const mutual = xh.filter((x) => /相手も/.test(x.e.evidence || ''))
      if (xh.length) out.push({ k: 'xhold', text: `${name}が持つ政策保有株（取引先などの株）は名寄せできた分で${xh.length}社。多いのは${xh.slice(0, 3).map((x) => `${co(x.other)}（${Math.round(x.e.amount || 0).toLocaleString()}百万円）`).join('・')}。${mutual.length ? `うち相手も${name}の株を持つ（持ち合い）のは${mutual.slice(0, 4).map((x) => co(x.other)).join('・')}${mutual.length > 4 ? `など${mutual.length}社` : ''}。` : ''}`, go: 'c:' + xh[0].other })
      // 処分（国交省ネガティブ情報: 監督処分・指名停止）
      const sx = (I.sanctionsOf.get(k) || []).map((i) => I.sanctions[i])
      if (sx.length) {
        const cnt = {}; for (const x of sx) cnt[x.action] = (cnt[x.action] || 0) + 1
        out.push({ k: 'sanction', text: `${name}は国交省のネガティブ情報に${sx.length}件（${Object.entries(cnt).map(([a, n]) => `${a}${n}件`).join('・')}）。直近は${sx[0].d}の${sx[0].agency}による${sx[0].action}${sx[0].cause ? `（${sx[0].cause.slice(0, 60)}…）` : ''}。`, go: 'e:' + I.sanctionsOf.get(k)[0] })
      }
      // テーマの偏り（全体の記事に占める割合と比べる）
      const ct = I.corpTheme.get(k), nk = I.newsCount.get(k) || 0
      if (ct && nk >= 5) {
        const lift = [...ct].filter(([tt, n]) => n >= 3 && !INDUSTRY.has(tt)).map(([tt, n]) => [tt, n / nk, (I.themeCount.get(tt) || 0) / I.total, n]).sort((a, b) => b[1] / b[2] - a[1] / a[2])
        const L = lift[0]
        if (L && L[1] / L[2] >= 1.5) {
          out.push({ k: 'theme', text: `${name}のニュース${nk}件のうち「${themeName(ctx, L[0])}」が${L[3]}件（${Math.round(L[1] * 100)}%）。記事全体での割合（${Math.round(L[2] * 100)}%）より目立ちます。`, go: 't:' + L[0] })
          next.push({ q: `${qn(k)}の${themeName(ctx, L[0]).split('・')[0]}`, why: `${name}で多い話題（${L[3]}件）` })
        }
      }
      const segs = latest(I.segs?.get(k), 'period')
      const tot = segs.reduce((s, x) => s + (x.revenue > 0 ? x.revenue : 0), 0)
      if (segs.length >= 2 && tot > 0 && segs[0].revenue > 0) {
        out.push({ k: 'segment', text: `${name}の事業の柱は${segs[0].segment}（売上 ${oku(segs[0].revenue)}、セグメント合計の${Math.round(segs[0].revenue / tot * 100)}%）。次が${segs[1].segment}（${oku(segs[1].revenue)}）。` })
        next.push({ q: `${qn(k)}のセグメント推移`, why: `${segs.length}つの事業の売上・利益の推移` })
      }
      for (const g of (I.catsOf.get(k) || []).slice(0, 1)) next.push({ q: `${catQ(g)}の決算比較`, why: `${name}が入る区分（${g.members.length}社）で並べる` })
    } else if (t === 'n') {
      const x = I.items[+k]
      if (x) {
        out.push({ text: `${ymd(x.date)} ${x.media || ''}「${x.title}」` })
        const sim = similarNews(I, +k)
        if (sim.length) out.push({ text: `これまでの似たニュースは${sim.length}件。近いのは${ymd(I.items[sim[0].i].date)}の「${short(I.items[sim[0].i].title)}」（${sim[0].why}）。`, go: 'n:' + sim[0].i })
        for (const c of x.cs.filter(co).slice(0, 1)) next.push({ q: `${qn(c)}のニュース`, why: '見出しに出てくる会社の最近の動き' })
      }
    } else if (t === 'a') {
      const w = lines(k, 'won_from').sort((a, b) => b.e.n - a.e.n)
      const n = w.reduce((s, x) => s + x.e.n, 0)
      if (w.length) out.push({ k: 'won', text: `${I.agencyName.get(k)}の工事を落札した会社は${w.length}社・${n}件（名寄せできた分）。多いのは${w.slice(0, 3).map((x) => `${co(x.other)}（${x.e.n}件）`).join('・')}。`, go: 'c:' + w[0].other })
      const sb = I.sanctionsBy.get(k) || []
      if (sb.length) {
        const cnt = {}; for (const i of sb) cnt[I.sanctions[i].action] = (cnt[I.sanctions[i].action] || 0) + 1
        out.push({ k: 'sanction', text: `${I.agencyName.get(k)}の処分・指名停止は${sb.length}件（${Object.entries(cnt).map(([a, c]) => `${a}${c}件`).join('・')}）。直近は${I.sanctions[sb[0]].d}の${I.sanctions[sb[0]].name}。`, go: 'e:' + sb[0] })
      }
    } else if (t === 'b') {
      const ls = I.lineOf.get(k) || []
      const by = (rel) => ls.filter((x) => x.e.rel === rel).map((x) => co(x.other) || (x.e.a_name || '').replace(CORP_WORDS, '').trim()).filter(Boolean)
      const e0 = ls[0]?.e
      if (e0) out.push({ k: 'build', text: `「${I.projName.get(k)}」${e0.valid_from ? `（${ymd(e0.valid_from)}・${e0.evidence || ''}）` : ''}。${by('orders').length ? `施主: ${by('orders').join('・')}。` : ''}${by('designs').length ? `設計: ${by('designs').join('・')}。` : ''}${by('builds').length ? `施工: ${by('builds').join('・')}。` : ''}${ls.some((x) => x.e.confidence === 'C') ? '見出しからの読み取りを含む（推定）。' : ''}出典: ${e0.source || ''}`, go: ls.find((x) => x.e.rel === 'builds') ? 'c:' + ls.find((x) => x.e.rel === 'builds').other : null })
      for (const x of ls.slice(0, 2)) if (co(x.other)) next.push({ q: `${qn(x.other)}の物件`, why: `${co(x.other)}のほかの物件` })
    } else if (t === 'e') {
      const x = I.sanctions[+k]
      if (x) {
        out.push({ k: 'sanction', text: `${x.d} ${x.agency}が${x.name}に${x.action}${x.period_from ? `（${ymd(x.period_from)}〜${ymd(x.period_to)}）` : ''}。${x.law ? `根拠: ${x.law}。` : ''}${x.cause ? `原因: ${x.cause.slice(0, 160)}${x.cause.length > 160 ? '…' : ''}` : ''}`, go: 'c:' + x.corp_no })
        const same = (I.sameCase.get(x.ag + '|' + x.d + '|' + x.kind) || []).filter((j) => j !== +k)
        if (same.length) out.push({ k: 'sanction', text: `同じ日に${x.agency}から${x.kind}を受けた会社が、ほかに${same.length}社: ${same.slice(0, 5).map((j) => I.sanctions[j].name).join('・')}${same.length > 5 ? 'ほか' : ''}（同じ事件の可能性）。`, go: 'c:' + I.sanctions[same[0]].corp_no })
        const other = (I.sanctionsOf.get(x.corp_no) || []).filter((j) => j !== +k)
        if (other.length) out.push({ k: 'sanction', text: `${x.name}のほかの処分: ${other.slice(0, 3).map((j) => `${I.sanctions[j].d} ${I.sanctions[j].agency} ${I.sanctions[j].action}`).join('・')}。`, go: 'e:' + other[0] })
        next.push({ q: `${x.name.replace(CORP_WORDS, '').trim()}のつながり`, why: '処分を受けた会社の取引・資本・役員' })
      }
    } else if (t === 'p') {
      const p = I.persons.get(k)
      if (!p) continue
      const cs = [...new Set([...p.roles.map((r) => r.corp_no), ...(p.history || []).map((h) => h.corp_no)])].filter(co)
      if (cs.length) out.push({ text: `${p.name}が役職を持つ会社: ${cs.map((c) => `${co(c)}（${(p.roles.find((r) => r.corp_no === c) || p.history?.find((h) => h.corp_no === c))?.title || ''}）`).join('・')}。`, go: 'c:' + cs[0] })
      const car = (p.career_corps || []).filter(co)
      if (car.length) out.push({ text: `略歴に出てくる会社: ${car.map(co).join('・')}。` , go: 'c:' + car[0] })
      // 社外へのつながり: 今の兼職・団体・出身と、同じ組織を経た役員がほかの会社に何人いるか
      const po = personOut(I, k)
      const nowx = po.filter((x) => x.kind === 'concurrent'), asx = po.filter((x) => x.kind === 'assoc'), was = po.filter((x) => x.kind === 'workedat')
      if (nowx.length) out.push({ k: 'concurrent', text: `今の兼職: ${nowx.slice(0, 4).map((x) => x.label).join('・')}${nowx.length > 4 ? ` ほか${nowx.length - 4}` : ''}（有報の略歴で「現在に至る」）。`, go: nowx[0].id })
      if (asx.length) out.push({ k: 'assoc', text: `団体の役職: ${asx.slice(0, 3).map((x) => `${x.label}（${x.note.split('・')[1]?.replace(/（.*$/, '') || ''}）`).join('・')}。`, go: asx[0].id })
      const ally = [...nowx, ...asx, ...was].map((x) => ({ x, n: orgMembers(I, x.id).filter((m) => m.p !== k).length, cs: alumniCorps(I, x.id) })).filter((y) => y.n > 0).sort((a, b) => b.cs.size - a.cs.size || b.n - a.n)
      if (ally.length) {
        const y = ally[0]
        out.push({ k: 'workedat', text: `${y.x.label}を経た役員は、ほかに${y.n}人（${[...y.cs.keys()].filter(co).slice(0, 4).map(co).join('・')}${y.cs.size > 4 ? 'ほか' : ''}）。同じ出身・同じ兼職先で会社どうしがつながります。`, go: y.x.id })
        next.push({ q: `${shortOrg(y.x.label)}出身の役員`, why: `${p.name}と同じ組織を経た人`, go: y.x.id })
      } else if (was.length) out.push({ k: 'workedat', text: `略歴の勤め先・出身: ${was.slice(0, 5).map((x) => x.label).join('・')}。`, go: was[0].id })
      const sc = po.filter((x) => x.kind === 'succession')
      if (sc.length) out.push({ k: 'succession', text: `前任・後任: ${sc.slice(0, 3).map((x) => `${x.label}（${x.note}）`).join('・')}。`, go: sc[0].id })
      const mn = po.filter((x) => x.kind === 'mention')
      if (mn.length) out.push({ k: 'mention', text: `名前が出た見出し${mn.length}件。直近: 「${mn[0].label}」${mn[0].note}。`, go: mn[0].id })
      // 同じ会社の役員で、ほかの会社ともつながる人
      for (const c of cs.slice(0, 2)) {
        const mates = (I.officersOf.get(c) || []).filter((x) => x.now && x.p.id !== p.id && x.p.roles.some((r) => r.corp_no !== c))
        if (mates.length) out.push({ text: `${co(c)}の役員では、${mates.slice(0, 3).map((x) => x.p.name).join('・')}がほかの会社の役員も兼ねています。`, go: 'p:' + mates[0].p.id })
        next.push({ q: `${qn(c)}の役員`, why: `${p.name}と同じ会社の役員の一覧` })
        if (ctx.isListed(c)) next.push({ q: `${qn(c)}の決算`, why: `${p.name}の会社の業績` })
      }
      const pe = peers(ctx, I, p)
      if (pe.length) {
        out.push({ text: `同じ会社の経歴を持つ同年代（推定）: ${pe.slice(0, 3).map((x) => `${x.q.name}（${x.corps.map(co).filter(Boolean)[0] || ''}・${x.d}歳差）`).join('・')}。略歴と生まれ年からの推定で、知り合いとは限りません。`, go: 'p:' + pe[0].q.id })
        next.push({ q: pe[0].q.name, why: `${p.name}と同じ会社の経歴を持つ同年代` })
      }
    } else if (t === 'o') {
      const info = I.orgInfo.get(k) || {}
      const ms = orgMembers(I, f), cs = alumniCorps(I, f)
      out.push({ k: 'workedat', text: `${shortOrg(info.name)}（${info.kind || '組織'}）を略歴に持つ役員は${ms.length}人${ms.filter((m) => m.now).length ? `、うち今も兼職${ms.filter((m) => m.now).length}人` : ''}。いる会社は${cs.size}社${cs.size ? `（${top(cs, 5).map(([c, n]) => `${co(c)}${n > 1 ? n + '人' : ''}`).join('・')}）` : ''}。有報の略歴から。`, go: ms[0] ? 'p:' + ms[0].p : null })
      for (const [c] of top(cs, 2)) if (co(c)) next.push({ q: `${qn(c)}の役員`, why: `${shortOrg(info.name)}を経た役員がいる会社` })
    } else if (t === 'g') {
      const g = catOf(ctx, k)
      if (!g) continue
      // 区分の中のつながり（親子・同じ人・ニュースで一緒）
      const m = new Set(g.members)
      const pairs = []
      for (const a of g.members) for (const [b, n] of I.coNews.get(a) || []) if (m.has(b) && a < b) pairs.push([a, b, n])
      pairs.sort((x, y) => y[2] - x[2])
      if (pairs.length) {
        out.push({ text: `${g.name}${g.members.length}社のうち、ニュースでよく一緒に出る組み合わせは${pairs.slice(0, 2).map(([a, b, n]) => `${co(a)}と${co(b)}（${n}件）`).join('、')}。共同企業体（JV）や同じ発注の記事が多いと考えられます。`, go: 'c:' + pairs[0][0] })
        next.push({ q: `${qn(pairs[0][0])}と${qn(pairs[0][1])}の比較`, why: `区分の中でいちばんよく一緒に出る2社` })
      }
      const shared = []
      for (const c of g.members) for (const { p } of (I.officersOf.get(c) || []).filter((x) => x.now)) if (p.roles.some((r) => r.corp_no !== c && m.has(r.corp_no))) shared.push(p)
      if (shared.length) out.push({ text: `区分の中で役員を兼ねる人: ${[...new Set(shared.map((p) => p.name))].slice(0, 3).join('・')}。`, go: 'p:' + shared[0].id })
      const hot = g.members.map((c) => [c, I.newsCount.get(c) || 0]).sort((a, b) => b[1] - a[1])
      if (hot[0]?.[1]) {
        out.push({ text: `ニュースの件数がいちばん多いのは${co(hot[0][0])}（${hot[0][1]}件）、少ないのは${co(hot.at(-1)[0])}（${hot.at(-1)[1]}件）。`, go: 'c:' + hot[0][0] })
        next.push({ q: qn(hot[0][0]), why: `${g.name}でニュースがいちばん多い会社のつながり` })
      }
      const sum = new Map()
      for (const c of g.members) for (const [tt, n] of I.corpTheme.get(c) || []) sum.set(tt, (sum.get(tt) || 0) + n)
      const [t1] = top(new Map([...sum].filter(([x]) => !INDUSTRY.has(x))), 1)
      if (t1) next.push({ q: `${catQ(g)}の${themeName(ctx, t1[0]).split('・')[0]}`, why: `区分の記事で多い話題（${t1[1]}件）` })
      next.push({ q: `${catQ(g)}の営業利益ランキング`, why: `${g.members.length}社の決算を金額で並べる` })
    } else if (t === 't') {
      const tn = themeName(ctx, k)
      const cs = top(I.themeCorp.get(k), 5).filter(([c]) => co(c))
      if (cs.length) {
        out.push({ text: `「${tn}」の記事でよく名前が出る会社は${cs.slice(0, 3).map(([c, n]) => `${co(c)}（${n}件）`).join('・')}。`, go: 'c:' + cs[0][0] })
        next.push({ q: `${qn(cs[0][0])}の${tn.split('・')[0]}`, why: `このテーマでいちばん名前が出る会社` })
      }
      // どの業界区分の会社が多いか
      const byCat = new Map()
      for (const [c, n] of I.themeCorp.get(k) || []) for (const g of I.catsOf.get(c) || []) byCat.set(g.id, (byCat.get(g.id) || 0) + n)
      const [g1] = top(byCat, 1)
      if (g1) {
        const g = catOf(ctx, g1[0])
        out.push({ text: `業界区分で見ると、このテーマの記事に出る会社は${g.name}が多い（延べ${g1[1]}件）。`, go: 'g:' + g.id })
        next.push({ q: `${catQ(g)}の${tn.split('・')[0]}`, why: `このテーマで記事の多い区分` })
      }
      const tt = top(I.themeTheme.get(k), 2)
      if (tt.length) out.push({ text: `一緒に扱われやすいテーマは${tt.map(([x, n]) => `「${themeName(ctx, x)}」（${n}件）`).join('・')}。`, go: 't:' + tt[0][0] })
    }
  }
  // 真ん中ごとの示唆を交互に並べる（1つ目の会社のことばかりにならないように）
  const out = []
  for (let i = 0; per.some((x) => i < x.length); i++) for (const x of per) if (x[i]) out.push(x[i])
  const next = []
  for (let i = 0; perN.some((x) => i < x.length); i++) for (const x of perN) if (x[i]) next.push(x[i])
  // 2つ以上が真ん中のとき: 共通のつながり
  if (G.focus.length >= 2) {
    const nb = G.focus.map((f) => new Set(G.edges.filter((e) => e.a === f || e.b === f).map((e) => e.a === f ? e.b : e.a)))
    const nm = (id) => G.nodes.find((n) => n.id === id)?.label
    const common = [...new Map([...nb[0]].filter((x) => nb.slice(1).every((s) => s.has(x)) && !G.focus.includes(x)).map((x) => [nm(x), x])).values()]
    if (common.length) out.unshift({ text: `${G.focus.map(nm).join('と')}の共通のつながり: ${common.slice(0, 6).map(nm).join('・')}${common.length > 6 ? ` ほか${common.length - 6}` : ''}。`, go: common[0] })
    else out.unshift({ text: `${G.focus.map(nm).join('と')}は、図の範囲では直接の共通点（同じ人・同じ親会社・同じ記事）が見当たりません。` })
  }
  return { insights: out, next }  // 何件見せるかは呼ぶ側（見せている線の種類で絞ってから7件）
}

// ---------- 配置（力学） ----------
// 前の図の位置（同じ点はそこから動かす）
const lastPos = new Map()
function seeded(seed) { let s = seed >>> 0 || 1; return () => (s = (s * 1664525 + 1013904223) >>> 0) / 2 ** 32 }
function hash(str) { let h = 2166136261; for (const ch of str) h = Math.imul(h ^ ch.charCodeAt(0), 16777619); return h >>> 0 }

function layout(G, W, H) {
  const N = G.nodes, rnd = seeded(hash(G.focus.join()))
  const idx = new Map(N.map((n, i) => [n.id, i]))
  const fx = G.focus.length
  const ANG = { category: -Math.PI / 2, company: 0, person: Math.PI * 0.75, theme: -Math.PI * 0.2, segment: Math.PI * 0.4 }
  N.forEach((n, i) => {
    if (n.level === 0) { const k = G.focus.indexOf(n.id); n.x = W / 2 + (fx > 1 ? (k - (fx - 1) / 2) * Math.min(260, W * 0.6 / (fx - 1)) : 0); n.y = H / 2; n.pin = true; return }
    const p = lastPos.get(n.id)
    if (p) { n.x = p.x; n.y = p.y; return }
    const r = n.level === 1 ? 150 : 250, a = (ANG[n.type] ?? 0) + (rnd() - 0.5) * 2.2
    n.x = W / 2 + Math.cos(a) * r; n.y = H / 2 + Math.sin(a) * r * 0.8
  })
  const E = G.edges.map((e) => [idx.get(e.a), idx.get(e.b), e])
  const rad = (n) => nodeR(n) + 6
  for (let it = 0; it < 320; it++) {
    const cool = 1 - it / 320
    for (let i = 0; i < N.length; i++) for (let j = i + 1; j < N.length; j++) {
      const a = N[i], b = N[j]
      let dx = b.x - a.x, dy = b.y - a.y
      let d2 = dx * dx + dy * dy
      if (d2 < 0.01) { dx = rnd() - 0.5; dy = rnd() - 0.5; d2 = 0.5 }
      const d = Math.sqrt(d2)
      // 反発＋ラベルの幅ぶんの重なり防止
      let f = 2600 / d2
      const min = rad(a) + rad(b) + 26
      if (d < min) f += (min - d) * 0.5
      const ux = dx / d * f, uy = dy / d * f
      if (!a.pin) { a.x -= ux; a.y -= uy }
      if (!b.pin) { b.x += ux; b.y += uy }
    }
    for (const [i, j, e] of E) {
      const a = N[i], b = N[j]
      const dx = b.x - a.x, dy = b.y - a.y, d = Math.sqrt(dx * dx + dy * dy) || 1
      const want = e.kind === 'segment' ? 70 : a.level === 0 || b.level === 0 ? 140 : 120
      const f = (d - want) * 0.035
      const ux = dx / d * f, uy = dy / d * f
      if (!a.pin) { a.x += ux; a.y += uy }
      if (!b.pin) { b.x -= ux; b.y -= uy }
    }
    for (const n of N) if (!n.pin) {
      n.x += (W / 2 - n.x) * 0.006 * cool; n.y += (H / 2 - n.y) * 0.012 * cool
    }
    // 後半は文字（ラベル）の箱どうしが重ならないように押し分ける
    if (it > 160) for (let i = 0; i < N.length; i++) for (let j = i + 1; j < N.length; j++) {
      const a = N[i], b = N[j], A = box(a), B = box(b)
      const dx = b.x - a.x, dy = (b.y + B.dy) - (a.y + A.dy)
      const ox = A.w + B.w + 6 - Math.abs(dx), oy = A.h + B.h + 2 - Math.abs(dy)
      if (ox <= 0 || oy <= 0) continue
      const share = a.pin ? [0, 1] : b.pin ? [1, 0] : [0.5, 0.5]
      if (ox / (A.w + B.w) < oy / (A.h + B.h)) { const m = ox * (dx < 0 ? -1 : 1); a.x -= m * share[0]; b.x += m * share[1] }
      else { const m = oy * (dy < 0 ? -1 : 1); a.y -= m * share[0]; b.y += m * share[1] }
    }
  }
}
// 点と文字を合わせた箱（半分の幅・高さと、中心のずれ）
function box(n) {
  const r = nodeR(n), len = Math.min(14, [...n.label].length)
  const tw = len * (n.level === 0 ? 14 : 11.5) / 2
  return { w: Math.max(r, tw), h: (r * 2 + 16) / 2, dy: 8 }
}
function nodeR(n) {
  if (n.level === 0) return 20
  const base = { company: 9, category: 11, person: 7, theme: 10, segment: 5 }[n.type] || 8
  return base + Math.min(6, (n.deg || 1) - 1)
}

// ---------- 描画 ----------
// el: 図を入れる要素。G: buildGraph の結果。on: { select(node), open(node) }
export function drawGraph(el, G, on = {}) {
  ensureTip()
  const W = Math.max(320, el.clientWidth || 760), H = W < 600 ? 420 : 520
  layout(G, W, H)
  // 図の範囲（はみ出しを含めて全体が入るように）
  const xs = G.nodes.map((n) => n.x), ys = G.nodes.map((n) => n.y)
  const pad = 46
  let x0 = Math.min(...xs) - pad - 40, x1 = Math.max(...xs) + pad + 40, y0 = Math.min(...ys) - pad, y1 = Math.max(...ys) + pad
  if (x1 - x0 < W) { const c = (x0 + x1) / 2; x0 = c - W / 2; x1 = c + W / 2 }
  if (y1 - y0 < H) { const c = (y0 + y1) / 2; y0 = c - H / 2; y1 = c + H / 2 }
  const byId = new Map(G.nodes.map((n) => [n.id, n]))
  const hidden = el._hidden || new Set()
  const vis = (n) => n.level === 0 || !hidden.has(n.type)
  const edgeSvg = G.edges.map((e, i) => {
    const a = byId.get(e.a), b = byId.get(e.b), s = EDGES[e.kind] || EDGES.news
    if (!vis(a) || !vis(b)) return ''
    const tipText = `<b>${esc(a.label)} — ${esc(b.label)}</b><br>${esc(s.name)}${e.note ? '：' + esc(e.note) : ''}`
    return `<line data-e="${i}" x1="${a.x.toFixed(1)}" y1="${a.y.toFixed(1)}" x2="${b.x.toFixed(1)}" y2="${b.y.toFixed(1)}" stroke="${s.color}" stroke-width="${(e.w || 1).toFixed(1)}" ${s.dash ? `stroke-dasharray="${s.dash}"` : ''} data-tip="${esc(tipText)}"/>`
  }).join('')
  const nodeSvg = G.nodes.filter(vis).map((n) => {
    const r = nodeR(n), c = TYPES[n.type].color
    const lab = n.label.length > 14 ? n.label.slice(0, 13) + '…' : n.label
    const tipText = `<b>${esc(n.label)}</b><br>${esc(TYPES[n.type].name)}・つながり${n.deg || 0}本<br><span>押すと、ここを中心にたどります</span>`
    return `<g class="gn gn-${n.type}${n.level === 0 ? ' focus' : ''}" data-id="${esc(n.id)}" transform="translate(${n.x.toFixed(1)},${n.y.toFixed(1)})" tabindex="0" role="button" aria-label="${esc(n.label)}（${TYPES[n.type].name}）" data-tip="${esc(tipText)}">
      ${n.level === 0 ? `<circle r="${r + 7}" class="halo" fill="${c}"/>` : ''}<circle r="${r}" fill="${n.level === 0 ? c : '#fff'}" stroke="${c}" stroke-width="${n.level === 0 ? 0 : 2.2}"/>
      ${n.type === 'person' && n.level !== 0 ? `<circle r="${Math.max(2, r - 4.5)}" fill="${c}"/>` : ''}
      <text y="${r + 14}" text-anchor="middle">${esc(lab)}</text></g>`
  }).join('')
  el.innerHTML = `<svg viewBox="${x0.toFixed(0)} ${y0.toFixed(0)} ${(x1 - x0).toFixed(0)} ${(y1 - y0).toFixed(0)}" role="img" aria-label="関係図"><g class="ge">${edgeSvg}</g><g class="gns">${nodeSvg}</g></svg>`
  for (const n of G.nodes) lastPos.set(n.id, { x: n.x, y: n.y })
  const svg = el.querySelector('svg')
  // 点に乗ると、その点の線だけ濃くする
  const lit = (id) => {
    svg.classList.toggle('dim', !!id)
    svg.querySelectorAll('.lit').forEach((x) => x.classList.remove('lit'))
    if (!id) return
    G.edges.forEach((e, i) => { if (e.a === id || e.b === id) { svg.querySelector(`line[data-e="${i}"]`)?.classList.add('lit'); for (const x of [e.a, e.b]) svg.querySelector(`g[data-id="${CSS.escape(x)}"]`)?.classList.add('lit') } })
  }
  // 押す（ドラッグとの区別: 4px 以上動いたらドラッグ）
  let drag = null
  const toSvg = (ev) => { const pt = svg.createSVGPoint(); pt.x = ev.clientX; pt.y = ev.clientY; return pt.matrixTransform(svg.getScreenCTM().inverse()) }
  svg.querySelectorAll('g.gn').forEach((g) => {
    const n = byId.get(g.dataset.id)
    g.addEventListener('pointerenter', () => lit(n.id))
    g.addEventListener('pointerleave', () => { if (!drag) lit(null) })
    g.addEventListener('focus', () => lit(n.id))
    g.addEventListener('blur', () => lit(null))
    g.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); on.select?.(n) } })
    g.addEventListener('pointerdown', (ev) => { drag = { n, g, sx: ev.clientX, sy: ev.clientY, moved: false }; g.setPointerCapture(ev.pointerId) })
    g.addEventListener('pointermove', (ev) => {
      if (!drag || drag.n !== n) return
      if (Math.abs(ev.clientX - drag.sx) + Math.abs(ev.clientY - drag.sy) > 4) drag.moved = true
      if (!drag.moved) return
      const p = toSvg(ev); n.x = p.x; n.y = p.y
      g.setAttribute('transform', `translate(${n.x.toFixed(1)},${n.y.toFixed(1)})`)
      lastPos.set(n.id, { x: n.x, y: n.y })
      G.edges.forEach((e, i) => {
        const l = svg.querySelector(`line[data-e="${i}"]`)
        if (!l) return
        if (e.a === n.id) { l.setAttribute('x1', n.x); l.setAttribute('y1', n.y) }
        if (e.b === n.id) { l.setAttribute('x2', n.x); l.setAttribute('y2', n.y) }
      })
    })
    g.addEventListener('pointerup', () => { const d = drag; drag = null; if (d && !d.moved) on.select?.(n) })
  })
}

export const legendHtml = (G, hidden = new Set()) => {
  const count = new Map()
  for (const n of G.nodes) if (n.level !== 0) count.set(n.type, (count.get(n.type) || 0) + 1)
  return Object.entries(TYPES).filter(([t]) => count.has(t)).map(([t, x]) =>
    `<button type="button" class="gchip${hidden.has(t) ? ' off' : ''}" data-type="${t}" aria-pressed="${!hidden.has(t)}"><i style="--c:${x.color}"></i>${x.name}<small>${count.get(t)}</small></button>`).join('')
}
export const edgeLegendHtml = (G) => {
  const kinds = [...new Set(G.edges.map((e) => e.kind))]
  return kinds.map((k) => `<span class="gl"><svg width="22" height="8" aria-hidden="true"><line x1="1" y1="4" x2="21" y2="4" stroke="${EDGES[k].color}" stroke-width="2" ${EDGES[k].dash ? `stroke-dasharray="${EDGES[k].dash}"` : ''}/></svg>${EDGES[k].name}</span>`).join('')
}
// 点の一覧（線の種類ごと）。パネルに出す
export function connectionsOf(G, id) {
  const groups = new Map()
  for (const e of G.edges) {
    if (e.a !== id && e.b !== id) continue
    const o = e.a === id ? e.b : e.a
    const n = G.nodes.find((x) => x.id === o)
    if (!groups.has(e.kind)) groups.set(e.kind, [])
    groups.get(e.kind).push({ n, note: e.note })
  }
  return [...groups].map(([k, xs]) => ({ kind: k, name: EDGES[k].name, items: xs }))
}
