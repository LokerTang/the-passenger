/**
 * 访问统计：只记录「发生了一次某事」，不记任何能认出人的东西。
 *
 * 这个产品没有后端（移动端是纯静态包，桌面端跑在本机），所以计数落在
 * Abacus 这个免注册的计数服务上：**一个 URL 就是一个计数器**，
 * `GET /hit/{命名空间}/{键}` 加一，`GET /get/...` 读当前值。
 * 读取由 tools/visit_stats.py 做，界面里不展示统计，免得像在自夸。
 *
 * 三条实现约束：
 *   1. 不许影响界面 —— 全程 try/catch，任何人（网络断了、被墙了、被拦了）
 *      都不能让首页白屏；
 *   2. 不用 <img> 之外的通道 —— 页面刚打开就被切走（PWA 从图标进、看一眼就退）
 *      的场景，fetch 的 Promise 会被丢弃，像素请求发出去就不管了，最可靠；
 *   3. GET 会被浏览器缓存，命中缓存就不计数 —— 所以每次都带一个随机参数。
 */

const NS = 'the-passenger'
const ENDPOINT = 'https://abacus.jasoncameron.dev'
const SEEN_KEY = 'tp.v1.seen'

/** ?stat_ns=xxx 只给验证用（同 ?mobile=1 / ?theme=dark 的路子）：打到临时命名空间，不脏真实数据 */
function namespace(): string {
  try {
    const raw = new URLSearchParams(location.search).get('stat_ns')
    if (raw && /^[a-z0-9-]{3,32}$/.test(raw)) return raw
  } catch {
    /* location 取不到就用默认 */
  }
  return NS
}

function enabled(): boolean {
  if (import.meta.env.DEV) return false
  // 浏览器给了「不跟踪」就是用户的意愿，统计不该绕过去
  return navigator.doNotTrack !== '1'
}

function hit(key: string): void {
  if (!enabled()) return
  try {
    const img = new Image()
    img.referrerPolicy = 'no-referrer'
    const rnd = Math.random().toString(36).slice(2, 7)
    img.src = `${ENDPOINT}/hit/${namespace()}/${key}?_=${Date.now().toString(36)}${rnd}`
  } catch {
    /* 统计失败不影响使用 */
  }
}

const pad = (n: number): string => String(n).padStart(2, '0')

/** 日键：按本地时区算，跨时区看的是「这台设备上的今天」 */
function dayKey(d = new Date()): string {
  return `d-${d.getFullYear()}${pad(d.getMonth() + 1)}${pad(d.getDate())}`
}

function isNativeApp(): boolean {
  try {
    return Boolean((globalThis as unknown as { Capacitor?: { isNativePlatform?: () => boolean } })
      .Capacitor?.isNativePlatform?.())
  } catch {
    return false
  }
}

function isStandalone(): boolean {
  return (
    window.matchMedia('(display-mode: standalone)').matches ||
    (navigator as unknown as { standalone?: boolean }).standalone === true
  )
}

/**
 * 启动时记一笔。三件互不重叠的事：
 *   launch / launch-app / launch-desktop —— 谁在打开它（网页、装了 APK、桌面端）
 *   d-YYYYMMDD                          —— 当日活跃（不用存设备 id 也能画出曲线）
 *   newdevice                           —— 首次在这台设备上打开（本地记号，清缓存会重复计）
 *   standalone                          —— 从主屏幕图标启动，说明「加桌面」这一步真的做了
 */
export function initAnalytics(): void {
  if (!enabled()) return
  const desktop = import.meta.env.VITE_STATIC !== '1'
  if (desktop) hit('launch-desktop')
  else if (isNativeApp()) hit('launch-app')
  else hit('launch')

  hit(dayKey())

  if (!desktop && isStandalone()) hit('standalone')

  try {
    if (!localStorage.getItem(SEEN_KEY)) {
      localStorage.setItem(SEEN_KEY, dayKey().slice(2))
      hit('newdevice')
    }
  } catch {
    /* 无痕模式里 localStorage 会抛，首装计数漏一个无所谓 */
  }
}

/** 查询成功才记：失败重试不该算成一次使用 */
export function trackSearch(): void {
  hit('search')
}

/** 切外观时记：能看出深色到底有没有人在用，也是唯一需要跟用户的偏好沾边的指标 */
export function trackTheme(mode: string): void {
  hit(`theme-${mode}`)
}

/**
 * 城市计数器的键：`city-` + 城市简称的 UTF-8 十六进制（如 深圳 → city-e6b7b1e59cb3）。
 *
 * 不能用 encodeURIComponent：Abacus 的键只接受 `^[A-Za-z0-9_\-.]{3,64}$`，
 * 百分号编码会直接 400。十六进制只用 0-9a-f，且与 tools/visit_stats.py /
 * backend/scripts/build_queue.py 的 heat_key 口径逐字节一致。
 */
export function cityKey(city: string): string {
  // 统一成简称口径（桌面结果 query.origin 是「深圳市」，静态包清单是「深圳」）
  const name = (city || '').trim().replace(/市$/, '')
  if (!name) return ''
  let hex = ''
  for (const b of new TextEncoder().encode(name)) hex += b.toString(16).padStart(2, '0')
  return `city-${hex}`
}

/**
 * 查询成功时按出发城市记一笔（匿名计数：一个城市一个计数器，不认人、不存设备 id）。
 * 用途：后台覆盖调度 `build_queue.py --by sla` 读取它，按真实查询热度调整 SLA 分层。
 */
export function trackCity(city: string): void {
  const key = cityKey(city)
  if (key) hit(key)
}
