// 「つながりをたどる」検索の中身（画面は trace.js）。data/views/trace.json（scripts/trace_export.py）の点と線だけで答える。AIは使わない。
//   質問を読む    looksLike()（この画面で答える質問か）→ plan()（条件の並びに分ける）
//   たどる        run(): 「鹿島の子会社のうち処分を受けた会社」のように、線を何段もたどり、条件で絞る
//   道すじ        routes(): 2つの点をつなぐ短い道すじ
//   推定          似た会社・組む候補・次に競いそうな会社。どれも理由になった線を一緒に返す
// 推定と、確からしさ C（見出しや略称からの読み取り）の線は、いつも「推定」と分けて返す。
import { norm as onorm } from '../ontology.js'

const key = (s) => onorm(s).replace(/ /g, '')

// ---------- 線の種類 ----------
// fwd/back: 線の a→b・b→a の向きの言い方。cost: 道すじを探すときの遠さ（弱い線ほど遠い）。w: 近さに効く重み
export const KINDS = {
  parent: { name: '親子会社', fwd: '子会社', back: '親会社', cost: 0.5, w: 3, src: '有価証券報告書「関係会社の状況」' },
  partner: { name: '協業・提携', fwd: '協業', back: '協業', cost: 0.8, w: 2.5, src: 'ニュースの見出し' },
  holder: { name: '大株主', fwd: '株を持つ先', back: '大株主', cost: 0.8, w: 2.5, src: '有価証券報告書「大株主の状況」' },
  xhold: { name: '政策保有株', fwd: '株を持つ先', back: '株主', cost: 1, w: 1.2, src: '有価証券報告書「株式の保有状況」' },
  merged: { name: '合併', fwd: '合併先', back: '合併した会社', cost: 0.6, w: 2, src: '国税庁 法人番号公表サイト' },
  client: { name: '施主と施工', fwd: '施主', back: '施工会社', cost: 0.9, w: 2, src: '標識設置届・業界紙などの見出し' },
  jv: { name: 'JV', fwd: 'JVの相手', back: 'JVの相手', cost: 0.9, w: 2, src: '国と自治体の入札結果' },
  officer: { name: '役員', fwd: '役員を務める会社', back: '役員', cost: 0.8, w: 1, src: '有価証券報告書「役員の状況」' },
  builds: { name: '施工', fwd: '施工した物件', back: '施工会社', cost: 0.9, w: 1, src: '標識設置届・見出し' },
  designs: { name: '設計', fwd: '設計した物件', back: '設計者', cost: 0.9, w: 1, src: '標識設置届・見出し' },
  orders: { name: '施主', fwd: '施主の物件', back: '施主', cost: 0.9, w: 1, src: '標識設置届・見出し' },
  rival: { name: '同じ入札で競合', fwd: '入札の競争相手', back: '入札の競争相手', cost: 1.5, w: 1, src: '国と自治体の入札結果' },
  conews: { name: '同じ見出し', fwd: '同じ見出しに出た会社', back: '同じ見出しに出た会社', cost: 1.5, w: 0.8, src: 'ニュースの見出し' },
  tech: { name: '技術', fwd: '技術', back: '手がける会社', cost: 1.5, w: 0, src: '特許・ニュース・発表など' },
  won: { name: '公共工事を受注', fwd: '発注者', back: '受注した会社', cost: 1.9, w: 0, src: '国と自治体の入札結果' },
  award: { name: '表彰', fwd: '表彰した機関', back: '表彰された会社', cost: 2.6, w: 0, src: 'Gビズインフォ' },
  subsidy: { name: '補助金', fwd: '補助金を出した機関', back: '補助金を受けた会社', cost: 3.2, w: 0, src: 'Gビズインフォ' },
  procure: { name: '国との契約', fwd: '契約した機関', back: '契約した会社', cost: 3.2, w: 0, src: 'Gビズインフォ' },
  member: { name: '会員', fwd: '会員になっている団体', back: '会員の会社', cost: 2.4, w: 0, src: '国土交通省の会員名簿' },
  sanction: { name: '処分', fwd: '処分した機関', back: '処分を受けた会社', cost: Infinity, w: 0, src: '国土交通省 ネガティブ情報等検索サイト' },
}
const SURE = { A: 1, B: 0.9, C: 0.6 }

// ---------- 読み込んだグラフを引きやすくする ----------
export function index(doc, onto) {
  const { id, t, n: name } = doc.nodes, N = id.length
  const E = { rel: [], a: [], b: [], n: [], d: [], c: [], x: [] }
  for (const [rel, r] of Object.entries(doc.rels)) for (let i = 0; i < r.a.length; i++) {
    E.rel.push(rel); E.a.push(r.a[i]); E.b.push(r.b[i]); E.n.push(r.n[i]); E.d.push(r.d[i]); E.c.push(r.c[i]); E.x.push(r.x[i])
  }
  const adj = Array.from({ length: N }, () => [])
  for (let e = 0; e < E.rel.length; e++) { adj[E.a[e]].push(e); adj[E.b[e]].push(e) }
  const at = new Map(id.map((k, i) => [k, i]))
  const cats = new Map()   // 会社 → 業界区分
  for (const g of onto.categories) for (const c of g.members) { const i = at.get(c); if (i != null) { if (!cats.has(i)) cats.set(i, new Set()); cats.get(i).add(g.id) } }
  return { doc, onto, N, id, t, name, E, adj, at, cats, trades: doc.attr.trade, pref: doc.attr.pref, dict: null }
}
const other = (G, e, i) => G.E.a[e] === i ? G.E.b[e] : G.E.a[e]
const isCo = (G, i) => G.t[i] === 'c' || G.t[i] === 'o'
/** i から rel の線で隣へ。dir 1: a→b の向き / -1: b→a / 0: 両方 */
function* hop(G, i, rel, dir = 0) {
  for (const e of G.adj[i]) if (G.E.rel[e] === rel && (!dir || (dir > 0 ? G.E.a[e] === i : G.E.b[e] === i))) yield [other(G, e, i), e]
}
const weight = (G, e) => {
  const rel = G.E.rel[e], n = G.E.n[e] || 0
  const s = rel === 'holder' || rel === 'parent' ? 1 + n / 40 : rel === 'xhold' ? 0.5 + Math.log10(1 + n) / 3 : rel === 'tech' ? techWeight(G, e) : Math.log2(1 + Math.max(1, n))
  return s * (SURE[G.E.c[e]] || 0.6)
}
// 技術の強さ: 特許は1件ずつ、ニュースと各社の発表は少し重く（今の取り組みなので）、補助金・工事も足す
function techWeight(G, e) {
  const [p, n, r, s, w] = G.E.x[e][0]
  return Math.log2(1 + p) + 1.3 * Math.log2(1 + n + r) + Math.log2(1 + s + w)
}

