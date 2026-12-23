// 建設業DB 検索画面。データは public/data/ の Parquet をブラウザで読み、すべて手元で検索する（サーバー不要）。
import { parquetReadObjects, compressors } from './vendor/hyparquet.min.js'
import { readData, readJson, dataUrl, shardOf, hasPack, loadCompanies, loadCompaniesExtra } from './store.js'
import { loadOntology, parse, describe, otherThemes, periodLabel as ontoPeriodLabel, metricName, addPeople } from './ontology.js'
import { barChart, columnChart, lineChart, legend, tileMap, pointMap, SERIES } from './charts.js'
import { renderBrief } from './brief.js'
import { loadThemes, deepPanel, todayPanel } from './theme.js'
import * as WL from './watch.js'
import { ORDER_METRICS, ORDERS_FILE, asMetrics, commonScope, scopeAt, renderOrders } from './orders.js'
import { HEALTH_Q, showHealth, healthBadge } from './health.js'
import { setupViews } from './views/index.js'
import { graphIndex, buildGraph, drawGraph, insights as graphInsights, legendHtml, edgeLegendHtml, connectionsOf, TYPES as GTYPES, EDGES as GEDGES, LENSES, defaultKinds } from './graph.js'

const V = new URL(import.meta.url).searchParams.get('v') || 'dev'  // 画面の版（公開のたびに変わる。古いファイルを使わない）
const PAGE = 30

// 会社を開いたときに出す関連データ。corp_no 列を持つ Parquet を public/data/ に置き、ここに1行足せば画面に出る。
// ファイルがまだ無いものは黙って飛ばす（別の作業でデータが増えても画面を壊さない）。
// id は質問の目的（ontology/lexicon.yaml の intents）から最初に開くタブを選ぶのに使う。tab はタブの短い名前
const DETAIL_SOURCES = [
  { id: 'financials', tab: '決算', file: 'financials_construction.parquet', title: '決算（通期。有報・決算短信）', render: renderFinancials },
  // 四半期・中間期（半期報告書と決算短信。2024年4月からの第1・第3四半期は短信だけ）と業績予想: scripts/tanshin.py
  { id: 'quarterly', tab: '四半期', file: 'financials_interim_construction.parquet', title: '四半期・中間期の決算（期首からの累計。半期報告書・決算短信）', render: renderQuarterly },
  { id: 'forecast', tab: '業績予想', file: 'forecast_construction.parquet', title: '通期の業績予想と修正の履歴（決算短信・業績予想の修正のお知らせ）', render: renderForecast },
  // 受注高・繰越高（手持ち工事）: scripts/orders.py
  { id: 'orders', tab: '受注', file: ORDERS_FILE, title: '受注高と繰越高（手持ち工事）', render: (l) => renderOrders(l, (v) => fmtValue('orders', v)) },
  // 有報（EDINET）から: scripts/yuho.py
  { id: 'segments', tab: 'セグメント', file: 'segment_construction.parquet', title: 'セグメントの変遷（有報）', render: renderSegments },
  { id: 'officers', tab: '役員', file: 'officer_construction.parquet', title: '役員（最新の有報）', render: renderOfficers },
  { id: 'officer_changes', tab: '役員の変遷', file: 'officer_change_construction.parquet', title: '役員の変遷（有報を前の期と比べた新任・退任・役職変更）', render: renderOfficerChanges },
  // 取締役でない執行役員（有報の注記）と、部長・支店長まで載る人事異動のお知らせ: scripts/yuho.py・scripts/people.py
  { id: 'execs', tab: '執行役員', file: 'exec_construction.parquet', title: '執行役員（取締役を兼ねない人。有報の「役員の状況」の注記から）', render: renderExecs },
  { id: 'jinji', tab: '人事異動', file: 'jinji_construction.parquet', title: '人事異動（各社の人事異動・役員人事のお知らせから。部長・支店長まで）', render: renderJinji },
  { id: 'affiliates', tab: '関係会社', file: 'affiliate_construction.parquet', title: '関係会社（現在の一覧と、期ごとに加わった・外れた会社）', render: renderAffiliates },
  { id: 'history', tab: '沿革', file: 'history_construction.parquet', title: '沿革（最新の有報）', render: renderHistory },
  { id: 'license', tab: '建設業許可', file: 'license_construction.parquet', title: '建設業許可', render: renderLicense },
  // 経審（経営事項審査）の点数: 国の地方整備局・自治体の有資格業者名簿から。scripts/keishin.py
  { id: 'keishin', tab: '経審', file: 'keishin_list_construction.parquet', title: '経審（経営事項審査）の点数と格付（公共工事の有資格業者名簿）', render: renderKeishin },
  { id: 'press', tab: 'プレスリリース', file: 'event_construction.parquet', title: 'プレスリリース（各社サイト・PR TIMES）', render: renderDated },
  { id: 'news', tab: 'ニュース', file: 'news_construction.parquet', title: 'ニュース（業界紙・官公庁ほか。見出しとリンク）', render: renderDated },
  // 国交省ネガティブ情報（監督処分・指名停止）: scripts/nega.py。有報の大株主・政策保有株式: scripts/holders.py
  // 公共工事の落札（国の地方整備局・自治体の入札結果）: scripts/bids.py・scripts/bids_local.py。'@tenders' は2つの表をまとめて読む印
  { id: 'tenders', tab: '公共工事', file: '@tenders', title: '公共工事の落札（国の地方整備局・自治体の入札結果）', render: renderTenders },
  // 建設物件（条例の標識設置届・業界紙/リリースの見出し）: scripts/projects.py
  { id: 'projects', tab: '物件', file: 'project_party_construction.parquet', title: '建設物件（施工・設計・施主。条例の標識設置届と、業界紙・各社リリースの見出しから）', render: renderProjects },
  { id: 'sanctions', tab: '処分', file: 'sanction_construction.parquet', title: '監督処分・指名停止（国土交通省 ネガティブ情報等検索サイト）', render: renderSanctions },
  { id: 'holders', tab: '大株主', file: 'shareholder_construction.parquet', title: '大株主（最新の有報「大株主の状況」）', render: renderHolders },
  { id: 'crossholdings', tab: '政策保有株', file: 'crossholding_construction.parquet', title: '政策保有株式（最新の有報「特定投資株式」。取引先などの株）', render: renderCrossholdings },
  // Gビズインフォ（経済産業省）: 国の補助金・表彰・届出認定・国との契約・特許・職場の情報。scripts/gbiz.py
  { id: 'awards', tab: '表彰', file: 'gbiz_commendation_construction.parquet', title: '国の表彰・認定マーク（優良工事の顕彰・くるみん・えるぼし など）', render: (l) => renderGov(l, 'commendation') },
  { id: 'subsidy', tab: '補助金', file: 'gbiz_subsidy_construction.parquet', title: '国の補助金・助成金', render: (l) => renderGov(l, 'subsidy') },
  { id: 'procurement', tab: '国との契約', file: 'gbiz_procurement_construction.parquet', title: '国の機関との契約（調達ポータル・各省の公表）', render: (l) => renderGov(l, 'procurement') },
  { id: 'certifications', tab: '届出・認定', file: 'gbiz_certification_construction.parquet', title: '国への届出・国の認定（DX認定・事業継続力強化計画・競争参加資格 など）', render: (l) => renderGov(l, 'certification') },
  { id: 'patents', tab: '特許', file: 'gbiz_patent_construction.parquet', title: '特許・意匠・商標（特許庁）', render: renderPatents },
  { id: 'workplace', tab: '職場', file: 'gbiz_profile_construction.parquet', title: '職場の情報（従業員・社会保険の加入者・勤続年数・女性管理職・育休）', render: renderWorkplace },
]

const KIND = { '101': '国の機関', '201': '地方公共団体', '301': '株式会社', '302': '有限会社', '303': '合名会社',
  '304': '合資会社', '305': '合同会社', '399': 'その他の設立登記法人', '401': '外国会社等', '499': 'その他' }
const METRICS = [
  ['revenue', '売上高'], ['gross_profit', '粗利（売上総利益）'], ['gross_margin', '粗利率（粗利÷売上高）'], ['operating_income', '営業利益'], ['operating_margin', '営業利益率（営業利益÷売上高）'], ['ordinary_income', '経常利益'], ['net_income', '純利益'],
  ['total_assets', '総資産'], ['equity', '純資産'], ['equity_ratio', '自己資本比率'], ['roe', 'ROE'],
  ['sga', '販管費'], ['ocf', '営業CF'], ['capex', '設備投資'], ['eps', 'EPS'], ['dps', '配当'], ['employees', '従業員数'],
  ['avg_salary', '平均年収（単体）'], ['avg_age', '平均年齢'],
]
const LABELS = { permit_no: '許可番号', authority: '許可行政庁', trade: '業種', grade: '区分', expires_on: '有効期限',
  occurred_on: '日付', title: '見出し', url: 'URL', publisher: '発信元', event_type: '種類', holder_name: '名義',
  period: '決算期', change: '変化', name: '名称・氏名', title_before: '前の役職', title_after: '新しい役職',
  category: '区分', ratio: '議決権(%)', ym: '年月', event: '出来事' }
const HIDDEN = new Set(['corp_no', 'source', 'fetched_at', 'valid_from', 'valid_to', 'match_method', 'event_id'])

const $ = (id) => document.getElementById(id)
const app = $('app'), qInput = $('q'), statusEl = $('status'), resultsEl = $('results'), moreBtn = $('more')

let rows = []        // 会社の行
let hay = []         // 検索用に正規化した文字列（rows と同じ順）
let hits = [], shown = 0
const detailCache = new Map()  // file -> Map(corp_no -> rows[]) | null
let groups = []      // data/groups.json の業界グループ
let byCorp = new Map()  // corp_no -> 行番号
let nameKeys = null  // 社名から法人格を除いて正規化したもの（初回だけ作る）
let aliasIndex = []  // [正規化した別名, corp_no]（長い順）
let onto = null      // オントロジー（data/ontology.json。ontology/*.yaml から作る。質問の解釈に使う）
// 関係（data/relations.json。scripts/ontology.py relations が有報から作る）: 役員を「人」に、関係会社を法人番号の親子に結んだもの
let rel = { links: [], people: [], parents: new Map(), children: new Map(), byPerson: new Map(), byOfficer: new Map() }

// ---------- 文字の正規化 ----------
const toKata = (s) => s.replace(/[ぁ-ゖ]/g, (c) => String.fromCharCode(c.charCodeAt(0) + 0x60))
const HYPHENS = /[‐‑‒–—―ー－-]/g
const norm = (s) => toKata((s || '').normalize('NFKC').toLowerCase())
  .replace(/[\s　]+/g, ' ')
  .replace(HYPHENS, 'ー')
const CORP_ABBR = [[/\(株\)|㈱/g, '株式会社'], [/\(有\)|㈲/g, '有限会社'], [/\(同\)/g, '合同会社'], [/\(資\)/g, '合資会社'], [/\(名\)/g, '合名会社']]
const CORP_WORDS = /株式会社|有限会社|合同会社|合資会社|合名会社|一般社団法人|一般財団法人/g
function normQuery(s) {
  let t = (s || '').normalize('NFKC')
  for (const [re, w] of CORP_ABBR) t = t.replace(re, w)
  return norm(t)
}

// ---------- 読み込み ----------
async function readParquet(file) {
  return parquetReadObjects({ file: await readData(file), compressors })
}

let ready = null  // 会社データの読み込みが終わると解決する
let startRows = null  // 会社データ（61万社）を読み始める
let booting = true, booted = null  // 質問の辞書（オントロジー）を読み終えると booted() が呼ばれる
const boot = new Promise((r) => { booted = () => { booting = false; r() } })
const rowsWanted = new Promise((r) => { startRows = r })
async function load() {
  const t0 = performance.now()
  readJson('stats.json').then(showStats).catch(() => {})
  const params = new URLSearchParams(location.search)
  const home = !params.has('q') && !params.has('watch') && !location.hash.startsWith('#report=')
  const counted = showCounts()
  const asked = params.has('watch') || location.hash.startsWith('#report=') ? null : params.get('q')
  let answered = false
  if (isToday(asked)) {
    await null  // このファイルの残り（下のほうの変数）を読み終えてから
    qInput.value = asked; showToday(asked); answered = true
  }
  // 1) 小さい辞書を先に読む（業界比較はこれだけで答えられる）
  //    オントロジー（業界区分・会社の別名と旧社名・テーマ・指標・期間・地域・業種）。読めなければ従来の groups.json だけで動く
  const relP = readJson('relations.json'), staffFiles = loadStaffFiles()  // 順番に待たず、先に取り寄せておく
  onto = await loadOntology(dataUrl('ontology.json')).catch((e) => { console.warn(e); return null })
  if (onto) {
    groups = onto.data.categories.map((c) => ({ ...c, members: c.members.map((corp) => onto.companyByCorp.get(corp)) }))
    NEWS_THEMES = onto.data.themes.map((t) => ({ id: t.id, name: t.name, words: t.query_words.map(norm).sort((a, b) => b.length - a.length) }))
  } else {
    try { groups = (await readJson('groups.json'))?.groups || [] } catch { groups = [] }
  }
  // 1b) 会社・比べる・地図・動きの画面で答えられる質問なら、ほかのデータを待たずに先に出す
  if (onto) {
    views = setupViews({ onto,
      ask: (text, detail = false) => { qInput.value = text; search(text, true, false, detail); scrollTo({ top: 0 }) },
      skip: (P, raw) => HEALTH_Q.test(raw) || !!isToday(raw) || ORG_Q.test(raw) || /深掘り$/.test(raw.trim()) || !!workforceRoute(P) })
    if (asked && !answered) { qInput.value = asked; app.classList.remove('home'); answered = await views.open(asked, params.has('detail')) }
  }
  booted()
  //    関係（人・親子会社）。人の名前を辞書に足すので、URL の質問を読む前に待つ
  if (onto) await relP.then((j) => {
    if (!j) return
    rel.links = j.links; rel.people = j.people
    for (const l of j.links) {
      if (l.child) { if (!rel.parents.has(l.child)) rel.parents.set(l.child, []); rel.parents.get(l.child).push(l) }
      if (l.parent) { if (!rel.children.has(l.parent)) rel.children.set(l.parent, []); rel.children.get(l.parent).push(l) }
    }
    for (const p of j.people) { rel.byPerson.set(p.id, p); for (const r of p.roles) rel.byOfficer.set(r.corp_no + '|' + p.name, p) }
    addPeople(onto, j.people)
  }).catch((e) => console.warn(e))
  //    執行役員・部長・支店長（有報の注記と人事異動）も「人」として辞書に足す（氏名で聞かれたとき用）
  if (onto) await loadStaff().then((S) => addPeople(onto, S.people)).catch((e) => console.warn(e))
  const al = new Map()
  for (const g of groups) for (const m of g.members) for (const a of [m.short, ...(m.aliases || []), ...(m.former_names || []), ...(m.aliases_en || [])]) al.set(norm(a), m.corp_no)
  aliasIndex = [...al].sort((a, b) => b[0].length - a[0].length)
  // 2) 61万社の会社データは裏で読む。トップでは収録件数を出し終えてから
  setLoading(true)
  //    画面で答えたときは、動きが重くならないよう少し待つ（表と一覧に切り替えたらすぐ読む）
  if (answered) setTimeout(startRows, 5000)
  else if (home) counted.then(() => setTimeout(startRows, app.classList.contains('home') ? 0 : 5000))  // もう質問されていたら、その画面を先に
  else { detailIndex('financials_construction.parquet'); startRows() }
  ready = rowsWanted.then(loadRows).then(() => {
    setLoading(false)
    console.info(`loaded ${rows.length} rows in ${Math.round(performance.now() - t0)}ms`)
  })
  const q = new URLSearchParams(location.search).get('q')
  const rep = location.hash.match(/^#report=(.+)$/)
  if (new URLSearchParams(location.search).has('watch')) showWatch(false)
  else if (rep) { await fetch(`reports/index.json?v=${V}`).then((r) => r.ok ? r.json() : null).then((j) => { REPORTS = j?.reports || REPORTS }).catch(() => {}); showReport(decodeURIComponent(rep[1])) }
  else if (q && !answered && !document.body.dataset.v && $('today').hidden) { qInput.value = q; search(q, false) }
  await ready
}

// 会社の一覧。軽くしたもの（scripts/pack_site.py）を2回に分けて読む: まず社名・市区町村・許可業種、続けて番地・ふりがな。
// 無いとき・古いブラウザでは元の Parquet を読む
let extraReady = null   // 番地・ふりがなまで検索できるようになると解決する
let extraDone = false
async function loadRows() {
  if (hasPack()) {
    try {
      const c = await loadCompanies()
      const h = await normAll(c.rows, (r) => `${r.name} ${r.corp_no} ${r.sec_code || ''} ${r.pref_name || ''}${r.city_name || ''}`)
      byCorp = c.byCorp; hay = h; rows = c.rows
      extraReady = loadCompaniesExtra().then(async () => {
        const more = await normAll(rows, (r) => `${r.street || ''} ${r.furigana || ''}`)
        // core の最後が市区町村、extra の最初が番地なので、つなぐと住所が続く
        hay = hay.map((x, i) => x + more[i])
        extraDone = true
        console.info('番地・ふりがなまで読み込みました')
        document.querySelectorAll('[data-late]').forEach((el) => { const r = rows[byCorp.get(el.dataset.corp)]; if (r) el.textContent = LATE[el.dataset.late](r) })
      }).catch((e) => { extraDone = true; console.warn(e) })
      return
    } catch (e) { console.warn('pack を読めないので Parquet を読む', e) }
  }
  const list = await readParquet('companies_construction.parquet')
  hay = await normAll(list, (r) => `${r.name} ${r.corp_no} ${r.sec_code || ''} ${r.pref_name || ''}${r.city_name || ''}${r.street || ''} ${r.furigana || ''}`)
  list.forEach((r, i) => byCorp.set(r.corp_no, i))
  rows = list
  extraDone = true
}
// たくさんの文字列をまとめて norm() する。1件ずつだと数秒固まるので、改行でつないで一度にかけ、合間に画面へ返す
async function normAll(list, text) {
  const out = []
  for (let i = 0; i < list.length; i += 20000) {
    const part = list.slice(i, i + 20000).map(text)
    const xs = normLines(part)
    for (const x of xs) out.push(x)
    await new Promise((r) => setTimeout(r))
  }
  return out
}
function normLines(part) {
  const xs = toKata(part.join('\n').normalize('NFKC').toLowerCase()).replace(/[^\S\n]+/g, ' ').replace(HYPHENS, 'ー').split('\n')
  return xs.length === part.length ? xs : part.map(norm)
}
// あとから届く列の表示
const LATE = {
  addr: (r) => `${r.pref_name || ''}${r.city_name || ''}${r.street || ''}`,
  furigana: (r) => r.furigana ? ' ・ ' + r.furigana : '',
  assigned: (r) => fmtDate(r.assignment_date),
}
const late = (k, r) => extraDone ? esc(LATE[k](r)) : `<span data-late="${k}" data-corp="${esc(r.corp_no)}">${esc(LATE[k](r))}</span>`

function setLoading(on) {
  document.body.classList.toggle('loading', on)
}

function showStats(s) {
  if (!s) return
  const d = (s.built_at || '').slice(0, 10)
  $('stats').textContent = `全法人 ${s.companies_total?.toLocaleString()}社のうち建設関連を表示・上場決算 ${s.financial_rows?.toLocaleString()}行・データ更新 ${d}`
}

// トップの検索窓の下に出す収録件数（data/counts.json。scripts/brief.py が公開時に作る。無ければ出さない）
async function showCounts() {
  const c = await readJson('counts.json')
  if (!c) return
  const man = (n) => n < 10000 ? n.toLocaleString() : `${(n / 10000).toFixed(n < 1e5 ? 1 : 0).replace(/\.0$/, '')}万`
  $('counts').innerHTML = c.items.map((x) => `<span>${esc(x.label)} <b>${man(x.n)}</b>${esc(x.unit)}</span>`).join('')
}

// ---------- 今日の建設業・つながりから探る（トップの外。質問で開く） ----------
const TODAY_Q = /^(今日|本日|きょう)の?(建設業界?|業界|ニュース|動き|まとめ)$/
const EXPLORE_Q = /^つながり(から探る|を探る|を見る)?$/
const isToday = (raw) => { const t = String(raw || '').normalize('NFKC').replace(/\s+/g, ''); return EXPLORE_Q.test(t) ? 'explore' : TODAY_Q.test(t) ? 'today' : null }
let todayReady = null   // 中身は最初に開いたときに1回だけ作る
function showToday(raw) {
  clearClassic('today')
  const el = $('today')
  el.className = isToday(raw)
  el.hidden = false
  if (todayReady) { if (homeGraph) showHomeGraph(...homeGraph); return }
  const ask = (text) => { qInput.value = text; search(text); scrollTo({ top: 0 }) }
  statusEl.textContent = '読み込んでいます…'
  // brief.json は scripts/brief.py が公開時に作る。changes.json（前回見てから増えたもの）は毎朝の変化 daily-digest.yml が作り、無ければ NEW 印が出ないだけ
  todayReady = Promise.all([readJson('brief.json'), readJson('changes.json')]).then(([b, changes]) => {
    if (!el.hidden) statusEl.textContent = b ? '' : '今日のまとめを読み込めませんでした。'
    if (!b) { todayReady = null; return }
    renderBrief($('brief'), b, ask, { strip: $('datastrip'), explore: $('explore'), graph: showHomeGraph, changes })
    // 収集の見張りの札（「収集は正常」「2件の収集が止まっています」）。押すと収集元ごとの状況
    return healthBadge($('datastrip'), ask)
      // テーマ別の深掘り（scripts/theme_deep.py。曜日ごとのテーマ）。無ければ出さない
      .then(() => loadThemes(dataUrl('themes.json')))
      .then((doc) => { const p = todayPanel(doc, ask); if (p) $('brief').prepend(p) })
  }).catch((e) => console.warn(e))
}

// ---------- 組織（略歴の出身・兼職先）から人をたどる ----------
const ORG_Q = /出身|ＯＢ|OB|ＯＧ|OG|経験者|出向元|兼職|天下り/
let orgTried = null
async function orgAnswer(raw, q) {
  await ready
  const I = await graphIndex(gctx)
  const t = raw.normalize('NFKC').replace(/[\s　]+/g, '').replace(/(の|から)?(出身|OB|OG|経験者|出向元|兼職|天下り).*$/, '').replace(/株式会社|\(株\)/g, '')
  if (t.length < 2 || normQuery(qInput.value).trim() !== q) return false
  const nameOf = (id) => id[0] === 'o' ? I.orgInfo.get(id.slice(2))?.name : gctx.corpName(id.slice(2))
  let best = null
  for (const [id, ms] of I.orgPeople) {
    const n = String(nameOf(id) || '').normalize('NFKC').replace(/株式会社|有限会社|一般社団法人|公益社団法人|一般財団法人|公益財団法人|独立行政法人|\s/g, '')
    if (!n) continue
    const score = n === t ? 3 : n.includes(t) ? 2 : t.includes(n) && n.length >= 3 ? 1 : 0
    if (score && (!best || score > best.score || (score === best.score && ms.length > best.ms.length))) best = { id, ms, score, name: nameOf(id) }
  }
  if (!best || normQuery(qInput.value).trim() !== q) return false
  const people = [...new Map(best.ms.map((m) => [m.p, m])).values()].map(({ p, x }) => ({ p: I.persons.get(p), x })).filter((y) => y.p)
    .sort((a, b) => b.x.now - a.x.now || String(b.x.e.valid_from).localeCompare(String(a.x.e.valid_from)))
  const corps = new Set(people.flatMap((y) => y.p.roles.map((r) => r.corp_no)))
  const el = document.createElement('article')
  el.className = 'answer'
  const ymx = (d) => d ? String(d instanceof Date ? d.toISOString() : d).slice(0, 7).replace('-', '年') + '月' : ''
  el.innerHTML = `<h2>${esc(best.name)}を経た役員 <span class="meta">${people.length}人・${corps.size}社</span></h2>
    <p class="meta">有報の「役員の状況」の略歴に${esc(best.name)}が出てくる、建設関連の上場会社などの取締役・監査役です（${esc(t)}で探しました）。「今も兼職」は略歴に「現在に至る」とあるもの。</p>
    <div class="table-wrap"><table class="text"><thead><tr><th>氏名</th><th>今の会社・役職</th><th>${esc(shortOrgName(best.name))}での経歴</th></tr></thead><tbody>
    ${people.map(({ p, x }) => `<tr><td><button type="button" class="link" data-q="${esc(p.name)}">${esc(p.name)}</button>${p.birth_ym ? `<br><span class="meta">${esc(p.birth_ym.slice(0, 4))}年生</span>` : ''}</td>
      <td>${p.roles.map((r) => `${esc(gctx.corpName(r.corp_no) || '')} <span class="meta">${esc(r.title || '')}</span>`).join('<br>')}</td>
      <td>${esc(ymx(x.e.valid_from))}${x.e.valid_to && ymx(x.e.valid_to) !== ymx(x.e.valid_from) ? '〜' + esc(ymx(x.e.valid_to)) : ''} ${esc(x.roles || '')}${x.now ? ' <b>今も兼職</b>' : ''}</td></tr>`).join('')}
    </tbody></table></div>
    <p class="meta">出典: 各社の有価証券報告書（EDINET）「役員の状況」の略歴。組織名は略歴の書き方から読み取ったもので、「(現 ○○)」や合併前の名前（例: 富士銀行→みずほ銀行）は今の名前にまとめています。</p>`
  el.querySelectorAll('[data-q]').forEach((b) => b.addEventListener('click', () => { qInput.value = b.dataset.q; search(b.dataset.q); scrollTo({ top: 0 }) }))
  resultsEl.innerHTML = ''
  resultsEl.append(el)
  statusEl.textContent = `${best.name}を略歴に持つ役員 ${people.length}人`
  graphLens = new Set(LENSES.people.kinds)
  graphExtra = new Set()
  showGraph([best.id], true)
  return true
}
let deepTried = null
async function deepAnswer(raw) {
  const name = normQuery(raw.trim().replace(/の?深掘り$/, '')).replace(/ /g, '')
  const doc = await loadThemes(dataUrl('themes.json'))
  if (!doc?.themes || !name) return false
  const words = (id) => [doc.themes[id].name, doc.themes[id].query, ...(onto?.data.themes.find((t) => t.id === id)?.query_words || [])]
  const id = Object.keys(doc.themes).find((k) => words(k).some((w) => normQuery(w).replace(/ /g, '') === name))
  if (!id) return false
  resultsEl.innerHTML = ''
  resultsEl.append(deepPanel(doc.themes[id], (text) => { qInput.value = text; search(text); scrollTo({ top: 0 }) }))
  statusEl.textContent = `テーマの深掘り: ${doc.themes[id].name}`
  return true
}
const shortOrgName = (n) => String(n || '').replace(/株式会社|有限会社|一般社団法人|公益社団法人|一般財団法人|公益財団法人/g, '').trim()

// ---------- 検索 ----------
// 質問に合う画面（public/views/ の会社・比べる・地図・動き）があればそれで答え、無ければ今までの表と一覧（classic）で答える。
// detail（URL の &detail）は、合う画面があっても表と一覧で見る。plain は社名として探す
let views = null
function search(raw, push = true, plain = false, detail = false) {
  const q = normQuery(raw).trim()
  if (push) { history.pushState(null, '', q ? `?q=${encodeURIComponent(raw.trim())}${detail ? '&detail' : ''}` : './'); graphRestore = null }
  else detail = new URLSearchParams(location.search).has('detail')
  if (booting && q && !isToday(raw)) {
    // 開いてすぐ（トップは窓だけなので、辞書より先に聞かれることがある）は、辞書を待ってから答える
    views?.close()
    clearClassic(q)
    statusEl.textContent = '読み込んでいます…'
    boot.then(() => { if (normQuery(new URLSearchParams(location.search).get('q')).trim() === q) search(raw, false, plain) })
    return
  }
  if (!views || !q || plain) { views?.close(); classic(raw, plain); return }
  clearClassic(q)
  views.open(raw, detail).then((ok) => { if (!ok) classic(raw, plain) })
}
// 前の質問の表・一覧・関係図・ニュースを消し、読み込み中のものも出さない
function clearClassic(q) {
  app.classList.toggle('home', !q)
  $('today').hidden = true
  statusEl.textContent = ''
  resultsEl.innerHTML = ''
  tailEl.innerHTML = ''
  moreBtn.hidden = true
  newsToken++; graphToken++
  graphTrail = []   // 残すと、戻る・進むを「関係図の中の移動」と取り違える
  newsEl.hidden = graphEl.hidden = true
}
function classic(raw, plain = false) {
  if (!plain && isToday(raw)) { showToday(raw); return }
  $('today').hidden = true
  startRows()
  const q = normQuery(raw).trim()
  lastPlain = plain
  app.classList.toggle('home', !q)
  resultsEl.innerHTML = ''
  tailEl.innerHTML = ''
  moreBtn.hidden = true
  newsIsMain = false
  // 「収集の状況」「データの鮮度」: 収集元ごとの最新の取得日・件数の推移・異常（scripts/health.py）
  if (q && HEALTH_Q.test(raw)) { statusEl.textContent = ''; showHealth(resultsEl); return }
  const newsP = showNews(raw)
  const graphShown = showGraphFor(raw, q)
  if (!q) { statusEl.textContent = ''; return }
  // 「ハウスメーカーの深掘り」: テーマ別の深掘り（data/themes.json）の1枚を出す。当てはまるテーマが無ければふつうの検索
  if (!plain && /深掘り$/.test(raw.trim()) && deepTried !== q) {
    deepTried = q
    deepAnswer(raw).then((ok) => { if (!ok && normQuery(qInput.value).trim() === q) classic(raw, plain) })
    return
  }
  const t0 = performance.now()
  // 「国土交通省出身の役員」「みずほ銀行OB」: 略歴に出てくる組織から人と会社をたどる（見つからなければふつうの検索）
  if (!plain && ORG_Q.test(raw) && orgTried !== q) {
    orgTried = q
    orgAnswer(raw, q).then((ok) => { if (!ok && normQuery(qInput.value).trim() === q) classic(raw, plain) })
    return
  }
  orgTried = null
  deepTried = null
  if (!plain && answer(q, raw)) return
  if (!rows.length) {
    statusEl.textContent = '会社データを読み込み中です。終わりしだい結果を出します…'
    ready?.then(() => { if (normQuery(qInput.value).trim() === q) classic(raw, plain) })
    return
  }
  const digits = q.replace(/[^0-9]/g, '')
  let understood = '', filtered = false, themeQ = false
  openFirst = false
  if (/^[0-9 ー]+$/.test(q) && digits.length === 13) {
    hits = rows.flatMap((r, i) => r.corp_no === digits ? [i] : [])
  } else if ((hits = filterSearch(raw, q, plain))) {
    understood = describe(onto, parse(onto, raw))
    filtered = true
  } else if (themeOnly(raw, plain)) {
    // テーマだけの質問（一人親方、BIM、倒産）は業界の動きが答え。社名に含む会社は下のリンクから
    hits = []
    themeQ = true
    // 深掘りしているテーマ（ontology/deep.yaml）なら、そのまとめを答えの上に出す
    const ids = parse(onto, raw).themes.map((t) => t.id)
    loadThemes(dataUrl('themes.json')).then((doc) => {
      const d = ids.map((id) => doc?.themes?.[id]).find(Boolean)
      if (!d || normQuery(qInput.value).trim() !== q || resultsEl.querySelector('.tdeep')) return
      resultsEl.prepend(deepPanel(d, (text) => { qInput.value = text; search(text); scrollTo({ top: 0 }) }))
    })
  } else {
    const tokens = q.split(' ').filter(Boolean)
    const nameQ = q.replace(CORP_WORDS, '').replace(/ /g, '')
    const scored = []
    for (let i = 0; i < hay.length; i++) {
      const h = hay[i]
      if (!tokens.every((t) => h.includes(t))) continue
      scored.push([score(rows[i], nameQ, tokens), i])
    }
    scored.sort((a, b) => b[0] - a[0] || rows[a[1]].name.length - rows[b[1]].name.length)
    hits = scored.map((x) => x[1])
    // 社名がぴったり（法人格を除いて一致）で、上場企業か候補が1社なら、その会社の企業カードを開いて出す
    openFirst = scored.length > 0 && scored[0][0] >= 100 && (scored.length === 1 || !!rows[scored[0][1]].sec_code || (scored[1]?.[0] ?? 0) < 100)
    // 辞書にない会社でも、社名がぴったりならその会社の関係図を出す（つながりが無ければ出さない）
    if (!graphShown && openFirst) showGraph(['c:' + rows[scored[0][1]].corp_no], true)
  }
  const ms = Math.round(performance.now() - t0)
  statusEl.textContent = hits.length ? `${hits.length.toLocaleString()}件（${ms}ミリ秒）${understood ? '　こう読みました: ' + understood : ''}` : '会社名ではなくテーマとして読みました。業界の動き（ニュース）を下に出しています。'
  if (!extraDone && extraReady && !themeQ) {
    // 番地・ふりがなはまだ調べていない。1件も無ければ待つ。あれば出しておき、増えたら知らせる
    const n = hits.length
    const again = () => normQuery(qInput.value).trim() === q
    if (!n) {
      statusEl.textContent = 'ふりがな・番地まで調べています…'
      extraReady.then(() => { if (again()) classic(raw, plain) })
      return
    }
    extraReady.then(() => {
      if (!again() || plain !== lastPlain) return
      const m = countHits(raw, q, plain)
      if (m <= n) return
      statusEl.insertAdjacentHTML('beforeend', `　<button type="button" class="link">ふりがな・番地まで含めると${m.toLocaleString()}件（出し直す）</button>`)
      statusEl.querySelector('button').addEventListener('click', () => classic(raw, plain))
    })
  }
  shown = 0
  renderMore()
  if (filtered) resultsEl.prepend(distribution(parse(onto, raw), hits))
  {
    const top = hits.slice(0, 15).map((i) => companyText(rows[i])).join('\n')
    const box = aiBox(raw.trim(), top ? '検索窓の社名検索で当たった会社（上位）:\n' + top : '', !hits.length && raw.trim().length >= 4)
    if (hits.length) resultsEl.append(box)
    else {
      // 社名に当たらない質問は、ニュース（動向）が答えの本体。深掘りはその下、ニュースも無ければ聞き方の例を出す
      newsIsMain = true
      tailEl.append(box)
      if (themeQ) {
        tailEl.insertAdjacentHTML('beforeend', `<p class="meta others"><button type="button" class="link plain">社名に「${esc(raw.trim())}」を含む会社を探す</button></p>`)
        tailEl.querySelector('.plain').addEventListener('click', () => search(raw, false, true))
      }
      newsP.then((n) => { if (!n && normQuery(qInput.value).trim() === q) tailEl.prepend(suggestBox(raw)) })
    }
  }
}

// 今の検索語に当たる会社の数（番地・ふりがなを読み終えたあとの数え直し用）
let lastPlain = false
function countHits(raw, q, plain) {
  const f = filterSearch(raw, q, plain)
  if (f) return f.length
  const tokens = q.split(' ').filter(Boolean)
  return hay.reduce((n, h) => n + (tokens.every((t) => h.includes(t)) ? 1 : 0), 0)
}

// ---------- 次に知りたいこと ----------
// 出した結果（グラフ・表・一覧）の中の目立つ点から、次の質問を作ってボタンにする。押すとその質問で検索し直す
// items: [{ q: 質問, why: その質問を出した理由（結果の中の事実） }]
function nextBox(items, max = 6, heading = '次に知りたいこと') {
  const cur = normQuery(qInput.value).replace(/ /g, '')
  const seen = new Set()
  const xs = items.filter((x) => x && x.q).filter((x) => { const k = normQuery(x.q).replace(/ /g, ''); if (k === cur || seen.has(k)) return false; seen.add(k); return true }).slice(0, max)
  if (!xs.length) return null
  const el = document.createElement('section')
  el.className = 'next'
  el.innerHTML = `<h3>${esc(heading)}</h3><div class="next-grid">${xs.map((x) => `<button type="button" data-q="${esc(x.q)}"><span>${esc(x.why)}</span><b>${esc(x.q)}</b></button>`).join('')}</div>`
  el.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => { qInput.value = b.dataset.q; search(b.dataset.q); scrollTo({ top: 0 }) }))
  return el
}
// 質問に書く会社名（辞書にあれば短い名前、なければ法人格を除いた社名）
const qName = (r) => onto?.companyByCorp.get(r.corp_no)?.short || r.name.replace(CORP_WORDS, '').trim()
const pct = (g) => `${g >= 0 ? '+' : ''}${(g * 100).toFixed(1)}%`
let newsIsMain = false

function themeOnly(raw, plain) {
  if (!onto || plain) return false
  const P = parse(onto, raw)
  return P.themes.length > 0 && !P.companies.length && !P.rest.length
}

