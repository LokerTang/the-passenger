/**
 * PWA 自检：manifest、图标、meta、Service Worker，以及最关键的「断网还能不能开」。
 *
 * 断网这一项没法靠看页面有没有报错判断 —— 必须真的把网络切成 offline 再 reload：
 * 如果 SW 没接管，页面会直接变成浏览器自带的离线错误页，一眼就能看出来。
 *
 * 用法：
 *   node tools/pwa_check.mjs --url "http://127.0.0.1:4180/?mobile=1"
 *   node tools/pwa_check.mjs --url "https://xxx.link/" --expect-origin https://xxx.link
 */
import { spawn } from 'node:child_process'
import { resolve } from 'node:path'

const args = process.argv.slice(2)
const arg = (name, def = '') => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : def
}

const URL_ = arg('url')
const PORT = Number(arg('port', '9335'))
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'

if (!URL_) {
  console.error('缺 --url')
  process.exit(2)
}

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
      '--no-first-run',
      '--window-size=430,900',
      `--remote-debugging-port=${PORT}`,
      '--user-data-dir=' + resolve('.tmp_shot/pwa-profile-' + Date.now()),
      'about:blank',
    ],
    { stdio: 'ignore' },
  )
}

async function newTarget() {
  for (let i = 0; i < 80; i += 1) {
    try {
      const r = await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: 'PUT' })
      if (r.ok) return await r.json()
    } catch {
      /* 浏览器还没起来 */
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

const CHECK = `(async () => {
  const meta = (n) => document.querySelector('meta[name="' + n + '"]')?.content || '';
  const link = (rel) => document.querySelector('link[rel="' + rel + '"]')?.getAttribute('href') || '';
  const out = {
    viewport: meta('viewport'),
    appleCapable: meta('apple-mobile-web-app-capable'),
    appleIcon: link('apple-touch-icon'),
    manifestHref: link('manifest'),
    reg: null,
    caches: [],
    icons: {},
    manifest: null,
  };
  try {
    const reg = await navigator.serviceWorker.getRegistration();
    out.reg = reg ? (reg.active ? reg.active.state : 'installing') : 'none';
    out.caches = await caches.keys();
  } catch (e) { out.reg = 'err:' + e.message }
  try {
    const m = await fetch(out.manifestHref || '/manifest.json').then(r => r.json());
    out.manifest = { name: m.name, display: m.display, icons: (m.icons || []).length, start: m.start_url };
    for (const i of m.icons || []) {
      const r = await fetch(i.src);
      out.icons[i.src] = r.status;
    }
  } catch (e) { out.manifest = 'err:' + e.message }
  return out;
})()`

const pageText = `document.body.innerText.replace(/\\s+/g, ' ').slice(0, 60)`

async function main() {
  await ensureBrowser()
  const t = await newTarget()
  const ws = await connect(t.webSocketDebuggerUrl)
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
  await send(ws, 'Network.enable')
  await send(ws, 'Emulation.setDeviceMetricsOverride', {
    width: 390,
    height: 844,
    deviceScaleFactor: 2,
    mobile: true,
  })
  await send(ws, 'Page.navigate', { url: URL_ })
  await sleep(3600)

  const ev = async (expr, awaitPromise = true) => {
    const r = await send(ws, 'Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise })
    return r.result.value
  }

  const check = await ev(CHECK)
  const ok = []
  const bad = []
  const push = (cond, msg) => (cond ? ok.push(msg) : bad.push(msg))

  push(/viewport-fit=cover/.test(check.viewport || ''), 'viewport 含 viewport-fit=cover')
  push(check.appleCapable === 'yes', 'iOS 全屏 meta')
  push(!!check.appleIcon, 'apple-touch-icon')
  push(!!check.manifestHref, 'manifest 已挂载')
  push(check.reg === 'activated', `Service Worker 状态：${check.reg}`)
  push(check.caches.length > 0, `缓存桶：${check.caches.join(',') || '无'}`)
  if (typeof check.manifest === 'object' && check.manifest) {
    push(check.manifest.display === 'standalone', 'display=standalone')
    push(check.manifest.icons >= 3, `图标声明 ${check.manifest.icons} 个`)
    const iconBad = Object.entries(check.icons).filter(([, s]) => s !== 200)
    push(iconBad.length === 0, iconBad.length ? `图标取不到：${JSON.stringify(iconBad)}` : '图标全部可访问')
  } else {
    bad.push('manifest 读取失败：' + check.manifest)
  }

  // ---- 断网重开 ----
  const before = await ev(pageText, false)
  await send(ws, 'Network.emulateNetworkConditions', {
    offline: true,
    latency: 0,
    downloadThroughput: 0,
    uploadThroughput: 0,
  })
  await send(ws, 'Page.reload', { ignoreCache: false })
  await sleep(3200)
  const after = await ev(`document.body.innerText.replace(/\\s+/g, ' ').slice(0, 60)`, false)
  const stillAlive = !!after && after.length > 10 && !/ERR_INTERNET_DISCONNECTED|离线/.test(after)
  push(stillAlive, stillAlive ? '断网重开成功' : `断网重开失败（页面只剩：${after}）`)

  console.log('')
  for (const m of ok) console.log('  ✓ ' + m)
  for (const m of bad) console.log('  ✗ ' + m)
  console.log('')
  console.log('首屏文字（在线）：' + before)
  console.log('首屏文字（离线）：' + after)
  console.log(bad.length ? `\n${bad.length} 项不通过` : '\n全部通过')
  ws.close()
  chrome?.kill()
  process.exit(bad.length ? 1 : 0)
}

main().catch((e) => {
  console.error('自检失败:', e.message)
  chrome?.kill()
  process.exit(2)
})
