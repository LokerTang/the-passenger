/**
 * 天气：直连 Open-Meteo（移动静态包 / 后端不可用时）。
 *
 * 桌面端走后端 /api/weather（有 30 分钟服务端缓存）；两边共用同一套 WMO 码映射与字段结构。
 *
 * 移动端没有服务端，缓存与降级只能自己做：
 *   · localStorage 持久化（`tp_wx_v2`）：关掉应用再开，30 分钟内的天气直接命中，不发请求；
 *   · 新鲜窗口 30 分钟，旧值保留 24 小时：网络断了/被限流时宁可展示「上次的天气」并标 stale，
 *     也好过整页「天气加载失败」；
 *   · 每批失败重试一次；单批超时 8 秒，绝不让天气拖住主流程。
 */
import type { WeatherDay, WeatherPoint } from './api'

export type { WeatherPoint, WeatherDay }

const API = 'https://api.open-meteo.com/v1/forecast'
const SOURCE = 'Weather data by Open-Meteo.com'
const TTL_MS = 30 * 60 * 1000
const STALE_MS = 24 * 3600 * 1000
// Open-Meteo 的多坐标请求是拼在 URL 上的：200 个坐标会让 URL 长到 3KB+，
// 经常迟迟不返回甚至被拒。缩小批次 + 单批超时，宁可少几个天气也不能挂住
const BATCH = 30
const BATCH_TIMEOUT_MS = 8000
const CACHE_KEY = 'tp_wx_v2'
const DAILY = 'weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max'
const FORECAST_DAYS = 16

const WMO: Record<number, [string, string, WeatherPoint['kind']]> = {
  0: ['晴', '☀️', 'sun'],
  1: ['晴间多云', '🌤️', 'sun'],
  2: ['多云', '⛅', 'cloud'],
  3: ['阴', '☁️', 'cloud'],
  45: ['雾', '🌫️', 'fog'],
  48: ['雾凇', '🌫️', 'fog'],
  51: ['小毛雨', '🌦️', 'rain'],
  53: ['毛雨', '🌦️', 'rain'],
  55: ['大毛雨', '🌧️', 'rain'],
  56: ['冻毛雨', '🌧️', 'rain'],
  57: ['强冻毛雨', '🌧️', 'rain'],
  61: ['小雨', '🌦️', 'rain'],
  63: ['中雨', '🌧️', 'rain'],
  65: ['大雨', '🌧️', 'rain'],
  66: ['冻雨', '🌧️', 'rain'],
  67: ['强冻雨', '🌧️', 'rain'],
  71: ['小雪', '🌨️', 'snow'],
  73: ['中雪', '🌨️', 'snow'],
  75: ['大雪', '❄️', 'snow'],
  77: ['雪粒', '❄️', 'snow'],
  80: ['阵雨', '🌦️', 'rain'],
  81: ['强阵雨', '🌧️', 'rain'],
  82: ['暴雨', '🌧️', 'rain'],
  85: ['阵雪', '🌨️', 'snow'],
  86: ['强阵雪', '🌨️', 'snow'],
  95: ['雷阵雨', '⛈️', 'thunder'],
  96: ['雷阵雨伴冰雹', '⛈️', 'thunder'],
  99: ['强雷暴伴冰雹', '⛈️', 'thunder'],
}

/** 未知码兜底成「未知」，不留空白 */
export function describe(code: number | null | undefined): [string, string, WeatherPoint['kind']] {
  if (code === null || code === undefined) return ['未知', '❔', 'cloud']
  return WMO[Math.trunc(code)] || ['未知', '❔', 'cloud']
}

const key = (lng: number, lat: number) => `${lng.toFixed(2)},${lat.toFixed(2)}`

function num(v: unknown): number | null {
  if (typeof v !== 'number' || !Number.isFinite(v)) return null
  return Math.round(v * 10) / 10
}

interface CacheEntry {
  at: number
  w: WeatherPoint
}

