<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import MapPanel from './components/MapPanel.vue'
import CountyDrawer from './components/CountyDrawer.vue'
import ResultList from './components/ResultList.vue'
import MobileResultList from './components/MobileResultList.vue'
import DataUpdateSheet from './components/DataUpdateSheet.vue'
import MobileAppearanceSheet from './components/mobile/MobileAppearanceSheet.vue'
import MobilePager from './components/mobile/MobilePager.vue'
import MobileHome from './components/mobile/MobileHome.vue'
import MobileResults from './components/mobile/MobileResults.vue'
import MobileCityPicker from './components/mobile/MobileCityPicker.vue'
import { fetchWeatherDirect } from './weather'
import { trackSearch, trackTheme } from './analytics'
import SettingsPanel from './components/SettingsPanel.vue'
import { loadStaticIndex, loadStaticResult, type StaticIndex } from './staticdata'
import {
  applyUpdate as applyDataUpdate,
  checkForUpdate,
  currentDataInfo,
  resetToBuiltin,
  type DataManifest,
  type LocalDataInfo,
} from './dataUpdate'
import { loadKeys, loadLastQuery, placeKey, saveKeys, saveLastQuery } from './storage'
import { isNativeApp } from './platform'
import { pushBackHandler } from './backStack'
import { buildWeatherMap, cardWeatherKey, coordKey } from './weatherIndex'
import { setThemeMode, themeMode, THEME_LABEL, type ThemeMode } from './theme'
import {
  applyUpdate,
  checkUpdate,
  clearCache,
  createReach,
  fetchRuntime,
  fetchWeather,
  downloadUpdate,
  exportDiagnostics,
  fetchStats,
  getSettings,
  getUpdateState,
  openShareFolder,
  restartApp,
  saveSettings,
  saveShareImage,
  searchCities,
  subscribeTask,
  type AppSettings,
  type CityHit,
  type ProgressEvent,
  type ReachResult,
  type WeatherPoint,
  type UpdateInfo,
} from './api'

const QUICK = ['深圳', '广州', '北京', '上海', '杭州', '成都']
const TYPE_OPTIONS = [
  { key: 'G', label: 'G 高铁' },
  { key: 'D', label: 'D 动车' },
  { key: 'C', label: 'C 城际' },
]

