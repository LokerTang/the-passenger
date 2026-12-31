<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import MapPanel from './components/MapPanel.vue'
import CountyDrawer from './components/CountyDrawer.vue'
import ResultList from './components/ResultList.vue'
import MobileResultList from './components/MobileResultList.vue'
import DataUpdateSheet from './components/DataUpdateSheet.vue'
import MobileAppearanceSheet from './components/mobile/MobileAppearanceSheet.vue'
import MobileSettingsSheet from './components/mobile/MobileSettingsSheet.vue'
import AppUpdateSheet from './components/mobile/AppUpdateSheet.vue'
import BlindBoxSheet from './components/BlindBoxSheet.vue'
import MobilePager from './components/mobile/MobilePager.vue'
import MobileHome from './components/mobile/MobileHome.vue'
import MobileResults from './components/mobile/MobileResults.vue'
import MobileCityPicker from './components/mobile/MobileCityPicker.vue'
import SettingsPanel from './components/SettingsPanel.vue'
import TransferList from './components/TransferList.vue'
import { trackTheme } from './analytics'
import { loadStaticIndex, type StaticIndex } from './staticdata'
import { loadLastQuery } from './storage'
import { pushBackHandler } from './backStack'
import {
  cardWeatherKey,
  weatherOn,
  weatherRank,
  type WeatherPoint,
  type WeatherView,
} from './weatherIndex'
import { setThemeMode, themeMode, THEME_LABEL, type ThemeMode } from './theme'
import { fetchStats, openShareFolder } from './api'
import { cardsFromResult, groupCards, type PlaceCard } from './cards'
import { parseDeepLink, validDate } from './queryParams'
import { exportShareImage as saveShareImageFile } from './shareCard'
import { useReachQuery, TYPE_OPTIONS } from './composables/useReachQuery'
import { useWeather } from './composables/useWeather'
import { useOfflineData } from './composables/useOfflineData'
import { useOnlineUpdate } from './composables/useOnlineUpdate'
import { useAppUpdate } from './composables/useAppUpdate'
import { isNativeApp } from './platform'
import { useSettingsPanel } from './composables/useSettingsPanel'
import { APP_AUTHOR, APP_EMAIL, APP_GITEE, APP_GITHUB } from './about'
import { usePlaceMarks } from './composables/usePlaceMarks'
import { useBlindBox } from './composables/useBlindBox'
import { useSnapshot } from './composables/useSnapshot'

// 两行 × 5 个快捷城市（桌面侧栏与移动首页共用同一组）
const QUICK = ['深圳', '广州', '北京', '上海', '杭州', '成都', '邵阳', '常州', '西安', '青岛']

// 移动端静态模式（构建时 VITE_STATIC=1）：无后端，读打包进来的只读数据
const STATIC_MODE = import.meta.env.VITE_STATIC === '1'
// 离线数据更新：原生 APK 与网页 PWA 都开放。网页端清单来自同域/CDN 镜像（带 CORS），
// 数据包来自 Release 附件 —— 数据发布与发版解耦，换数据不必重新部署整个应用。
const CAN_UPDATE_DATA = STATIC_MODE
// 应用内自助更新（APK 下载 + 系统安装器）只在 Android 原生壳开放
const CAN_UPDATE_APP = isNativeApp()

// 移动端布局：<860px 用省→市两级列表；?mobile=1 可强制走移动端布局（验证/截图）
const FORCE_MOBILE =
  typeof location !== 'undefined' && new URLSearchParams(location.search).get('mobile') === '1'
const isMobile = ref(
  FORCE_MOBILE ||
    STATIC_MODE ||
    (typeof window !== 'undefined' && window.matchMedia('(max-width: 860px)').matches),
)
const sidebarOpen = ref(!isMobile.value)
const staticIndex = ref<StaticIndex | null>(null)

// ---- 移动端两页：查询页 / 结果页 ----
const mobileView = ref<'home' | 'results'>('home')
const pickerOpen = ref(false)
const appearanceOpen = ref(false)
const lastQuery = ref<{ origin: string; hours: number } | null>(null)

