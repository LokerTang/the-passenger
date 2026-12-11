# PWA 部署 runbook（把网页变成能装到手机桌面的 App）

> 目标：同一份 `dist`，发到 HTTPS 上，朋友用 Safari 打开一次、加到主屏幕，
> 之后从图标进入、全屏、断网也能用。**不需要 Mac、不需要 99 美元、不需要应用商店审核。**
> 代价：iOS 上用户必须自己走一次「添加到主屏幕」，微信里打开还要先「在浏览器中打开」。

---

## 0. 它到底等于什么

| PWA 能给 | PWA 给不了 |
|---|---|
| 桌面图标、启动即全屏（无地址栏） | App Store 可搜索、可安装量统计 |
| 断网可用（Service Worker 缓存） | 推送（iOS 16.4+ 只在「已添加到主屏幕」后才有，本应用也不需要） |
| 更新即发即生效（发一次 dist） | 稳定的长期本地存储（长期不打开可能被系统回收缓存） |
| 分享一个链接/二维码 | 后台常驻、原生手势、原生分享面板 |

对我们这个「离线只读数据」的应用，缺口基本不影响使用。

---

## 1. 代码侧要加的四个东西

### 1.1 `index.html` 补 meta

```html
<meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
<meta name="theme-color" content="#141b18" media="(prefers-color-scheme: light)" />
<meta name="theme-color" content="#0e1210" media="(prefers-color-scheme: dark)" />
<link rel="manifest" href="/manifest.webmanifest" />
<!-- iOS 专用：全屏、状态栏透明、图标 -->
<meta name="apple-mobile-web-app-capable" content="yes" />
<meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
<meta name="apple-mobile-web-app-title" content="高铁旅人" />
<link rel="apple-touch-icon" href="/icons/apple-touch-icon-180.png" />
```

`viewport-fit=cover` 是**必须**的：没有它，页面里那些
`env(safe-area-inset-*)` 全是 0，刘海与底部横条的留白会失效（Android 壳里也建议一并补上）。

### 1.2 `public/manifest.webmanifest`

```json
{
  "name": "高铁旅人",
  "short_name": "高铁旅人",
  "start_url": "/?source=pwa",
  "scope": "/",
  "display": "standalone",
  "background_color": "#eeece5",
  "theme_color": "#141b18",
  "lang": "zh-CN",
  "icons": [
    { "src": "/icons/icon-192.png", "sizes": "192x192", "type": "image/png" },
    { "src": "/icons/icon-512.png", "sizes": "512x512", "type": "image/png" },
    { "src": "/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable" }
  ]
}
```

图标从 `docs/icon-256.png` 出：192、512、maskable（四周留 10% 安全边）、
iOS 的 180（iOS 只认 `apple-touch-icon`，不读 manifest 的 icons）。

### 1.3 `public/sw.js`（手写，约 60 行；不用 workbox）

三类资源三种策略，关键点是**不要把 3.3MB 的 static-data 塞进首次预缓存** ——
首屏只需要 `index.json`（9KB），城市明细等用户真的查了再缓存：

| 资源 | 策略 | 理由 |
|---|---|---|
| `/`、`index.html`、`assets/*.js|css`、图标 | **预缓存**（安装时拉一次） | 断网也能启动 |
| `/static-data/**` | **stale-while-revalidate** | 首屏不拉 3.3MB；查过的城市离线可用 |
| `/maps/*.json` | 预缓存（共约 80KB） | 地图没有就不成图 |
| Open-Meteo 天气 | 不缓存 | 过期天气比没有更糟 |
| Gitee 数据包 | 不缓存 | 跨域，见第 2 节 |

```js
const VERSION = '__SW_VERSION__' // 构建时替换成 app 版本
const SHELL = `tp-shell-${VERSION}`
const RUNTIME = 'tp-runtime'

const SHELL_FILES = ['/', '/index.html', '/manifest.webmanifest', '/maps/china.json']

self.addEventListener('install', (e) => {
  e.waitUntil(caches.open(SHELL).then((c) => c.addAll(SHELL_FILES)).then(() => self.skipWaiting()))
})

self.addEventListener('activate', (e) => {
  // 旧版本的 shell 缓存整包清掉，避免老 JS 混着新 HTML 用
  e.waitUntil(
    caches.keys().then((keys) =>
      Promise.all(keys.filter((k) => k.startsWith('tp-shell-') && k !== SHELL).map((k) => caches.delete(k))),
    ).then(() => self.clients.claim()),
  )
})

self.addEventListener('fetch', (e) => {
  const url = new URL(e.request.url)
  if (url.origin !== location.origin) return // 天气等跨域请求不拦
  if (url.pathname.startsWith('/static-data/')) {
    // 先用缓存立刻返回，同时后台更新；下次打开就是新的
    e.respondWith(
      caches.open(RUNTIME).then(async (c) => {
        const hit = await c.match(e.request)
        const net = fetch(e.request).then((r) => {
          c.put(e.request, r.clone())
          return r
        }).catch(() => hit)
        return hit || net
      }),
    )
    return
  }
  if (e.request.mode === 'navigate') {
    e.respondWith(fetch(e.request).catch(() => caches.match('/index.html')))
    return
  }
  e.respondWith(
    caches.open(SHELL).then(async (c) => (await c.match(e.request)) || fetch(e.request)),
  )
})
```

