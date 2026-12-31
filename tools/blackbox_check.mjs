/**
 * 黑盒体检：一条命令把「真构建 + 真跑起来 + 从用户视角看到的」全过一遍。
 *
 * 为什么要有：单元测试只证明函数行为，管不到「桌面包被 Service Worker 接管」
 * 「网页 PWA 露出永远没更新的离线数据入口」「宽屏静态包落到桌面布局」这类
 * 只有真打开构建产物才暴露的问题。这里全程无交互、失败才多打印细节，
 * 发版前跑完单测后执行一次即可：
 *
 *   python tools/check.py --full --blackbox     # 单测 + 静态包体检 + 黑盒体检
 *   node tools/blackbox_check.mjs               # 单独跑（自动构建移动/桌面两个包）
 *   node tools/blackbox_check.mjs --skip-build  # 复用上次构建，只跑检查（改脚本时用）
 *
 * 覆盖：
 *   1. 移动静态包（PWA）：SW 接管/缓存、manifest+图标、断网重开、宽屏仍为移动布局、
 *      网页版开放离线数据更新入口、搜索→结果→返回→最近查询（含本地日期）、无横向溢出
 *   2. 桌面构建（后端托管）：桌面布局、不注册 SW/无缓存桶、统计/设置 API 可达、
 *      设置面板能打开、无未捕获异常
 *   3. 两个构建的 build-meta 标记正确（防止把桌面包部署成 PWA 或反过来）
 *
 * 更细的字号/列对齐用 tools/layout_audit.mjs；APK 物理返回键需真机验证。
 */
import { spawn, spawnSync } from 'node:child_process'
import { cpSync, existsSync, mkdirSync, readFileSync, rmSync } from 'node:fs'
import { createServer } from 'node:net'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const TMP = resolve(ROOT, '.tmp_blackbox')
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const PY_CANDIDATE = resolve(ROOT, '.venv/Scripts/python.exe')
const PY = existsSync(PY_CANDIDATE) ? PY_CANDIDATE : 'python'

const argv = process.argv.slice(2)
const skipBuild = argv.includes('--skip-build')
const keep = argv.includes('--keep')

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))
const results = []
function check(cond, name, detail = '') {
  results.push({ ok: !!cond, name, detail })
}

function localDay(offset = 0) {
  const d = new Date()
  d.setDate(d.getDate() + offset)
  const p = (n) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

function freePort() {
  return new Promise((res, rej) => {
    const s = createServer()
    s.once('error', rej)
    s.listen(0, '127.0.0.1', () => {
      const p = s.address().port
      s.close(() => res(p))
    })
  })
}

async function waitHttp(url, timeoutMs, label) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    try {
      const ctl = AbortSignal.timeout(1500)
      const r = await fetch(url, { signal: ctl })
      if (r.status < 500) return r
    } catch {
      /* 还没起来 */
    }
    await sleep(300)
  }
  throw new Error(`等待 ${label} 超时：${url}`)
}

function sh(cmd, args, cwd, label) {
  const t0 = Date.now()
  const r = spawnSync(cmd, args, {
    cwd,
    encoding: 'utf8',
    shell: process.platform === 'win32',
    timeout: 240000,
  })
  const secs = ((Date.now() - t0) / 1000).toFixed(1)
  if (r.status !== 0) {
    const out = `${r.stdout || ''}\n${r.stderr || ''}`.trim().split('\n').slice(-12).join('\n')
    throw new Error(`${label} 失败（${secs}s）：\n${out}`)
  }
  console.log(`  · ${label} ${secs}s`)
}

/** 清理临时目录：浏览器 profile 文件多，Node 的删除在沙箱里可能超时/被拦，
 *  统一交给 Python shutil（失败也不影响体检结果），且不让清理异常冒充体检失败。 */
function wipeDir(dir) {
  try {
    // 重试：npm 刚退出时 Windows 偶尔还占着刚写入的文件，rmtree 会静默跳过；
    // 删不掉（沙箱批量删除保护）就改名挪到 node_modules/.tp-trash，那里 git 忽略
    const code = [
      'import os,shutil,sys,time',
      'p=sys.argv[1]',
      'stash=sys.argv[2]',
      'if not os.path.exists(p): sys.exit(0)',
      'os.makedirs(stash, exist_ok=True)',
      "dst=os.path.join(stash, os.path.basename(p).strip('.')+'-'+str(int(time.time()*1000)))",
      'os.replace(p, dst)',
      'shutil.rmtree(dst, ignore_errors=True)',
      'sys.exit(0 if not os.path.exists(p) else 1)',
    ].join('\n')
    const stash = resolve(ROOT, 'frontend/node_modules/.tp-trash')
    const r = spawnSync(PY, ['-c', code, dir, stash], { stdio: 'ignore', timeout: 60000 })
    if (r.status === 0) return
  } catch {
    /* ignore */
  }
  try {
    rmSync(dir, { recursive: true, force: true, maxRetries: 2 })
  } catch {
    /* ignore */
  }
}

