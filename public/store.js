// データの取り寄せ。中身のハッシュ（index.html の <script id="files">。scripts/pack_site.py が公開時に書く）で版を見分け、
// 一度読んだ大きいファイルは端末（Cache Storage）に残して、中身が変わるまで取り直さない。
// 画面の版（V）は1日に何度も変わるので、版だけを URL に付けると毎回すべて読み直しになる。
const V = new URL(import.meta.url).searchParams.get('v') || 'dev'
const DATA = 'data/'
const CACHE = 'cdb-data-1'
const INFO = (() => { try { return JSON.parse(document.getElementById('files').textContent) } catch { return {} } })()
const HASH = INFO.hash || {}
const SHARDED = new Set(INFO.sharded || [])

export const dataUrl = (file) => `${DATA}${file}?v=${HASH[file] || V}`
// 県や会社ごとに分けた小さいファイル（data/views/・data/geo/）。ファイルごとのハッシュは持たず、フォルダ全体の版を付ける
export const viewUrl = (file) => `${DATA}${file}?v=${INFO.dirs?.[file.split('/')[0]] || V}`
export const hasPack = () => !!HASH['pack/companies_core.bin.gz'] && !!HASH['pack/companies_extra.bin.gz'] && typeof DecompressionStream === 'function'

// 保存が使えない環境（プライベートモード・http など）では null。そのときはふつうに取り寄せる
let store = null
const openStore = () => (store ??= (async () => { try { return globalThis.caches && crypto.subtle ? await caches.open(CACHE) : null } catch { return null } })())

async function sameHash(buf, want) {
  const d = new Uint8Array(await crypto.subtle.digest('SHA-256', buf))
  return [...d].map((b) => b.toString(16).padStart(2, '0')).join('').startsWith(want)
}

// data/ の下のファイルを ArrayBuffer で
export async function readData(file) {
  const url = dataUrl(file), want = HASH[file]
  const c = want ? await openStore() : null
  if (c) {
    const hit = await c.match(url).catch(() => null)
    if (hit) try { return await hit.arrayBuffer() } catch { /* 壊れていたら取り直す */ }
  }
  const res = await fetch(url)
  if (!res.ok) throw new Error(`${file}: ${res.status}`)
  const buf = await res.arrayBuffer()
  // 公開の切り替わりの瞬間に新旧が混ざることがあるので、中身がハッシュと合うものだけ残す。古い版はここで消す
  if (c) (async () => {
    if (!await sameHash(buf, want)) return
    await c.put(url, new Response(buf))
    const path = new URL(url, location.href).pathname
    for (const k of await c.keys()) { const u = new URL(k.url); if (u.pathname === path && u.search !== `?v=${want}`) await c.delete(k) }
  })().catch(() => {})
  return buf
}
export const readJson = (file) => readData(file).then((b) => JSON.parse(new TextDecoder().decode(b))).catch(() => null)

// 会社1社ぶんだけ要るとき、分けてあるファイルの名前（分けていない表は null）
export const shardOf = (file, corp) => SHARDED.has(file) ? `${DATA}pack/${file.replace('.parquet', '')}/${corp.slice(-2)}.parquet?v=${HASH[file]}` : null

// ---------- 会社の一覧（pack/companies_*.bin.gz） ----------
const pause = () => new Promise((r) => setTimeout(r))

async function readPack(file) {
  const gz = await readData(file)
  const buf = await new Response(new Blob([gz]).stream().pipeThrough(new DecompressionStream('gzip'))).arrayBuffer()
  const dv = new DataView(buf), hl = dv.getUint32(0, true), utf8 = new TextDecoder()
  const head = JSON.parse(utf8.decode(new Uint8Array(buf, 4, hl)))
  let at = 4 + hl
  const cols = {}
  for (const c of head.cols) { cols[c.name] = { ...c, bytes: new Uint8Array(buf, at, c.len) }; at += c.len }
  return { n: head.n, cols }
}
const lines = (c) => new TextDecoder().decode(c.bytes).split('\n')

function checkDigit(b) {
  let s = 0
  for (let i = 0; i < 12; i++) s += (b.charCodeAt(11 - i) - 48) * (i % 2 ? 2 : 1)
  return 9 - s % 9
}

// 列のまま持ち、1社は列をのぞく軽い入れ物にする（61万社ぶんの行を作ると数秒固まる）
const COL = {}
class Company {
  constructor(i) { this.i = i }
  get corp_no() { return COL.corp_no[this.i] }
  get name() { return COL.name[this.i] }
  get kyoka_trades() { return COL.kyoka_trades[this.i] || null }
  get kyoka_tokutei() { return (COL.kyoka_trades[this.i] || '').includes('特') }
  get sec_code() { return COL.sec_code[this.i] || null }
  get capital_thousand_yen() { const v = COL.capital_thousand_yen[this.i]; return v ? Number(v) : null }
  get official() { return this.pick('official') === '1' }
  get pref_name() { return this.pick('pref_name') }
  get city_name() { return this.pick('city_name') }
  get kind() { return this.pick('kind') }
  get segments() { return this.pick('segments') }
  get street() { return COL.street?.[this.i] || null }
  get furigana() { return COL.furigana?.[this.i] || null }
  get assignment_date() { return COL.assignment_date?.[this.i] || null }
  pick(k) { const c = COL[k]; return c.dict[c.lo[this.i] | c.hi[this.i] << 8] || null }
}

// 検索と一覧に要る列。返り値は行の配列と、法人番号 → 行番号
export async function loadCompanies() {
  const { n, cols } = await readPack('pack/companies_core.bin.gz')
  for (const k of ['name', 'sec_code', 'kyoka_trades', 'capital_thousand_yen']) { COL[k] = lines(cols[k]); await pause() }
  for (const k of ['pref_name', 'city_name', 'kind', 'segments', 'official']) COL[k] = { dict: cols[k].dict, lo: cols[k].bytes.subarray(0, n), hi: cols[k].bytes.subarray(n) }
  const { dict, bytes: b } = cols.corp_no
  const corp = COL.corp_no = new Array(n), rows = new Array(n), byCorp = new Map()
  for (let i = 0; i < n; i++) {
    const body = dict[b[i] | b[n + i] << 8] + String(b[2 * n + i] << 16 | b[3 * n + i] << 8 | b[4 * n + i]).padStart(6, '0')
    corp[i] = checkDigit(body) + body
    byCorp.set(corp[i], i)
    rows[i] = new Company(i)
    if (i % 50000 === 49999) await pause()
  }
  return { rows, byCorp }
}
// あとから読む列（番地・ふりがな・指定日）。読めたら行からそのまま見える
export async function loadCompaniesExtra() {
  const { cols } = await readPack('pack/companies_extra.bin.gz')
  const got = {}
  for (const k of Object.keys(cols)) { got[k] = lines(cols[k]); await pause() }
  Object.assign(COL, got)
}