// 業種×地域の検索: 何社あるか、どこに多いか（地図か市区町村の棒）、上場・資本金の大きい会社
function distribution(P, idx) {
  const el = document.createElement('article')
  el.className = 'answer dist'
  const byPref = {}, byCity = {}
  let listed = 0
  for (const i of idx) {
    const r = rows[i]
    byPref[r.pref_name] = (byPref[r.pref_name] || 0) + 1
    const c = (r.pref_name || '') + (r.city_name || '').replace(/^(.+?[市郡]).*$/, '$1')
    byCity[c] = (byCity[c] || 0) + 1
    if (r.sec_code) listed++
  }
  const what = [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・') || '全国'
  const trade = P.trades.map((t) => t.name).join('・') || '建設関連'
  const prefs = Object.keys(byPref).filter(Boolean)
  const cities = Object.entries(byCity).sort((a, b) => b[1] - a[1]).slice(0, 12)
  const tokutei = P.trades.length ? idx.filter((i) => (rows[i].kyoka_trades || '').split(',').some((t) => P.trades.some((x) => t === x.abbr + '特'))).length : idx.filter((i) => rows[i].kyoka_tokutei).length
  const licensed = idx.filter((i) => rows[i].kyoka_trades).length
  el.innerHTML = `<p class="eyebrow">許可業者を探す</p>
    <h2>${esc(what)}の${esc(trade)}</h2>
    <div class="kpi-row">
      <div class="kpi"><span>該当</span><b>${idx.length.toLocaleString()}<small>社</small></b></div>
      <div class="kpi"><span>建設業許可あり</span><b>${licensed.toLocaleString()}<small>社</small></b><em>ほかは社名から推定</em></div>
      <div class="kpi"><span>${P.trades.length ? 'この業種が特定建設業' : '特定建設業'}</span><b>${tokutei.toLocaleString()}<small>社</small></b></div>
      <div class="kpi"><span>上場企業</span><b>${listed}<small>社</small></b></div>
    </div>
    <div class="viz-grid">
      ${prefs.length > 1 ? tileMap(byPref, { title: '都道府県別の社数', selected: P.prefSet }) : ''}
      ${barChart(cities.map(([c, n]) => ({ label: c.replace(/^(北海道|.+?[都府県])/, prefs.length > 1 ? '$1 ' : ''), value: n })), { title: prefs.length > 1 ? '市区町村 上位' : '市区町村別の社数（上位）', fmt: (v) => v.toLocaleString() + '社' })}
    </div>
    <p class="meta">所在地は国税庁の法人番号、業種は国交省の建設業許可（許可が取れない会社は社名から推定）。下に一覧があります。</p>`
  // 次に知りたいこと: いちばん多い市区町村・都道府県、この会社たちが併せ持つ許可、全国
  {
    const typed = P.matches.find((m) => m.items.some((x) => x.type === 'trade'))?.word
    const items = []
    if (typed) {
      const topPref = Object.entries(byPref).filter(([p]) => p).sort((a, b) => b[1] - a[1])[0]
      if (prefs.length > 1 && topPref) items.push({ q: `${topPref[0]}の${typed}`, why: `${what}で最多（${topPref[1].toLocaleString()}社）` })
      const c0 = cities[0] && idx.map((i) => rows[i]).find((r) => (r.pref_name || '') + (r.city_name || '').replace(/^(.+?[市郡]).*$/, '$1') === cities[0][0])
      if (c0) { const city = c0.city_name.replace(/^(.+?[市郡]).*$/, '$1'); items.push({ q: `${c0.pref_name}${city}の${typed}`, why: `市区町村で最多（${cities[0][1].toLocaleString()}社）` }) }
      // 併せ持つ許可（この業種の会社がよく一緒に取っている別の業種）
      const mine = new Set(P.trades.map((t) => t.abbr)), co = {}
      for (const i of idx) for (const t of (rows[i].kyoka_trades || '').split(',')) { const k = t.replace(/特$/, ''); if (k && !mine.has(k)) co[k] = (co[k] || 0) + 1 }
      for (const [k, n] of Object.entries(co).sort((a, b) => b[1] - a[1]).slice(0, 2)) {
        const t = onto.data.trades.find((x) => x.abbr === k)
        if (t) items.push({ q: `${what === '全国' ? '' : what + 'の'}${t.words[0]}`, why: `この${idx.length.toLocaleString()}社の${Math.round(n / idx.length * 100)}%が${t.name}の許可も持つ` })
      }
      if (P.prefSet) items.push({ q: typed, why: '地域を外して全国で見る' })
    }
    const topListed = idx.map((i) => rows[i]).filter((r) => r.sec_code && (r.segments || '').includes('listed_construction'))[0]
    if (topListed) items.push({ q: `${qName(topListed)}の決算`, why: `該当する上場建設会社の決算を見る（上場は${listed}社）` })
    const nb = nextBox(items)
    if (nb) el.append(nb)
  }
  el.querySelectorAll('button[data-corp]').forEach((b) => b.addEventListener('click', () => {
    const r = rows[byCorp.get(b.dataset.corp)]
    if (r) { qInput.value = r.name; search(r.name) }
  }))
  return el
}

// 何にも当たらなかったとき: 聞き方の例（意図ごと）
function suggestBox(raw) {
  const el = document.createElement('article')
  el.className = 'answer'
  const ex = [['決算を比べる', ['スーパーゼネコンの営業利益率ランキング', 'ハウスメーカーの今期業績']], ['企業を調べる', ['鹿島建設の役員', '大成建設の子会社', '大和ハウス セグメント推移']],
    ['許可業者を探す', ['大阪府の解体工事業者', '九州の舗装工事会社']], ['業界の動き', ['フィジカルAI', '倒産', '公共工事 入札']]]
  el.innerHTML = `<p class="eyebrow">聞き方のヒント</p><h2>「${esc(raw.trim())}」はDBの中に見つかりませんでした</h2>
    <p class="meta">会社名・業界区分・決算期・地域×業種・テーマを含めると、DBのデータで答えます。</p>
    <div class="hint-grid">${ex.map(([h, qs]) => `<div><b>${esc(h)}</b>${qs.map((q) => `<button type="button" class="hint">${esc(q)}</button>`).join('')}</div>`).join('')}</div>`
  el.querySelectorAll('.hint').forEach((b) => b.addEventListener('click', () => { qInput.value = b.textContent; search(b.textContent) }))
  return el
}

// 「大阪の解体業者」「関西の塗装会社」「首都圏の電気工事会社」: オントロジーで業種（建設業許可の29業種）と地域を読み、
// 許可の業種と所在地で絞る。業種・地域が無い質問や、絞って0件のときは null（ふつうの社名検索に回す）
function filterSearch(raw, q, plain) {
  if (!onto || plain) return null
  const P = parse(onto, raw)
  if (!P.trades.length && !P.prefSet) return null
  const abbrs = new Set(P.trades.map((t) => t.abbr))
  // 社名に含むかを見る語は、質問に書かれた語（「塗装」「電気工事」「解体業」→「解体」）
  const tradeWords = P.matches.filter((m) => m.items.some((x) => x.type === 'trade')).map((m) => norm(m.word).replace(/ /g, '').replace(/(業者|業|屋)$/, '')).filter((w) => w.length >= 2)
  const tokens = P.rest.map(norm)
  const cityTokens = P.prefs.length ? tokens.filter((t) => /[市区町村郡]$/.test(t)) : []
  const nameQ = q.replace(CORP_WORDS, '').replace(/ /g, '')
  const scored = []
  for (let i = 0; i < rows.length; i++) {
    const r = rows[i]
    if (P.prefSet && !P.prefSet.has(r.pref_name)) continue
    if (abbrs.size && !(r.kyoka_trades || '').split(',').some((a) => abbrs.has(a.replace(/特$/, ''))) && !tradeWords.some((w) => hay[i].includes(w))) continue
    if (!tokens.every((t) => hay[i].includes(t))) continue
    // 「大阪府大阪市」で東大阪市を拾わない。郡は書かなくてもよい（「北海道余市町」→ 余市郡余市町。地図重ねの市区町村名には郡が無い）
    if (cityTokens.length && !cityTokens.every((t) => P.prefs.some((p) => hay[i].includes(norm(p.name) + t) ||
      norm((r.pref_name || '') + (r.city_name || '').replace(/^.+?郡(?=.+[町村]$)/, '')).startsWith(norm(p.name) + t)))) continue
    // 業種で聞かれたら: 社名にその業種の語がある会社 → その業種が本業らしい会社（許可の業種が少ない）→ 資本金の大きい順
    let sc = tokens.length ? score(r, nameQ, tokens) : 0
    if (abbrs.size) {
      const n = norm(r.name)
      if (tradeWords.some((w) => n.includes(w))) sc += 60
      const k = (r.kyoka_trades || '').split(',').filter(Boolean).length
      if (k && k <= 3) sc += 20
      if (r.official) sc += 10
    } else if (!tokens.length) sc = score(r, nameQ, tokens)
    scored.push([sc, Number(r.capital_thousand_yen || 0), i])
  }
  if (!scored.length) return null
  scored.sort((a, b) => b[0] - a[0] || b[1] - a[1])
  return scored.map((x) => x[2])
}

function score(r, nameQ, tokens) {
  const name = norm(r.name).replace(CORP_WORDS, '').replace(/ /g, '')
  let s = 0
  if (name === nameQ) s += 100
  else if (name.startsWith(nameQ)) s += 50
  else if (name.includes(nameQ)) s += 25
  if (r.sec_code && tokens.includes(norm(r.sec_code))) s += 100
  if (r.sec_code) s += 15
  if (r.official) s += 10
  return s
}

// ---------- 質問の解釈（辞書ベース） ----------
// norm() 後の文字列に当てる（ひらがなはカタカナになっている）
const COMPARE_WORDS = /比較|クラベ|比ベ|ランキング|一覧|決算|業績|売上|ナラベ|並ベ|vs/g
// 「決算・業績を知りたい」と読める語。グループ名が文中にあってこれがあれば比較表を出す
const FIN_INTENT = /比較|クラベ|比ベ|ランキング|一覧|決算|業績|売上|利益|増益|減益|増収|減収|好調|不調|良カッタ|悪カッタ|伸ビ|数字|中間|通期|四半期|深掘リ|ドウ|教エテ|知リタイ|動向/
// 質問の言い回し（取り除いて残りを見る）
const QUESTION_FILLER = /深掘リ(シタイ|シテ)?|シタイ|知リタイ|教エテ(クダサイ)?|ニツイテ|ニ関スル|ノ件|件|ガ?良カッタ|ガ?悪カッタ|好調ダッタ|好調|不調|ドウダッタ|ドウ|デス|マス|クダサイ|[?？!！。、]/g

// 「26年9月末」「令和7年度」「上期」「今期」などから決算期を読む（読み方は public/ontology.js と ontology/periods.yaml）
function parsePeriod(q) {
  return onto ? parse(onto, q).period : null
}
function periodLabel(p) {
  return ontoPeriodLabel(p) || '最新の通期決算'
}

function findGroup(flat) {
  let best = null
  for (const g of groups) for (const a of g.aliases) {
    const na = norm(a)
    if (flat.includes(na) && (!best || na.length > best.len)) best = { g, len: na.length, alias: na }
  }
  return best
}

function answer(q, raw) {
  const flat = q.replace(/ /g, '')
  if (onto) {
    // オントロジーで質問を部品に分ける（業界・会社・テーマ・指標・期間・良し悪し・地域・業種）
    const P = parse(onto, raw)
    // 0) 人を聞く質問（例: 積水ハウスの松村常務、鹿島の社長、大村さんの経歴、仲井社長）→ 役員から探して人のページ
    // 0) 行政処分（例: 営業停止、神奈川県の許可取消、最近の行政処分）。会社名つきは企業カードの「処分」タブ
    if (P.intents.includes('sanctions') && !P.companies.length && !P.categories.length) {
      return showSanctionList(P, raw), true
    }
    // 0) 経審の点数（例: 経審ランキング、スーゼネの経審、福岡の舗装の経審、鹿島と大林の経審）。会社1社なら企業カードの「経審」タブ
    if (P.intents.includes('keishin') && !P.people.length) {
      if (!rows.length) return false
      const one = P.companies.length === 1 && !P.categories.length ? byCorp.get(P.companies[0].corp_no) : null
      if (one != null) return showCompanyTopic(one, '経審', 0), true
      const ct = !P.companies.length && P.rest.length ? splitCompanyTopic(raw) : null
      if (ct) return showCompanyTopic(ct.idx, '経審', ct.others), true
      return showKeishin(P), true
    }
    // 0) 国の補助金・表彰・届出認定・国との契約・特許（例: 優良工事表彰、DX認定の建設会社、関西の工務店の補助金、ドローンの特許）
    const gk = GOV_INTENTS.find((i) => P.intents.includes(i))
    if (gk && !P.companies.length && !P.people.length) {
      if (!rows.length) return false
      // 辞書にない会社の名前つき（例: 翔榮建設の国の調達）は、その会社の企業カード
      const ct = P.rest.length ? splitCompanyTopic(raw) : null
      if (ct) return showCompanyTopic(ct.idx, ct.topic, ct.others), true
      return showGovList(P, raw, gk), true
    }
    // 0) 廃業・倒産（例: 建設業の廃業、北海道の工務店の倒産、合併で消えた会社、休眠会社）
    if (P.intents.includes('closures') && !P.companies.length && !P.people.length) {
      return showClosureList(P, raw), true
    }
    const pq = personQuery(P)
    if (pq) {
      if (!rows.length) return false
      return showPersonQuery(pq), true
    }
    // 0) 職人・担い手の統計（例: 大工の人数 都道府県別、とび職の年収、大阪の左官の高齢化、一人親方）
    const wf = workforceRoute(P)
    if (wf) return showWorkforce(P, wf), true
    // 0) 建設物件（例: 横浜市のマンション計画、東京の再開発の物件、着工した物流施設）。会社名つきは企業カードの「物件」タブ
    if (P.intents.includes('projects') && !P.companies.length && !P.people.length) {
      if (!rows.length) return false
      return showProjects(P, raw), true
    }
    // 1) 業界区分（例: スーゼネ比較、26年9月末のゼネコン決算が良かった件を深掘りしたい、準大手の営業利益率ランキング）
    //    ほかの話題（「スーパーゼネコンのDX」など）や残りの語があり、決算の話でもなければ、比較表ではなくニュースと検索に回す
    //    区分が2つ以上なら合わせて比べる（例: スーパーゼネコンと準大手の比較）。地域があれば本社がその地域の会社だけ（例: 関西のサブコン）
    const gs = P.categories.map((c) => groups.find((x) => x.id === c.id)).filter(Boolean)
    const fin = P.intents.includes('financials') || P.intents.includes('compare') || P.intents.includes('deep_dive')
    if (gs.length && !otherThemes(P).length && !P.trades.length && (fin || !P.rest.length)) {
      let members = [...new Map(gs.flatMap((g) => g.members).map((m) => [m.corp_no, m])).values()]
      let title = gs.map((g) => g.name).join('・')
      if (P.prefSet) {
        if (!rows.length) return false  // 会社データ（所在地）を読み終えてから search() がもう一度呼ぶ
        members = members.filter((m) => P.prefSet.has(rows[byCorp.get(m.corp_no)]?.pref_name))
        title = [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・') + 'の' + title
      }
      if (members.length) return showCompare(title, members, P.period, P), true
    }
    // 1b) 指標だけ（例: 完成工事高ランキング、平均年収ランキング、関西の営業利益率）→ EDINETで業種が建設業の上場企業のランキング
    if (!gs.length && !P.companies.length && !P.trades.length && !otherThemes(P).length && !P.rest.length && P.sortMetric) {
      if (!rows.length) return false
      return showRanking(P), true
    }
    // 2) 会社を2社以上並べたら比較（例: 鹿島 大林 比較、鹿島と大林の純利益）
    if (P.companies.length >= 2) {
      return showCompare(P.companies.map((c) => c.short).join('・'), P.companies, P.period, P), true
    }
  }
  const period = parsePeriod(raw)
  const rest = flat.replace(COMPARE_WORDS, '')
  // 1) 業界グループ（オントロジーが読めないときの従来の読み方）
  const hit = !onto && findGroup(flat)
  if (hit) {
    const left = flat.split(hit.alias).join('').replace(COMPARE_WORDS, '').replace(QUESTION_FILLER, '')
      .replace(/(20)?\d{2}年(度)?(\d{1,2}月)?(末|期)?|中間期?|上期|上半期|通期|四半期|ノ|ガ|ヲ|ハ/g, '')
    if (rest === hit.alias || !left || FIN_INTENT.test(flat) || period) return showCompare(hit.g.name, hit.g.members, period), true
  }
  // 2) 会社を2社以上並べたら比較（例: 鹿島 大林 比較。オントロジーが読めないときの従来の読み方）
  const found = []
  let left = flat
  for (const [a, corp] of aliasIndex) {
    if (left.includes(a)) { left = left.replace(a, ' '); if (!found.includes(corp)) found.push(corp) }
  }
  if (!onto && found.length >= 2) {
    const members = found.map((c) => ({ corp_no: c, short: memberShort(c) }))
    return showCompare(members.map((m) => m.short).join('・'), members, period), true
  }
  // 3) 会社名＋テーマ（例: 積水ハウスのDX取り組み）。業種・地域の質問（大阪の解体業者）は search() の絞り込みに回す
  if (!rows.length) return false
  if (onto) {
    const P = parse(onto, raw)
    if (P.trades.length || P.prefSet) return false
    // 辞書の会社1社＋目的（例: 鹿島 役員、大成 子会社、大和ハウス セグメント推移）→ その会社の企業カード
    const c = P.companies[0]
    if (P.companies.length === 1 && byCorp.has(c.corp_no) && !otherThemes(P).length && !P.rest.length) {
      const topic = P.matches.filter((m) => !m.items.some((x) => x.type === 'company' || (x.type === 'intent' && x.ref.id === 'network'))).map((m) => m.word).join(' ')
      if (topic) return showCompanyTopic(byCorp.get(c.corp_no), topic, 0), true
      if (!P.categories.length) return showCompanyTopic(byCorp.get(c.corp_no), "", 0), true
    }
  }
  const ct = splitCompanyTopic(raw)
  if (ct) return showCompanyTopic(ct.idx, ct.topic, ct.others), true
  return false
}

function memberShort(corp) {
  for (const g of groups) for (const m of g.members) if (m.corp_no === corp) return m.short
  const i = byCorp.get(corp)
  return i == null ? corp : rows[i].name.replace(CORP_WORDS, '')
}

function splitCompanyTopic(raw) {
  const text = normQueryRaw(raw)
  const flatRaw = text.replace(/\s+/g, '')
  const flat = norm(flatRaw)
  // 辞書の別名が先頭にある（例: 積水ハウスのDX取り組み）
  for (const [a, corp] of aliasIndex) {
    const next = flat.slice(a.length)
    if (flat.startsWith(a) && next && byCorp.has(corp) && (a.length >= 3 || next.startsWith('ノ'))) {
      let k = 1
      while (k <= flatRaw.length && norm(flatRaw.slice(0, k)) !== a) k++
      const topic = flatRaw.slice(k).replace(/^の/, '')
      if (topic) return { idx: byCorp.get(corp), topic, others: 0 }
    }
  }
  // 「〇〇の△△」「〇〇 △△」: 前半が社名と完全一致する会社
  const m = text.match(/^(.+?)(の|\s)(.+)$/)
  if (!m) return null
  const bySpace = m[2] !== 'の'
  const name = norm(m[1]).replace(CORP_WORDS, '').replace(/ /g, '')
  if (name.length < 2) return null
  nameKeys ??= normLines(rows.map((r) => r.name)).map((n) => n.replace(CORP_WORDS, '').replace(/ /g, ''))
  const exact = []
  for (let i = 0; i < nameKeys.length; i++) if (nameKeys[i] === name) exact.push(i)
  if (!exact.length) return null
  const rank = (i) => (rows[i].sec_code ? 2 : 0) + (rows[i].official ? 1 : 0)
  exact.sort((a, b) => rank(b) - rank(a))
  // 「大阪 塗装」のような空白区切りは、上場企業の名前のときだけ「会社×テーマ」と読む（それ以外は普通の検索）
  if (bySpace && !rows[exact[0]].sec_code) return null
  return { idx: exact[0], topic: m[3].trim(), others: exact.length - 1 }
}

function normQueryRaw(s) {
  let t = (s || '').normalize('NFKC').trim()
  for (const [re, w] of CORP_ABBR) t = t.replace(re, w)
  return t
}

// 決算期の選び方: 指定があればそれに合う期、なければ最新の通期。前年同期と比べる
function pickPeriod(list, want) {
  const keys = [...new Set(list.map((x) => fmtDate(x.period_end) + '|' + (x.period_type || 'FY')))].sort()
  const match = (k) => {
    const [d, t] = k.split('|')
    if (want?.type && t !== want.type) return false
    if (!want?.type && !want?.year && !want?.fiscalYear && !want?.latest && t !== 'FY') return false
    if (want?.latest && t === 'P7') return false
    if (want?.year && d.slice(0, 7) !== `${want.year}-${String(want.month).padStart(2, '0')}`) return false
    if (want?.fiscalYear && !(d >= `${want.fiscalYear}-04` && d <= `${want.fiscalYear + 1}-03-31`)) return false
    return true
  }
  let cand = keys.filter(match)
  // 「26年9月」で通期が9月決算でない会社: その月を末日とする中間期を優先、なければ同じ月の何か
  if (want?.year && !want.type) {
    const p6 = cand.filter((k) => k.endsWith('|P6'))
    const fy = cand.filter((k) => k.endsWith('|FY'))
    cand = fy.length ? fy : p6.length ? p6 : cand
  }
  const k = cand.at(-1)
  if (!k) return null
  const [d, t] = k.split('|')
  const prevYear = String(Number(d.slice(0, 4)) - 1) + d.slice(4, 7)
  const prev = keys.filter((x) => x.endsWith('|' + t) && x.startsWith(prevYear)).at(-1)
  const v = (metric, key) => key && list.find((x) => x.metric === metric && fmtDate(x.period_end) + '|' + (x.period_type || 'FY') === key)?.value
  return { key: k, date: d, type: t, prev, v: (m) => v(m, k), pv: (m) => v(m, prev) }
}
const TYPE_JA = { FY: '通期', P6: '中間期', P3: '第1四半期', P9: '第3四半期', P7: '途中' }
function yoy(a, b) {
  if (a == null || b == null || !b) return null
  return (a - b) / Math.abs(b)
}
function fmtYoy(r) {
  if (r == null) return ''
  const s = (r * 100).toFixed(1)
  return `<span class="${r >= 0 ? 'up' : 'down'}">${r >= 0 ? '+' : ''}${s}%</span>`
}

async function showCompare(title, members, want = null, P = null) {
  hits = []
  const [fy, interim, ord, kei] = await Promise.all([detailIndex('financials_construction.parquet'), detailIndex('financials_interim_construction.parquet'), detailIndex(ORDERS_FILE), Promise.all(members.map((m) => detailOf(KEISHIN, m.corp_no)))])
  const ordScope = Object.fromEntries([...ORDER_METRICS].map((m) => [m, commonScope(ord, members.map((x) => x.corp_no), m)]))
  const keiOf = new Map(members.map((m, i) => [m.corp_no, keishinBest(kei[i] || [])]))
  const cols = members.map((m) => {
    const i = byCorp.get(m.corp_no)
    const ordRows = asMetrics(ord?.get(m.corp_no), [...(fy?.get(m.corp_no) || []), ...(interim?.get(m.corp_no) || [])], ordScope)
    const fyList = [...(fy?.get(m.corp_no) || []), ...ordRows.filter((x) => x.period_type === 'FY')]
    const list = [...fyList.map((x) => ({ ...x, period_type: 'FY' })), ...(interim?.get(m.corp_no) || []), ...ordRows.filter((x) => x.period_type !== 'FY')]
    const periods = [...new Set(fyList.map((x) => fmtDate(x.period_end)))].sort()
    const p = pickPeriod(list, want)
    const vFY = (metric, d) => fyList.find((x) => x.metric === metric && fmtDate(x.period_end) === d)?.value
    return { m, r: i == null ? null : rows[i], list, fyList, periods, p, vFY }
  })
  const label = periodLabel(want)
  statusEl.textContent = `${title}の比較（${members.length}社・${label}）`
  const opm = (c, prev) => { const r = prev ? c.p.pv('revenue') : c.p.v('revenue'); const o = prev ? c.p.pv('operating_income') : c.p.v('operating_income'); return r && o != null ? o / r : null }
  // 並べ方: 質問に指標があればその指標、「良かった」「増収」などがあれば前年同期からの伸び（オントロジーの sortMetric / direction）
  const sortM = P?.sortMetric
  const dv = (c, m, prev) => !c.p ? null : metricValue(prev ? c.p.pv : c.p.v, m)
  const mv = (c, prev) => dv(c, sortM, prev)
  const growth = (c) => metricChange(sortM, mv(c), mv(c, true))
  const sortKey = !sortM ? (c) => c.p?.v('revenue') ?? -Infinity
    : P.direction ? (c) => { const g = growth(c); return g == null ? -Infinity : P.direction === 'up' ? g : -g }
    : (c) => mv(c) ?? -Infinity
  cols.sort((a, b) => sortKey(b) - sortKey(a))
  const sortName = sortM ? metricName(onto, sortM) : ''
  const sortNote = !sortM ? '売上高の大きい順' : P.direction ? `${sortName}の前年同期からの伸びが${P.direction === 'up' ? '大きい' : '小さい'}順` : `${sortName}の大きい順`
  const has = cols.filter((c) => c.p)
  const cell = (f) => (c) => c.p ? f(c) : ''
  const lines = [
    ['決算期', cell((c) => `${c.p.date.slice(0, 7)}<br><span class="meta">${TYPE_JA[c.p.type] || c.p.type}</span>`)],
    ['売上高', cell((c) => fmtValue('revenue', c.p.v('revenue')))],
    ['　前年同期比', cell((c) => fmtYoy(yoy(c.p.v('revenue'), c.p.pv('revenue'))))],
    ['粗利（売上総利益）', cell((c) => fmtValue('gross_profit', c.p.v('gross_profit')))],
    ['　前年同期比', cell((c) => fmtYoy(yoy(c.p.v('gross_profit'), c.p.pv('gross_profit'))))],
    ['粗利率（粗利÷売上高）', cell((c) => { const g = c.p.v('gross_profit'), r = c.p.v('revenue'), pg = c.p.pv('gross_profit'), pr = c.p.pv('revenue')
      return g != null && r ? (g / r * 100).toFixed(1) + '%' + (pg != null && pr ? `<br><span class="meta">前年 ${(pg / pr * 100).toFixed(1)}%</span>` : '') : '' })],
    ['営業利益', cell((c) => fmtValue('operating_income', c.p.v('operating_income')))],
    ['　前年同期比', cell((c) => fmtYoy(yoy(c.p.v('operating_income'), c.p.pv('operating_income'))))],
    ['営業利益率（営業利益÷売上高）', cell((c) => opm(c) == null ? '' : (opm(c) * 100).toFixed(1) + '%' + (opm(c, true) == null ? '' : `<br><span class="meta">前年 ${(opm(c, true) * 100).toFixed(1)}%</span>`))],
    ['経常利益', cell((c) => fmtValue('ordinary_income', c.p.v('ordinary_income')))],
    ['純利益', cell((c) => fmtValue('net_income', c.p.v('net_income')))],
    ['　前年同期比', cell((c) => fmtYoy(yoy(c.p.v('net_income'), c.p.pv('net_income'))))],
    // 受注高・繰越高は連結と単体が混ざりうるので、1社ずつどちらかを書く
    ...[...ORDER_METRICS].flatMap((m) => [[metricName(onto, m) || m, cell((c) => c.p.v(m) == null ? '' : `${fmtValue(m, c.p.v(m))}<br><span class="meta">${scopeAt(c.list, m, c.p.date)}</span>`)],
      ['　前年同期比', cell((c) => fmtYoy(yoy(c.p.v(m), c.p.pv(m))))]]),
    ['自己資本比率', cell((c) => fmtValue('equity_ratio', c.p.v('equity_ratio')))],
    ...(want?.type && want.type !== 'FY' ? [] : [['ROE', cell((c) => fmtValue('roe', c.p.v('roe')))], ['1株配当', cell((c) => fmtValue('dps', c.p.v('dps')))]]),
    // 質問で聞かれた指標が上の表に無ければ足す（例: 設備投資、従業員数）
    ...(sortM && !['revenue', 'operating_income', 'operating_margin', 'gross_profit', 'gross_margin', 'ordinary_income', 'net_income', 'equity_ratio', 'roe', 'dps', ...ORDER_METRICS].includes(sortM)
      ? [[sortName, cell((c) => fmtValue(sortM, dv(c, sortM)))], ['　前年同期比', cell((c) => { const g = metricChange(sortM, dv(c, sortM), dv(c, sortM, true)); return g == null ? '' : `<span class="${g >= 0 ? 'up' : 'down'}">${fmtChange(sortM, g)}</span>` })]] : []),
  ]
  // 経審の点数（決算が無い会社にも出せる）。載っている会社の多い工事から3つ
  for (const t of keishinTrades([...keiOf.values()]).slice(0, 3)) lines.push([`経審の点数（${esc(t)}）`, (c) => { const x = keiOf.get(c.m.corp_no).get(t); return x ? `${x.score.toLocaleString()}点${x.grade ? `<br><span class="meta">${esc(x.grade)}等級</span>` : ''}` : '' }])
  const head = `<tr><th></th>${cols.map((c) => `<th><button type="button" class="link" data-corp="${esc(c.m.corp_no)}">${esc(c.m.short)}</button></th>`).join('')}</tr>`
  const body = lines.filter(([, f]) => cols.some((c) => f(c))).map(([label, f]) => `<tr><td>${label}</td>${cols.map((c) => `<td>${f(c)}</td>`).join('')}</tr>`).join('')

  // ひとことまとめ（増収・増益の社数）
  const cnt = (metric) => {
    const xs = has.map((c) => yoy(c.p.v(metric), c.p.pv(metric))).filter((x) => x != null)
    const srt = [...xs].sort((a, b) => a - b)
    return { n: xs.length, up: xs.filter((x) => x > 0).length, avg: srt.length ? srt[Math.floor((srt.length - 1) / 2)] : null }
  }
  const sR = cnt('revenue'), sO = cnt('operating_income'), sN = cnt('net_income')
  const best = has.map((c) => [c, yoy(c.p.v('operating_income'), c.p.pv('operating_income'))]).filter((x) => x[1] != null).sort((a, b) => b[1] - a[1])[0]
  const summary = has.length && sO.n ? `<ul class="summary">
      <li>増収 <b>${sR.up}/${sR.n}社</b>、営業増益 <b>${sO.up}/${sO.n}社</b>、純利益増益 <b>${sN.up}/${sN.n}社</b>（前年同期比）</li>
      ${sO.avg != null ? `<li>営業利益の伸びは中央値 <b>${sO.avg >= 0 ? '+' : ''}${(sO.avg * 100).toFixed(1)}%</b>${best ? `、最も伸びたのは <b>${esc(best[0].m.short)}</b>（${best[1] >= 0 ? '+' : ''}${(best[1] * 100).toFixed(1)}%）` : ''}</li>` : ''}
    </ul>` : ''

  // 売上高の推移（通期・直近5期）
  const years = [...new Set(cols.flatMap((c) => c.periods.map((p) => p.slice(0, 4))))].sort().slice(-5)
  const trendM = sortM || 'revenue', trendName = sortM ? metricName(onto, sortM) : '売上高'
  const byYear = (c, y) => { const p = [...c.periods].reverse().find((p) => p.startsWith(y)); return p ? metricValue((m) => c.vFY(m, p), trendM) : null }
  const trend = `<tr><th>${esc(trendName)}（通期）</th>${years.map((y) => `<th>${y}年</th>`).join('')}</tr>` +
    cols.filter((c) => c.fyList.length).map((c) => `<tr><td>${esc(c.m.short)}</td>${years.map((y) => `<td>${fmtValue(trendM, byYear(c, y))}</td>`).join('')}</tr>`).join('')
  const notes = cols.filter((c) => !c.p).map((c) => `${esc(c.m.short)}: ${esc(c.list.length ? 'この期の決算データなし' : (c.m.note || '決算データなし'))}`)
  for (const m of P?.metrics || []) if (m.available === false) notes.push(`${esc(m.name)}はまだDBに入っていません（今後の収集候補）`)
  if (ORDER_METRICS.has(sortM)) {
    const none = has.filter((c) => dv(c, sortM) == null).map((c) => esc(c.m.short))
    if (none.length) notes.push(`${none.join('、')}: この期の有報・半期報告書から${esc(sortName)}を読み取れていません（公表していない会社もあります）`)
  }
  if (has.some((c) => dv(c, 'orders') != null || dv(c, 'backlog') != null)) notes.push('受注高・繰越高の「連結」はグループ全体、「単体」は提出会社だけの数字です。並べた会社でいちばんそろう範囲を使い、それが無い会社だけもう片方で出しています。')
  // グラフ: 並べ替えた指標の棒と、その前年同期比の棒、売上高の推移（8社まで折れ線）
  const chartM = sortM || 'revenue'
  const chartName = metricName(onto, chartM) || '売上高'
  const fmtM = (v) => fmtValue(chartM, v)
  const colorOf = new Map(cols.map((c, i) => [c.m.corp_no, SERIES[i % SERIES.length]]))
  // 棒グラフ: 金額とその前年同期比を先に、率はその後（率には何÷何かを書く）。
  // 率で聞かれたとき（粗利率・営業利益率）は元の金額（粗利・営業利益）を先に出す。指標の指定が無いときは売上高と粗利
  const pair = (m, title) => {
    const nm = title || metricName(onto, m)
    const scope = ORDER_METRICS.has(m) ? new Map(has.map((c) => [c, scopeAt(c.list, m, c.p.date)])) : null
    const kinds = [...new Set([...(scope?.values() || [])].filter(Boolean))]   // 連結と単体が混ざるときだけ、会社名にどちらかを付ける
    return barChart(has.map((c) => ({ label: c.m.short + (kinds.length > 1 && scope.get(c) ? `（${scope.get(c)}）` : ''), key: c.m.corp_no, value: dv(c, m) })), { title: rateTitle(m, nm), note: kinds.length === 1 ? `${label}・${kinds[0]}` : label, fmt: (v) => fmtValue(m, v), onClick: true }) +
      barChart(has.map((c) => { const g = metricChange(m, dv(c, m), dv(c, m, true)); return { label: c.m.short, key: c.m.corp_no, value: g == null ? null : g * 100, text: fmtChange(m, g) } }),
        { title: RATE.has(m) ? `${nm}の前年同期との差` : `${nm}の前年同期比`, note: RATE.has(m) ? 'ポイント差' : '増減率', onClick: true })
  }
  const base = DERIVED[chartM]
  const bars = base ? pair(base, AMOUNT_NAME[base]) + pair(chartM)
    : !sortM ? pair('revenue', '売上高') + pair('gross_profit', AMOUNT_NAME.gross_profit)
    : pair(chartM, chartName)
  const lineCols = cols.filter((c) => c.fyList.length)
  const series = lineCols.length <= SERIES.length ? lineCols.map((c) => ({ name: c.m.short, color: colorOf.get(c.m.corp_no), points: years.map((y) => ({ x: y + '年', y: byYear(c, y) })) })) : []
  resultsEl.innerHTML = `<article class="answer">
    <p class="eyebrow">決算比較</p>
    <h2>${esc(title)}の比較 <span class="meta">${esc(label)}・${esc(sortNote)}</span></h2>
    ${P ? `<p class="meta understood">こう読みました: ${esc(describe(onto, P))}</p>` : ''}
    ${(P?.metrics || []).filter((m) => m.available === false).map((m) => `<p class="callout">${esc(m.name)}はまだこのDBに入っていません。代わりに売上高などの決算を出しています。</p>`).join('')}
    ${summary}
    <div class="viz-grid">${bars}</div>
    <div class="table-wrap"><table><thead>${head}</thead><tbody>${body}</tbody></table></div>
    <h3>${esc(rateTitle(trendM, trendName))}の推移（通期）</h3>
    ${series.length ? `${legend(series)}<div class="line-chart"></div>` : ''}
    <details class="raw"${series.length ? '' : ' open'}><summary>表で見る</summary><div class="table-wrap"><table>${trend}</table></div></details>
    ${notes.length ? `<p class="meta">${notes.join('<br>')}</p>` : ''}
    <p class="meta">出典: EDINET（有価証券報告書・半期報告書、連結）${keishinTrades([...keiOf.values()]).length ? '、経審の点数は国の地方整備局・自治体の有資格業者名簿' : ''}。会社名を押すと詳細。</p>
    <p class="meta"><button type="button" class="link plain">「${esc(qInput.value)}」を社名で探す</button></p>
  </article>`
  resultsEl.querySelector('.plain')?.addEventListener('click', () => search(qInput.value, false, true))
  const lc = resultsEl.querySelector('.line-chart')
  if (lc) lineChart(lc, series, years.map((y) => y + '年'), { fmt: (v) => fmtValue(trendM, v), zero: !RATE.has(trendM) && !['avg_salary', 'avg_age', 'avg_tenure'].includes(trendM) })
  const ctx = [...(P ? [`検索窓の解釈: ${describe(onto, P)}`] : []), `業界グループ: ${title}（${label}・${sortNote}）`, '会社: ' + cols.map((c) => `${c.m.short}（法人番号${c.m.corp_no}${c.r?.sec_code ? '・証券コード' + c.r.sec_code : ''}${c.p ? '' : '・' + (c.m.note || '決算データなし')}）`).join('、'),
    ...has.map((c) => `【${c.m.short} ${c.p.date.slice(0, 7)} ${TYPE_JA[c.p.type] || ''}】` + [['revenue', '売上高'], ['gross_profit', '粗利'], ['operating_income', '営業利益'], ['ordinary_income', '経常利益'], ['net_income', '純利益']]
      .map(([m, l]) => `${l} ${fmtValue(m, c.p.v(m))}（前年同期 ${fmtValue(m, c.p.pv(m)) || '—'}）`).join(' / ')),
    ...cols.filter((c) => c.fyList.length).map((c) => finText(c.m.short, c.fyList))].join('\n')
  // 次に知りたいこと: 伸びが目立つ会社・減収の会社・利益率トップ、同じ顔ぶれの別の指標、中間期、隣の業界区分
  {
    const cats = P?.categories || []
    const region = P ? [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・') : ''
    const base = cats.length ? (region ? region + 'の' : '') + cats.map((c) => c.aliases[0]).join('と') : cols.map((c) => c.m.short).join(' ')
    const join = cats.length ? 'の' : ' '
    const revG = has.map((c) => [c, yoy(c.p.v('revenue'), c.p.pv('revenue'))]).filter((x) => x[1] != null).sort((a, b) => a[1] - b[1])
    const topM = has.map((c) => [c, opm(c)]).filter((x) => x[1] != null).sort((a, b) => b[1] - a[1])[0]
    const items = []
    if (best) items.push({ q: `${best[0].m.short}の決算`, why: `営業利益の伸びが最大（${pct(best[1])}）` })
    if (revG[0] && revG[0][1] < 0) items.push({ q: `${revG[0][0].m.short}のニュース`, why: `減収（売上高 ${pct(revG[0][1])}）。何があったか` })
    if (topM && topM[0] !== best?.[0]) items.push({ q: `${topM[0].m.short} セグメント`, why: `営業利益率がトップ（${(topM[1] * 100).toFixed(1)}%）。どの事業で稼いでいるか` })
    for (const m of [...(has.some((c) => c.p.v('orders') != null) ? ['orders'] : []), 'avg_salary', 'gross_margin', 'equity_ratio', 'employees'].filter((m) => m !== sortM).slice(0, 2)) items.push({ q: `${base}${join}${metricName(onto, m)}`, why: '同じ顔ぶれを別の指標で並べる' })
    if (!want && has.some((c) => c.list.some((x) => x.period_type === 'P6'))) items.push({ q: `${base}${join}中間決算`, why: '通期の後に出た最新の中間期を見る' })
    if (cats.length === 1 && onto) { const all = onto.data.categories, nx = all[(all.findIndex((c) => c.id === cats[0].id) + 1) % all.length]; items.push({ q: `${nx.aliases[0]}の比較`, why: `別の業界区分（${nx.members.length}社）と見比べる` }) }
    for (const c of cols.filter((c) => !c.p && !c.list.length).slice(0, 1)) items.push({ q: c.m.short, why: '決算データがない会社。役員・関係会社・ニュースを見る' })
    const nb = nextBox(items)
    if (nb) resultsEl.append(nb)
  }
  resultsEl.append(aiBox(qInput.value, ctx, false))
  resultsEl.querySelectorAll('button[data-corp]').forEach((b) => b.addEventListener('click', () => {
    const r = rows[byCorp.get(b.dataset.corp)]
    if (r) { qInput.value = r.name; search(r.name) }
  }))
}

const SANE = { avg_salary: [2e6, 3e7], avg_age: [20, 70], avg_tenure: [0, 50], female_mgr: [0, 1], male_leave: [0, 2], equity_ratio: [-1, 1] }
// 指標だけの質問: EDINETの業種が建設業の上場企業を、その指標で並べる
async function showRanking(P) {
  hits = []
  const m = P.sortMetric, name = metricName(onto, m), isOrder = ORDER_METRICS.has(m)
  const [fy, interim, ord] = await Promise.all([detailIndex('financials_construction.parquet'), detailIndex('financials_interim_construction.parquet'), isOrder ? detailIndex(ORDERS_FILE) : null])
  const region = [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・')
  const pool = rows.filter((r) => (r.segments || '').includes('listed_construction') && (!P.prefSet || P.prefSet.has(r.pref_name)))
  const list = pool.map((r) => {
    const all = [...(fy?.get(r.corp_no) || []).map((x) => ({ ...x, period_type: 'FY' })), ...(interim?.get(r.corp_no) || [])]
    if (isOrder) all.push(...asMetrics(ord?.get(r.corp_no), all, { orders: '単体', backlog: '単体' }))   // 大手の多くは単体しか載せない
    const p = pickPeriod(all, P.period)
    if (!p) return null
    const v = metricValue(p.v, m), pv = metricValue(p.pv, m)
    return v == null ? null : { r, p, v, g: metricChange(m, v, pv), scope: isOrder ? scopeAt(all, m, p.date) : '' }
  }).filter(Boolean)
  // 元データの単位違いなど、明らかにおかしい値は順位から外す（例: 平均年収が数十億円）
  const sane = SANE[m], odd = sane ? list.filter((x) => x.v < sane[0] || x.v > sane[1]) : []
  if (odd.length) for (const x of odd) list.splice(list.indexOf(x), 1)
  const byGrowth = !!P.direction
  const key = (x) => byGrowth ? (x.g == null ? -Infinity : P.direction === 'up' ? x.g : -x.g) : x.v
  list.sort((a, b) => key(b) - key(a))
  const label = periodLabel(P.period)
  const how = byGrowth ? `前年同期からの伸びが${P.direction === 'up' ? '大きい' : '小さい'}順` : '大きい順'
  const title = `${region ? region + 'の' : ''}${name}ランキング`
  const defNote = RATE_DEF[m] ? `${name} ＝ ${RATE_DEF[m]}。` : ''
  statusEl.textContent = `${title}（${list.length}社・${label}）`
  const short = (r) => onto.companyByCorp.get(r.corp_no)?.short || r.name.replace(CORP_WORDS, '')
  const item = (x, i) => ({ label: `${i + 1}. ${short(x.r)}`, key: x.r.corp_no, value: byGrowth ? x.g * 100 : x.v, text: byGrowth ? `${fmtChange(m, x.g)}（${fmtValue(m, x.v)}）` : fmtValue(m, x.v) + (x.scope && x.scope !== '単体' ? `（${x.scope}）` : '') + (DERIVED[m] && x.p.v(DERIVED[m]) != null ? `（${AMOUNT_NAME[DERIVED[m]].replace(/（.*/, '')} ${fmtValue(DERIVED[m], x.p.v(DERIVED[m]))}）` : ''), sub: `${x.p.date.slice(0, 7)}期 ${TYPE_JA[x.p.type] || ''}${x.scope ? '・' + x.scope : ''}${x.g != null && !byGrowth ? ' ・ 前年同期比 ' + fmtChange(m, x.g) : ''}` })
  const vals = list.map((x) => x.v).sort((a, b) => a - b)
  const median = vals.length ? vals[Math.floor((vals.length - 1) / 2)] : null
  let n = 30
  const draw = () => {
    resultsEl.querySelector('.rank-bars').innerHTML = barChart(list.slice(0, n).map(item), { onClick: true })
    resultsEl.querySelectorAll('.rank-bars button[data-corp]').forEach((b) => b.addEventListener('click', () => { const r = rows[byCorp.get(b.dataset.corp)]; if (r) { qInput.value = r.name; search(r.name) } }))
    resultsEl.querySelector('.rank-more').hidden = n >= list.length
  }
  resultsEl.innerHTML = `<article class="answer">
    <p class="eyebrow">ランキング</p>
    <h2>${esc(title)} <span class="meta">${esc(label)}・${esc(how)}</span></h2>
    <p class="meta understood">こう読みました: ${esc(describe(onto, P))}</p>
    <div class="kpi-row">
      <div class="kpi"><span>対象</span><b>${list.length}<small>社</small></b><em>EDINETの業種が建設業の上場企業</em></div>
      ${list[0] ? `<div class="kpi"><span>1位</span><b class="small">${esc(short(list[0].r))}</b><em>${esc(item(list[0], 0).text)}</em></div>` : ''}
      ${median != null ? `<div class="kpi"><span>中央値</span><b>${esc(fmtValue(m, median))}</b></div>` : ''}
    </div>
    <div class="rank-bars"></div>
    <button type="button" class="link rank-more">全${list.length}社を見る</button>
    <p class="meta">${esc(defNote)}${isOrder ? '大手の多くが単体しか公表しないため、提出会社だけの数字（単体）で並べています。単体の無い会社はグループ全体の数字で、「（連結）」と付けています。' : ''}出典: EDINET（有価証券報告書・半期報告書、連結。平均年収・平均年齢・勤続年数は単体）。会社名を押すと詳細。業界で絞るには「ゼネコンの${esc(name)}」のように聞いてください。${odd.length ? `<br>元データの値が不自然な${odd.length}社（${odd.map((x) => esc(short(x.r))).join('、')}）は順位から外しています。` : ''}</p>
  </article>`
  resultsEl.querySelector('.rank-more').addEventListener('click', () => { n = list.length; draw() })
  draw()
  // 次に知りたいこと: 1位の会社、伸びが最大の会社、上位に多い業界区分・都道府県、別の指標
  {
    const top = list.slice(0, 30), items = []
    if (list[0]) items.push({ q: `${qName(list[0].r)}の${name}`, why: `1位（${item(list[0], 0).text}）。推移を見る` })
    const riser = !byGrowth && top.filter((x) => x.g != null).sort((a, b) => b.g - a.g)[0]
    if (riser && riser !== list[0]) items.push({ q: `${qName(riser.r)}の決算`, why: `上位30社で前年からの伸びが最大（${fmtChange(m, riser.g)}）` })
    const catCount = onto.data.categories.map((c) => [c, top.filter((x) => c.members.includes(x.r.corp_no)).length]).filter((x) => x[1] >= 2).sort((a, b) => b[1] - a[1])
    for (const [c, k] of catCount.slice(0, 2)) items.push({ q: `${c.aliases[0]}の${name}`, why: `上位30社に${k}社。この業界だけで並べる` })
    if (!P.prefSet) {
      const pc = {}; for (const x of top) pc[x.r.pref_name] = (pc[x.r.pref_name] || 0) + 1
      const [pref, k] = Object.entries(pc).filter(([p]) => p && p !== '東京都').sort((a, b) => b[1] - a[1])[0] || []
      if (pref && k >= 2) items.push({ q: `${pref}の${name}`, why: `東京以外では${pref}が最多（上位30社に${k}社）` })
    }
    const other = ['operating_margin', 'avg_salary', 'revenue'].find((x) => x !== m)
    items.push({ q: `${region ? region + 'の' : ''}${metricName(onto, other)}ランキング`, why: '同じ149社を別の指標で並べる' })
    const nb = nextBox(items)
    if (nb) resultsEl.append(nb)
  }
  const ctx = [`検索窓の解釈: ${describe(onto, P)}`, `${title}（${label}・${how}・対象${list.length}社）`, ...list.slice(0, 30).map((x, i) => `${i + 1}位 ${short(x.r)} ${fmtValue(m, x.v)}${x.g != null ? '（前年同期比 ' + fmtChange(m, x.g) + '）' : ''}`)].join('\n')
  resultsEl.append(aiBox(qInput.value, ctx, false))
}

// 「プレスリリース」「ニュースリリース」「お知らせ」など、その会社の発表そのものを聞く語
const PRESS_WORDS = /プレスリリース|ニュースリリース|リリース|プレス|発表|お知らせ|press|release/i
let pressSites = null  // data/press_sites.json: corp_no -> { name, url, enabled, note, prtimes }
const loadPressSites = () => (pressSites ??= readJson('press_sites.json').then((j) => j || {}))

function showCompanyTopic(idx, topic, others) {
  const r = rows[idx]
  hits = [idx]
  statusEl.textContent = `${r.name} × 「${topic}」`
  resultsEl.innerHTML = ''
  // 質問の目的（役員・関係会社・セグメント・沿革・許可・プレスリリース・ニュース・決算）に当たるタブを開いた企業カードを出す
  if (!topic) {
    statusEl.textContent = r.name
    resultsEl.appendChild(resultItem(r, { open: true }))
    resultsEl.insertAdjacentHTML('beforeend', `<p class="meta others"><button type="button" class="link plain">「${esc(qInput.value)}」を含む社名をすべて探す</button></p>`)
    resultsEl.querySelector('.plain').addEventListener('click', () => search(qInput.value, false, true))
    detailIndex('financials_construction.parquet').then((fin) => resultsEl.append(aiBox(qInput.value, [companyText(r), finText(r.name, fin?.get(r.corp_no) || [])].join('\n'), false)))
    return
  }
  const P = onto ? parse(onto, topic) : null
  const justOrders = /^受注(状況|実績|推移)?$/.test(topic.replace(/[のは\s]/g, ''))   // 「鹿島建設の受注」
  const focus = justOrders ? 'orders' : P ? ['keishin', 'awards', 'subsidy', 'procurement', 'certifications', 'patents', 'workplace', 'sanctions', 'holders', 'crossholdings',
    'officer_changes', 'officers', 'affiliates', 'segments', 'history', 'license', 'projects', 'press', 'news'].find((i) => P.intents.includes(i))
    || (P.metrics.some((m) => ORDER_METRICS.has(m.id)) ? 'orders' : P.intents.includes('financials') ? 'financials' : null) : null
  const asked = P?.metrics.find((m) => m.available !== false)?.id || (justOrders ? 'orders' : null)
  if (focus || (PRESS_WORDS.test(topic) && topic.replace(PRESS_WORDS, '').replace(/[のをが\s一覧最新]/g, '') === '')) {
    const item = resultItem(r, { focus: focus || 'press', open: true, metric: asked })
    resultsEl.appendChild(item)
    if (others) resultsEl.insertAdjacentHTML('beforeend', `<p class="meta">同じ名前の会社が他に${others}社あります。違う会社なら社名と所在地で検索してください。</p>`)
    detailIndex('financials_construction.parquet').then((fin) => {
      resultsEl.append(aiBox(qInput.value, [companyText(r), finText(r.name, fin?.get(r.corp_no) || [])].join('\n'), true))
    })
    return
  }
  const q = `${r.name.replace(CORP_WORDS, '')} ${topic}`
  const box = document.createElement('article')
  box.className = 'answer'
  box.innerHTML = `<p class="eyebrow">外部で調べる</p><h2>${esc(r.name)}の「${esc(topic)}」</h2>

    <p class="topic-links">
      <a href="https://www.google.com/search?q=${encodeURIComponent(q)}" target="_blank" rel="noopener">Web検索</a>
      <a href="https://news.google.com/search?q=${encodeURIComponent(q)}&hl=ja&gl=JP&ceid=JP:ja" target="_blank" rel="noopener">ニュース</a>
      <a href="https://prtimes.jp/main/action.php?run=html&page=searchkey&search_word=${encodeURIComponent(r.name + ' ' + topic)}" target="_blank" rel="noopener">プレスリリース</a>
      <a href="https://www.google.com/search?q=${encodeURIComponent(q + ' 統合報告書 OR 有価証券報告書 filetype:pdf')}" target="_blank" rel="noopener">IR資料</a>
    </p>
    <p class="meta"><button type="button" class="link plain">「${esc(qInput.value)}」を社名で探す</button></p>
    ${others ? `<p class="meta">同じ名前の会社が他に${others}社あります。違う会社なら社名と所在地で検索してください。</p>` : ''}`
  resultsEl.appendChild(box)
  detailIndex('financials_construction.parquet').then((fin) => {
    const ctx = [companyText(r), finText(r.name, fin?.get(r.corp_no) || [])].join('\n')
    box.after(aiBox(qInput.value, ctx, true))
  })
  box.querySelector('.plain').addEventListener('click', () => search(qInput.value, false, true))
  const item = resultItem(r, { open: true })
  resultsEl.insertBefore(item, box)
}

function renderMore() {
  const frag = document.createDocumentFragment()
  for (const i of hits.slice(shown, shown + PAGE)) frag.appendChild(resultItem(rows[i]))
  resultsEl.appendChild(frag)
  shown = Math.min(shown + PAGE, hits.length)
  moreBtn.hidden = shown >= hits.length
  if ((hits.length === 1 || openFirst) && shown <= PAGE && !resultsEl.querySelector('.result.open')) {
    const first = resultsEl.querySelector('.result')
    if (first) { first.querySelector('h2 button').click(); if (hits.length > 1) first.insertAdjacentHTML('afterend', `<p class="meta others">ほかの候補 ${(hits.length - 1).toLocaleString()}件</p>`) }
  }
}
let openFirst = false

// ---------- 表示 ----------
const esc = (s) => String(s ?? '').replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]))
const fmtDate = (d) => d instanceof Date ? d.toISOString().slice(0, 10) : (d ?? '')

function resultItem(r, { focus = null, open = false, metric = null } = {}) {
  const el = document.createElement('article')
  el.className = 'result'
  el._focus = focus
  el._metric = metric
  const chips = []
  if (r.sec_code) chips.push(`<span class="chip strong">上場 ${esc(r.sec_code)}</span>`)
  if ((r.segments || '').includes('listed_construction')) chips.push('<span class="chip">EDINET業種: 建設業</span>')
  chips.push(r.kyoka_trades ? `<span class="chip">建設業許可あり${r.kyoka_tokutei ? '（特定）' : ''}</span>` : r.official ? '' : '<span class="chip">建設関連（社名から推定）</span>')
  el.innerHTML = `
    <h2><button type="button">${esc(r.name)}</button></h2>
    <div class="meta">${chips.join('')} ${late('addr', r)}<br>法人番号 ${esc(r.corp_no)}${late('furigana', r)}</div>
    <div class="detail" hidden></div>`
  el.querySelector('h2 button').addEventListener('click', () => toggleDetail(el, r))
  if (open) { el._main = true; queueMicrotask(() => toggleDetail(el, r)) }
  return el
}

async function toggleDetail(el, r) {
  const box = el.querySelector('.detail')
  if (!box.hidden) { box.hidden = true; el.classList.remove('open'); return }
  box.hidden = false
  el.classList.add('open')
  if (box.dataset.done) return
  box.dataset.done = '1'
  const addr = `${r.pref_name || ''}${r.city_name || ''}${r.street || ''}`
  const links = [
    [`https://www.houjin-bangou.nta.go.jp/henkorireki-johoto.html?selHouzinNo=${r.corp_no}`, '国税庁 法人番号'],
    [`https://info.gbiz.go.jp/hojin/ichiran?hojinBango=${r.corp_no}`, 'gBizINFO'],
    [`https://www.google.com/maps/search/${encodeURIComponent(addr)}`, '地図'],
    [`https://www.google.com/search?q=${encodeURIComponent(r.name + ' ' + (r.city_name || ''))}`, 'Web検索'],
  ]
  if (r.sec_code) links.push([`https://kabutan.jp/stock/?code=${r.sec_code}`, '株価'])
  box.innerHTML = `
    <div class="co-top"></div>
    <p class="pills">${WL.watchButton({ type: 'company', corp_no: r.corp_no, name: qName(r) })}${links.map(([u, t]) => `<a href="${esc(u)}" target="_blank" rel="noopener">${t}</a>`).join('')}</p>
    <div class="sections"><p class="meta">読み込み中…</p></div>`
  // その会社のデータがあるものだけタブにする
  const found = []
  const lists = await Promise.all(DETAIL_SOURCES.map((src) => detailOf(src.file, r.corp_no)))
  DETAIL_SOURCES.forEach((src, i) => { if (lists[i]?.length) found.push({ src, list: lists[i] }) })
  const fin = found.find((x) => x.src.id === 'financials')?.list
  const orders = found.find((x) => x.src.id === 'orders')?.list
  box.querySelector('.co-top').innerHTML = (fin ? companyKpis([...fin, ...asMetrics(orders, fin)], el._metric) : '') + `<dl>
      <dt>法人種別</dt><dd>${esc(KIND[r.kind] || r.kind || '')}</dd>
      <dt>法人番号指定日</dt><dd>${late('assigned', r)}</dd>
      ${groupRow(r)}
      ${r.capital_thousand_yen ? `<dt>資本金</dt><dd>${esc(fmtCapital(r.capital_thousand_yen))}</dd>` : ''}
      ${profileRows(found.find((x) => x.src.id === 'workplace')?.list[0])}
      ${r.kyoka_trades ? `<dt>許可業種</dt><dd class="kyoka">${r.kyoka_trades.split(',').filter(Boolean).map((t) => `<span class="chip${/特$/.test(t) ? ' strong' : ''}">${esc(tradeShort(t.replace(/特$/, '')))}</span>`).join('')}</dd>` : ''}
    </dl>`
  WL.bindWatchButtons(box)
  const sections = box.querySelector('.sections')
  // 会社カードを開いた時点でプレスリリースが無ければ、理由と公式ページを出すタブを足す（「〇〇のプレスリリース」で聞かれたとき）
  if (el._focus === 'press' && !found.some((x) => x.src.id === 'press')) found.push({ src: DETAIL_SOURCES.find((s) => s.id === 'press'), list: [] })
  if (!found.length) { sections.innerHTML = '<p class="meta">このDBにある詳しいデータはまだありません（決算・許可・有報・ニュースは上場企業や許可業者から順に入っています）。</p>'; return }
  const start = found.find((x) => x.src.id === el._focus) || found[0]
  sections.innerHTML = `<div class="tabs" role="tablist">${found.map((x, i) => `<button type="button" role="tab" data-i="${i}" aria-selected="${x === start}">${esc(x.src.tab || x.src.title)}${x.list.length > 1 && !['financials', 'orders', 'segments', 'quarterly', 'forecast'].includes(x.src.id) ? `<small>${x.list.length > 999 ? '999+' : x.list.length}</small>` : ''}</button>`).join('')}</div>
    <div class="tab-panel" role="tabpanel"></div>`
  const panel = sections.querySelector('.tab-panel')
  const show = async (x) => {
    sections.querySelectorAll('[role=tab]').forEach((b) => b.setAttribute('aria-selected', String(found[b.dataset.i] === x)))
    panel.innerHTML = `<h3>${esc(x.src.title)}</h3>` + (x.src.id === 'press' ? await pressPanel(r, x.list) : x.src.render(x.list, r, found))
    panel.querySelector('.gshow')?.addEventListener('click', (e) => { graphLens = new Set(LENSES.deals.kinds); graphExtra = new Set(); showGraph(['c:' + e.currentTarget.dataset.corp], true); scrollTo({ top: 0 }) })
    panel.querySelectorAll('.line-chart[data-seg]').forEach((lc) => lineChart(lc, JSON.parse(lc.dataset.seg).series, JSON.parse(lc.dataset.seg).xs, { fmt: (v) => fmtValue('revenue', v), height: 200 }))
  }
  sections.querySelectorAll('[role=tab]').forEach((b) => b.addEventListener('click', () => show(found[b.dataset.i])))
  show(start)
  // 次に知りたいこと（質問の答えとして開いた企業カードだけ）: 役員の出入り、関係会社、最大セグメント、最近の発表、年収、同業比較、同じ地域の同業
  if (el._main && onto) {
    const get = (id) => found.find((x) => x.src.id === id)?.list || []
    const name = qName(r), items = []
    const oc = get('officer_changes'), ocP = oc.map((x) => x.period).sort().at(-1)
    if (ocP) { const xs = oc.filter((x) => x.period === ocP), n = (k) => xs.filter((x) => x.change === k).length; items.push({ id: 'officer_changes', q: `${name}の役員の変遷`, why: `${ocP}期に新任${n('新任')}人・退任${n('退任')}人` }) }
    const af = get('affiliates'), afNow = af.filter((x) => x.change === '現在'), afP = af.filter((x) => x.change === '加わった').map((x) => x.period).sort().at(-1)
    if (afNow.length) items.push({ id: 'affiliates', q: `${name}の子会社`, why: `関係会社${afNow.length}社${afP ? `（${afP}期に${af.filter((x) => x.change === '加わった' && x.period === afP).length}社加わった）` : ''}` })
    const sg = get('segments'), sgP = sg.map((x) => x.period).sort().at(-1), sgTop = sg.filter((x) => x.period === sgP && x.revenue != null).sort((a, b) => Number(b.revenue) - Number(a.revenue))[0]
    if (sgTop) items.push({ id: 'segments', q: `${name} セグメント推移`, why: `最大の事業は${sgTop.segment}（${fmtValue('revenue', Number(sgTop.revenue))}）` })
    const pr = get('press'), since = new Date(Date.now() - 30 * 864e5).toISOString().slice(0, 10), prN = pr.filter((x) => fmtDate(x.occurred_on) >= since).length
    if (pr.length) items.push({ id: 'press', q: `${name}のプレスリリース`, why: prN ? `直近30日に${prN}件の発表` : `発表${pr.length}件` })
    const sal = fin && fin.filter((x) => x.metric === 'avg_salary').sort((a, b) => fmtDate(a.period_end).localeCompare(fmtDate(b.period_end))).at(-1)
    if (sal && el._metric !== 'avg_salary') items.push({ q: `${name}の年収`, why: `平均年収 ${fmtValue('avg_salary', sal.value)}。推移を見る` })
    const cat = onto.data.categories.find((c) => c.members.includes(r.corp_no))
    if (cat) items.push({ q: `${cat.aliases[0]}の比較`, why: `同業${cat.members.length}社と決算を比べる` })
    if (!fin && r.kyoka_trades && r.pref_name && r.kyoka_trades.split(',').length <= 5) {
      const t = onto.data.trades.find((x) => x.abbr === r.kyoka_trades.split(',')[0].replace(/特$/, ''))
      if (t) items.push({ q: `${r.pref_name}の${t.words[0]}`, why: `同じ${r.pref_name}で${t.name}の許可を持つ会社` })
    }
    const nb = nextBox(items.filter((x) => x.id !== start.src.id))
    if (nb) el.after(nb)
  }
}

// 企業カードの「グループ」: 親会社（有報の関係会社と辞書）と、法人番号まで結べた子会社の数
function groupRow(r) {
  // 新しい有報の分を先に（上場をやめた会社は古い有報の親会社欄が残るため）。法人番号まで結べたものを優先
  const ps = (rel.parents.get(r.corp_no) || []).filter((l) => /親会社|連結子会社|非連結子会社/.test(l.category || ''))
    .sort((a, b) => (b.parent ? 1 : 0) - (a.parent ? 1 : 0) || String(b.period || '').localeCompare(String(a.period || '')))
  const kids = (rel.children.get(r.corp_no) || []).filter((l) => l.child && /子会社/.test(l.category || ''))
  if (!ps.length && !kids.length) return ''
  const parent = ps[0] ? (ps[0].parent ? corpButton(ps[0].parent) : esc(ps[0].parent_name || '')) + (ps[0].ratio != null ? `（議決権 ${esc(ps[0].ratio)}%）` : '') : ''
  return `<dt>グループ</dt><dd>${parent ? '親会社: ' + parent : ''}${parent && kids.length ? ' ・ ' : ''}${kids.length ? `子会社 ${kids.length}社（法人番号で結べた会社）` : ''}</dd>`
}

const tradeShort = (abbr) => { const t = onto?.data.trades.find((x) => x.abbr === abbr); return t ? t.name.replace(/工事業$|業$/, '') : abbr }
const fmtCapital = (k) => { const v = Number(k) * 1000; return v >= 1e8 ? (v / 1e8).toLocaleString(undefined, { maximumFractionDigits: 1 }) + '億円' : Math.round(v / 1e4).toLocaleString() + '万円' }

// 企業カードの上段: 最新の通期の主要指標と、売上高・営業利益の推移
function companyKpis(list, asked = null) {
  const periods = [...new Set(list.map((x) => fmtDate(x.period_end)))].sort()
  const v = (m, p) => list.find((x) => x.metric === m && fmtDate(x.period_end) === p)?.value
  const p = periods.at(-1), pp = periods.at(-2)
  if (!p) return ''
  // 質問で聞かれた指標（例: 鹿島の年収）は、いちばん上に答えとして出す
  let answerHtml = ''
  if (asked) {
    const mv = (d) => metricValue((m) => v(m, d), asked)
    const withData = periods.filter((d) => mv(d) != null).slice(-10)
    const d = withData.at(-1), d0 = withData.at(-2)
    if (d) {
      const g = metricChange(asked, mv(d), d0 ? mv(d0) : null)
      const baseM = DERIVED[asked], bv = baseM ? v(baseM, d) : null, bg = baseM && d0 ? yoy(bv, v(baseM, d0)) : null
      answerHtml = `<div class="asked"><div><span>${esc(rateTitle(asked, metricName(onto, asked)))}</span><b>${esc(fmtValue(asked, mv(d)))}</b>
          <em>${d.slice(0, 7)}期${scopeAt(list, asked, d) ? `・${scopeAt(list, asked, d)}` : ''}${g != null ? ` ・ 前期${RATE.has(asked) ? 'との差' : '比'} <span class="${g >= 0 ? 'up' : 'down'}">${fmtChange(asked, g)}</span>` : ''}</em>
          ${bv != null ? `<em>${esc(AMOUNT_NAME[baseM])} ${esc(fmtValue(baseM, bv))}${bg != null ? `（前期比 ${fmtYoy(bg)}）` : ''} ÷ 売上高 ${esc(fmtValue('revenue', v('revenue', d)))}</em>` : ''}</div>
        ${columnChart(withData.map((x) => ({ label: x.slice(2, 4) + '/' + x.slice(5, 7), value: mv(x) })), { fmt: (x) => fmtValue(asked, x), height: 84, color: SERIES[2] })}</div>`
    }
  }
  const rev = v('revenue', p), gp = v('gross_profit', p), op = v('operating_income', p), ni = v('net_income', p)
  const rateOf = (label, x) => rev && x != null ? `${label} ${(x / rev * 100).toFixed(1)}%` : ''
  const both = (...xs) => xs.filter(Boolean).join('<br>')
  const kpi = (label, value, sub = '') => value ? `<div class="kpi"><span>${label}</span><b>${value}</b>${sub ? `<em>${sub}</em>` : ''}</div>` : ''
  const growth = (m) => { const g = yoy(v(m, p), v(m, pp)); return g == null ? '' : `前期比 ${fmtYoy(g)}` }
  const last = periods.slice(-10)
  return `${answerHtml}<div class="kpi-row">
      ${kpi('売上高', fmtValue('revenue', rev), growth('revenue'))}
      ${kpi('粗利（売上総利益）', fmtValue('gross_profit', gp), both(growth('gross_profit'), rateOf('粗利率', gp)))}
      ${kpi('営業利益', fmtValue('operating_income', op), both(growth('operating_income'), rateOf('営業利益率', op)))}
      ${kpi('純利益', fmtValue('net_income', ni), growth('net_income'))}
      ${kpi('受注高', fmtValue('orders', v('orders', p)), both(growth('orders'), scopeAt(list, 'orders', p)))}
      ${kpi('自己資本比率', fmtValue('equity_ratio', v('equity_ratio', p)))}
      ${kpi('従業員', fmtValue('employees', v('employees', p)))}
    </div>
    <p class="meta kpi-note">${p.slice(0, 7)}期（通期・連結、EDINET）</p>
    <div class="viz-grid">
      ${columnChart(last.map((d) => ({ label: d.slice(2, 4) + '/' + d.slice(5, 7), value: v('revenue', d) })), { title: '売上高の推移', fmt: (x) => fmtValue('revenue', x) })}
      ${columnChart(last.map((d) => ({ label: d.slice(2, 4) + '/' + d.slice(5, 7), value: v('operating_income', d) })), { title: '営業利益の推移', fmt: (x) => fmtValue('operating_income', x), color: SERIES[1] })}
    </div>`
}

// 1社ぶんの行。大きい表（許可・特許など）は法人番号の下2桁で分けたファイルだけを読む。全部を読み終えていればそれを使う
async function detailOf(file, corp) {
  const url = detailCache.has(file) ? null : shardOf(file, corp)
  if (!url) return (await detailIndex(file))?.get(corp)
  if (!shardCache.has(url)) shardCache.set(url, fetch(url).then(async (res) => {
    if (!res.ok) throw new Error(`${url}: ${res.status}`)
    return parquetReadObjects({ file: await res.arrayBuffer(), compressors })
  }).catch((e) => { console.warn(e); return null }))
  const list = await shardCache.get(url)
  return list ? list.filter((x) => x.corp_no === corp) : (await detailIndex(file))?.get(corp)
}
const shardCache = new Map()

async function detailIndex(file) {
  if (!detailCache.has(file)) {
    detailCache.set(file, (file === '@tenders' ? loadTenders() : readParquet(file)).then((list) => {
      const m = new Map()
      const key = file === '@tenders' ? 'winner_corp_no' : 'corp_no'
      for (const x of list) { if (!x[key]) continue; if (!m.has(x[key])) m.set(x[key], []); m.get(x[key]).push(x) }
      return m
    }).catch(() => null))
  }
  return detailCache.get(file)
}

function fmtValue(metric, v) {
  if (v == null) return ''
  if (RATE.has(metric)) return (v * 100).toFixed(1) + '%'
  if (metric === 'avg_tenure') return v.toFixed(1) + '年'
  if (metric === 'eps' || metric === 'dps') return v.toLocaleString(undefined, { maximumFractionDigits: 2 }) + '円'
  if (metric === 'employees') return v.toLocaleString() + '人'
  if (metric === 'avg_salary') return Math.round(v / 1e4).toLocaleString() + '万円'
  if (metric === 'avg_age') return v.toFixed(1) + '歳'
  // 金額: 1兆円以上は「3兆673億」、それ未満は「1,234.5億」
  const oku = v / 1e8
  if (Math.abs(oku) >= 10000) { const s = oku < 0 ? '-' : '', a = Math.round(Math.abs(oku)); return `${s}${Math.floor(a / 10000)}兆${a % 10000 ? (a % 10000).toLocaleString() + '億' : ''}` }
  return oku.toLocaleString(undefined, { maximumFractionDigits: 1 }) + '億'
}
// 割合の指標（前年との比較は「ポイント差」で見る）と、ほかの指標から計算する指標
const RATE = new Set(['equity_ratio', 'roe', 'gross_margin', 'operating_margin', 'female_mgr', 'male_leave'])
const DERIVED = { operating_margin: 'operating_income', gross_margin: 'gross_profit' }
// 率は「何÷何」かを必ず添える（原価率などと読み違えないように）。金額の短い名前も
const RATE_DEF = { gross_margin: '粗利 ÷ 売上高', operating_margin: '営業利益 ÷ 売上高', equity_ratio: '自己資本 ÷ 総資産', roe: '純利益 ÷ 自己資本' }
const AMOUNT_NAME = { gross_profit: '粗利（売上総利益）', operating_income: '営業利益' }
const rateTitle = (m, name) => RATE_DEF[m] ? `${name}（${RATE_DEF[m]}）` : name
// get(metric) で値を取る関数から、計算する指標も含めて値を出す
function metricValue(get, m) {
  if (DERIVED[m]) { const r = get('revenue'), o = get(DERIVED[m]); return r && o != null ? o / r : null }
  return get(m) ?? null
}
const metricChange = (m, a, b) => a == null || b == null ? null : RATE.has(m) ? a - b : yoy(a, b)
const fmtChange = (m, g) => g == null ? '' : RATE.has(m) ? `${g >= 0 ? '+' : ''}${(g * 100).toFixed(1)}pt` : `${g >= 0 ? '+' : ''}${(g * 100).toFixed(1)}%`

function renderFinancials(list) {
  const periods = [...new Set(list.map((x) => fmtDate(x.period_end)))].sort().reverse().slice(0, 6)
  const val = new Map(list.map((x) => [x.metric + '|' + fmtDate(x.period_end), x.value]))
  for (const p of periods) { const g = val.get('gross_profit|' + p), r = val.get('revenue|' + p); if (g != null && r) val.set('gross_margin|' + p, g / r); const o = val.get('operating_income|' + p); if (o != null && r) val.set('operating_margin|' + p, o / r) }
  const metrics = METRICS.filter(([m]) => periods.some((p) => val.has(m + '|' + p)))
  return `<div class="table-wrap"><table><thead><tr><th></th>${periods.map((p) => `<th>${p.slice(0, 7)}</th>`).join('')}</tr></thead><tbody>
    ${metrics.map(([m, label]) => `<tr><td>${label}</td>${periods.map((p) => `<td>${fmtValue(m, val.get(m + '|' + p))}</td>`).join('')}</tr>`).join('')}
  </tbody></table></div>`
}

// 四半期・中間期: 新しい8期を列に。前年同期（同じ種類で1年前）との比較も
function renderQuarterly(list) {
  const key = (x) => fmtDate(x.period_end) + '|' + x.period_type
  const val = new Map(list.map((x) => [x.metric + '|' + key(x), x.value]))
  const periods = [...new Set(list.filter((x) => TYPE_JA[x.period_type] && x.period_type !== 'P7').map(key))].sort().reverse().slice(0, 8)
  const prevOf = (k) => { const [d, t] = k.split('|'); const y = new Date(d); return [...new Set(list.map(key))].find((p) => { const [d2, t2] = p.split('|'); const days = (y - new Date(d2)) / 864e5; return t2 === t && days >= 325 && days <= 405 }) }
  const src = new Map(list.map((x) => [key(x), String(x.doc_id || '').startsWith('TSE') ? '短信' : '有報等']))
  const rowsM = [['revenue', '売上高'], ['operating_income', '営業利益'], ['ordinary_income', '経常利益'], ['net_income', '純利益'], ['total_assets', '総資産'], ['equity_ratio', '自己資本比率']]
    .filter(([m]) => periods.some((p) => val.has(m + '|' + p)))
  const yoyRow = (m) => `<tr><td class="meta">　前年同期比</td>${periods.map((p) => { const q = prevOf(p); return `<td>${q ? fmtYoy(yoy(val.get(m + '|' + p), val.get(m + '|' + q))) : ''}</td>` }).join('')}</tr>`
  return `<div class="table-wrap"><table><thead><tr><th></th>${periods.map((p) => { const [d, t] = p.split('|'); return `<th>${d.slice(0, 7)}<br><span class="meta">${TYPE_JA[t]}・${src.get(p)}</span></th>` }).join('')}</tr></thead><tbody>
    ${rowsM.map(([m, label]) => `<tr><td>${label}</td>${periods.map((p) => `<td>${fmtValue(m, val.get(m + '|' + p))}</td>`).join('')}</tr>${['revenue', 'operating_income', 'net_income'].includes(m) ? yoyRow(m) : ''}`).join('')}
  </tbody></table></div><p class="meta">期首からの累計（第3四半期＝9か月分）。2024年4月から四半期報告書がなくなったため、第1・第3四半期は決算短信の数字です（東証 上場会社情報サービス）。</p>`
}

// 業績予想: 決算期ごとに、発表のたびの予想（変わったところに↑↓）
function renderForecast(list) {
  const fys = [...new Set(list.map((x) => fmtDate(x.fy_end)))].sort().reverse().slice(0, 3)
  const MS = [['revenue', '売上高'], ['operating_income', '営業利益'], ['ordinary_income', '経常利益'], ['net_income', '純利益'], ['dps', '年間配当']]
  return fys.map((fy, i) => {
    const xs = list.filter((x) => fmtDate(x.fy_end) === fy)
    const ann = [...new Set(xs.map((x) => fmtDate(x.announced_on)))].sort().reverse()
    const ms = MS.filter(([m]) => xs.some((x) => x.metric === m))
    const cell = (d, m) => {
      const x = xs.find((y) => fmtDate(y.announced_on) === d && y.metric === m)
      if (!x) return '<td></td>'
      const ch = x.prev_value != null && x.prev_value !== x.value ? (x.value > x.prev_value ? ' <span class="up">↑</span>' : ' <span class="down">↓</span>') : ''
      return `<td>${fmtValue(m, x.value)}${ch}</td>`
    }
    const link = (d) => { const x = xs.find((y) => fmtDate(y.announced_on) === d); return x?.pdf_url ? `<a href="${esc(x.pdf_url)}" target="_blank" rel="noopener">${esc(x.kind === 'forecast_revision' ? '予想の修正' : '決算短信')}</a>` : '' }
    return `<details class="period"${i === 0 ? ' open' : ''}><summary><b>${esc(fy.slice(0, 7))}期の予想</b> <span class="meta">発表 ${ann.length}回</span></summary>
      <div class="table-wrap"><table><thead><tr><th>発表日</th>${ms.map(([, l]) => `<th>${l}</th>`).join('')}<th>出典</th></tr></thead><tbody>
      ${ann.map((d) => `<tr><td>${esc(d)}</td>${ms.map(([m]) => cell(d, m)).join('')}<td>${link(d)}</td></tr>`).join('')}
      </tbody></table></div></details>`
  }).join('') + '<p class="meta">決算短信と「業績予想の修正に関するお知らせ」の通期予想（東証 上場会社情報サービス）。↑↓は前の発表からの変化。</p>'
}

function renderTable(list) {
  const cols = Object.keys(list[0]).filter((c) => !HIDDEN.has(c))
  const cell = (c, v) => c === 'url' && v ? `<a href="${esc(v)}" target="_blank" rel="noopener">開く</a>` : esc(fmtDate(v))
  return `<div class="table-wrap"><table><thead><tr>${cols.map((c) => `<th>${esc(LABELS[c] || c)}</th>`).join('')}</tr></thead><tbody>
    ${list.slice(0, 100).map((x) => `<tr>${cols.map((c) => `<td>${cell(c, x[c])}</td>`).join('')}</tr>`).join('')}
  </tbody></table></div>`
}

// 日付つきの見出し（ニュース・プレスリリース）を月ごとのタイムラインに
function timeline(items) {
  let month = ''
  const out = []
  for (const x of items) {
    const m = String(x.date || '').slice(0, 7)
    if (m !== month) { if (month) out.push('</ol>'); month = m; out.push(`<h4 class="tl-month">${esc(m.replace('-', '年'))}月</h4><ol class="timeline">`) }
    out.push(`<li><time>${esc(String(x.date || '').slice(5, 10).replace('-', '/'))}</time><div><a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a>
      <span class="meta">${esc(x.src || '')}</span>${(x.chips || []).map((c) => `<span class="chip">${esc(c)}</span>`).join('')}</div></li>`)
  }
  if (month) out.push('</ol>')
  return `<div class="tl">${out.join('')}</div>`
}

function renderDated(list) {
  const xs = list.slice().sort((a, b) => fmtDate(b.occurred_on).localeCompare(fmtDate(a.occurred_on)))
  return timeline(xs.slice(0, 100).map((x) => ({ date: fmtDate(x.occurred_on), title: x.title, url: x.url, src: x.publisher, chips: x.event_type && x.event_type !== 'プレスリリース' ? [x.event_type] : [] }))) +
    (xs.length > 100 ? `<p class="meta">新しい100件を表示（全${xs.length}件）</p>` : '')
}

// 役員の変遷: 期ごとに 新任・退任・役職変更
function renderOfficerChanges(list) {
  const periods = [...new Set(list.map((x) => x.period))].sort().reverse()
  const KIND_CLS = { 新任: 'in', 退任: 'out', 役職変更: 'move' }
  return periods.map((p) => {
    const xs = list.filter((x) => x.period === p).sort((a, b) => ['新任', '退任', '役職変更'].indexOf(a.change) - ['新任', '退任', '役職変更'].indexOf(b.change))
    const n = (k) => xs.filter((x) => x.change === k).length
    return `<details class="period"${p === periods[0] ? ' open' : ''}><summary><b>${esc(p)}期</b>
        <span class="badge in">新任 ${n('新任')}</span><span class="badge out">退任 ${n('退任')}</span><span class="badge move">役職変更 ${n('役職変更')}</span></summary>
      <ul class="changes">${xs.map((x) => `<li><span class="badge ${KIND_CLS[x.change] || ''}">${esc(x.change)}</span><b>${esc(x.name)}</b>
        <span class="meta">${x.change === '役職変更' ? `${esc(x.title_before)} → ${esc(x.title_after)}` : esc(x.title_after || x.title_before || '')}</span></li>`).join('')}</ul></details>`
  }).join('') + '<p class="meta">有報の「役員の状況」を前の期と比べたものです。</p>'
}

// 関係会社の名前: 法人番号まで結べた会社はその会社の検索へ
function affiliateCell(x) {
  const l = (rel.children.get(x.corp_no) || []).find((y) => y.child_name === x.name && y.child) || (rel.parents.get(x.corp_no) || []).find((y) => y.parent_name === x.name && y.parent)
  const c = l && (l.child_name === x.name ? l.child : l.parent)
  return c && byCorp.has(c) ? corpButton(c, x.name) : esc(x.name)
}

// 関係会社: 現在の一覧（区分ごと）と、期ごとに加わった・外れた会社
function renderAffiliates(list) {
  const now = list.filter((x) => x.change === '現在')
  const cats = [...new Set(now.map((x) => x.category || 'その他'))]
  const moves = list.filter((x) => x.change !== '現在')
  const periods = [...new Set(moves.map((x) => x.period))].sort().reverse()
  return `${now.length ? `<p class="meta">${esc(now[0].period)}期の有報: ${cats.map((c) => `${esc(c)} ${now.filter((x) => (x.category || 'その他') === c).length}社`).join('・')}</p>
    <div class="table-wrap"><table class="text"><thead><tr><th>会社名</th><th>区分</th><th>議決権</th></tr></thead><tbody>
    ${now.slice(0, 200).map((x) => `<tr><td>${affiliateCell(x)}</td><td>${esc(x.category || '')}</td><td>${x.ratio != null ? esc(x.ratio) + '%' : ''}</td></tr>`).join('')}</tbody></table></div>` : ''}
    ${periods.length ? `<h4 class="sub">出入り</h4>` + periods.slice(0, 8).map((p) => {
      const xs = moves.filter((x) => x.period === p)
      return `<details class="period"${p === periods[0] ? ' open' : ''}><summary><b>${esc(p)}期</b><span class="badge in">加わった ${xs.filter((x) => x.change === '加わった').length}</span><span class="badge out">外れた ${xs.filter((x) => x.change === '外れた').length}</span></summary>
        <ul class="changes">${xs.map((x) => `<li><span class="badge ${x.change === '加わった' ? 'in' : 'out'}">${esc(x.change)}</span>${esc(x.name)} <span class="meta">${esc(x.category || '')}</span></li>`).join('')}</ul></details>`
    }).join('') : ''}`
}

// 建設業許可: 許可ごとに番号・行政庁・期限と、業種（特定は濃く）
function renderLicense(list) {
  return list.map((x) => {
    const trades = String(x.trade || '').split(/[、,]/).filter(Boolean)
    return `<div class="license"><div class="license-head"><b>${esc(x.permit_no)}</b><span class="meta">${esc(x.authority || '')}${x.expires_on ? ' ・ 有効期限 ' + esc(fmtDate(x.expires_on)) : ''}${x.holder_name ? ' ・ ' + esc(x.holder_name) : ''}</span></div>
      <div class="trades">${trades.map((t) => { const s = /\(特定\)|特$/.test(t); return `<span class="chip${s ? ' strong' : ''}">${esc(t.replace(/\((特定|一般)\)/, ''))}</span>` }).join('')}</div></div>`
  }).join('') + '<p class="meta">濃い色は特定建設業、薄い色は一般建設業。出典: 国土交通省 建設業者・宅建業者等企業情報検索システム。</p>'
}

// ---------- 経審（経営事項審査）の点数 ----------
// 1行 = 名簿 × 会社 × 工事の種類。score は名簿に載る経審の点数、kind はその呼び方
//（国の名簿は「経営事項評価点数」、福岡県は「客観点数」）。tech / total は発注者が足す技術の点と合計
// 比較・順位は会社×工事の種類で1行にした表、企業カードは名簿ごとの全部の行（keishin_list_construction.parquet）
const KEISHIN = 'keishin_construction.parquet'
const KEISHIN_NOTE = '「経審の点数」は公共工事の名簿に載っている客観的な点数です。国の地方整備局の名簿は「経営事項評価点数」、福岡県の名簿は「客観点数」で、国の点数は国の工事の区分ごとに計算されるため、経審の通知書のP点と一致しないことがあります。北海道開発局は点数の出し方がほかの局と違うため、ほかの局の点数があればそちらを使います。点数は会社が名簿に申請したときの審査の結果で、最新の経審と違うことがあります。等級は発注者ごとに決まります。名簿に申請していない会社は出ません。点数や等級は発注者が入札参加の資格を決めるためのもので、会社の社会的な評価を示すものではありません。出典: 国土交通省（各地方整備局・北海道開発局・官庁営繕部）と福岡県の有資格業者名簿を加工して作成。'
// 1社ぶんの行 → 工事の種類ごとの代表の1行。名簿の行は代表にする順（scripts/keishin.py の first）に並んでいるので、工事ごとに最初の1行を使う
function keishinBest(list) {
  const best = new Map()
  for (const x of list) {
    if (x.score == null) continue
    if (!best.has(x.trade)) best.set(x.trade, x)
  }
  return best
}
// 会社ごとの best の並びから、載っている会社の多い順の工事の種類。全国で比べられる国の名簿の区分を先に（福岡県だけの質問は除く）
const KEISHIN_LOCAL = /（福岡県）$/
function keishinTrades(bests, localFirst = false) {
  const n = new Map()
  for (const b of bests) for (const t of b.keys()) n.set(t, (n.get(t) || 0) + 1)
  return [...n].sort((a, b) => (localFirst ? 0 : KEISHIN_LOCAL.test(a[0]) - KEISHIN_LOCAL.test(b[0])) || b[1] - a[1]).map((x) => x[0])
}

function renderKeishin(list) {
  const n = (v) => v == null ? '' : v.toLocaleString()
  const best = [...keishinBest(list).values()].sort((a, b) => KEISHIN_LOCAL.test(a.trade) - KEISHIN_LOCAL.test(b.trade) || b.score - a.score)
  const lists = [...new Map(list.map((x) => [x.list_name, x])).values()]
  // 発注者ごとの等級・順位。点数が代表の行と違うとき（名簿の時点が古いなど）はその点数も
  const at = (b) => list.filter((x) => x.trade === b.trade).map((x) =>
    `<span class="kei-at"><b>${esc(x.list_name.replace(/地方整備局$|^国土交通省 /, ''))}</b> ${[x.grade ? `${esc(x.grade)}等級` : '', x.rank ? `${n(x.rank)}位` : '', x.tech ? `${x.kind === '客観点数' ? '主観' : '技術'} ${n(x.tech)}点` : '', x.score !== b.score ? `経審 ${n(x.score)}点` : ''].filter(Boolean).join('・') || '等級なし'}</span>`).join('')
  return `${barChart(best.slice(0, 10).map((x) => ({ label: x.trade.replace(/（.*/, ''), value: x.score, text: `${n(x.score)}点` })), { title: '工事の種類ごとの経審の点数', note: best.length > 10 ? `${best.length}種類のうち10種類` : '' })}
    <div class="table-wrap kei-table"><table class="text"><thead><tr><th>工事の種類</th><th>経審の点数</th><th>発注者ごとの等級・順位・発注者が足す点（技術など）</th></tr></thead><tbody>
    ${best.map((x) => `<tr><td>${esc(x.trade)}</td><td><b>${n(x.score)}</b></td><td class="kei-lists">${at(x)}</td></tr>`).join('')}
    </tbody></table></div>
    <p class="meta">載っている名簿: ${lists.map((x) => `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.list_name)}</a>（${esc(fmtDate(x.as_of))}時点）`).join('、')}</p><p class="meta">${KEISHIN_NOTE}</p>`
}