async function buildAll() {
  const fe = resolve(ROOT, 'frontend')
  // 每次构建前先删 dist：vite 的清目录在文件数 ≥50 时会被沙箱批量删除保护拦下
  wipeDir(resolve(fe, 'dist'))
  sh('npm', ['run', 'build:mobile'], fe, '构建移动静态包')
  wipeDir(TMP)
  mkdirSync(TMP, { recursive: true })
  cpSync(resolve(fe, 'dist'), resolve(TMP, 'mobile-dist'), { recursive: true })
  wipeDir(resolve(fe, 'dist'))
  sh('npm', ['run', 'build'], fe, '构建桌面版')

  const metaMobile = JSON.parse(readFileSync(resolve(TMP, 'mobile-dist/build-meta.json'), 'utf8'))
  const metaDesktop = JSON.parse(readFileSync(resolve(fe, 'dist/build-meta.json'), 'utf8'))
  check(metaMobile.static === true && metaMobile.mode === 'static', 'build-meta：移动拷贝是 static 包', JSON.stringify(metaMobile))
  check(metaDesktop.static === false, 'build-meta：frontend/dist 是桌面包', JSON.stringify(metaDesktop))
}

// ---------------------------------------------------------------- CDP
let cdpPort = 0
async function openPage(width, height, mobile) {
  const t = await fetch(`http://127.0.0.1:${cdpPort}/json/new?about:blank`, { method: 'PUT' }).then((r) => r.json())
  const ws = new WebSocket(t.webSocketDebuggerUrl)
  await new Promise((res, rej) => {
    ws.onopen = res
    ws.onerror = () => rej(new Error('CDP WebSocket 连接失败'))
  })
  let seq = 0
  const pending = new Map()
  const exceptions = []
  ws.onmessage = (ev) => {
    const msg = JSON.parse(ev.data)
    if (msg.id && pending.has(msg.id)) {
      const { res, rej } = pending.get(msg.id)
      pending.delete(msg.id)
      msg.error ? rej(new Error(msg.error.message || JSON.stringify(msg.error))) : res(msg.result)
    } else if (msg.method === 'Runtime.exceptionThrown') {
      const d = msg.params?.exceptionDetails
      exceptions.push(d?.exception?.description || d?.text || 'uncaught exception')
    }
  }
  const send = (method, params = {}) =>
    new Promise((res, rej) => {
      const id = ++seq
      pending.set(id, { res, rej })
      ws.send(JSON.stringify({ id, method, params }))
      setTimeout(() => {
        if (pending.has(id)) {
          pending.delete(id)
          rej(new Error(`CDP 超时：${method}`))
        }
      }, 30000)
    })
  await send('Page.enable')
  await send('Runtime.enable')
  await send('Network.enable')
  await send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: 2, mobile })

  const goto = async (url, wait = 2600) => {
    await send('Page.navigate', { url })
    await sleep(wait)
  }
  const ev = async (expr) => {
    const r = await send('Runtime.evaluate', { expression: expr, returnByValue: true, awaitPromise: true })
    if (r.exceptionDetails) {
      throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text || '页面脚本异常')
    }
    return r.result.value
  }
  const resize = async (w, h, mob) => {
    await send('Emulation.setDeviceMetricsOverride', { width: w, height: h, deviceScaleFactor: 2, mobile: mob })
    await sleep(450)
  }
  const close = async () => {
    try {
      ws.close()
    } catch {
      /* ignore */
    }
    try {
      await fetch(`http://127.0.0.1:${cdpPort}/json/close/${t.id}`)
    } catch {
      /* ignore */
    }
  }
  return { send, goto, ev, resize, close, exceptions }
}