/** 本地日历日 YYYY-MM-DD（不能用 toISOString：东八区 00:00–08:00 会退成昨天） */
function localDay(offset = 0): string {
  const d = new Date()
  d.setDate(d.getDate() + offset)
  const p = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`
}

const origin = ref('深圳')
const hours = ref(3)
const dateStr = ref(localDay(1))

// 12306 只预售 15 天内车票，日期控件提前卡住，免得用户白等一次失败
const dateMin = localDay(0)
const dateMax = localDay(14)

function validDate(v: string | null | undefined): v is string {
  return !!v && /^\d{4}-\d{2}-\d{2}$/.test(v) && v >= localDay(0) && v <= localDay(14)
}
const types = ref<string[]>(['G', 'D', 'C'])

const busy = ref(false)
const progress = ref({ done: 0, total: 0, message: '' })
const etaSeconds = ref(0)
let startedAt = 0
const result = ref<ReachResult | null>(null)
// 查询过程中的"先近后远"渐进点：边查边画，不必等全量结果
const livePoints = ref<ReachResult['points']>([])
// 移动端静态模式（构建时 VITE_STATIC=1）：无后端，读打包进来的只读数据
const STATIC_MODE = import.meta.env.VITE_STATIC === '1'
// 只有原生 APK 才有「自助换离线数据包」：网页 PWA 读不到远端清单（Gitee raw 无 CORS），
// 显示出来只会永远说“已是最新”；新数据随应用部署一起下发。
const CAN_UPDATE_DATA = STATIC_MODE && isNativeApp()

// 移动端布局：<860px 用省→市两级列表（与桌面端的两套 DOM，CSS 断点无法表达差异）
// ?mobile=1 可在任意宽度的窗口里强制走移动端布局，方便在桌面浏览器验证/截图
const FORCE_MOBILE =
  typeof location !== 'undefined' && new URLSearchParams(location.search).get('mobile') === '1'
const isMobile = ref(
  FORCE_MOBILE ||
    STATIC_MODE ||
    (typeof window !== 'undefined' && window.matchMedia('(max-width: 860px)').matches),
)
const sidebarOpen = ref(!isMobile.value)
const staticIndex = ref<StaticIndex | null>(null)

// ---- 移动端「数据更新」状态 ----
// 只换离线数据包，不走联网查询；入口在查询页底部，没有新版时只点一个小红点
const dataSheetOpen = ref(false)
const backUnsubs: Array<() => void> = []
const dataCurrent = ref<LocalDataInfo | null>(null)
const dataRemote = ref<DataManifest | null>(null)
const dataHasUpdate = ref(false)
const dataChecking = ref(false)
const dataApplying = ref(false)
const dataProgress = ref('')
const dataError = ref('')
const dataNotice = ref('')

const dataSummary = computed(() => {
  const c = dataCurrent.value
  // 没读到之前返回空串：查询页会退化成「已覆盖 N 城」，
  // 而不是把「离线数据」当成版本摘要又显示一遍（重复两次）
  if (!c) return ''
  const when = (c.generated_at || '').slice(0, 10)
  // 覆盖了多少城市是用户关心的；总点数（7374 站）是内部数据量，摆出来只会让人困惑
  return `${when} · ${c.city_count} 城`
})

// ---- 移动端两页：查询页 / 结果页 ----
// 查询页只放查询，结果页只放结果；两者上下叠放，点查询后结果页从下方推上来
const mobileView = ref<'home' | 'results'>('home')
const pickerOpen = ref(false)
const appearanceOpen = ref(false)
const lastQuery = ref<{ origin: string; hours: number } | null>(null)

const mobileCities = computed(() =>
  (staticIndex.value?.cities || []).map((c) => ({
    city: c.city,
    province: c.province || '',
    pinyin: c.pinyin || '',
    py_initials: c.py_initials || '',
    points: c.points,
    hours: c.hours,
  })),
)

const lastLabel = computed(() =>
  lastQuery.value ? `${lastQuery.value.origin} · ${lastQuery.value.hours} 小时` : '',
)

function backToHome(): void {
  mobileView.value = 'home'
}

function editQuery(): void {
  mobileView.value = 'home'
  // 等转场走完再弹选择器，两个动画叠在一起会很乱
  window.setTimeout(() => (pickerOpen.value = true), 320)
}

function onMobilePick(city: string): void {
  origin.value = city
  pickerOpen.value = false
}

function onMobileSetHours(h: number): void {
  if (h >= 1 && h <= 5) hours.value = h
}

function onMobileSearch(): void {
  runSearch(false)
}

function onPickTheme(mode: ThemeMode): void {
  setThemeMode(mode)
  appearanceOpen.value = false
  trackTheme(mode)
}

function onMobileResume(): void {
  if (lastQuery.value) {
    origin.value = lastQuery.value.origin
    hours.value = lastQuery.value.hours
  }
  runSearch(false)
}

async function refreshDataInfo(): Promise<void> {
  try {
    dataCurrent.value = await currentDataInfo()
  } catch {
    /* 读不到就保持原样，不影响查询 */
  }
}

async function checkData(force: boolean, silent = false): Promise<void> {
  if (dataChecking.value || dataApplying.value) return
  dataChecking.value = true
  if (!silent) {
    dataError.value = ''
    dataNotice.value = ''
  }
  try {
    const r = await checkForUpdate(force)
    if (r.current) dataCurrent.value = r.current
    dataRemote.value = r.remote
    dataHasUpdate.value = r.hasUpdate
    // 静默检查只负责点亮红点，任何提示都不弹
    if (silent) return
    if (r.error) dataError.value = r.error
    else if (!r.hasUpdate) dataNotice.value = r.skipped ? '刚刚已经检查过了。' : '已是最新的离线数据。'
  } catch (e: any) {
    if (!silent) dataError.value = e?.message || '检查更新失败'
  } finally {
    dataChecking.value = false
  }
}

function openDataSheet(): void {
  if (!CAN_UPDATE_DATA) return
  dataSheetOpen.value = true
  dataError.value = ''
  dataNotice.value = ''
  refreshDataInfo()
  // 用户主动打开就算一次显式检查，不受 7 天节流限制
  checkData(true)
}

async function doDataUpdate(): Promise<void> {
  const m = dataRemote.value
  if (!m || dataApplying.value) return
  dataApplying.value = true
  dataError.value = ''
  dataNotice.value = ''
  dataProgress.value = '正在下载…'
  try {
    await applyDataUpdate(m, (p) => {
      if (p.phase === 'download') {
        dataProgress.value = p.total ? `正在下载 ${Math.round((p.done / p.total) * 100)}%` : '正在下载…'
      } else if (p.phase === 'verify') {
        dataProgress.value = '正在校验完整性…'
      } else {
        dataProgress.value = '正在写入本地…'
      }
    })
    dataHasUpdate.value = false
    dataNotice.value = '数据已更新，立即生效。'
    // applyDataUpdate 会 resetStaticCache 把层重置回 builtin，必须立刻重读索引
    // 才会重新识别 remote 层；否则界面已显示“已更新”，查询仍读内置旧数据直到重启
    try {
      staticIndex.value = await loadStaticIndex()
    } catch {
      /* 索引读取失败时保留旧缓存，用户重开应用仍可恢复 */
    }
    await refreshDataInfo()
  } catch (e: any) {
    dataError.value = e?.message || '更新失败'
  } finally {
    dataApplying.value = false
    dataProgress.value = ''
  }
}

async function doDataReset(): Promise<void> {
  if (dataApplying.value) return
  dataApplying.value = true
  dataError.value = ''
  dataNotice.value = ''
  try {
    await resetToBuiltin()
    dataHasUpdate.value = false
    dataRemote.value = null
    dataNotice.value = '已恢复应用内置数据。'
    staticIndex.value = await loadStaticIndex().catch(() => null)
    await refreshDataInfo()
  } catch (e: any) {
    dataError.value = e?.message || '恢复失败'
  } finally {
    dataApplying.value = false
  }
}


// 本地偏好：收藏 / 去过（localStorage，桌面与移动端通用）
const favorites = ref<string[]>([])
const visited = ref<string[]>([])
const hideVisited = ref(false)

function isFav(c: { province: string; city: string; county: string }): boolean {
  return favorites.value.includes(placeKey(c))
}
function isVisited(c: { province: string; city: string; county: string }): boolean {
  return visited.value.includes(placeKey(c))
}
function toggleIn(list: string[], key: string): string[] {
  return list.includes(key) ? list.filter((x) => x !== key) : [...list, key]
}
function toggleFav(c: { province: string; city: string; county: string }) {
  favorites.value = toggleIn(favorites.value, placeKey(c))
  saveKeys('favorites', favorites.value)
}
function toggleVisited(c: { province: string; city: string; county: string }) {
  visited.value = toggleIn(visited.value, placeKey(c))
  saveKeys('visited', visited.value)
}

/** 记住这次查询，下次打开直接恢复 */
function rememberQuery() {
  const o = origin.value.trim()
  if (!o) return
  saveLastQuery({ origin: o, hours: hours.value, date: dateStr.value || '' })
  // 同步内存态：否则移动端回首页后「最近查询」还是上一次会话的旧值（甚至一直不出现）
  lastQuery.value = { origin: o, hours: hours.value }
}
const errorMsg = ref('')
const notice = ref('')
const sharePath = ref('')

const suggestions = ref<CityHit[]>([])
const showSuggest = ref(false)
const activePlace = ref<string | null>(null)
const drawerPlace = ref<string | null>(null)
const sortBy = ref<'time' | 'price' | 'trains'>('time')
const dataset = ref({ stations: 0, cities: 0, od_cache_entries: 0 })
const showCost = ref(false)

let suggestTimer: number | undefined
let unsubscribe: (() => void) | null = null

const maxMinutes = computed(() => Math.round(hours.value * 60))

/** 实际出发站数：12306 按城市返回，一个代表站能带出同城多站的车次 */
const departureCount = computed(() => {
  const q = result.value?.query as any
  if (q?.departures?.length) return q.departures.length
  return q?.origin_stations?.length ?? 0
})

const originPoint = computed(() => {
  const c = result.value?.query.origin_center
  if (!c) return null
  return { name: result.value!.query.origin, lng: c[0], lat: c[1] }
})

const flatCards = computed(() => {
  const r = result.value
  if (!r) return [] as Array<{
    province: string
    city: string
    county: string
    minutes: number
    price: number | null
    stationCount: number
    trainCount: number
    stations: any[]
    discount: number | null
  }>
  const out = []
  for (const g of r.groups) {
    for (const c of g.cities) {
      for (const co of c.counties) {
        const best = co.stations[0]
        out.push({
          province: g.province,
          city: c.city,
          county: co.county,
          minutes: co.minutes,
          price: co.price,
          stationCount: co.stations.length,
          trainCount: co.stations.reduce((s, x) => s + x.train_count, 0),
          stations: co.stations,
          firstDep: co.stations.map((s: any) => s.first_dep).filter(Boolean).sort()[0] || '',
          lastDep: co.stations.map((s: any) => s.last_dep).filter(Boolean).sort().slice(-1)[0] || '',
          discount: co.stations.map((s: any) => s.discount).filter(Boolean).sort()[0] || null,
        })
      }
    }
  }
  const cmp = {
    time: (a: any, b: any) => a.minutes - b.minutes,
    price: (a: any, b: any) => (a.price ?? 1e9) - (b.price ?? 1e9),
    trains: (a: any, b: any) => b.trainCount - a.trainCount,
  }[sortBy.value]
  return out.sort(cmp)
})

// 只看想去 / 隐藏去过，都作用在列表上
const visibleCards = computed(() => {
  let list = flatCards.value
  if (hideVisited.value) list = list.filter((c) => !isVisited(c))
  return list
})

const groupedCards = computed(() => {
  const map = new Map<string, typeof flatCards.value>()
  for (const c of visibleCards.value) {
    if (!map.has(c.province)) map.set(c.province, [])
    map.get(c.province)!.push(c)
  }
  return [...map.entries()].map(([province, cards]) => {
    const prices = cards.map((c) => c.price).filter((p): p is number => typeof p === 'number' && p > 0)
    return {
      province,
      cards,
      // 省级摘要必须取全省所有卡片的最小值：按票价/车次排序时 cards[0] 不一定是“最快”，
      // 按车程排序时 cards[0] 也不一定是最便宜
      fastest: Math.min(...cards.map((c) => c.minutes)),
      minPrice: prices.length ? Math.min(...prices) : null,
    }
  })
})

const drawerCard = computed(() => flatCards.value.find((c) => c.county === drawerPlace.value) || null)

/** 抽屉里的天气状态：离线/加载中/失败/有数据，四态由模板分别呈现 */
const drawerWeather = computed<WeatherPoint | null>(() => {
  const c = drawerCard.value
  if (!c) return null
  return weatherByPlace.value.get(cardWeatherKey(c)) || null
})
/** 移动端列表用：整批天气的状态（抽屉那个是按单个县的） */
const listWeatherState = computed<'ok' | 'loading' | 'offline' | 'none'>(() => {
  if (runtime.value && runtime.value.weather_available === false) return 'offline'
  if (weatherByPlace.value.size) return 'ok'
  if (weatherLoading.value) return 'loading'
  if (typeof navigator !== 'undefined' && !navigator.onLine) return 'offline'
  // 兜底是「没有天气」而不是「加载中」：请求压根没发出去时 loading 恒为 false，
  // 旧写法会让界面永远停在「天气加载中…」（踩过）
  return 'none'
})

const drawerWeatherState = computed<'offline' | 'loading' | 'error' | 'ok' | 'none'>(() => {
  if (!drawerCard.value) return 'none'
  if (runtime.value && runtime.value.weather_available === false) return 'offline'
  if (drawerWeather.value) return 'ok'
  if (weatherLoading.value) return 'loading'
  // 加载已结束仍没有这个县的天气（上游部分批次失败/返回空）时不能再显示“加载中…”
  return 'error'
})

const sliderBg = computed(() => {
  const pct = ((hours.value - 1) / 4) * 100
  return `linear-gradient(90deg, var(--accent) ${pct}%, var(--line-strong) ${pct}%)`
})

const progressPct = computed(() => {
  if (!progress.value.total) return busy.value ? 6 : 0
  return Math.min(100, Math.round((progress.value.done / progress.value.total) * 100))
})

function fmtMinutes(m: number) {
  if (m < 60) return `${m} 分`
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}

function onOriginInput() {
  window.clearTimeout(suggestTimer)
  const q = origin.value.trim()
  if (!q) {
    suggestions.value = []
    return
  }
  suggestTimer = window.setTimeout(async () => {
    try {
      if (STATIC_MODE) {
        // 静态模式：只从内置城市清单里匹配
        const all = staticIndex.value?.cities || []
        const items = all
          .filter((c) => c.city.startsWith(q))
          .slice(0, 8)
          .map((c) => ({ name: c.city, city: c.city, province: '' }))
        suggestions.value = items as any
        showSuggest.value = items.length > 0
        return
      }
      const res = await searchCities(q)
      suggestions.value = res.items
      showSuggest.value = res.items.length > 0
    } catch {
      suggestions.value = []
    }
  }, 220)
}

function pickCity(name: string) {
  origin.value = name
  showSuggest.value = false
}

function toggleType(key: string) {
  const i = types.value.indexOf(key)
  if (i >= 0) {
    if (types.value.length === 1) return
    types.value.splice(i, 1)
  } else {
    types.value.push(key)
  }
}

function handleEvent(evt: ProgressEvent) {
  if (evt.message) progress.value.message = evt.message
  if (typeof evt.done === 'number') progress.value.done = evt.done
  if (typeof evt.total === 'number') progress.value.total = evt.total
  // 渐进结果：backend 每 8 条线路回传一次已发现的点，先近后远
  if (Array.isArray((evt as any).points) && !result.value) {
    livePoints.value = (evt as any).points
  }

  // 用"已用时间 / 已完成数"推算剩余，比固定文案诚实得多
  const { done, total } = progress.value
  if (done >= 3 && total > done) {
    const perItem = (Date.now() - startedAt) / 1000 / done
    etaSeconds.value = Math.round(perItem * (total - done))
  } else {
    etaSeconds.value = 0
  }
  if (evt.phase === 'blocked') {
    notice.value = '12306 暂时限制了本机访问，已展示已获取的部分结果。建议稍后再试。'
  }
  if (evt.phase === 'done' || evt.phase === 'failed') {
    // 服务内部先发一条不带 result 的 done（仅进度 100%），随后 TaskHub 才带结果发最终事件。
    // 不能在这里提前 busy=false，否则结果到达前会闪一下“首页引导/空状态”，还会多跑一次收尾。
    if (evt.phase === 'done' && evt.result === undefined && evt.error === undefined) return
    busy.value = false
    if (evt.error) {
      errorMsg.value = evt.error.message
    }
    if (evt.result) {
      result.value = evt.result
      trackSearch()
      if (isMobile.value) sidebarOpen.value = false
      weatherByPlace.value = new Map()
      weatherFailed.value = false
      rememberQuery()
      prefetchWeather()
      const s = evt.result.stats
      if (s.blocked) notice.value = '部分线路因访问限制未能查询，结果可能不完整。'
      else if (s.offline_miss && s.county_count === 0)
        notice.value = '离线模式下没有这座城市的时刻表数据。请关闭离线模式联网查询，或换一座已缓存的城市。'
      else if (s.cached) notice.value = '本次结果来自本地缓存，可点击「重新查询」获取最新数据。'
      else notice.value = ''
    }
    fetchStats().then((d) => (dataset.value = d)).catch(() => {})
  }
}

async function runSearch(force = false) {
  if (busy.value) return
  errorMsg.value = ''
  notice.value = ''
  sharePath.value = ''
  showSuggest.value = false
  busy.value = true
  startedAt = Date.now()
  etaSeconds.value = 0
  progress.value = { done: 0, total: 0, message: '正在建立会话…' }
  result.value = null
  livePoints.value = []
  // 作废上一次仍在飞的天气请求（否则新城市查询会被旧城市的迟到响应覆盖）
  weatherSeq += 1
  weatherLoading.value = false

  unsubscribe?.()
  unsubscribe = null

  // 移动端静态模式：无后端，直接读打包进 APK 的只读数据
  if (STATIC_MODE) {
    try {
      if (!staticIndex.value) staticIndex.value = await loadStaticIndex()
      const hit = staticIndex.value.cities.find((c) => c.city.startsWith(origin.value.trim()))
      if (!hit) {
        throw new Error(`静态数据里没有「${origin.value.trim()}」，可试试：${staticIndex.value.cities
          .slice(0, 6)
          .map((c) => c.city)
          .join('、')}`)
      }
      const r = await loadStaticResult(hit, hours.value)
      result.value = r
      trackSearch()
      busy.value = false
      rememberQuery()
      // 静态模式没有后端事件回调，天气要自己触发一次，否则列表永远没有天气
      weatherByPlace.value = new Map()
      weatherFailed.value = false
      prefetchWeather()
      // 结果就绪后才转场：查询失败不把用户带到一个空结果页
      mobileView.value = 'results'
    } catch (e: any) {
      busy.value = false
      errorMsg.value = e?.message || '静态数据读取失败'
    }
    return
  }

  try {
    const { task_id } = await createReach({
      origin: origin.value.trim(),
      max_minutes: maxMinutes.value,
      date: dateStr.value || null,
      train_types: types.value,
      force_refresh: force,
    })
    unsubscribe = subscribeTask(task_id, handleEvent, (err) => {
      busy.value = false
      errorMsg.value = err.message
    })
  } catch (e: any) {
    busy.value = false
    errorMsg.value = e?.message || '查询失败'
  }
}

function openCard(place: string) {
  activePlace.value = place
  drawerPlace.value = place
}

function closeDrawer() {
  drawerPlace.value = null
  activePlace.value = null
}

// ---- 在线更新 ----
const updateInfo = ref<UpdateInfo | null>(null)
const updateOpen = ref(false)
const updateStatus = ref<'idle' | 'downloading' | 'ready' | 'failed'>('idle')
const updateProgress = ref(0)
const updateError = ref('')
const applying = ref(false)
let updateTimer = 0

async function probeUpdate() {
  try {
    const info = await checkUpdate()
    if (info.ok && info.has_update) updateInfo.value = info
  } catch {
    /* 检查失败不打扰用户 */
  }
}

function stopUpdateTimer() {
  if (updateTimer) {
    window.clearInterval(updateTimer)
    updateTimer = 0
  }
}

async function startUpdate() {
  const pkg = updateInfo.value?.package
  updateOpen.value = true
  updateError.value = ''
  if (!pkg?.url) {
    updateStatus.value = 'failed'
    updateError.value = '更新清单里没有下载地址，请手动下载'
    return
  }
  if (updateStatus.value === 'downloading') return
  stopUpdateTimer()
  applying.value = false
  try {
    updateStatus.value = 'downloading'
    updateProgress.value = 0
    await downloadUpdate(pkg)
    let pollFails = 0
    updateTimer = window.setInterval(async () => {
      try {
        const st = await getUpdateState()
        pollFails = 0
        updateProgress.value = st.progress
        if (st.status === 'ready' || st.status === 'failed') {
          stopUpdateTimer()
          updateStatus.value = st.status
          updateError.value = st.error
        }
      } catch {
        // 进度接口偶发失败不能让状态永远停在「正在下载…」
        pollFails += 1
        if (pollFails >= 5) {
          stopUpdateTimer()
          updateStatus.value = 'failed'
          updateError.value = '读取更新进度失败，请重试'
        }
      }
    }, 400)
  } catch (e) {
    updateStatus.value = 'failed'
    updateError.value = e instanceof Error ? e.message : String(e)
  }
}

function retryUpdate() {
  if (updateStatus.value === 'downloading') return
  stopUpdateTimer()
  updateStatus.value = 'idle'
  updateProgress.value = 0
  updateError.value = ''
  startUpdate()
}

function dismissUpdate() {
  stopUpdateTimer()
  updateOpen.value = false
  updateStatus.value = 'idle'
  updateProgress.value = 0
  updateError.value = ''
  updateInfo.value = null
}

async function restartToApply() {
  applying.value = true
  try {
    await applyUpdate()
  } catch (e) {
    applying.value = false
    updateError.value = e instanceof Error ? e.message : String(e)
  }
}

// ---- 设置 / 菜单 / 快捷键 / 关于 ----
const settingsOpen = ref(false)
const settings = ref<AppSettings | null>(null)
const clearing = ref(false)
const exporting = ref(false)

// 天气：不再做地图叠层，改为悬停站点时在侧边栏展示该县详情。
// 联网默认可用，离线默认关闭（抽屉里给一句提示）。
const runtime = ref<{ offline: boolean; weather_available: boolean } | null>(null)
const weatherByPlace = ref<Map<string, WeatherPoint>>(new Map())
const weatherLoading = ref(false)
const weatherFailed = ref(false)
let weatherSeq = 0
const settingsError = ref('')
const dataDirInput = ref('')
const saving = ref(false)
const needRestart = ref(false)
// 版本由 vite.config.ts 从根目录 version.json 注入，避免写死不同步
const APP_VERSION = __APP_VERSION__
const APP_AUTHOR = '呆呆呆呆带鱼（Loker2077）'
const APP_CONTACT = 'https://gitee.com/loker2077/the-passenger'
const APP_EMAIL = '512458803@qq.com'

async function openSettings() {
  settingsOpen.value = true
  settingsError.value = ''
  try {
    const s = await getSettings()
    settings.value = s
    dataDirInput.value = s.data_dir
  } catch (e) {
    settingsError.value = e instanceof Error ? e.message : String(e)
  }
}

function closeSettings() {
  settingsOpen.value = false
  needRestart.value = false
}

/** 预取当前结果所有县市的天气（一次批量请求，后端 30 分钟缓存兜底）。
 *  联网时自动执行，离线则跳过 —— 所以界面上不再需要天气开关。 */
async function prefetchWeather() {
  const pts = result.value?.points || []
  if (!pts.length || runtime.value?.weather_available === false) return
  if (weatherByPlace.value.size) return

  // 请求序号：换城市后旧请求还在飞时，允许新请求顶掉它；旧结果回来后直接丢弃
  const seq = ++weatherSeq
  weatherLoading.value = true
  weatherFailed.value = false
  try {
    // 列表只展示到「市」，天气也只需要每个区县一个代表点。
    // 之前按站点坐标去重，深圳 3 小时就有 58 个坐标；按区县去重后通常只剩二三十个，
    // 一个批次就能取完，不必等十几秒。
    const uniq = new Map<string, [number, number]>()
    for (const p of pts) {
      const k = coordKey(p.lng, p.lat)
      if (!uniq.has(k)) uniq.set(k, [p.lng, p.lat])
    }
    const coords = [...uniq.values()]
    // APK 是静态包没有后端，直连 Open-Meteo；桌面端走服务端（带缓存）
    const res = STATIC_MODE ? await fetchWeatherDirect(coords) : await fetchWeather(coords)
    if (seq !== weatherSeq) return
    const byCoord = new Map(res.points.map((w) => [coordKey(w.lng, w.lat), w]))
    // 用「省|市|县」复合键，不用县名：同名区县跨市会串天气
    const m = buildWeatherMap(pts, byCoord)
    weatherByPlace.value = m
    if (!m.size) weatherFailed.value = true
  } catch {
    if (seq === weatherSeq) weatherFailed.value = true
  } finally {
    if (seq === weatherSeq) weatherLoading.value = false
  }
}

async function onClearCache(scope: 'results' | 'all') {
  clearing.value = true
  settingsError.value = ''
  try {
    const r = await clearCache(scope)
    settings.value = await getSettings()
    notice.value =
      scope === 'all'
        ? `已清空全部缓存（${r.deleted} 条），下次查询需要重新联网搜集`
        : `已清空结果缓存（${r.deleted} 条），时刻表仍保留`
    result.value = null
  } catch (e) {
    settingsError.value = e instanceof Error ? e.message : String(e)
  } finally {
    clearing.value = false
  }
}

async function onExportDiagnostics() {
  exporting.value = true
  settingsError.value = ''
  try {
    const r = await exportDiagnostics()
    notice.value = `诊断文件已保存到 ${r.path}`
  } catch (e) {
    settingsError.value = e instanceof Error ? e.message : String(e)
  } finally {
    exporting.value = false
  }
}

async function applySettings() {
  if (!settings.value) return
  saving.value = true
  settingsError.value = ''
  try {
    const patch: Partial<AppSettings> = {
      auto_update: settings.value.auto_update,
      offline: settings.value.offline,
    }
    if (dataDirInput.value.trim() && dataDirInput.value.trim() !== settings.value.data_dir) {
      patch.data_dir = dataDirInput.value.trim()
    }
    const r = await saveSettings(patch)
    if (r.restart_required) {
      needRestart.value = true
      settingsError.value = ''
    }
    settings.value = await getSettings()
    dataDirInput.value = settings.value.data_dir
    // 离线开关是热生效的：同步刷新 runtime，否则从离线切回联网后天气仍按“不可用”被跳过
    if (!STATIC_MODE) fetchRuntime().then((r) => (runtime.value = r)).catch(() => {})
  } catch (e) {
    settingsError.value = e instanceof Error ? e.message : String(e)
  } finally {
    saving.value = false
  }
}

async function doRestart() {
  try {
    await restartApp()
  } catch (e) {
    settingsError.value = e instanceof Error ? e.message : String(e)
  }
}

// ---- 一键分享图 ----
const mapRef = ref<any>(null)

async function openFolder() {
  try {
    await openShareFolder()
  } catch (e) {
    notice.value = e instanceof Error ? e.message : '打开文件夹失败'
  }
}

async function exportShareImage() {
  if (!result.value) return
  const mapUrl = mapRef.value?.exportImage?.() || null
  const q = result.value.query
  const s = result.value.stats

  const W = 1080
  const headerH = 180
  const mapH = 840
  const statsH = 160
  const footerH = 90
  const H = headerH + mapH + statsH + footerH

  const canvas = document.createElement('canvas')
  canvas.width = W
  canvas.height = H
  const ctx = canvas.getContext('2d')
  if (!ctx) return

  ctx.fillStyle = '#f7f3ec'
  ctx.fillRect(0, 0, W, H)

  ctx.textAlign = 'center'
  ctx.textBaseline = 'alphabetic'
  ctx.fillStyle = '#221f1b'
  ctx.font = 'bold 62px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillText(`${q.origin} · ${Math.round(q.max_minutes / 60)} 小时高铁圈`, W / 2, 92)
  ctx.font = '28px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillStyle = '#867e73'
  ctx.fillText(`共 ${s.county_count ?? 0} 个县市可直达 · ${q.date} 时刻表`, W / 2, 142)

  if (mapUrl) {
    try {
      const img = await new Promise<HTMLImageElement>((resolve, reject) => {
        const im = new Image()
        im.onload = () => resolve(im)
        im.onerror = reject
        im.src = mapUrl
      })
      const scale = Math.min(mapH / img.height, (W - 40) / img.width)
      const dw = img.width * scale
      const dh = img.height * scale
      ctx.drawImage(img, (W - dw) / 2, headerH + (mapH - dh) / 2, dw, dh)
    } catch {
      /* 地图导出失败就只出文字卡片 */
    }
  }

  const sy = headerH + mapH
  const stats: [string, string][] = [
    [String(s.county_count ?? 0), '可达县市'],
    [String(s.station_count ?? 0), '直达车站'],
    [String(s.city_count ?? 0), '覆盖城市'],
  ]
  stats.forEach(([v, label], i) => {
    const x = W * (0.22 + i * 0.28)
    ctx.fillStyle = '#221f1b'
    ctx.font = 'bold 54px "PingFang SC","Microsoft YaHei",sans-serif'
    ctx.fillText(v, x, sy + 72)
    ctx.fillStyle = '#867e73'
    ctx.font = '24px "PingFang SC","Microsoft YaHei",sans-serif'
    ctx.fillText(label, x, sy + 118)
  })

  ctx.fillStyle = '#867e73'
  ctx.font = '22px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillText('高铁旅人 · The Passenger', W / 2, H - 46)
  ctx.font = '18px "PingFang SC","Microsoft YaHei",sans-serif'
  ctx.fillText('数据来自 12306 公开查询，仅供出行参考', W / 2, H - 16)

  const dataUrl = canvas.toDataURL('image/png')
  const filename = `高铁旅人-${q.origin}-${Math.round(q.max_minutes / 60)}小时.png`

  try {
    const saved = await saveShareImage(dataUrl, filename)
    sharePath.value = saved.path
    notice.value = `分享图已保存到 ${saved.path}`
  } catch {
    // 后端保存失败（例如纯浏览器调试），退回 <a download>
    const a = document.createElement('a')
    a.download = filename
    a.href = dataUrl
    a.click()
    notice.value = '分享图已生成，请查看浏览器下载目录'
  }
}

function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    if (settingsOpen.value) closeSettings()
    else closeDrawer()
    return
  }
  // 设置面板打开时不触发搜索类快捷键
  if (settingsOpen.value) return

  if (e.key === '/' && document.activeElement?.tagName !== 'INPUT') {
    e.preventDefault()
    document.getElementById('origin-input')?.focus()
    return
  }
  if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
    e.preventDefault()
    runSearch(false)
    return
  }
  if (!e.ctrlKey && !e.metaKey && !e.altKey && e.shiftKey === false) {
    const n = Number(e.key)
    if (n >= 1 && n <= 5) {
      hours.value = n
    }
  }
}

onMounted(() => {
  // 恢复本地偏好与上次查询
  favorites.value = loadKeys('favorites')
  visited.value = loadKeys('visited')

  if (STATIC_MODE) {
    // 无后端：只加载静态索引，不做统计检查
    loadStaticIndex()
      .then((d) => (staticIndex.value = d))
      .catch(() => {})
    refreshDataInfo()
    // 静默看一眼有没有新数据包：7 天最多一次，有新版只在底部入口点个红点。
    // 网页 PWA 没有自助更新通道（同域清单是构建时烤进去的），不做无意义的“检查”。
    if (CAN_UPDATE_DATA) checkData(false, true)
  } else {
    fetchStats().then((d) => (dataset.value = d)).catch(() => {})
    fetchRuntime()
      .then((r) => (runtime.value = r))
      .catch(() => {})
    setTimeout(probeUpdate, 1500)
  }
  window.addEventListener('keydown', onKey)

  // Android 物理返回键：从后往前问，先关最上层（抽屉/选择器/抽屉），最后才是结果页回查询页。
  // 全部未命中时 handleBack 返回 false，由 backButton.ts 退出应用。
  const regBack = (fn: () => boolean) => backUnsubs.push(pushBackHandler(fn))
  regBack(() => {
    if (mobileView.value !== 'results') return false
    mobileView.value = 'home'
    return true
  })
  regBack(() => {
    if (drawerPlace.value === null) return false
    closeDrawer()
    return true
  })
  regBack(() => {
    if (!settingsOpen.value) return false
    closeSettings()
    return true
  })
  regBack(() => {
    if (!pickerOpen.value) return false
    pickerOpen.value = false
    return true
  })
  regBack(() => {
    if (!appearanceOpen.value) return false
    appearanceOpen.value = false
    return true
  })
  regBack(() => {
    if (!dataSheetOpen.value) return false
    dataSheetOpen.value = false
    return true
  })

  // 支持 ?q=深圳&h=3&auto=1 这类深链，方便分享具体一次查询
  const params = new URLSearchParams(location.search)
  const hasDeepLink = !!(params.get('q') || params.get('d') || params.get('h'))
  // 没有深链时，恢复上次查的城市/时长/日期，省得每次重选
  if (!hasDeepLink) {
    const last = loadLastQuery()
    if (last) {
      origin.value = last.origin
      hours.value = last.hours
      // 昨天的“上次查询”保存的是更早的日期，超过可查询窗口时直接回退默认（明天），
      // 否则用户一打开就带着过期日期点查询，必被后端拒绝
      if (validDate(last.date)) dateStr.value = last.date
      // 移动端查询页的「继续查看」入口用它，不自动跳页
      lastQuery.value = { origin: last.origin, hours: last.hours }
    }
  }
  if (params.get('q')) origin.value = params.get('q')!
  if (params.get('h')) {
    // 只接受 1–5 的整数小时；旧的分享链接可能带 2.5/6 这类值，一律夹到 1–5
    const h = Math.round(Number(params.get('h')))
    hours.value = h >= 1 && h <= 5 ? h : 3
  }
  if (params.get('d')) {
    const d = params.get('d')
    if (validDate(d)) dateStr.value = d
  }
  if (params.get('auto') === '1') setTimeout(() => runSearch(false), 300)
})

onBeforeUnmount(() => {
  stopUpdateTimer()
  for (const off of backUnsubs) off()
  backUnsubs.length = 0
  unsubscribe?.()
  window.removeEventListener('keydown', onKey)
})
</script>

<template>
  <!--
    移动端（静态包）走独立的两页结构：查询页只放查询，结果页只放结果。
    桌面端与「移动端但连着后端」的情况完全沿用原来的单屏布局，互不影响。
  -->
  <div v-if="isMobile && STATIC_MODE" class="mobile-shell">
    <MobilePager :open="mobileView === 'results'" @close="backToHome">
      <template #home>
        <MobileHome
          :origin="origin"
          :hours="hours"
          :busy="busy"
          :error="errorMsg"
          :notice="notice"
          :city-count="staticIndex ? staticIndex.cities.length : 0"
          :generated-at="staticIndex ? staticIndex.generated_at : ''"
          :data-summary="dataSummary"
          :has-data-update="dataHasUpdate"
          :has-last="!!lastQuery"
          :last-label="lastLabel"
          :appearance="THEME_LABEL[themeMode]"
          :can-update-data="CAN_UPDATE_DATA"
          @search="onMobileSearch"
          @pick="onMobilePick"
          @set-hours="onMobileSetHours"
          @open-picker="pickerOpen = true"
          @open-data="openDataSheet"
          @resume="onMobileResume"
          @open-appearance="appearanceOpen = true"
        />
      </template>

      <template #results>
        <MobileResults
          v-if="result"
          :result="result"
          :origin="origin"
          :hours="hours"
          :weather="weatherByPlace"
          :weather-state="listWeatherState"
          :busy="busy"
          @back="backToHome"
          @edit="editQuery"
        />
        <div v-else class="mr-placeholder">正在准备结果…</div>
      </template>
    </MobilePager>

    <MobileCityPicker
      :open="pickerOpen"
      :current="origin"
      :cities="mobileCities"
      @close="pickerOpen = false"
      @pick="onMobilePick"
    />

    <DataUpdateSheet
      v-if="CAN_UPDATE_DATA"
      :open="dataSheetOpen"
      :current="dataCurrent"
      :remote="dataRemote"
      :has-update="dataHasUpdate"
      :checking="dataChecking"
      :applying="dataApplying"
      :progress-text="dataProgress"
      :error="dataError"
      :notice="dataNotice"
      @close="dataSheetOpen = false"
      @check="checkData(true)"
      @apply="doDataUpdate"
      @reset="doDataReset"
    />

    <MobileAppearanceSheet
      :open="appearanceOpen"
      :mode="themeMode"
      @close="appearanceOpen = false"
      @pick="onPickTheme"
    />
  </div>

  <div v-else class="app-shell">
    <header class="topbar">
      <div class="brand">
        <h1>高铁旅人</h1>
        <span class="latin">The Passenger</span>
        <span class="tag">以车程丈量周末，而不是公里</span>
      </div>
      <div class="meta-pill">
        <span v-if="dataset.stations">
          <span class="num">{{ dataset.stations.toLocaleString() }}</span> 座车站已收录
        </span>
        <button class="gear" title="设置（快捷键 /）" @click="openSettings">设置</button>
      </div>
    </header>

    <div class="main">
      <aside class="sidebar">
        <!-- 移动端：收起时只留一行摘要，避免筛选面板占掉半个屏幕 -->
        <button v-if="isMobile" class="sidebar-toggle" @click="sidebarOpen = !sidebarOpen">
          <span class="st-main">{{ origin || '选择出发地' }} · {{ hours }} 小时</span>
          <span class="st-act">{{ sidebarOpen ? '收起' : '修改' }}</span>
        </button>
        <div class="sidebar-body" :class="{ collapsed: isMobile && !sidebarOpen }">
        <div>
          <div class="field-label">出发地</div>
          <div class="city-input">
            <input
              id="origin-input"
              v-model="origin"
              placeholder="城市名，如 深圳"
              @input="onOriginInput"
              @focus="showSuggest = suggestions.length > 0"
              @keyup.enter="runSearch()"
            />
            <div v-if="showSuggest" class="suggest">
              <div
                v-for="c in suggestions"
                :key="c.name"
                class="suggest-item"
                @mousedown.prevent="pickCity(c.name)"
              >
                <span>{{ c.name }}</span>
                <span class="sub">{{ c.province }} · {{ c.station_count }} 站</span>
              </div>
            </div>
          </div>
          <div class="quick-cities">
            <button
              v-for="c in QUICK"
              :key="c"
              class="chip"
              :class="{ on: origin === c }"
              @click="pickCity(c)"
            >
              {{ c }}
            </button>
          </div>
        </div>

        <div>
          <div class="field-label">直达时长上限</div>
          <div class="time-big">
            <span class="num">{{ hours }}</span>
            <span class="unit">小时以内</span>
          </div>
          <input
            v-model.number="hours"
            type="range"
            min="1"
            max="5"
            step="1"
            :style="{ background: sliderBg }"
          />
          <div class="time-hint">只看 {{ hours }} 小时内能直达的车次</div>
        </div>

        <div>
          <div class="field-label">出发日期</div>
          <input
            v-model="dateStr"
            type="date"
            :min="dateMin"
            :max="dateMax"
            style="
              width: 100%;
              padding: 8px 10px;
              border: 1px solid var(--line-strong);
              border-radius: 9px;
              background: var(--paper-2);
              color: var(--ink);
              font-size: 13px;
            "
          />
          <div class="quick-cities" style="margin-top: 10px">
            <button
              v-for="t in TYPE_OPTIONS"
              :key="t.key"
              class="chip"
              :class="{ on: types.includes(t.key) }"
              @click="toggleType(t.key)"
            >
              {{ t.label }}
            </button>
          </div>
        </div>

        <button class="primary-btn" :disabled="busy" @click="runSearch(false)">
          {{ busy ? '正在沿途打听…' : '看看能去哪儿' }}
        </button>

        <div v-if="busy" class="progress-box">
          <div style="display: flex; justify-content: space-between">
            <span>{{ progress.message || '查询中' }}</span>
            <span>{{ progressPct }}%</span>
          </div>
          <div class="progress-track">
            <div class="progress-fill" :style="{ width: progressPct + '%' }"></div>
          </div>
          <div style="color: var(--muted)">
            <span v-if="etaSeconds > 0">预计还需 {{ fmtMinutes(Math.ceil(etaSeconds / 60)) }} · </span>
            <template v-if="livePoints.length">
              已找到 {{ livePoints.length }} 个车站并画在地图上，可以边等边看。
            </template>
            <template v-else>首次查询某座城市需要逐城核对时刻表，之后会走本地缓存。</template>
          </div>
        </div>

        <div v-if="errorMsg" class="notice">{{ errorMsg }}</div>
        <div v-else-if="notice" class="notice">
          {{ notice }}
          <button v-if="sharePath" class="notice-link" @click="openFolder">打开文件夹</button>
        </div>

        <!-- 移动端：离线数据版本 + 更新入口（桌面端走设置面板，这里不显示） -->
        <button v-if="CAN_UPDATE_DATA" class="data-entry" @click="openDataSheet">
          <span class="de-left">
            <span class="de-title">离线数据</span>
            <span class="de-meta">{{ dataSummary }}</span>
          </span>
          <span class="de-right">
            <span v-if="dataHasUpdate" class="de-new">有新数据</span>
            <span class="de-chev">›</span>
          </span>
        </button>

        <!-- 静态数据里没有"实际出发站"统计，这一格为 0 时直接不显示，
             免得用户看到"发车站 0"以为查询失败 -->
        <div
          v-if="result"
          class="stat-grid"
          :style="{ gridTemplateColumns: `repeat(${departureCount > 0 ? 3 : 2}, 1fr)` }"
        >
          <div class="stat">
            <div class="v">{{ result.stats.station_count }}</div>
            <div class="k">可达车站</div>
          </div>
          <div class="stat">
            <div class="v">{{ result.stats.county_count }}</div>
            <div class="k">县 / 区</div>
          </div>
          <div v-if="departureCount > 0" class="stat">
            <div class="v">{{ departureCount }}</div>
            <div class="k">发车站</div>
          </div>
        </div>

        <div v-if="result" class="result-meta">
          <div v-if="result.query.departures?.length">
            实际出发站：{{ result.query.departures.map((d: any) => d.name).join('、') }}
          </div>
          <div v-else-if="result.query.origin_stations?.length">
            出发站：{{ result.query.origin_stations.join('、') }}
          </div>
          <div v-if="result.query.fetched_at">抓取于 {{ result.query.fetched_at.replace('T', ' ') }}</div>
          <div v-if="result.query.reference_date">
            时刻表参考 {{ result.query.reference_date }}（跨日复用，车次可能微调）
          </div>
          <button class="link-btn" @click="runSearch(true)">重新查询</button>
        </div>

        <!-- 在线更新：查到新版本才出现，不打扰 -->
        <div v-if="updateInfo" class="update-card">
          <template v-if="!updateOpen">
            <div class="update-title">有新版本 v{{ updateInfo.latest }}</div>
            <button class="update-btn" @click="startUpdate">立即更新</button>
          </template>
          <template v-else>
            <div class="update-title">
              {{ updateStatus === 'ready' ? '已下载完成' : updateStatus === 'failed' ? '更新失败' : '正在下载…' }}
            </div>
            <div class="progress-track" style="margin: 8px 0">
              <div class="progress-fill" :style="{ width: Math.round(updateProgress * 100) + '%' }"></div>
            </div>
            <div v-if="updateError" style="color: var(--accent); font-size: 11px">{{ updateError }}</div>
            <button v-if="updateStatus === 'ready'" class="update-btn" :disabled="applying" @click="restartToApply">
              {{ applying ? '正在替换文件并重启…（约 5 秒）' : '重启以完成更新' }}
            </button>
            <template v-else-if="updateStatus === 'failed'">
              <button class="update-btn" @click="retryUpdate">重试下载</button>
              <button class="update-btn ghost" style="margin-top: 6px" @click="dismissUpdate">关闭</button>
            </template>
            <div v-if="updateStatus === 'ready'" style="font-size: 11px; color: var(--muted); margin-top: 6px">
              会关闭当前窗口，几秒后自动重新打开
            </div>
          </template>
        </div>
        </div>
      </aside>

      <section class="stage">
        <MapPanel
          ref="mapRef"
          :points="result?.points || livePoints"
          :live="busy && !result"
          :origin="originPoint"
          :max-minutes="maxMinutes"
          :active-place="activePlace"
          :isochrones="result?.isochrones || []"
          @select="openCard"
        />

        <MobileResultList
          v-if="isMobile"
          :groups="result?.groups || []"
          :weather="weatherByPlace"
          :weather-state="listWeatherState"
        />

        <ResultList
          v-else
          :has-result="!!result"
          :busy="busy"
          :visible-cards="visibleCards"
          :flat-cards="flatCards"
          :grouped-cards="groupedCards"
          :sort-by="sortBy"
          :hide-visited="hideVisited"
          :active-place="activePlace"
          :is-fav="isFav"
          :is-visited="isVisited"
          @update:sort-by="sortBy = $event"
          @toggle-hide-visited="hideVisited = !hideVisited"
          @show-all="hideVisited = false"
          @open-card="openCard"
          @toggle-fav="toggleFav"
          @toggle-visited="toggleVisited"
          @export-share="exportShareImage"
        />
      </section>
    </div>

    <CountyDrawer
      v-if="drawerCard"
      :card="drawerCard"
      :favorite="isFav(drawerCard)"
      :visited="isVisited(drawerCard)"
      :weather="drawerWeather"
      :weather-state="drawerWeatherState"
      @close="closeDrawer"
      @toggle-fav="toggleFav(drawerCard)"
      @toggle-visited="toggleVisited(drawerCard)"
    />

    <SettingsPanel
      v-if="settingsOpen"
      :settings="settings"
      :data-dir="dataDirInput"
      :saving="saving"
      :error="settingsError"
      :need-restart="needRestart"
      :version="APP_VERSION"
      :author="APP_AUTHOR"
      :email="APP_EMAIL"
      :repo="APP_CONTACT"
      :clearing="clearing"
      :exporting="exporting"
      @close="closeSettings"
      @update:data-dir="dataDirInput = $event"
      @update:auto-update="settings && (settings.auto_update = $event)"
      @update:offline="settings && (settings.offline = $event)"
      @save="applySettings"
      @restart="doRestart"
      @clear-cache="onClearCache"
      @export-diagnostics="onExportDiagnostics"
    />

    <!-- 移动端数据更新抽屉（仅原生 APK；网页 PWA 不出入口） -->
    <DataUpdateSheet
      v-if="CAN_UPDATE_DATA"
      :open="dataSheetOpen"
      :current="dataCurrent"
      :remote="dataRemote"
      :has-update="dataHasUpdate"
      :checking="dataChecking"
      :applying="dataApplying"
      :progress-text="dataProgress"
      :error="dataError"
      :notice="dataNotice"
      @close="dataSheetOpen = false"
      @check="checkData(true)"
      @apply="doDataUpdate"
      @reset="doDataReset"
    />

  </div>
</template>

<style scoped>
/* 移动端「离线数据」入口：一行，不喧宾夺主，但有新版时能一眼看见 */
.data-entry {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  width: 100%;
  padding: 10px 12px;
  border: 1px dashed var(--line-strong);
  border-radius: 10px;
  background: transparent;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
}
.data-entry:active {
  background: var(--paper-2);
}
.de-left {
  display: flex;
  flex-direction: column;
  gap: 2px;
  min-width: 0;
}
.de-title {
  font-size: 12px;
  color: var(--ink-2);
}
.de-meta {
  font-size: 11px;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.de-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: none;
}
.de-new {
  font-size: 11px;
  color: #fff;
  background: var(--teal);
  border-radius: 999px;
  padding: 2px 8px;
}
.de-chev {
  color: var(--muted);
  font-size: 15px;
}

.update-card {
  margin-top: 18px;
  padding: 12px;
  border: 1px solid var(--line-strong);
  border-radius: 10px;
  background: rgba(255, 255, 255, 0.5);
}
.update-title {
  font-size: 12px;
  color: var(--ink);
  margin-bottom: 8px;
}
.update-btn {
  width: 100%;
  padding: 7px 10px;
  border: 1px solid var(--line-strong);
  border-radius: 8px;
  background: var(--control);
  color: var(--control-ink);
  font-size: 12px;
  cursor: pointer;
  font-family: inherit;
}
.update-btn:disabled {
  opacity: 0.6;
  cursor: default;
}
.update-btn.ghost {
  background: transparent;
  color: var(--ink-2);
}
</style>

<style scoped>
.notice-link {
  margin-left: 8px;
  background: none;
  border: none;
  color: var(--teal);
  cursor: pointer;
  text-decoration: underline;
  font-size: 12px;
  padding: 0;
}

</style>