// 経審の点数の順位。業界区分・会社・地域（本社）・業種で絞る。工事の種類はボタンで切り替える
async function showKeishin(P) {
  hits = []
  statusEl.textContent = '経審の点数を読み込んでいます…'
  const asked = qInput.value
  const idx = await detailIndex(KEISHIN)
  if (qInput.value !== asked) return
  if (!idx?.size) { statusEl.textContent = ''; resultsEl.innerHTML = '<article class="answer"><h2>経審の点数を読み込めませんでした</h2><p class="meta">少し待ってから、もう一度検索してください。</p></article>'; return }
  const corps = P.companies.length || P.categories.length
    ? new Set([...P.companies.map((c) => c.corp_no), ...P.categories.flatMap((c) => c.members)]) : null
  const pool = []
  for (const [c, list] of idx) {
    if (corps && !corps.has(c)) continue
    const i = byCorp.get(c)
    if (i == null || (P.prefSet && !P.prefSet.has(rows[i].pref_name))) continue
    pool.push({ r: rows[i], best: keishinBest(list) })
  }
  const abbrs = new Set(P.trades.map((t) => t.abbr))
  let trades = keishinTrades(pool.map((x) => x.best), P.prefSet?.size === 1 && P.prefSet.has('福岡県'))
  if (abbrs.size) {
    const ok = new Set(); for (const x of pool) for (const b of x.best.values()) if (abbrs.has(b.trade_abbr)) ok.add(b.trade)
    trades = trades.filter((t) => ok.has(t))
  }
  // 福岡県だけの区分は、福岡県を含む質問か、国の名簿に無い業種のときだけ並べる
  if (!P.prefSet?.has('福岡県') && trades.some((t) => !KEISHIN_LOCAL.test(t))) trades = trades.filter((t) => !KEISHIN_LOCAL.test(t))
  const who = [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name), ...P.categories.map((c) => c.name), ...P.companies.map((c) => c.short)].join('・')
  const title = `${who ? who + 'の' : ''}経審の点数`
  let trade = trades[0], n = 30
  const draw = () => {
    const list = pool.filter((x) => x.best.has(trade)).map((x) => ({ r: x.r, x: x.best.get(trade) })).sort((a, b) => b.x.score - a.x.score || (b.x.total || 0) - (a.x.total || 0))
    const vals = list.map((y) => y.x.score), median = vals.length ? vals[Math.floor(vals.length / 2)] : null
    statusEl.textContent = trades.length ? `${title}（${trade}・${list.length.toLocaleString()}社）` : title
    resultsEl.innerHTML = `<article class="answer">
      <p class="eyebrow">経審</p>
      <h2>${esc(title)} <span class="meta">${trades.length ? `${esc(trade)}・点数の高い順` : ''}</span></h2>
      <p class="meta understood">こう読みました: ${esc(describe(onto, P))}</p>
      ${trades.length ? `<p class="pills kei-trades">${trades.map((t) => `<button type="button" class="chip${t === trade ? ' strong' : ''}" aria-pressed="${t === trade}" data-t="${esc(t)}">${esc(t)}</button>`).join('')}</p>
      <div class="kpi-row"><div class="kpi"><span>対象</span><b>${list.length.toLocaleString()}<small>社</small></b><em>名簿に載っている会社</em></div>
        <div class="kpi"><span>1位</span><b class="small">${esc(qName(list[0].r))}</b><em>${list[0].x.score.toLocaleString()}点</em></div>
        <div class="kpi"><span>中央値</span><b>${median.toLocaleString()}<small>点</small></b></div></div>
      ${barChart(list.slice(0, n).map((y, i) => ({ label: `${i + 1}. ${qName(y.r)}`, key: y.r.corp_no, value: y.x.score, text: `${y.x.score.toLocaleString()}点${y.x.grade ? `（${y.x.grade}等級）` : ''}` })), { onClick: true })}
      ${list.length > n ? `<button type="button" class="link rank-more">さらに${Math.min(100, list.length - n)}社を見る（全${list.length.toLocaleString()}社）</button>` : ''}` : '<p>この条件で名簿に載っている会社は見つかりませんでした。</p>'}
      <p class="meta">${KEISHIN_NOTE}</p></article>`
    resultsEl.querySelectorAll('.kei-trades button').forEach((b) => b.addEventListener('click', () => { trade = b.dataset.t; n = 30; draw() }))
    resultsEl.querySelector('.rank-more')?.addEventListener('click', () => { n += 100; draw() })
    resultsEl.querySelectorAll('button[data-corp]').forEach((b) => b.addEventListener('click', () => { const q = `${qName(rows[byCorp.get(b.dataset.corp)])}の経審`; qInput.value = q; search(q); scrollTo({ top: 0 }) }))
    if (!list.length) return
    const items = [{ q: `${qName(list[0].r)}の経審`, why: `${trade}で1位（${list[0].x.score.toLocaleString()}点）。工事の種類ごとの点数` }]
    if (!P.categories.length) items.push({ q: 'スーパーゼネコンの経審', why: '大手5社どうしで比べる' })
    if (!P.prefSet) items.push({ q: '福岡県の経審', why: '本社のある県でしぼる' })
    const nb = nextBox(items); if (nb) resultsEl.append(nb)
  }
  draw()
}