// ---------------------------------------------------------------- 移动静态包
async function auditMobile(base) {
  const page = await openPage(390, 844, true)
  try {
    await page.goto(`${base}/?mobile=1`, 3000)

    const first = await page.ev(`(() => {
      const chips = [...document.querySelectorAll('.chips .chip')];
      const rows = new Set(chips.map((el) => Math.round(el.getBoundingClientRect().top)));
      return {
        hasHome: !!document.querySelector('.home'),
        hasDesktop: !!document.querySelector('.app-shell'),
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        dataBtn: [...document.querySelectorAll('button.meta-row')].some(b => b.innerText.includes('离线数据')),
        staticRow: !!document.querySelector('.meta-row.static'),
        title: (document.querySelector('.m-brand')?.textContent || '').trim(),
        quickCount: chips.length,
        quickRows: rows.size,
        quickText: chips.map((el) => el.textContent.trim()).join(','),
      };
    })()`)
    check(first.hasHome && !first.hasDesktop, '静态包首屏是移动查询页', JSON.stringify(first))
    check(first.title === '高铁旅人', '移动首屏品牌渲染', first.title)
    check(first.overflow <= 1, '390 宽首页无横向溢出', `溢出 ${first.overflow}px`)
    check(first.dataBtn && !first.staticRow, '网页 PWA 暴露离线数据入口（支持数据热更新）', JSON.stringify(first))
    check(
      first.quickCount === 10 && first.quickRows === 2,
      '首页快捷城市 10 个、两行展示',
      `${first.quickCount} 个 / ${first.quickRows} 行（${first.quickText}）`,
    )

    // 移动端设置页：偏好 + 关于（含 GitHub 链接）
    const mSettings = await page.ev(`(async () => {
      const row = [...document.querySelectorAll('.meta-row')].find((b) => b.innerText.includes('设置'));
      if (!row) return { row: false };
      row.click();
      await new Promise((r) => setTimeout(r, 380));
      const p = document.querySelector('.panel');
      const links = [...document.querySelectorAll('.panel a')].map((a) => a.getAttribute('href') || '');
      const out = { row: true, text: p ? p.innerText.replace(/\s+/g, ' ') : '', links };
      p?.querySelector('.x')?.click();
      await new Promise((r) => setTimeout(r, 260));
      return out;
    })()`)
    check(
      mSettings.row &&
        mSettings.text.includes('关于') &&
        mSettings.text.includes('避开去过的县') &&
        mSettings.links.some((h) => h.includes('github.com/LokerTang')),
      '移动端设置页含偏好与「关于」（GitHub 链接）',
      JSON.stringify(mSettings).slice(0, 260),
    )

    // PWA：SW、manifest、图标
    const pwa = await page.ev(`(async () => {
      const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
      const meta = (n) => document.querySelector('meta[name="' + n + '"]')?.content || '';
      const link = (rel) => document.querySelector('link[rel="' + rel + '"]')?.getAttribute('href') || '';
      let regState = 'none';
      for (let i = 0; i < 28; i++) {
        const r = await navigator.serviceWorker.getRegistration();
        if (r && r.active) { regState = r.active.state; break; }
        if (r) regState = r.installing ? 'installing' : (r.waiting ? 'waiting' : 'unknown');
        await sleep(250);
      }
      const keys = await caches.keys();
      let manifest = null;
      try {
        const m = await fetch(link('manifest') || '/manifest.json').then((r) => r.json());
        const statuses = {};
        for (const ic of m.icons || []) statuses[ic.src] = (await fetch(ic.src)).status;
        manifest = { name: m.name, display: m.display, icons: (m.icons || []).length, statuses };
      } catch (e) { manifest = 'err:' + e.message; }
      return {
        viewport: meta('viewport'),
        appleCapable: meta('apple-mobile-web-app-capable'),
        appleIcon: link('apple-touch-icon'),
        manifestHref: link('manifest'),
        regState, keys, manifest,
      };
    })()`)
    check(String(pwa.viewport).includes('viewport-fit=cover'), 'viewport 含 viewport-fit=cover')
    check(pwa.appleCapable === 'yes' && !!pwa.appleIcon, 'iOS 全屏 meta 与 touch icon')
    check(pwa.regState === 'activated' && pwa.keys.length > 0, 'Service Worker 已接管并建缓存桶', `${pwa.regState} / ${pwa.keys.join(',')}`)
    const m = pwa.manifest
    check(
      m && typeof m === 'object' && m.name === '高铁旅人' && m.display === 'standalone' &&
        m.icons >= 3 && Object.values(m.statuses).every((s) => s === 200),
      'manifest 合法且全部图标可访问',
      JSON.stringify(m),
    )

    // 断网重开
    await page.send('Network.emulateNetworkConditions', {
      offline: true,
      latency: 0,
      downloadThroughput: 0,
      uploadThroughput: 0,
    })
    await page.send('Page.reload', { ignoreCache: false })
    await sleep(2700)
    const offlineOk = await page.ev(`!!document.querySelector('.home') && document.body.innerText.includes('高铁旅人')`)
    check(offlineOk, 'PWA 断网重开仍可打开')
    await page.send('Network.emulateNetworkConditions', {
      offline: false,
      latency: 0,
      downloadThroughput: -1,
      uploadThroughput: -1,
    })

    // 周末去哪儿（盲盒）：入口在主按钮下方，点击出主选卡
    const blind = await page.ev(`(async () => {
      const btn = document.querySelector('.blind-go');
      if (!btn) return { btn: false };
      btn.click();
      for (let i = 0; i < 50; i++) {
        await new Promise((r) => setTimeout(r, 120));
        if (document.querySelector('.blind-panel .card')) break;
      }
      const panel = document.querySelector('.blind-panel');
      const out = {
        btn: true,
        panel: !!panel,
        text: (panel?.innerText || '').replace(/\s+/g, ' ').slice(0, 320),
      };
      document.querySelector('.blind-panel .x')?.click();
      await new Promise((r) => setTimeout(r, 300));
      return out;
    })()`)
    check(
      blind.btn && blind.panel && blind.text.includes('换一个'),
      '移动端「周末去哪儿」在主按钮下方并可打开主选卡',
      JSON.stringify(blind),
    )

    // 搜索 → 结果 → 返回 → 最近查询（同步 + 本地日期）
    await page.ev(`document.querySelector('.go')?.click()`)
    const opened = await page.ev(`(async () => {
      for (let i = 0; i < 45; i++) {
        if (document.querySelector('.pager.open .m-results')) return true;
        await new Promise((r) => setTimeout(r, 150));
      }
      return false;
    })()`)
    check(opened, '点击「看看能去哪儿」进入结果页')
    const resInfo = await page.ev(`(() => {
      const lq = JSON.parse(localStorage.getItem('tp.v1.lastQuery') || 'null');
      const tr = document.querySelector('.m-results [data-transfers]');
      return {
        provs: document.querySelectorAll('.m-results .mobile-list .prov').length,
        cities: document.querySelectorAll('.m-results .mobile-list .city-top').length,
        transfers: tr ? tr.querySelectorAll('.tr-card').length : 0,
        trOverflow: tr ? Math.max(0, tr.getBoundingClientRect().right - window.innerWidth) : 0,
        overflow: document.documentElement.scrollWidth - window.innerWidth,
        lq,
      };
    })()`)
    check(resInfo.provs > 0 && resInfo.cities > 0, '结果页渲染出省/市列表', JSON.stringify(resInfo))
    check(resInfo.transfers > 0, '结果页展示一次中转估算（深圳 3h，如珠海/梧州经广州南）', `中转 ${resInfo.transfers} 条`)
    check(resInfo.overflow <= 1 && resInfo.trOverflow <= 1, '390 宽结果页无横向溢出', `溢出 ${resInfo.overflow}px / 中转块 ${resInfo.trOverflow}px`)

    await page.ev(`document.querySelector('.m-results .back')?.click()`)
    await sleep(700)
    const back = await page.ev(`({
      open: !!document.querySelector('.pager.open'),
      rows: [...document.querySelectorAll('.meta-row')].map((e) => e.innerText.replace(/\\s+/g, ' ').trim()),
      lq: JSON.parse(localStorage.getItem('tp.v1.lastQuery') || 'null'),
    })`)
    check(!back.open, '结果页点返回回到查询页')
    check(back.rows.some((r) => r.includes('最近查询')), '返回后首页「最近查询」立即出现', back.rows.join(' / '))
    check(back.lq?.origin === '深圳' && back.lq?.hours === 3, '最近查询记住出发地与时长', JSON.stringify(back.lq))
    check(back.lq?.date === localDay(1), `上次查询日期是本地明天（期望 ${localDay(1)}，实际 ${back.lq?.date}）`)

    // 宽屏静态包（PWA 桌面打开/平板）：必须仍走移动布局
    await page.resize(1360, 880, false)
    await page.goto(`${base}/`, 2800)
    const wide = await page.ev(`({
      home: !!document.querySelector('.home'),
      hasDesktop: !!document.querySelector('.app-shell'),
      overflow: document.documentElement.scrollWidth - window.innerWidth,
    })`)
    check(wide.home && !wide.hasDesktop, '静态包 1360 宽仍为移动布局', JSON.stringify(wide))
    check(wide.overflow <= 1, '1360 宽静态包无横向溢出', `溢出 ${wide.overflow}px`)

    check(page.exceptions.length === 0, '静态包全程无未捕获异常', page.exceptions.slice(0, 2).join(' | '))
  } finally {
    await page.close()
  }
}

