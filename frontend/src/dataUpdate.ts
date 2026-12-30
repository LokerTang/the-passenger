/**
 * 移动端 / 网页 PWA「离线数据」：从远端拉新的静态数据包，覆盖内置的只读数据。
 *
 * 这里只搬数据、不抓 12306 —— 抓取与聚合仍然在桌面端离线跑完，再把结果打包上传。
 * 数据发布与发版从此解耦：APK 与网页 PWA 都能在应用内自助换一份更新的冷数据。
 *
 * 清单来源（多源并行，首个有效结果到达后再等一个很短的补看窗口，取 data_version 最大者）：
 *   · 网页 PWA：同域烘焙的 `mobile-data/manifest.json`（构建时复制，可能滞后）
 *              + Gitee 固定 Release 附件 `data-manifest/manifest.json`（foruda 带 ACAO:*，
 *                国内可读；Gitee raw 没有 Access-Control-Allow-Origin，浏览器读不了）
 *              + jsDelivr / GitHub raw 兜底。
 *   · 原生 APK：Gitee raw（国内直连，作为主源）→ Gitee CORS 附件 → jsDelivr → GitHub raw
 *              （走 CapacitorHttp 绕开 CORS）。
 * 数据包本体：Gitee Release 附件为主（`bundle_url`），GitHub 附件为备（`bundle_mirrors`）；
 * 任一源下载失败或 sha256 不对就换下一个源。
 *
 * 完整性用字节级 sha256：拿 arraybuffer 而不是 text，避免 Capacitor 对
 * application/json 自动 JSON.parse 再序列化导致字节变化、校验永远不过。
 */

import { CapacitorHttp } from '@capacitor/core'
import { isNativeApp } from './platform'
import { KEY_INDEX, KEY_MANIFEST, KEY_STATE, cityKey, kvClear, kvGet, kvSetMany } from './dataStore'
import { resetStaticCache } from './staticdata'

/** 清单地址：Gitee raw（原生主源，国内可达，无 CORS 限制） */
export const MANIFEST_URL =
  'https://gitee.com/loker2077/the-passenger/raw/main/mobile-data/manifest.json'

/** Gitee 固定 Release 附件：带 `Access-Control-Allow-Origin: *`，网页 PWA 与原生都可读 */
export const GITEE_CORS_MANIFEST_URL =
  'https://gitee.com/loker2077/the-passenger/releases/download/data-manifest/manifest.json'

/** jsDelivr 仓库镜像：带 CORS 头、国内通常可达；推送 manifest 后稍等即生效 */
export const CDN_MANIFEST_URL =
  'https://cdn.jsdelivr.net/gh/LokerTang/the-passenger@main/mobile-data/manifest.json'

/** GitHub raw：带 CORS 头（国内网络可能不稳，作为兜底） */
export const GITHUB_MANIFEST_URL =
  'https://raw.githubusercontent.com/LokerTang/the-passenger/main/mobile-data/manifest.json'

/**
 * 网页（PWA）先读同域那一份 —— 构建时由 vite.config.ts 打进 dist。
 * 它是应用当前版本的快照，可能落后于仓库最新；多源取最新版时由其它源补上。
 */
export const LOCAL_MANIFEST_URL = 'mobile-data/manifest.json'

/**
 * 清单来源按平台拆开：
 *   · 原生 APK：Gitee raw 优先 → Gitee CORS 附件 → jsDelivr → GitHub raw 兜底；
 *   · 网页 PWA：同域清单 + Gitee CORS 附件 + jsDelivr + GitHub raw。
 * 多个来源并行读取，取 data_version 最大的那份（不是「第一个成功」）：
 * 否则某个镜像滞后时会一直返回旧版本，更新永远发现不了。
 */
export function manifestSources(native: boolean): string[] {
  return native
    ? [MANIFEST_URL, GITEE_CORS_MANIFEST_URL, CDN_MANIFEST_URL, GITHUB_MANIFEST_URL]
    : [LOCAL_MANIFEST_URL, GITEE_CORS_MANIFEST_URL, CDN_MANIFEST_URL, GITHUB_MANIFEST_URL]
}

