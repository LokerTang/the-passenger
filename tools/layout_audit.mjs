/**
 * 多机型尺寸体检（Edge/Chrome headless + CDP）。
 *
 * 为什么要有这个：手机上的排版 bug 几乎都是「宽度不够」引起的 —— 列被挤歪、
 * 文字被裁掉半截、一窄就折成两行。这类问题在 390 宽的设计稿上永远看不出来，
 * 只有把视口拉到 320/360/412 才暴露。所以这里不截图比大小，而是逐项断言：
 *
 *   1. 有没有横向溢出（元素右边缘超过视口）
 *   2. 固定宽度的字槽有没有被裁（scrollWidth > clientWidth）
 *   3. 该单行的字槽有没有折行（高度超过一行 1.8 倍）
 *   4. 各列的右边缘是不是一条线（同名元素右边缘取值个数应为 1）
 *   5. 城市名有没有被右边的数字列挤到不可读
 *
 * 用法：
 *   node tools/layout_audit.mjs --url "http://localhost:4173/?mobile=1"
 *   node tools/layout_audit.mjs --url ... --shots "320x568,412x915"
 */
import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const args = process.argv.slice(2)
const arg = (name, def = '') => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : def
}

const URL_ = arg('url', 'http://localhost:4173/?mobile=1')
const SIZES = arg('sizes', '320x568,360x640,360x780,393x852,412x915,480x854,768x1024,844x390')
  .split(',')
  .map((s) => s.trim())
  .filter(Boolean)
const SHOT_SIZES = new Set(arg('shots', '').split(',').map((s) => s.trim()).filter(Boolean))
const PORT = Number(arg('port', '9334'))
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
let chrome = null