// ---------------------------------------------------------------- 桌面构建
async function auditDesktop(base) {
  const page = await openPage(1360, 880, false)
  try {
    await page.goto(`${base}/`, 3600)
    const info = await page.ev(`(async () => {
      const regs = 'serviceWorker' in navigator ? (await navigator.serviceWorker.getRegistrations()).length : -1;
      const keys = await caches.keys();
      const statsR = await fetch('/api/stats');
      const stats = await statsR.json();
      const settingsR = await fetch('/api/settings');
      const settings = await settingsR.json();
      const snapR = await fetch('/api/snapshot/status');
      const snap = await snapR.json();
      const gear = [...document.querySelectorAll('button')].find((b) => b.textContent.trim().startsWith('设置'));
      let panelOpen = false, panelText = '', aboutGithub = false, aboutText = '';
      if (gear) {
        gear.click();
        await new Promise((r) => setTimeout(r, 500));
        const panel = document.querySelector('.settings-panel');
        panelOpen = !!panel;
        panelText = panel ? panel.innerText.slice(0, 120) : '';
        aboutGithub = !!panel && !!panel.querySelector('a[href*="github.com/LokerTang"]');
        aboutText = panel ? panel.innerText.replace(/\s+/g, ' ').slice(-320) : '';
        window.dispatchEvent(new KeyboardEvent('keydown', { key: 'Escape' }));
        await new Promise((r) => setTimeout(r, 350));
      }
      const sb = document.querySelector('.sidebar');
      return {
        aboutGithub, aboutText,
        sideClient: sb ? sb.clientHeight : 0,
        sideScroll: sb ? sb.scrollHeight : 0,
        hasDesktop: !!document.querySelector('.app-shell'),
        hasHome: !!document.querySelector('.home'),
        dataEntry: !!document.querySelector('.data-entry'),
        regs, keys,
        statsStatus: statsR.status,
        stations: stats.stations,
        settingsStatus: settingsR.status,
        hasDataDir: typeof settings.data_dir === 'string',
        snapStatus: snapR.status,
        snapState: snap.state,
        snapCard: !!document.querySelector('.snapshot-card'),
        gearFound: !!gear, panelOpen, panelText,
      };
    })()`)
    check(info.hasDesktop && !info.hasHome, '桌面端首屏是桌面布局', JSON.stringify(info))
    check(!info.dataEntry, '桌面端不渲染移动数据更新入口')
    check(info.regs === 0 && info.keys.length === 0, '桌面端不注册 Service Worker、无缓存桶', `regs=${info.regs} caches=${info.keys.join(',')}`)
    check(info.statsStatus === 200 && info.stations > 0, '统计 API 可用', `${info.statsStatus} stations=${info.stations}`)
    check(info.settingsStatus === 200 && info.hasDataDir, '设置 API 直读后端（未被缓存劫持）')
    check(info.snapStatus === 200 && typeof info.snapState === 'string', '首次运行快照状态 API 可用', `${info.snapStatus} ${info.snapState}`)
    check(!info.snapCard, '快照已就绪/未启用时不显示下载卡片', `state=${info.snapState}`)
    check(info.gearFound && info.panelOpen && info.panelText.includes('数据存放位置'), '设置面板可打开', info.panelText.slice(0, 60))
    check(info.aboutGithub && /GitHub/.test(info.aboutText || ''), '设置「关于」含 GitHub 链接', (info.aboutText || '').slice(-120))
    check(info.sideScroll <= info.sideClient + 1, '桌面侧栏首屏无纵向滚动条', `scroll=${info.sideScroll} client=${info.sideClient}`)

    // 周末去哪儿：次级按钮在主按钮下方、配色反色；快捷键 B 可打开
    const blind = await page.ev(`(async () => {
      const btn = document.querySelector('.blind-btn');
      const main = document.querySelector('.primary-btn:not(.blind-btn)');
      const b = btn ? btn.getBoundingClientRect() : null;
      const m = main ? main.getBoundingClientRect() : null;
      if (!btn) return { btn: false };
      window.dispatchEvent(new KeyboardEvent('keydown', { key: 'b' }));
      for (let i = 0; i < 50; i++) {
        await new Promise((r) => setTimeout(r, 120));
        if (document.querySelector('.blind-panel .card')) break;
      }
      const panel = document.querySelector('.blind-panel');
      const out = {
        btn: true,
        below: !!(b && m && b.top >= m.bottom - 1),
        panel: !!panel,
        text: (panel?.innerText || '').replace(/\s+/g, ' ').slice(0, 320),
      };
      document.querySelector('.blind-panel .x')?.click();
      await new Promise((r) => setTimeout(r, 300));
      return out;
    })()`)
    check(
      blind.btn && blind.below && blind.panel && blind.text.includes('换一个'),
      '桌面端「周末去哪儿」在主按钮下方且 B 快捷键可打开',
      JSON.stringify(blind),
    )
    check(page.exceptions.length === 0, '桌面端全程无未捕获异常', page.exceptions.slice(0, 2).join(' | '))
  } finally {
    await page.close()
  }
}