// ---------- 言葉 ----------
// 会社 → 会社の関係。next(G, i) は [隣, 線] を返す。inv: 逆向き（「子会社が処分を受けた会社」で使う）
const both = (rel) => (G, i) => hop(G, i, rel)
const RELS = {
  child: { name: '子会社', words: ['子会社', 'グループ会社', '関係会社', '関連会社', '傘下の会社', '傘下'], inv: 'parentOf', next: (G, i) => hop(G, i, 'parent', 1) },
  parentOf: { name: '親会社', words: ['親会社'], inv: 'child', next: (G, i) => hop(G, i, 'parent', -1) },
  group: { name: 'グループ（親・子・孫）', words: ['グループ全体', 'グループ内', 'グループ', '企業グループ'], inv: 'group', derived: true, next: group },
  rival: { name: '入札の競争相手', words: ['競合他社', '競合相手', '競合', 'ライバル', '競争相手', '競り合う', '競り合っている', '競っている', '競う', '同じ入札'], inv: 'rival', next: both('rival') },
  partner: { name: '協業・提携の相手', words: ['協業相手', '協業先', '協業', '提携先', '提携', '共同開発', '共同研究', '組んでいる', '組んだ', 'パートナー', '連携'], inv: 'partner', next: both('partner') },
  jv: { name: 'JVの相手', words: ['JV', '共同企業体', 'ジョイントベンチャー'], inv: 'jv', next: both('jv') },
  client: { name: '施主', words: ['施主', '建築主', '発注元', '得意先'], inv: 'builder', next: (G, i) => hop(G, i, 'client', 1) },
  builder: { name: '物件の施工会社', words: ['施工会社', '施工者', '元請'], inv: 'client', next: (G, i) => hop(G, i, 'client', -1) },
  holder: { name: '大株主', words: ['大株主', '筆頭株主', '主要株主', '株主'], inv: 'holding', next: (G, i) => hop(G, i, 'holder', -1) },
  holding: { name: '大株主になっている先', words: ['出資先', '投資先'], inv: 'holder', next: (G, i) => hop(G, i, 'holder', 1) },
  xhold: { name: '株の持ち合い・政策保有', words: ['持ち合い', '持合い', '株を持ち合う', '株を持ち合っている', '政策保有株', '保有株', '株を持つ', '株を持っている', '株を保有'], inv: 'xhold', next: both('xhold') },
  merged: { name: '合併の相手', words: ['合併', '吸収合併', '経営統合'], inv: 'merged', next: both('merged') },
  sameOfficer: { name: '同じ人が役員の会社', words: ['同じ役員', '役員を兼ねる', '役員の兼任', '兼任', '役員がつながる', '役員でつながる', '同じ人が役員'], inv: 'sameOfficer', next: shareOfficer },
  conews: { name: '同じ見出しに出た会社', words: ['ニュースで一緒', '同じニュース', '一緒に報じられた'], inv: 'conews', next: both('conews') },
  similar: { name: '似た会社', words: ['似た会社', '似ている会社', '似た', '似ている', '似てる', '類似企業', '類似'], guess: true, rank: similar },
  candidate: { name: '組む候補', words: ['組みそうな', '組みそう', '組む候補', '組むなら', '組むとしたら', '組めそうな', '組むべき', '相性の良い', '相性のいい', '相性', 'パートナー候補', '協業候補', '提携候補', '協業相手の候補', '提携先の候補', '協業先の候補'], guess: true, rank: candidates },
  nextRival: { name: '次に競いそうな会社', words: ['次に競いそうな', '次に競う', 'これから競う', 'これから競いそうな', '競いそうな', '競合しそうな', '競合になりそうな', 'ぶつかりそうな', '新しいライバル', '新たなライバル', '次のライバル'], guess: true, rank: nextRivals },
  near: { name: 'つながりの強い会社', words: ['つながりの強い', 'つながりが強い', '繋がりの強い', '繋がりが強い', 'つながりの深い', 'つながりが深い', '関係の深い', '関係が深い', '関係の強い', '関係が強い', '関係の近い', 'つながりの近い'], rank: nearest },
}
// 会社についての事実。線の先は機関・物件・技術
const FACTS = {
  sanction: { name: '処分を受けた', no: '処分を受けていない', rel: 'sanction', words: ['行政処分', '監督処分', '指名停止', '営業停止', '許可取消', '処分', '不祥事', '法令違反', '違反'] },
  award: { name: '国の表彰・認定を受けた', no: '国の表彰・認定がない', rel: 'award', words: ['優良工事表彰', '優良工事', '表彰', '受賞', '顕彰'] },
  subsidy: { name: '補助金を受けた', no: '補助金を受けていない', rel: 'subsidy', words: ['補助金', '助成金', '補助事業'] },
  procure: { name: '国と契約した', no: '国との契約がない', rel: 'procure', words: ['国との契約', '政府調達', '国の調達', '官公需'] },
  won: { name: '公共工事を受注した', no: '公共工事の受注がない', rel: 'won', words: ['公共工事', '落札', '国の工事', '工事を受注', '受注'] },
  member: { name: '国交省のフィジカルAIコンソーシアム会員', no: 'フィジカルAIコンソーシアム会員ではない', rel: 'member', words: ['フィジカルAIのコンソーシアム会員', 'フィジカルAIのコンソーシアム', 'フィジカルAIコンソーシアム', 'フィジカルAI活用推進コンソーシアム', 'フィジカルAIの会員', 'フィジカルAIコンソ', 'コンソーシアム会員', 'コンソーシアム', 'コンソ'] },
  patent: { name: '特許を持つ', no: '特許がない', words: ['特許', '知財'] },
  built: { name: '建てた物件がある', no: '建てた物件がない', rel: 'builds', words: ['施工実績', '施工した物件', '建てた物件'] },
}
const LISTED = { 上場企業: 1, 上場会社: 1, 上場: 1, 非上場: 0, 未上場: 0 }
// 言い方が種類を指しているときは、根拠の文字でも絞る: [言葉, 根拠に含む文字, 条件の言い方]
const ONLY = [['指名停止', /指名停止/, '指名停止を受けた'], ['営業停止', /営業停止|営業の停止/, '営業停止を受けた'], ['許可取消', /取消/, '許可を取り消された'], ['優良工事', /工事|優良|優秀/, '優良工事などの表彰を受けた'], ['優良工事表彰', /工事|優良|優秀/, '優良工事などの表彰を受けた']]
const AGENCY_WORDS = { 国土交通省: ['国交省'], 経済産業省: ['経産省'], 厚生労働省: ['厚労省'], 農林水産省: ['農水省'] }
const BUREAU = { thr: '東北', ktr: '関東', hrr: '北陸', cbr: '中部', kkr: '近畿', cgr: '中国', skr: '四国', qsr: '九州' }
// 条件の言葉として読まなくてよい語
const FILL = ['会社', '企業', '業者', '建設会社', '建設業者', '建設業', '教えて', '調べて', '探して', '一覧', 'リスト', 'どこ', 'どの', 'どんな', 'ある', 'いる', '持つ', '持って', '持っている', '受けた', '受けて', '受けている', '受けたことがある', 'された', 'されて',
  'している', 'した', 'する', 'して', 'うち', 'なか', '中', '中で', 'その', 'かつ', 'しかも', 'さらに', 'そして', 'また', 'または', 'もしくは', 'あるいは', '両方', 'どちらも', 'どちらとも', '共通', '共通の', '強い', '強み', '得意', '得意な', '手がける', '手掛ける', '取り組む', '取り組んで', '取り組み', '取組', 'やっている', '使う', '使って', '開発', '技術', '工事', 'ついて', '関する', '関係', 'つながり', '繋がり', 'つながる', 'どう', 'どうつながる', '接点', '道すじ', '経路', '実績', '経験', 'こと', 'もの', '最近', 'から', 'まで', 'です', 'ます', 'ください', '知りたい', '見たい', '見せて', '相手', '候補', '名前', '本社', '系', '系列', '国', '国の', '国に', 'から', '回', '件', '以上', 'ない', 'なし', '間', '次に', 'まだ', '出た', '出して', '多い', '順', '社', '業界', '日本', '拠点', '先', '分野', '物件', '出願', '保有', '提出', 'できる', '出て', '話題', 'ニュース', '事例', '全部', 'すべて', '主な', '会員', '入っている', '参加', '参加している']

