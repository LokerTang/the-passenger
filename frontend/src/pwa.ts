/**
 * PWA 的两个小动作：注册 Service Worker、给 iPhone 用户一次「加到主屏幕」的提示。
 *
 * 只在生产构建里做。开发时注册 SW 会把热更新挡住（改了代码页面还是旧的），
 * 这是本地开发最费时的坑之一。
 */

const TIP_KEY = 'tp.v1.pwaTip'
const VERSION = typeof __APP_VERSION__ !== 'undefined' ? __APP_VERSION__ : 'dev'

function isStandalone(): boolean {
  return (
    window.matchMedia('(display-mode: standalone)').matches ||
    // iOS 的私有属性：从主屏幕启动时为 true
    (navigator as unknown as { standalone?: boolean }).standalone === true
  )
}

function isIOS(): boolean {
  const ua = navigator.userAgent
  return /iPhone|iPad|iPod/.test(ua) || (ua.includes('Macintosh') && 'ontouchend' in document)
}

function makeBar(kind: 'new' | 'ios'): HTMLDivElement {
  const bar = document.createElement('div')
  bar.className = `pwa-bar pwa-bar-${kind}`
  return bar
}

/** 新版本：SW 换过之后给一条「刷新」提示，别让用户整天看着旧界面 */
function showUpdateBar(onReload: () => void): void {
  const bar = makeBar('new')
  const text = document.createElement('span')
  text.className = 'pwa-text'
  text.textContent = '有新版本'
  const btn = document.createElement('button')
  btn.className = 'pwa-act'
  btn.textContent = '刷新'
  btn.addEventListener('click', onReload)
  bar.append(text, btn)
  document.body.appendChild(bar)
}

/**
 * iOS 必须手动「分享 → 添加到主屏幕」，浏览器不会给安装提示。
 * 只在没装过、且用户没关过这条提示时出现一次。
 */
function showInstallTip(): void {
  if (localStorage.getItem(TIP_KEY) === 'off') return
  const bar = makeBar('ios')
  const text = document.createElement('span')
  text.className = 'pwa-text'
  text.innerHTML =
    '点 Safari 底部的 <b>分享</b> ↑ → <b>添加到主屏幕</b>，下次就能像 App 一样打开'
  const close = document.createElement('button')
  close.className = 'pwa-close'
  close.setAttribute('aria-label', '不再提示')
  close.textContent = '✕'
  const dismiss = () => {
    bar.remove()
    try {
      localStorage.setItem(TIP_KEY, 'off')
    } catch {
      /* 隐私模式：只关这一次 */
    }
  }
  close.addEventListener('click', dismiss)
  bar.append(text, close)
  document.body.appendChild(bar)
}

function registerSw(): void {
  if (!('serviceWorker' in navigator)) return
  navigator.serviceWorker
    .register(`/sw.js?v=${encodeURIComponent(VERSION)}`)
    .then((reg) => {
      // 已经有页面在被旧 SW 控制，说明这不是首次安装 —— 那么 controllerchange
      // 就意味着「换了一版」，才值得弹提示
      const hadController = !!navigator.serviceWorker.controller
      if (!hadController) return
      let asked = false
      navigator.serviceWorker.addEventListener('controllerchange', () => {
        if (asked) return
        asked = true
        showUpdateBar(() => window.location.reload())
      })
      reg.update().catch(() => {})
    })
    .catch(() => {
      /* 注册失败不影响主流程：没有 SW 也能用，只是断网打不开 */
    })
}

function isNativeApp(): boolean {
  try {
    const cap = (globalThis as unknown as { Capacitor?: { isNativePlatform?: () => boolean } }).Capacitor
    return !!cap?.isNativePlatform?.()
  } catch {
    return false
  }
}

export function initPwa(): void {
  // 只有「网页 PWA（静态构建）」需要 SW 与加到主屏幕提示：
  //   · 桌面端（pywebview）也走生产构建，但它的 /api GET 会被 SW 的 cache-first
  //     劫持 —— 设置、天气、更新进度全部读旧值（实测 SW 确实接管了桌面窗口）；
  //   · APK 资源本来就在本地，SW 只会多一层陈旧缓存（升级后先吐旧 static-data）。
  if (!import.meta.env.PROD) return
  if (import.meta.env.VITE_STATIC !== '1') return
  if (isNativeApp()) return
  if (isIOS() && !isStandalone()) showInstallTip()
  registerSw()
}
