/**
 * 交互冒烟：用 CDP 真实模拟「下拉返回」「左滑返回」，验证手势与转场。
 *
 * 为什么不用单测：手势依赖 pointer 事件序列、滚动位置、屏幕尺寸三者配合，
 * 只有真跑在浏览器里才能暴露「列表没在顶部却退出了」这类问题。
 *
 * 用法：node tools/pager_test.mjs --url "http://127.0.0.1:4173/?mobile=1"
 */
import { spawn } from 'node:child_process'
import { resolve } from 'node:path'

const args = process.argv.slice(2)
function arg(n, d = '') {
  const i = args.indexOf(`--${n}`)
  return i >= 0 ? args[i + 1] : d
}
const URL_ = arg('url', 'http://127.0.0.1:4173/?mobile=1')
const PORT = Number(arg('port', '9334'))
const W = 390
const H = 844
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

let chrome = null
let ws = null
let seq = 0
const pending = new Map()

function send(method, params = {}) {
  const id = ++seq
  ws.send(JSON.stringify({ id, method, params }))
  return new Promise((res, rej) => {
    pending.set(id, { res, rej })
    setTimeout(() => {
      if (pending.has(id)) {
        pending.delete(id)
        rej(new Error(`CDP 超时 ${method}`))
      }
    }, 20000)
  })
}

async function evaluate(expression) {
  const r = await send('Runtime.evaluate', { expression, returnByValue: true, awaitPromise: true })
  if (r.exceptionDetails) throw new Error(r.exceptionDetails.text + ' ' + (r.result?.description || ''))
  return r.result.value
}

async function portAlive() {
  try {
    return (await fetch(`http://127.0.0.1:${PORT}/json/version`)).ok
  } catch {
    return false
  }
}

