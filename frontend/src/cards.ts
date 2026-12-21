/**
 * 列表卡片的数据整形：把后端结果（或查询中的渐进点）变成 ResultList 用的卡片。
 *
 * 抽出来是为了两件事：
 *   1. 查询进行中拿到 SSE 的 partial points 时，用同一套口径先渲染列表
 *      （以前只有地图上冒点、列表一片空白，用户以为没反应）；
 *   2. 排序/分组是纯函数，单独有测试守着，不藏在 App.vue 里。
 */

export type SortBy = 'time' | 'price' | 'trains'

export interface PlaceCard {
  province: string
  city: string
  county: string
  minutes: number
  price: number | null
  stationCount: number
  trainCount: number
  stations: any[]
  firstDep: string
  lastDep: string
  discount: number | null
}

export interface ProvinceGroup {
  province: string
  cards: PlaceCard[]
  fastest: number
  minPrice: number | null
}

function firstDepOf(stations: any[]): string {
  const deps = stations.map((s) => s.first_dep).filter(Boolean).sort()
  return deps[0] || ''
}
function lastDepOf(stations: any[]): string {
  const deps = stations.map((s) => s.last_dep).filter(Boolean).sort()
  return deps[deps.length - 1] || ''
}

export function sortCards(cards: PlaceCard[], sortBy: SortBy): PlaceCard[] {
  const cmp = {
    time: (a: PlaceCard, b: PlaceCard) => a.minutes - b.minutes,
    price: (a: PlaceCard, b: PlaceCard) => (a.price ?? 1e9) - (b.price ?? 1e9),
    trains: (a: PlaceCard, b: PlaceCard) => b.trainCount - a.trainCount,
  }[sortBy]
  return [...cards].sort(cmp)
}

/** 完整结果 → 卡片（排序由 sortBy 决定） */
export function cardsFromResult(result: any, sortBy: SortBy): PlaceCard[] {
  const out: PlaceCard[] = []
  if (!result) return out
  for (const g of result.groups || []) {
    for (const c of g.cities || []) {
      for (const co of c.counties || []) {
        const stations = co.stations || []
        out.push({
          province: g.province,
          city: c.city,
          county: co.county,
          minutes: co.minutes,
          price: co.price,
          stationCount: stations.length,
          trainCount: stations.reduce((s: number, x: any) => s + (x.train_count || 0), 0),
          stations,
          firstDep: firstDepOf(stations),
          lastDep: lastDepOf(stations),
          discount: stations.map((s: any) => s.discount).filter(Boolean).sort()[0] || null,
        })
      }
    }
  }
  return sortCards(out, sortBy)
}

/**
 * 渐进点（SSE partial points）→ 卡片。
 * 点里每个站只有最少字段，合成一个「单站卡片」，等正式结果到达后整体替换。
 */
export function cardsFromLivePoints(points: any[]): PlaceCard[] {
  const out: PlaceCard[] = []
  for (const p of points || []) {
    const county = p.place || p.city || p.name || ''
    const station = {
      station: p.name,
      code: '',
      city: p.city,
      county: p.place || p.city,
      province: p.province,
      minutes: p.minutes,
      price: p.price,
      train_count: p.trains || 0,
      first_dep: p.first_dep || '',
      last_dep: p.last_dep || '',
      trains: [],
    }
    out.push({
      province: p.province || '其他',
      city: p.city || '',
      county,
      minutes: p.minutes,
      price: p.price ?? null,
      stationCount: 1,
      trainCount: p.trains || 0,
      stations: [station],
      firstDep: p.first_dep || '',
      lastDep: p.last_dep || '',
      discount: null,
    })
  }
  return sortCards(out, 'time')
}

/** 按省分组；省级摘要取全省所有卡片的最小值（不能拿 cards[0]：排序方式不同结果不同） */
export function groupCards(cards: PlaceCard[]): ProvinceGroup[] {
  const map = new Map<string, PlaceCard[]>()
  for (const c of cards) {
    const key = c.province || '其他'
    if (!map.has(key)) map.set(key, [])
    map.get(key)!.push(c)
  }
  return [...map.entries()].map(([province, list]) => {
    const prices = list
      .map((c) => c.price)
      .filter((p): p is number => typeof p === 'number' && p > 0)
    return {
      province,
      cards: list,
      fastest: Math.min(...list.map((c) => c.minutes)),
      minPrice: prices.length ? Math.min(...prices) : null,
    }
  })
}
