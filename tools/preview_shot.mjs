/**
 * 手机尺寸截图 + 运行时诊断（Edge/Chrome headless + CDP）。
 *
 * 用途：移动端界面改完要能立刻看到真实渲染，并且能拿到「内容比视口宽」这类
 * 只有真跑起来才会暴露的问题。纯截图看不出溢出原因，所以顺带 evaluate 一段
 * 诊断脚本，把溢出元素、控制台报错一并打出来。
 *
 * 用法：
 *   node tools/preview_shot.mjs --url "http://127.0.0.1:4173/?mobile=1" --out shot.png
 *   node tools/preview_shot.mjs --url ... --out b.png --click "看看能去哪儿"
 */
import { spawn } from 'node:child_process'
import { mkdirSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'

const args = process.argv.slice(2)
function arg(name, def = '') {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : def
}

const URL_ = arg('url', 'http://127.0.0.1:4173/?mobile=1')
const OUT = resolve(arg('out', '.tmp_shot/shot.png'))
const W = Number(arg('width', '390'))
const H = Number(arg('height', '844'))
const CLICK = arg('click', '')
const EVAL = arg('eval', '')
const WAIT = Number(arg('wait', '2500'))
const AFTER = Number(arg('after', '1500'))
const PORT = Number(arg('port', '9333'))

const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'

let chrome = null

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

async function portAlive() {
  try {
    const r = await fetch(`http://127.0.0.1:${PORT}/json/version`)
    return r.ok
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
      `--window-size=${W},${H}`,
      `--remote-debugging-port=${PORT}`,
      // 每次用全新 profile：复用会命中 index.html / 旧 JS 的缓存，
      // 改完代码截图却还是旧界面，白排查半天
      '--user-data-dir=' + resolve('.tmp_shot/profile-' + Date.now()),
      'about:blank',
    ],
    { stdio: 'ignore' },
  )
}

async function getJSON(path, method = 'GET') {
  for (let i = 0; i < 60; i += 1) {
    try {
      // Chrome 111+ 要求 PUT /json/new，GET 会 405
      const r = await fetch(`http://127.0.0.1:${PORT}${path}`, { method })
      if (r.ok) return await r.json()
    } catch {
      /* 浏览器还没起来 */
    }
    await sleep(250)
  }
  throw new Error('调试端口连不上')
}

function connect(wsUrl) {
  return new Promise((res, rej) => {
    const ws = new WebSocket(wsUrl)
    ws.onopen = () => res(ws)
    ws.onerror = (e) => rej(e)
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
  await send(ws, 'Emulation.setDeviceMetricsOverride', {
    width: W,
    height: H,
    deviceScaleFactor: 2,
    mobile: true,
  })
  await send(ws, 'Page.navigate', { url: URL_ })
  await sleep(WAIT)

  if (CLICK) {
    const clickJs = `
      (() => {
        const t = [...document.querySelectorAll('button')]
          .find(b => b.textContent.includes(${JSON.stringify(CLICK)}));
        if (!t) return 'not-found';
        t.click();
        return 'clicked';
      })()`
    const r = await send(ws, 'Runtime.evaluate', { expression: clickJs, returnByValue: true })
    console.log('点击:', r.result.value)
    await sleep(AFTER)
  }

  if (EVAL) {
    const r = await send(ws, 'Runtime.evaluate', { expression: EVAL, returnByValue: true, awaitPromise: true })
    if (r.exceptionDetails) console.log('eval 异常:', r.exceptionDetails.exception?.description?.slice(0, 200))
    else console.log('eval:', JSON.stringify(r.result.value).slice(0, 200))
    await sleep(900)
  }

  const diag = await send(ws, 'Runtime.evaluate', {
    returnByValue: true,
    awaitPromise: true,
    expression: `(async () => {
      const d = document.documentElement;
      const out = {
        viewport: [window.innerWidth, window.innerHeight],
        scrollWidth: d.scrollWidth,
        bodyScrollWidth: document.body.scrollWidth,
        overflow: [],
        text: (document.body.innerText || '').slice(0, 400),
      };
      for (const el of document.querySelectorAll('*')) {
        const r = el.getBoundingClientRect();
        if (r.width > 0 && r.right > window.innerWidth + 0.5) {
          out.overflow.push({
            tag: el.tagName.toLowerCase(),
            cls: (el.className && String(el.className).slice(0, 40)) || '',
            right: Math.round(r.right),
            width: Math.round(r.width),
          });
        }
      }
      out.overflow = out.overflow.slice(0, 12);
      try {
        const r = await fetch('https://api.open-meteo.com/v1/forecast?latitude=22.54&longitude=114.06&current=temperature_2m');
        out.meteo = r.status;
      } catch (e) { out.meteo = 'ERR ' + (e && e.message); }
      try {
        const c = JSON.parse(localStorage.getItem('tp_wx_v1') || '{}');
        out.wxCache = Object.keys(c).length;
      } catch { out.wxCache = 'err'; }
      out.cityLine = (document.querySelector('.city')?.textContent || '').slice(0, 120);
      try {
        const idx = await fetch('static-data/index.json').then(r => r.json());
        out.idxSchema = idx.schema;
        out.domProv = [...document.querySelectorAll('.prov-head .pname')].slice(0,6).map(e => e.textContent);
        out.itemProv = document.querySelector('.item')?.getAttribute('data-prov') || '';
        out.idxFirst = JSON.stringify(idx.cities[0]).slice(0, 160);
      } catch (e) { out.idxFirst = 'ERR ' + (e && e.message); }
      return out;
    })()`,
  })

  if (diag.exceptionDetails) {
    console.log('页面内脚本异常:', (diag.exceptionDetails.exception?.description || diag.exceptionDetails.text || '').slice(0, 300))
  }
  const shot = await send(ws, 'Page.captureScreenshot', { format: 'png' })
  mkdirSync(dirname(OUT), { recursive: true })
  writeFileSync(OUT, Buffer.from(shot.data, 'base64'))

  const v = diag.result.value
  console.log('视口', v.viewport, '文档宽', v.scrollWidth, 'body 宽', v.bodyScrollWidth)
  if (v.overflow.length) {
    console.log('超出视口的元素：')
    for (const o of v.overflow) console.log(' ', o)
  } else {
    console.log('无横向溢出')
  }
  console.log('Open-Meteo 可达性:', v.meteo, '| 天气缓存条数:', v.wxCache)
  console.log('首个城市行:', v.cityLine)
  console.log('清单 schema:', v.idxSchema)
  console.log('选择器省行:', v.domProv, '| item data-prov:', v.itemProv)
  console.log('正文片段:', (v.text || '').replace(/\n/g, ' | ').slice(0, 260))
  console.log('截图', OUT)
  ws.close()
  chrome?.kill()
}

main()
  .then(() => process.exit(0))
  .catch((e) => {
    console.error('失败:', e.message)
    chrome?.kill()
    process.exit(1)
  })