// 監督処分・指名停止（国交省ネガティブ情報）: 新しい順。原因となった事実と出典
// ---------- 建設物件 ----------
let projectsP = null
const loadProjects = () => (projectsP ??= readParquet('project_construction.parquet').catch(() => []))
const ROLE_COLOR = { 施工: '#0891b2', 設計: '#06b6d4', 施主: '#155e75' }
const STAGE_COLOR = { '計画（届出）': '#6a4ce2', 計画: '#a78bfa', 着工: '#f47230', 上棟: '#f2a600', 竣工: '#00a383', 受注: '#257de0', 落札: '#b45309' }
const projectScale = (x) => [x.floors ? `${x.floors}階` : '', x.area ? `延べ${Math.round(x.area).toLocaleString()}㎡` : '', x.units ? `${x.units}戸` : ''].filter(Boolean).join('・')
const partyCell = (name, corp) => corp && byCorp.has(corp) ? corpButton(corp, name || corpName(corp)) : esc(name || '')
function projectParties(x) {
  const r = [['施主', x.owner, x.owner_corp_no], ['設計', x.designer, x.designer_corp_no], ['施工', x.contractor, x.contractor_corp_no]].filter((y) => y[1] || y[2])
  return r.length ? `<p class="meta">${r.map(([l, n, c]) => `${l}: ${partyCell(n, c)}`).join(' / ')}</p>` : ''
}
const projectTip = (x) => `<b>${esc(x.name || x.project_name)}</b><br>${esc(x.stage || '')}・${esc(fmtDate(x.date))}${x.use ? '<br>' + esc(x.use) : ''}${projectScale(x) ? '<br>' + esc(projectScale(x)) : ''}${x.owner ? '<br>施主 ' + esc(x.owner) : ''}${x.contractor ? '<br>施工 ' + esc(x.contractor) : ''}`
const PROJECT_NOTE = '出典: 東京都・都内の区市（東京都オープンデータ、CC BY）・横浜市・千葉市が公開する中高層建築物の標識設置届（建てる前に現地に出す「建築計画のお知らせ」の届出。個人の建築主は載せていません）と、業界紙（日刊建設工業新聞・建設通信新聞）・各社のプレスリリースの見出し。見出しから読んだ施主・施工は推定（確からしさC）で、出典で確かめてください。'

// 会社カードの「物件」タブ: この会社が施工・設計・施主として関わる物件
function renderProjects(list) {
  const xs = list.slice().sort((a, b) => String(fmtDate(b.date)).localeCompare(String(fmtDate(a.date))))
  const n = (r) => xs.filter((x) => x.role === r).length
  const pts = xs.filter((x) => x.lat != null).map((x) => ({ lat: x.lat, lon: x.lon, color: ROLE_COLOR[x.role], tip: `${projectTip(x)}<br>この会社: ${esc(x.role)}` }))
  return `<p class="note">施工${n('施工')}件・設計${n('設計')}件・施主${n('施主')}件。${xs.some((x) => x.confidence === 'C') ? '見出しから読み取ったもの（推定）を含みます。' : ''}</p>
    ${pointMap(pts, { title: '物件の場所（分かったもの）', note: '色: 施工・設計・施主', height: 320 })}
    <div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>物件</th><th>役割</th><th>場所</th><th>用途・規模</th><th>施主・施工</th></tr></thead><tbody>
    ${xs.slice(0, 150).map((x) => `<tr><td>${esc(fmtDate(x.date))}<br><span class="chip">${esc(x.stage || '')}</span></td><td>${esc(x.project_name)} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a>${x.confidence === 'C' ? ' <span class="chip">推定</span>' : ''}</td>
      <td><b style="color:${ROLE_COLOR[x.role]}">${esc(x.role)}</b></td><td>${esc((x.pref || '') + (x.city || ''))}</td><td>${esc(x.use || '')}${projectScale(x) ? `<br><span class="meta">${esc(projectScale(x))}</span>` : ''}</td>
      <td class="meta">${x.owner ? '施主 ' + esc(x.owner) : ''}${x.owner && x.contractor ? '<br>' : ''}${x.contractor ? '施工 ' + esc(x.contractor) : ''}</td></tr>`).join('')}
    </tbody></table></div>${xs.length > 150 ? `<p class="meta">新しい150件を表示（全${xs.length}件）</p>` : ''}<p class="meta">${PROJECT_NOTE}</p>`
}

// 物件を聞く質問（会社名なし）: 地域・用途・段階で絞って、地図・多い会社・一覧
async function showProjects(P, raw) {
  hits = []
  const all = await loadProjects()
  const N = (v) => String(v ?? '').normalize('NFKC')
  let xs = all
  const place = [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)]
  if (P.prefSet) xs = xs.filter((x) => P.prefSet.has(x.pref))
  // 段階（着工・竣工・計画）
  const st = /竣工|完成/.test(raw) ? ['竣工'] : /着工|建設中|工事中/.test(raw) ? ['着工', '上棟'] : /計画|届出|予定|これから/.test(raw) ? ['計画（届出）', '計画'] : /受注|落札/.test(raw) ? ['受注', '落札'] : null
  if (st) xs = xs.filter((x) => st.includes(x.stage))
  // 残りの語（市区町村・用途・施設の種類・会社名の一部）は物件の名前・用途・場所・会社のどれかに含むもの
  const ALIAS = { マンション: ['共同住宅', 'マンション', '共住', 'レジデンス'], 物流: ['物流', '倉庫', '配送', 'ロジ'], オフィス: ['事務所', 'オフィス', 'ビル'], 病院: ['病院', '診療所', 'クリニック'], 工場: ['工場', '生産'], ホテル: ['ホテル', '宿泊'], 学校: ['学校', '校舎', 'キャンパス', '大学'], 再開発: ['再開発', '地区', '街区'] }
  const words = P.rest.map((t) => N(t).replace(/^(の|で|に)|(の|で|に)$/g, '')).filter((t) => t.length >= 2 && !/^(一覧|地図|場所|どこ|教えて|最近|最新|全部)$/.test(t))
  // 「マンション計画」「再開発計画」は物件の質問の言葉として読まれるので、施設の種類は質問の文字から拾い直す
  for (const k of Object.keys(ALIAS)) if (N(raw).includes(k) && !words.some((w) => w.includes(k))) words.push(k)
  const unused = []
  for (const w of words) {
    const key = Object.keys(ALIAS).find((k) => w.includes(k))
    const alts = ALIAS[w] || (key ? ALIAS[key] : [w])
    const ys = xs.filter((x) => alts.some((a) => [x.name, x.use, x.city, x.address, x.owner, x.contractor, x.designer].some((v) => N(v).includes(a))))
    if (ys.length) { xs = ys; if (key && !ALIAS[w]) words[words.indexOf(w)] = key } else unused.push(w)
  }
  xs = xs.slice().sort((a, b) => String(fmtDate(b.date)).localeCompare(String(fmtDate(a.date))))
  const title = `${place.join('・')}${words.filter((w) => !unused.includes(w)).join('・')}${st ? `（${st[0].replace('（届出）', '')}）` : ''}の建設物件`.replace(/^の/, '')
  const located = xs.filter((x) => x.lat != null)
  const count = (f) => { const m = new Map(); for (const x of xs) { const k = f(x); if (k) m.set(k, (m.get(k) || 0) + 1) } return [...m].sort((a, b) => b[1] - a[1]) }
  const topC = count((x) => x.contractor_corp_no ? x.contractor_corp_no : null)
  const topO = count((x) => x.owner_corp_no ? x.owner_corp_no : null)
  const topCity = count((x) => x.city ? (x.pref || '') + '|' + x.city : null)
  const bySrc = count((x) => x.source_name)
  const name = (c) => (byCorp.has(c) ? corpName(c) : null) || (xs.find((x) => x.contractor_corp_no === c)?.contractor) || (xs.find((x) => x.owner_corp_no === c)?.owner) || c
  resultsEl.innerHTML = `<article class="answer">
    <p class="eyebrow">建設物件</p>
    <h2>${esc(title)} <span class="meta">${xs.length.toLocaleString()}件（地図に出せたもの ${located.length.toLocaleString()}件）</span></h2>
    <p class="meta understood">こう読みました: ${esc(describe(onto, P))}${unused.length ? `。「${esc(unused.join('・'))}」に当たる物件はなかったので、その語は使っていません` : ''}</p>
    ${xs.length ? '' : '<p class="callout">条件に合う物件がまだありません。届出の一覧は東京都・横浜市・千葉市、見出しは全国の業界紙とリリースから集めています。</p>'}
    ${pointMap(located.slice(0, 1500).map((x) => ({ lat: x.lat, lon: x.lon, color: STAGE_COLOR[x.stage] || SERIES[0], key: x.project_id, tip: projectTip(x) })), { title: '場所', note: '色: 段階（計画・着工・竣工・受注）', height: 420 })}
    <div class="legend">${Object.entries(STAGE_COLOR).filter(([k]) => xs.some((x) => x.stage === k)).map(([k, c]) => `<span><i style="background:${c}"></i>${esc(k)} ${xs.filter((x) => x.stage === k).length}</span>`).join('')}</div>
    <div class="viz-grid">
      ${barChart(topC.slice(0, 10).map(([c, n]) => ({ label: name(c), value: n })), { title: '施工した会社（多い順）', fmt: (v) => v + '件' })}
      ${barChart(topO.slice(0, 10).map(([c, n]) => ({ label: name(c), value: n })), { title: '施主（多い順）', fmt: (v) => v + '件', color: '#155e75' })}
    </div>
    <div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>物件</th><th>場所</th><th>用途・規模</th><th>施主・設計・施工</th></tr></thead><tbody>
    ${xs.slice(0, 100).map((x) => `<tr><td>${esc(fmtDate(x.date))}<br><span class="chip">${esc(x.stage || '')}</span></td><td>${esc(x.name)} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a>${x.confidence === 'C' ? ' <span class="chip">推定</span>' : ''}</td>
      <td>${esc((x.pref || '') + (x.city || ''))}</td><td>${esc(x.use || '')}${projectScale(x) ? `<br><span class="meta">${esc(projectScale(x))}</span>` : ''}${x.start_plan ? `<br><span class="meta">着工予定 ${esc(fmtDate(x.start_plan))}</span>` : ''}</td>
      <td class="meta">${[['施主', x.owner, x.owner_corp_no], ['設計', x.designer, x.designer_corp_no], ['施工', x.contractor, x.contractor_corp_no]].filter((y) => y[1]).map(([l, n, c]) => `${l} ${partyCell(n, c)}`).join('<br>')}</td></tr>`).join('')}
    </tbody></table></div>${xs.length > 100 ? `<p class="meta">新しい100件を表示（全${xs.length.toLocaleString()}件）</p>` : ''}
    <p class="meta">収録元: ${bySrc.map(([k, n]) => `${esc(k)} ${n}件`).join('・')}</p>
    <p class="meta">${PROJECT_NOTE}</p>
  </article>`
  const items = []
  const qName = (c) => (byCorp.has(c) || onto?.companyByCorp.has(c) ? gctx.shortName(c) : name(c)).replace(CORP_WORDS, '').split('・')[0].trim()
  if (topC[0]) items.push({ q: `${qName(topC[0][0])}の物件`, why: `ここで施工がいちばん多い会社（${topC[0][1]}件）` })
  if (topO[0] && !/[都道府県市区町村]$/.test(qName(topO[0][0]))) items.push({ q: `${qName(topO[0][0])}の物件`, why: `ここでいちばん多い施主（${topO[0][1]}件）` })
  if (topCity[0] && !words.some((w) => topCity[0][0].includes(w))) items.push({ q: `${topCity[0][0].split('|')[1]}の物件`, why: `物件がいちばん多い市区町村（${topCity[0][1]}件）` })
  if (!/マンション/.test(raw) && place[0]) items.push({ q: `${place[0]}のマンション計画`, why: '共同住宅の届出（建築主＝デベロッパーが分かる）' })
  if (!st) items.push({ q: `${place[0] || ''}${words[0] || ''}の竣工した物件`, why: '完成した建物だけに絞る' })
  if (topC[0]) items.push({ q: `${qName(topC[0][0])}のつながり`, why: '施主・入札・資本のつながりを図で' })
  const nb = nextBox(items)
  if (nb) resultsEl.append(nb)
  resultsEl.append(aiBox(raw.trim(), [`検索窓の解釈: ${describe(onto, P)}`, `建設物件 ${xs.length}件（新しい順の上位30件）:`, ...xs.slice(0, 30).map((x) => `${fmtDate(x.date)} ${x.stage} ${x.name}（${(x.pref || '') + (x.city || '')}・${x.use || ''}・施主 ${x.owner || '不明'}・施工 ${x.contractor || '不明'}・出典 ${x.source_url}）`)].join('\n'), false))
  statusEl.textContent = `建設物件 ${xs.length.toLocaleString()}件`
}