// 共享提示条 / 分享状态
const notice = ref('')
const sharePath = ref('')
const backUnsubs: Array<() => void> = []

async function ensureStaticIndex(): Promise<StaticIndex> {
  if (!staticIndex.value) staticIndex.value = await loadStaticIndex()
  return staticIndex.value
}

/** 查询结果就绪后的联动（静态直读与后端 SSE 共用） */
function handleResult(_r: unknown): void {
  if (isMobile.value) sidebarOpen.value = false
  // 重置并预取新结果天气（内部按序号丢弃过期响应）
  weather.resetWeather()
  weather.prefetchWeather()
  if (STATIC_MODE) mobileView.value = 'results'
  if (pendingBlindTarget) setTimeout(openPendingBlind, 0)
}

/** 周末去哪儿点「看看车次」后，结果一到就打开对应县抽屉（桌面端是异步到达） */
let pendingBlindTarget: { province: string; city: string; county: string } | null = null
function openPendingBlind(): void {
  const target = pendingBlindTarget
  if (!target) return
  pendingBlindTarget = null
  const hit = flatCards.value.find(
    (x) => x.province === target.province && x.city === target.city && x.county === target.county,
  )
  if (hit) openCard(hit.county)
}

const query = useReachQuery({
  staticMode: STATIC_MODE,
  staticIndex,
  ensureIndex: ensureStaticIndex,
  notice,
  onResult: handleResult,
  onSearchStart: () => {
    weather.resetWeather()
    sharePath.value = ''
  },
  onDone: () => {
    if (!STATIC_MODE) fetchStats().then((d) => (dataset.value = d)).catch(() => {})
  },
  onLastQuery: (q) => {
    lastQuery.value = q
  },
})
const {
  origin,
  hours,
  dateStr,
  dateMin,
  dateMax,
  busy,
  progress,
  progressPct,
  etaSeconds,
  result,
  livePoints,
  liveCards,
  errorMsg,
  suggestions,
  showSuggest,
  maxMinutes,
  onOriginInput,
  pickCity,
  toggleType,
  typeOn,
  runSearch,
  dispose: disposeQuery,
} = query

// 天气：结果就绪后按区县预取；列表/抽屉按 省|市|县 复合键取
const weather = useWeather({ staticMode: STATIC_MODE, result })
const {
  runtime,
  weatherByPlace,
  weatherLoading,
  listWeatherState,
  loadRuntime,
  refreshRuntime,
} = weather

// 离线数据包更新
const offline = useOfflineData({
  reloadIndex: async () => {
    staticIndex.value = await loadStaticIndex()
  },
})
const {
  dataSheetOpen,
  dataCurrent,
  dataRemote,
  dataHasUpdate,
  dataChecking,
  dataApplying,
  dataProgress,
  dataError,
  dataNotice,
  dataSummary,
  refreshDataInfo,
  checkData,
  openDataSheet,
  closeDataSheet,
  doDataUpdate,
  doDataReset,
} = offline

// Android 应用内更新（仅原生壳启用；PWA/桌面端不调用插件）
const {
  appSheetOpen,
  appInfo,
  appHasUpdate,
  appChecking,
  appDownloading,
  appProgress,
  appLoaded,
  appTotal,
  appStatus,
  appError,
  appNotice,
  appPermissionAllowed,
  appCurrentVersion,
  probeAppUpdate,
  openAppSheet,
  closeAppSheet,
  doAppUpdate,
  checkAppUpdateManually,
} = useAppUpdate()

// 桌面端在线更新
const {
  updateInfo,
  updateOpen,
  updateStatus,
  updateProgress,
  updateError,
  applying,
  probeUpdate,
  startUpdate,
  retryUpdate,
  dismissUpdate,
  restartToApply,
} = useOnlineUpdate()

// 收藏 / 去过
const { hideVisited, visited, isFav, isVisited, toggleFav, toggleVisited } = usePlaceMarks()

