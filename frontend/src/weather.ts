/**
 * 天气：直连 Open-Meteo。
 *
 * 桌面端走后端 /api/weather（有 30 分钟服务端缓存）；APK 是纯静态包、没有后端，
 * 所以这里提供一份直连实现，两边共用同一套 WMO 码映射与字段结构。
 */

export type { WeatherPoint } from './api'
import type { WeatherPoint } from './api'

const API = 'https://api.open-meteo.com/v1/forecast'
const SOURCE = 'Weather data by Open-Meteo.com'
const TTL_MS = 30 * 60 * 1000
// Open-Meteo 的多坐标请求是拼在 URL 上的：200 个坐标会让 URL 长到 3KB+，
// 经常迟迟不返回甚至被拒。缩小批次 + 单批超时，宁可少几个天气也不能挂住
const BATCH = 30
const BATCH_TIMEOUT_MS = 8000
const CACHE_KEY = 'tp_wx_v1'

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
  77: ['雪粒', '🌨️', 'snow'],
  80: ['阵雨', '🌦️', 'rain'],
  81: ['强阵雨', '🌧️', 'rain'],
  82: ['暴雨', '🌧️', 'rain'],
  85: ['阵雪', '🌨️', 'snow'],
  86: ['强阵雪', '❄️', 'snow'],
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

function readCache(): Record<string, { at: number; w: WeatherPoint }> {
  try {
    const raw = localStorage.getItem(CACHE_KEY)
    return raw ? JSON.parse(raw) : {}
  } catch {
    return {}
  }
}

function writeCache(map: Record<string, { at: number; w: WeatherPoint }>): void {
  try {
    // 只留最近 400 条，避免无限增长
    const entries = Object.entries(map)
      .sort((a, b) => b[1].at - a[1].at)
      .slice(0, 400)
    localStorage.setItem(CACHE_KEY, JSON.stringify(Object.fromEntries(entries)))
  } catch {
    /* 隐私模式等场景写不进去，忽略即可 */
  }
}

/**
 * 批量取天气（静态包 / 后端不可用时使用）。
 * 任何一批失败都只影响那一批，不抛错——天气不能拖垮主流程。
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

  for (const [lng, lat] of points) {
    const hit = cache[key(lng, lat)]
    if (hit && now - hit.at < TTL_MS) out.push(hit.w)
    else missing.push([lng, lat])
  }

  for (let i = 0; i < missing.length; i += BATCH) {
    const chunk = missing.slice(i, i + BATCH)
    const params = new URLSearchParams({
      latitude: chunk.map(([, lat]) => lat.toFixed(2)).join(','),
      longitude: chunk.map(([lng]) => lng.toFixed(2)).join(','),
      current:
        'temperature_2m,weather_code,is_day,apparent_temperature,relative_humidity_2m,wind_speed_10m',
      timezone: 'Asia/Shanghai',
    })
    try {
      // 没有超时的 fetch 在网络差的时候会一直挂着，界面上就永远显示「加载中」
      const ac = new AbortController()
      const timer = setTimeout(() => ac.abort(), BATCH_TIMEOUT_MS)
      let resp: Response
      try {
        resp = await fetch(`${API}?${params}`, { signal: ac.signal })
      } finally {
        clearTimeout(timer)
      }
      if (!resp.ok) throw new Error(`HTTP ${resp.status}`)
      const data = await resp.json()
      const rows = Array.isArray(data) ? data : [data]
      chunk.forEach(([lng, lat], idx) => {
        const cur = (rows[idx] || {}).current || {}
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
        }
        out.push(w)
        cache[key(lng, lat)] = { at: now, w }
      })
    } catch {
      // 这一批拿不到就算了，界面按「暂无天气」处理
      continue
    }
  }

  writeCache(cache)
  return { points: out, source: SOURCE, cached_hits: points.length - missing.length }
}