async function main() {
  if (!(await portAlive())) {
    chrome = spawn(
      EDGE,
      [
        '--headless=new',
        '--disable-gpu',
        '--hide-scrollbars',
        `--window-size=${W},${H}`,
        `--remote-debugging-port=${PORT}`,
        '--user-data-dir=' + resolve('.tmp_shot/profile2'),
        'about:blank',
      ],
      { stdio: 'ignore' },
    )
    for (let i = 0; i < 60 && !(await portAlive()); i += 1) await sleep(250)
  }

  let target = null
  for (let i = 0; i < 30; i += 1) {
    const r = await fetch(`http://127.0.0.1:${PORT}/json/new?about:blank`, { method: 'PUT' })
    if (r.ok) {
      target = await r.json()
      break
    }
    await sleep(200)
  }
  if (!target) throw new Error('新建标签页失败')

  ws = new WebSocket(target.webSocketDebuggerUrl)
  await new Promise((res, rej) => {
    ws.onopen = res
    ws.onerror = rej
  })
  ws.onmessage = (ev) => {
    const m = JSON.parse(ev.data)
    if (m.id && pending.has(m.id)) {
      const { res, rej } = pending.get(m.id)
      pending.delete(m.id)
      m.error ? rej(new Error(JSON.stringify(m.error))) : res(m.result)
    }
  }

  await send('Page.enable')
  await send('Runtime.enable')
  await send('Emulation.setDeviceMetricsOverride', {
    width: W,
    height: H,
    deviceScaleFactor: 2,
    mobile: true,
  })
  await send('Page.navigate', { url: URL_ })
  await sleep(2500)

  // 打开结果页
  const opened = await evaluate(`(() => {
    const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('看看能去哪儿'));
    if (!b) return false; b.click(); return true;
  })()`)
  if (!opened) throw new Error('找不到查询按钮')
  await sleep(2500)

  const state = () =>
    evaluate(`(() => {
      const pr = document.querySelector('.page-results');
      const ph = document.querySelector('.page-home');
      const sc = document.querySelector('[data-pager-scroll]');
      const m = (el) => el ? getComputedStyle(el).transform : 'none';
      const ty = (el) => {
        if (!el) return -1;
        const t = getComputedStyle(el).transform;
        if (t === 'none') return 0;
        const mtx = t.match(/matrix\\(([^)]+)\\)/);
        return mtx ? Math.round(parseFloat(mtx[1].split(',')[5])) : -1;
      };
      return {
        y: ty(pr),
        closed: ty(pr) >= 700,
        homeOpacity: ph ? Number(getComputedStyle(ph).opacity).toFixed(2) : '',
        scrollTop: sc ? Math.round(sc.scrollTop) : -1,
        scrollHeight: sc ? Math.round(sc.scrollHeight) : -1,
        clientHeight: sc ? Math.round(sc.clientHeight) : -1,
        provCount: document.querySelectorAll('.prov-head').length,
        openProv: document.querySelectorAll('.prov-head.open').length,
        cityRows: document.querySelectorAll('.city').length,
      };
    })()`)

  async function drag(x0, y0, x1, y1, steps = 12) {
    await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: x0, y: y0, button: 'left', clickCount: 1 })
    for (let i = 1; i <= steps; i += 1) {
      const x = x0 + ((x1 - x0) * i) / steps
      const y = y0 + ((y1 - y0) * i) / steps
      await send('Input.dispatchMouseEvent', { type: 'mouseMoved', x, y, button: 'left' })
      await sleep(16)
    }
    await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: x1, y: y1, button: 'left', clickCount: 1 })
  }

  const t0 = await state()
  console.log('进入结果页：', t0)

  // 1) 下拉返回：从列表中部向下拖过 40% 屏高
  await drag(W / 2, 380, W / 2, 380 + H * 0.42)
  await sleep(700)
  const t1 = await state()
  console.log('下拉后：', t1, t1.closed ? '✔ 已回到查询页' : '✘ 仍在结果页')

  // 2) 重新进入，测「列表不在顶部时下拉不退出」
  await evaluate(`(() => {
    const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('看看能去哪儿'));
    if (b) b.click();
  })()`)
  await sleep(1800)
  await evaluate(`(() => { const s = document.querySelector('[data-pager-scroll]'); if (s) s.scrollTo(0, 400); })()`)
  await sleep(400)
  const t2 = await state()
  await drag(W / 2, 380, W / 2, 380 + H * 0.42)
  await sleep(700)
  const t3 = await state()
  const stayed = !t3.closed
  console.log('列表滚到 400 后下拉：scrollTop', t2.scrollTop, '→', t3.scrollTop,
    '内容高', t2.scrollHeight, '容器高', t2.clientHeight,
    stayed ? '✔ 正确地留在结果页' : '✘ 错误地退出了')

  // 3) 左滑返回
  await evaluate(`(() => { const s = document.querySelector('[data-pager-scroll]'); if (s) s.scrollTop = 0; })()`)
  await sleep(200)
  await drag(W * 0.8, 500, 40, 505)
  await sleep(700)
  const t4 = await state()
  console.log('左滑后：', t4, t4.closed ? '✔ 已回到查询页' : '✘ 仍在结果页')

  // 4) 点地图上的省份 → 列表应滚到该省并高亮
  await evaluate(`(() => {
    const b = [...document.querySelectorAll('button')].find(x => x.textContent.includes('看看能去哪儿'));
    if (b) b.click();
  })()`)
  await sleep(2200)
  const before = await state()
  // 湖南在地图上半部中间偏左，取一个多边形内部的点
  await send('Input.dispatchMouseEvent', { type: 'mousePressed', x: 200, y: 110, button: 'left', clickCount: 1 })
  await send('Input.dispatchMouseEvent', { type: 'mouseReleased', x: 200, y: 110, button: 'left', clickCount: 1 })
  await sleep(900)
  const after = await evaluate(`(() => {
    const f = document.querySelector('.prov.flash');
    const sc = document.querySelector('[data-pager-scroll]');
    return { flash: f ? f.innerText.split('\\n')[0] : null, scrollTop: sc ? Math.round(sc.scrollTop) : -1 };
  })()`)
  console.log('点省份：', '前 scrollTop', before.scrollTop, '→', after.scrollTop,
    '高亮省', after.flash,
    after.flash ? '✔ 定位成功' : '✘ 没有触发定位')

  ws.close()
  chrome?.kill()
}

main().catch((e) => {
  console.error('失败:', e.message)
  chrome?.kill()
  process.exit(1)
})