// 周末去哪儿（盲盒）+ 移动端偏好抽屉
const mobileSettingsOpen = ref(false)
const {
  open: blindOpen,
  loading: blindLoading,
  error: blindError,
  notice: blindNotice,
  origin: blindOrigin,
  hours: blindHours,
  date: blindDate,
  draw: blindDraw,
  shareLink: blindShareLink,
  avoidVisited: blindAvoidVisited,
  openBlindBox,
  closeBlindBox,
  nextBlindBox,
  stepBlindDate,
  setAvoidVisited,
} = useBlindBox({ visited })
const blindCard = computed(() => blindDraw.value?.candidate || null)
const blindFavorite = computed(() => (blindCard.value ? isFav(blindCard.value) : false))
const blindVisited = computed(() => (blindCard.value ? isVisited(blindCard.value) : false))

function openBlindFromUi(): void {
  openBlindBox({ origin: origin.value, hours: hours.value })
}

function toggleBlindFav(): void {
  if (blindCard.value) toggleFav(blindCard.value)
}

function toggleBlindVisited(): void {
  if (blindCard.value) toggleVisited(blindCard.value)
}

async function viewBlindTrips(): Promise<void> {
  const d = blindDraw.value
  if (!d) return
  const c = d.candidate
  closeBlindBox()
  origin.value = blindOrigin.value
  // 放宽过档位时按实际档位查，否则该县可能不在结果里
  hours.value = d.widenedTo
  if (blindDate.value) dateStr.value = blindDate.value
  pendingBlindTarget = { province: c.province, city: c.city, county: c.county }
  await runSearch(false)
  // 静态模式 runSearch 已完成（result 已就绪）；桌面端会在结果到达时由 handleResult 触发
  if (result.value) openPendingBlind()
}

// 结果列表状态
const activePlace = ref<string | null>(null)
const drawerPlace = ref<string | null>(null)
const sortBy = ref<'time' | 'price' | 'trains'>('time')
const dataset = ref({ stations: 0, cities: 0, od_cache_entries: 0 })
const weatherFirst = ref(false) // 桌面端「晴好优先」

// 首次启动离线快照下载（发布包不再内置 snapshot.db）
const {
  snapshotStatus,
  snapshotActive,
  snapshotFailed,
  snapshotProgressPct,
  snapshotTitle,
  snapshotDetail,
  snapshotBusy,
  refreshSnapshot,
  retrySnapshotDownload,
} = useSnapshot({
  onReady: () => {
    fetchStats()
      .then((d) => (dataset.value = d))
      .catch(() => {})
  },
})

// 设置面板（依赖 notice / result / runtime，放在它们之后）
const {
  settingsOpen,
  settings,
  settingsError,
  dataDirInput,
  saving,
  needRestart,
  clearing,
  exporting,
  openSettings,
  closeSettings,
  applySettings,
  onClearCache,
  onExportDiagnostics,
  doRestart,
} = useSettingsPanel({
  staticMode: STATIC_MODE,
  notice,
  onCacheCleared: () => {
    result.value = null
  },
  onRuntimeRefresh: () => {
    refreshRuntime()
  },
})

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

// ---- 结果卡片 ----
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

/** 有正式结果用正式结果；查询进行中先用渐进点渲染（首查等待时列表不再空白） */
const flatCards = computed<PlaceCard[]>(() => {
  if (result.value) return cardsFromResult(result.value, sortBy.value)
  if (busy.value) return liveCards.value
  return []
})
const showLiveList = computed(() => !result.value && busy.value && liveCards.value.length > 0)
const hasResultList = computed(() => !!result.value || showLiveList.value)

const resultDate = computed(() => result.value?.query?.date || '')

/** 某张卡片在目标日期的天气视图（桌面端天气展示与晴好排序共用） */
function wxForCard(c: PlaceCard): WeatherView | null {
  return weatherOn(weatherByPlace.value.get(cardWeatherKey(c)), resultDate.value)
}