注册放在 `main.ts`（仅生产构建）：

```ts
if ('serviceWorker' in navigator && import.meta.env.PROD) {
  navigator.serviceWorker.register('/sw.js')
}
```

`__SW_VERSION__` 用 vite 的 `define` 注入（`vite.config.ts` 已经有 `__APP_VERSION__` 的先例），
或构建后在 `tools/pwapack.py` 里做一次字符串替换。

### 1.4 新版本提示（别做静默更新）

用户可能一整天开着旧页面。SW 更新后弹一条底部条：「有新版本 · 刷新」→ `location.reload()`。
不加这条，用户会一直看到上次的界面，以为是新 bug。

---

## 2. 一个必须先知道的事实：数据更新在 PWA 里会失效

实测（`curl -H "Origin: ..."`）：`gitee.com/.../raw/main/mobile-data/manifest.json`
的响应**没有 `Access-Control-Allow-Origin`**，只有 `Allow-Credentials/Methods/Headers`；
而 Release 附件那台（`foruda.gitee.com`）是 `ACAO: *`。

所以在浏览器里：

- 「检查更新」→ 读 manifest → **被 CORS 挡掉**
- 「下载数据包」→ 地址本身允许跨域，但拿不到清单也就无从开始

三个处理方式：

| 做法 | 成本 | 说明 |
|---|---|---|
| **PWA 版隐藏「离线数据」入口** | 0 | 数据跟站点一起发版，SW 更新即换数据。**推荐** |
| 自建反代（Worker / 云函数）转发 manifest | 小 | 用 Cloudflare Pages 的话一个 `functions/api/manifest.ts` 即可 |
| 把清单也放同域 `/mobile-data/manifest.json` | 小 | 发版时一起带上去，最省事也最稳 |

推荐第三条：反正是发版时同步的，把 `mobile-data/manifest.json` 也拷进 dist。

---

## 3. 托管放哪

| 选项 | 成本 | HTTPS | SW | 国内访问 | 备注 |
|---|---|---|---|---|---|
| **Cloudflare Pages** | 0 | ✅ | ✅ | 一般（可作为文件托管，速度看线路） | 免费、可绑自定义域名、部署靠 `git push` 或 CLI |
| WorkBuddy「发布为应用」 | 0 | ✅ | 待实测 | 国内可访问 | 一键出链接，最快；SW 是否生效要验一次 |
| 腾讯云 COS / 阿里云 OSS + CDN | 几元/月 | ✅ | ✅ | ✅ 快 | **要备案域名**才能用自定义域名 |
| Vercel / Netlify | 0 | ✅ | ✅ | ❌ 经常打不开 | 国内不稳定，别给朋友发 |

给朋友的链接**最好带自定义域名**（`tp.example.com` 比 `xxx.pages.dev` 更敢点）。
备案只在国内 CDN/自定义域名时才需要；用平台自带域名先跑起来，验证有人用再补。

---

## 4. 怎么发给朋友（这一步最容易被忽略）

### iOS 朋友

1. 你发链接（微信/二维码都行）
2. 他在微信里点开 → 右上角 `…` → **「在浏览器中打开」**（微信内不能加桌面）
3. Safari 打开 → 底部 **分享** ↑ → **「添加到主屏幕」** → 完成
4. 之后从桌面图标进入：全屏、无地址栏、断网可用

第一次打开页面时给一条 iOS 引导（检测 `navigator.standalone !== true` 且 UA 含 iPhone）：
「点分享 → 添加到主屏幕，下次就能像 App 一样打开」，只用一次，关掉记住。

### Android 朋友

微信内打开 → `…` → 「在浏览器打开」→ Chrome → 地址栏右侧出现「安装」，
或菜单里「安装应用/添加到主屏幕」。装完同样是独立图标。