/** 名前・言葉の辞書。同じ長さなら関係や技術の語を先に取る */
function dictionary(G) {
  if (G.dict) return G.dict
  const byHead = new Map(), seen = new Map()
  const put = (word, kind, ref, rank = 0) => {
    const k = key(word)
    if (k.length < (kind === 'node' ? 2 : 1)) return
    if (seen.has(k)) { const s = seen.get(k); if (s.kind === 'node' && kind === 'node' && rank > s.rank) { s.ref = ref; s.rank = rank } return }
    const x = { k, kind, ref, rank }
    seen.set(k, x)
    if (!byHead.has(k[0])) byHead.set(k[0], [])
    byHead.get(k[0]).push(x)
  }
  for (const [id, r] of Object.entries(RELS)) for (const w of r.words) put(w, 'rel', id)
  for (const [id, f] of Object.entries(FACTS)) for (const w of f.words) put(w, 'fact', id)
  for (const [w, v] of Object.entries(LISTED)) put(w, 'listed', v)
  for (const t of G.onto.tech.techs) for (const w of [t.name, ...t.words]) put(w, 'tech', [t.id])
  for (const g of G.onto.tech.groups) for (const w of g.words) put(w, 'tech', G.onto.tech.techs.filter((t) => t.group === g.id).map((t) => t.id))
  put('人工知能', 'tech', ['vision', 'genai']); put('AI', 'tech', ['vision', 'genai'])
  for (const c of G.onto.companies) { const i = G.at.get(c.corp_no); if (i != null) for (const w of [c.short, ...c.aliases, ...c.former_names, ...c.aliases_en]) put(w, 'node', i, 1e9) }
  for (const o of G.onto.tech.orgs) { const i = G.at.get('o:' + o.id); if (i != null) for (const w of o.names) put(w, 'node', i, 1e9) }
  for (const c of G.onto.categories) for (const w of c.aliases) put(w, 'cat', c)
  for (const p of G.onto.places.prefectures) for (const w of new Set([p.name, p.short])) put(w, 'pref', [p.name])
  for (const r of G.onto.places.regions) for (const w of r.words) put(w, 'pref', r.prefectures)
  for (const t of G.onto.trades) for (const w of t.words) put(w, 'trade', t)
  for (const w of FILL) put(w, 'fill', w)
  for (const [b, n] of Object.entries(BUREAU)) { const i = G.at.get('a:' + b); if (i != null) for (const w of [n + '地方整備局', n + '整備局', n + '地整']) put(w, 'node', i, 1e9) }
  const ga = (i) => G.at.get('a:gov:' + G.name[i])
  for (let i = 0; i < G.N; i++) {
    const n = G.name[i], deg = G.adj[i].length
    if (G.t[i] === 'a') { put(n, 'node', i, 1e6 + deg); for (const w of AGENCY_WORDS[n] || []) put(w, 'node', ga(i) ?? i, 1e6 + deg) }
    else if (G.t[i] === 'p') put(n, 'node', i, 10 + deg)
    else if (G.t[i] === 'o') put(n, 'node', i, 1e9)
    // 普通の言葉と同じ社名（「スコープ」「サイン」）を拾わないよう、短いものと、かな・英字だけの短いものは外す
    else if (isCo(G, i) && ([...n].length >= 4 || /(?:建設|組|工業|土木|電設|設備|工務店|道路|建機)$/.test(n) && [...n].length >= 3) && !/^[ァ-ヶー]{1,4}$|^[A-Za-z]{1,3}$/.test(n)) put(n, 'node', i, deg)
  }
  for (const l of byHead.values()) l.sort((a, b) => b.k.length - a.k.length)
  return G.dict = { byHead, seen }
}

/** 文を、辞書に当たる語と、その間の文字に分ける */
function tokenize(G, raw) {
  const { byHead } = dictionary(G), s = key(raw.replace(/株式会社|\(株\)|（株）/g, '')), out = []
  let gap = '', i = 0
  while (i < s.length) {
    let m, hit = null
    if ((m = /^(?:20)?(\d\d)年(以降|から|以後)?/.exec(s.slice(i)))) { out.push({ kind: 'since', ref: `20${m[1]}`, exact: !m[2], gap, word: m[0] }); gap = ''; i += m[0].length; continue }
    if ((m = /^(?:直近|最近|ココ|過去)(\d+)年(?:間|以内)?/.exec(s.slice(i)))) { out.push({ kind: 'recent', ref: +m[1], gap, word: m[0] }); gap = ''; i += m[0].length; continue }
    if ((m = /^(\d+)(?:回|件|社)以上/.exec(s.slice(i)))) { out.push({ kind: 'min', ref: +m[1], gap, word: m[0] }); gap = ''; i += m[0].length; continue }
    for (const x of byHead.get(s[i]) || []) {
      if (!s.startsWith(x.k, i)) continue
      // 英字の語は、もっと長い英単語の一部なら取らない。県の短い名前は「大阪市」「千葉銀行」の一部なら取らない
      if (/^[a-z0-9]+$/.test(x.k) && (/[a-z0-9]/.test(s[i - 1] || '') || /[a-z0-9]/.test(s[i + x.k.length] || ''))) continue
      hit = x; break
    }
    if (hit) { out.push({ kind: hit.kind, ref: hit.ref, gap, word: hit.k }); gap = ''; i += hit.k.length } else gap += s[i++]
  }
  out.tail = gap
  // 読み取れなかった語: 辞書に無い漢字・カタカナ・英字の続き。助詞と活用は数えない
  out.unread = [...out.map((t) => t.gap), gap].flatMap((g) => g.split(/[、。・,.!?！？「」『』()（）【】\s]+/)).flatMap((g) => g.match(/[一-龠々]{2,}|[a-z0-9]{2,}/g) || [])
  return out
}

const ALONE = ['partner', 'sameOfficer', 'group', 'builder']   // 1段だけでも、ほかの画面に答えが無い関係

