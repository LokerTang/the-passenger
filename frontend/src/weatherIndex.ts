/**
 * 天气索引：把「按坐标取回的天气」映射到「省|市|县」复合键，
 * 以及「某个目的地、某一天适不适合出门」的口径。
 *
 * 不能用县名单独当键：全国有大量同名区县（城区、鼓楼区、新城区…），
 * 一旦同一份结果里出现跨市同名县，列表/抽屉就会拿到另一个县的天气。
 * 收藏/去过的 `placeKey` 早就用复合键了，天气这边保持一致。
 */
import { placeKey } from './storage'
import type { WeatherDay, WeatherPoint } from './weather'

export interface WeatherSeedPoint {
  province?: string
  city?: string
  /** 结果点里的县区字段叫 place */
  place?: string
  lng: number
  lat: number
}

/** 结果点（points[]）对应的天气键 */
export function pointWeatherKey(p: WeatherSeedPoint): string {
  return placeKey({ province: p.province || '', city: p.city || '', county: p.place || '' })
}

/** 列表卡片（province/city/county）对应的天气键；字段名与 placeKey 对齐 */
export function cardWeatherKey(c: { province?: string; city?: string; county?: string }): string {
  return placeKey({ province: c.province || '', city: c.city || '', county: c.county || '' })
}

export function coordKey(lng: number, lat: number): string {
  return `${lng.toFixed(2)},${lat.toFixed(2)}`
}

/** 响应里的天气按坐标建索引，再按每个点所属「省|市|县」回填 */
export function buildWeatherMap(
  pts: WeatherSeedPoint[],
  byCoord: Map<string, WeatherPoint>,
): Map<string, WeatherPoint> {
  const m = new Map<string, WeatherPoint>()
  for (const p of pts) {
    const w = byCoord.get(coordKey(p.lng, p.lat))
    if (!w) continue
    const k = pointWeatherKey(p)
    if (!m.has(k)) m.set(k, w)
  }
  return m
}

export interface WeatherView {
  kind: WeatherPoint['kind']
  text: string
  icon: string
  /** 当前温度（实况），预报态下为当天最高温，便于卡片统一用 `°` 展示 */
  temp: number | null
  tmax?: number | null
  tmin?: number | null
  rain?: number | null
  /** 是否来自预报（而不是实况/旧数据） */
  forecast?: boolean
  /** 仅旧缓存可用（上游失败回落） */
  stale?: boolean
  /** 缺目标日期的预报（有 days 但没这一天）时为 true：此时应视作「无天气」 */
  missing?: boolean
}

/**
 * 取「目的地 + 目标日期」的天气视图。
 *
 * - 有 `days` 且包含目标日期 → 用当天预报（最高/最低温、降水概率）；
 * - 有 `days` 但不含目标日期（超出 16 天预报窗口）→ 返回 null，不拿今天的实况冒充；
 * - 没有 `days`（老数据）或没给日期 → 退回当前实况。
 */
export function weatherOn(
  w: WeatherPoint | null | undefined,
  date?: string | null,
): WeatherView | null {
  if (!w) return null
  const d: string = date || ''
  if (d && w.days) {
    const day: WeatherDay | undefined = w.days[d]
    if (!day) return null
    return {
      kind: day.kind,
      text: day.text,
      icon: day.icon,
      temp: day.tmax ?? w.temp,
      tmax: day.tmax,
      tmin: day.tmin,
      rain: day.rain,
      forecast: true,
      stale: !!w.stale,
    }
  }
  return {
    kind: w.kind,
    text: w.text,
    icon: w.icon,
    temp: w.temp,
    stale: !!w.stale,
  }
}

/**
 * 出行适合度排序：晴/多云最好，阴/雾次之，雨雪雷最差；无天气排最后。
 * 「晴好优先」只调整先后，不把任何目的地藏掉 —— 下雨的县城也可能值得去，
 * 该让用户自己决定，而不是替他过滤掉。
 */
export function weatherRank(view: WeatherView | null | undefined): number {
  if (!view) return 9
  switch (view.kind) {
    case 'sun':
      return 0
    case 'cloud':
      return 1
    case 'fog':
      return 2
    case 'rain':
      return 4
    case 'snow':
      return 5
    case 'thunder':
      return 6
    default:
      return 3
  }
}

/** 算「晴好」：不下雨不下雪不打雷，晴或多云 */
export function isGoodWeather(view: WeatherView | null | undefined): boolean {
  return weatherRank(view) <= 1
}

export function weatherLabel(view: WeatherView | null | undefined): string {
  if (!view) return ''
  const bits = [view.icon, view.text].filter(Boolean).join(' ')
  if (view.tmax !== undefined && view.tmax !== null && view.tmin !== undefined && view.tmin !== null) {
    return `${bits} ${Math.round(view.tmin)}~${Math.round(view.tmax)}°`
  }
  if (view.temp !== null && view.temp !== undefined) return `${bits} ${Math.round(view.temp)}°`
  return bits
}
