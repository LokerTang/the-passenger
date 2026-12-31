/**
 * 周末去哪儿（盲盒）纯逻辑：候选池、打分、确定性加权抽样、偏好、日期、分享链接。
 *
 * 全部离线：只读静态包（出发城市的 1–5 小时档），不发任何新请求。
 * 详细设计见 docs/周末盲盒-详细设计.md；这里不依赖 Vue，方便单测与复用。
 */
import { loadKeys } from './storage'

export interface BlindCandidate {
  /** 省|市|区县，与 storage.ts 的 placeKey 同格式 */
  key: string
  province: string
  city: string
  county: string
  minutes: number
  price: number | null
  /** 县内单站最大每日车次；中转估算为 0 */
  trains: number
  station: string
  firstDep: string
  lastDep: string
  /** 县/县级市/旗/镇（小地方）或市辖区 */
  countyLike: boolean
  /** true=直达；false=transfers 里的一次中转估算 */
  direct: boolean
  hub?: string
  hubStation?: string
  transferWait?: number
}

export interface BlindDraw {
  candidate: BlindCandidate
  referenceDate: string
  /** 原始时长档与最终用的档（候选太少时自动放宽） */
  widenedFrom: number
  widenedTo: number
  /** 开了「避开去过」但为了避免空结果临时忽略 */
  relaxedVisited: boolean
  poolSize: number
}

export interface BlindBoxPrefs {
  avoidVisited: boolean
  hours?: number
}

const PREF_KEY = 'tp.v1.blindBox'
const SCORE_TEMPERATURE = 0.25

function baseCity(name: string): string {
  return (name || '').trim().replace(/(特别行政区|自治州|地区|盟|市)$/u, '')
}

function isCountyLike(county: string): boolean {
  return /(县|市|旗|镇)$/u.test(county)
}

function num(v: unknown): number | null {
  const n = Number(v)
  return Number.isFinite(n) && n > 0 ? n : null
}

/** 把某个小时档的 groups / transfers 归并成区县粒度的候选池 */
export function buildPool(
  block: any,
  origin: string,
  visited: string[] = [],
  avoidVisited = false,
): BlindCandidate[] {
  const seen = new Map<string, BlindCandidate>()
  const originBase = baseCity(origin)
  const visitedSet = new Set(visited)

  for (const g of block?.groups || []) {
    const province = String(g?.province || '')
    for (const cityNode of g?.cities || []) {
      const city = String(cityNode?.city || '')
      if (!city || baseCity(city) === originBase) continue
      for (const co of cityNode?.counties || []) {
        const county = String(co?.county || '')
        if (!county) continue
        const key = `${province}|${city}|${county}`
        if (visitedSet.has(key) && avoidVisited) continue

        let best: any = null
        let maxTrains = 0
        let firstDep = ''
        let lastDep = ''
        for (const s of co?.stations || []) {
          const mins = num(s?.minutes)
          if (mins === null) continue
          const trains = Number(s?.train_count) || 0
          if (trains > maxTrains) maxTrains = trains
          if (s?.first_dep && (!firstDep || String(s.first_dep) < firstDep)) firstDep = String(s.first_dep)
          if (s?.last_dep && (!lastDep || String(s.last_dep) > lastDep)) lastDep = String(s.last_dep)
          if (
            !best ||
            mins < Number(best.minutes) ||
            (mins === Number(best.minutes) && trains > (Number(best.train_count) || 0))
          ) {
            best = s
          }
        }
        const minutes = num(co?.minutes) ?? num(best?.minutes)
        if (minutes === null) continue
        const rawPrice = co?.price ?? best?.price
        const price = typeof rawPrice === 'number' && Number.isFinite(rawPrice) ? rawPrice : null
        seen.set(key, {
          key,
          province,
          city,
          county,
          minutes,
          price,
          trains: maxTrains,
          station: String(best?.station || county),
          firstDep,
          lastDep,
          // 「梅州市」这类站没落到区县、直接记成市级的兜底条目不算县城，避免标签写成「梅州市·县城」
          countyLike: isCountyLike(county) && baseCity(county) !== baseCity(city),
          direct: true,
        })
      }
    }
  }

  // 一次中转估算：仅补该县没有直达候选的（同县直达优先）
  for (const tr of block?.transfers || []) {
    const province = String(tr?.province || '')
    const city = String(tr?.city || '')
    const county = String(tr?.county || '')
    if (!county || !city) continue
    if (baseCity(city) === originBase) continue
    const key = `${province}|${city}|${county}`
    if (seen.has(key)) continue
    if (visitedSet.has(key) && avoidVisited) continue
    const minutes = num(tr?.minutes)
    if (minutes === null) continue
    seen.set(key, {
      key,
      province,
      city,
      county,
      minutes,
      price: typeof tr?.price === 'number' && Number.isFinite(tr.price) ? tr.price : null,
      trains: 0,
      station: String(tr?.station || county),
      firstDep: '',
      lastDep: '',
      countyLike: isCountyLike(county) && baseCity(county) !== baseCity(city),
      direct: false,
      hub: String(tr?.hub || ''),
      hubStation: String(tr?.hub_station || ''),
      transferWait: Number(tr?.wait) || 0,
    })
  }

  return [...seen.values()].sort((a, b) => a.key.localeCompare(b.key, 'zh'))
}