/**
 * 首个「远端」有效清单到达后最多再等这么久，看其它远端有没有更新的版本。
 * 避免 GitHub raw 在受限网络里挂起时把整个检查拖到超时；同域内置清单可能滞后，
 * 只有内置清单成功时不能马上返回，要等远端源（Gitee CORS / CDN）一个等待窗口。
 */
const MANIFEST_GRACE_MS = 700
const LOCAL_ONLY_WAIT_MS = 2500

/** 并行取清单选最新；远端首个有效结果到达后只补看 MANIFEST_GRACE_MS，不无限等慢源 */
async function fetchBestManifest(urls: string[]): Promise<DataManifest> {
  return new Promise<DataManifest>((resolve, reject) => {
    const valid: Array<{ url: string; m: DataManifest }> = []
    let settled = 0
    let firstError: unknown = null
    let grace: ReturnType<typeof setTimeout> | null = null
    let localWait: ReturnType<typeof setTimeout> | null = null
    let overall: ReturnType<typeof setTimeout> | null = null
    let done = false

    const finish = () => {
      if (done) return
      done = true
      if (grace) clearTimeout(grace)
      if (localWait) clearTimeout(localWait)
      if (overall) clearTimeout(overall)
      if (!valid.length) {
        const msg =
          firstError instanceof Error ? firstError.message : '清单读取失败（所有来源均不可达）'
        reject(new Error(msg))
        return
      }
      valid.sort((a, b) => {
        const na = normalizeVersion(a.m.data_version)
        const nb = normalizeVersion(b.m.data_version)
        if (na !== nb) return na < nb ? -1 : 1
        // 同版本时优先保留带 CORS 下载源的那份：CDN 可能还缓存着旧清单
        // （数据版本相同但 bundle_mirrors 里还没有 Gitee API 地址）
        return corsMirrorCount(a.m) - corsMirrorCount(b.m)
      })
      resolve(valid[valid.length - 1].m)
    }

    if (!urls.length) {
      finish()
      return
    }
    // 兜底：所有源都挂起时也要在有限时间内给出结果，不能一直转圈
    overall = setTimeout(finish, 8000)
    for (const url of urls) {
      const isLocal = url === LOCAL_MANIFEST_URL
      httpGetText(url)
        .then((text) => {
          const m = JSON.parse(text) as DataManifest
          if (!m || typeof m.data_version !== 'string' || !m.data_version || !m.bundle_url) {
            throw new Error('清单格式不对')
          }
          valid.push({ url, m })
          if (!isLocal) {
            // 远端结果到手：给其它远端一个短补看窗口后返回（本地已成功过也不影响）
            if (!grace) {
              if (localWait) clearTimeout(localWait)
              grace = setTimeout(finish, MANIFEST_GRACE_MS)
            }
          } else if (!grace && !localWait) {
            // 只有可能滞后的同域内置清单成功：等远端源一个窗口，别直接当最新
            localWait = setTimeout(finish, LOCAL_ONLY_WAIT_MS)
          }
        })
        .catch((e) => {
          if (!firstError) firstError = e
        })
        .finally(() => {
          settled += 1
          if (settled === urls.length) finish()
        })
    }
  })
}

/** 当前客户端认识的包结构版本；服务端 schema 不一致就拒收 */
export const SUPPORTED_SCHEMA = 3

// 静默检查落到启动时（每 24 小时最多联网一次）：数据发布比发版频繁，
// 以前 7 天节流会让新数据包最多晚一周才被看到
const CHECK_INTERVAL_MS = 24 * 3600 * 1000
const CHECKED_AT_KEY = 'tp.dataCheckedAt'
const DETAIL_PAGE = 'https://gitee.com/loker2077/the-passenger/releases'

