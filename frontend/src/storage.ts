/**
 * 本地偏好存储：收藏、去过、上次查询。
 *
 * 全部走 localStorage——桌面版和移动端静态 APK 都能用，不需要后端。
 * 容错优先：隐私模式/配额满/历史脏数据都不应该让应用崩，读写失败一律降级为「没有」。
 */

const NS = 'tp.v1.'

function readJSON<T>(key: string, fallback: T): T {
  try {
    const raw = localStorage.getItem(NS + key)
    if (!raw) return fallback
    return JSON.parse(raw) as T
  } catch {
    return fallback
  }
}

function writeJSON(key: string, value: unknown): void {
  try {
    localStorage.setItem(NS + key, JSON.stringify(value))
  } catch {
    /* 配额满或隐私模式：忽略，不影响主流程 */
  }
}

/** 地点的唯一键：同名县（如两个「城区」）靠省市区分 */
export function placeKey(p: { province: string; city: string; county: string }): string {
  return `${p.province}|${p.city}|${p.county}`
}

export function loadKeys(key: 'favorites' | 'visited'): string[] {
  const v = readJSON<string[]>(key, [])
  return Array.isArray(v) ? v.filter((x) => typeof x === 'string') : []
}

export function saveKeys(key: 'favorites' | 'visited', keys: string[]): void {
  writeJSON(key, keys)
}

export interface LastQuery {
  origin: string
  hours: number
  date: string
}

export function loadLastQuery(): LastQuery | null {
  const v = readJSON<LastQuery | null>('lastQuery', null)
  if (!v || typeof v.origin !== 'string' || !v.origin) return null
  return {
    origin: v.origin,
    hours: Number(v.hours) >= 1 && Number(v.hours) <= 5 ? Number(v.hours) : 3,
    date: typeof v.date === 'string' ? v.date : '',
  }
}

export function saveLastQuery(q: LastQuery): void {
  writeJSON('lastQuery', q)
}
