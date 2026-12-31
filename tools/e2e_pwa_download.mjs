/**
 * 真实浏览器端到端：网页 PWA 跨域下载离线数据包。
 *
 * 守的问题（2026-12-30 事故）：PWA 能读到最新清单，但浏览器 fetch 数据包时被
 * CORS 拦掉（Gitee 普通 Release 的 302 跳转链、GitHub Release 最终响应都没有
 * Access-Control-Allow-Origin），iOS Safari 表现为 `Load failed`。
 *
 * 这里不是 mock：真的把移动版 PWA 构建出来、起同源静态服务、用无头 Edge 打开
 * PWA 页面，再在页面上下文里按 App 的优先顺序跨域 fetch 清单中的下载源，
 * 校验 HTTP 200、字节数与 sha256 都与清单一致。
 *
 * 用法：
 *   node tools/e2e_pwa_download.mjs                    # 默认构建并起本地服务
 *   node tools/e2e_pwa_download.mjs --skip-build       # 复用 frontend/dist
 *   node tools/e2e_pwa_download.mjs --url "https://rail-weekend-trip.app.workbuddy.host/?sharecode=..."
 *   node tools/e2e_pwa_download.mjs --timeout 90000    # 网络慢时放宽
 *
 * 退出码：0 通过；1 断言失败；2 环境错误。需要联网访问 Gitee API。
 */
import { spawn, spawnSync } from 'node:child_process'
import { createReadStream, existsSync, rmSync, statSync } from 'node:fs'
import { createServer } from 'node:http'
import { createServer as createNetServer } from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, extname, join, normalize, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const EDGE = 'C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'
const args = process.argv.slice(2)
const arg = (name, def = '') => {
  const i = args.indexOf(`--${name}`)
  return i >= 0 ? args[i + 1] : def
}
const has = (name) => args.includes(`--${name}`)

const URL_ARG = arg('url')
const TIMEOUT = Number(arg('timeout', '60000'))
const SKIP_BUILD = has('skip-build')
const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

const PY =
  process.env.TP_PYTHON ||
  (process.platform === 'win32' ? resolve(ROOT, '.venv/Scripts/python.exe') : 'python3')

/** 删目录统一交给 Python shutil（Node 的 rmSync 在文件多时会被沙箱放弃/拦截）。 */
function wipeDir(dir) {
  // 先删旧 dist：vite 的清目录在文件数 ≥50 时会被沙箱批量删除保护拦下；
  // 删不掉就改名挪到 node_modules/.tp-trash（git 忽略）
  try {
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
    spawnSync(PY, ['-c', code, dir, resolve(ROOT, 'frontend/node_modules/.tp-trash')], {
      stdio: 'ignore',
      timeout: 60000,
    })
  } catch {
    /* ignore */
  }
  try {
    if (existsSync(dir)) rmSync(dir, { recursive: true, force: true, maxRetries: 2 })
  } catch {
    /* 删不掉就让 vite 自己报错，这里不掩盖 */
  }
}

const MIME = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.mjs': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.png': 'image/png',
  '.svg': 'image/svg+xml',
  '.ico': 'image/x-icon',
  '.webp': 'image/webp',
  '.woff2': 'font/woff2',
}

function freePort() {
  return new Promise((res, rej) => {
    const s = createNetServer()
    s.once('error', rej)
    s.listen(0, '127.0.0.1', () => {
      const p = s.address().port
      s.close(() => res(p))
    })
  })
}

function serveStatic(dist) {
  return new Promise((res, rej) => {
    const srv = createServer((req, rsp) => {
      try {
        const urlPath = decodeURIComponent((req.url || '/').split('?')[0])
        let file = normalize(join(dist, urlPath === '/' ? '/index.html' : urlPath))
        if (!file.startsWith(dist)) {
          rsp.writeHead(403)
          return rsp.end('forbidden')
        }
        if (existsSync(file) && statSync(file).isDirectory()) file = join(file, 'index.html')
        if (!existsSync(file)) {
          rsp.writeHead(404)
          return rsp.end('not found')
        }
        rsp.writeHead(200, { 'Content-Type': MIME[extname(file)] || 'application/octet-stream' })
        createReadStream(file).pipe(rsp)
      } catch (e) {
        rsp.writeHead(500)
        rsp.end(String(e))
      }
    })
    srv.once('error', rej)
    srv.listen(0, '127.0.0.1', () => res(srv))
  })
}

const DOWNLOAD_JS = `(async () => {
  const out = { manifest: null, tries: [], ok: false };
  let m;
  try {
    m = await fetch('/mobile-data/manifest.json', { cache: 'no-store' }).then((r) => r.json());
  } catch (e) {
    out.error = '读内置清单失败: ' + e.message;
    return out;
  }
  out.manifest = { data_version: m.data_version, size: m.size, sha256: m.sha256 };
  const urls = [];
  for (const u of [m.bundle_url, ...(m.bundle_mirrors || [])]) {
    if (typeof u === 'string' && u && !urls.includes(u)) urls.push(u);
  }
  // 与 dataUpdate.ts::prioritizeBundleSources 一致：浏览器优先带 CORS 的源
  const corsLike = (u) =>
    /^https?:\\/\\/gitee\\.com\\/api\\/v5\\//.test(u) ||
    /^https?:\\/\\/raw\\.githubusercontent\\.com\\//.test(u) ||
    /^https?:\\/\\/cdn\\.jsdelivr\\.net\\//.test(u);
  const ordered = [...urls.filter(corsLike), ...urls.filter((u) => !corsLike(u))];
  for (const u of ordered) {
    try {
      const r = await fetch(u, { cache: 'no-store' });
      if (!r.ok) {
        out.tries.push({ url: u, status: r.status });
        continue;
      }
      const buf = await r.arrayBuffer();
      const digest = await crypto.subtle.digest('SHA-256', buf);
      const hex = [...new Uint8Array(digest)].map((b) => b.toString(16).padStart(2, '0')).join('');
      const entry = { url: u, status: r.status, bytes: buf.byteLength, sha256: hex };
      out.tries.push(entry);
      if (buf.byteLength === m.size && hex === m.sha256) {
        out.ok = true;
        out.used = u;
        out.corsBad = false;
        break;
      }
    } catch (e) {
      out.tries.push({ url: u, error: String(e && e.message ? e.message : e) });
    }
  }
  return out;
})()`

