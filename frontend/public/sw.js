/**
 * Service Worker：让「加到主屏幕」之后的页面断网也能开。
 *
 * 三条策略，对应三类资源：
 *   1. 导航请求（打开页面）—— 先走网络拿新 HTML，失败回落缓存的 index.html
 *   2. 同源静态资源 —— 缓存优先，没命中就去网络拿并写入；这样第一次访问
 *      把用到的 JS/CSS/图标都存下来，第二次断网就有
 *   3. /static-data/** —— stale-while-revalidate：先给缓存，后台悄悄更新。
 *      3.3MB 的数据绝不能塞进「首次预缓存」，首屏只需要 9KB 的 index.json，
 *      城市明细等用户真的查了再进缓存
 *
 * 天气与 Gitee 数据包是跨域的，直接放行，不缓存（过期天气比没有更糟）。
 *
 * 版本号由注册时的 ?v= 传入（见 src/pwa.ts）：版本一变就是一次 install，
 * 旧的 shell 缓存在 activate 里删掉，避免老 HTML 配新 JS。
 */
const VERSION = new URL(self.location.href).searchParams.get('v') || 'dev'
const SHELL = `tp-shell-${VERSION}`
const RUNTIME = 'tp-runtime'

// 这些是"没有就起不来"的最小集合；hashed 资源靠第 2 条策略在首次访问时补齐
const SHELL_FILES = [
  '/',
  '/index.html',
  '/manifest.json',
  '/icons/icon-192.png',
  '/maps/china.json',
]

self.addEventListener('install', (event) => {
  event.waitUntil(
    caches
      .open(SHELL)
      // 单个文件 404 不该让整个安装失败（比如某天挪走了图标）
      .then((c) => Promise.all(SHELL_FILES.map((f) => c.add(f).catch(() => {}))))
      .then(() => self.skipWaiting()),
  )
})

self.addEventListener('activate', (event) => {
  event.waitUntil(
    caches
      .keys()
      .then((keys) =>
        Promise.all(
          // 版本变了：旧 shell 与运行时静态数据一起清。tp-runtime 里的
          // static-data 不按版本分桶，不清会让升级后首次打开先读到旧城市数据
          keys
            .filter((k) => (k.startsWith('tp-shell-') && k !== SHELL) || k === RUNTIME)
            .map((k) => caches.delete(k)),
        ),
      )
      .then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', (event) => {
  const req = event.request
  if (req.method !== 'GET') return

  const url = new URL(req.url)
  if (url.origin !== self.location.origin) return // 天气、Gitee 数据包：不拦

  if (req.mode === 'navigate') {
    event.respondWith(
      fetch(req)
        .then((res) => {
          const copy = res.clone()
          caches.open(SHELL).then((c) => c.put('/index.html', copy)).catch(() => {})
          return res
        })
        .catch(() => caches.match('/index.html')),
    )
    return
  }

  if (url.pathname.startsWith('/static-data/')) {
    event.respondWith(
      caches.open(RUNTIME).then(async (c) => {
        const hit = await c.match(req)
        const net = fetch(req)
          .then((res) => {
            if (res.ok) c.put(req, res.clone()).catch(() => {})
            return res
          })
          .catch(() => hit)
        return hit || net
      }),
    )
    return
  }

  event.respondWith(
    caches.match(req).then((hit) => {
      if (hit) return hit
      return fetch(req).then((res) => {
        if (res.ok) {
          const copy = res.clone()
          caches.open(SHELL).then((c) => c.put(req, copy)).catch(() => {})
        }
        return res
      })
    }),
  )
})