export interface DataManifest {
  schema: number
  data_version: string
  generated_at: string
  city_count: number
  points: number
  /** 主下载地址（Gitee 主源；老客户端只认这个字段） */
  bundle_url: string
  /** 备用下载地址（GitHub 镜像；新客户端失败/校验不过时依次尝试） */
  bundle_mirrors?: string[]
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
  let body: string
  if (isNativeApp()) {
    const res = await CapacitorHttp.get({
      url,
      responseType: 'text',
      connectTimeout: 6000,
      readTimeout: 8000,
      headers: { 'Cache-Control': 'no-cache' },
    })
    if (res.status < 200 || res.status >= 300) throw new Error(`HTTP ${res.status}`)
    // Capacitor 对 application/json 会自动解析成对象，这里统一还原成文本
    body = typeof res.data === 'string' ? res.data : JSON.stringify(res.data)
  } else {
    const r = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(8000) })
    if (!r.ok) throw new Error(`HTTP ${r.status}`)
    body = await r.text()
  }
  return body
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
  const r = await fetch(url, { cache: 'no-store', signal: AbortSignal.timeout(90000) })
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
    remote = await fetchBestManifest(manifestSources(isNativeApp()))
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

/** 数据包下载地址：主源在前，镜像依次在后（去重、过滤空值） */
export function bundleSources(manifest: Pick<DataManifest, 'bundle_url' | 'bundle_mirrors'>): string[] {
  const out: string[] = []
  for (const u of [manifest.bundle_url, ...(manifest.bundle_mirrors || [])]) {
    if (typeof u === 'string' && u && !out.includes(u)) out.push(u)
  }
  return out
}

/** 浏览器原生 fetch 能跨域读取的下载地址（Gitee API 附件下载、raw/jsDelivr） */
function isBrowserCorsFriendly(url: string): boolean {
  try {
    const u = new URL(url)
    if (u.hostname === 'gitee.com' && u.pathname.startsWith('/api/v5/')) return true
    if (u.hostname === 'raw.githubusercontent.com') return true
    if (u.hostname === 'cdn.jsdelivr.net') return true
    return false
  } catch {
    return false
  }
}

/**
 * 调整下载源顺序：浏览器 PWA 把带 CORS 的源提前（普通 Release 附件跳转链没有
 * CORS 头，浏览器 fetch 会直接失败）；原生 APK 不受 CORS 限制，保持原顺序。
 */
function corsMirrorCount(m: Pick<DataManifest, 'bundle_mirrors'>): number {
  return (m.bundle_mirrors || []).filter(
    (u) => typeof u === 'string' && isBrowserCorsFriendly(u),
  ).length
}

export function prioritizeBundleSources(urls: string[], native = false): string[] {
  if (native) return [...urls]
  const cors = urls.filter(isBrowserCorsFriendly)
  const rest = urls.filter((u) => !isBrowserCorsFriendly(u))
  return [...cors, ...rest]
}

/**
 * 下载并应用一份数据包。
 *
 * 顺序刻意如此：任一源下载后先校验 sha256，通过才写库；某源失败（网络/校验不过）
 * 换下一个镜像；全部失败时现有数据不动，用户最坏的情况是「更新没成功，但旧数据还能用」。
 */
export async function applyUpdate(
  manifest: DataManifest,
  onProgress?: (p: Progress) => void,
): Promise<void> {
  const urls = prioritizeBundleSources(bundleSources(manifest), isNativeApp())
  if (!urls.length) throw new Error('清单里没有下载地址')

  let bytes: Uint8Array | null = null
  const errors: string[] = []
  for (const url of urls) {
    try {
      onProgress?.({ phase: 'download', done: 0, total: manifest.size || 0 })
      const got = await httpGetBytes(url)
      onProgress?.({ phase: 'download', done: got.length, total: got.length })

      onProgress?.({ phase: 'verify', done: 0, total: 1 })
      const digest = await sha256Hex(got)
      if (manifest.sha256 && digest !== manifest.sha256.toLowerCase()) {
        throw new Error('数据包校验失败（可能下载不完整），已保留原有数据')
      }
      bytes = got
      break
    } catch (e: any) {
      errors.push(e?.message || String(e))
      // 单源失败继续尝试镜像；进度归零，让用户看到换源重试
      onProgress?.({ phase: 'download', done: 0, total: manifest.size || 0 })
    }
  }
  if (!bytes) {
    throw new Error(errors.join('；') || '数据包下载失败，已保留原有数据')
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