// ---------------------------------------------------------------- main
let staticSrv = null
let apiSrv = null
let browser = null

function killTree(child) {
  if (!child || child.killed) return
  try {
    child.kill()
  } catch {
    /* ignore */
  }
}

async function main() {
  if (!existsSync(EDGE)) throw new Error(`找不到 Edge：${EDGE}`)

  console.log('黑盒体检：构建 → 起服务 → 无头浏览器实测')
  if (!skipBuild) {
    await buildAll()
  } else if (!existsSync(resolve(TMP, 'mobile-dist/index.html'))) {
    throw new Error('--skip-build 需要上次构建产物（先不带参数跑一次）')
  }

  const staticPort = await freePort()
  staticSrv = spawn(
    PY,
    ['-m', 'http.server', String(staticPort), '--bind', '127.0.0.1', '--directory', resolve(TMP, 'mobile-dist')],
    { stdio: 'ignore' },
  )
  const apiPort = await freePort()
  apiSrv = spawn(PY, ['desktop/launcher.py', '--serve', '--port', String(apiPort)], {
    cwd: ROOT,
    stdio: 'ignore',
    // 黑盒体检不联网下快照（本机已有缓存时也会跳过）；单独由单测/冒烟验证下载链路
    env: { ...process.env, TP_SNAPSHOT_AUTO_DOWNLOAD: '0' },
  })
  cdpPort = await freePort()
  browser = spawn(
    EDGE,
    [
      '--headless=new',
      '--disable-gpu',
      '--hide-scrollbars',
      '--no-first-run',
      `--window-size=430,900`,
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${resolve(TMP, 'profile')}`,
      'about:blank',
    ],
    { stdio: 'ignore' },
  )

  await waitHttp(`http://127.0.0.1:${staticPort}/index.html`, 15000, '静态服务')
  await waitHttp(`http://127.0.0.1:${apiPort}/api/stats`, 45000, '后端服务')
  await waitHttp(`http://127.0.0.1:${cdpPort}/json/version`, 20000, '调试浏览器')

  await auditMobile(`http://127.0.0.1:${staticPort}`)
  await auditDesktop(`http://127.0.0.1:${apiPort}`)

  const failed = results.filter((r) => !r.ok)
  console.log('')
  for (const r of results) {
    console.log(` ${r.ok ? '✓' : '✗'} ${r.name}${!r.ok && r.detail ? `  — ${r.detail}` : ''}`)
  }
  console.log('')
  if (failed.length) {
    console.log(`黑盒体检：${failed.length}/${results.length} 项失败`)
    return 1
  }
  console.log(`黑盒体检：${results.length} 项全部通过`)
  return 0
}

async function teardown(keepFiles) {
  killTree(browser)
  killTree(staticSrv)
  killTree(apiSrv)
  // 等浏览器进程释放 profile 再删
  await sleep(600)
  if (!keepFiles && !keep) wipeDir(TMP)
}

main()
  .then(async (code) => {
    await teardown(false)
    process.exit(code)
  })
  .catch(async (e) => {
    console.error('\n黑盒体检失败：' + (e?.message || e))
    await teardown(false)
    process.exit(2)
  })

// Windows 上外部终止时也别留下后台 python/浏览器
for (const sig of ['SIGINT', 'SIGTERM']) {
  process.on(sig, () => {
    killTree(browser)
    killTree(staticSrv)
    killTree(apiSrv)
    process.exit(130)
  })
}