// ---------- この画面で答える質問か ----------
const PATH_Q = /(?:つなが|繋が|関係|接点|道すじ|どうたど)/
let LIKE = null
/** データを読む前に、質問の言葉だけで決める。条件が2つ以上か、道すじか、推定の質問 */
export function looksLike(raw, P, tech) {
  const s = key(raw)
  if (/受注高|手持ち工事|決算|売上|利益|年収/.test(raw)) return false
  LIKE ??= (() => {
    const re = (ws) => new RegExp(ws.map(key).sort((a, b) => b.length - a.length).map((w) => w.replace(/[.*+?^${}()|[\]\\\/]/g, '\\$&')).join('|'), 'g')
    return { rels: Object.entries(RELS).filter(([, r]) => !r.rank).map(([k, r]) => [k, re(r.words)]), guess: re(Object.values(RELS).filter((r) => r.rank).flatMap((r) => r.words)),
      facts: Object.entries(FACTS).map(([k, f]) => [k, re(f.words)]), tech: re([...tech.groups.flatMap((g) => g.words), ...tech.techs.flatMap((t) => t.words)]) }
  })()
  const has = (re) => { re.lastIndex = 0; return re.test(s) }
  const named = P.companies.length + P.people.length, techs = has(LIKE.tech)
  if (has(LIKE.guess)) return named > 0 || techs || /[一-龠ァ-ヶa-z]{2,}(?:ト|ニ|ノ)/.test(s)
  if (P.companies.length >= 2 && P.companies.length + P.people.length === 2 && PATH_Q.test(raw) && !P.categories.length) return true
  if (/(?:と|ト).+(?:の|ノ)(?:つながり|繋がり|関係|接点|道すじ)(?:は|を.*)?[?？。]?$/.test(raw.trim()) && !P.categories.length && !/(?:人間|資本|取引)関係/.test(raw)) return true
  const rels = LIKE.rels.filter(([, re]) => has(re)).length, facts = LIKE.facts.filter(([, re]) => has(re)).map(([k]) => k)
  const where = P.prefSet || P.categories.length || P.trades.length || /上場/.test(raw)
  if (rels + facts.length >= 2 || rels && P.companies.length > 1 && /共通|両方|どちらも/.test(raw)) return true
  if (rels && (techs || (named && where))) return true
  if (rels && named && /(?:子会社|競合|ライバル|協業先|提携先|株主|施主)の.*(?:子会社|競合|ライバル|協業先|提携先|株主|施主)/.test(raw)) return true
  if (rels && !named && /の(?:会社|企業).*$/.test(raw) === false && facts.length) return true
  if (techs && (facts.some((f) => f !== 'patent') || /に強い|が強い|得意|手がけ|手掛け|取り組(?:む|んで)|やっている|持つ会社|ができる/.test(raw))) return true
  if (/協業先|協業相手|提携先|共同開発(?:先|相手)|役員を兼ね|同じ役員/.test(raw)) return true
  return facts.length > 0 && /(?:ていない|てない|がない|のない|なし)/.test(raw) && (named || where || techs)
}

// ---------- 質問を条件の並びにする ----------
const NEG = /^(?:ヲ|ガ|ハ|ニ|モ|ノ|サレ|シ|テ|デ|受ケ|持ッ|取ッ|組ン|出|モ|ラッ|合ッ|ト|競ッ)*(?:テイナイ|デイナイ|テナイ|デナイ|ナイ|ナシ|タコトガナイ|テオラズ|ズ)/
export function plan(G, raw) {
  const T = tokenize(G, raw), steps = [], read = []
  const unread = new Set(T.unread)
  // 2つの点の道すじ
  const nodes = T.filter((t) => t.kind === 'node' || t.kind === 'tech' && t.ref.length === 1).map((t) => t.kind === 'tech' ? G.at.get('t:' + t.ref[0]) : t.ref)
  const uniq = [...new Set(nodes)].filter((x) => x != null)
  if (uniq.length === 2 && PATH_Q.test(raw) && !T.some((t) => ['rel', 'fact'].includes(t.kind))) return { mode: 'route', a: uniq[0], b: uniq[1], unread: [...unread] }

  let pend = [], tech = null, place = null, min = 0, since = null, inner = null, lastWord = ''
  const techStep = () => { if (tech) {
    const last = (inner || steps).at(-1)
    if (last?.rel === 'candidate' && !last.tech) { last.tech = tech.ref; tech = null; return }   // 「鹿島と組みそうなロボットの会社」
    add({ type: 'tech', ids: tech.ref, word: tech.word }); tech = null
  } }
  const add = (s) => { (inner || steps).push(s) }
  const closeInner = () => { if (inner?.length) { steps.push({ type: 'inner', rel: inner.rel, steps: [...inner], or: inner.or }); inner = null } }
  const rest = (k) => { let r = ''; for (let j = k + 1; j < T.length; j++) { r += T[j].gap + T[j].word; if (r.length > 14) break } return r + (k >= T.length - 1 ? T.tail : '') || T.tail }
  T.forEach((t, k) => {
    const gap = t.gap, tail = (T[k + 1]?.gap ?? T.tail), after = k + 1 < T.length ? rest(k) + (k + 2 >= T.length ? T.tail : '') : T.tail
    const neg = NEG.test(after) && !/^[^、]*(?:、)/.test(after.match(NEG)[0])
    const or = /(?:マタハ|モシクハ|アルイハ)$/.test(lastWord + gap) || /^(?:マタハ|モシクハ|アルイハ)$/.test(lastWord)
    if (t.kind === 'node') {
      if (G.t[t.ref] === 'a') place = { node: t.ref, word: t.word }
      else if (pend.length) pend.push(t.ref)
      else pend = [t.ref]
    } else if (t.kind === 'tech') {
      if (tech && /^(?:ト|モ|トモニ)$/.test(gap)) { const a = tech; tech = null; add({ type: 'tech', ids: a.ref, word: a.word }); tech = t }   // 「ドローンとBIM」は両方
      else if (tech) tech = { ref: [...new Set([...tech.ref, ...t.ref])], word: tech.word + '・' + t.word }
      else tech = t
    } else if (t.kind === 'rel') {
      const r = RELS[t.ref], cur = (inner || steps).length > 0
      if (r.rank) {
        if (!pend.length) { techStep(); if (!cur) { lastWord = t.word; return } }
        add({ type: 'rel', rel: t.ref, of: pend.length ? pend : null, tech: pend.length && tech ? tech.ref : null, min, or })
        if (pend.length) tech = null
      } else if (pend.length) {
        const q = tech; tech = null
        add({ type: 'rel', rel: t.ref, of: pend, neg, min, or })
        if (q) add({ type: 'tech', ids: q.ref, word: q.word })
        closeInner()
      } else {
        techStep()
        // 直前が「…会社の」「…会社と」なら、そこまでに見つけた会社からもう1段たどる。「で」「、」で切れていれば新しい条件
        const chain = (inner || steps).length > 0 && !inner && /^(?:ノ|ト|ニ|カラ|ガ)?$/.test(gap) && !/(?:ウチ|ナカ|中|中デ|カツ|シカモ|サラニ)$/.test(lastWord) && /^(?:ノ|ト|カラ)/.test(gap)
        if (chain) add({ type: 'chain', rel: t.ref, min })
        else if (/^ガ/.test(tail) && !neg && T.slice(k + 1).some((x) => ['fact', 'tech', 'rel'].includes(x.kind))) inner = Object.assign([], { rel: t.ref, or })   // 「子会社が処分を受けた」
        else add({ type: 'has', rel: t.ref, neg, min, or })
      }
      pend = []; min = 0
    } else if (t.kind === 'fact') {
      const f = FACTS[t.ref]
      if (t.ref === 'won' && /高/.test(tail.slice(0, 1))) { lastWord = t.word; return }
      let agency = place?.node
      // 「福岡県の工事を受注」: 県の名前が発注者の名前でもあるとき
      const last = (inner || steps).at(-1)
      if (!agency && f.rel && last?.type === 'pref' && last.adjacent === k - 1 && ['won', 'sanction'].includes(t.ref) && /^(?:ノ|カラ|ニ)?$/.test(gap + '')) {
        const i = G.idx?.get(last.names[0]) ?? (G.idx = agencyByName(G)).get(last.names[0])
        if (i && last.names.length === 1) { agency = i; (inner || steps).pop() }
      }
      if (pend.length && !steps.length) { add({ type: 'self', of: pend }); pend = [] }
      if (t.ref === 'patent' && tech) { add({ type: 'tech', ids: tech.ref, word: tech.word, patent: true, neg, or }); tech = null }
      else {
        techStep()
        // 同じ種類の語が続くとき（「優良工事の表彰」）は1つの条件
        if (!(last?.type === 'fact' && last.fact === t.ref && !last.neg && !neg && gap.length < 3)) add({ type: 'fact', fact: t.ref, agency, neg, min, or, only: ONLY.find(([w]) => t.word === key(w)) })
        else if (agency) last.agency = agency
      }
      place = null; min = 0
      closeInner()
    } else if (t.kind === 'pref') add({ type: 'pref', names: t.ref, word: t.word, adjacent: T[k + 1]?.kind === 'fill' && /工事/.test(T[k + 1].word) ? k + 1 : k })
    else if (t.kind === 'cat') add({ type: 'cat', id: t.ref.id, name: t.ref.name, neg })
    else if (t.kind === 'trade') add({ type: 'trade', i: G.onto.trades.indexOf(t.ref), name: t.ref.name })
    else if (t.kind === 'listed') add({ type: 'listed', v: t.ref })
    else if (t.kind === 'min') min = t.ref
    else if (t.kind === 'since') since = { from: t.ref, to: t.exact ? t.ref : null }
    else if (t.kind === 'recent') { const y = +G.doc.asof.slice(0, 4) - t.ref; since = { from: y + G.doc.asof.slice(4, 7) } }
    lastWord = t.word
  })
  techStep()
  closeInner()
  if (inner) steps.push({ type: 'has', rel: inner.rel })
  // 「5回以上競合」ではなく「競合が5回以上」のとき
  if (min) { const s = [...steps].reverse().find((x) => ['rel', 'fact', 'has', 'chain'].includes(x.type)); if (s) s.min = min }
  for (const n of pend) unread.add(G.name[n])
  if (place) unread.add(place.word)
  const real = steps.filter((s) => !['pref', 'cat', 'trade', 'listed'].includes(s.type))
  if (!real.length || steps.length < 2 && !RELS[steps[0].rel]?.rank && !['tech', 'inner'].includes(steps[0].type) && !ALONE.includes(steps[0].rel) && !(steps[0].of?.length > 1)) return null
  return { mode: 'set', steps, since, unread: [...unread] }
}
const agencyByName = (G) => { const m = new Map(); for (let i = 0; i < G.N; i++) if (G.t[i] === 'a') m.set(G.name[i], i); return m }