// 会社を問わない処分の一覧（トップの「行政処分」から）。都道府県・処分の種類で絞り、月別の件数と新しい順の表
async function showSanctionList(P, raw) {
  hits = []
  const all = await gctx.loadSanctions().catch(() => [])
  const kinds = ['営業停止', '許可取消', '指名停止', '指示'].filter((k) => raw.includes(k) || (k === '許可取消' && /取消|取り消/.test(raw)))
  let xs = all
  if (kinds.length) xs = xs.filter((x) => kinds.includes(x.action))
  const place = P.prefs.map((p) => p.name)
  if (P.prefSet) xs = xs.filter((x) => P.prefSet.has(x.agency) || [...P.prefSet].some((p) => String(x.address || '').startsWith(p)))
  xs = xs.slice().sort((a, b) => fmtDate(b.date).localeCompare(fmtDate(a.date)))
  const months = []
  const last = xs[0] ? new Date(fmtDate(xs[0].date)) : new Date()
  for (let i = 23; i >= 0; i--) { const d = new Date(Date.UTC(last.getUTCFullYear(), last.getUTCMonth() - i, 1)); months.push(d.toISOString().slice(0, 7)) }
  const byM = new Map(months.map((m) => [m, 0]))
  for (const x of xs) { const m = fmtDate(x.date).slice(0, 7); if (byM.has(m)) byM.set(m, byM.get(m) + 1) }
  const count = (f) => { const m = new Map(); for (const x of xs) { const k = f(x); if (k) m.set(k, (m.get(k) || 0) + 1) } return [...m].sort((a, b) => b[1] - a[1]) }
  const byAgency = count((x) => x.agency), byAction = count((x) => x.action)
  const title = `${place.join('・')}${kinds.length ? kinds.join('・') : '行政処分（監督処分・指名停止）'}`
  resultsEl.innerHTML = `<article class="answer">
    <p class="eyebrow">行政処分</p>
    <h2>${esc(title)} <span class="meta">${xs.length.toLocaleString()}件・${esc(fmtDate(xs.at(-1)?.date))}〜${esc(fmtDate(xs[0]?.date))}</span></h2>
    <p class="meta">${byAction.map(([k, n]) => `${esc(k)} ${n}件`).join('・')}</p>
    <div class="viz-grid">
      ${columnChart([...byM].map(([m, n]) => ({ label: m.slice(2, 4) + '/' + m.slice(5, 7), value: n })), { title: '月別の件数（直近24か月）', fmt: (v) => v + '件', labelEvery: 3, color: '#b91c1c' })}
      ${barChart(byAgency.slice(0, 10).map(([k, n]) => ({ label: k, value: n })), { title: '処分した機関（多い順）', fmt: (v) => v + '件', color: '#7f1d1d' })}
    </div>
    <div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>会社</th><th>処分した機関</th><th>種類</th><th>原因となった事実</th></tr></thead><tbody>
    ${xs.slice(0, 100).map((x) => `<tr><td>${esc(fmtDate(x.date))}</td><td>${x.corp_no && byCorp.has(x.corp_no) ? `<button type="button" class="link" data-goto="${esc(x.name)}">${esc(x.name)}</button>` : esc(x.name)}</td><td>${esc(x.agency || '')}</td><td><b>${esc(x.action || '')}</b></td>
      <td>${esc((x.cause || '').slice(0, 160))}${(x.cause || '').length > 160 ? '…' : ''} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">詳細</a></td></tr>`).join('')}
    </tbody></table></div>${xs.length > 100 ? `<p class="meta">新しい100件を表示（全${xs.length.toLocaleString()}件）</p>` : ''}
    <p class="meta">出典: 国土交通省 ネガティブ情報等検索サイト。処分した時点の公表内容で、その後の取消・訴訟の結果は入っていません。</p>
  </article>`
  const items = []
  if (byAgency[0] && !place.length) items.push({ q: `${byAgency[0][0]}の${kinds[0] || '行政処分'}`, why: `処分がいちばん多い機関（${byAgency[0][1]}件）` })
  if (!kinds.includes('許可取消')) items.push({ q: `${place[0] || ''}許可取消`, why: '許可の取り消しだけに絞る' })
  if (!kinds.includes('指名停止')) items.push({ q: `${place[0] || ''}指名停止`, why: '国の工事の入札から外された会社' })
  const nb = nextBox(items)
  if (nb) resultsEl.append(nb)
  statusEl.textContent = `行政処分 ${xs.length.toLocaleString()}件`
}
// ---------- 廃業・倒産（public/data/closure_construction.parquet。scripts/closures.py が企業マスタの更新のたびに作る） ----------
// 法人番号の登記の閉鎖（清算結了・合併・休眠会社の整理）と、建設業許可の一覧から消えた会社。
let closuresP = null
const loadClosures = () => (closuresP ??= readParquet('closure_construction.parquet').catch(() => []))
const CLOSURE_KINDS = [
  { id: 'liq', label: '清算結了', codes: ['01', '31'], re: /清算|解散|廃業|倒産|破産|民事再生|会社更生|経営破綻|事業停止|店じまい/ },
  { id: 'dormant', label: '休眠会社の整理', codes: ['21'], re: /休眠|みなし解散|登記官/ },
  { id: 'license', label: '許可がなくなった', codes: ['L'], re: /許可(が)?(なく|無く|消え|失効)|廃業届|失効/ },
  { id: 'merger', label: '合併で消滅', codes: ['11'], re: /合併|吸収|統合/ },
]
// 業種・テーマの語で社名を絞る（「工務店の倒産」→ 社名に工務店。業種は許可の業種でも当てる）
const THEME_NAME_WORDS = { koumuten: ['工務店', '工務', '住宅', 'ホーム', 'リフォーム', 'ビルダー'], house_maker: ['ハウス', 'ホーム', '住宅'], subcon: ['設備', '電設', '電工', '電気', '空調', '管工'], plant: ['プラント', 'エンジニアリング'] }

async function showClosureList(P, raw) {
  hits = []
  const all = await loadClosures()
  if (!all.length) { resultsEl.innerHTML = '<article class="answer"><p>廃業・倒産のデータを読み込めませんでした。</p></article>'; return }
  // 種類: 質問の語で選ぶ。指定が無ければ合併以外（清算結了・休眠会社の整理・許可の消滅）
  const flat = raw.replace(/\s/g, '')
  let kinds = CLOSURE_KINDS.filter((k) => k.id !== 'liq' && k.re.test(flat))
  if (!kinds.length) kinds = CLOSURE_KINDS.filter((k) => k.id !== 'merger')
  const codes = new Set(kinds.flatMap((k) => k.codes))
  let xs = all.filter((x) => codes.has(x.cause_code))
  if (P.prefSet) xs = xs.filter((x) => P.prefSet.has(x.pref_name))
  // 市区町村（「千葉県市川市の廃業」・地図重ねから開いたとき）: 質問に書かれた市区町村名で絞る。郡名は無くてもよい
  const cityOf = (c) => (c || '').replace(/^.+?郡(?=.+[町村]$)/, '')
  const cityHits = P.prefSet ? [...new Set(xs.map((x) => x.city_name))].filter((c) => c && (flat.includes(c) || flat.includes(cityOf(c)))) : []
  const cities = cityHits.filter((c) => !cityHits.some((d) => d !== c && d.includes(c) && flat.includes(d)))
  if (cities.length) xs = xs.filter((x) => cities.includes(x.city_name))
  const words = [], abbrs = new Set()
  for (const t of P.trades) { abbrs.add(t.abbr); words.push(...(t.words || []), t.name.replace(/工事業$|業$/, '')) }
  for (const t of P.themes) if (THEME_NAME_WORDS[t.id]) words.push(...THEME_NAME_WORDS[t.id])
  const wordSet = [...new Set(words.filter((w) => w.length >= 2))]
  if (wordSet.length || abbrs.size) xs = xs.filter((x) => wordSet.some((w) => x.name.includes(w)) || (x.license_trades || '').split(',').some((a) => abbrs.has(a.replace(/特$/, ''))))
  const licOnly = /許可(あり|のある|を持)|確実/.test(flat)
  if (licOnly) xs = xs.filter((x) => x.basis === '建設業許可あり')
  xs = xs.slice().sort((a, b) => fmtDate(b.date).localeCompare(fmtDate(a.date)))
  const place = P.prefs.map((p) => p.name).join('・') + cities.join('・')
  const what = [...P.trades.map((t) => t.name), ...P.themes.filter((t) => THEME_NAME_WORDS[t.id]).map((t) => t.name)].join('・')
  const pl = place ? place + 'の' : ''
  const title = `${pl}${what ? what + 'の' : '建設関連の会社の'}${kinds.map((k) => k.label).join('・')}`
  // 年別（2016年〜。法人番号は2015年10月から）・月別（直近24か月）・都道府県別（直近12か月）
  const years = new Map()
  for (const x of xs) { const y = fmtDate(x.date).slice(0, 4); if (y >= '2016') years.set(y, (years.get(y) || 0) + 1) }
  const last = xs[0] ? new Date(fmtDate(xs[0].date)) : new Date()
  const months = []
  for (let i = 23; i >= 0; i--) { const d = new Date(Date.UTC(last.getUTCFullYear(), last.getUTCMonth() - i, 1)); months.push(d.toISOString().slice(0, 7)) }
  const byM = new Map(months.map((m) => [m, 0]))
  for (const x of xs) { const m = fmtDate(x.date).slice(0, 7); if (byM.has(m)) byM.set(m, byM.get(m) + 1) }
  const since12 = months[12]
  const count = (list, f) => { const m = new Map(); for (const x of list) { const k = f(x); if (k) m.set(k, (m.get(k) || 0) + 1) } return [...m].sort((a, b) => b[1] - a[1]) }
  const recent = xs.filter((x) => fmtDate(x.date).slice(0, 7) >= since12)
  const byArea = count(recent, (x) => P.prefSet ? x.city_name : x.pref_name)
  const byKind = count(xs, (x) => CLOSURE_KINDS.find((k) => k.codes.includes(x.cause_code))?.label)
  const lic = xs.filter((x) => x.basis === '建設業許可あり').length
  const yr = [...years].sort((a, b) => a[0].localeCompare(b[0]))
  const thisY = yr.at(-1), prevY = yr.at(-2)
  const lastMonth = fmtDate(xs[0]?.date).slice(0, 10)
  const ytdPrev = thisY && prevY ? xs.filter((x) => { const d = fmtDate(x.date); return d.slice(0, 4) === prevY[0] && d.slice(5) <= lastMonth.slice(5) }).length : 0
  const asksBankruptcy = /倒産|破産|民事再生|会社更生|経営破綻/.test(flat)
  resultsEl.innerHTML = `<article class="answer">
    <p class="eyebrow">廃業・倒産</p>
    <h2>${esc(title)} <span class="meta">${xs.length.toLocaleString()}社・${esc(fmtDate(xs.at(-1)?.date))}〜${esc(fmtDate(xs[0]?.date))}</span></h2>
    <div class="kpi-row">
      ${thisY ? `<div class="kpi"><span>${esc(thisY[0])}年（${esc(lastMonth.slice(5).replace('-', '/'))}まで）</span><b>${thisY[1].toLocaleString()}<small>社</small></b>${ytdPrev ? `<em>前年同じ時期 ${ytdPrev.toLocaleString()}社（${pct(thisY[1] / ytdPrev - 1)}）</em>` : ''}</div>` : ''}
      ${prevY ? `<div class="kpi"><span>${esc(prevY[0])}年</span><b>${prevY[1].toLocaleString()}<small>社</small></b></div>` : ''}
      <div class="kpi"><span>うち建設業許可と名寄せできた会社</span><b>${lic.toLocaleString()}<small>社</small></b></div>
    </div>
    <p class="meta">${byKind.map(([k, n]) => `${esc(k)} ${n.toLocaleString()}社`).join('・')}</p>
    <div class="viz-grid">
      ${columnChart(yr.map(([y, n]) => ({ label: y.slice(2), value: n })), { title: '年別（2016年〜）', fmt: (v) => v.toLocaleString() + '社', color: '#7f1d1d' })}
      ${columnChart([...byM].map(([m, n]) => ({ label: m.slice(2, 4) + '/' + m.slice(5, 7), value: n })), { title: '月別（直近24か月）', fmt: (v) => v + '社', labelEvery: 3, color: '#b91c1c' })}
      ${barChart(byArea.slice(0, 12).map(([k, n]) => ({ label: k, value: n })), { title: `${P.prefSet ? '市区町村' : '都道府県'}別（直近12か月・多い順）`, fmt: (v) => v + '社', color: '#7f1d1d' })}
    </div>
    <div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>会社</th><th>所在地</th><th>何が起きたか</th><th>建設関連の根拠</th></tr></thead><tbody>
    ${xs.slice(0, 100).map((x) => `<tr><td>${esc(fmtDate(x.date))}</td><td>${x.corp_no && byCorp.has(x.corp_no) ? corpButton(x.corp_no, x.name) : esc(x.name)}</td><td>${esc((x.pref_name || '') + (x.city_name || ''))}</td>
      <td><b>${esc(x.cause || '')}</b>${x.successor_name ? `<br><span class="meta">合併先: ${x.successor_corp_no && byCorp.has(x.successor_corp_no) ? corpButton(x.successor_corp_no, x.successor_name) : esc(x.successor_name)}</span>` : ''}</td>
      <td>${x.basis === '建設業許可あり' ? `<span class="chip strong">許可あり</span>${x.license_trades ? ` <span class="meta">${esc(x.license_authority || '')} ${esc(String(x.license_trades).slice(0, 40))}</span>` : ''}` : '<span class="chip">社名から推定</span>'} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a></td></tr>`).join('')}
    </tbody></table></div>${xs.length > 100 ? `<p class="meta">新しい100件を表示（全${xs.length.toLocaleString()}社）</p>` : ''}
    ${asksBankruptcy ? '<p class="note">倒産（破産・民事再生の申立て）を1社ずつ載せる公開の無料の出典が今は無いため、ここに出るのは「会社の登記が閉じた」記録です。破産した会社も、手続きが終わると清算結了としてここに出ます（申立てから数か月〜数年あと）。倒産件数の集計は下のニュース（民間調査会社の集計を報じた業界紙の見出し）を見てください。</p>' : ''}
    <p class="meta">出典: 国税庁 法人番号公表サイト（登記記録の閉鎖と閉鎖事由。2015年10月以降）、国土交通省 建設業者・宅建業者等企業情報検索システム（許可の一覧から消えた会社。2026年12月から記録）。建設関連かどうかは、建設業許可と名寄せできた会社と、社名の語（建設・工務店・塗装など）からの推定で、推定の約1割は他業種です。「休眠会社の整理」は12年以上登記の無い会社を法務局がまとめて閉じたもので、2025年に多いのはそのためです。個人事業主（一人親方）の廃業は載せていません。</p>
  </article>`
  const items = []
  if (byArea[0] && !P.prefSet) items.push({ q: `${byArea[0][0]}の廃業`, why: `直近12か月でいちばん多い（${byArea[0][1]}社）` })
  if (!kinds.some((k) => k.id === 'merger')) items.push({ q: `${pl}合併で消えた建設会社`, why: '合併で法人がなくなった会社と合併先' })
  if (!kinds.some((k) => k.id === 'dormant')) items.push({ q: `${pl}休眠会社の整理`, why: '登記が12年以上無く法務局が閉じた会社' })
  if (!P.themes.some((t) => t.id === 'koumuten')) items.push({ q: `${pl}工務店の廃業`, why: '社名に工務店・住宅などを含む会社に絞る' })
  if (!P.trades.length) items.push({ q: `${pl}塗装の廃業`, why: '業種で絞る（社名か建設業許可の業種）' })
  if (!licOnly) items.push({ q: `${pl}許可のある会社の廃業`, why: `建設業許可と名寄せできた会社だけ（${lic.toLocaleString()}社）` })
  items.push({ q: '建設業の倒産件数', why: '民間調査会社の倒産集計（業界紙の見出し）' })
  const nb = nextBox(items)
  if (nb) resultsEl.append(nb)
  statusEl.textContent = `廃業・倒産 ${xs.length.toLocaleString()}社`
}
function renderSanctions(list) {
  const xs = list.slice().sort((a, b) => fmtDate(b.date).localeCompare(fmtDate(a.date)))
  return `<div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>処分した機関</th><th>種類</th><th>根拠・原因となった事実</th></tr></thead><tbody>
    ${xs.map((x) => `<tr><td>${esc(fmtDate(x.date))}</td><td>${esc(x.agency || '')}</td><td><b>${esc(x.action || '')}</b>${x.period_from ? `<br><span class="meta">${esc(fmtDate(x.period_from))}〜${esc(fmtDate(x.period_to) || '')}</span>` : ''}</td>
      <td>${x.law ? `<span class="meta">${esc(x.law)}</span><br>` : ''}${esc((x.cause || '').slice(0, 300))}${(x.cause || '').length > 300 ? '…' : ''} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">詳細</a>${x.press_url ? ` <a href="${esc(x.press_url)}" target="_blank" rel="noopener">発表資料</a>` : ''}</td></tr>`).join('')}
  </tbody></table></div><p class="meta">出典: 国土交通省 ネガティブ情報等検索サイト（国交大臣・都道府県知事の監督処分、国交省の各機関の指名停止）。処分した時点の公表内容で、その後の取消・訴訟の結果は入っていません。</p>`
}

// 公共工事の落札: 発注者ごとの件数と、直近の工事。地場の会社でも「どこから何を取っているか」とつながりの図に進めるように
function renderTenders(list) {
  const xs = list.slice().sort((a, b) => String(fmtDate(b.contract_date)).localeCompare(String(fmtDate(a.contract_date))))
  const by = new Map()
  for (const x of xs) { const k = x.bureau_name || x.bureau; const v = by.get(k) || { n: 0, amt: 0 }; v.n++; v.amt += x.contract_amount || 0; by.set(k, v) }
  const oku = (v) => v >= 1e8 ? (v / 1e8).toLocaleString(undefined, { maximumFractionDigits: 1 }) + '億円' : Math.round(v / 1e4).toLocaleString() + '万円'
  const corp = xs[0]?.winner_corp_no
  return `<p class="note">${[...by].sort((a, b) => b[1].n - a[1].n).map(([k, v]) => `${esc(k)} ${v.n}件${v.amt ? `（${oku(v.amt)}）` : ''}`).join('・')}</p>
    ${corp ? `<p><button type="button" class="gshow" data-corp="${esc(corp)}">つながりを図で見る（発注者・JV・競合）</button></p>` : ''}
    <div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>発注者</th><th>工事名</th><th class="num">落札額</th></tr></thead><tbody>
    ${xs.slice(0, 60).map((x) => `<tr><td>${esc(fmtDate(x.contract_date))}</td><td>${esc(x.bureau_name || '')}<br><span class="meta">${esc(x.office || '')}</span></td>
      <td>${esc(x.title)}${x.source_url ? ` <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a>` : ''}</td><td class="num">${x.contract_amount ? esc(oku(x.contract_amount)) : ''}</td></tr>`).join('')}
  </tbody></table></div>${xs.length > 60 ? `<p class="meta">ほか${(xs.length - 60).toLocaleString()}件</p>` : ''}
  <p class="meta">出典: 国土交通省 各地方整備局「入札結果データ」、CSV・Excel で再利用を認めている自治体（和歌山県・栃木県・豊田市・山形市・青森市・沖縄市など）の入札結果。社名から法人番号に名寄せしたもので、同じ名前の別の会社が混じることがあります。自治体の落札額は税込・税抜が発注者によって違います。</p>`
}

// 大株主: 順位・割合。信託口などは「信託」と印をつける（中身は年金・投信の持ち分）
function renderHolders(list) {
  const p = [...new Set(list.map((x) => x.period))].sort().at(-1)
  const xs = list.filter((x) => x.period === p).sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99))
  return `<p class="note">${esc(p)}期末の有報。</p><div class="table-wrap"><table class="text"><thead><tr><th>順位</th><th>株主</th><th class="num">割合</th><th class="num">株数</th></tr></thead><tbody>
    ${xs.map((x) => `<tr><td>${x.rank ?? ''}</td><td>${x.holder_corp_no && byCorp.has(x.holder_corp_no) ? corpButton(x.holder_corp_no, x.name) : esc(x.name)}${x.holder_type === 'custody' ? ' <span class="chip">信託・管理口</span>' : ''}</td><td class="num">${x.ratio != null ? x.ratio.toFixed(2) + '%' : ''}</td><td class="num">${x.shares != null ? Math.round(x.shares).toLocaleString() : ''}</td></tr>`).join('')}
  </tbody></table></div><p class="meta">出典: 有価証券報告書「大株主の状況」（EDINET）。</p>`
}

// ---------- Gビズインフォ（経済産業省）: 国の補助金・表彰・届出認定・国との契約・特許・職場（scripts/gbiz.py） ----------
const GBIZ_SRC = '出典: 「Gビズインフォ」（経済産業省）<a href="https://info.gbiz.go.jp/" target="_blank" rel="noopener">info.gbiz.go.jp</a> のデータを加工して作成。'
const GOV = {
  subsidy: { file: 'gbiz_subsidy_construction.parquet', what: '補助金', amount: true, note: '金額は各省・jGrants が公表した交付決定額など（出典ごとに違います）。' },
  commendation: { file: 'gbiz_commendation_construction.parquet', what: '表彰', amount: false, note: '各省の表彰と、厚生労働省の認定マーク（くるみん・えるぼし）など。日付が無いものは認定の時期が公表されていないもの。' },
  certification: { file: 'gbiz_certification_construction.parquet', what: '届出・認定', amount: false, note: '' },
  procurement: { file: 'gbiz_procurement_construction.parquet', what: '国との契約', amount: true, note: '国の機関が公表した契約（調達ポータル等）。工事のほか、物品・役務・用船なども入ります。金額は契約金額。' },
}
const GOV_INTENTS = ['awards', 'subsidy', 'certifications', 'procurement', 'patents']
const GOV_KIND = { awards: 'commendation', subsidy: 'subsidy', certifications: 'certification', procurement: 'procurement' }
const yen = (v) => v == null || isNaN(v) ? '' : Math.abs(v) >= 1e8 ? `${(v / 1e8).toLocaleString(undefined, { maximumFractionDigits: 1 })}億円` : Math.abs(v) >= 1e4 ? `${Math.round(v / 1e4).toLocaleString()}万円` : `${Math.round(v).toLocaleString()}円`
const tally = (xs, f) => { const m = new Map(); for (const x of xs) { const k = f(x); if (k) m.set(k, (m.get(k) || 0) + 1) } return [...m].sort((a, b) => b[1] - a[1]) }
// 競争参加資格（法務省）は数が多く毎回同じなので、表には出さず回数だけ
const ROUTINE = /^競争参加資格$/

function renderGov(list, kind) {
  const G = GOV[kind]
  const xs = list.slice().sort((a, b) => fmtDate(b.date).localeCompare(fmtDate(a.date)))
  const routine = xs.filter((x) => ROUTINE.test(x.title || '')), main = xs.filter((x) => !ROUTINE.test(x.title || ''))
  const total = G.amount ? main.reduce((a, x) => a + (x.amount || 0), 0) : 0
  const byAg = tally(main, (x) => x.agency)
  const head = `${main.length.toLocaleString()}件${G.amount && total ? `・合計 ${yen(total)}` : ''}${byAg.length ? `。${byAg.slice(0, 4).map(([k, n]) => `${esc(k)} ${n}件`).join('・')}` : ''}`
  return `<p class="note">${head}${routine.length ? `${main.length ? '。' : ''}ほかに法務省の競争参加資格 ${routine.length}回（${esc(routine.map((x) => fmtDate(x.date).slice(0, 4)).filter(Boolean).join('・'))}）` : ''}</p>
    ${main.length ? `<div class="table-wrap"><table class="text"><thead><tr><th>日付</th><th>名称</th><th>${kind === 'procurement' ? '発注した機関' : '機関'}</th>${G.amount ? '<th class="num">金額</th>' : '<th>対象・部門</th>'}</tr></thead><tbody>
    ${main.slice(0, 200).map((x) => `<tr><td>${esc(fmtDate(x.date))}</td><td>${esc(x.title || '')}${x.gone ? ' <span class="chip">今は元データに無い</span>' : ''}${x.target && G.amount ? `<br><span class="meta">${esc(x.target)}</span>` : ''}${x.note ? `<br><span class="meta">${esc(x.note)}</span>` : ''}</td>
      <td>${esc(x.agency || '')}</td>${G.amount ? `<td class="num">${esc(yen(x.amount))}</td>` : `<td class="meta">${esc([x.target, x.category].filter(Boolean).join('・'))}</td>`}</tr>`).join('')}
    </tbody></table></div>${main.length > 200 ? `<p class="meta">新しい200件を表示（全${main.length.toLocaleString()}件）</p>` : ''}` : ''}
    <p class="meta">${G.note} ${GBIZ_SRC}</p>`
}

function renderPatents(list, r, found) {
  const pf = found?.find((x) => x.src.id === 'workplace')?.list[0] || {}
  const n = { 特許: pf.patents, 意匠: pf.designs, 商標: pf.trademarks }
  const byField = tally(list.filter((x) => x.ip_type === '特許'), (x) => (x.field || '').split('・')[0])
  const xs = list.slice().sort((a, b) => fmtDate(b.filed).localeCompare(fmtDate(a.filed)))
  return `<p class="note">${Object.entries(n).filter(([, v]) => v).map(([k, v]) => `${k} ${Number(v).toLocaleString()}件`).join('・') || `${list.length}件`}${pf.last_patent_filed ? `（いちばん新しい特許の出願 ${esc(fmtDate(pf.last_patent_filed))}）` : ''}。下は種類ごとに出願の新しい40件まで。</p>
    ${byField.length ? `<p class="pills">${byField.slice(0, 8).map(([k, c]) => `<span class="chip">${esc(k)} ${c}</span>`).join('')}</p>` : ''}
    <div class="table-wrap"><table class="text"><thead><tr><th>出願日</th><th>種類</th><th>名称</th><th>分野</th></tr></thead><tbody>
    ${xs.map((x) => `<tr><td>${esc(fmtDate(x.filed))}</td><td>${esc(x.ip_type || '')}</td><td>${x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.reg_no)}</a>` : esc(x.title || x.reg_no)}<br><span class="meta">登録 ${esc(x.reg_no || '')}</span></td><td class="meta">${esc((x.field || '').slice(0, 60))}</td></tr>`).join('')}
    </tbody></table></div><p class="meta">登録された権利（特許庁のデータ。年1回更新）。${GBIZ_SRC}</p>`
}

const num = (v) => v == null ? null : Number(v)
const pctOf = (a, b) => num(a) != null && num(b) ? `${(num(a) / num(b) * 100).toFixed(1)}%（${num(a).toLocaleString()}人／${num(b).toLocaleString()}人）` : ''
// 企業カードの基本情報に足す行（従業員・社会保険の加入者・事業の概要・Webサイト・設立）
function profileRows(p) {
  if (!p) return ''
  const rows2 = []
  if (num(p.employees)) rows2.push(['従業員数', `${num(p.employees).toLocaleString()}人${num(p.employees_male) != null && num(p.employees_female) != null ? `（男性 ${num(p.employees_male).toLocaleString()}・女性 ${num(p.employees_female).toLocaleString()}）` : ''}`])
  if (num(p.insured) != null) rows2.push(['社会保険の加入者', `${num(p.insured).toLocaleString()}人（${num(p.offices)}事業所の被保険者の合計・日本年金機構）`])
  if (p.established) rows2.push(['設立', fmtDate(p.established)])
  if (p.url) rows2.push(['Webサイト', `<a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url.replace(/^https?:\/\//, '').slice(0, 50))}</a>`])
  if (p.business_summary) rows2.push(['事業の概要', esc(String(p.business_summary).replace(/\s+/g, ' ').slice(0, 160)) + (String(p.business_summary).length > 160 ? '…' : '')])
  return rows2.map(([k, v]) => `<dt>${k}</dt><dd>${k === 'Webサイト' ? v : k === '事業の概要' ? v : esc(v)}</dd>`).join('')
}

function renderWorkplace(list) {
  const p = list[0] || {}
  const R = []
  if (num(p.employees)) R.push(['従業員数', `${num(p.employees).toLocaleString()}人${num(p.employees_female) != null && num(p.employees) ? `（女性 ${(num(p.employees_female) / num(p.employees) * 100).toFixed(1)}%）` : ''}`])
  if (num(p.insured) != null) R.push(['社会保険の加入者', `${num(p.insured).toLocaleString()}人・${num(p.offices)}事業所（日本年金機構の適用事業所の被保険者。役員・正社員などで、一人親方や短時間のパートは入らないことが多い）`])
  if (num(p.tenure_regular) ?? num(p.tenure_male) ?? num(p.tenure_female)) R.push(['平均勤続年数', [p.tenure_regular != null && `正社員 ${num(p.tenure_regular)}年`, p.tenure_male != null && `男性 ${num(p.tenure_male)}年`, p.tenure_female != null && `女性 ${num(p.tenure_female)}年`].filter(Boolean).join('・')])
  if (num(p.wp_avg_age)) R.push(['従業員の平均年齢', `${num(p.wp_avg_age)}歳`])
  if (num(p.overtime_hours) != null) R.push(['月平均の残業', `${num(p.overtime_hours)}時間`])
  if (num(p.female_ratio) != null) R.push(['女性の割合', `${num(p.female_ratio)}%`])
  if (num(p.managers)) R.push(['女性管理職', pctOf(p.female_managers, p.managers)])
  if (num(p.officers)) R.push(['女性役員', pctOf(p.female_officers, p.officers)])
  if (num(p.leave_eligible_male)) R.push(['男性の育休取得', pctOf(p.leave_taken_male, p.leave_eligible_male)])
  if (num(p.leave_eligible_female)) R.push(['女性の育休取得', pctOf(p.leave_taken_female, p.leave_eligible_female)])
  if (p.qualification_grade && /[A-D]/.test(p.qualification_grade)) R.push(['全省庁統一資格の等級', `${p.qualification_grade.replace(/、+$/, '')}（物品製造・物品販売・役務・物品買受けの順）`])
  if (p.business_summary) R.push(['事業の概要', String(p.business_summary).slice(0, 400)])
  return `${R.length ? `<dl class="kv">${R.map(([k, v]) => `<dt>${esc(k)}</dt><dd>${esc(v)}</dd>`).join('')}</dl>` : '<p class="meta">この会社の職場の情報はまだ公表されていません。</p>'}
    <p class="meta">職場の情報は厚生労働省「しょくばらぼ」・女性活躍推進企業データベースなどへの会社の届出、社会保険の加入者は日本年金機構の適用事業所の情報（半年ごと）。${GBIZ_SRC}</p>`
}

// 会社を問わない一覧（例: 優良工事表彰、DX認定の建設会社、関西の工務店の補助金、ドローンの特許）
const GOV_TITLE_WORDS = ['DX', 'くるみん', 'えるぼし', 'なでしこ', '健康経営', 'ユースエール', '地域未来牽引', '事業継続力', '経営力向上', '事業再構築', 'ものづくり', 'IT導入', '働き方改革', '業務改善', '省エネ', '住宅', 'リフォーム', 'BIM', '解体', '除染', '港湾', '防衛', 'キャリアアップ', '人材開発', '雇用調整']
let govCache = new Map()
const loadGov = (file) => { if (!govCache.has(file)) govCache.set(file, readParquet(file).catch(() => [])); return govCache.get(file) }

async function showGovList(P, raw, intent) {
  hits = []
  const flat = raw.replace(/\s/g, '')
  const patents = intent === 'patents'
  const kind = GOV_KIND[intent]
  const all = await loadGov(patents ? 'gbiz_patent_construction.parquet' : GOV[kind].file)
  // 会社の絞り込み: 業界区分・地域・業種（建設業許可）
  const members = P.categories.length ? new Set(P.categories.flatMap((c) => groups.find((g) => g.id === c.id)?.members || []).map((m) => m.corp_no)) : null
  const abbrs = new Set(P.trades.map((t) => t.abbr))
  const okCorp = (c) => {
    if (members && !members.has(c)) return false
    const i = byCorp.get(c); if (i == null) return false
    const r = rows[i]
    if (P.prefSet && !P.prefSet.has(r.pref_name)) return false
    if (abbrs.size && !(r.kyoka_trades || '').split(',').some((a) => abbrs.has(a.replace(/特$/, '')))) return false
    return true
  }
  // 名称の絞り込み: よく聞かれる語と、テーマの語（ドローン・BIM など）。「優良工事」「優秀工事」は同じものとして扱う
  const words = GOV_TITLE_WORDS.filter((w) => flat.normalize('NFKC').toUpperCase().includes(w.toUpperCase()))
  // 業界のテーマ（工務店・ハウスメーカーなど）は社名で絞る。それ以外のテーマ（ドローン・BIM など）は名称で絞る
  const nameWords = []
  for (const m of P.matches) {
    if (!m.items.some((x) => x.type === 'theme') || m.items.some((x) => x.type === 'category')) continue
    const t = m.items.find((x) => x.type === 'theme')
    const tid = t.ref?.id ?? t.id
    if (THEME_NAME_WORDS[tid]) nameWords.push(...THEME_NAME_WORDS[tid])
    else if (!['super_general', 'general'].includes(tid)) words.push(m.word)
  }
  const koji = /優良工事|優秀工事|工事成績|顕彰/.test(flat)
  let xs = all.filter((x) => okCorp(x.corp_no) && (!nameWords.length || nameWords.some((w) => (rows[byCorp.get(x.corp_no)]?.name || '').includes(w))))
  if (!patents) xs = xs.filter((x) => !ROUTINE.test(x.title || '') || /競争参加資格/.test(flat))
  if (koji) xs = xs.filter((x) => /工事|顕彰/.test(x.title || ''))
  const nk = (t) => String(t || '').normalize('NFKC').toUpperCase()  // 「ＤＸ認定制度」も「DX」で当たるように
  if (words.length) xs = xs.filter((x) => words.some((w) => nk(x.title).includes(nk(w)) || nk(x.field).includes(nk(w))))
  const dateOf = (x) => fmtDate(patents ? x.filed : x.date)
  xs = xs.slice().sort((a, b) => dateOf(b).localeCompare(dateOf(a)))
  const what = patents ? '特許・意匠・商標' : GOV[kind].what
  const place = [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・')
  const who = [...P.categories.map((c) => c.name), ...P.trades.map((t) => t.name), ...P.themes.filter((t) => THEME_NAME_WORDS[t.id]).map((t) => t.name)].join('・')
  const title = `${place ? place + 'の' : ''}${who ? who + 'の' : '建設関連の会社の'}${words.length ? '「' + [...new Set(words)].join('・') + '」の' : koji ? '優良工事・優秀工事の' : ''}${what}`
  const years = new Map()
  for (const x of xs) { const y = dateOf(x).slice(0, 4); if (y >= '2015') years.set(y, (years.get(y) || 0) + 1) }
  const yr = [...years].sort((a, b) => a[0].localeCompare(b[0]))
  const byCo = tally(xs, (x) => x.corp_no)
  const byAg = tally(xs, (x) => patents ? x.ip_type : x.agency)
  const byTitle = patents ? tally(xs.filter((x) => x.ip_type === '特許'), (x) => (x.field || '').split('・')[0]) : tally(xs, (x) => String(x.title || '').replace(/[［\[][^］\]]*[］\]]|令和[０-９\d]+(－[０-９\d]+)?年度|第[一二三四五六七八九十\d]+回/g, '').trim().slice(0, 30))
  const amount = !patents && GOV[kind].amount
  // 合計は国の補助金を配る側の団体（数兆円）に引っ張られるので、一覧では1件の中央値を出す
  const amts = amount ? xs.map((x) => x.amount).filter((v) => v > 0).sort((a, b) => a - b) : []
  const median = amts.length ? amts[Math.floor(amts.length / 2)] : 0
  const cname = (c) => corpName(c) || c
  resultsEl.innerHTML = `<article class="answer">
    <p class="eyebrow">国とのかかわり（Gビズインフォ）</p>
    <h2>${esc(title)} <span class="meta">${xs.length.toLocaleString()}件・${byCo.length.toLocaleString()}社${median ? `・1件の中央値 ${esc(yen(median))}` : ''}</span></h2>
    ${xs.length ? `<div class="viz-grid">
      ${yr.length > 1 ? columnChart(yr.map(([y, n]) => ({ label: y, value: n })), { title: `年ごとの件数（${patents ? '出願日' : '日付'}）`, fmt: (v) => v + '件', color: '#b45309' }) : ''}
      ${barChart(byCo.slice(0, 10).map(([c, n]) => ({ label: cname(c), value: n })), { title: '件数の多い会社', fmt: (v) => v + '件', color: '#92400e' })}
      ${barChart(byTitle.slice(0, 10).map(([k, n]) => ({ label: k, value: n })), { title: patents ? '特許の分野' : '多い名称', fmt: (v) => v + '件', color: '#a16207' })}
      ${barChart(byAg.slice(0, 8).map(([k, n]) => ({ label: k, value: n })), { title: patents ? '種類' : '機関', fmt: (v) => v + '件', color: '#78350f' })}
    </div>
    <div class="table-wrap"><table class="text"><thead><tr><th>${patents ? '出願日' : '日付'}</th><th>会社</th><th>名称</th><th>${patents ? '種類・分野' : '機関'}</th>${amount ? '<th class="num">金額</th>' : ''}</tr></thead><tbody>
    ${xs.slice(0, 100).map((x) => `<tr><td>${esc(dateOf(x))}</td><td>${corpButton(x.corp_no, cname(x.corp_no))}</td><td>${patents && x.url ? `<a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title || x.reg_no)}</a>` : esc(x.title || '')}${x.target && !patents ? `<br><span class="meta">${esc(x.target)}</span>` : ''}</td>
      <td class="meta">${esc(patents ? `${x.ip_type}・${(x.field || '').slice(0, 30)}` : x.agency || '')}</td>${amount ? `<td class="num">${esc(yen(x.amount))}</td>` : ''}</tr>`).join('')}
    </tbody></table></div>${xs.length > 100 ? `<p class="meta">新しい100件を表示（全${xs.length.toLocaleString()}件）</p>` : ''}` : '<p>当てはまるものが見つかりませんでした。言葉を減らすか、会社名をつけて聞いてみてください。</p>'}
    <p class="meta">${patents ? '特許は会社ごとに種類別の新しい40件までを載せています（件数の合計は企業カードの「特許」タブ）。' : GOV[kind].note} ${GBIZ_SRC}</p>
  </article>`
  const items = []
  if (byCo[0]) items.push({ q: `${cname(byCo[0][0])}の${patents ? '特許' : intent === 'awards' ? '表彰' : intent === 'subsidy' ? '補助金' : intent === 'procurement' ? '国の調達' : 'DX認定'}`, why: `いちばん多い会社（${byCo[0][1]}件）` })
  if (intent !== 'awards') items.push({ q: '優良工事表彰', why: '国の機関から工事をほめられた会社' })
  if (intent !== 'certifications') items.push({ q: 'DX認定を受けた建設会社', why: '経済産業省のDX認定' })
  if (intent !== 'subsidy') items.push({ q: `${place ? place + 'の' : ''}工務店の補助金`, why: '中小の建設会社が使っている補助金' })
  if (intent !== 'patents') items.push({ q: 'ドローンの特許', why: '技術の言葉で特許を探す' })
  const nb = nextBox(items)
  if (nb) resultsEl.append(nb)
  statusEl.textContent = `${what} ${xs.length.toLocaleString()}件`
}

// 政策保有株式（特定投資株式）: 貸借対照表計上額の大きい順。相手も当社株を持つ（持ち合い）に印
function renderCrossholdings(list) {
  const p = [...new Set(list.map((x) => x.period))].sort().at(-1)
  const xs = list.filter((x) => x.period === p).sort((a, b) => (b.amount ?? -1) - (a.amount ?? -1))
  return `<p class="note">${esc(p)}期末の有報。${xs.filter((x) => x.mutual).length}銘柄は相手も当社の株を持っています（持ち合い）。</p><div class="table-wrap"><table class="text"><thead><tr><th>銘柄</th><th class="num">計上額（百万円）</th><th class="num">株数</th><th>保有目的</th></tr></thead><tbody>
    ${xs.map((x) => `<tr><td>${x.issuer_corp_no && byCorp.has(x.issuer_corp_no) ? corpButton(x.issuer_corp_no, x.name) : esc(x.name)}${x.mutual ? ' <span class="chip strong">持ち合い</span>' : ''}${x.kind === 'みなし保有株式' ? ' <span class="chip">みなし</span>' : ''}</td><td class="num">${x.amount != null ? Math.round(x.amount).toLocaleString() : ''}</td><td class="num">${x.shares != null ? Math.round(x.shares).toLocaleString() : ''}</td><td class="meta">${esc((x.purpose || '').slice(0, 120))}</td></tr>`).join('')}
  </tbody></table></div><p class="meta">出典: 有価証券報告書「株式の保有状況」（EDINET）。</p>`
}

