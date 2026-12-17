/**
 * 天气索引：把「按坐标取回的天气」映射到「省|市|县」复合键。
 *
 * 不能用县名单独当键：全国有大量同名区县（城区、鼓楼区、新城区…），
 * 一旦同一份结果里出现跨市同名县，列表/抽屉就会拿到另一个县的天气。
 * 收藏/去过的 `placeKey` 早就用复合键了，天气这边保持一致。
 */
import { placeKey } from './storage'
import type { WeatherPoint } from './weather'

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