// 只看想去 / 隐藏去过 / 晴好优先，都作用在列表上
const visibleCards = computed(() => {
  let list = flatCards.value
  if (hideVisited.value) list = list.filter((c) => !isVisited(c))
  if (weatherFirst.value && weatherByPlace.value.size) {
    // 稳定排序：晴好的排前面，同一档内保持当前「车程/票价/车次」顺序
    list = [...list].sort((a, b) => weatherRank(wxForCard(a)) - weatherRank(wxForCard(b)))
  }
  return list
})

const groupedCards = computed(() => groupCards(visibleCards.value))

const drawerCard = computed(() => flatCards.value.find((c) => c.county === drawerPlace.value) || null)

/** 抽屉里的天气状态：离线/加载中/失败/有数据，四态由模板分别呈现 */
const drawerWeather = computed<WeatherPoint | null>(() => {
  const c = drawerCard.value
  if (!c) return null
  return weatherByPlace.value.get(cardWeatherKey(c)) || null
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

function fmtMinutes(m: number) {
  if (m < 60) return `${m} 分`
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}

function openCard(place: string) {
  activePlace.value = place
  drawerPlace.value = place
}

function closeDrawer() {
  drawerPlace.value = null
  activePlace.value = null
}

// ---- 分享图 ----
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
  const res = await saveShareImageFile(result.value, mapUrl)
  notice.value = res.message
  if (res.ok && res.path) sharePath.value = res.path
}

// ---- 快捷键 ----
function onKey(e: KeyboardEvent) {
  if (e.key === 'Escape') {
    if (blindOpen.value) closeBlindBox()
    else if (mobileSettingsOpen.value) mobileSettingsOpen.value = false
    else if (settingsOpen.value) closeSettings()
    else closeDrawer()
    return
  }
  // 设置面板打开时不触发搜索类快捷键
  if (settingsOpen.value) return

  // B：打开「周末去哪儿」（桌面端；输入框里不触发）
  const typing = ['INPUT', 'TEXTAREA', 'SELECT'].includes(document.activeElement?.tagName || '')
  if (
    !isMobile.value &&
    !typing &&
    !e.ctrlKey &&
    !e.metaKey &&
    !e.altKey &&
    e.key.toLowerCase() === 'b'
  ) {
    if (!blindOpen.value) openBlindFromUi()
    return
  }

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

// 版本由 vite.config.ts 从根目录 version.json 注入，避免写死不同步
const APP_VERSION = __APP_VERSION__

onMounted(() => {
  if (STATIC_MODE) {
    ensureStaticIndex().catch(() => {})
    refreshDataInfo()
    // 静默看一眼有没有新数据包：每天最多一次，有新版只在底部入口点亮「有新数据」。
    // APK 与网页 PWA 都走这条通道（网页清单来自同域/CDN 镜像）。
    if (CAN_UPDATE_DATA) checkData(false, true)
    // Android 原生壳：启动后静默看一眼有没有新版本，有就只在首页入口亮红点
    if (CAN_UPDATE_APP) setTimeout(() => probeAppUpdate(false), 1200)
  } else {
    fetchStats().then((d) => (dataset.value = d)).catch(() => {})
    loadRuntime()
    refreshSnapshot()
    setTimeout(probeUpdate, 1500)
  }
  window.addEventListener('keydown', onKey)

  // Android 物理返回键：从后往前问，先关最上层（抽屉/选择器/面板），最后才是结果页回查询页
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
    closeDataSheet()
    return true
  })
  regBack(() => {
    if (!appSheetOpen.value) return false
    closeAppSheet()
    return true
  })
  regBack(() => {
    if (!blindOpen.value) return false
    closeBlindBox()
    return true
  })
  regBack(() => {
    if (!mobileSettingsOpen.value) return false
    mobileSettingsOpen.value = false
    return true
  })

  // 支持 ?q=深圳&h=3&auto=1 这类深链，方便分享具体一次查询
  const link = parseDeepLink(location.search)
  // 没有深链时，恢复上次查的城市/时长/日期，省得每次重选
  if (!link.hasQuery) {
    const last = loadLastQuery()
    if (last) {
      origin.value = last.origin
      hours.value = last.hours
      // 昨天的“上次查询”保存的是更早的日期，超过可查询窗口时直接回退默认（明天）
      if (validDate(last.date)) dateStr.value = last.date
      lastQuery.value = { origin: last.origin, hours: last.hours }
    }
  }
  if (link.origin) origin.value = link.origin
  if (link.hours) hours.value = link.hours
  if (link.date) dateStr.value = link.date
  if (link.auto) setTimeout(() => runSearch(false), 300)
  if (link.box) {
    setTimeout(
      () =>
        openBlindBox({
          origin: link.origin || origin.value,
          hours: link.hours || hours.value,
          date: link.date,
          to: link.to,
        }),
      300,
    )
  }
})