// 沿革: 年表
function renderHistory(list) {
  const xs = list.slice().sort((a, b) => String(b.ym).localeCompare(String(a.ym)))
  return `<ol class="history">${xs.map((x) => `<li><time>${esc(String(x.ym || '').replace('-', '.'))}</time><span>${esc(x.event)}</span></li>`).join('')}</ol>`
}

// 役員の氏名: 押すとその人の検索。ほかの会社でも役員なら「兼任」を添える
function personCell(x) {
  const p = rel.byOfficer.get(x.corp_no + '|' + String(x.name || '').replace(/[\s　]+/g, ''))
  const others = p ? [...new Set(p.roles.map((r) => r.corp_no))].filter((c) => c !== x.corp_no) : []
  return `<button type="button" class="link" data-goto="${esc(p?.name || x.name)}">${esc(x.name)}</button>${others.length ? ` <span class="chip">兼任 ${others.map((c) => esc(corpName(c))).join('・')}</span>` : ''}`
}
const corpName = (c) => { const i = byCorp.get(c); return onto?.companyByCorp.get(c)?.short || (i == null ? c : rows[i].name.replace(CORP_WORDS, '')) }
const corpButton = (c, label) => byCorp.has(c) ? `<button type="button" class="link" data-goto="${esc(rows[byCorp.get(c)].name)}">${esc(label || corpName(c))}</button>` : esc(label || corpName(c))

// 人: 役職（会社ごと）、兼任、略歴に出てくる会社
// ---------- 人を聞く質問 ----------
// 「積水ハウスの松村常務」: 会社＋姓＋役職。「鹿島の社長」: 会社＋役職。「大村さんの経歴」「仲井社長」: 姓＋敬称/役職。「佐藤俊美」: 氏名
const KANA_KANJI = /^[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}ー々]{1,5}$/u
function personQuery(P) {
  const corps = P.companies.map((c) => c.corp_no)
  if (P.people.length && !P.categories.length) {
    const inCorp = corps.length ? P.people.filter((p) => p.roles.some((r) => corps.includes(r.corp_no))) : P.people
    return { people: inCorp.length ? inCorp : P.people, corps, titles: P.titles }
  }
  const asksPerson = P.titles.length || P.honorific
  if (!asksPerson) return null
  // 辞書に無い会社（例: ノバックの山田社長）: 残りの語のうち社名と完全に一致するもの
  const rest = [...P.rest]
  if (!corps.length && rows.length && rest.length >= 2) {
    nameKeys ??= normLines(rows.map((r) => r.name)).map((n) => n.replace(CORP_WORDS, '').replace(/ /g, ''))
    for (const t of rest) {
      const k = norm(t).replace(CORP_WORDS, '').replace(/ /g, '')
      if (k.length < 2) continue
      const idx = []
      for (let i = 0; i < nameKeys.length; i++) if (nameKeys[i] === k) idx.push(i)
      if (idx.length) { idx.sort((a, b) => (rows[b].sec_code ? 1 : 0) - (rows[a].sec_code ? 1 : 0)); corps.push(rows[idx[0]].corp_no); rest.splice(rest.indexOf(t), 1); break }
    }
  }
  // 姓は役職・敬称のすぐ前（松村常務・大村さん）か、「社長の大村」のようにすぐ後ろにある語だけ（「社長交代」の「交代」は姓にしない）
  const marks = P.matches.filter((m) => m.items.some((x) => x.type === 'ptitle' || x.type === 'honorific'))
  const nextTo = (t) => {
    const i = P.text.indexOf(t), e = i + t.length
    return marks.some((m) => m.start === e || (P.text[m.end] === 'の' && m.end + 1 === i))
  }
  // 「東京支店長」「営業部長」: 支店長・部長などのすぐ前の語は姓ではなく所属（地名・部署名）
  const quals = [], amb = []
  for (const m of P.matches.filter((m) => m.items.some((x) => x.type === 'ptitle' && x.ref.qualify))) {
    // 地名（東京・九州）や辞書の語（人事など）が前にあればそれを、無ければ辞書に無い語（名古屋・設計）を所属とみる
    const prev = P.matches.find((x) => x.end === m.start && !x.items.some((y) => ['company', 'ptitle', 'honorific', 'person'].includes(y.type)))
    if (prev) { quals.push(prev.word); continue }
    const w = rest.find((t) => { const i = P.text.indexOf(t); return i >= 0 && i + t.length === m.start })
    if (w) amb.push(w)
  }
  const surname = rest.filter((t) => KANA_KANJI.test(t) && nextTo(t)).at(-1) || null
  // 辞書に無い語（「松村部長」の松村、「名古屋支店長」の名古屋）は、まず姓として、いなければ所属として探す
  let alt = null
  if (amb.includes(surname)) alt = { surname: rest.filter((t) => KANA_KANJI.test(t) && nextTo(t) && !amb.includes(t)).at(-1) || null, quals: [...quals, ...amb] }
  else quals.push(...amb)
  if (!surname && !(corps.length && P.titles.length)) return null  // 「積水ハウスの役員」などは企業カードの役員タブ
  return { surname, corps, titles: P.titles, quals, alt }
}

const squash = (n) => String(n || '').replace(/[\s　]+/g, '')
const titleHit = (title, titles, outside = false) => !titles.length || titles.some((t) => (t.id === 'outside' && outside) || t.match.some((m) => String(title || '').includes(m)) && !(t.exclude || []).some((x) => String(title || '').includes(x)))

async function showPersonQuery(pq) {
  if (pq.people) return showPeople(pq.people, { titles: pq.titles })
  let r = await personCands(pq)
  if (pq.alt && !r.withTitle.length) {
    const pq2 = { ...pq, ...pq.alt, alt: null }, r2 = await personCands(pq2)
    if (r2.withTitle.length || !r.list.length) { pq = pq2; r = r2 }
  }
  const { withTitle, S } = r
  let { list } = r
  const label = `${pq.corps.length ? pq.corps.map(corpName).join('・') + 'の' : ''}${pq.surname ? `「${pq.surname}」` : ''}${(pq.quals || []).join('')}${pq.titles.map((t) => t.name).join('・')}`
  if (withTitle.length) list = withTitle
  if (pq.titles.length && list.some((v) => v.now)) list = list.filter((v) => v.now)  // 役職で聞かれたら今の人を（いなければ過去の人）
  list.sort((a, b) => (b.now ? 1 : 0) - (a.now ? 1 : 0))
  if ((pq.quals || []).length && !withTitle.length) list = []
  // 「竹中工務店の執行役員」のように会社＋役職だけで大勢いるときは、その会社の一覧（執行役員・役員のタブ）を開く
  if (list.length > 30 && pq.corps.length === 1 && !pq.surname && byCorp.has(pq.corps[0])) {
    hits = []
    const officerOnly = pq.titles.every((t) => ['officer', 'md', 'senior_md', 'vice_president'].includes(t.id)) && (S?.byCorp.get(pq.corps[0]) || []).length
    statusEl.textContent = `${label}は${list.length}人います（一覧）`
    resultsEl.innerHTML = ''
    resultsEl.appendChild(resultItem(rows[byCorp.get(pq.corps[0])], { focus: officerOnly ? 'execs' : 'officers', open: true }))
    return
  }
  if (list.length && list.length <= 30) return showPeople(list.map((v) => v.p), { heading: `${label}の候補`, titles: pq.titles, surname: pq.surname, titleMissing: pq.titles.length && !withTitle.length })
  return showPersonNotFound(pq, label, list.length)
}

// 人の候補: 今の役員（最新の有報）→ 過去の役員（役員の変遷）→ 執行役員（有報の注記）・部長・支店長（人事異動）
async function personCands(pq) {
  const [officers, changes] = await Promise.all([detailIndex('officer_construction.parquet'), detailIndex('officer_change_construction.parquet')])
  const cands = new Map()  // 氏名 -> 人
  const nameOk = (n) => !pq.surname || squash(n).startsWith(pq.surname) || (pq.surname.length >= 3 && squash(n).includes(pq.surname))
  const corpsToSee = pq.corps.length ? pq.corps : [...new Set(rel.people.flatMap((p) => p.roles.map((r) => r.corp_no)))]
  for (const c of corpsToSee) {
    for (const x of officers?.get(c) || []) {
      if (!nameOk(x.name)) continue
      const p = rel.byOfficer.get(c + '|' + squash(x.name)) || { id: squash(x.name), name: squash(x.name), birth_ym: x.birth_ym, roles: [{ corp_no: c, title: x.title, period: x.period, outside: x.outside }], career_corps: [] }
      cands.set(p.id, { p, now: true, titleOk: titleHit(x.title, pq.titles, x.outside) })
    }
    for (const x of changes?.get(c) || []) {
      if (!nameOk(x.name) || [...cands.values()].some((v) => v.p.name === squash(x.name))) continue
      const id = 'past|' + c + '|' + squash(x.name)
      const v = cands.get(id) || { p: { id, name: squash(x.name), birth_ym: '', roles: [], career_corps: [], past: true }, now: false, titleOk: false }
      v.p.roles.push({ corp_no: c, title: x.title_after || x.title_before, period: x.period, change: x.change })
      v.titleOk ||= titleHit(x.title_after || x.title_before, pq.titles)
      cands.set(id, v)
    }
  }
  // 執行役員（有報の注記）・部長・支店長（人事異動）
  const S = await loadStaff().catch(() => null)
  const qualOk = (t) => !(pq.quals || []).length || pq.quals.every((q) => squash(t).includes(squash(q)))
  // 社長・常務などは役位で、支店長・部長などは担当（「東京支店長」）まで見る（子会社の「代表取締役社長」を社長にしない）
  const roleHit = (h) => !pq.titles.length || pq.titles.some((t) => titleHit(t.qualify ? `${h.title || ''} ${h.duty || ''}` : h.title, [t])) && qualOk(`${h.title || ''} ${h.duty || ''}`)
  for (const c of pq.corps.length ? pq.corps : [...(S?.byCorp.keys() || [])]) {
    for (const p of S?.byCorp.get(c) || []) {
      if (!nameOk(p.name)) continue
      // 役職で聞かれたら、今の職で合うか（「東京支店長」なら担当に「東京」があるか）。合わなければ過去の職でも見る
      const hitNow = roleHit(p.roles[0])
      const hitPast = !hitNow && p.history.some(roleHit)
      if ((pq.quals || []).length && !hitNow && !hitPast) continue
      const dup = [...cands.values()].find((v) => v.p.name === p.name && v.p.roles.some((x) => x.corp_no === c))
      if (dup) { dup.p.history ??= p.history; dup.titleOk ||= hitNow; continue }
      cands.set(p.id, { p, now: p.now && hitNow, titleOk: hitNow || hitPast })
    }
  }
  const list = [...cands.values()]
  return { list, withTitle: list.filter((v) => v.titleOk), S }
}

// 見つからないとき: 理由（有報の役員欄に載る人の範囲）と、ニュース見出し・外部検索・役員一覧
async function showPersonNotFound(pq, label, many) {
  hits = []
  const corp = pq.corps[0]
  const co = corp ? corpName(corp) : ''
  const news = (await loadNews()).filter((x) => pq.surname && x.title.includes(pq.surname) && (!corp || (x.corp_nos || '').includes(corp) || x.title.includes(co))).slice(0, 20)
  const ext = [co, pq.surname, (pq.quals || []).join("") + pq.titles.map((t) => t.name).join(" ")].filter(Boolean).join(" ")
  statusEl.textContent = many ? `${label}に当たる人が${many}人いて絞れません` : `${label}はDBに見つかりませんでした`
  resultsEl.innerHTML = `<article class="answer person"><p class="eyebrow">人を探す</p>
    <h2>${many ? `${esc(label)}に当たる人が${many}人います` : `${esc(co ? co + 'の' : '')}${pq.surname ? `「${esc(pq.surname)}」` : ''}${esc((pq.quals || []).join(''))}${pq.titles.length ? esc(pq.titles.map((t) => t.name).join('・')) : 'さん'}は見つかりませんでした`}</h2>
    ${many ? '<p>会社名も入れると絞れます（例: 鹿島の佐藤社長）。</p>' : `<p>${await staffCoverage(corp, co, pq)}</p>`}
    ${news.length ? `<h3>見出しに「${esc(pq.surname)}」が出てくるニュース</h3><ul class="news-list">${news.map((x) => `<li><span class="meta">${esc(fmtDate(x.date))} ${esc(x.media)}</span> <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a></li>`).join('')}</ul>` : ''}
    <p class="topic-links">
      <a href="https://www.google.com/search?q=${encodeURIComponent(ext)}" target="_blank" rel="noopener">Web検索「${esc(ext)}」</a>
      <a href="https://news.google.com/search?q=${encodeURIComponent(ext)}&hl=ja&gl=JP&ceid=JP:ja" target="_blank" rel="noopener">ニュース</a>
      ${co ? `<a href="https://www.google.com/search?q=${encodeURIComponent(co + ' 役員一覧 執行役員')}" target="_blank" rel="noopener">${esc(co)}の役員一覧（会社サイト）</a>` : ''}
    </p></article>`
  if (corp && byCorp.has(corp)) resultsEl.appendChild(resultItem(rows[byCorp.get(corp)], { focus: 'officers', open: true }))
  resultsEl.append(aiBox(qInput.value, [corp && byCorp.has(corp) ? companyText(rows[byCorp.get(corp)]) : '', `DBの有報の役員欄（取締役・監査役）・執行役員の一覧（有報の注記）・人事異動のお知らせには ${label} が見つからない。Webで調べて答えてほしい。`].filter(Boolean).join('\n'), true))
}

async function showPeople(people, opt = {}) {
  hits = []
  const officers = await detailIndex('officer_construction.parquet')
  statusEl.textContent = opt.heading ? (people.length === 1 ? `${opt.heading.replace(/の候補$/, '')}: ${people[0].name}` : `${opt.heading}（${people.length}人）`) : people.length > 1 ? `同じ名前の人が${people.length}人います` : `${people[0].name}（${people[0].staff ? '執行役員・幹部' : '有報の役員'}）`
  const allNews = await loadNews()
  const newsOf = (p) => allNews.filter((x) => x.title.includes(p.name) || (p.name.length >= 3 && p.roles.some((r) => (x.corp_nos || '').includes(r.corp_no)) && x.title.includes(p.name.slice(0, 2)) && /人事|社長|就任|役員|昇格/.test(x.title))).slice(0, 8)
  const latestPeriod = (() => { const d = new Date(); d.setMonth(d.getMonth() - 18); return d.toISOString().slice(0, 7) })()
  resultsEl.innerHTML = people.map((p) => {
    const careers = p.roles.map((r) => (officers?.get(r.corp_no) || []).find((x) => String(x.name).replace(/[\s　]+/g, '') === p.name)?.career).filter(Boolean)
    return `<article class="answer person"><p class="eyebrow">${p.staff ? '人（執行役員・幹部）' : '人（有報の役員欄）'}</p>
      <h2>${esc(p.name)} <span class="meta">${p.birth_ym ? esc(p.birth_ym.replace('-', '年') + '月生まれ') : ''}</span></h2>
      <ul class="roles">${p.roles.map((r) => `<li>${corpButton(r.corp_no)} <span class="meta">${r.change ? `<span class="badge ${r.change === '新任' ? 'in' : r.change === '退任' ? 'out' : 'move'}">${esc(r.change)}</span>` : ''}${esc(r.title || '')}${r.duty ? ' ' + esc(r.duty) : ''}${r.outside ? '（社外）' : ''}・${r.label ? esc(r.label) : `${esc(r.period)}期の有報`}${!r.change && !r.label && r.period < latestPeriod ? '（当時。その後の有報なし）' : ''}${r.url ? ` <a href="${esc(r.url)}" target="_blank" rel="noopener">出典</a>` : ''}</span></li>`).join('')}</ul>
      ${p.history?.length > 1 ? `<details${people.length === 1 ? ' open' : ''}><summary>経歴（有報の注記・人事異動から）</summary><ol class="history">${p.history.map((h) => `<li><time>${esc(h.when)}</time><span>${corpName(h.corp_no)} ${esc(h.title || '')}${h.duty ? ' ' + esc(h.duty) : ''}${h.url ? ` <a href="${esc(h.url)}" target="_blank" rel="noopener">出典</a>` : ''}</span></li>`).join('')}</ol></details>` : ''}
      ${p.career_corps.length ? `<p>略歴に出てくる会社: ${p.career_corps.map((c) => corpButton(c)).join('、')}</p>` : ''}
      ${careers[0] ? `<details${people.length === 1 ? ' open' : ''}><summary>略歴</summary><p class="career">${esc(careers[0])}</p></details>` : ''}
      ${(() => { const ns = newsOf(p); return ns.length ? `<h3>関連する見出し</h3><ul class="news-list">${ns.map((x) => `<li><span class="meta">${esc(fmtDate(x.date))} ${esc(x.media)}</span> <a href="${esc(x.url)}" target="_blank" rel="noopener">${esc(x.title)}</a></li>`).join('')}</ul>` : '' })()}
    </article>`
  }).join('') + `${opt.titleMissing ? `<p class="meta">「${esc(opt.titles.map((t) => t.name).join('・'))}」の役職の人は見つからなかったので、名前が合う人を出しています。</p>` : ''}<p class="meta">取締役・監査役は有報の「役員の状況」から、氏名と生年月が同じ人を同一人物としてまとめています。執行役員は有報の注記、部長・支店長は各社の人事異動のお知らせから（こちらは生年月が無いので、同じ会社・同じ氏名の人を同一人物としています）。出典: 各社の有価証券報告書（EDINET）・各社サイト。</p>`
  resultsEl.append(aiBox(qInput.value, people.map((p) => `${p.name}${p.birth_ym ? `（${p.birth_ym}生）` : ''}: ` + p.roles.map((r) => `${corpName(r.corp_no)} ${r.title}${r.duty ? ' ' + r.duty : ''}${r.outside ? '（社外）' : ''}（${r.label || r.period + '期の有報'}）`).join(' / ')).join('\n'), false))
}

// ---------- 執行役員・部長・支店長（有報の注記＋人事異動） ----------
let staffP = null, staffFilesP = null
function loadStaffFiles() {
  return staffFilesP ??= Promise.all([readParquet('exec_construction.parquet').catch(() => []), readParquet('jinji_construction.parquet').catch(() => [])])
}
function loadStaff() {
  staffP ??= loadStaffFiles().then(([ex, jj]) => {
    const all = []
    for (const x of ex) all.push({ corp_no: x.corp_no, name: squash(x.name), title: x.title, duty: x.duty || '', when: x.period, label: `${x.period}期の有報（執行役員の一覧）`, src: 'exec' })
    for (const x of jj) {
      const d = fmtDate(x.effective_on || x.announced_on)
      all.push({ corp_no: x.corp_no, name: squash(x.name), title: x.post_new || '', duty: '', when: d, url: x.url, src: 'jinji',
        label: `人事異動 ${d}付${x.post_old ? `（前: ${x.post_old}）` : ''}` })
    }
    const latestExec = new Map()
    for (const r of all) if (r.src === 'exec' && !(latestExec.get(r.corp_no) >= r.when)) latestExec.set(r.corp_no, r.when)
    const people = new Map()
    for (const r of all) {
      const k = r.corp_no + '|' + r.name
      if (!people.has(k)) people.set(k, { id: 's|' + k, name: r.name, birth_ym: '', roles: [], career_corps: [], history: [], staff: true })
      people.get(k).history.push(r)
    }
    const byCorp = new Map(), list = []
    for (const p of people.values()) {
      p.history.sort((a, b) => String(b.when).localeCompare(String(a.when)))
      const r = p.history[0]
      p.now = r.src === 'jinji' || r.when === latestExec.get(r.corp_no)
      p.roles = [{ corp_no: r.corp_no, title: r.title, duty: r.duty, period: r.when, url: r.url, label: r.label + (p.now ? '' : '（当時。その後の一覧に名前なし）') }]
      // 今は取締役の人（有報の役員の表にいる）は、そちらに経歴として付ける
      const d = rel.byOfficer.get(p.roles[0].corp_no + '|' + p.name)
      if (d) { d.history ??= p.history; continue }
      list.push(p)
      if (!byCorp.has(r.corp_no)) byCorp.set(r.corp_no, [])
      byCorp.get(r.corp_no).push(p)
    }
    return { rows: all, people: list, byCorp, latestExec }
  })
  return staffP
}

// 見つからないときの説明: その会社について、どこまで載っているか
async function staffCoverage(corp, co, pq) {
  const S = await loadStaff().catch(() => null)
  const who = `${pq.surname ? `「${esc(pq.surname)}」姓の` : ''}${esc((pq.quals || []).join(''))}${esc(pq.titles.map((t) => t.name).join('・'))}`
  if (!corp) return `このDBの人は、取締役・監査役（有報の役員欄）、取締役でない執行役員（有報の注記）、部長・支店長など（各社の人事異動のお知らせ）です。会社名を入れると、その会社について探します。`
  const ex = (S?.rows || []).filter((r) => r.corp_no === corp && r.src === 'exec').map((r) => r.when).sort()
  const jj = (S?.rows || []).filter((r) => r.corp_no === corp && r.src === 'jinji').map((r) => r.when).sort()
  const off = ((await detailIndex('officer_change_construction.parquet'))?.get(corp) || []).map((x) => x.period).sort()[0]
  const parts = [`取締役・監査役（有報の役員欄${off ? `、${esc(off)}期〜` : ''}）`]
  parts.push(ex.length ? `執行役員（有報の注記、${esc(ex[0])}期〜${esc(ex.at(-1))}期）` : '執行役員の一覧（この会社の有報の注記には載っていません）')
  parts.push(jj.length ? `人事異動のお知らせ（${jj.length}人分、${esc(jj[0])}〜${esc(jj.at(-1))}）` : '人事異動のお知らせ（この会社の分はまだ取れていません）')
  return `${esc(co)}について、${parts.join('、')}を探しましたが、${who || '該当する人'}は見つかりませんでした。部長・支店長は、会社が人事異動を公表していて、このDBが取れた分だけ載っています。`
}

function staffName(x) { return `<button type="button" class="link" data-goto="${esc(squash(x.name))}">${esc(x.name)}</button>` }

function renderExecs(list) {
  const periods = [...new Set(list.map((x) => x.period))].sort().reverse()
  const prev = new Map(list.filter((x) => x.period === periods[1]).map((x) => [squash(x.name), x]))
  const cur = list.filter((x) => x.period === periods[0])
  const gone = periods[1] ? [...prev.values()].filter((x) => !cur.some((y) => squash(y.name) === squash(x.name))) : []
  return `<p class="note">${esc(periods[0])}期の有報の注記（取締役を兼ねない執行役員）。${periods.length > 1 ? `${esc(periods.at(-1))}期から${periods.length}期分あります。` : ''}</p><div class="table-wrap"><table class="text"><thead><tr><th>役位</th><th>氏名</th><th>担当</th><th>前の期</th></tr></thead><tbody>
    ${cur.map((x) => { const p = prev.get(squash(x.name)); return `<tr><td>${esc(x.title)}</td><td>${staffName(x)}</td><td>${esc(x.duty || '')}</td>
      <td class="meta">${!periods[1] ? '' : !p ? '<span class="badge in">新任</span>' : p.title !== x.title || p.duty !== x.duty ? `${esc(p.title)} ${esc(p.duty || '')}` : '同じ'}</td></tr>` }).join('')}
  </tbody></table></div>${gone.length ? `<p class="meta">前の期の一覧から外れた人（取締役になった人を含む）: ${gone.map((x) => `${staffName(x)}（${esc(x.title)}）`).join('、')}</p>` : ''}`
}

function renderJinji(list) {
  const xs = list.slice().sort((a, b) => fmtDate(b.effective_on || b.announced_on).localeCompare(fmtDate(a.effective_on || a.announced_on)))
  const days = [...new Set(xs.map((x) => fmtDate(x.effective_on || x.announced_on)))]
  return days.slice(0, 40).map((d, i) => {
    const ys = xs.filter((x) => fmtDate(x.effective_on || x.announced_on) === d)
    return `<details class="period"${i === 0 ? ' open' : ''}><summary><b>${esc(d)}付</b> <span class="meta">${ys.length}人</span> ${ys[0].url ? `<a href="${esc(ys[0].url)}" target="_blank" rel="noopener">お知らせ</a>` : ''}</summary>
      <div class="table-wrap"><table class="text"><thead><tr><th>新しい職</th><th>氏名</th><th>前の職</th></tr></thead><tbody>
      ${ys.map((x) => `<tr><td>${esc(x.post_new || '')}</td><td>${staffName(x)}</td><td class="meta">${esc(x.post_old || '')}</td></tr>`).join('')}</tbody></table></div></details>`
  }).join('') + '<p class="meta">各社の「人事異動」「役員人事」のお知らせから、新しい職・氏名・前の職だけを取り出したものです。</p>'
}

function renderOfficers(list) {
  const period = list[0]?.period || ''
  return `<p class="note">${esc(period)}期の有報より</p><div class="table-wrap"><table class="text"><thead><tr><th>役職</th><th>氏名</th><th>生年月</th><th>社外</th><th>所有株式</th><th>略歴</th></tr></thead><tbody>
    ${list.map((x) => `<tr><td>${esc(x.title)}</td><td>${personCell(x)}</td><td>${esc(x.birth_ym || '')}</td><td>${x.outside ? '社外' : ''}</td>
      <td>${x.shares != null ? Number(x.shares).toLocaleString() : ''}</td>
      <td>${x.career ? `<details><summary>見る</summary>${esc(x.career)}</details>` : ''}</td></tr>`).join('')}
  </tbody></table></div>`
}

function renderSegments(list) {
  const periods = [...new Set(list.map((x) => x.period))].sort().reverse().slice(0, 10)
  const names = [...new Set(list.filter((x) => periods.includes(x.period)).map((x) => x.segment))]
  const val = new Map(list.map((x) => [x.segment + '|' + x.period, x]))
  const oku = (v) => v == null ? '' : (v / 1e8).toLocaleString(undefined, { maximumFractionDigits: 0 }) + '億'
  const xs = [...periods].reverse()
  const top = names.filter((n) => xs.some((p) => val.get(n + '|' + p)?.revenue)).slice(0, SERIES.length)
  const seg = { xs, series: top.map((n, i) => ({ name: n, color: SERIES[i], points: xs.map((p) => ({ x: p, y: val.get(n + '|' + p)?.revenue ?? null })) })) }
  return `${top.length && xs.length > 1 ? `<p class="meta">セグメント別の売上高</p>${legend(seg.series)}<div class="line-chart" data-seg="${esc(JSON.stringify(seg))}"></div>` : ''}${list.some((x) => x.profit_basis === '経常利益') ? '<p class="note">この会社のセグメント利益は経常利益ベース（有報の開示どおり）</p>' : ''}<div class="table-wrap"><table><thead><tr><th>セグメント（売上 / 利益）</th>${periods.map((p) => `<th>${esc(p)}</th>`).join('')}</tr></thead><tbody>
    ${names.map((n) => `<tr><td>${esc(n)}</td>${periods.map((p) => { const x = val.get(n + '|' + p); return `<td>${x ? oku(x.revenue) + (x.profit != null ? ' / ' + oku(x.profit) : '') : '—'}</td>` }).join('')}</tr>`).join('')}
  </tbody></table></div>`
}

// ---------- AIに聞く ----------
let ASK = null  // { url }（data/ask.json。無ければAIは出さない）
fetch(`ask.json?v=${V}`).then((r) => r.ok ? r.json() : null).then((j) => { if (j?.url) ASK = j }).catch(() => {})

function companyText(r) {
  return `${r.name}（法人番号${r.corp_no}${r.sec_code ? '・証券コード' + r.sec_code : ''}）${r.pref_name || ''}${r.city_name || ''}${r.street || ''}` +
    ` 法人種別:${KIND[r.kind] || r.kind || ''} 指定日:${fmtDate(r.assignment_date)} 分類:${r.official ? '建設業（EDINET）' : '建設関連（商号から推定）'}`
}
function finText(name, list) {
  if (!list.length) return ''
  const periods = [...new Set(list.map((x) => fmtDate(x.period_end)))].sort().slice(-6)
  const lines = periods.map((p) => p.slice(0, 7) + '期: ' + METRICS.map(([m, label]) => {
    const x = list.find((y) => y.metric === m && fmtDate(y.period_end) === p)
    return x ? `${label} ${fmtValue(m, x.value)}` : ''
  }).filter(Boolean).join(' / '))
  return `【${name} 通期決算（EDINET・連結）】\n` + lines.join('\n')
}

// 「Claudeで深掘りする」（claude.ai に質問とDBのデータを渡すリンク）を出すか。12/15 ユーザーの依頼でいったん外す。戻すときは true に
const SHOW_CLAUDE_LINK = false
function aiBox(q, context, auto) {
  const el = document.createElement('section')
  el.className = 'ai'
  const report = findReports(q)
  if (report.length) {
    el.innerHTML += `<div class="ai-head"><strong>レポート</strong> <span class="meta">これまでに作った深掘りレポート</span></div>
      <ul class="reports">${report.slice(0, 5).map((r) => `<li><a href="#report=${encodeURIComponent(r.id)}">${esc(r.title)}</a> <span class="meta">${esc(r.date || '')}</span></li>`).join('')}</ul>`
  }
  // 課金なし: 自分の Claude（claude.ai）に DB のデータ付きで質問を渡す
  const prompt = claudePrompt(q, context)
  if (SHOW_CLAUDE_LINK) {
  el.innerHTML += `<div class="ai-actions"><a class="ai-go" href="https://claude.ai/new?q=${encodeURIComponent(prompt)}" target="_blank" rel="noopener">Claudeで深掘りする</a>
    <button type="button" class="ai-copy">質問文をコピー</button>
    <p class="meta ai-note">DBのデータを添えて Claude を開きます（追加料金なし）</p></div>`
  const copy = async () => { try { await navigator.clipboard.writeText(prompt); return true } catch { return false } }
  el.querySelector('.ai-copy').addEventListener('click', async (e) => {
    e.target.textContent = (await copy()) ? 'コピーしました。Claudeに貼り付けてください' : 'コピーできませんでした'
  })
  el.querySelector('a.ai-go').addEventListener('click', () => {
    copy().then((ok) => { if (ok) el.querySelector('.ai-note').textContent = '質問をコピーしました。Claudeの入力欄が空なら貼り付けてください' })
  })
  }
  if (ASK) {
    const box = document.createElement('div')
    box.innerHTML = `<div class="ai-head"><strong>AIの回答</strong> <span class="meta">API で回答（1回 約15〜25円）</span></div>
      <div class="ai-body"></div><div class="ai-actions"><button type="button" class="ai-go">AIに聞く</button></div>`
    box.querySelector('.ai-go').addEventListener('click', () => runAsk(box, q, context))
    if (auto && localStorage.getItem('askPassword')) queueMicrotask(() => runAsk(box, q, context))
    el.appendChild(box)
  }
  if (!el.children.length) el.hidden = true  // 出すものが無ければ枠ごと隠す
  return el
}

function claudePrompt(q, context) {
  const ctx = context.length > 2000 ? context.slice(0, 2000) + '\n（以下略）' : context
  return `あなたは日本の建設業界に詳しいアナリストです。次の質問に、Webも調べて深掘りして答えてください。結論を先に、見出しと箇条書き、比較は表で。数字には時点を、情報には出典URLを付けてください。\n\n質問: ${q}` +
    (ctx ? `\n\n参考: 建設業DB（国税庁法人番号・EDINET決算）のデータ\n${ctx}` : '')
}