/** 单候选分数 0–1（权重见设计文档；天气 M1 固定中性 0.5） */
export function scoreCandidate(c: BlindCandidate, pool: BlindCandidate[]): number {
  const timeScore = Math.max(0, 1 - Math.abs(c.minutes - 90) / 150)
  const trainScore = c.direct ? Math.min(1, Math.log1p(c.trains) / Math.log(121)) : 0.4
  const weatherScore = 0.5
  const prices = pool
    .map((p) => p.price)
    .filter((p): p is number => typeof p === 'number' && Number.isFinite(p))
  let priceScore = 0.5
  if (c.price !== null && prices.length) {
    const min = Math.min(...prices)
    const max = Math.max(...prices)
    priceScore = max > min ? (max - c.price) / (max - min) : 1
    priceScore = Math.max(0, Math.min(1, priceScore))
  }
  const freshScore = c.countyLike ? 1 : 0.6
  const raw =
    0.3 * timeScore + 0.2 * trainScore + 0.2 * weatherScore + 0.15 * priceScore + 0.15 * freshScore
  return raw * (c.direct ? 1 : 0.65)
}

/** FNV-1a 32 位哈希：把字符串种子变成 PRNG 初始值 */
export function hashSeed(text: string): number {
  let h = 2166136261 >>> 0
  for (let i = 0; i < text.length; i += 1) {
    h ^= text.charCodeAt(i)
    h = Math.imul(h, 16777619)
  }
  return h >>> 0
}

/** mulberry32：确定、轻量、可复现的 PRNG */
export function mulberry32(seed: number): () => number {
  let a = seed >>> 0
  return () => {
    a = (a + 0x6d2b79f5) >>> 0
    let t = a
    t = Math.imul(t ^ (t >>> 15), t | 1)
    t ^= t + Math.imul(t ^ (t >>> 7), t | 61)
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296
  }
}

export interface DrawOptions {
  /** 出发城市的静态原始文档（键为 "1".."5"） */
  blocks: Record<string, any>
  hours: number
  origin: string
  date: string
  round: number
  visited?: string[]
  avoidVisited?: boolean
  shownKeys?: string[]
  temperature?: number
}

/** 抽一个主选；候选不足自动放宽时长档；避开过滤后为空自动忽略并标记 */
export function drawBlindBox(opts: DrawOptions): BlindDraw | null {
  const visited = opts.visited || []
  const shown = new Set(opts.shownKeys || [])
  const temperature = opts.temperature ?? SCORE_TEMPERATURE
  const baseHours = Math.max(1, Math.min(5, Math.round(Number(opts.hours) || 3)))

  let chosenPool: BlindCandidate[] | null = null
  let chosenBlock: any = null
  let chosenHour = baseHours
  let relaxedVisited = false
  let fallbackPool: BlindCandidate[] | null = null
  let fallbackBlock: any = null
  let fallbackHour = baseHours
  let fallbackRelaxed = false

  for (let h = baseHours; h <= 5; h += 1) {
    const block = opts.blocks?.[String(h)]
    if (!block) continue
    let pool = buildPool(block, opts.origin, visited, !!opts.avoidVisited)
    let relaxed = false
    if (opts.avoidVisited && pool.length === 0) {
      pool = buildPool(block, opts.origin, visited, false)
      relaxed = pool.length > 0
    }
    if (pool.length === 0) continue
    if (pool.length >= 3 || h === 5) {
      chosenPool = pool
      chosenBlock = block
      chosenHour = h
      relaxedVisited = relaxed
      break
    }
    if (!fallbackPool) {
      fallbackPool = pool
      fallbackBlock = block
      fallbackHour = h
      fallbackRelaxed = relaxed
    }
  }

  if (!chosenPool && fallbackPool) {
    chosenPool = fallbackPool
    chosenBlock = fallbackBlock
    chosenHour = fallbackHour
    relaxedVisited = fallbackRelaxed
  }
  if (!chosenPool || !chosenBlock) return null

  const available = chosenPool.filter((c) => !shown.has(c.key))
  const sampling = available.length ? available : chosenPool

  const rng = mulberry32(hashSeed(`${opts.origin}|${baseHours}|${opts.date}|${opts.round}`))
  const scored = sampling.map((c) => ({
    c,
    w: Math.exp(scoreCandidate(c, chosenPool!) / temperature),
  }))
  const total = scored.reduce((sum, x) => sum + x.w, 0)
  let pick = scored[scored.length - 1].c
  if (total > 0) {
    let r = rng() * total
    for (const item of scored) {
      r -= item.w
      if (r <= 0) {
        pick = item.c
        break
      }
    }
  }

  return {
    candidate: pick,
    referenceDate: String(chosenBlock.reference_date || ''),
    widenedFrom: baseHours,
    widenedTo: chosenHour,
    relaxedVisited,
    poolSize: chosenPool.length,
  }
}