### 微信群发

生成 `start_url` 的二维码（`?source=qr` 方便看渠道），配一句话：
「加到桌面当 App 用，断网也能查」。二维码比链接点击率高得多。

---

## 5. 验收清单

- [ ] 手机断网后从桌面图标打开，首页正常、能查询（说明 SW 生效）
- [ ] 查过的城市断网仍可看（static-data 已进缓存）
- [ ] 深色/日常两套配色在 standalone 模式下正常，状态栏不压字
- [ ] 刘海机型与底部横条：内容不被挡（`viewport-fit=cover` + `env()` 生效）
- [ ] 发一版新 dist 后，已装用户下次打开收到「有新版本」提示
- [ ] 图标在 iOS/Android 桌面都不发虚（iOS 用 180，Android 用 512 + maskable）
- [ ] 用 `tools/layout_audit.mjs` 的 iPhone 尺寸再跑一遍（375×667 / 393×852 / 430×932）

---

## 6. 版本与数据

- PWA 的「版本」就是一次部署：`npm run build:mobile` → 传 dist → SW 版本号变 → 用户收到更新提示。
- 数据包随 dist 一起发（第 2 节），不需要再单独走 Gitee 更新链路。
- 好处：不用再维护「APK 内置数据 + 远程数据包」两套版本号，PWA 端天然一致。
- 坏处：想给 PWA 换数据必须重新部署一次站点（几秒钟的事）。

---

## 7. 首次实际发布（2026-12-11，WorkBuddy 托管）

- 链接：`https://rail-weekend-trip.app.workbuddy.host/?sharecode=6JPC4PQOCU`
- 构建：`npm run build:mobile`（`dist` 里含 `manifest.json`、`sw.js`、`icons/`、
  `mobile-data/manifest.json`），整目录上传，托管为静态站点。
- 自检（`node tools/pwa_check.mjs --url "<链接>"`）：
  viewport-fit / iOS meta / apple-touch-icon / manifest / SW activated /
  图标全 200 / `display=standalone` / **断网 reload 后首页仍正常** —— 全绿。

### 这个托管的一个特性：链接带 sharecode

裸域名（去掉 `?sharecode=`）返回 **403**。首次带上 sharecode 访问后，服务端下发
`__wb_rsc`（HttpOnly、Secure、约一年）写入 Cookie，之后的 `assets/*.js`、`sw.js`、
`manifest.json` 才都变 200。

因此：

- 发给朋友**必须带 sharecode 的完整链接**，不能只发域名。
- 「添加到主屏幕」的 `start_url` 虽然是 `/`，但 Cookie 会随请求带上，图标打开照常可用。
- 若用户清了 Cookie / 换浏览器 / 用无痕模式，会重新 403，得再点一次完整链接。
  要长期稳定，换自定义域名的托管（Cloudflare Pages 或备案域名 + 国内 CDN）。

---

## 7. 首次实际发布（2026-12-11，WorkBuddy 托管）

- 链接：`https://rail-weekend-trip.app.workbuddy.host/?sharecode=6JPC4PQOCU`
- 构建：`npm run build:mobile`（`dist` 里含 `manifest.json`、`sw.js`、`icons/`、
  `mobile-data/manifest.json`），整目录上传，托管为静态站点。
- 自检（`node tools/pwa_check.mjs --url "<链接>"`）：
  viewport-fit / iOS meta / apple-touch-icon / manifest / SW activated /
  图标全 200 / `display=standalone` / **断网 reload 后首页仍正常** —— 全绿。

### 这个托管的一个特性：链接带 sharecode

裸域名（去掉 `?sharecode=`）返回 **403**。首次带上 sharecode 访问后，服务端下发
`__wb_rsc`（HttpOnly、Secure、约一年）写入 Cookie，之后的 `assets/*.js`、`sw.js`、
`manifest.json` 才都变 200。

因此：

- 发给朋友**必须带 sharecode 的完整链接**，不能只发域名。
- 「添加到主屏幕」的 `start_url` 虽然是 `/`，但 Cookie 会随请求带上，图标打开照常可用。
- 若用户清了 Cookie / 换浏览器 / 用无痕模式，会重新 403，得再点一次完整链接。
  要长期稳定，换自定义域名的托管（Cloudflare Pages 或备案域名 + 国内 CDN）。

---

## 7.5 后来要换托管

换 Cloudflare Pages 的步骤、免费档上限、`pages.dev` 在国内的问题、
迁移会丢什么，单独写在 `docs/cloudflare-pages-runbook.md`；
脚本是 `tools/deploy_pages.mjs`（自带「是不是桌面版」的拦截）。

