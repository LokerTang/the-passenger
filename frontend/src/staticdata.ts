/**
 * 静态只读数据源（移动端 APK 用）。
 *
 * 数据有两层：
 *   builtin —— APK 自带 assets/public/static-data，永远可读
 *   remote  —— 用户在「数据更新」里拉下来的新包（见 dataUpdate.ts）
 *
 * **不是无条件「本地优先」**：如果应用升级带了更新的内置数据，而用户机器上还躺着
 * 上一次下载的旧包，按「本地优先」会读到旧结构（比如缺 province，分组全变「其他」）。
 * 所以这里比版本号，谁新用谁。
 *
 * 无论来自哪一层，返回结构都与后端 /api/reach 一致，上层逻辑无需分叉。
 */

import { KEY_INDEX, KEY_STATE, cityKey, kvGet } from './dataStore'
import { DEFAULT_TRAIN_TYPES } from './trainTypes'

export interface StaticCityEntry {
  city: string
  /** 省全称，如「广东省」；schema 3 起提供，老数据没有 */
  province?: string
  /** 全拼 shenzhen */
  pinyin?: string
  /** 首字母 sz */
  py_initials?: string
  hours: number[]
  points: number
  center: [number, number] | null
}

export interface StaticIndex {
  generated_at: string
  /** 形如 202612101535，用于和远端清单比新旧 */
  data_version?: string
  note?: string
  cities: StaticCityEntry[]
}

const BASE = 'static-data'

/** 当前生效的数据层，决定城市文件从 assets 还是 IndexedDB 取 */
let layer: 'builtin' | 'remote' = 'builtin'

// 内存缓存：一次会话内不重复读同一个文件（更新完成后由 resetStaticCache 清掉）
let indexCache: StaticIndex | null = null
const cityCache = new Map<string, any>()

/** 数据更新 / 恢复内置之后必须调用，否则界面还在用旧数据 */
export function resetStaticCache(): void {
  indexCache = null
  cityCache.clear()
  layer = 'builtin'
}

function normalizeVersion(v: string | undefined | null): string {
  if (!v) return ''
  return String(v).replace(/\D/g, '')
}

async function readAsset(path: string): Promise<string | null> {
  try {
    const r = await fetch(`${BASE}/${path}`, { cache: 'force-cache' })
    if (!r.ok) return null
    return await r.text()
  } catch {
    return null
  }
}

/** 覆盖层里装的版本号，只认用户主动更新过的那份 */
async function installedVersion(): Promise<string> {
  const raw = await kvGet(KEY_STATE)
  if (!raw) return ''
  try {
    const st = JSON.parse(raw)
    return st && st.source === 'remote' ? normalizeVersion(st.data_version) : ''
  } catch {
    return ''
  }
}

export async function loadStaticIndex(): Promise<StaticIndex> {
  if (indexCache) return indexCache

  const builtinText = await readAsset('index.json')
  const builtin: StaticIndex | null = builtinText ? JSON.parse(builtinText) : null
  const builtinVer = normalizeVersion(builtin?.data_version)

  const remoteVer = await installedVersion()
  if (remoteVer && remoteVer > builtinVer) {
    const localText = await kvGet(KEY_INDEX)
    if (localText) {
      indexCache = JSON.parse(localText) as StaticIndex
      layer = 'remote'
      return indexCache
    }
  }

  if (!builtin) throw new Error('静态数据缺失（index.json）')
  indexCache = builtin
  layer = 'builtin'
  return indexCache
}

/** 取某城最接近目标小时数的那一档（不插值，避免误导） */
export function pickHour(available: number[], wanted: number): number | null {
  if (!available.length) return null
  let best = available[0]
  for (const h of available) {
    if (Math.abs(h - wanted) < Math.abs(best - wanted)) best = h
  }
  return best
}

/** 取某城的完整原始静态文档（含 1–5 档；盲盒要在多档之间放宽时长） */
export async function loadStaticCityRaw(entry: StaticCityEntry): Promise<any> {
  let all = cityCache.get(entry.city)
  if (!all) {
    const text =
      layer === 'remote'
        ? (await kvGet(cityKey(entry.city))) || (await readAsset(`${entry.city}.json`))
        : await readAsset(`${entry.city}.json`)
    if (!text) throw new Error('静态数据缺失（城市文件）')
    all = JSON.parse(text)
    cityCache.set(entry.city, all)
  }
  return all
}

/** 把静态数据拼成与后端一致的 result 结构 */
export async function loadStaticResult(
  entry: StaticCityEntry,
  hours: number,
): Promise<any> {
  const all = await loadStaticCityRaw(entry)

  const hour = pickHour(entry.hours, hours)
  if (hour === null || !all[String(hour)]) throw new Error('这座城市暂无该时长档位的数据')
  const d = all[String(hour)]
  const minutes = hour * 60
  return {
    query: {
      origin: entry.city,
      origin_center: entry.center || [104, 35],
      origin_stations: [],
      max_minutes: minutes,
      date: '',
      train_types: [...DEFAULT_TRAIN_TYPES],
      fetched_at: '',
      reference_date: d.reference_date || null,
    },
    stats: {
      queried: 0,
      cache_hits: 0,
      stale_hits: 0,
      offline_miss: 0,
      errors: 0,
      empty: 0,
      foreign: 0,
      blocked: false,
      budget_exhausted: false,
      station_count: d.station_count ?? d.points?.length ?? 0,
      city_count: (d.groups || []).reduce((n: number, g: any) => n + (g.cities?.length || 0), 0),
      county_count: d.county_count ?? 0,
      reference_date: d.reference_date || null,
      cached: true,
    },
    groups: d.groups || [],
    points: d.points || [],
    transfers: d.transfers || [],
    isochrones: [],
  }
}
