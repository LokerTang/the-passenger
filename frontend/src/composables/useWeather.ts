/**
 * 天气：结果就绪后预取所有区县代表点的天气（桌面走 /api/weather，静态包直连 + 本地持久缓存）。
 *
 * 关键约束：
 *   · 请求序号：换城市后旧请求还在飞，回来直接丢弃（否则旧城市天气盖掉新城市）；
 *   · 任何失败只置 failed，不弹错、不阻塞主流程；
 *   · 列表按「省|市|县」复合键查天气（weatherIndex），同名县不会串。
 */
import { computed, ref, type Ref } from 'vue'
import { fetchRuntime, fetchWeather, type ReachResult, type WeatherPoint } from '../api'
import { fetchWeatherDirect } from '../weather'
import { buildWeatherMap, coordKey } from '../weatherIndex'

export function useWeather(opts: { staticMode: boolean; result: Ref<ReachResult | null> }) {
  const runtime = ref<{ offline: boolean; weather_available: boolean } | null>(null)
  const weatherByPlace = ref<Map<string, WeatherPoint>>(new Map())
  const weatherLoading = ref(false)
  const weatherFailed = ref(false)
  let weatherSeq = 0

  async function loadRuntime(): Promise<void> {
    if (opts.staticMode) return
    try {
      runtime.value = await fetchRuntime()
    } catch {
      /* runtime 读不到不影响查询 */
    }
  }

  async function refreshRuntime(): Promise<void> {
    await loadRuntime()
  }

  /** 新查询开始：作废仍在飞的旧天气请求，清空旧城市的天气 */
  function resetWeather(): void {
    weatherSeq += 1
    weatherByPlace.value = new Map()
    weatherFailed.value = false
    weatherLoading.value = false
  }

  async function prefetchWeather(): Promise<void> {
    const pts = opts.result.value?.points || []
    if (!pts.length || runtime.value?.weather_available === false) return
    if (weatherByPlace.value.size) return

    const seq = ++weatherSeq
    weatherLoading.value = true
    weatherFailed.value = false
    try {
      // 按区县去重：列表只到「市」，天气每个区县一个代表点就够
      const uniq = new Map<string, [number, number]>()
      for (const p of pts) {
        const k = coordKey(p.lng, p.lat)
        if (!uniq.has(k)) uniq.set(k, [p.lng, p.lat])
      }
      const coords = [...uniq.values()]
      // APK/网页 PWA 是静态包没有后端，直连 Open-Meteo（带持久缓存与降级）；桌面走服务端
      const res = opts.staticMode ? await fetchWeatherDirect(coords) : await fetchWeather(coords)
      if (seq !== weatherSeq) return
      const byCoord = new Map(res.points.map((w) => [coordKey(w.lng, w.lat), w]))
      const m = buildWeatherMap(pts, byCoord)
      weatherByPlace.value = m
      if (!m.size) weatherFailed.value = true
    } catch {
      if (seq === weatherSeq) weatherFailed.value = true
    } finally {
      if (seq === weatherSeq) weatherLoading.value = false
    }
  }

  /** 移动端列表整批天气状态（抽屉/单县按是否有值单独判断） */
  const listWeatherState = computed<'ok' | 'loading' | 'offline' | 'none'>(() => {
    if (runtime.value && runtime.value.weather_available === false) return 'offline'
    if (weatherByPlace.value.size) return 'ok'
    if (weatherLoading.value) return 'loading'
    if (typeof navigator !== 'undefined' && !navigator.onLine) return 'offline'
    // 兜底是「没有天气」而不是「加载中」：请求压根没发出去时 loading 恒为 false
    return 'none'
  })

  return {
    runtime,
    weatherByPlace,
    weatherLoading,
    weatherFailed,
    listWeatherState,
    loadRuntime,
    refreshRuntime,
    resetWeather,
    prefetchWeather,
  }
}
