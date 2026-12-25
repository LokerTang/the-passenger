/**
 * Android 原生应用内更新：读取仓库根 version.json 里的 android 清单，
 * 由原生 AppUpdater 插件下载 APK、校验 sha256 并拉起系统安装器。
 *
 * 能力边界：
 *   · 只在原生 APK（Capacitor.isNativePlatform()）里出现入口；
 *   · 普通 Android 应用没有静默安装权限，下载后可校验并在应用内直接唤起系统
 *     安装器，但最后一步「安装」必须由用户点一下确认；
 *   · 首次安装未知来源应用时，需要用户去系统设置里允许本应用的「安装未知应用」。
 *
 * 清单来源与桌面端一致（Gitee raw 主源，jsDelivr / GitHub raw 兜底），
 * 原生走 CapacitorHttp 绕开 CORS 并设置超时。
 */
import { CapacitorHttp, registerPlugin, type PluginListenerHandle } from '@capacitor/core'
import { isNativeApp } from './platform'

export const VERSION_URL = 'https://gitee.com/loker2077/the-passenger/raw/main/version.json'
export const VERSION_MIRROR_URLS = [
  'https://cdn.jsdelivr.net/gh/LokerTang/the-passenger@main/version.json',
  'https://raw.githubusercontent.com/LokerTang/the-passenger/main/version.json',
]

export interface AndroidPackage {
  version?: string
  version_code: number
  name: string
  url: string
  size?: number
  sha256?: string
  mirrors?: string[]
}

export interface VersionManifest {
  version: string
  released_at?: string
  notes?: string[] | string
  page?: string
  page_mirrors?: string[]
  package?: {
    name?: string
    url?: string
    size?: number
    sha256?: string
    mirrors?: string[]
  }
  android?: AndroidPackage | null
}

export interface InstalledAppInfo {
  versionName: string
  versionCode: number
}

export interface AppUpdateState {
  ok: boolean
  currentVersion: string
  currentCode: number
  latest: string
  latestCode: number
  hasUpdate: boolean
  apk: AndroidPackage | null
  notes: string[]
  page: string
  error?: string
}

export interface AppUpdaterPlugin {
  getInfo(): Promise<InstalledAppInfo>
  canInstall(): Promise<{ allowed: boolean }>
  openInstallPermissionSettings(): Promise<void>
  downloadAndInstall(options: {
    urls: string[]
    sha256?: string
    fileName: string
  }): Promise<{
    status: 'installing' | 'need_permission' | 'failed'
    error?: string
    path?: string
  }>
  addListener(
    eventName: 'downloadProgress',
    listener: (data: { loaded: number; total: number }) => void,
  ): Promise<PluginListenerHandle>
}

export const AppUpdater = registerPlugin<AppUpdaterPlugin>('AppUpdater')

/** 原生清单源：Gitee raw 优先，CDN / GitHub raw 兜底 */
export function versionSources(_native = true): string[] {
  return [VERSION_URL, ...VERSION_MIRROR_URLS]
}

/** Android 安装包下载源：Gitee 主源在前，GitHub 镜像依次在后（去重、过滤空值） */
export function androidPackageSources(apk: Pick<AndroidPackage, 'url' | 'mirrors'>): string[] {
  const out: string[] = []
  for (const u of [apk.url, ...(apk.mirrors || [])]) {
    if (typeof u === 'string' && u && !out.includes(u)) out.push(u)
  }
  return out
}

/** 语义化版本拆分：0.7.0 → [0, 7, 0] */
export function parseVersion(v: string | undefined | null): number[] {
  return String(v || '')
    .trim()
    .replace(/^v/i, '')
    .split('.')
    .map((x) => parseInt(x, 10) || 0)
}

/** a > b 返回正数，相等 0，a < b 负数 */
export function compareVersions(a: string, b: string): number {
  const pa = parseVersion(a)
  const pb = parseVersion(b)
  for (let i = 0; i < Math.max(pa.length, pb.length, 3); i += 1) {
    const x = pa[i] || 0
    const y = pb[i] || 0
    if (x !== y) return x - y
  }
  return 0
}

/** 与 gradle / 契约测试一致的 versionCode：major*10000 + minor*100 + patch*10 */
export function versionCodeOf(version: string): number {
  const [major = 0, minor = 0, patch = 0] = parseVersion(version)
  return major * 10000 + minor * 100 + patch * 10
}