onBeforeUnmount(() => {
  for (const off of backUnsubs) off()
  backUnsubs.length = 0
  disposeQuery()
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
          :app-version="appCurrentVersion"
          :has-app-update="appHasUpdate"
          :can-update-app="CAN_UPDATE_APP"
          @search="onMobileSearch"
          @pick="onMobilePick"
          @set-hours="onMobileSetHours"
          @open-picker="pickerOpen = true"
          @open-data="openDataSheet"
          @open-app-update="openAppSheet"
          @resume="onMobileResume"
          @open-appearance="appearanceOpen = true"
          @open-blindbox="openBlindFromUi"
          @open-settings="mobileSettingsOpen = true"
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
      @close="closeDataSheet"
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

    <MobileSettingsSheet
      :open="mobileSettingsOpen"
      :avoid-visited="blindAvoidVisited"
      :version="appCurrentVersion"
      @close="mobileSettingsOpen = false"
      @toggle-avoid="setAvoidVisited(!blindAvoidVisited)"
    />

    <AppUpdateSheet
      v-if="CAN_UPDATE_APP"
      :open="appSheetOpen"
      :current-version="appCurrentVersion"
      :info="appInfo"
      :has-update="appHasUpdate"
      :checking="appChecking"
      :downloading="appDownloading"
      :progress="appProgress"
      :loaded="appLoaded"
      :total="appTotal"
      :status="appStatus"
      :error="appError"
      :notice="appNotice"
      :permission-allowed="appPermissionAllowed"
      @close="closeAppSheet"
      @check="checkAppUpdateManually"
      @apply="doAppUpdate"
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
          <div class="quick-cities quick-grid">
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
              :class="{ on: typeOn(t.key) }"
              @click="toggleType(t.key)"
            >
              {{ t.label }}
            </button>
          </div>
        </div>

        <!-- 主按钮与次级按钮收成一簇：.sidebar-body 的 26px gap 只留在簇与上方区块之间 -->
        <div class="cta-stack">
          <button class="primary-btn" :disabled="busy" @click="runSearch(false)">
            {{ busy ? '正在沿途打听…' : '看看能去哪儿' }}
          </button>
          <button class="primary-btn blind-btn" :disabled="busy" @click="openBlindFromUi">
            周末去哪儿
          </button>
        </div>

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
              已找到 {{ livePoints.length }} 个车站并画在地图上，右侧列表也在同步补全。
            </template>
            <template v-else>首次查询某座城市需要逐城核对时刻表，之后会走本地缓存。</template>
          </div>
        </div>

        <div v-if="errorMsg" class="notice">{{ errorMsg }}</div>
        <div v-else-if="notice" class="notice">
          {{ notice }}
          <button v-if="sharePath" class="notice-link" @click="openFolder">打开文件夹</button>
        </div>

        <!-- 首次启动：后台下载离线快照（不阻塞查询；失败可重试） -->
        <div v-if="snapshotActive && snapshotStatus" class="update-card snapshot-card">
          <template v-if="snapshotFailed">
            <div class="update-title">{{ snapshotTitle }}</div>
            <div class="snapshot-desc">{{ snapshotDetail }}</div>
            <div class="snapshot-desc">在线查询仍可用；也可以稍后重试或重启应用。</div>
            <button class="update-btn" :disabled="snapshotBusy" @click="retrySnapshotDownload">
              {{ snapshotBusy ? '正在重试…' : '重试下载' }}
            </button>
          </template>
          <template v-else>
            <div class="update-title">{{ snapshotTitle }}</div>
            <div class="progress-track" style="margin: 8px 0">
              <div class="progress-fill" :style="{ width: snapshotProgressPct + '%' }"></div>
            </div>
            <div class="snapshot-desc">{{ snapshotDetail }}</div>
            <div class="snapshot-desc">准备完成后即可离线查询，通常只需几秒。</div>
          </template>
        </div>

        <!-- 静态包：离线数据版本 + 更新入口（原生与网页 PWA 都开放） -->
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

        <!-- 静态数据里没有"实际出发站"统计，这一格为 0 时直接不显示 -->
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
          :has-result="hasResultList"
          :busy="busy"
          :live="showLiveList"
          :visible-cards="visibleCards"
          :flat-cards="flatCards"
          :grouped-cards="groupedCards"
          :sort-by="sortBy"
          :hide-visited="hideVisited"
          :active-place="activePlace"
          :is-fav="isFav"
          :is-visited="isVisited"
          :weather-by-place="weatherByPlace"
          :weather-date="resultDate"
          :weather-first="weatherFirst"
          @update:sort-by="sortBy = $event"
          @toggle-hide-visited="hideVisited = !hideVisited"
          @toggle-weather-first="weatherFirst = !weatherFirst"
          @show-all="hideVisited = false"
          @open-card="openCard"
          @toggle-fav="toggleFav"
          @toggle-visited="toggleVisited"
          @export-share="exportShareImage"
        >
          <template #transfers>
            <TransferList
              v-if="result?.transfers?.length"
              :transfers="result.transfers"
              :origin="result.query.origin"
            />
          </template>
        </ResultList>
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
      :repo="APP_GITEE"
      :github="APP_GITHUB"
      :clearing="clearing"
      :exporting="exporting"
      :blind-avoid="blindAvoidVisited"
      @close="closeSettings"
      @update:data-dir="dataDirInput = $event"
      @update:auto-update="settings && (settings.auto_update = $event)"
      @update:offline="settings && (settings.offline = $event)"
      @save="applySettings"
      @restart="doRestart"
      @clear-cache="onClearCache"
      @export-diagnostics="onExportDiagnostics"
      @toggle-avoid="setAvoidVisited"
    />

    <!-- 数据更新抽屉（静态构建；桌面端不会渲染） -->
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
      @close="closeDataSheet"
      @check="checkData(true)"
      @apply="doDataUpdate"
      @reset="doDataReset"
    />

  </div>

  <!-- 周末去哪儿（盲盒）：桌面居中弹层 / 移动底部抽屉（组件内按宽度切换） -->
  <BlindBoxSheet
    :open="blindOpen"
    :drawing="blindLoading"
    :error="blindError"
    :notice="blindNotice"
    :draw="blindDraw"
    :origin="blindOrigin"
    :hours="blindHours"
    :date="blindDate"
    :favorite="blindFavorite"
    :visited="blindVisited"
    :share-link="blindShareLink"
    @close="closeBlindBox"
    @next="nextBlindBox"
    @step-date="stepBlindDate"
    @view="viewBlindTrips"
    @toggle-fav="toggleBlindFav"
    @toggle-visited="toggleBlindVisited"
  />
</template>

<style scoped>
/* 快捷城市固定 5 列 × 2 行（10 城），与移动端首页保持一致 */
.quick-grid {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 5px;
}
.quick-grid .chip {
  padding: 6px 0;
  text-align: center;
}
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
.snapshot-card {
  margin: 12px 0 0;
}
.snapshot-desc {
  font-size: 11px;
  color: var(--muted);
  line-height: 1.6;
  margin: 2px 0;
  word-break: break-all;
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