// ---------- レポート（public/reports/。毎日のテーマ収集で増やす） ----------
let REPORTS = []
fetch(`reports/index.json?v=${V}`).then((r) => r.ok ? r.json() : null).then((j) => { REPORTS = j?.reports || [] }).catch(() => {})
function findReports(q) {
  const t = norm(q).split(' ').filter(Boolean)
  if (!t.length) return []
  return REPORTS.map((r) => {
    const h = norm([r.title, ...(r.keywords || [])].join(' '))
    const flat = norm(q).replace(/ /g, '')
    const kw = (r.keywords || []).map(norm)
    const score = kw.filter((k) => flat.includes(k)).length + t.filter((x) => h.includes(x)).length
    return [score, r]
  }).filter((x) => x[0] >= Math.max(1, Math.min(2, (x[1].keywords || []).length))).sort((a, b) => b[0] - a[0]).map((x) => x[1])
}
async function showReport(id) {
  const r = REPORTS.find((x) => x.id === id) || { id, title: id }
  views?.close()
  app.classList.remove('home')
  $('today').hidden = true
  hits = []; moreBtn.hidden = true
  statusEl.textContent = 'レポート'
  const res = await fetch(`reports/${encodeURIComponent(id)}.md`)
  const text = res.ok ? await res.text() : '見つかりませんでした。'
  resultsEl.innerHTML = `<article class="answer ai-body"><p class="meta">${esc(r.date || '')}</p>${md(text)}</article>`
}
window.addEventListener('hashchange', () => { const m = location.hash.match(/^#report=(.+)$/); if (m) { views?.close(); showReport(decodeURIComponent(m[1])) } })

async function runAsk(el, q, context) {
  const body = el.querySelector('.ai-body'), actions = el.querySelector('.ai-actions')
  let pw = localStorage.getItem('askPassword')
  if (!pw) {
    actions.innerHTML = `<form class="ai-pw"><input type="password" placeholder="合言葉" aria-label="合言葉"><button>使う</button></form>`
    actions.querySelector('form').addEventListener('submit', (e) => {
      e.preventDefault()
      const v = actions.querySelector('input').value.trim()
      if (v) { localStorage.setItem('askPassword', v); runAsk(el, q, context) }
    })
    actions.querySelector('input').focus()
    return
  }
  actions.innerHTML = '<span class="meta ai-status">考えています…</span>'
  const status = actions.querySelector('.ai-status')
  let text = '', sources = []
  try {
    const res = await fetch(ASK.url, { method: 'POST', headers: { 'Content-Type': 'application/json', 'X-Ask-Password': pw }, body: JSON.stringify({ q, context }) })
    if (res.status === 401) { localStorage.removeItem('askPassword'); actions.innerHTML = '<span class="meta">合言葉が違います。</span> <button type="button" class="ai-go">もう一度</button>'; actions.querySelector('.ai-go').onclick = () => runAsk(el, q, context); return }
    if (!res.ok || !res.body) throw new Error(`${res.status}`)
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader()
    let buf = ''
    for (;;) {
      const { value, done } = await reader.read()
      if (done) break
      buf += value
      let nl
      while ((nl = buf.indexOf('\n')) >= 0) {
        const line = buf.slice(0, nl); buf = buf.slice(nl + 1)
        if (!line) continue
        const ev = JSON.parse(line)
        if (ev.t === 'text') { text += ev.v; body.innerHTML = md(text); status.textContent = '書いています…' }
        else if (ev.t === 'status') status.textContent = ev.v
        else if (ev.t === 'sources') sources = ev.v
        else if (ev.t === 'error') throw new Error(ev.v)
        else if (ev.t === 'done') {
          const yen = Math.round((ev.v.input_tokens * 4 + ev.v.output_tokens * 20) / 1e6 * 155 + ev.v.web_searches * 0.01 * 155)
          status.textContent = `完了（Web検索 ${ev.v.web_searches}回・約${yen}円）`
        }
      }
    }
    if (sources.length) body.insertAdjacentHTML('beforeend', `<h4>出典</h4><ol class="sources">${sources.map((s) => `<li><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a></li>`).join('')}</ol>`)
  } catch (e) {
    status.textContent = 'AIの回答に失敗しました: ' + e.message
  }
}

// 最小限の Markdown（見出し・箇条書き・表・太字・リンク）。先に HTML をエスケープする
function md(src) {
  const inline = (t) => esc(t).replace(/\*\*(.+?)\*\*/g, '<strong>$1</strong>')
    .replace(/\[([^\]]+)\]\((https?:[^)\s]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>')
    .replace(/\[([^\]]+)\]\((#report=[\w-]+)\)/g, '<a href="$2">$1</a>')   // 深掘りの一覧から各社のレポートへ
    .replace(/&lt;sub&gt;(.+?)&lt;\/sub&gt;/g, '<small class="meta">$1</small>')
  const out = [], lines = src.split('\n')
  for (let i = 0; i < lines.length; i++) {
    const l = lines[i]
    if (/^\s*\|.*\|\s*$/.test(l)) {
      const tbl = []
      while (i < lines.length && /^\s*\|.*\|\s*$/.test(lines[i])) tbl.push(lines[i++])
      i--
      const cells = (x) => x.trim().replace(/^\||\|$/g, '').split('|').map((c) => c.trim())
      const rowsT = tbl.filter((x) => !/^\s*\|[\s:|-]+\|\s*$/.test(x)).map(cells)
      out.push(`<div class="table-wrap"><table>${rowsT.map((r, k) => `<tr>${r.map((c) => k ? `<td>${inline(c)}</td>` : `<th>${inline(c)}</th>`).join('')}</tr>`).join('')}</table></div>`)
    } else if (/^#{1,4} /.test(l)) {
      const n = Math.min(l.match(/^#+/)[0].length + 2, 5)
      out.push(`<h${n}>${inline(l.replace(/^#+ /, ''))}</h${n}>`)
    } else if (/^\s*([-*]|\d+\.) /.test(l)) {
      const items = []
      while (i < lines.length && /^\s*([-*]|\d+\.) /.test(lines[i])) items.push(lines[i++].replace(/^\s*([-*]|\d+\.) /, ''))
      i--
      out.push(`<ul>${items.map((x) => `<li>${inline(x)}</li>`).join('')}</ul>`)
    } else if (l.trim()) out.push(`<p>${inline(l)}</p>`)
  }
  return out.join('')
}

// ---------- 音声入力（Web Speech API。Chrome・Edge・Safari・Android・iOS） ----------
// マイクを押して話す → 話している途中の文字を検索欄に出し、話し終わったら自動で検索する。もう一度押すと止める
let voice = null
function stopVoice() { if (voice) { try { voice.stop() } catch {} } }
function setupVoice() {
  const SR = window.SpeechRecognition || window.webkitSpeechRecognition
  const btn = $('mic'), note = $('voicenote')
  if (!btn) return
  const say = (t) => { note.textContent = t; note.hidden = !t }
  if (!SR) return  // 非対応ブラウザ（Firefox など）はボタンを出さない。キーボードの音声入力はそのまま使える
  btn.hidden = false
  btn.addEventListener('click', () => {
    if (voice) { voice.stop(); return }
    const rec = new SR()
    rec.lang = 'ja-JP'
    rec.interimResults = true
    rec.continuous = false
    rec.maxAlternatives = 1
    const before = qInput.value
    let finalText = '', failed = false
    rec.onstart = () => { btn.classList.add('on'); btn.setAttribute('aria-label', '音声入力を止める'); say('どうぞ話してください（もう一度押すと止まります）') }
    rec.onresult = (e) => {
      let interim = ''
      finalText = ''
      for (let i = 0; i < e.results.length; i++) {
        const t = e.results[i][0].transcript
        if (e.results[i].isFinal) finalText += t; else interim += t
      }
      qInput.value = (finalText + interim).replace(/[。、．，]$/, '')
      say('聞き取り中…')
    }
    rec.onerror = (e) => {
      failed = true
      const msg = {
        'not-allowed': 'マイクが許可されていません。ブラウザのアドレス欄の鍵マークなどから、このサイトのマイクを「許可」にしてください。',
        'service-not-allowed': 'このブラウザでは音声認識が使えません。キーボードのマイクで入力してください。',
        'no-speech': '声が聞き取れませんでした。もう一度マイクを押して話してください。',
        'audio-capture': 'マイクが見つかりません。マイクの接続を確かめてください。',
        'network': '音声認識サーバーにつながりません。通信を確かめるか、キーボードのマイクで入力してください。',
        'language-not-supported': '日本語の音声認識が使えません。キーボードのマイクで入力してください。',
      }[e.error]
      if (e.error !== 'aborted') say(msg || `音声入力に失敗しました（${e.error}）`)
    }
    rec.onend = () => {
      voice = null
      btn.classList.remove('on'); btn.setAttribute('aria-label', '音声で入力')
      const text = (finalText || qInput.value).replace(/[。、．，]$/, '').trim()
      if (failed) { if (!finalText) qInput.value = before; return }
      say('')
      if (text && text !== before.trim()) { qInput.value = text; btn.blur(); qInput.blur(); search(text) }
      else if (!text) qInput.value = before
    }
    voice = rec
    try { rec.start() } catch (err) { voice = null; say('音声入力を始められませんでした: ' + err.message) }
  })
}

// ---------- イベント ----------
// 表の中の会社名・人名のボタン（data-goto）: その語で検索し直す
document.addEventListener('click', (e) => {
  const b = e.target.closest('button[data-goto]')
  if (!b) return
  qInput.value = b.dataset.goto
  search(b.dataset.goto)
  window.scrollTo({ top: 0 })
})
// 変換中（IME・OSの音声入力で文字が未確定）の Enter では検索しない。確定してから検索する
let composing = false
qInput.addEventListener('compositionstart', () => { composing = true })
qInput.addEventListener('compositionend', () => { setTimeout(() => { composing = false }, 0) })
qInput.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.isComposing || e.keyCode === 229)) e.preventDefault() })
$('search').addEventListener('submit', (e) => { e.preventDefault(); if (composing) return; stopVoice(); qInput.blur(); search(qInput.value) })
setupVoice()
// ページの一番下の「今日の建設業」など。読み込み直さずに開く
document.querySelector('.fnav').addEventListener('click', (e) => {
  if (e.target.tagName !== 'A' || e.metaKey || e.ctrlKey || e.shiftKey) return
  e.preventDefault(); qInput.value = e.target.textContent; search(e.target.textContent); scrollTo({ top: 0 })
})
moreBtn.addEventListener('click', renderMore)
// 「/」で検索窓へ（入力中は除く）
addEventListener('keydown', (e) => {
  if (e.key === '/' && !/^(INPUT|TEXTAREA|SELECT)$/.test(document.activeElement?.tagName || '') && !e.metaKey && !e.ctrlKey) { e.preventDefault(); qInput.focus(); qInput.select() }
})
window.addEventListener('popstate', () => {
  if (new URLSearchParams(location.search).has('watch')) { showWatch(false); return }
  // 関係図の中でたどった中心は、ブラウザの戻る・進むで一つずつ行き来する（検索し直さない）
  if (graphPopState(history.state)) return
  const q = new URLSearchParams(location.search).get('q') || ''
  qInput.value = q
  search(q, false)
})

// ---------- ウォッチリスト（public/watch.js。?watch で開く） ----------
let watchNames = null  // 社名（法人格を除いて正規化）。追加の候補を出すときに初回だけ作る
const watchCtx = {
  readParquet,
  getRows: () => ({ rows, byCorp }),
  get ready() { return ready },
  ask: (text) => { qInput.value = text; search(text); scrollTo({ top: 0 }) },
  qName: (corp) => { const i = byCorp.get(corp); return onto?.companyByCorp.get(corp)?.short || (i == null ? corp : rows[i].name.replace(CORP_WORDS, '').trim()) },
  loadNews: () => loadNews(),
  loadProjects: () => loadProjects(),
  loadClosures: () => loadClosures(),
  get prefectures() { return onto?.data.places.prefectures.map((p) => p.name) || [] },
  categoryMembers: (id) => (onto?.data.categories.find((c) => c.id === id)?.members || []).map((c) => ({ type: 'company', corp_no: c, name: onto.companyByCorp.get(c)?.short || c })),
  // 社名から会社の候補（辞書の別名 → 上場 → 許可業者 → 短い社名の順）
  findCompanies(v, n) {
    const q = norm(normQuery(v)).replace(CORP_WORDS, '').replace(/ /g, '')
    if (!q) return []
    const out = new Map()
    for (const [a, corp] of aliasIndex) if (a.startsWith(q) && out.size < n) out.set(corp, 1000)
    if (rows.length) {
      watchNames ??= rows.map((r) => norm(normQuery(r.name)).replace(CORP_WORDS, '').replace(/ /g, ''))
      const sc = []
      for (let i = 0; i < watchNames.length; i++) {
        const h = watchNames[i], at = h.indexOf(q)
        if (at < 0) continue
        const r = rows[i]
        sc.push([(h === q ? 300 : at === 0 ? 100 : 0) + (r.sec_code ? 200 : 0) + (r.kyoka_trades ? 50 : 0) - h.length, r.corp_no])
      }
      sc.sort((a, b) => b[0] - a[0])
      for (const [s, c] of sc) { if (out.size >= n) break; if (!out.has(c)) out.set(c, s) }
    }
    return [...out.keys()].map((c) => {
      const i = byCorp.get(c), r = i == null ? null : rows[i]
      return { corp_no: c, name: watchCtx.qName(c), sub: r ? [r.sec_code ? '上場' : '', (r.pref_name || '') + (r.city_name || '')].filter(Boolean).join('・') : '' }
    })
  },
}
function showWatch(push = true) {
  if (push) history.pushState(null, '', '?watch')
  views?.close()
  startRows()
  app.classList.remove('home')
  $('today').hidden = true
  qInput.value = ''
  statusEl.textContent = ''
  tailEl.innerHTML = ''
  newsEl.hidden = true
  graphEl.hidden = true
  moreBtn.hidden = true
  resultsEl.innerHTML = ''
  scrollTo({ top: 0 })
  return WL.renderWatch(resultsEl, watchCtx)
}
// 上の「ウォッチ」: 前回ウォッチを見てから増えた件数を出す（データの読み込みが終わってから、手が空いたときに数える）
const watchLink = $('watchlink')
watchLink?.addEventListener('click', (e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); showWatch() })
async function updateWatchBadge() {
  const b = watchLink?.querySelector('b')
  if (!b) return
  const n = WL.items().length ? await WL.unseenCount(watchCtx).catch(() => 0) : 0
  b.textContent = n > 99 ? '99+' : n ? String(n) : ''
  b.hidden = !n
  watchLink.title = WL.items().length ? `ウォッチ中 ${WL.items().length}件${n ? `・前回から新着${n}件` : ''}` : '気になる会社・キーワード・地域を登録して新着を追う'
}
WL.onChange(() => { const b = watchLink?.querySelector('b'); if (b && new URLSearchParams(location.search).has('watch')) b.hidden = true })
WL.init(V).then(async () => { while (!ready) await new Promise((r) => setTimeout(r, 300)); await ready }).then(() => (window.requestIdleCallback || setTimeout)(() => {
  if (!new URLSearchParams(location.search).has('watch')) updateWatchBadge()
}))

load().catch((e) => { statusEl.textContent = '読み込みに失敗しました: ' + e.message; console.error(e) })

// ---------- ニュース（public/data/news.parquet。scripts/news.py が1日3回更新） ----------
// 質問の中のテーマ語・会社の別名・残りの語で見出しを絞る。テーマは scripts/news_themes.json の id
let NEWS_THEMES = [  // オントロジー（data/ontology.json の themes.query_words）を読めたらそれに置き換わる。これは読めなかったときの予備
  ['super_general', 'スーパーゼネコン', ['スーパーゼネコン', 'スーゼネ', 'スパゼネ', '大手ゼネコン', '5大ゼネコン', '五大ゼネコン']],
  ['general', 'ゼネコン', ['準大手', '中堅ゼネコン', 'ゼネコン', 'マリコン']],
  ['house_maker', 'ハウスメーカー・住宅', ['ハウスメーカー', '住宅メーカー', 'ハウメ']],
  ['subcon', 'サブコン・設備', ['サブコン', '設備工事', '設備会社']],
  ['plant', 'プラント', ['プラント', 'エンジニアリング会社']],
  ['koumuten', '工務店・地域建設業', ['工務店', '地場ゼネコン', '地域建設業']],
  ['shokunin', '職人・担い手', ['職人', '担い手', '人手不足', '人材不足', '一人親方', '技能者', '技能労働者', '外国人材', '働き方改革', '2024年問題']],
  ['ai', 'AI・ロボット', ['フィジカルAI', '生成AI', 'AI', '人工知能', 'ロボット', 'ドローン', '自動化']],
  ['it_dx', 'IT・DX', ['DX', 'IT', 'デジタル', 'BIM', 'CIM', 'ICT']],
  ['overseas', '海外', ['海外', '世界', '外国', '米国', 'アメリカ', 'グローバル']],
  ['bankruptcy', '倒産', ['倒産', '破産', '民事再生', '経営破綻']],
  ['public_works', '公共工事・入札', ['公共工事', '入札', '落札', '発注']],
  ['safety', '事故・安全', ['事故', '労災', '労働災害', '安全']],
  ['environment', '脱炭素・環境', ['脱炭素', 'カーボンニュートラル', 'カーボン', 'ZEB', 'ZEH', 'GX', '環境']],
  ['policy', '制度・行政', ['建設業法', '国交省', '国土交通省', '制度', '法改正']],
  ['orders_results', '受注・業績', ['受注', '業績', 'M&A', '買収']],
].map(([id, name, words]) => ({ id, name, words: words.map(norm).sort((a, b) => b.length - a.length) }))
const NEWS_FILLER = /ニュース|最新|動向|トレンド|取リ組ミ|取組ミ?|ニツイテ|ニ関スル|関連|情報|記事|教エテ|知リタイ|トハ|ドウナッテル|状況|事例|最近|比較|クラベ|一覧|ランキング|決算|業績比較|業績|深掘リ(シタイ|シテ)?|シタイ|件|良カッタ|悪カッタ|好調|不調|ドウダッタ|クダサイ|(20)?\d{2}年(度)?(\d{1,2}月)?(末|期)?|\d{1,2}月(末|期)?|中間期?|上期|下期|上半期|通期|四半期|ドウナル|ドウナッタ|ドウスル|建設業界|建設業|ナゼ|理由|[?？!！]/g
// 決算・業績を聞いている（見出しに決算系の語を含むものを優先し、決算期より後の記事に絞る）
const NEWS_FIN = /決算|業績|増益|減益|増収|減収|好調|良カッタ|最高益|中間|通期|四半期/
const FIN_HEAD = /決算|業績|増益|減益|増収|減収|最高|上方修正|下方修正|受注高|利益/
const newsEl = (() => { const el = document.createElement('section'); el.id = 'news'; el.hidden = true; moreBtn.after(el); return el })()
// ニュースの下に置くもの（社名に当たらない質問の「Claudeで深掘り」（SHOW_CLAUDE_LINK が true のとき）と聞き方の例）
const tailEl = (() => { const el = document.createElement('section'); el.id = 'tail'; newsEl.after(el); return el })()
let newsRows = null
let newsToken = 0
let newsTotals = null
const loadNews = () => (newsRows ??= readParquet('news.parquet').then((list) => list.map((x) => ({ ...x, h: norm(x.title) }))).catch(() => []))

async function showNews(raw) {
  const my = ++newsToken
  newsEl.hidden = true
  newsEl.innerHTML = ''
  let flat = normQuery(raw).replace(/ /g, '')
  if (!flat) return 0
  const themes = [], said = []  // said: 質問に出てきたテーマ語（見出しに含むものを上に出す）
  let newsFin = null
  if (onto) {
    // オントロジーで読んだテーマ（「中国地方」は地域で海外テーマにしない、などの区別が付く）。決算の話の「業績」は受注・業績テーマにしない
    const P = parse(onto, raw)
    for (const m of P.matches) for (const { type, ref } of m.items) {
      if (type !== 'theme' || (ref.id === 'orders_results' && P.intents.includes('financials'))) continue
      const t = NEWS_THEMES.find((x) => x.id === ref.id)
      if (t && !themes.includes(t)) themes.push(t)
      said.push(norm(m.word))
    }
    // 会社以外の読めた語（テーマ・指標・期間・言い回しなど）は見出しの語としては使わない。会社は下で別名から拾う
    for (const m of P.matches) if (!m.items.some((x) => x.type === 'company')) flat = flat.split(norm(m.word).replace(/ /g, '')).join(' ')
    newsFin = P.intents.includes('financials')
  } else for (const t of NEWS_THEMES) {
    const ws = t.words.filter((x) => flat.includes(x))
    if (!ws.length) continue
    themes.push(t)
    for (const w of ws) { said.push(w); flat = flat.split(w).join(' ') }
  }
  const corps = []
  for (const [a, corp] of aliasIndex) if (a.length >= 2 && flat.includes(a)) { corps.push([a, corp]); flat = flat.split(a).join(' ') }
  const tokens = onto
    ? parse(onto, raw).rest.map((t) => norm(t).replace(/ /g, '')).filter((t) => !corps.some(([a]) => t.includes(a) || a.includes(t)))
    : flat.replace(NEWS_FILLER, ' ').split(/[ ノハガヲニトデモヤ、。・]+/).filter((t) => t.length >= 2)
  if (!themes.length && !corps.length && !tokens.length) return 0
  const list = await loadNews()
  if (my !== newsToken || !list.length) return 0
  const fin = newsFin ?? NEWS_FIN.test(normQuery(raw).replace(/ /g, ''))
  const per = parsePeriod(raw)
  const since = per?.year ? `${per.year}-${String(per.month).padStart(2, '0')}-01` : null
  const hasTheme = (x, id) => { const ts = (x.themes || '').split(','); return ts.includes(id) || (id === 'general' && ts.includes('super_general')) }
  const keep = (x, useTokens) => {
    if (themes.length && !themes.every((t) => hasTheme(x, t.id))) return false
    if (fin && !(hasTheme(x, 'orders_results') || FIN_HEAD.test(x.h))) return false
    if (since && fin && fmtDate(x.date) < since) return false
    if (corps.length && !corps.some(([a, c]) => (x.corp_nos || '').includes(c) || x.h.includes(a))) return false
    return !useTokens || tokens.every((t) => x.h.includes(t))
  }
  let hit = list.filter((x) => keep(x, true))
  // 言い回しが見出しに無くて0件なら、テーマ・会社だけで絞る
  let usedTokens = true
  if (!hit.length && (themes.length || corps.length)) { hit = list.filter((x) => keep(x, false)); usedTokens = false }
  if (!hit.length) return 0
  if (said.length) {
    // 並びは日付の新しい順のまま、質問のテーマ語（長い語ほど優先。例: フィジカルAI > AI）を見出しに含むものを先に
    const top = (x) => Math.max(0, ...said.filter((w) => x.h.includes(w)).map((w) => w.length))
    hit.sort((a, b) => top(b) - top(a))
  }
  const label = [...themes.map((t) => t.name), ...corps.map(([a]) => a), ...(usedTokens ? tokens : [])].join(' × ')
  const themeName = Object.fromEntries(NEWS_THEMES.map((t) => [t.id, t.name]))
  // 月ごとの件数（直近24か月）と媒体の内訳
  const now = new Date(), months = []
  for (let k = 23; k >= 0; k--) { const d = new Date(now.getFullYear(), now.getMonth() - k, 1); months.push(`${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`) }
  const perMonth = Object.fromEntries(months.map((m) => [m, 0]))
  // 月ごとの全見出しの数（収集する媒体を2026年9月から増やしたので、件数ではなく「その月の全見出しに占める割合」で見る）
  newsTotals ??= list.reduce((t, x) => { const m = fmtDate(x.date).slice(0, 7); t[m] = (t[m] || 0) + 1; return t }, {})
  const media = {}
  for (const x of hit) {
    const m = fmtDate(x.date).slice(0, 7)
    if (m in perMonth) perMonth[m]++
    media[x.media] = (media[x.media] || 0) + 1
  }
  const recent = months.slice(-3).reduce((s, m) => s + perMonth[m], 0)
  const share = (m) => newsTotals[m] ? perMonth[m] / newsTotals[m] * 100 : null
  const byDate = said.length ? hit : hit  // 並びは上で決めたまま
  const newest = hit.reduce((m, x) => fmtDate(x.date) > m ? fmtDate(x.date) : m, '')
  let n = 0
  const toItem = (x) => ({ date: fmtDate(x.date), title: x.title, url: x.url, src: x.media, chips: (x.themes || '').split(',').filter((t) => themeName[t]).map((t) => themeName[t]) })
  newsEl.innerHTML = `<p class="eyebrow">業界の動き</p>
    <h2>${esc(label)}</h2>
    <div class="kpi-row">
      <div class="kpi"><span>見出し</span><b>${hit.length.toLocaleString()}<small>件</small></b></div>
      <div class="kpi"><span>直近3か月</span><b>${recent.toLocaleString()}<small>件</small></b></div>
      <div class="kpi"><span>最新</span><b class="small">${esc(newest)}</b></div>
    </div>
    <div class="viz-grid wide-first">
      ${columnChart(months.map((m) => ({ label: m.slice(2).replace('-', '/'), value: share(m), text: share(m) == null ? '—' : `${share(m).toFixed(1)}%（${perMonth[m]}件 / 全${newsTotals[m].toLocaleString()}件）` })), { title: '話題の大きさ', note: 'その月の全見出しに占める割合・直近24か月', labelEvery: 6, height: 110 })}
      ${barChart(Object.entries(media).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([k, v]) => ({ label: k, value: v })), { title: '媒体', fmt: (v) => v.toLocaleString() + '件' })}
    </div>
    <div class="next-slot"></div>
    <h3>${said.length ? '見出し（質問の語を含むものが先）' : '見出し（新しい順）'}</h3>
    <div class="news-tl"></div><button type="button" class="news-more link">もっと見る</button>
    <p class="meta">業界紙・官公庁・海外媒体の見出しとリンクです（本文は各媒体のサイトで）。2026年9月から収集する媒体を増やしたため、件数は最近ほど多くなります。</p>`
  // 次に知りたいこと（ニュースが答えの本体のとき）: この話題でよく出る会社、一緒に語られる別の話題、関係する業界の決算
  if (newsIsMain && onto && themes.length) {
    const P0 = parse(onto, raw)
    const typed = P0.matches.filter((m) => m.items.some((x) => x.type === 'theme')).map((m) => m.word).join(' ')
    const cc = {}, tc = {}
    for (const x of hit) {
      for (const c of (x.corp_nos || '').split(',')) if (c && onto.companyByCorp.has(c)) cc[c] = (cc[c] || 0) + 1
      for (const t of (x.themes || '').split(',')) if (t && !themes.some((y) => y.id === t)) tc[t] = (tc[t] || 0) + 1
    }
    const items = []
    for (const [c, k] of Object.entries(cc).sort((a, b) => b[1] - a[1]).slice(0, 2)) items.push({ q: `${onto.companyByCorp.get(c).short} ${typed}`, why: `この話題の見出しによく出る会社（${k}件）` })
    for (const [t, k] of Object.entries(tc).sort((a, b) => b[1] - a[1]).slice(0, 2)) {
      const th = onto.data.themes.find((y) => y.id === t)
      if (th) items.push({ q: `${typed} ${th.query_words[0]}`, why: `一緒に語られる話題「${th.name}」（${k}件）` })
    }
    const top = Object.entries(cc).sort((a, b) => b[1] - a[1])[0]
    const cat = top && onto.data.categories.find((c) => c.members.includes(top[0]))
    if (cat) items.push({ q: `${cat.aliases[0]}の比較`, why: `よく出る会社の業界（${cat.name}）を決算で見る` })
    const nb = nextBox(items)
    if (nb) newsEl.querySelector('.next-slot').append(nb)
  }
  const box = newsEl.querySelector('.news-tl'), more = newsEl.querySelector('.news-more')
  const page = () => { box.insertAdjacentHTML('beforeend', timeline(byDate.slice(n, n + 20).map(toItem))); n += 20; more.hidden = n >= hit.length }
  more.addEventListener('click', page)
  page()
  newsEl.hidden = false
  return hit.length
}


// 「積水ハウス プレスリリース」: DB に入っているその会社のプレスリリースを新しい順に出し、
// 入っていなければ理由と、会社の公式ページ・PR TIMES の会社ページへのリンクを出す
async function pressPanel(r, given) {
  const sites = await loadPressSites()
  const list = given.slice().sort((a, b) => String(fmtDate(b.occurred_on)).localeCompare(String(fmtDate(a.occurred_on))))
  const site = sites[r.corp_no] || {}
  const short = r.name.replace(CORP_WORDS, '')
  const links = [
    site.url ? `<a href="${esc(site.url)}" target="_blank" rel="noopener">${esc(short)}の公式ニュースリリース</a>` : '',
    `<a href="${esc(site.prtimes || 'https://prtimes.jp/main/action.php?run=html&page=searchkey&search_word=' + encodeURIComponent(r.name))}" target="_blank" rel="noopener">PR TIMES${site.prtimes ? 'の' + esc(short) + 'のページ' : 'で「' + esc(r.name) + '」を探す'}</a>`,
  ].filter(Boolean).join('')
  let note = ''
  if (!list.length) {
    note = site.enabled === false
      ? `この会社の公式サイトは自動収集を受け付けていないため（${esc(site.note || '')}）、このDBには PR TIMES で配信された分だけが入ります。まだ1件もありません。`
      : site.url ? 'このDBにはまだ入っていません（毎朝6:30に更新）。' : 'この会社は公式サイトのプレスリリースをまだ収集対象にしていません。PR TIMES で配信されたものは毎日入ります。'
  } else if (site.enabled === false) {
    note = `公式サイトは自動収集を受け付けていないため、PR TIMES で配信された分だけです（${esc(site.note || '')}）。`
  }
  const SRC = { '自社サイト': '公式', 'PR TIMES': 'PR TIMES' }
  return `${note ? `<p class="meta">${note}</p>` : ''}
    ${list.length ? timeline(list.slice(0, 100).map((x) => ({ date: fmtDate(x.occurred_on), title: x.title, url: x.url,
      src: SRC[x.publisher] || x.publisher || '', chips: x.event_type && x.event_type !== 'プレスリリース' ? [x.event_type] : [] })))
      + (list.length > 100 ? `<p class="meta">新しい100件を表示（全${list.length}件）</p>` : '') : ''}
    <p class="topic-links">${links}</p>`
}

// ---------- 職人・担い手の統計（政府統計 e-Stat。data/workforce.json は scripts/estat.py が作る） ----------
// 「大工の人数 都道府県別」「とび職の年収」「大阪の左官の高齢化」「一人親方」「建設業の事業所数」:
// 職種（ontology/occupations.yaml）と見方（人数・一人親方・年齢・賃金・女性・事業所数）を読み、国勢調査・経済センサス・賃金構造で答える
let workforce = null
const loadWorkforce = () => (workforce ??= readJson('workforce.json'))
const fmtPeople = (n) => n == null ? '—' : n >= 1e4 ? `${(n / 1e4).toFixed(n >= 1e5 ? 1 : 2)}万人` : `${Math.round(n).toLocaleString()}人`
const fmtPct = (x) => x == null || !isFinite(x) ? '—' : `${(x * 100).toFixed(1)}%`
const fmtMan = (yen) => yen == null ? '—' : `${Math.round(yen / 1e4).toLocaleString()}万円`

// 質問が統計の話か。会社・業界区分の話は決算などへ。賃金だけ（「年収ランキング」）は上場企業のランキングへ
function workforceRoute(P) {
  const O = onto?.data
  if (!O?.occupations || P.companies.length || P.categories.length) return null
  const ms = P.wmeasures.map((m) => m.id)
  let occ = P.occupations[0]
  if (!occ && P.trades.length && ms.length) occ = O.occupations.find((o) => P.trades.some((t) => t.code === o.trade))
  if (!occ && ms.some((m) => m !== 'wage')) occ = O.occupations.find((o) => o.id === O.workforce.default)
  if (!occ) return null
  return { occ, measure: ms.find((m) => m !== 'count') || 'count' }
}

async function showWorkforce(P, { occ, measure }) {
  hits = []
  const W = await loadWorkforce()
  if (!W || !W.census_status) { resultsEl.innerHTML = '<article class="answer"><p class="meta">統計データを読み込めませんでした。</p></article>'; return }
  const prefs = W.areas.filter((a) => /^\d\d000$/.test(a.code) && a.code !== '00000')
  const prefCode = Object.fromEntries(prefs.map((a) => [a.name, a.code]))
  // 地域: 1都道府県 / 地方（複数の都道府県を合計）/ 大都市（「札幌市の大工」）/ 全国
  const city = W.areas.find((a) => !/000$/.test(a.code) && P.rest.some((t) => a.name === t || a.name.endsWith(t)))
  const sel = city ? [city.code] : P.prefSet ? [...P.prefSet].map((p) => prefCode[p]).filter(Boolean) : ['00000']
  const place = city ? city.name : P.prefSet ? [...P.regions.map((r) => r.name), ...P.prefs.map((p) => p.name)].join('・') : '全国'
  const national = sel[0] === '00000'
  // 地図で色を付ける都道府県（大都市ならその道府県）
  const focus = city ? new Set([prefs.find((a) => a.code.slice(0, 2) === city.code.slice(0, 2))?.name].filter(Boolean)) : P.prefSet ? new Set(P.prefSet) : null
  const sum = (obj, codes, f) => { let s = null; for (const c of codes) { const v = f(obj[c]); if (v != null) s = (s || 0) + v } return s }
  const st = (code, areas = sel) => {
    const o = {}
    for (const k of ['total', 'employee', 'officer', 'employer', 'self_employed', 'family', 'total_f']) o[k] = sum(W.census_status, areas.map((a) => `${code}|${a}`), (x) => x?.[k])
    return o
  }
  const age = (code, areas = sel) => {
    const o = {}
    for (const a of W.age_classes || []) o[a.code] = sum(W.census_age || {}, areas.map((x) => `${code}|${x}`), (x) => x?.[a.code])
    return o
  }
  const young = (g) => g['00'] ? ((g['01'] || 0) + (g['02'] || 0) + (g['03'] || 0)) / g['00'] : null
  const old = (g) => g['00'] && g.R2 != null ? g.R2 / g['00'] : null
  const years = [...new Set(Object.keys(W.wage || {}).map((k) => k.split('|')[1]).filter(Boolean))].sort()
  const wy = years.at(-1)
  const annual = (w) => w && w.monthly_pay != null ? (w.monthly_pay * 12 + (w.annual_bonus || 0)) * 1000 : null
  const wageOf = (code, areas = sel, y = wy) => {
    if (!code) return null
    if (areas.length === 1 && areas[0] !== '00000') {
      const w = W.wage_pref?.[`${code}|${areas[0]}|${y}`]
      if (w?.monthly_pay != null) return { ...w, where: 'pref' }
    }
    const w = W.wage?.[`${code}|${y}`]
    return w ? { ...w, where: 'national' } : null
  }
  const econOf = (ind, areas = sel) => {
    if (!ind || !W.econ) return null
    const o = {}
    for (const k of ['establishments_total', 'establishments_individual', 'establishments_corporate', 'workers_total', 'workers_individual']) o[k] = sum(W.econ, areas.map((a) => `${ind}|${a}`), (x) => x?.[k])
    return o.establishments_total == null ? null : o
  }
  const s = st(occ.census), sN = st(occ.census, ['00000']), g = age(occ.census), wage = wageOf(occ.wage), econ = econOf(occ.industry)
  const allJobs = st('0', ['00000'])
  const seShare = s.total ? s.self_employed / s.total : null, seShareN = sN.total ? sN.self_employed / sN.total : null
  // 都道府県ごとの値（地図）
  const byPref = (f) => Object.fromEntries(prefs.map((a) => [a.name, f([a.code])]))
  const rank = (m, v) => v == null ? null : Object.values(m).filter((x) => x != null && x > v).length + 1
  const pc = byPref((a) => st(occ.census, a).total)
  const ts = W.census_ts?.[occ.id] || {}, tsYears = Object.keys(ts).sort()
  const word = occ.words[0]
  const where = national ? '' : place + 'の'
  const trade = occ.trade && onto.data.trades.find((t) => t.code === occ.trade)
  const mName = { count: '人数', self_employed: '一人親方', age: '年齢構成', wage: '賃金', women: '女性', establishments: '事業所数' }[measure]
  const title = measure === 'establishments' && W.econ_industries?.[occ.industry || 'D'] ? `${where}${W.econ_industries[occ.industry || 'D']}の事業所数` : `${where}${occ.name}の${mName}`
  statusEl.textContent = `${title}（政府統計）`

  // KPI
  const prefRank = !national && sel.length === 1 && !city ? rank(pc, s.total) : null
  const k = []
  k.push(`<div class="kpi"><span>就業者数（2020年）</span><b>${esc(fmtPeople(s.total))}</b><em>${national ? `全職業の${fmtPct(s.total / allJobs.total)}` : `全国の${fmtPct(s.total / sN.total)}${prefRank ? `・47都道府県で${prefRank}位` : ''}`}</em></div>`)
  k.push(`<div class="kpi"><span>一人親方（雇人のない業主）</span><b>${esc(fmtPct(seShare))}</b><em>${esc(fmtPeople(s.self_employed))}${national ? '' : `（全国 ${fmtPct(seShareN)}）`}</em></div>`)
  if (old(g) != null) k.push(`<div class="kpi"><span>65歳以上</span><b>${esc(fmtPct(old(g)))}</b><em>29歳以下 ${esc(fmtPct(young(g)))}</em></div>`)
  if (wage && annual(wage)) k.push(`<div class="kpi"><span>年収の目安（${esc(wy)}年）</span><b>${esc(fmtMan(annual(wage)))}</b><em>月給${(wage.monthly_pay / 10).toFixed(1)}万円×12＋賞与${Math.round((wage.annual_bonus || 0) / 10)}万円・平均${wage.age ?? '—'}歳${wage.where === 'national' && !national ? '（全国）' : ''}</em></div>`)
  if (measure === 'establishments' && econ) k.push(`<div class="kpi"><span>事業所数（2021年）</span><b>${econ.establishments_total.toLocaleString()}</b><em>うち個人 ${fmtPct(econ.establishments_individual / econ.establishments_total)}・${esc(W.econ_industries?.[occ.industry] || '')}</em></div>`)
  else if (s.total_f != null) k.push(`<div class="kpi"><span>女性</span><b>${esc(fmtPct(s.total_f / s.total))}</b><em>${esc(fmtPeople(s.total_f))}</em></div>`)

  // 見方ごとの図
  const viz = []
  const tsLine = (key, name) => tsYears.length > 1 ? `<figure class="viz"><figcaption>${esc(name)} <span class="meta">全国・国勢調査。職業分類の改定（2000年・2010年）で年により範囲が少し違う${occ.id === 'construction_all' ? '（2010年から電気工事従事者を含む）' : ''}</span></figcaption><div class="wf-line line-chart" data-key="${key}"></div></figure>` : ''
  const occList = onto.data.occupations.filter((o) => o.id !== 'construction_all')
  const occBars = (f, fmt, t) => barChart(occList.map((o) => ({ label: o.name, value: f(o), text: fmt(f(o)) })).filter((x) => x.value != null).sort((a, b) => b.value - a.value), { title: t })
  if (measure === 'self_employed') {
    viz.push(tileMap(byPref((a) => { const x = st(occ.census, a); return x.total ? x.self_employed / x.total : null }), { title: `${occ.name}に占める一人親方の割合`, fmt: fmtPct, relative: true, selected: focus }))
    viz.push(occBars((o) => { const x = st(o.census); return x.total ? x.self_employed / x.total : null }, fmtPct, `${place}の職種別 一人親方の割合`))
    viz.push(tsLine('self_employed', '一人親方（雇人のない業主）の推移'))
  } else if (measure === 'age') {
    const ages = (W.age_classes || []).filter((a) => /^\d\d$/.test(a.code) && a.code !== '00' && Number(a.code) <= 14)
    viz.push(columnChart(ages.map((a) => ({ label: a.name.replace('歳', '').replace('～', '-'), value: g[a.code], text: fmtPeople(g[a.code]) })), { title: `${place}の${occ.name} 年齢別の人数`, labelEvery: 2 }))
    viz.push(tileMap(byPref((a) => old(age(occ.census, a))), { title: '65歳以上の割合（都道府県）', fmt: fmtPct, relative: true, selected: focus }))
    viz.push(occBars((o) => old(age(o.census)), fmtPct, `${place}の職種別 65歳以上の割合`))
  } else if (measure === 'women') {
    viz.push(tileMap(byPref((a) => { const x = st(occ.census, a); return x.total ? x.total_f / x.total : null }), { title: `${occ.name}に占める女性の割合`, fmt: fmtPct, relative: true }))
    viz.push(occBars((o) => { const x = st(o.census); return x.total ? x.total_f / x.total : null }, fmtPct, `${place}の職種別 女性の割合`))
  } else if (measure === 'wage') {
    const wl = [...new Set(occList.map((o) => o.wage).filter(Boolean)), '1093']
    const items = wl.map((c) => ({ label: W.wage_names?.[c] || c, value: annual(W.wage?.[`${c}|${wy}`]) })).filter((x) => x.value)
    const all = annual(W.wage?.[`all|${wy}`])
    if (all) items.push({ label: '（参考）全職種', value: all })
    viz.push(barChart(items.sort((a, b) => b.value - a.value).map((x) => ({ ...x, text: fmtMan(x.value) })), { title: `建設の職種別 年収の目安（全国・${wy}年）`, note: 'きまって支給する給与×12＋年間賞与' }))
    if (occ.wage) viz.push(tileMap(byPref((a) => annual(W.wage_pref?.[`${occ.wage}|${a[0]}|${wy}`])), { title: `${W.wage_names?.[occ.wage] || occ.name}の年収の目安（都道府県）`, fmt: fmtMan, relative: true, selected: focus }))
    viz.push(`<figure class="viz"><figcaption>年収の目安の推移 <span class="meta">全国</span></figcaption><div class="wf-wage line-chart"></div></figure>`)
  } else if (measure === 'establishments') {
    const ind = occ.industry || 'D'
    viz.push(tileMap(byPref((a) => econOf(ind, a)?.establishments_total), { title: `${W.econ_industries?.[ind] || ''}の事業所数（2021年）`, fmt: (n) => n.toLocaleString() + '事業所', selected: focus }))
    const subs = Object.keys(W.econ_industries || {}).filter((c) => /^0\d\d$/.test(c))
    viz.push(barChart(subs.map((c) => { const e = econOf(c); return e && { label: W.econ_industries[c], value: e.establishments_total, text: `${e.establishments_total.toLocaleString()}（個人${fmtPct(e.establishments_individual / e.establishments_total)}）` } }).filter(Boolean).sort((a, b) => b.value - a.value), { title: `${place}の工事業別 事業所数（括弧は個人事業の割合）` }))
  } else {
    viz.push(tileMap(pc, { title: `${occ.name}の人数（都道府県）`, fmt: fmtPeople, selected: focus }))
    const top = Object.entries(pc).filter(([, v]) => v).sort((a, b) => b[1] - a[1])
    const shown = national ? top.slice(0, 10) : top.filter(([p]) => focus?.has(p)).slice(0, 15)
    viz.push(barChart(shown.map(([p, v]) => ({ label: `${top.findIndex((x) => x[0] === p) + 1}. ${p}`, value: v, text: fmtPeople(v) })), { title: national ? '人数の多い都道府県' : '都道府県の順位（47都道府県中）' }))
    viz.push(tsLine('total', `${occ.name}の人数の推移`))
  }
  // 職種くらべの表（いつも出す）
  const rowsHtml = onto.data.occupations.map((o) => {
    const x = st(o.census), gg = age(o.census), w = annual(wageOf(o.wage))
    return `<tr${o.id === occ.id ? ' class="on"' : ''}><td><button type="button" class="link" data-q="${esc(`${where}${o.words[0]}の${mName === '人数' ? '人数' : mName}`)}">${esc(o.name)}</button></td>
      <td class="num">${esc(fmtPeople(x.total))}</td><td class="num">${esc(fmtPct(x.total ? x.self_employed / x.total : null))}</td>
      <td class="num">${esc(fmtPct(old(gg)))}</td><td class="num">${esc(fmtPct(x.total ? x.total_f / x.total : null))}</td><td class="num">${esc(fmtMan(w))}</td></tr>`
  }).join('')
  const src = (W.sources || []).map((x) => x.table_id)
  resultsEl.innerHTML = `<article class="answer workforce">
    <p class="eyebrow">職人・担い手の統計</p>
    <h2>${esc(title)}</h2>
    <p class="meta understood">こう読みました: ${esc(describe(onto, P))}</p>
    <div class="kpi-row">${k.join('')}</div>
    <div class="viz-grid">${viz.filter(Boolean).join('')}</div>
    <details class="wf-table" ${measure === 'count' && national ? '' : 'open'}><summary>建設の職種くらべ（${esc(place)}）</summary>
      <div class="table-wrap"><table><thead><tr><th>職種</th><th>就業者</th><th>一人親方</th><th>65歳以上</th><th>女性</th><th>年収の目安</th></tr></thead><tbody>${rowsHtml}</tbody></table></div></details>
    <p class="meta">人数・一人親方・年齢・女性は国勢調査（2020年、抽出詳細集計。推計値）。「一人親方」は国勢調査の「雇人のない業主」で、建設業の一人親方の定義とは一致しません。
      年収の目安は賃金構造基本統計調査（${esc(wy || '')}年、雇われて働く一般労働者・企業規模10人以上。一人親方は含まない）の「きまって支給する現金給与額×12＋年間賞与」。${occ.wage_note ? esc(occ.wage_note) + '。' : ''}
      ${occ.id === 'toso' ? '塗装工は看板制作・画工を含みます。' : ''}${occ.id === 'bankin' ? '板金工は建築以外の板金を含みます。' : ''}
      事業所数は経済センサス‐活動調査（2021年）。${esc(W.credit || '')}（表ID ${esc(src.join(', '))}）</p>
  </article>`
  // 推移の折れ線
  for (const el of resultsEl.querySelectorAll('.wf-line')) {
    const key = el.dataset.key
    const series = [{ name: occ.name, color: SERIES[0], points: tsYears.map((y) => ({ x: y, y: ts[y]?.[key] ?? null })) }]
    lineChart(el, series, tsYears, { fmt: fmtPeople, height: 200 })
  }
  const wl = resultsEl.querySelector('.wf-wage')
  if (wl) {
    const ser = [{ name: occ.name, color: SERIES[0], points: years.map((y) => ({ x: y, y: annual(W.wage?.[`${occ.wage}|${y}`]) })) },
      { name: '全職種', color: SERIES[1], points: years.map((y) => ({ x: y, y: annual(W.wage?.[`all|${y}`]) })) }].filter((x) => x.points.some((p) => p.y != null))
    lineChart(wl, ser, years, { fmt: fmtMan, height: 200, zero: false })
  }
  resultsEl.querySelectorAll('.wf-table button[data-q]').forEach((b) => b.addEventListener('click', () => { qInput.value = b.dataset.q; search(b.dataset.q); scrollTo({ top: 0 }) }))

  // 次に知りたいこと: 同じ職種の別の見方・目立つ都道府県・多い職種・許可業者
  const items = []
  const t0 = ts[tsYears[0]]?.total, t1 = ts[tsYears.at(-1)]?.total
  if (measure !== 'count' && t0 && t1) items.push({ q: `${word}の人数の推移`, why: `${tsYears[0]}年→${tsYears.at(-1)}年で${pct(t1 / t0 - 1)}` })
  if (measure !== 'self_employed' && seShare != null) items.push({ q: `${where}${word}の一人親方`, why: `${place}の${occ.name}の${fmtPct(seShare)}が雇人のない業主` })
  if (measure !== 'age' && old(g) != null) items.push({ q: `${where}${word}の高齢化`, why: `65歳以上が${fmtPct(old(g))}` })
  if (measure !== 'wage' && wage && annual(wage)) items.push({ q: `${word}の年収`, why: `年収の目安 ${fmtMan(annual(wage))}（${wy}年）` })
  if (national) {
    const top = Object.entries(pc).filter(([, v]) => v).sort((a, b) => b[1] - a[1])[0]
    if (top) items.push({ q: `${top[0]}の${word}`, why: `都道府県で最多（${fmtPeople(top[1])}）` })
  } else if (sel.length === 1) items.push({ q: `${word}の${mName === '人数' ? '人数' : mName} 都道府県別`, why: '全国と比べる' })
  if (trade) items.push({ q: `${national ? '' : place + 'の'}${trade.words[0]}業者`, why: `${trade.name}の許可を持つ会社を探す` })
  if (measure !== 'establishments' && occ.industry) items.push({ q: `${where}${occ.trade ? trade.words[0] : word}の事業所数`, why: `${W.econ_industries?.[occ.industry] || '建設業'}の事業所（経済センサス）` })
  const nb = nextBox(items)
  if (nb) resultsEl.querySelector('article').append(nb)
  const ctx = [`検索窓の解釈: ${describe(onto, P)}`, `${place}の${occ.name}（国勢調査2020）: 就業者 ${fmtPeople(s.total)}、雇人のない業主（一人親方の目安）${fmtPeople(s.self_employed)}（${fmtPct(seShare)}）、65歳以上 ${fmtPct(old(g))}、29歳以下 ${fmtPct(young(g))}、女性 ${fmtPct(s.total_f / s.total)}`,
    wage ? `年収の目安（賃金構造基本統計調査 ${wy}年、${W.wage_names?.[occ.wage]}）: ${fmtMan(annual(wage))}、平均年齢 ${wage.age}歳` : '',
    tsYears.length ? `全国の人数の推移: ${tsYears.map((y) => `${y}年 ${fmtPeople(ts[y]?.total)}`).join('、')}` : '',
    econ ? `事業所数（経済センサス2021、${W.econ_industries?.[occ.industry]}）: ${econ.establishments_total.toLocaleString()}（個人 ${fmtPct(econ.establishments_individual / econ.establishments_total)}）` : ''].filter(Boolean).join('\n')
  resultsEl.append(aiBox(qInput.value, ctx, false))
}

// ---------- 関係図（ネットワーク図） ----------
// 検索した会社・人・業界区分・テーマを真ん中に、DBにあるつながりを図で見せる（public/graph.js）。
// 関係を聞く質問（会社名だけ、人、テーマ、「〜のつながり」）では図が主役で結果の一番上。
// 決算・一覧・ランキング・統計の質問ではその表やグラフが主役のまま、図は下に添える（または出さない）。
const graphEl = (() => { const el = document.createElement('section'); el.id = 'graph'; el.hidden = true; resultsEl.before(el); return el })()
let graphToken = 0
let edgesP = null, tendersP = null, sanctionsP = null
// 公共工事: 国（地方整備局）と自治体（tender_local）を1つの一覧にする。自治体の発注者 id は lg:団体コード
const loadTenders = () => (tendersP ??= Promise.all([
  readParquet('tender_construction.parquet').catch(() => []),
  readParquet('tender_local.parquet').catch(() => []).then((xs) => xs.map((x) => ({ ...x, bureau: x.agency, bureau_name: x.agency_name, contract_date: x.contract_date || x.bid_date }))),
]).then(([a, b]) => a.concat(b)))
let graphTrail = []   // たどった中心の履歴 [[id...], ...]
// 図の中で中心を移すたびにブラウザの履歴を1つ積む（state.gtrail = その時点の graphTrail）。
// 戻るで図の一つ前の中心に戻り、検索結果より前まで戻ってしまわないようにする。
let graphPage = null      // 図を出しているページ（location.search）。履歴が同じページの図のものか見分ける
let graphRestore = null   // 別のページから戻ってきたとき、検索し直したあとに戻す graphTrail
let graphLens = null  // 質問から決めた、最初に見せる線の種類（Set）。点を押して移ったら点の種類ごとの既定に戻る
let graphExtra = new Set()
const graphLabels = new Map()  // 図に出た点の名前（ニュースなど、履歴の表示用）  // 「＋ほかのつながり」で足した線の種類
const BUREAU = { hkd: '北海道開発局', ogb: '沖縄総合事務局', thr: '東北地方整備局', ktr: '関東地方整備局', hrr: '北陸地方整備局', cbr: '中部地方整備局', kkr: '近畿地方整備局', cgr: '中国地方整備局', skr: '四国地方整備局', qsr: '九州地方整備局' }
const gctx = {
  get onto() { return onto },
  rel,
  loadNews, loadStaff, detailIndex,
  loadEdges: () => (edgesP ??= readParquet('edges.parquet')),
  loadSanctions: () => (sanctionsP ??= readParquet('sanction_construction.parquet')),
  loadProjects: () => loadProjects(),
  // 名前が分からない会社（建設関連の外の会社）は図に出さない
  corpName: (c) => { const o = onto?.companyByCorp.get(c)?.short; if (o) return o; const i = byCorp.get(c); return i == null ? null : rows[i].name.replace(CORP_WORDS, '').trim() },
  shortName: (c) => onto?.companyByCorp.get(c)?.short || (byCorp.has(c) ? rows[byCorp.get(c)].name.replace(CORP_WORDS, '').trim() : c),
  isListed: (c) => !!(byCorp.has(c) && rows[byCorp.get(c)].sec_code) || !!onto?.companyByCorp.has(c),
}

// 質問から図の中心を決める。返り値: 図を出すことにしたら true（同期で決める。描くのは後）
function showGraphFor(raw, q) {
  graphToken++
  graphEl.hidden = true
  graphEl.innerHTML = ''
  graphTrail = []
  graphPage = location.search
  if (!q || !onto) return false
  const P = parse(onto, raw)
  const net = P.intents.includes('network')
  // 質問の内容に合う線だけを最初に見せる（人・役員→人のつながり、入札・受注→取引、子会社・合併→資本、ニュース→話題）
  const lens = new Set()
  const want = (id) => LENSES[id].kinds.forEach((k) => lens.add(k))
  if (P.intents.some((i) => ['officers', 'officer_changes'].includes(i)) || P.people.length || /人脈|人間関係|経歴|出身|同期|同年代/.test(raw)) want('people')
  if (P.intents.includes('deals') || /取引/.test(raw)) want('deals')
  if (P.intents.some((i) => ['affiliates', 'merger', 'holders', 'crossholdings'].includes(i)) || /資本/.test(raw)) want('capital')
  if (P.intents.includes('sanctions')) want('risk')
  if (P.intents.some((i) => ['awards', 'subsidy', 'procurement'].includes(i))) want('gov')
  if (P.intents.includes('projects')) want('projects')
  if (P.intents.some((i) => ['news', 'press'].includes(i))) want('topics')
  if (P.intents.includes('segments')) want('business')
  graphLens = lens.size ? lens : null
  graphExtra = new Set()
  const topicIntents = ['keishin', 'awards', 'subsidy', 'procurement', 'certifications', 'patents', 'workplace', 'projects', 'financials', 'compare', 'officers', 'officer_changes', 'affiliates', 'segments', 'history', 'license', 'press', 'news', 'list']
  const topical = P.intents.some((i) => topicIntents.includes(i)) || !!P.sortMetric || P.metrics.length > 0 || !!P.period
  if (!net && P.intents.includes('keishin')) return false
  // 一覧・統計の質問（業種×地域、職人の統計、指標だけのランキング）は図にしない
  if (!net && (P.trades.length || P.occupations?.length || P.wmeasures?.length || P.prefSet)) return false
  // 国の補助金・表彰・特許などを会社を問わず聞かれたら、一覧（showGovList）だけ
  if (!net && GOV_INTENTS.some((i) => P.intents.includes(i)) && !P.companies.length && !P.people.length) return false
  let focus = [], main = false
  if (P.people.length) {
    // 同じ名前の人が複数なら、質問の会社に役職がある人
    const corps = new Set(P.companies.map((c) => c.corp_no))
    const ps = P.people.filter((p) => !corps.size || p.roles.some((r) => corps.has(r.corp_no)))
    const uniq = [...new Map((ps.length ? ps : P.people).map((p) => [p.id, p])).values()]
    focus = uniq.slice(0, 2).map((p) => 'p:' + p.id)
    main = true
  } else if (P.companies.length) {
    focus = P.companies.slice(0, 3).map((c) => 'c:' + c.corp_no)
    main = net || (P.companies.length === 1 && !topical && !otherThemes(P).length)
  } else if (P.categories.length) {
    focus = P.categories.slice(0, 2).map((c) => 'g:' + c.id)
    main = net || !topical
  } else if ((P.metrics.length ? otherThemes(P) : P.themes).length) {   // 「受注高ランキング」は受注・業績のニュースの話ではない
    focus = (P.metrics.length ? otherThemes(P) : P.themes).slice(0, 2).map((t) => 't:' + t.id)
    main = true
  }
  if (!focus.length) return false
  showGraph(focus, main)
  return true
}

// 「つながりから探る」に関係図を出す（brief.js から。中心を切り替えると描き直す）
let homeGraph = null
async function showHomeGraph(focus, slot) {
  if (!slot) return
  homeGraph = [focus, slot]
  const token = ++graphToken
  graphLens = null; graphExtra = new Set(); graphTrail = [focus]
  graphPage = location.search
  const back = takeRestore(focus)
  if (back) graphTrail = back
  await inView(slot)  // 関係図のデータ（ニュース・入札など約8MB）は、そこまで画面を送ったときに読む
  startRows()
  while (!ready) await new Promise((r) => setTimeout(r, 100))
  await ready
  if (token !== graphToken || $('today').hidden) return
  slot.querySelector('.xwait')?.remove()
  slot.append(graphEl)
  graphEl.className = 'main home-graph'
  await renderGraph(graphTrail.at(-1), token)
}
// 要素が画面に近づくまで待つ
const inView = (el) => new Promise((done) => {
  if (!globalThis.IntersectionObserver) return done()
  const io = new IntersectionObserver((es) => { if (es.some((e) => e.isIntersecting)) { io.disconnect(); done() } }, { rootMargin: '300px' })
  io.observe(el)
})
async function showGraph(focus, main) {
  const token = ++graphToken
  await ready  // 社名（34万社）を読み終えてから（つながりの索引で使う）
  if (token !== graphToken) return
  if (main) resultsEl.before(graphEl); else moreBtn.after(graphEl)
  graphEl.className = main ? 'main' : 'sub'
  graphTrail = takeRestore(focus) || [focus]
  await renderGraph(graphTrail.at(-1), token)
}
// 戻るで別の検索から帰ってきたとき: 最初の中心が同じなら、たどった先まで戻す
function takeRestore(focus) {
  const t = graphRestore
  graphRestore = null
  return t && t.length > 1 && t[0].join() === focus.join() ? t.map((f) => [...f]) : null
}
// 図の中心を移す（点・示唆・右の一覧から）。ブラウザの履歴に1つ積む
function graphGo(id) {
  graphExtra = new Set()
  graphTrail.push([id])
  history.pushState({ ...(history.state || {}), gtrail: graphTrail }, '', location.href)
  return renderGraph([id])
}
// ブラウザの戻る・進む。同じページの図の履歴なら図だけ描き直して true。
// 別のページの履歴なら、検索し直したあとで戻せるように覚えて false（検索は呼び出し元）
function graphPopState(st) {
  const t = st?.gtrail
  if (location.search !== graphPage || !graphTrail.length) { graphRestore = t || null; return false }
  const want = t || graphTrail.slice(0, 1)
  if (want[0].join() !== graphTrail[0].join()) { graphRestore = t || null; return false }
  graphTrail = want.map((f) => [...f])
  graphExtra = new Set()
  graphToken++
  renderGraph(graphTrail.at(-1)).then(() => graphEl.querySelector('.graph-card')?.scrollIntoView({ block: 'nearest' }))
  return true
}

async function renderGraph(focus, token = graphToken) {
  const small = (graphEl.clientWidth || innerWidth) < 600  // スマホは点を減らして文字を読める大きさに
  const base = graphTrail.length <= 1 && graphLens ? graphLens : defaultKinds(focus[0][0])
  const kinds = graphExtra.has('*') ? null : new Set([...base, ...graphExtra])
  let G = await buildGraph(gctx, focus, { small, max: small ? 34 : 64, kinds }).catch((e) => { console.warn(e); return null })
  // 質問に合う線だけだと点が少なすぎるとき（処分が1件だけなど）は、その点の種類のふだんの線も足す
  if (G && kinds && graphLens && graphTrail.length <= 1 && !graphExtra.size && G.nodes.length < 5) {
    G = await buildGraph(gctx, focus, { small, max: small ? 34 : 64, kinds: new Set([...kinds, ...defaultKinds(focus[0][0])]) }).catch(() => G)
  }
  if (token !== graphToken) return
  if (!G || (G.nodes.length < 3 && !G.more?.size)) { graphEl.hidden = true; graphEl.innerHTML = ''; return }
  // 見せていない線の種類（数の多い順）。押すとその線を足して描き直す
  const moreBtns = [...(G.more || [])].sort((a, b) => b[1] - a[1]).map(([k, n]) => `<button type="button" class="gmore" data-kind="${esc(k)}">＋${esc(GEDGES[k]?.name || k)} <small>${n}</small></button>`).join('')
  for (const n of G.nodes) graphLabels.set(n.id, n.label)
  const all = graphInsights(gctx, G)
  // 示唆も、見せている線の種類に合うものだけ（印のない示唆はいつも出す）
  const lensFirst = graphTrail.length <= 1 && graphLens ? (x) => (x.k && graphLens.has(x.k) ? 0 : 1) : () => 0
  const insights = all.insights.filter((x) => !x.k || !G.kinds || G.kinds.has(x.k)).map((x, i) => [x, i]).sort((a, b) => lensFirst(a[0]) - lensFirst(b[0]) || a[1] - b[1]).map(([x]) => x).slice(0, 7), next = all.next
  const names = G.focus.map((f) => G.nodes.find((n) => n.id === f).label)
  const hidden = graphEl._hidden || new Set()
  graphEl.hidden = false
  graphEl.innerHTML = `<article class="answer graph-card">
    <div class="graph-top">
      <div><p class="eyebrow">関係図</p><h2>${esc(names.join('・'))}のつながり <span class="meta">点${G.nodes.length}・線${G.edges.length}。点を押すとそこを中心にたどれます（線に乗ると何のつながりか出ます）</span></h2></div>
      ${graphTrail.length > 1 ? `<nav class="trail" aria-label="たどった順">${graphTrail.map((f, i) => `<button type="button" data-i="${i}"${i === graphTrail.length - 1 ? ' aria-current="true"' : ''}>${esc(f.map(labelOf).join('・'))}</button>`).join('<span aria-hidden="true">›</span>')}</nav>` : ''}
    </div>
    <div class="graph-legend"><div class="gchips">${legendHtml(G, hidden)}</div><div class="glines">${edgeLegendHtml(G)}</div></div>
    ${moreBtns ? `<div class="graph-more"><span class="meta">ほかのつながりも見る:</span> ${moreBtns} <button type="button" class="gmore" data-kind="*">全部</button></div>` : ''}
    <div class="graph-body"><div class="graph-canvas"></div><aside class="graph-side" aria-live="polite"></aside></div>
    ${insights.length ? `<div class="graph-insights"><h3>つながりから読めること</h3><ul>${insights.map((x) => `<li>${x.go ? `<span class="ilink" role="button" tabindex="0" data-go="${esc(x.go)}">${esc(x.text)}</span>` : esc(x.text)}</li>`).join('')}</ul></div>` : ''}
    <div class="next-slot"></div>
    <p class="meta">つながりの出典: 有報（EDINET）の関係会社・役員の状況（氏名＋生年月で同一人物）・略歴（銀行・省庁・他社・団体などの勤め先・兼職を年月で読み取ったもの。前の名前は今の名前にまとめる）、人事異動の前任・後任（有報の役員の入れ替わりからのものは推定）、各社の人事異動のお知らせ、ニュースの見出し（同じ見出しに名前が出た会社・テーマ）、業界区分（このサイトの辞書）、国と自治体の工事の入札結果（各地方整備局・北海道開発局、CSV・Excel で再利用を認めている都道府県・市。多くの自治体は落札者だけで、競合の線は入札した全社が載る発注者だけ）、合併（国税庁 法人番号の承継先）、大株主・政策保有株式（有報。信託銀行の信託口などは除く）、監督処分・指名停止（国交省 ネガティブ情報等検索サイト。処分時点の公表内容）、建設物件（東京都・都内の区市・横浜市・千葉市の標識設置届、業界紙・各社リリースの見出し。見出しからの施主・施工の読み取りは推定）。「JV（推定）」は略称からの推定です。ニュースで一緒に出ることは取引や提携を意味しません（JV・同じ発注・業界記事など）。</p>
  </article>`
  const canvas = graphEl.querySelector('.graph-canvas')
  canvas._hidden = hidden
  const select = (n) => {
    if (G.focus.includes(n.id)) return showSide(G, n)
    graphGo(n.id).then(() => graphEl.querySelector('.graph-card')?.scrollIntoView({ block: 'nearest', behavior: 'smooth' }))
  }
  drawGraph(canvas, G, { select })
  showSide(G, G.nodes.find((n) => n.id === G.focus[0]))
  const nb = nextBox(next, 6, 'つながりから次に聞くこと')
  if (nb) graphEl.querySelector('.next-slot').append(nb)
  graphEl.querySelectorAll('.gmore').forEach((b) => b.addEventListener('click', () => { graphExtra.add(b.dataset.kind); renderGraph(focus) }))
  graphEl.querySelectorAll('.gchip').forEach((b) => b.addEventListener('click', () => {
    const t = b.dataset.type
    hidden.has(t) ? hidden.delete(t) : hidden.add(t)
    graphEl._hidden = hidden
    b.classList.toggle('off', hidden.has(t)); b.setAttribute('aria-pressed', String(!hidden.has(t)))
    drawGraph(canvas, G, { select })
  }))
  graphEl.querySelectorAll('[data-go]').forEach((b) => {
    const go = () => {
      const n = G.nodes.find((x) => x.id === b.dataset.go)
      if (n) select(n); else graphGo(b.dataset.go)
    }
    b.addEventListener('click', go)
    b.addEventListener('keydown', (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); go() } })
  })
  graphEl.querySelectorAll('.trail button').forEach((b) => b.addEventListener('click', () => {
    const i = Number(b.dataset.i), steps = graphTrail.length - 1 - i
    if (!steps) return
    // 履歴が図とそろっていれば、その分だけブラウザで戻る（戻る・進むと食い違わないように）
    if ((history.state?.gtrail?.length || 1) === graphTrail.length) { history.go(-steps); return }
    graphTrail = graphTrail.slice(0, i + 1)
    history.replaceState({ ...(history.state || {}), gtrail: graphTrail }, '', location.href)
    renderGraph(graphTrail[i])
  }))
}
const labelOf = (id) => {
  const k = id.slice(2)
  if (id[0] === 'c') return gctx.corpName(k) || k
  if (id[0] === 'g') return onto?.data.categories.find((g) => g.id === k)?.name || k
  if (id[0] === 't') return onto?.data.themes.find((t) => t.id === k)?.name || k
  if (id[0] === 'p') return rel.byPerson.get(k)?.name || k.split('|').pop()
  if (id[0] === 'a') return BUREAU[k] || k
  if (graphLabels.has(id)) return graphLabels.get(id)
  return k
}

// 右のパネル: 選んだ点の要点（会社なら直近の売上・営業利益を金額→前年比の順で）と、つながりの一覧、詳しく見るボタン
async function showSide(G, n) {
  const side = graphEl.querySelector('.graph-side')
  if (!side || !n) return
  const k = n.id.slice(2)
  let facts = '', open = null
  if (n.type === 'company') {
    const r = rows[byCorp.get(k)]
    const fin = (await detailIndex('financials_construction.parquet'))?.get(k) || []
    const val = (m) => { const xs = fin.filter((x) => x.metric === m).sort((a, b) => String(fmtDate(b.period_end)).localeCompare(String(fmtDate(a.period_end)))); return xs }
    const line = (m, label) => { const xs = val(m); if (!xs.length) return ''; const g = xs[1] ? yoy(xs[0].value, xs[1].value) : null; return `<li><span>${label}</span><b>${fmtValue(m, xs[0].value)}円</b>${g != null ? `<em class="${g >= 0 ? 'up' : 'down'}">${pct(g)}</em>` : ''}</li>` }
    const pe = val('revenue')[0]
    facts = `${r ? `<p class="meta">${esc(r.name)}・${esc((r.pref_name || '') + (r.city_name || ''))}${r.sec_code ? `・証券コード ${esc(String(r.sec_code).slice(0, 4))}` : ''}</p>` : ''}
      ${pe ? `<ul class="gfacts">${line('revenue', '売上高')}${line('operating_income', '営業利益')}${line('net_income', '純利益')}</ul><p class="meta">${esc(fmtDate(pe.period_end).slice(0, 7))}期・前年比（有報）</p>` : ''}`
    // 公共工事（国の地方整備局・自治体の入札結果）で落札したもの。直近3件
    const won = (await loadTenders().catch(() => [])).filter((x) => x.winner_corp_no === k)
      .sort((a, b) => String(fmtDate(b.contract_date)).localeCompare(String(fmtDate(a.contract_date))))
    const sx = (G.I.sanctionsOf.get(k) || []).map((i) => G.I.sanctions[i])
    if (sx.length) facts += `<p class="meta">監督処分・指名停止 ${sx.length}件（国交省ネガティブ情報）</p><ul class="groles">${sx.slice(0, 3).map((x) => `<li>${esc(x.action)} <span class="meta">${esc(x.d)}・${esc(x.agency)} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a></span></li>`).join('')}</ul>`
    if (won.length) facts += `<p class="meta">公共工事の落札 ${won.length}件（直近）</p><ul class="groles">${won.slice(0, 3).map((x) => `<li>${esc(x.title)} <span class="meta">${esc(x.bureau_name || '')}・${esc(fmtDate(x.contract_date))}${x.contract_amount ? `・${fmtValue('revenue', x.contract_amount)}円` : ''}${x.source_url ? ` <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a>` : ''}</span></li>`).join('')}</ul>`
    open = { q: r?.sec_code || onto?.companyByCorp.has(k) ? gctx.shortName(k) : r?.name, label: '企業カードを開く（決算・役員・沿革など）' }
  } else if (n.type === 'person') {
    const p = rel.byPerson.get(k) || (await loadStaff()).people.find((x) => x.id === k)
    facts = p ? `<ul class="groles">${p.roles.map((r) => `<li>${esc(gctx.corpName(r.corp_no) || '')} <span class="meta">${esc(r.title || '')}${r.outside ? '（社外）' : ''}</span></li>`).join('')}</ul>${p.birth_ym ? `<p class="meta">${esc(p.birth_ym.replace('-', '年'))}月生まれ</p>` : ''}` : ''
    // 社外のつながり（略歴の勤め先・兼職・団体、前任・後任）。出典と確からしさも
    const pl = (G.I.personLines.get(k) || []).filter((x) => x.e.rel !== 'mentioned_in')
    if (pl.length) {
      const ymx = (d) => d ? String(d instanceof Date ? d.toISOString() : d).slice(0, 7).replace('-', '年') + '月' : ''
      facts += `<p class="meta">社外のつながり ${pl.length}件</p><ul class="groles">${pl.slice(0, 10).map((x) => x.e.rel === 'succeeded'
        ? `<li>${x.back ? '後任' : '前任'}: ${esc(x.back ? x.e.a_name : x.e.b_name)} <span class="meta">${esc(String(x.e.evidence || '').split('｜')[1] || '')}・${esc(ymx(x.e.valid_from))}${x.e.confidence === 'C' ? '（推定）' : ''}${x.e.source_url ? ` <a href="${esc(x.e.source_url)}" target="_blank" rel="noopener">出典</a>` : ''}</span></li>`
        : `<li>${esc(shortOrgName(x.e.b_name))} <span class="meta">${esc(ymx(x.e.valid_from))}${x.now ? '〜今も兼職' : ''}・${esc(x.roles.slice(0, 30))}</span></li>`).join('')}</ul><p class="meta">略歴は有報の「役員の状況」から。後任は人事異動のお知らせ（推定は有報の役員の入れ替わり）</p>`
    }
    open = { q: n.label, label: '人のページを開く（経歴・略歴）' }
  } else if (n.type === 'org') {
    const info = G.I.orgInfo.get(k) || {}
    const ms = G.I.orgPeople.get(n.id) || []
    facts = `<p class="meta">${esc(info.name || '')}（${esc(info.kind || '組織')}）・略歴に持つ役員 ${new Set(ms.map((m) => m.p)).size}人</p>`
    open = { q: `${shortOrgName(info.name)}出身の役員`, label: 'ここを経た役員の一覧' }
  } else if (n.type === 'category') {
    const g = onto?.data.categories.find((x) => x.id === k)
    facts = g ? `<p class="meta">${g.members.length}社</p>` : ''
    open = { q: `${n.label}の決算比較`, label: 'この区分の決算を比べる' }
  } else if (n.type === 'theme') {
    const all = await loadNews()
    const cnt = all.filter((x) => String(x.themes || '').split(',').includes(k)).length
    facts = `<p class="meta">ニュースの見出し ${cnt.toLocaleString()}件（全${all.length.toLocaleString()}件中）</p>`
    open = { q: n.label, label: 'このテーマのニュースを見る' }
  } else if (n.type === 'news') {
    const x = G.I.items[+k]
    facts = x ? `<p>${esc(x.title)}</p><p class="meta">${esc(fmtDate(x.date))}・${esc(x.media || '')} <a href="${esc(x.url)}" target="_blank" rel="noopener">記事を開く</a></p>` : ''
  } else if (n.type === 'event') {
    const x = G.I.sanctions[+k]
    facts = x ? `<ul class="gfacts"><li><span>日付</span><b>${esc(x.d)}</b></li><li><span>処分した機関</span><b>${esc(x.agency)}</b></li><li><span>種類</span><b>${esc(x.action)}</b></li>${x.period_from ? `<li><span>期間</span><b>${esc(fmtDate(x.period_from))}〜${esc(fmtDate(x.period_to) || '')}</b></li>` : ''}</ul>
      <p>${esc(x.name)}</p>${x.law ? `<p class="meta">根拠: ${esc(x.law)}</p>` : ''}${x.cause ? `<p class="meta">原因となった事実: ${esc(x.cause.slice(0, 400))}${x.cause.length > 400 ? '…' : ''}</p>` : ''}
      <p class="meta"><a href="${esc(x.source_url)}" target="_blank" rel="noopener">国交省ネガティブ情報の詳細</a>${x.press_url ? ` ・ <a href="${esc(x.press_url)}" target="_blank" rel="noopener">発表資料</a>` : ''}</p>` : ''
  } else if (n.type === 'agency') {
    const ts = (await loadTenders().catch(() => [])).filter((x) => x.bureau === k)
    const recent = ts.sort((a, b) => String(fmtDate(b.contract_date)).localeCompare(String(fmtDate(a.contract_date)))).slice(0, 5)
    const sb = G.I.sanctionsBy.get(k) || []
    facts = ts.length || !sb.length ? `<p class="meta">入札結果 ${ts.length.toLocaleString()}件（${k.startsWith('lg:') ? esc(ts[0]?.source_name || 'この自治体の入札結果') : '国土交通省の入札結果データ'}）</p>` : ''
    if (sb.length) facts += `<p class="meta">監督処分・指名停止 ${sb.length.toLocaleString()}件（国交省ネガティブ情報）</p>`
    facts += `${recent.length ? `<ul class="groles">${recent.map((x) => `<li>${esc(x.title)} <span class="meta">${esc(fmtDate(x.contract_date))}・${esc(x.winner || '')}${x.source_url ? ` <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a>` : ''}</span></li>`).join('')}</ul>` : ''}`
  } else if (n.type === 'project') {
    const x = (await loadProjects()).find((r) => r.project_id === k)
    if (x) {
      facts = `<ul class="gfacts"><li><span>段階</span><b>${esc(x.stage || '')}</b></li><li><span>日付</span><b>${esc(fmtDate(x.date))}</b></li>${x.pref || x.city ? `<li><span>場所</span><b>${esc((x.pref || '') + (x.city || ''))}</b></li>` : ''}${x.area ? `<li><span>延べ面積</span><b>${Math.round(x.area).toLocaleString()}㎡</b></li>` : ''}</ul>
        ${x.use ? `<p class="meta">用途: ${esc(x.use)}</p>` : ''}${projectParties(x)}
        <p class="meta">${esc(x.source_name || '')} <a href="${esc(x.source_url)}" target="_blank" rel="noopener">出典</a>${x.confidence === 'C' ? '・見出しからの読み取り（推定）' : ''}</p>`
      if (x.city) open = { q: `${x.city}の物件`, label: `${x.city}の物件を地図で見る` }
    }
  } else if (n.type === 'segment') {
    const [c, seg] = [k.split('|')[0], k.split('|').slice(1).join('|')]
    const s = (await detailIndex('segment_construction.parquet'))?.get(c)?.filter((x) => x.segment === seg).sort((a, b) => String(b.period).localeCompare(String(a.period))) || []
    facts = s[0] ? `<ul class="gfacts"><li><span>売上</span><b>${fmtValue('revenue', s[0].revenue)}円</b>${s[1]?.revenue ? `<em class="${s[0].revenue >= s[1].revenue ? 'up' : 'down'}">${pct(yoy(s[0].revenue, s[1].revenue))}</em>` : ''}</li>${s[0].profit != null ? `<li><span>利益</span><b>${fmtValue('revenue', s[0].profit)}円</b></li>` : ''}</ul><p class="meta">${esc(s[0].period)}期・${esc(gctx.corpName(c))}のセグメント</p>` : ''
    open = { q: `${gctx.shortName(c)}のセグメント推移`, label: 'セグメントの推移を見る' }
  }
  const conns = connectionsOf(G, n.id)
  side.innerHTML = `<p class="gtype"><i style="--c:${GTYPES[n.type].color}"></i>${esc(GTYPES[n.type].name)}</p><h3>${esc(n.label)}</h3>${n.type === 'company' && /^c:\d{13}$/.test(n.id) ? WL.watchButton({ type: 'company', corp_no: n.id.slice(2), name: n.label }, true) : ''}${facts}
    ${open ? `<button type="button" class="gopen" data-q="${esc(open.q)}">${esc(open.label)}</button>` : ''}
    ${conns.map((g) => `<details${conns.length <= 3 ? ' open' : ''}><summary>${esc(g.name)} <small>${g.items.length}</small></summary><ul>${g.items.map((x) => `<li><button type="button" class="link" data-id="${esc(x.n.id)}">${esc(x.n.label)}</button>${x.note ? ` <span class="meta">${esc(x.note)}</span>` : ''}</li>`).join('')}</ul></details>`).join('')}`
  WL.bindWatchButtons(side)
  side.querySelector('.gopen')?.addEventListener('click', (e) => { const q = e.currentTarget.dataset.q; qInput.value = q; search(q); scrollTo({ top: 0 }) })
  side.querySelectorAll('[data-id]').forEach((b) => b.addEventListener('click', () => {
    const m = G.nodes.find((x) => x.id === b.dataset.id)
    if (!m) return
    graphGo(m.id)
  }))
}
