/**
 * 移动端「数据更新」：从 Gitee 拉新的静态数据包，覆盖内置的只读数据。
 *
 * 这里只搬数据、不抓 12306 —— 抓取与聚合仍然在桌面端离线跑完，再把结果打包上传。
 * 所以移动端仍然是「不联网查询」，只是多了一个「换一份更新的冷数据」的入口。
 *
 * 两个通道（实测行为不同，不能混用）：
 *   manifest —— git raw，几百字节。raw 落地域 raw.giteeusercontent.com **没有**
 *               Access-Control-Allow-Origin，WebView 里 fetch 会被 CORS 拦掉，
 *               必须走 CapacitorHttp（原生 OkHttp）绕开浏览器同源检查。
 *   bundle   —— Release 附件，落地域 foruda.gitee.com 带 ACAO:*，但同样走原生，
 *               免得依赖 302 跳转在 WebView 里的行为差异。
 *
 * 完整性用字节级 sha256：拿 arraybuffer 而不是 text，避免 Capacitor 对
 * application/json 自动 JSON.parse 再序列化导致字节变化、校验永远不过。
 */

import { CapacitorHttp } from '@capacitor/core'
import { isNativeApp } from './platform'
import { KEY_INDEX, KEY_MANIFEST, KEY_STATE, cityKey, kvClear, kvGet, kvSetMany } from './dataStore'
import { resetStaticCache } from './staticdata'

/** 清单地址：git raw 固定路径，主分支更新即生效（APK 用，走原生 HTTP 不受 CORS 限制） */
export const MANIFEST_URL =
  'https://gitee.com/loker2077/the-passenger/raw/main/mobile-data/manifest.json'

/**
 * 网页（PWA）里先读同域那一份 —— 构建时由 vite.config.ts 打进 dist。
 *
 * 原因：gitee 的 raw 清单响应只有 Allow-Credentials/Methods/Headers，**没有
 * Access-Control-Allow-Origin**，浏览器 fetch 会被 CORS 拦掉；而 Release 附件那台
 * foruda.gitee.com 是 ACAO:*，所以「下载包」本身没问题，卡住的是「读清单」。
 */
export const LOCAL_MANIFEST_URL = 'mobile-data/manifest.json'

/**
 * 清单来源按平台拆开：
 *   · 原生 APK：只读 Gitee raw（CapacitorHttp 走原生网络，不受 CORS 限制）。
 *     以前把同域相对地址排在第一位，本地 asset 里那份构建时烤进去的旧清单
 *     永远「读取成功」，APK 实际永远发现不了新数据包。
 *   · 网页 PWA：只有同域那份可用（Gitee raw 无 ACAO）；当前网页版不开放
 *     自助更新数据，入口已隐藏，新数据随应用重新部署下发。
 */
export function manifestSources(native: boolean): string[] {
  return native ? [MANIFEST_URL] : [LOCAL_MANIFEST_URL]
}

async function httpGetTextFirst(urls: string[]): Promise<string> {
  let lastErr: unknown = null
  for (const url of urls) {
    try {
      return await httpGetText(url)
    } catch (e) {
      lastErr = e
    }
  }
  throw lastErr instanceof Error ? lastErr : new Error('清单读取失败')
}

/** 当前客户端认识的包结构版本；服务端 schema 不一致就拒收 */
export const SUPPORTED_SCHEMA = 3

const CHECK_INTERVAL_MS = 7 * 24 * 3600 * 1000
const CHECKED_AT_KEY = 'tp.dataCheckedAt'
const DETAIL_PAGE = 'https://gitee.com/loker2077/the-passenger/releases'

export interface DataManifest {
  schema: number
  data_version: string
  generated_at: string
  city_count: number
  points: number
  bundle_url: string
  sha256: string
  size: number
  min_app_version?: string
  notes?: string
}

export interface LocalDataInfo {
  data_version: string
  generated_at: string
  city_count: number
  points: number
  /** remote = 用户装过更新数据；builtin = 包里自带 */
  source: 'remote' | 'builtin'
}

export interface CheckResult {
  current: LocalDataInfo | null
  remote: DataManifest | null
  hasUpdate: boolean
  /** 被 7 天节流跳过 */
  skipped?: boolean
  error?: string
}

// ------------------------------------------------------------------ //
// HTTP：原生优先
// ------------------------------------------------------------------ //
async function httpGetText(url: string): Promise<string> {
  if (isNativeApp()) {
    const res = await CapacitorHttp.get({
      url,
      responseType: 'text',
      connectTimeout: 15000,
      readTimeout: 60000,
      headers: { 'Cache-Control': 'no-cache' },
    })
    if (res.status < 200 || res.status >= 300) throw new Error(`HTTP ${res.status}`)
    // Capacitor 对 application/json 会自动解析成对象，这里统一还原成文本
    return typeof res.data === 'string' ? res.data : JSON.stringify(res.data)
  }
  const r = await fetch(url, { cache: 'no-store' })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return r.text()
}

