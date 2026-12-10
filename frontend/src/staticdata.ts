/**
 * 静态只读数据源（移动端 APK 用）。
 *
 * 数据有两层，读取时**上层优先**：
 *   1. IndexedDB —— 用户在「数据更新」里拉下来的新包（见 dataUpdate.ts）
 *   2. 内置 assets/public/static-data —— APK 自带的兜底数据，永远可读
 *
 * 无论来自哪一层，返回结构都与后端 /api/reach 一致，上层逻辑无需分叉。
 */

import { KEY_INDEX, cityKey, kvGet } from './dataStore'

export interface StaticCityEntry {
  city: string
  hours: number[]
  points: number
  center: [number, number] | null
}

export interface StaticIndex {
  generated_at: string
  /** 形如 202612101106，用于和远端清单比新旧 */
  data_version?: string
  note?: string
  cities: StaticCityEntry[]
}

const BASE = 'static-data'

// 内存缓存：一次会话内不重复读同一个文件（更新完成后由 resetStaticCache 清掉）
let indexCache: StaticIndex | null = null
const cityCache = new Map<string, any>()

/** 数据更新 / 恢复内置之后必须调用，否则界面还在用旧数据 */
export function resetStaticCache(): void {
  indexCache = null
  cityCache.clear()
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

/** 先看覆盖层，再回落内置文件 */
async function readData(key: string, assetPath: string): Promise<string | null> {
  const local = await kvGet(key)
  if (local) return local
  return readAsset(assetPath)
}

export async function loadStaticIndex(): Promise<StaticIndex> {
  if (indexCache) return indexCache
  const text = await readData(KEY_INDEX, 'index.json')
  if (!text) throw new Error('静态数据缺失（index.json）')
  indexCache = JSON.parse(text) as StaticIndex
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

/** 把静态数据拼成与后端一致的 result 结构 */
export async function loadStaticResult(
  entry: StaticCityEntry,
  hours: number,
): Promise<any> {
  let all = cityCache.get(entry.city)
  if (!all) {
    const text = await readData(cityKey(entry.city), `${entry.city}.json`)
    if (!text) throw new Error('静态数据缺失（城市文件）')
    all = JSON.parse(text)
    cityCache.set(entry.city, all)
  }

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
      train_types: ['G', 'D', 'C'],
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
    isochrones: [],
  }
}