## 8. 访问统计（聚合计数，无标识）

没有后端就没有埋点服务，所以用 [Abacus](https://abacus.jasoncameron.dev)：
**一个 URL 就是一个计数器**，`GET /hit/{命名空间}/{键}` 加一，`GET /get/...` 读值。
命名空间 `the-passenger`，写在 `frontend/src/analytics.ts`。

| 键 | 含义 |
|---|---|
| `launch` | 网页 / PWA（含加到桌面）启动 |
| `launch-app` | APK 启动（靠 Capacitor 判定） |
| `launch-desktop` | 桌面端启动（`VITE_STATIC !== '1'`） |
| `d-YYYYMMDD` | 当日启动，用来画曲线（不用存设备 id） |
| `newdevice` | 首次在这台设备打开（本地记号，清缓存/无痕会重复计） |
| `standalone` | 从主屏幕图标启动的次数（能看出「加桌面」这步真做了没） |
| `search` | 查询成功次数（失败重试不算） |
| `theme-light/dark/auto` | 切外观时记，看深色有没有人用 |

看数字：

```bash
python tools/visit_stats.py               # 最近 14 天
python tools/visit_stats.py --days 30
python tools/visit_stats.py --ns tp-verify   # 验证用的临时命名空间
```

几个实现上的取舍，改的时候别丢：

- **用 `<img>` 像素发请求，不用 fetch / sendBeacon**。PWA 从图标进、看一眼就退出时，
  fetch 的 Promise 会被丢弃；像素发出去就不管了，最可靠。
- **每请求带随机参数**。GET 会被缓存，命中缓存就不计数了。
- **尊重 `navigator.doNotTrack === '1'`**，并且在 `import.meta.env.DEV` 下完全不发。
- 统计失败一律静默（`try/catch`），不许影响首屏。
- 验证时用 `?stat_ns=xxx` 打到临时命名空间，别脏真实数据 —— 已实测：
  `launch / d-20261211 / newdevice / search / theme-dark` 五个键都能按预期加一。

隐私口径：只有计数，没有 Cookie、没有设备标识、不传城市名与任何查询内容。

---

## 9. iOS 首页图标变成「高」字方块（已修，2026-12-11）

现象：iPhone 上「添加到主屏幕」后，图标不是车厢图案，而是一个灰底大字「高」。

根因不在图标本身（`apple-touch-icon-180.png` 是 180×180、不透明 RGB、奶油底），
而在**这个托管抓图标的请求不带 Cookie**。实测：

| 请求 | 结果 |
|---|---|
| `GET /icons/apple-touch-icon-180.png`（无 Cookie） | **403** |
| `GET /icons/apple-touch-icon-180.png?sharecode=…`（无 Cookie） | 200 `image/png` 11041 B |

Safari 拿不到图，就退回用页面标题首字画一个方块 —— 标题是「高铁旅人」，于是成了「高」。

修法：`index.html` 的 `<head>` 里放一段同步脚本，按当前 URL 的 `sharecode`
把 `apple-touch-icon` / `icon` / `manifest` 三条链接各加一个查询参数。
图标是在用户点「添加到主屏幕」时才抓的，那时脚本早已执行完，所以来得及。

换到无门禁的托管（Cloudflare Pages）后这段等于空操作，留着也无害。

### 已经加过旧图标的人怎么换

iOS 会缓存图标，光删掉重加有时还是旧图。按这个顺序：

1. 长按桌面图标 → 删除 App
2. Safari 里打开**带 `?sharecode=` 的完整链接**，下拉刷新一次
3. 分享 ↑ → 添加到主屏幕

新链接的图标 URL 带了 `?sharecode=`，等于换了个地址，缓存自然失效。

---

## 10. 发朋友的分享卡

链接带 `?sharecode=`，二十多个字符，群里念不出来、手打容易错。二维码一次解决：

```bash
python tools/make_share_card.py      # → docs/share-card.png + docs/qr-link.png
```

- `share-card.png` 900×1200：二维码 + iOS 三步（微信里「在浏览器中打开」→ Safari 分享
  → 添加到主屏幕）。微信里直接发这张图，对方长按识别就能打开
- `qr-link.png` 600×600：纯二维码，贴别处用
- **链接变了要重跑**（换域名、重新发布都算）；图里故意不印长链接，印了既难看又容易抄错

依赖 `qrcode`（已装在 `.venv`）：`python -m pip install qrcode`