function base64ToBytes(b64: string): Uint8Array {
  const bin = atob(b64)
  const out = new Uint8Array(bin.length)
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i)
  return out
}

async function httpGetBytes(url: string): Promise<Uint8Array> {
  if (isNativeApp()) {
    const res = await CapacitorHttp.get({
      url,
      responseType: 'arraybuffer',
      connectTimeout: 15000,
      readTimeout: 180000,
      headers: { 'Cache-Control': 'no-cache' },
    })
    if (res.status < 200 || res.status >= 300) throw new Error(`HTTP ${res.status}`)
    const d: any = res.data
    if (typeof d === 'string') return base64ToBytes(d)
    if (Array.isArray(d)) return Uint8Array.from(d)
    throw new Error('下载内容为空')
  }
  const r = await fetch(url, { cache: 'no-store' })
  if (!r.ok) throw new Error(`HTTP ${r.status}`)
  return new Uint8Array(await r.arrayBuffer())
}

async function sha256Hex(bytes: Uint8Array): Promise<string> {
  const buf = await crypto.subtle.digest('SHA-256', bytes)
  return Array.from(new Uint8Array(buf))
    .map((b) => b.toString(16).padStart(2, '0'))
    .join('')
}

// ------------------------------------------------------------------ //
// 版本
// ------------------------------------------------------------------ //
/** 把 "2026-12-10 11:06" 归一成 "202612101106"，便于字符串比较 */
function normalizeVersion(v: string | undefined | null): string {
  if (!v) return ''
  const digits = String(v).replace(/\D/g, '')
  return digits
}

function versionGt(a: string, b: string): boolean {
  const na = normalizeVersion(a)
  const nb = normalizeVersion(b)
  if (!na) return false
  if (!nb) return true
  return na > nb
}

/** 语义化比较 0.3.1 vs 0.4.0 */
function appVersionGte(current: string, min: string): boolean {
  const pa = current.split('.').map((x) => parseInt(x, 10) || 0)
  const pb = min.split('.').map((x) => parseInt(x, 10) || 0)
  for (let i = 0; i < Math.max(pa.length, pb.length); i += 1) {
    const a = pa[i] || 0
    const b = pb[i] || 0
    if (a > b) return true
    if (a < b) return false
  }
  return true
}

// ------------------------------------------------------------------ //
// 本地状态
// ------------------------------------------------------------------ //
interface LocalState extends LocalDataInfo {
  installed_at?: number
  checked_at?: number
}

async function readLocalState(): Promise<LocalState | null> {
  const raw = await kvGet(KEY_STATE)
  if (!raw) return null
  try {
    const v = JSON.parse(raw) as LocalState
    return v && v.data_version ? v : null
  } catch {
    return null
  }
}

/**
 * 当前生效的数据信息：谁版本新用谁。
 *
 * 不能简单地「装过更新就用更新」：应用升级后内置数据往往比用户上次下载的包新，
 * 再按旧包走会让界面读到旧结构（少字段、少城市）。
 */
export async function currentDataInfo(): Promise<LocalDataInfo | null> {
  let builtin: LocalDataInfo | null = null
  try {
    const r = await fetch('static-data/index.json', { cache: 'force-cache' })
    if (r.ok) {
      const idx = await r.json()
      const cities = idx.cities || []
      builtin = {
        data_version: normalizeVersion(idx.data_version) || normalizeVersion(idx.generated_at),
        generated_at: idx.generated_at || '',
        city_count: cities.length,
        points: cities.reduce((n: number, c: any) => n + (c.points || 0), 0),
        source: 'builtin',
      }
    }
  } catch {
    builtin = null
  }

  const state = await readLocalState()
  if (state && state.source === 'remote') {
    const newerThanBuiltin =
      !builtin || normalizeVersion(state.data_version) > normalizeVersion(builtin.data_version)
    if (newerThanBuiltin) return state
  }
  return builtin
}

function lastCheckedAt(): number {
  try {
    return parseInt(localStorage.getItem(CHECKED_AT_KEY) || '0', 10) || 0
  } catch {
    return 0
  }
}

function markChecked(): void {
  try {
    localStorage.setItem(CHECKED_AT_KEY, String(Date.now()))
  } catch {
    /* 隐私模式下写不进去，退化成每次都检查，无害 */
  }
}

