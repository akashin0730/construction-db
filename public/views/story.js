import { $, $$, esc, link, load, yen, pct, ymd, term, detail } from './lib.js'

const LABEL = { operating_income: '営業利益', ordinary_income: '経常利益', net_income: '純利益' }
const PLAIN = { operating_income: '本業のもうけ', ordinary_income: '経常利益', net_income: '最終のもうけ' }

/** 前の年からの変化を一文にする */
export function change(a, b) {
  if (b == null) return null
  if (a < 0) return b < 0 ? 'は<br>赤字が続く' : 'が<br>赤字に転落'
  if (b <= 0) return 'が<br>黒字に戻った'
  const r = a / b
  if (r >= 1.5) return `が<br>1年で${r.toFixed(1)}倍に`
  if (r >= 1.03) return `が<br>1年で${Math.round((r - 1) * 100)}%増えた`
  if (r <= .97) return `が<br>1年で${Math.round((1 - r) * 100)}%減った`
  return 'は<br>ほぼ横ばい'
}
const flat = s => String(s || '').normalize('NFKC').replace(/\s+/g, ' ').trim()
function career(text) {
  const t = flat(text), re = /(\d{4})年(\d{1,2})月\s*(.*?)(?=\s*\d{4}年\d{1,2}月|$)/g, out = []
  for (const m of t.matchAll(re)) { if (!m[3]) return []; if (!/^同上/.test(m[3])) out.push([m[1], m[3].replace(/\s*同\s*年.*$/, '').replace(/\(現(在|任)?\)/g, '')]) }
  return out
}