/** 分享链接只带主选目的地：按 key 在当前/放宽档位里找回它 */
export function findSharedCandidate(
  blocks: Record<string, any>,
  hours: number,
  origin: string,
  key: string,
): { candidate: BlindCandidate; referenceDate: string; hours: number } | null {
  const base = Math.max(1, Math.min(5, Math.round(Number(hours) || 3)))
  for (let h = base; h <= 5; h += 1) {
    const block = blocks?.[String(h)]
    if (!block) continue
    const hit = buildPool(block, origin, [], false).find((c) => c.key === key)
    if (hit) return { candidate: hit, referenceDate: String(block.reference_date || ''), hours: h }
  }
  for (let h = 1; h < base; h += 1) {
    const block = blocks?.[String(h)]
    if (!block) continue
    const hit = buildPool(block, origin, [], false).find((c) => c.key === key)
    if (hit) return { candidate: hit, referenceDate: String(block.reference_date || ''), hours: h }
  }
  return null
}

function fmtDate(d: Date): string {
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

/** 默认周末日期：周六（今天就是周六取今天），超过 15 天预售窗则退到 today+14 */
export function nextWeekendDate(now: Date = new Date()): string {
  const y = now.getFullYear()
  const m = now.getMonth()
  const d = now.getDate()
  const day = new Date(y, m, d).getDay()
  const add = day === 6 ? 0 : day === 0 ? 6 : 6 - day
  const sat = new Date(y, m, d + add)
  const max = new Date(y, m, d + 14)
  return fmtDate(sat > max ? max : sat)
}

/** 把日期在合法范围内平移（盲盒内的 ‹ › 切换），保留本地日历口径 */
export function shiftDate(date: string, delta: number, now: Date = new Date()): string {
  const [y, m, d] = date.split('-').map((x) => Number(x))
  if (!y || !m || !d) return nextWeekendDate(now)
  const cur = new Date(y, m - 1, d + delta)
  const min = new Date(now.getFullYear(), now.getMonth(), now.getDate())
  const max = new Date(now.getFullYear(), now.getMonth(), now.getDate() + 14)
  if (cur < min) return fmtDate(min)
  if (cur > max) return fmtDate(max)
  return fmtDate(cur)
}

export function loadBlindBoxPrefs(): BlindBoxPrefs {
  try {
    const raw = localStorage.getItem(PREF_KEY)
    if (!raw) return { avoidVisited: false }
    const v = JSON.parse(raw)
    const hours = Number(v?.hours)
    return {
      avoidVisited: !!v?.avoidVisited,
      hours: Number.isFinite(hours) && hours >= 1 && hours <= 5 ? hours : undefined,
    }
  } catch {
    return { avoidVisited: false }
  }
}

export function saveBlindBoxPrefs(p: BlindBoxPrefs): void {
  try {
    localStorage.setItem(PREF_KEY, JSON.stringify(p))
  } catch {
    /* 隐私模式/配额满：忽略 */
  }
}

/** 当前已标记「去过」的 placeKey 列表（与 usePlaceMarks 同源） */
export function loadVisitedKeys(): string[] {
  return loadKeys('visited')
}

export function buildBlindLink(
  base: string,
  opts: { origin: string; hours: number; date: string; key: string },
): string {
  try {
    const u = new URL(base)
    const params = new URLSearchParams()
    params.set('box', '1')
    params.set('q', opts.origin)
    params.set('h', String(opts.hours))
    if (opts.date) params.set('d', opts.date)
    params.set('to', opts.key)
    u.search = params.toString()
    return u.toString()
  } catch {
    return base
  }
}