async function portAlive() {
  try {
    return (await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok
  } catch {
    return false
  }
}

async function ensureBrowser() {
  if (await portAlive()) return
  chrome = spawn(
    EDGE,
    [
      '--headless=new',
      '--disable-gpu',
      '--hide-scrollbars',
      '--no-first-run',
      '--window-size=430,900',
      `--remote-debugging-port=${PORT}`,
      '--user-data-dir=' + resolve('.tmp_shot/audit-profile-' + Date.now()),
      'about:blank',
    ],
    { stdio: 'ignore' },
  )
}

async function getJSON(path, method = 'GET') {
  for (let i = 0; i < 80; i += 1) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}${path}`, { method })
      if (r.ok) return await r.json()
    } catch {
      /* 还没起来 */
    }
    await sleep(250)
  }
  throw new Error('调试端口连不上')
}

function connect(url) {
  return new Promise((res, rej) => {
    const ws = new WebSocket(url)
    ws.onopen = () => res(ws)
    ws.onerror = rej
  })
}

let seq = 0
const pending = new Map()
function send(ws, method, params = {}) {
  const id = ++seq
  ws.send(JSON.stringify({ id, method, params }))
  return new Promise((res, rej) => {
    pending.set(id, { res, rej })
    setTimeout(() => {
      if (pending.has(id)) {
        pending.delete(id)
        rej(new Error(`CDP 超时：${method}`))
      }
    }, 30000)
  })
}

/** 页面里的体检脚本：只读 DOM，不改状态 */
const PROBE = `(async () => {
  const widths = (sel) => [...new Set([...document.querySelectorAll(sel)].map(e => Math.round(e.getBoundingClientRect().right)))];
  const clip = [];
  const wrap = [];
  const sel = '.mwx-word,.mwx-temp,.mwx-feel,.num-price,.num-dur,.pm-fast,.st-name,.st-meta,.st-price,.st-trips,.city-name,.prov-name,.mr-val';
  for (const e of document.querySelectorAll(sel)) {
    if (!e.clientWidth) continue;
    const t = (e.textContent || '').trim().slice(0, 10);
    if (e.scrollWidth > e.clientWidth + 1) clip.push(t + ' (' + e.scrollWidth + '>' + e.clientWidth + ')');
    const lh = parseFloat(getComputedStyle(e).lineHeight) || 16;
    if (e.getBoundingClientRect().height > lh * 1.85) wrap.push(t);
  }
  const over = [];
  for (const e of document.querySelectorAll('body *')) {
    const r = e.getBoundingClientRect();
    if (r.width > 0 && r.right > window.innerWidth + 0.5) {
      over.push((e.className && String(e.className).slice(0, 24)) || e.tagName.toLowerCase());
    }
    if (over.length > 6) break;
  }
  const nameW = [...document.querySelectorAll('.city-name')].map(e => Math.round(e.getBoundingClientRect().width));
  return {
    vw: window.innerWidth,
    docW: document.documentElement.scrollWidth,
    over,
    clip,
    wrap,
    priceR: widths('.num-price').length,
    durR: widths('.num-dur').length,
    tempR: widths('.mwx-temp').length,
    feelR: widths('.mwx-feel').length,
    tripsR: widths('.st-trips').length,
    nameMin: nameW.length ? Math.min(...nameW) : null,
    rowH: Math.round((document.querySelector('.meta') || {}).getBoundingClientRect?.().height || 0),
  };
})()`

async function main() {
  await ensureBrowser()
  const target = await getJSON('/json/new?about:blank', 'PUT')
  const ws = await connect(target.webSocketDebuggerUrl)
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data)
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id)
      pending.delete(msg.id)
      msg.error ? rej(new Error(JSON.stringify(msg.error))) : res(msg.result)
    }
  }

  await send(ws, 'Page.enable')
  await send(ws, 'Runtime.enable')

  const setSize = async (w, h) => {
    await send(ws, 'Emulation.setDeviceMetricsOverride', {
      width: w,
      height: h,
      deviceScaleFactor: 2,
      mobile: true,
    })
    await sleep(450)
  }

  const probe = async () => {
    const r = await send(ws, 'Runtime.evaluate', { expression: PROBE, returnByValue: true, awaitPromise: true })
    return r.result.value
  }

  const shot = async (name) => {
    const png = await send(ws, 'Page.captureScreenshot', { format: 'png' })
    const out = resolve(`.tmp_shot/${name}.png`)
    mkdirSync(dirname(out), { recursive: true })
    writeFileSync(out, Buffer.from(png.data, 'base64'))
    return out
  }

  const [w0, h0] = SIZES[0].split('x').map(Number)
  await setSize(w0, h0)
  await send(ws, 'Page.navigate', { url: URL_ })
  await sleep(2600)

  const problems = []

  // ---- 查询页 ----
  for (const size of SIZES) {
    const [w, h] = size.split('x').map(Number)
    await setSize(w, h)
    const r = await probe()
    const issues = []
    if (r.docW > r.vw + 0.5) issues.push(`横向溢出 ${r.docW - r.vw}px`)
    if (r.over.length) issues.push('越界元素 ' + r.over.join(','))
    if (r.clip.length) issues.push('文字被裁 ' + r.clip.join(' / '))
    if (r.wrap.length) issues.push('被折行 ' + r.wrap.join(' / '))
    if (r.rowH && r.rowH < 44) issues.push(`信息卡太矮 ${r.rowH}px`)
    problems.push({ page: '首页', size, issues })
    if (SHOT_SIZES.has(size)) await shot(`audit-home-${size}`)
  }

  // 进结果页
  await setSize(w0, h0)
  await send(ws, 'Runtime.evaluate', {
    expression: `[...document.querySelectorAll('button')].find(b => b.textContent.includes('看看能去哪儿'))?.click()`,
  })
  await sleep(5200)

  // ---- 结果页：先展开一个市，让站点行的列也参与体检 ----
  await send(ws, 'Runtime.evaluate', {
    expression: `[...document.querySelectorAll('.city-top')].find(x => x.textContent.includes('东莞市'))?.click()`,
  })
  await sleep(900)

  for (const size of SIZES) {
    const [w, h] = size.split('x').map(Number)
    await setSize(w, h)
    const r = await probe()
    const issues = []
    if (r.docW > r.vw + 0.5) issues.push(`横向溢出 ${r.docW - r.vw}px`)
    if (r.over.length) issues.push('越界元素 ' + r.over.join(','))
    if (r.clip.length) issues.push('文字被裁 ' + r.clip.join(' / '))
    if (r.wrap.length) issues.push('被折行 ' + r.wrap.join(' / '))
    // 同名列的右边缘应当只有一个取值；多出来说明这一列没对齐
    const cols = [['票价', r.priceR], ['时长', r.durR], ['温度', r.tempR], ['体感', r.feelR], ['趟数', r.tripsR]]
    for (const [name, n] of cols) {
      if (n > 1) issues.push(`${name}列未对齐（${n} 个右边缘）`)
    }
    if (r.nameMin !== null && r.nameMin < 36) issues.push(`城市名被挤到 ${r.nameMin}px`)
    problems.push({ page: '结果页', size, issues })
    if (SHOT_SIZES.has(size)) await shot(`audit-results-${size}`)
  }

  console.log('')
  for (const p of problems) {
    const tag = p.issues.length ? '✗' : '✓'
    console.log(`${tag} ${p.page} ${p.size.padEnd(9)} ${p.issues.length ? p.issues.join(' | ') : '通过'}`)
  }
  const bad = problems.filter((p) => p.issues.length)
  console.log('')
  console.log(bad.length ? `共 ${bad.length} 项有问题的组合` : '全部尺寸通过')
  ws.close()
  chrome?.kill()
  process.exit(bad.length ? 1 : 0)
}

main().catch((e) => {
  console.error('体检失败:', e.message)
  chrome?.kill()
  process.exit(2)
})