export default async function (el, s, { core, groupOf, alive }) {
  const [shard, race] = await Promise.all([load(`views/co/${s.co.slice(-2)}.json`), load('views/race.json')]); if (!alive()) return
  const x = shard[s.co], name = core.co[s.co]
  const chapters = [], asof = core.asof, g = groupOf(s.co)
  const m = ['operating_income', 'ordinary_income', 'net_income'].find(k => x.fin.filter(f => f[k] != null).length > 1)
  const F = m ? x.fin.filter(f => f[m] != null) : []

  if (F.length) {
    const a = F.at(-1), b = F.at(-2), v = a[m], best = F.length > 4 && v > 0 && F.every(f => f[m] <= v)
    chapters.push(['c-orange', `<p class="who">${esc(x.full || name)}　${esc(x.at)}</p><h1>${v < 0 || b[m] <= 0 ? PLAIN[m].replace('のもうけ', '') : PLAIN[m]}${change(v, b[m])}</h1>
      <p class="fig"><b>${yen(v)}</b><span>${LABEL[m]}　${term(a.p)}${best ? `。この${F.length}期でいちばん多い` : ''}</span></p>
      ${a.revenue ? `<p>売上高は${yen(a.revenue)}。${v > 0 ? `そのうち${pct(v / a.revenue)}が${LABEL[m]}として残りました（${LABEL[m]} ÷ 売上高）。` : ''}</p>` : ''}`,
      `<div class="bars" id="bars">${F.map((f, i) => { const top = Math.max(...F.map(z => Math.abs(z[m]))); return `<button type="button" data-i="${i}" class="${f[m] < 0 ? 'neg' : ''}" style="--h:${Math.max(3, Math.abs(f[m]) / top * 100)}%" aria-label="${term(f.p)} ${yen(f[m])}"><i></i><span>${f.p.slice(2, 4)}/${+f.p.slice(5, 7)}</span></button>` }).join('')}<output></output></div>`])
  } else {
    chapters.push(['c-orange short', `<p class="who">${esc(x.at)}</p><h1>${esc(x.full || name)}</h1><p>この会社は、決算の推移がDBに入っていません。ほかの公開情報から分かることを並べます。</p>`, ''])
  }

  const useP = x.seg.filter(z => z.p != null).length > 1, key = useP ? 'p' : 'r'
  const old = `${+asof.slice(0, 4) - 2}${asof.slice(4, 7)}`   // 2年より前の有報は「今」として見せない
  const S = x.segp < old ? [] : x.seg.filter(z => z[key] > 0).sort((a, b) => b[key] - a[key]), minus = useP ? x.seg.filter(z => z.p < 0) : []
  if (S.length > 1) {
    const sum = S.reduce((t, z) => t + z[key], 0), w = useP ? `もうけ` : '売上'
    chapters.push(['c-ink', `<h2>${w}の${Math.round(S[0][key] / sum * 100)}%は<br>「${esc(S[0].n)}」</h2><p>${term(x.segp)}の${useP ? '事業ごとの利益（' + esc(S[0].b || '利益') + '）' : '事業ごとの売上高'}を、面積の比で並べました。${minus.length ? `赤字の事業は${minus.map(z => `${esc(z.n)}（${yen(z.p)}）`).join('、')}。` : ''}</p>`,
      `<div class="blocks">${S.slice(0, 7).map((z, i) => { const p = x.segPrev[z.n], d = useP && p > 0 ? z.p / p - 1 : null; return `<div style="flex-grow:${z[key] / sum * 100}" class="b${i}"><b>${esc(z.n)}</b><span>${yen(z[key])}${d != null ? `　前年比 ${d >= 0 ? '+' : '−'}${Math.abs(d * 100).toFixed(0)}%` : ''}</span></div>` }).join('')}</div>`])
  }

  const fm = ['operating_income', 'net_income'].find(k => x.fc.some(f => f.metric === k)), C = x.fc.filter(f => f.metric === fm && f.value != null)
  const last = fm && x.fin.filter(f => f[fm] != null).at(-1)
  if (C.length && last && C[0].fy > last.p) {
    const a = C[0], z = C.at(-1), up = z.value > a.value ? '上方修正' : z.value < a.value ? '下方修正' : null, act = last[fm]
    const rows = [[term(last.p) + ' 実績', act, 'act'], ...C.filter((f, i) => !i || f.value !== C[i - 1].value).map((f, i) => [`${ymd(f.d)} ${i ? '修正' : '最初の予想'}`, f.value, f === z || f.value === z.value ? 'cur' : ''])]
    const top = Math.max(...rows.map(r => Math.abs(r[1])))
    chapters.push([up === '下方修正' ? 'c-rose' : 'c-sky', `<h2>今期の予想は${up ? `<br>${up}` : '<br>据え置き'}</h2><p class="fig"><b>${yen(z.value)}</b><span>${LABEL[fm]}の会社予想　${term(z.fy)}</span></p><p>${act > 0 && z.value > 0 ? `前の期の実績${yen(act)}${Math.abs(z.value / act - 1) < .005 ? 'とほぼ同じ' : 'より'}${Math.abs(z.value / act - 1) < .005 ? '' : z.value >= act ? `${Math.round((z.value / act - 1) * 100)}%多い` : `${Math.round((1 - z.value / act) * 100)}%少ない`}水準です。` : ''}<a href="${link(z.u)}" target="_blank" rel="noopener">決算短信を開く</a></p>`,
      `<div class="steps">${rows.map(r => `<div class="${r[2]}"><span>${r[0]}</span><i style="width:${Math.abs(r[1]) / top * 100}%"></i><b>${yen(r[1])}</b></div>`).join('')}</div>`])
  }

  const off = x.off.filter(o => o.p >= old), boss = off.find(o => /社長/.test(o.t)) || off[0]
  if (boss) {
    const c = career(boss.c), join = c.find(k => /当社.{0,6}入社|^入社/.test(k[1])), next = x.jin.filter(j => j.d > asof).slice(0, 4)
    const pick = c.length > 6 ? [0, 1, 2, 3, 4, 5].map(i => c[Math.round(i * (c.length - 1) / 5)]) : c
    const role = ['社長', '会長'].find(t => boss.t.includes(t)) || '代表'
    chapters.push(['c-white', `<h2>${role}は<br>${esc(flat(boss.n))}氏</h2><p>${join ? `${join[0]}年に入社。` : ''}${boss.b ? `${+boss.b.slice(0, 4)}年生まれ。` : ''}役職は${esc(flat(boss.t))}（${term(boss.p)}の有価証券報告書）。</p>${next.length ? `<h3>これからの人事</h3><ul class="plain">${next.map(j => `<li>${ymd(j.d)}　${esc(j.n)}氏　${esc(j.a || '')}</li>`).join('')}</ul>` : ''}`,
      pick.length > 1 ? `<ol class="path">${pick.map(k => `<li><b>${k[0]}</b><span>${esc(k[1].slice(0, 60))}</span></li>`).join('')}</ol>` : ''])
  }

  const K = x.kei || []
  if (K.length) chapters.push(['c-sky', `<h2>経審の点数は<br>${esc(K[0].t)}で${K[0].s.toLocaleString()}点</h2><p>経審（経営事項審査）は、公共工事を受ける会社の規模・経営・技術などを点数にしたものです。国の業者名簿に載っている点数を、高い工事から並べました（${esc(K[0].l)}ほか、${ymd(K[0].d)}時点）。</p><p><button type="button" class="detail-link" data-q="${esc(name)}の経審">名簿ごとの点数と等級を見る</button></p>`,
    `<div class="steps">${K.map((k, i) => `<div class="${i ? '' : 'cur'}"><span>${esc(k.t)}${k.g ? `　${esc(k.g)}等級` : ''}</span><i style="width:${k.s / K[0].s * 100}%"></i><b>${k.s.toLocaleString()}点</b></div>`).join('')}</div>`])

  const lim = `${+asof.slice(0, 4) - 3}${asof.slice(4)}`, san = x.san.filter(k => k.d >= lim)
  if (san.length) chapters.push(['c-ink', `<h2>直近3年の処分・<br>指名停止は${san.length}件</h2><p>国土交通省ネガティブ情報等検索サイトの公表内容です。同じ件で複数の役所が出したものも、1件ずつ数えています。</p>`,
    `<ul class="list">${san.slice(0, 5).map(k => `<li><time>${ymd(k.d)}</time><a href="${link(k.u)}" target="_blank" rel="noopener">${esc(k.action)}</a><span>${esc(k.agency)}　${esc(flat(k.cause).slice(0, 90))}${flat(k.cause).length > 90 ? '…' : ''}</span></li>`).join('')}</ul>`])

  const N = [...x.news, ...x.press].sort((a, b) => b.d.localeCompare(a.d)).filter((n, i, L) => !/^人事[／/異]/.test(n.t) && L.findIndex(k => k.t === n.t) === i)
  if (N.length) chapters.push(['c-paper', `<h2>いちばん新しい動き</h2><p class="hot"><a href="${link(N[0].u)}" target="_blank" rel="noopener">${esc(N[0].t)}</a><span>${ymd(N[0].d)}　${esc(N[0].p)}</span></p>`,
    `<ul class="list">${N.slice(1, 7).map(n => `<li><time>${ymd(n.d)}</time><a href="${link(n.u)}" target="_blank" rel="noopener">${esc(n.t)}</a><span>${esc(n.p)}</span></li>`).join('')}</ul>`])

  // 会社の深掘りレポート（scripts/company_deep.py。public/reports/company-<法人番号>.md）があれば、最後に入口を置く
  const reps = await fetch('reports/index.json', { cache: 'no-cache' }).then(r => r.ok ? r.json() : null).catch(() => null); if (!alive()) return
  const rep = reps?.reports?.find(r => r.id === `company-${s.co}`)
  const rev = c => { const r = race[c] || {}; return r[Math.max(...Object.keys(r).filter(y => r[y].revenue))]?.revenue }
  const mine = rev(s.co), rival = g && mine && g.m.filter(c => c !== s.co && rev(c)).sort((a, b) => Math.abs(Math.log(rev(a) / mine)) - Math.abs(Math.log(rev(b) / mine)))[0]
  chapters.push(['c-orange end', `<h2>次は、どこから見る？</h2>`, `<div class="next">${rival ? `<button type="button" data-q="${esc(name)}と${esc(core.co[rival])}">売上がいちばん近い<b>${esc(core.co[rival])}と対戦</b></button>` : ''}${g ? `<button type="button" data-q="${esc(name)} 比較">同じ業界で<b>${esc(g.n)}の順位</b></button>` : ''}<button type="button" data-q="${esc(name)} ニュース">週ごとの紙面で<b>${esc(name)}の動き</b></button>${rep ? `<a class="deep" href="#report=${encodeURIComponent(rep.id)}">${esc(rep.date)}の深掘りで<b>${esc(name)}を全部読む</b></a>` : ''}</div>${detail('決算の表・役員・子会社・許可・関係図を見る')}`])

  el.innerHTML = `<div class="story">${chapters.map(([c, a, b]) => `<section class="${c}"><div class="in"><div class="txt">${a}</div>${b ? `<div class="pic">${b}</div>` : ''}</div></section>`).join('')}</div><div class="dots" aria-hidden="true">${chapters.map(() => '<i></i>').join('')}</div>`
  const bars = $('#bars')
  if (bars) {
    const set = i => { $$('button', bars).forEach((b, k) => b.classList.toggle('on', k === i)); $('output', bars).textContent = `${term(F[i].p)}　${LABEL[m]} ${yen(F[i][m])}` }
    set(F.length - 1); bars.onclick = e => { const b = e.target.closest('button'); if (b) set(+b.dataset.i) }
  }
  const dots = $$('.dots i', el), secs = $$('.story section', el)
  const io = new IntersectionObserver(es => es.forEach(e => { if (e.isIntersecting) dots.forEach((d, i) => d.classList.toggle('on', secs[i] === e.target)) }), { rootMargin: '-50% 0px -50% 0px' })
  secs.forEach(k => io.observe(k))
  return () => io.disconnect()
}