function normalizeNotes(notes: VersionManifest['notes']): string[] {
  const clean = (s: string) => s.replace(/^[-*]\s*/, '').trim()
  if (Array.isArray(notes)) return notes.map((x) => clean(String(x))).filter(Boolean)
  if (typeof notes === 'string') {
    return notes
      .split('\n')
      .map(clean)
      .filter(Boolean)
  }
  return []
}

/** 根据「本机已装版本 + 远端 version.json」判断是否有更新 */
export function evaluateAppUpdate(installed: InstalledAppInfo, manifest: VersionManifest): AppUpdateState {
  const currentVersion = installed.versionName || '0.0.0'
  const currentCode = Number(installed.versionCode) || versionCodeOf(currentVersion)
  const android = manifest.android || null
  const latest = android?.version || manifest.version || ''
  const latestCode = Number(android?.version_code) || versionCodeOf(latest)
  const base: AppUpdateState = {
    ok: true,
    currentVersion,
    currentCode,
    latest,
    latestCode,
    hasUpdate: false,
    apk: null,
    notes: normalizeNotes(manifest.notes),
    page: manifest.page || '',
  }
  if (!android || !android.url) {
    return { ...base, ok: false, error: '更新清单缺少 Android 安装包信息' }
  }
  if (!latest) {
    return { ...base, ok: false, error: '更新清单缺少版本号' }
  }
  const newer =
    latestCode > currentCode ||
    (latestCode === currentCode && compareVersions(latest, currentVersion) > 0)
  return { ...base, hasUpdate: newer, apk: newer ? android : null }
}

async function httpGetText(url: string): Promise<string> {
  if (isNativeApp()) {
    const res = await CapacitorHttp.get({
      url,
      responseType: 'text',
      connectTimeout: 6000,
      readTimeout: 8000,
      headers: { 'Cache-Control': 'no-cache' },
    })
    if (res.status < 200 || res.status >= 300) throw new Error(`HTTP ${res.status}`)
    return typeof res.data === 'string' ? res.data : JSON.stringify(res.data)
  }
  const r = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(8000) })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return await r.text()
}

/**
 * 并行读取清单并取版本最高的一份：某个镜像滞后时不会被它拖住或误报最新。
 */
export async function fetchVersionManifest(
  urls: string[] = versionSources(true),
): Promise<VersionManifest> {
  const settled = await Promise.allSettled(
    urls.map(async (url) => {
      const text = await httpGetText(url)
      const data = JSON.parse(text) as VersionManifest
      if (!data || typeof data.version !== 'string' || !data.version.trim()) {
        throw new Error('更新清单格式不对')
      }
      return data
    }),
  )
  const valid = settled
    .filter((r): r is PromiseFulfilledResult<VersionManifest> => r.status === 'fulfilled')
    .map((r) => r.value)
  if (!valid.length) {
    const firstErr = settled.find((r) => r.status === 'rejected') as PromiseRejectedResult | undefined
    const reason = firstErr?.reason
    throw new Error(reason instanceof Error ? reason.message : '读取更新清单失败')
  }
  valid.sort((a, b) => compareVersions(a.version, b.version))
  return valid[valid.length - 1]
}

/** 读取本机实际安装的版本（插件不可用时回退构建时注入的版本） */
export async function getInstalledAppInfo(): Promise<InstalledAppInfo> {
  try {
    const info = await AppUpdater.getInfo()
    const name = info?.versionName || __APP_VERSION__
    return {
      versionName: name,
      versionCode: Number(info?.versionCode) || versionCodeOf(name),
    }
  } catch {
    return { versionName: __APP_VERSION__, versionCode: versionCodeOf(__APP_VERSION__) }
  }
}

/** 检查 Android 应用更新（本机版本 + 远端清单 → 是否有新版） */
export async function checkAppUpdate(): Promise<AppUpdateState> {
  const installed = await getInstalledAppInfo()
  try {
    const manifest = await fetchVersionManifest(versionSources(isNativeApp()))
    return evaluateAppUpdate(installed, manifest)
  } catch (e: any) {
    const empty: VersionManifest = { version: '' }
    const state = evaluateAppUpdate(installed, empty)
    return { ...state, ok: false, error: e?.message || '检查应用更新失败' }
  }
}