/** 条件を人が読める言葉に */
export function say(G, s) {
  const min = s.min ? `${s.min}回以上の` : '', nm = (l) => l.map((i) => G.name[i]).join('と')
  const techs = (ids) => { const g = G.onto.tech.groups.find((g) => { const all = G.onto.tech.techs.filter((t) => t.group === g.id); return all.length === ids.length && all.every((t) => ids.includes(t.id)) }); return g ? g.name : ids.map((i) => G.onto.tech.techs.find((t) => t.id === i).name).join('・') }
  if (s.type === 'rel') return !s.of ? RELS[s.rel].name : s.neg ? `${nm(s.of)}の${RELS[s.rel].name}ではない` : `${nm(s.of)}${{ similar: 'に', candidate: 'と', nextRival: 'と', near: 'と' }[s.rel] || 'の'}${min}${s.tech ? `${techs(s.tech)}で` : ''}${RELS[s.rel].name}`
  if (s.type === 'chain') return `その会社の${min}${RELS[s.rel].name}`
  if (s.type === 'has') return `${RELS[s.rel].name}が${s.neg ? 'ない' : 'ある'}`
  if (s.type === 'inner') return `${RELS[s.rel].name}が「${s.steps.map((x) => say(G, x)).join('、')}」`
  if (s.type === 'self') return nm(s.of)
  if (s.type === 'tech') return s.patent ? `${techs(s.ids)}の特許${s.neg ? 'がない' : 'を持つ'}` : `${techs(s.ids)}を手がける`
  if (s.type === 'fact') return `${s.agency != null ? G.name[s.agency] + 'から' : ''}${s.only ? s.only[2] + (s.neg ? 'ことがない' : '') : s.neg ? FACTS[s.fact].no : FACTS[s.fact].name}${s.min ? `（${s.min}件以上）` : ''}`
  if (s.type === 'pref') return `本社が${s.names.length > 1 ? s.names.map((n) => n.replace(/[都府県]$/, '')).join('・') : s.names[0]}`
  if (s.type === 'cat') return s.neg ? `${s.name}ではない` : s.name
  if (s.type === 'trade') return `${s.name}の許可がある`
  return s.v ? '上場している' : '上場していない'
}

// ---------- 条件を順に当てる ----------
// 集合は Map(点 → { score, ev: [{ s: 条件の番号, links: [{ from, e, mid }], why }], guess })
const inTime = (G, e, since) => !since || !G.E.d[e] || (G.E.d[e] >= since.from && (!since.to || G.E.d[e].slice(0, 4) <= since.to))
const dated = { parent: 0, officer: 0 }
const enough = (G, e, min) => !min || (G.E.n[e] || 0) >= min

function fromNodes(G, list, rel, s, since, prev) {
  const out = new Map()
  for (const i of list) for (const [j, e, mid] of RELS[rel].next(G, i)) {
    if (!isCo(G, j) || !enough(G, e, s.min) || (!(G.E.rel[e] in dated) && !inTime(G, e, since))) continue
    if (prev && prev.has(j) && list.length === 1) continue
    if (!out.has(j)) out.set(j, { score: 0, links: [] })
    const o = out.get(j)
    // 同じ相手との同じ種類の線（有報と辞書の両方にある親子など）は、割合などの分かる方だけ
    const dup = o.links.findIndex((l) => l.from === i && l.mid === mid && G.E.rel[l.e] === G.E.rel[e])
    if (dup >= 0) { if ((G.E.n[e] || 0) > (G.E.n[o.links[dup].e] || 0)) o.links[dup].e = e; continue }
    o.links.push({ from: i, e, mid }); o.score += weight(G, e) * (prev ? 0.6 + Math.min(1, (prev.get(i)?.score || 0) / 6) : 1)
  }
  for (const o of out.values()) o.links.sort((x, y) => weight(G, y.e) - weight(G, x.e))
  return out
}
/** 1つの条件に当たる会社。返り値 Map(点 → { score, links, why }) */
function matches(G, s, since, pool) {
  if (s.type === 'rel') {
    if (RELS[s.rel].rank) return RELS[s.rel].rank(G, s.of[0], s)
    const sets = s.of.map((i) => fromNodes(G, [i], s.rel, s, since))
    return sets.reduce((a, b) => { const o = new Map(); for (const [i, x] of a) if (b.has(i)) o.set(i, { score: x.score + b.get(i).score, links: [...x.links, ...b.get(i).links] }); return o })
  }
  const out = new Map(), all = pool ? pool.keys() : Array(G.N).keys()
  if (s.type === 'self') { for (const i of s.of) out.set(i, { score: 1, links: [] }); return out }
  if (s.type === 'tech') {
    const ids = new Set(s.ids.map((t) => G.at.get('t:' + t)))
    for (const i of all) {
      if (!isCo(G, i)) continue
      const links = []; let score = 0
      for (const e of G.adj[i]) if (G.E.rel[e] === 'tech' && ids.has(G.E.b[e]) && (!s.patent || G.E.x[e][0][0]) && inTime(G, e, since)) { links.push({ from: i, e }); score += techWeight(G, e) }
      if (links.length) out.set(i, { score, links: links.sort((a, b) => techWeight(G, b.e) - techWeight(G, a.e)) })
    }
    return out
  }
  if (s.type === 'fact') {
    const f = FACTS[s.fact]
    for (const i of all) {
      if (!isCo(G, i)) continue
      if (!f.rel) { const n = G.doc.attr.patents[i]; if (n >= (s.min || 1)) out.set(i, { score: Math.log10(1 + n), links: [], why: `特許${n.toLocaleString()}件（Gビズインフォ）` }); continue }
      const links = []; let score = 0, n = 0
      for (const e of G.adj[i]) if (G.E.rel[e] === f.rel && G.E.a[e] === i && (s.agency == null || sameAgency(G, G.E.b[e], s.agency)) && inTime(G, e, since) && (!s.only || s.only[1].test([].concat(G.E.x[e])[0]))) { links.push({ from: i, e }); score += weight(G, e); n += G.E.n[e] || 1 }
      if (links.length && n >= (s.min || 1)) out.set(i, { score: Math.min(6, score), links: links.sort((a, b) => G.E.d[b.e].localeCompare(G.E.d[a.e])) })
    }
    return out
  }
  if (s.type === 'has') {
    for (const i of all) { if (!isCo(G, i)) continue; const m = fromNodes(G, [i], s.rel, s, since); if (m.size) { const l = [...m].sort((a, b) => b[1].score - a[1].score); out.set(i, { score: Math.log2(1 + m.size), links: l.slice(0, 5).map(([j, x]) => ({ from: j, e: x.links[0].e, mid: x.links[0].mid })), why: `${RELS[s.rel].name}${m.size}社` }) } }
    return out
  }
  if (s.type === 'inner') {
    const sub = run(G, { steps: s.steps, since }).set, inv = RELS[s.rel].inv
    for (const [j, x] of fromNodes(G, [...sub.keys()], inv, {}, null, sub)) out.set(j, { score: x.score, links: x.links, via: sub })
    return out
  }
  const ok = s.type === 'pref' ? (() => { const set = new Set(s.names.map((n) => G.doc.prefs.indexOf(n))); return (i) => set.has(G.pref[i]) })()
    : s.type === 'cat' ? (i) => !!G.cats.get(i)?.has(s.id)
      : s.type === 'trade' ? (i) => G.trades[i].split('.').includes(String(s.i))
        : (i) => G.t[i] === 'c' && (G.doc.attr.listed[i] === '1') === !!s.v
  for (const i of all) if (isCo(G, i) && ok(i)) out.set(i, { score: 0, links: [] })
  return out
}
// 国土交通省は、入札の側では地方整備局ごとの点になっている
const sameAgency = (G, b, want) => b === want || G.name[b] === G.name[want] || /^国土交通省$/.test(G.name[want]) && /地方整備局|北海道開発局/.test(G.name[b])

