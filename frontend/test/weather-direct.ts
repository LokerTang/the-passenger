/**
 * 移动端直连天气单测：daily 预报解析、30 分钟本地缓存、上游失败回落旧缓存并标 stale。
 * 用内存 localStorage + 假 fetch，不联网。
 */
import { fetchWeatherDirect } from '../src/weather'

function assert(cond: any, msg: string): void {
  if (!cond) {
    console.error('✗ ' + msg)
    process.exitCode = 1
  } else {
    console.log('✓ ' + msg)
  }
}

const store = new Map<string, string>()
;(globalThis as any).localStorage = {
  getItem: (k: string) => (store.has(k) ? store.get(k)! : null),
  setItem: (k: string, v: string) => void store.set(k, String(v)),
  removeItem: (k: string) => void store.delete(k),
}

let fetchCalls = 0
let mode: 'ok' | 'fail' = 'ok'
globalThis.fetch = (async () => {
  fetchCalls += 1
  if (mode === 'fail') throw new Error('network down')
  return new Response(
    JSON.stringify([
      {
        current: {
          temperature_2m: 12.3,
          weather_code: 1,
          is_day: 1,
          apparent_temperature: 10,
          relative_humidity_2m: 55,
          wind_speed_10m: 6,
        },
        daily: {
          time: ['2026-12-25', '2026-12-26'],
          weather_code: [0, 63],
          temperature_2m_max: [18, 14],
          temperature_2m_min: [6, 9],
          precipitation_probability_max: [5, 85],
        },
      },
    ]),
    { status: 200, headers: { 'Content-Type': 'application/json' } },
  )
}) as any

const pts: Array<[number, number]> = [[114.06, 22.55]]
const r1 = await fetchWeatherDirect(pts)
assert(fetchCalls === 1 && r1.points.length === 1, '首次请求拿到天气')
const w1 = r1.points[0]
assert(w1.days?.['2026-12-25']?.kind === 'sun', 'daily 预报被解析进 days')
assert(w1.days?.['2026-12-26']?.rain === 85 && w1.days?.['2026-12-26']?.tmax === 14, '降水概率与最高温')

// 新鲜期内第二次：不发请求
const r2 = await fetchWeatherDirect(pts)
assert(fetchCalls === 1 && r2.cached_hits === 1, '30 分钟内命中本地缓存，不再请求')

// 超过 TTL 且上游失败：重试一次、回落旧值并标 stale
const realNow = Date.now
Date.now = () => realNow() + 31 * 60 * 1000
mode = 'fail'
const r3 = await fetchWeatherDirect(pts)
Date.now = realNow
assert(fetchCalls === 3, `单批失败重试一次（实际请求 ${fetchCalls} 次）`)
assert(r3.points.length === 1 && r3.points[0].stale === true, '上游失败回落旧缓存并标 stale')
assert(r3.points[0].days?.['2026-12-25']?.kind === 'sun', '旧缓存保留预报')

console.log(process.exitCode ? '\n存在失败用例' : '\n全部通过')