function readCache(): Record<string, CacheEntry> {
  try {
    const raw = localStorage.getItem(CACHE_KEY)
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function writeCache(map: Record<string, CacheEntry>): void {
  try {
    // 只留最近 400 条（同时清掉超过降级窗口的），避免无限增长
    const now = Date.now()
    const entries = Object.entries(map)
      .filter(([, v]) => v && now - v.at <= STALE_MS)
      .sort((a, b) => b[1].at - a[1].at)
      .slice(0, 400)
    localStorage.setItem(CACHE_KEY, JSON.stringify(Object.fromEntries(entries)))
  } catch {
    /* 隐私模式等场景写不进去，忽略即可 */
  }
}

/** Open-Meteo 多坐标返回的是行数组（按请求坐标顺序）；单个坐标时是对象 */
function parseRows(data: any): any[] {
  return Array.isArray(data) ? data : [data]
}

function parseDays(row: any): Record<string, WeatherDay> {
  const daily = row?.daily
  if (!daily || typeof daily !== 'object') return {}
  const times: any[] = Array.isArray(daily.time) ? daily.time : []
  const codes: any[] = Array.isArray(daily.weather_code) ? daily.weather_code : []
  const tmax: any[] = Array.isArray(daily.temperature_2m_max) ? daily.temperature_2m_max : []
  const tmin: any[] = Array.isArray(daily.temperature_2m_min) ? daily.temperature_2m_min : []
  const rain: any[] = Array.isArray(daily.precipitation_probability_max)
    ? daily.precipitation_probability_max
    : []
  const out: Record<string, WeatherDay> = {}
  times.forEach((day, i) => {
    if (!day) return
    const code = typeof codes[i] === 'number' ? codes[i] : null
    const [text, icon, kind] = describe(code)
    out[String(day)] = {
      code,
      text,
      icon,
      kind,
      tmax: num(tmax[i]),
      tmin: num(tmin[i]),
      rain: num(rain[i]),
    }
  })
  return out
}

async function fetchBatch(chunk: Array<[number, number]>): Promise<any[] | null> {
  const params = new URLSearchParams({
    latitude: chunk.map(([, lat]) => lat.toFixed(2)).join(','),
    longitude: chunk.map(([lng]) => lng.toFixed(2)).join(','),
    current:
      'temperature_2m,weather_code,is_day,apparent_temperature,relative_humidity_2m,wind_speed_10m',
    daily: DAILY,
    forecast_days: String(FORECAST_DAYS),
    timezone: 'Asia/Shanghai',
  })
  // 失败重试一次：Open-Meteo 偶发单批超时/限流，一次重试往往就过
  for (let attempt = 0; attempt < 2; attempt += 1) {
    const ac = new AbortController()
    const timer = setTimeout(() => ac.abort(), BATCH_TIMEOUT_MS)
    try {
      const resp = await fetch(`${API}?${params}`, { signal: ac.signal })
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
      return parseRows(await resp.json())
    } catch {
      if (attempt === 0) {
        clearTimeout(timer)
        await new Promise((r) => setTimeout(r, 350))
        continue
      }
      return null
    } finally {
      clearTimeout(timer)
    }
  }
  return null
}

/**
 * 批量取天气（静态包 / 后端不可用时使用）。
 * 任何一批失败都只影响那一批：能回落旧缓存就回落（标 stale），否则留空，绝不抛错。
 */
export async function fetchWeatherDirect(points: Array<[number, number]>): Promise<{
  points: WeatherPoint[]
  source: string
  cached_hits: number
}> {
  const cache = readCache()
  const now = Date.now()
  const out: WeatherPoint[] = []
  const missing: Array<[number, number]> = []
  let cachedHits = 0

  for (const [lng, lat] of points) {
    const hit = cache[key(lng, lat)]
    if (hit && now - hit.at < TTL_MS) {
      out.push(hit.w)
      cachedHits += 1
    } else {
      missing.push([lng, lat])
    }
  }

  for (let i = 0; i < missing.length; i += BATCH) {
    const chunk = missing.slice(i, i + BATCH)
    const rows = await fetchBatch(chunk)
    if (!rows) {
      // 整批失败：用旧缓存顶（24 小时内），并打上 stale 标记
      for (const [lng, lat] of chunk) {
        const hit = cache[key(lng, lat)]
        if (hit && now - hit.at < STALE_MS) {
          out.push({ ...hit.w, stale: true })
          cachedHits += 1
        }
      }
      continue
    }
    chunk.forEach(([lng, lat], idx) => {
      const row = rows[idx] || {}
      const cur = row.current || {}
      const [text, icon, kind] = describe(cur.weather_code)
      const w: WeatherPoint = {
        lng,
        lat,
        temp: num(cur.temperature_2m),
        code: typeof cur.weather_code === 'number' ? cur.weather_code : null,
        text,
        icon,
        kind,
        is_day: cur.is_day !== 0,
        feels: num(cur.apparent_temperature),
        humidity: num(cur.relative_humidity_2m),
        wind: num(cur.wind_speed_10m),
        days: parseDays(row),
      }
      out.push(w)
      cache[key(lng, lat)] = { at: now, w }
    })
  }

  writeCache(cache)
  return { points: out, source: SOURCE, cached_hits: cachedHits }
}