export function run(G, { steps, since }) {
  let set = null
  const counts = [], start = new Set(steps.flatMap((s) => s.of || []))
  steps.forEach((s, k) => {
    if (s.type === 'chain' || s.type === 'rel' && !s.of) {
      const prev = set, guess = RELS[s.rel].rank
      set = new Map()
      const got = guess ? mergeGuess(G, prev, s) : fromNodes(G, [...prev.keys()], s.rel, s, since, prev)
      for (const [i, x] of got) if (!start.has(i)) set.set(i, { score: x.score, ev: [{ s: k, links: x.links, why: x.why, reasons: x.reasons, prev }] })
      counts.push(set.size); return
    }
    const m = matches(G, s, since, set && !s.or && !s.neg ? set : null)
    if (s.neg) {
      const base = set || new Map(Array.from(Array(G.N).keys()).filter((i) => G.t[i] === 'c').map((i) => [i, { score: 0, ev: [] }]))
      set = new Map([...base].filter(([i]) => !m.has(i)))
    } else if (s.or && set) for (const [i, x] of m) { const o = set.get(i) || { score: 0, ev: [] }; o.score += x.score; o.ev.push({ s: k, ...x }); set.set(i, o) }
    else {
      const next = new Map()
      for (const [i, x] of m) { const o = set?.get(i); if (set && !o) continue; next.set(i, { score: (o?.score || 0) + x.score, ev: [...(o?.ev || []), { s: k, links: x.links, why: x.why, reasons: x.reasons, prev: x.via }] }) }
      set = next
    }
    counts.push(set.size)
  })
  const list = [...(set || [])].sort((a, b) => b[1].score - a[1].score || G.adj[b[0]].length - G.adj[a[0]].length)
  return { set: set || new Map(), list, counts }
}
function mergeGuess(G, prev, s) {
  const out = new Map()
  for (const [i] of [...prev].sort((a, b) => b[1].score - a[1].score).slice(0, 5)) for (const [j, x] of RELS[s.rel].rank(G, i, s)) { if (prev.has(j)) continue; const o = out.get(j); if (!o) out.set(j, x); else o.score += x.score }
  return out
}
/** 答えが無いとき: 条件を1つずつ外して、何社になるか */
export function relax(G, p) {
  const out = []
  p.steps.forEach((s, k) => {
    if (s.type === 'chain' || p.steps[k + 1]?.type === 'chain' || p.steps.length < 2) return
    const steps = p.steps.filter((_, j) => j !== k)
    if (steps[0].type === 'chain' || steps.every((x) => ['pref', 'cat', 'trade', 'listed'].includes(x.type))) return
    const n = run(G, { steps, since: p.since }).list.length
    if (n) out.push({ without: s, steps, n })
  })
  return out.sort((a, b) => a.n - b.n)
}

// ---------- 線から導く関係 ----------
/** 親・子・孫・兄弟。合併で消えた会社は合併先に足す。返す線は最後の1本 */
function* group(G, i) {
  let top = i; const seen = new Set([i])
  for (let k = 0; k < 4; k++) { const up = [...hop(G, top, 'parent', -1)].filter(([j, e]) => !seen.has(j) && (!(G.E.n[e] > 0) || G.E.n[e] >= 50)); if (!up.length) break; top = up[0][0]; seen.add(top); yield [top, up[0][1]] }
  const q = [[top, 0]], down = new Set([top])
  while (q.length) {
    const [x, d] = q.shift()
    if (d > 3) continue
    for (const [j, e] of hop(G, x, 'parent', 1)) if (!down.has(j)) { down.add(j); if (j !== i && !seen.has(j)) yield [j, e, x === i ? null : x]; q.push([j, d + 1]) }
  }
}
function* shareOfficer(G, i) {
  const seen = new Set()
  for (const [p] of hop(G, i, 'officer', -1)) for (const [j, e] of hop(G, p, 'officer', 1)) if (j !== i && !seen.has(j + '|' + p)) { seen.add(j + '|' + p); yield [j, e, p] }
}

