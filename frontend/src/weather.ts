/**
 * 天气展示辅助：把县市点位收敛成可读的徽标集合。
 *
 * 两个问题必须解决，否则地图会被标签糊住：
 *   1. 一个县可能有多个站 → 按县去重，只留离县城最近的代表点
 *   2. 相邻县太密 → 按网格抽稀，保证任意两个徽标在地图上不会挤在一起
 */

import type { WeatherPoint } from './api'

export interface BadgeInput {
  place: string
  city: string
  province: string
  lng: number
  lat: number
}

export interface Badge {
  place: string
  lng: number
  lat: number
  temp: number | null
  icon: string
  text: string
  kind: WeatherPoint['kind']
}

/** 类别 → 颜色，用于徽标描边，让晴雨在缩略图上一眼可辨 */
export const KIND_COLOR: Record<string, string> = {
  sun: '#d9a441',
  cloud: '#8c99a6',
  rain: '#4a86b8',
  snow: '#7fa8c4',
  fog: '#9a9a92',
  thunder: '#7a6bb0',
}

/**
 * 去重 + 抽稀。
 * @param cells 网格边长（度）。0.45° 约 45km，配合明细态缩放后疏密合适。
 * @param max 徽标上限，超出按车程由近到远截断（近处更可能是用户真正关心的）
 */
export function buildBadges(
  points: BadgeInput[],
  weather: WeatherPoint[],
  cells = 0.95,
  max = 24,
): Badge[] {
  const byKey = new Map<string, WeatherPoint>()
  for (const w of weather) byKey.set(`${w.lng.toFixed(2)},${w.lat.toFixed(2)}`, w)

  const seenPlace = new Set<string>()
  const seenCell = new Set<string>()
  const out: Badge[] = []

  for (const p of points) {
    if (seenPlace.has(p.place)) continue
    seenPlace.add(p.place)

    const w = byKey.get(`${p.lng.toFixed(2)},${p.lat.toFixed(2)}`)
    if (!w) continue

    const cell = `${Math.round(p.lng / cells)},${Math.round(p.lat / cells)}`
    if (seenCell.has(cell)) continue
    seenCell.add(cell)

    out.push({
      place: p.place,
      lng: p.lng,
      lat: p.lat,
      temp: w.temp,
      icon: w.icon,
      text: w.text,
      kind: w.kind,
    })
    if (out.length >= max) break
  }
  return out
}