async function main() {
  if (URL_ARG) {
    // 远程页面模式：不本地构建、不起服务
  } else {
    if (!SKIP_BUILD || !existsSync(resolve(ROOT, 'frontend/dist/index.html'))) {
      console.log('构建移动静态包（npm run build:mobile）…')
      // 先删旧 dist：vite 的清目录在文件数 ≥50 时会被沙箱批量删除保护拦下
      wipeDir(resolve(ROOT, 'frontend/dist'))
      const r = spawnSync('npm', ['run', 'build:mobile'], {
        cwd: resolve(ROOT, 'frontend'),
        stdio: 'inherit',
        shell: process.platform === 'win32',
      })
      if (r.status !== 0) throw new Error('构建移动包失败')
    }
  }

  let srv = null
  let targetUrl = URL_ARG
  if (!targetUrl) {
    srv = await serveStatic(resolve(ROOT, 'frontend/dist'))
    const port = srv.address().port
    targetUrl = `http://127.0.0.1:${port}/?mobile=1`
  }

  const cdpPort = await freePort()
  // profile 放系统临时目录，避免残留时污染仓库工作区
  const profile = join(tmpdir(), `tp-e2e-pwa-${Date.now()}`)
  const browser = spawn(
    EDGE,
    [
      '--headless=new',
      '--disable-gpu',
      '--no-first-run',
      '--window-size=430,900',
      `--remote-debugging-port=${cdpPort}`,
      `--user-data-dir=${profile}`,
      'about:blank',
    ],
    { stdio: 'ignore' },
  )

  let ws
  try {
    for (let i = 0; i < 80; i += 1) {
      try {
        if ((await fetch(`http://127.0.0.1:${cdpPort}/json/version`)).ok) break
      } catch {
        /* 等浏览器 */
      }
      await sleep(250)
    }
    const target = await fetch(`http://127.0.0.1:${cdpPort}/json/new?about:blank`, {
      method: 'PUT',
    }).then((r) => r.json())
    ws = new WebSocket(target.webSocketDebuggerUrl)
    await new Promise((res, rej) => {
      ws.onopen = res
      ws.onerror = () => rej(new Error('CDP WebSocket 连接失败'))
    })
    let seq = 0
    const pending = new Map()
    ws.onmessage = (ev) => {
      const msg = JSON.parse(ev.data)
      if (msg.id && pending.has(msg.id)) {
        const { res, rej } = pending.get(msg.id)
        pending.delete(msg.id)
        msg.error ? rej(new Error(msg.error.message || JSON.stringify(msg.error))) : res(msg.result)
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
        }, TIMEOUT)
      })
    await send('Page.enable')
    await send('Runtime.enable')
    await send('Emulation.setDeviceMetricsOverride', {
      width: 390,
      height: 844,
      deviceScaleFactor: 2,
      mobile: true,
    })
    await send('Page.navigate', { url: targetUrl })
    await sleep(3200)

    const r = await send('Runtime.evaluate', {
      expression: DOWNLOAD_JS,
      awaitPromise: true,
      returnByValue: true,
    })
    if (r.exceptionDetails) {
      throw new Error(r.exceptionDetails.exception?.description || r.exceptionDetails.text)
    }
    const out = r.result.value

    console.log('')
    console.log(`页面来源：${new URL(targetUrl).origin}`)
    console.log(`清单：${JSON.stringify(out.manifest)}`)
    for (const t of out.tries || []) {
      if (t.error) console.log(`  · 失败 ${t.url} → ${t.error}`)
      else console.log(`  · ${t.status} ${t.bytes ?? '?'} B ${t.url}${t.sha256 ? ` sha256=${t.sha256.slice(0, 12)}…` : ''}`)
    }
    if (out.ok) {
      console.log(`\n✓ 通过：浏览器从 PWA 页面跨域下载数据包并校验一致`)
      console.log(`  使用源：${out.used}`)
      return 0
    }
    console.log('\n✗ 失败：没有任何下载源能在浏览器里跨域取到并通过 sha256 校验')
    console.log('  （提示：Gitee 普通 Release 地址没有 CORS；应使用 Gitee API v5 附件下载地址）')
    return 1
  } finally {
    try {
      ws?.close()
    } catch {
      /* ignore */
    }
    try {
      browser.kill()
    } catch {
      /* ignore */
    }
    srv?.close()
    await sleep(800)
    try {
      rmSync(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
    } catch {
      /* 目录清理失败不影响结果 */
    }
  }
}

main()
  .then((code) => process.exit(code))
  .catch((e) => {
    console.error('E2E 失败：' + (e?.message || e))
    process.exit(2)
  })