// ---------- 推定 ----------
const MONEY = /銀行|生命保険|生命$|証券|信託|海上|損害保険|損保|ファンド|投資|JPモルガン|共栄会|持株会/
const idf = (G, i) => 1 / Math.log2(2 + G.adj[i].length)
/** まだ同じ入札で当たっていない会社のうち、共通の競争相手が多い順。点の付け方は scripts/trace_export.py の backtest と同じ */
function nextRivals(G, a) {
  const mine = new Map([...hop(G, a, 'rival')]), s = new Map(), kin = new Set([...group(G, a)].map(([j]) => j))
  for (const [m, e] of mine) {
    const ns = [...hop(G, m, 'rival')]
    for (const [b, e2] of ns) if (b !== a && !mine.has(b) && !kin.has(b)) {
      const w = Math.log1p(G.E.n[e]) * Math.log1p(G.E.n[e2]) / Math.log(2 + ns.length)
      if (!s.has(b)) s.set(b, { score: 0, links: [], n: 0 })
      const x = s.get(b); x.score += w; x.n++; x.links.push({ from: m, e: e2, w })
    }
  }
  return finish(G, s, 30, (b, x) => [`共通の競争相手が${x.n}社（${names(G, x.links)}など）`, ...(G.pref[a] >= 0 && G.pref[a] === G.pref[b] ? [`本社が同じ${G.doc.prefs[G.pref[a]]}`] : []), ...shared(G, a, b, 'won', 'どちらも受注')])
}
/** 特徴（技術・発注者・競争相手・取引・業界区分）の重なり。よくある特徴は軽く、めずらしい特徴は重く */
function features(G, i) {
  const f = new Map()
  for (const e of G.adj[i]) {
    const r = G.E.rel[e], j = other(G, e, i)
    const w = { tech: 1.6, won: 1, rival: 0.7, client: 1.2, partner: 1.2, jv: 1, xhold: 0.5, holder: 0.4, award: 0.5, conews: 0.6 }[r]
    if (w) f.set(j, Math.max(f.get(j) || 0, w * Math.min(4, weight(G, e)) * idf(G, j)))
  }
  for (const c of G.cats.get(i) || []) f.set('g:' + c, 1.1)
  return f
}
const size = (f) => Math.sqrt([...f.values()].reduce((a, v) => a + v * v, 0))
function similar(G, a) {
  const fa = features(G, a), na = size(fa), pool = new Set(), kin = new Set([a, ...[...group(G, a)].map(([j]) => j)]), s = new Map()
  for (const k of fa.keys()) {
    if (typeof k === 'string') { for (const [i, c] of G.cats) if (c.has(k.slice(2))) pool.add(i) }
    else if (G.adj[k].length < 3000) for (const e of G.adj[k]) pool.add(other(G, e, k))
  }
  for (const b of pool) {
    if (!isCo(G, b) || kin.has(b)) continue
    const fb = features(G, b); let dot = 0; const hit = []
    for (const [k, v] of fb) if (fa.has(k)) { dot += v * fa.get(k); hit.push([k, v * fa.get(k)]) }
    if (hit.length < 2) continue
    s.set(b, { score: 10 * dot / (na * size(fb) + 0.25), links: [], hit: hit.sort((x, y) => y[1] - x[1]).map((x) => x[0]) })
  }
  return finish(G, s, 30, (b, x) => {
    const by = (f) => x.hit.filter(f).map((k) => typeof k === 'string' ? G.onto.categories.find((c) => 'g:' + c.id === k).name : G.name[k])
    const t = by((k) => typeof k !== 'string' && G.t[k] === 't'), c = by((k) => typeof k === 'string'), ag = by((k) => typeof k !== 'string' && G.t[k] === 'a'), co = by((k) => typeof k !== 'string' && isCo(G, k))
    return [c.length && `同じ業界（${c[0]}）`, t.length && `同じ技術（${t.slice(0, 4).join('・')}）`, ag.length && `同じ発注者・機関（${ag.slice(0, 3).join('・')}）`, co.length && `共通の相手${co.length}社（${co.slice(0, 3).join('・')}）`].filter(Boolean)
  })
}
/** 組む候補: ほしい技術を持ち（指定が無ければ相手だけが持つ技術）、まだ組んでおらず、間に共通の相手がいる会社 */
function candidates(G, a, { tech } = {}) {
  const own = new Map([...hop(G, a, 'tech')].map(([t, e]) => [t, e]))
  const want = new Set((tech || G.onto.tech.techs.map((t) => t.id)).map((t) => G.at.get('t:' + t)).filter((t) => t != null && (tech || !own.has(t))))
  const out = new Set([a]), TIE = ['partner', 'jv', 'parent', 'merged', 'holder']
  for (const e of G.adj[a]) if (TIE.includes(G.E.rel[e])) out.add(other(G, e, a))
  for (const [j] of group(G, a)) out.add(j)
  const near = new Map()       // 1つの会社を間にはさんでつながる相手
  for (const e of G.adj[a]) if (['partner', 'jv', 'client', 'xhold', 'holder', 'parent', 'conews'].includes(G.E.rel[e])) {
    const m = other(G, e, a)
    if (!isCo(G, m) || MONEY.test(G.name[m])) continue
    for (const e2 of G.adj[m]) if (['partner', 'jv', 'client', 'xhold', 'holder', 'parent', 'conews'].includes(G.E.rel[e2])) {
      const b = other(G, e2, m)
      if (b === a || out.has(b) || !isCo(G, b)) continue
      if (!near.has(b)) near.set(b, { s: 0, mids: [] })
      near.get(b).s += KINDS[G.E.rel[e]].w * KINDS[G.E.rel[e2]].w * idf(G, m) / 2; near.get(b).mids.push({ from: m, e: e2, w: KINDS[G.E.rel[e2]].w })
    }
  }
  const direct = new Map(); for (const e of G.adj[a]) if (['client', 'xhold', 'conews'].includes(G.E.rel[e])) direct.set(other(G, e, a), e)
  const s = new Map()
  for (const t of want) for (const [b, e] of hop(G, t, 'tech', -1)) {
    if (out.has(b) || MONEY.test(G.name[b])) continue
    if (!s.has(b)) s.set(b, { score: 0, links: [], ts: [] })
    const x = s.get(b); x.score += techWeight(G, e); x.ts.push([t, e]); x.links.push({ from: b, e, w: techWeight(G, e) })
  }
  for (const [b, x] of s) {
    const nb = near.get(b), d = direct.get(b)
    const sameTrade = [...(G.cats.get(b) || [])].some((c) => G.cats.get(a)?.has(c))
    x.score = Math.min(x.score, 9) * (1 + Math.min(1.5, (nb?.s || 0) * 0.5) + (d != null ? 0.5 : 0)) * (sameTrade || [...hop(G, a, 'rival')].some(([j]) => j === b) ? 0.35 : 1)   // 同業で競っている会社より、足りない技術を持つ別の業種を先に
    x.near = nb?.mids.sort((p, q) => q.w - p.w); x.direct = d
  }
  return finish(G, s, 30, (b, x) => [
    `${x.ts.sort((p, q) => techWeight(G, q[1]) - techWeight(G, p[1])).slice(0, 3).map(([t, e]) => `${G.name[t]}（${techCount(G, e)}）`).join('・')}を持つ`,
    x.direct != null && `すでに${KINDS[G.E.rel[x.direct]].name}の線がある`,
    x.near?.length && `どちらともつながる相手: ${[...new Set(x.near.map((m) => G.name[m.from]))].slice(0, 3).join('・')}`,
  ].filter(Boolean))
}
/** 直接の線を全部足し合わせて、つながりの強い順 */
function nearest(G, a) {
  const s = new Map()
  const put = (j, e, w, mid) => { if (!isCo(G, j) || j === a) return; if (!s.has(j)) s.set(j, { score: 0, links: [], kinds: new Set() }); const x = s.get(j); x.score += w; x.links.push({ from: a, e, mid, w }); x.kinds.add(G.E.rel[e]) }
  for (const e of G.adj[a]) { const k = KINDS[G.E.rel[e]]; if (k.w) put(other(G, e, a), e, k.w * Math.min(4, weight(G, e))) }
  for (const [j, e, p] of shareOfficer(G, a)) put(j, e, 2, p)
  for (const x of s.values()) x.score *= 1 + 0.35 * (x.kinds.size - 1)
  return finish(G, s, 40, (b, x) => x.kinds.size > 1 ? [`${x.kinds.size}種類の線が重なる（${[...x.kinds].map((k) => KINDS[k].name).join('・')}）`] : [])
}
const names = (G, links) => links.slice(0, 3).map((l) => G.name[l.from]).join('・')
const shared = (G, a, b, rel, text) => { const A = new Set([...hop(G, a, rel, 1)].map(([j]) => j)), c = [...hop(G, b, rel, 1)].filter(([j]) => A.has(j)).map(([j]) => G.name[j]); return c.length ? [`${text}（${[...new Set(c)].slice(0, 3).join('・')}）`] : [] }
function finish(G, s, n, why) {
  return new Map([...s].sort((p, q) => q[1].score - p[1].score).slice(0, n).map(([b, x]) => { x.links.sort((p, q) => q.w - p.w); return [b, { score: x.score, links: x.links.slice(0, 8), reasons: why(b, x) }] }))
}