// ------------------------------------------------------------------ //
// 检查
// ------------------------------------------------------------------ //
export async function checkForUpdate(force = false): Promise<CheckResult> {
  const current = await currentDataInfo()
  if (!force && Date.now() - lastCheckedAt() < CHECK_INTERVAL_MS) {
    // 7 天节流期内不联网，但用上次检查成功的清单判断是否仍有更新 ——
    // 否则「有新数据」红点只在第一次检查出现，重启一次就消失。
    const cached = await kvGet(KEY_MANIFEST)
    if (cached) {
      try {
        const remote = JSON.parse(cached) as DataManifest
        if (
          remote?.schema === SUPPORTED_SCHEMA &&
          (!remote.min_app_version || appVersionGte(__APP_VERSION__, remote.min_app_version))
        ) {
          return {
            current,
            remote,
            hasUpdate: versionGt(remote.data_version, current?.data_version || ''),
            skipped: true,
          }
        }
      } catch {
        /* 坏缓存当没有 */
      }
    }
    return { current, remote: null, hasUpdate: false, skipped: true }
  }

  let remote: DataManifest
  try {
    const text = await httpGetTextFirst(manifestSources(isNativeApp()))
    remote = JSON.parse(text) as DataManifest
  } catch (e: any) {
    return { current, remote: null, hasUpdate: false, error: e?.message || '清单读取失败' }
  }

  if (!remote?.data_version || !remote?.bundle_url) {
    return { current, remote: null, hasUpdate: false, error: '清单格式不对' }
  }
  if (remote.schema !== SUPPORTED_SCHEMA) {
    return {
      current,
      remote,
      hasUpdate: false,
      error: `数据包格式版本 ${remote.schema} 与当前应用不兼容，请先更新应用`,
    }
  }
  if (remote.min_app_version && !appVersionGte(__APP_VERSION__, remote.min_app_version)) {
    return {
      current,
      remote,
      hasUpdate: false,
      error: `新数据需要应用 ${remote.min_app_version} 及以上，请先更新应用`,
    }
  }

  // 只有拿到一份结构合法的清单才算「检查过了」：不兼容的清单不占 7 天节流，
  // 用户升级应用后可立刻重新检查。
  markChecked()
  await kvSetMany({ [KEY_MANIFEST]: JSON.stringify(remote) })

  return {
    current,
    remote,
    hasUpdate: versionGt(remote.data_version, current?.data_version || ''),
  }
}

// ------------------------------------------------------------------ //
// 应用
// ------------------------------------------------------------------ //
export type Progress = { phase: 'download' | 'verify' | 'write'; done: number; total: number }

interface Bundle {
  schema: number
  data_version: string
  generated_at: string
  city_count: number
  points: number
  index: any
  cities: Record<string, any>
}

/**
 * 下载并应用一份数据包。
 *
 * 顺序刻意如此：先校验通过再写库，任何一步失败都不动现有数据，
 * 用户最坏的情况是「更新没成功，但仍能用旧数据」。
 */
export async function applyUpdate(
  manifest: DataManifest,
  onProgress?: (p: Progress) => void,
): Promise<void> {
  onProgress?.({ phase: 'download', done: 0, total: manifest.size || 0 })

  const bytes = await httpGetBytes(manifest.bundle_url)
  onProgress?.({ phase: 'download', done: bytes.length, total: bytes.length })

  onProgress?.({ phase: 'verify', done: 0, total: 1 })
  const digest = await sha256Hex(bytes)
  if (manifest.sha256 && digest !== manifest.sha256.toLowerCase()) {
    throw new Error('数据包校验失败（可能下载不完整），已保留原有数据')
  }

  const text = new TextDecoder('utf-8').decode(bytes)
  let bundle: Bundle
  try {
    bundle = JSON.parse(text) as Bundle
  } catch {
    throw new Error('数据包不是合法 JSON，已保留原有数据')
  }
  if (bundle.schema !== SUPPORTED_SCHEMA) throw new Error('数据包格式版本不匹配')
  if (!bundle.index?.cities?.length || !bundle.cities) throw new Error('数据包缺少城市数据')

  onProgress?.({ phase: 'write', done: 0, total: 2 })

  const entries: Record<string, string> = {
    [KEY_INDEX]: JSON.stringify(bundle.index),
    [KEY_MANIFEST]: JSON.stringify(manifest),
  }
  // 整包一份份塞进同一个事务，避免出现「一半新一半旧」
  for (const [name, payload] of Object.entries(bundle.cities)) {
    entries[cityKey(name)] = JSON.stringify(payload)
  }

  const state: LocalState = {
    data_version: normalizeVersion(manifest.data_version),
    generated_at: manifest.generated_at,
    city_count: bundle.index.cities.length,
    points: bundle.index.cities.reduce((n: number, c: any) => n + (c.points || 0), 0),
    source: 'remote',
    installed_at: Date.now(),
    checked_at: Date.now(),
  }
  // 状态和数据同事务落盘：两者不一致会出现「数据是新的、界面还说没更新」
  entries[KEY_STATE] = JSON.stringify(state)

  const ok = await kvSetMany(entries)
  if (!ok) throw new Error('写入本地数据失败（存储空间不足？）')

  onProgress?.({ phase: 'write', done: 2, total: 2 })
  resetStaticCache()
}

/** 删掉覆盖层，回到 APK 内置数据 */
export async function resetToBuiltin(): Promise<void> {
  await kvClear()
  resetStaticCache()
}

export const RELEASE_PAGE = DETAIL_PAGE
