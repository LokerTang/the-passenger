/**
 * 静态只读数据源（移动端 APK 用）。
 *
 * 移动端没有后端、不联网，直接读打包进 APK 的 /static-data：
 *   index.json          —— 城市清单（含中心坐标、可用档位）
 *   <city>.json         —— 该城各档位的可达结果
 *
 * 返回结构与后端 /api/reach 的结果保持一致，前端其余逻辑无需分叉。
 */

export interface StaticCityEntry {
  city: string
  hours: number[]
  points: number
  center: [number, number] | null
}

export interface StaticIndex {
  generated_at: string
  note?: string
  cities: StaticCityEntry[]
}

const BASE = 'static-data'

export async function loadStaticIndex(): Promise<StaticIndex> {
  const r = await fetch(`${BASE}/index.json`, { cache: 'force-cache' })
  if (!r.ok) throw new Error('静态数据缺失（index.json）')
  return (await r.json()) as StaticIndex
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
  const r = await fetch(`${BASE}/${entry.city}.json`, { cache: 'force-cache' })
  if (!r.ok) throw new Error('静态数据缺失（城市文件）')
  const all = await r.json()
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