// ---------- 2つの点の道すじ ----------
/** a から b への道すじを、近い順に最大 k 本。同じ中継点を通るものばかりにならないよう、使った中継点は遠くする */
export function routes(G, a, b, k = 5, maxHops = 4) {
  const direct = G.adj[a].filter((e) => other(G, e, a) === b), found = [], used = new Map(), seen = new Set()
  for (let r = 0; r < k * 2 && found.length < k; r++) {
    const p = dijkstra(G, a, b, used, maxHops)
    if (!p) break
    const sig = p.map((x) => x.to).join()
    p.slice(0, -1).forEach((x) => used.set(x.to, (used.get(x.to) || 0) + 2.5))
    if (!seen.has(sig)) { seen.add(sig); found.push({ steps: p, cost: p.reduce((s, x) => s + x.c, 0), guess: p.some((x) => G.E.c[x.e] === 'C') }) }
  }
  return { direct, found: found.sort((x, y) => x.cost - y.cost) }
}
function dijkstra(G, a, b, used, maxHops) {
  const best = new Map([[a, 0]]), from = new Map(), heap = [[0, a, 0]], done = new Set()
  const push = (x) => { heap.push(x); let i = heap.length - 1; while (i) { const p = (i - 1) >> 1; if (heap[p][0] <= heap[i][0]) break; [heap[p], heap[i]] = [heap[i], heap[p]]; i = p } }
  const pop = () => { const t = heap[0], l = heap.pop(); if (heap.length) { heap[0] = l; let i = 0; for (;;) { let m = i; for (const c of [2 * i + 1, 2 * i + 2]) if (c < heap.length && heap[c][0] < heap[m][0]) m = c; if (m === i) break; [heap[m], heap[i]] = [heap[i], heap[m]]; i = m } } return t }
  while (heap.length) {
    const [d, i, h] = pop()
    if (done.has(i)) continue
    done.add(i)
    if (i === b) { const p = []; for (let x = b; x !== a;) { const f = from.get(x); p.unshift({ from: f.i, to: x, e: f.e, c: f.c }); x = f.i } return p }
    if (h >= maxHops) continue
    // だれとでもつながる点（省庁・大きな発注者）を通る道は、つながりとして弱い
    const hub = i === a ? 0 : Math.log10(Math.max(1, G.adj[i].length / 8)) * (G.t[i] === 'a' ? 1.2 : 0.6) + (used.get(i) || 0) + (isCo(G, i) && MONEY.test(G.name[i]) ? 1.2 : 0)
    for (const e of G.adj[i]) {
      const j = other(G, e, i), rel = G.E.rel[e]
      if (done.has(j) || (i === a && j === b)) continue      // 直接の線は別に見せる
      const c = KINDS[rel].cost + (G.E.c[e] === 'C' ? 0.4 : 0) - Math.min(0.5, Math.log10(Math.max(1, rel === 'holder' || rel === 'parent' || rel === 'xhold' ? 1 : G.E.n[e] || 1)) * 0.25) + hub
      if (d + c < (best.get(j) ?? Infinity)) { best.set(j, d + c); from.set(j, { i, e, c }); push([d + c, j, h + 1]) }
    }
  }
  return null
}

// ---------- 線の説明 ----------
const SRC = ['特許', 'ニュース', '各社の発表', '補助金', '落札した工事']
const techCount = (G, e) => G.E.x[e][0].map((n, i) => n ? `${SRC[i]}${n}` : '').filter(Boolean).join('・')
const money = (m) => m >= 1e6 ? `${(m / 1e6).toFixed(1)}兆円` : m >= 100 ? `${Math.round(m / 100).toLocaleString()}億円` : m ? `${m.toLocaleString()}百万円` : ''
const ym = (d) => d ? `${+d.slice(0, 4)}年${+d.slice(5, 7)}月` : ''
const url = (G, h, t) => h == null ? '' : (G.doc.urls[h] || '') + (t || '')
/** 線の説明。from から見た言い方。{ label, text, guess, src, items: [{ title, date, by, url }] } */
export function explain(G, e, from) {
  const { E } = G, rel = E.rel[e], k = KINDS[rel], out = E.a[e] === from, x = E.x[e], n = E.n[e], d = E.d[e]
  const r = { rel, label: out ? k.fwd : k.back, text: '', guess: E.c[e] === 'C', src: k.src, items: [] }
  if (rel === 'tech') { r.label = '技術'; r.text = techCount(G, e) + (d ? `・新しいもの${ym(d)}` : ''); r.items = x[1].map(([t, date, by, h, u]) => ({ title: t, date, by, url: url(G, h, u) })) }
  else if (rel === 'partner' || rel === 'conews') { r.text = `${n}件・${ym(d)}`; r.items = x.map(([t, date, by, h, u]) => ({ title: t, date, by, url: url(G, h, u) })) }
  else if (rel === 'sanction' || ['member', 'builds', 'designs', 'orders'].includes(rel)) r.items = [{ title: x[0].replace(/・{2,}/g, '・').replace(/・+$/, ''), date: d, by: k.src, url: url(G, x[1], x[2]) }], r.text = ym(d)
  else if (rel === 'holder' || rel === 'parent') r.text = `${n ? n + '%' : ''}${rel === 'holder' && x ? `・${x.replace(/・[\d.]+%/, '')}` : ''}`.replace(/^・/, '')
  else if (rel === 'xhold') r.text = `${n ? money(n) : ''}${/相手も/.test(x) ? '・持ち合い' : ''}`.replace(/^・/, '')
  else if (rel === 'rival') r.text = `同じ工事に${n}回入札（落札 ${out ? x[0] : x[1]}回 対 ${out ? x[1] : x[0]}回）`
  else if (['won', 'subsidy', 'procure'].includes(rel)) r.text = [`${n}件`, money(x), ym(d) && `最近${ym(d)}`].filter(Boolean).join('・')
  else if (rel === 'award') r.text = [`${n}件`, ...new Set(String(x).split('・').map((v) => v.replace(/－.*$/, '').trim()).filter(Boolean))].slice(0, 4).join('・')
  else if (rel === 'merged') r.text = ym(d)
  else if (rel === 'officer') r.text = String(x).replace(/・\d{4}-\d\d$/, '')
  else r.text = [n > 1 && `${n}件`, ym(d), x].filter(Boolean).join('・')
  return r
}
/** 条件に出た機関の、その種類のデータがこのDBに1件も無いとき（「0社」と「データが無い」を分ける） */
export const noData = (G, p) => (p.steps || []).filter((s) => s.type === 'fact' && s.agency != null && !G.E.rel.some((r, e) => r === FACTS[s.fact].rel && sameAgency(G, G.E.b[e], s.agency)))
  .map((s) => `${G.name[s.agency]}の「${KINDS[FACTS[s.fact].rel].name}」`)
export const isGuess = (s) => !!RELS[s.rel]?.guess
