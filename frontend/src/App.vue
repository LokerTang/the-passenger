<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'
import MapPanel from './components/MapPanel.vue'
import { loadStaticIndex, loadStaticResult, type StaticIndex } from './staticdata'
import { loadKeys, loadLastQuery, placeKey, saveKeys, saveLastQuery } from './storage'
import {
  applyUpdate,
  checkUpdate,
  createReach,
  downloadUpdate,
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
  type UpdateInfo,
} from './api'

const QUICK = ['深圳', '广州', '北京', '上海', '杭州', '成都']
const TYPE_OPTIONS = [
  { key: 'G', label: 'G 高铁' },
  { key: 'D', label: 'D 动车' },
  { key: 'C', label: 'C 城际' },
]

function tomorrow() {
  const d = new Date()
  d.setDate(d.getDate() + 1)
  return d.toISOString().slice(0, 10)
}

const origin = ref('深圳')
const hours = ref(3)
const dateStr = ref(tomorrow())

// 12306 只预售 15 天内车票，日期控件提前卡住，免得用户白等一次失败
const isoDay = (offset: number) => {
  const d = new Date()
  d.setDate(d.getDate() + offset)
  return d.toISOString().slice(0, 10)
}
const dateMin = isoDay(0)
const dateMax = isoDay(14)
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
const staticIndex = ref<StaticIndex | null>(null)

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
  return [...map.entries()].map(([province, cards]) => ({ province, cards }))
})

const drawerCard = computed(() => flatCards.value.find((c) => c.county === drawerPlace.value) || null)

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
    busy.value = false
    if (evt.error) {
      errorMsg.value = evt.error.message
    }
    if (evt.result) {
      result.value = evt.result
      rememberQuery()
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
      busy.value = false
      rememberQuery()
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

async function startUpdate() {
  const pkg = updateInfo.value?.package
  updateOpen.value = true
  updateError.value = ''
  if (!pkg?.url) return
  if (updateStatus.value === 'downloading') return
  try {
    updateStatus.value = 'downloading'
    updateProgress.value = 0
    await downloadUpdate(pkg)
    updateTimer = window.setInterval(async () => {
      const st = await getUpdateState()
      updateProgress.value = st.progress
      if (st.status === 'ready' || st.status === 'failed') {
        window.clearInterval(updateTimer)
        updateStatus.value = st.status
        updateError.value = st.error
      }
    }, 400)
  } catch (e) {
    updateStatus.value = 'failed'
    updateError.value = e instanceof Error ? e.message : String(e)
  }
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
const settingsError = ref('')
const dataDirInput = ref('')
const saving = ref(false)
const needRestart = ref(false)
const APP_VERSION = '0.2.2'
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
    // 无后端：只加载静态索引，不做统计/更新检查
    loadStaticIndex()
      .then((d) => (staticIndex.value = d))
      .catch(() => {})
  } else {
    fetchStats().then((d) => (dataset.value = d)).catch(() => {})
    setTimeout(probeUpdate, 1500)
  }
  window.addEventListener('keydown', onKey)

  // 支持 ?q=深圳&h=3&auto=1 这类深链，方便分享具体一次查询
  const params = new URLSearchParams(location.search)
  const hasDeepLink = !!(params.get('q') || params.get('d') || params.get('h'))
  // 没有深链时，恢复上次查的城市/时长/日期，省得每次重选
  if (!hasDeepLink) {
    const last = loadLastQuery()
    if (last) {
      origin.value = last.origin
      hours.value = last.hours
      if (last.date) dateStr.value = last.date
    }
  }
  if (params.get('q')) origin.value = params.get('q')!
  if (params.get('h')) {
    // 只接受 1–5 的整数小时；旧的分享链接可能带 2.5/6 这类值，一律夹到 1–5
    const h = Math.round(Number(params.get('h')))
    hours.value = h >= 1 && h <= 5 ? h : 3
  }
  if (params.get('d')) dateStr.value = params.get('d')!
  if (params.get('auto') === '1') setTimeout(() => runSearch(false), 300)
})

onBeforeUnmount(() => {
  if (updateTimer) window.clearInterval(updateTimer)
  unsubscribe?.()
  window.removeEventListener('keydown', onKey)
})
</script>

<template>
  <div class="app-shell">
    <header class="topbar">
      <div class="brand">
        <h1>高铁旅人</h1>
        <span class="latin">The Passenger</span>
        <span class="tag">以车程丈量周末，而不是公里</span>
      </div>
      <div class="meta-pill">
        <span class="dot"></span>
        <span>车站 {{ dataset.stations }} · 城市 {{ dataset.cities }}</span>
        <span style="color: var(--line-strong)">|</span>
        <span>离线缓存 {{ dataset.od_cache_entries }} 条</span>
        <span style="color: var(--line-strong)">|</span>
        <button class="gear" title="设置（快捷键 /）" @click="openSettings">⚙</button>
      </div>
    </header>

    <div class="main">
      <aside class="sidebar">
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
          <div class="time-hint">
            按「最短直达历时」判定，不是直线距离。{{ hours }} 小时以内 ≈
            {{ Math.round(hours * 210 * 1.3) }} 公里半径参与筛选。
          </div>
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

        <div v-if="result" class="stat-grid">
          <div class="stat">
            <div class="v">{{ result.stats.station_count }}</div>
            <div class="k">可达车站</div>
          </div>
          <div class="stat">
            <div class="v">{{ result.stats.county_count }}</div>
            <div class="k">县 / 区</div>
          </div>
          <div class="stat">
            <div class="v">{{ result.query.origin_stations.length }}</div>
            <div class="k">出发站</div>
          </div>
        </div>

        <div v-if="result" style="font-size: 11px; color: var(--muted); line-height: 1.8">
          <div>出发站：{{ result.query.origin_stations.join('、') }}</div>
          <div>数据抓取于 {{ result.query.fetched_at.replace('T', ' ') }}</div>
          <div v-if="result.query.reference_date">
            时刻表参考 {{ result.query.reference_date }}（跨日复用，车次可能微调）
          </div>
          <div style="margin-top: 6px">
            <a href="#" style="color: var(--teal)" @click.prevent="runSearch(true)">重新查询</a>
          </div>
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
              {{ applying ? '正在重启…' : '重启以完成更新' }}
            </button>
            <div v-if="updateStatus === 'ready'" style="font-size: 11px; color: var(--muted); margin-top: 6px">
              会关闭当前窗口，几秒后自动重新打开
            </div>
          </template>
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

        <div class="results">
          <div class="results-head">
            <div class="results-title">
              可以去的县市
              <span class="count" v-if="result">
                共 {{ visibleCards.length }} 处
                <template v-if="hideVisited && visibleCards.length !== flatCards.length">
                  （已隐藏 {{ flatCards.length - visibleCards.length }} 处去过的）
                </template>
                · 按
                {{ sortBy === 'time' ? '车程' : sortBy === 'price' ? '票价' : '车次' }}排列
              </span>
            </div>
            <div class="sort-tabs" v-if="result">
              <button :class="{ on: sortBy === 'time' }" @click="sortBy = 'time'">车程</button>
              <button :class="{ on: sortBy === 'price' }" @click="sortBy = 'price'">票价</button>
              <button :class="{ on: sortBy === 'trains' }" @click="sortBy = 'trains'">车次</button>
              <button
                :class="{ on: hideVisited }"
                :title="hideVisited ? '显示全部' : '隐藏我标记过「去过」的地方'"
                @click="hideVisited = !hideVisited"
              >
                隐藏去过
              </button>
              <button class="share-btn" @click="exportShareImage">分享图</button>
            </div>
          </div>

          <div v-if="!result && !busy" class="empty-state onboard">
            <div class="big">周末只有两天，但县城有很多个</div>
            <div>它不卖票，只回答一个问题：这个周末，我能去哪些没去过的地方。</div>

            <div class="steps">
              <div class="step">
                <span class="num">1</span>
                <div>
                  <b>选出发地</b>
                  <div>输入你所在的城市，或点下面的快捷城市</div>
                </div>
              </div>
              <div class="step">
                <span class="num">2</span>
                <div>
                  <b>拖到能接受的车程</b>
                  <div>按「最短直达历时」算，不是公里数</div>
                </div>
              </div>
              <div class="step">
                <span class="num">3</span>
                <div>
                  <b>点开卡片看车次</b>
                  <div>顺手 ☆ 收藏、✓ 标记去过，下次就知道该去哪儿了</div>
                </div>
              </div>
            </div>

            <div style="margin-top: 14px; font-size: 12px">
              试试 <span class="kbd">深圳</span> + <span class="kbd">3 小时</span>
            </div>
          </div>

          <div v-if="result && !visibleCards.length && flatCards.length" class="empty-state">
            <div class="big">这个范围内的地方你都去过了</div>
            <div>关闭「隐藏去过」，或者换一个更长的车程。</div>
            <div style="margin-top: 10px">
              <button class="ghost-btn" @click="hideVisited = false">显示全部 {{ flatCards.length }} 处</button>
            </div>
          </div>

          <div v-if="result && !flatCards.length" class="empty-state">
            <div class="big">这个时长内没有直达车</div>
            <div>把滑块往右拉一点，或者换一个出发城市。</div>
          </div>

          <div v-for="g in groupedCards" :key="g.province" class="province-block">
            <div class="province-name">{{ g.province }}</div>
            <div class="cards">
              <div
                v-for="c in g.cards"
                :key="c.county"
                class="card"
                :class="{ active: activePlace === c.county, visited: isVisited(c) }"
                @click="openCard(c.county)"
              >
                <div class="place">
                  {{ c.county }}
                  <span v-if="c.discount" class="badge">{{ (c.discount * 10).toFixed(1) }} 折</span>
                  <span class="card-actions">
                    <button
                      class="mini-btn"
                      :class="{ on: isFav(c) }"
                      :title="isFav(c) ? '取消收藏' : '收藏'"
                      @click.stop="toggleFav(c)"
                    >
                      {{ isFav(c) ? '★' : '☆' }}
                    </button>
                    <button
                      class="mini-btn"
                      :class="{ on: isVisited(c) }"
                      :title="isVisited(c) ? '取消去过标记' : '标记去过'"
                      @click.stop="toggleVisited(c)"
                    >
                      {{ isVisited(c) ? '✓' : '◯' }}
                    </button>
                  </span>
                </div>
                <div class="sub">
                  {{ c.county === c.city ? c.province : c.city }} · {{ c.stationCount }} 站
                  <span v-if="c.firstDep" class="dep-range">首班 {{ c.firstDep }} · 末班 {{ c.lastDep }}</span>
                </div>
                <div class="metrics">
                  <div class="time">{{ fmtMinutes(c.minutes) }}</div>
                  <div class="price" v-if="c.price">¥<b>{{ c.price }}</b> 起</div>
                </div>
                <div class="tag-row">
                  <span v-for="s in c.stations.slice(0, 3)" :key="s.code" class="mini-tag">
                    {{ s.station }} · {{ s.train_count }} 趟
                  </span>
                </div>
              </div>
            </div>
          </div>

          <div v-if="result && flatCards.length" style="margin: 26px 0 8px; font-size: 11px; color: var(--muted); line-height: 1.9">
            数据来自 12306 公开查询，仅供出行参考，实时余票与票价请以 12306 官方为准。<br />
            本站不提供任何购票、代购能力。
          </div>
        </div>
      </section>
    </div>

    <div v-if="drawerCard" class="drawer-mask" @click.self="closeDrawer">
      <div class="drawer">
        <div style="display: flex; justify-content: space-between; align-items: start">
          <div>
            <h3>{{ drawerCard.county }}</h3>
            <div class="where">
              {{ drawerCard.province }} · {{ drawerCard.city }} · 最快
              {{ fmtMinutes(drawerCard.minutes) }}
            </div>
            <div style="margin-top: 8px; display: flex; gap: 6px">
              <button class="mini-btn wide" :class="{ on: isFav(drawerCard) }" @click="toggleFav(drawerCard)">
                {{ isFav(drawerCard) ? '★ 已收藏' : '☆ 收藏' }}
              </button>
              <button
                class="mini-btn wide"
                :class="{ on: isVisited(drawerCard) }"
                @click="toggleVisited(drawerCard)"
              >
                {{ isVisited(drawerCard) ? '✓ 去过' : '◯ 标记去过' }}
              </button>
            </div>
          </div>
          <button class="ghost-btn" style="padding: 4px 9px; font-size: 12px" @click="closeDrawer">
            关闭
          </button>
        </div>

        <div v-for="st in drawerCard.stations" :key="st.code" style="margin-bottom: 18px">
          <div style="display: flex; justify-content: space-between; align-items: baseline">
            <div style="font-family: var(--serif); font-size: 15px">
              {{ st.station }}站
              <span style="font-size: 11px; color: var(--muted); font-family: var(--sans)">
                距出发地 {{ st.distance }} km · {{ st.train_count }} 趟直达
              </span>
            </div>
            <div v-if="st.precision !== 'station'" style="font-size: 11px; color: var(--muted)">
              {{ st.precision === 'county' ? '站址在区县中心（近似）' : '按城市中心估算（近似）' }}
            </div>
          </div>

          <div class="train-row" v-for="t in st.trains" :key="t.code + t.dep">
            <div class="train-code">{{ t.code }}</div>
            <div class="train-times">
              <span v-if="t.from" style="color: var(--muted)">{{ t.from }}</span>
              {{ t.dep }} → {{ t.arr }}
              <span class="dur">{{ fmtMinutes(t.minutes) }}</span>
            </div>
            <div class="train-price">
              <div v-if="t.price">¥<b>{{ t.price }}</b></div>
              <div v-else style="color: var(--muted)">—</div>
            </div>
          </div>
        </div>

        <div style="font-size: 11px; color: var(--muted); line-height: 1.8; margin-top: 14px">
          仅列出售票中最快的若干趟直达车次，含 G/D/C。余票随时间变化，请以 12306 为准。
        </div>
      </div>
    </div>

    <!-- 设置 / 关于 面板 -->
    <div v-if="settingsOpen" class="overlay" @click.self="closeSettings">
      <div class="settings-panel">
        <div class="sp-head">
          <h2>设置</h2>
          <button class="gear" @click="closeSettings">✕</button>
        </div>

        <div class="sp-section">
          <div class="sp-title">数据存放位置</div>
          <div class="sp-desc">默认在系统 AppData 下。换位置会把现有数据库整体迁移过去，原路径不留下任何文件。</div>
          <input v-model="dataDirInput" class="sp-input" placeholder="输入绝对路径，如 D://AppData//ThePassenger" />
          <div class="sp-desc" style="color: var(--muted)">当前：{{ settings?.data_dir }}（{{ settings?.db_size_mb }} MB）</div>
        </div>

        <div class="sp-section" v-if="settings">
          <div class="sp-title">开关</div>
          <label class="sp-row">
            <span>接收更新提示</span>
            <input type="checkbox" v-model="settings.auto_update" />
          </label>
          <label class="sp-row">
            <span>离线模式（完全依赖本地快照，不联网）</span>
            <input type="checkbox" v-model="settings.offline" />
          </label>
        </div>

        <div class="sp-section">
          <div class="sp-title">快捷键</div>
          <table class="sp-keys">
            <tr><td>/</td><td>聚焦出发地输入框</td></tr>
            <tr><td>Ctrl + Enter</td><td>立即开始查询</td></tr>
            <tr><td>1 – 5</td><td>把时长档位设为 1–5 小时</td></tr>
            <tr><td>Esc</td><td>关闭面板 / 抽屉</td></tr>
          </table>
        </div>

        <div class="sp-section">
          <div class="sp-title">关于</div>
          <div class="sp-desc">
            高铁旅人 · The Passenger v{{ APP_VERSION }}<br />
            作者：{{ APP_AUTHOR }}<br />
            邮箱：{{ APP_EMAIL }}<br />
            仓库：<a :href="APP_CONTACT" target="_blank" style="color: var(--teal)">{{ APP_CONTACT }}</a>
          </div>
          <div class="sp-desc" style="margin-top: 8px">
            时刻表数据来自 12306 公开查询页面，仅供个人出行参考。本应用不提供任何购票、代购、抢票、候补能力。
          </div>
        </div>

        <div v-if="settingsError" class="sp-error">{{ settingsError }}</div>
        <div v-if="needRestart" class="sp-error" style="color: var(--teal)">
          数据已迁移到新位置，需要重启生效。
        </div>

        <div class="sp-foot">
          <button v-if="needRestart" class="update-btn" style="width: auto; padding: 8px 16px" @click="doRestart">重启</button>
          <button class="update-btn" style="width: auto; padding: 8px 16px" :disabled="saving" @click="applySettings">
            {{ saving ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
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
  background: var(--ink);
  color: #fdf9f0;
  font-size: 12px;
  cursor: pointer;
  font-family: inherit;
}
.update-btn:disabled {
  opacity: 0.6;
  cursor: default;
}
</style>

<style scoped>
.overlay {
  position: fixed;
  inset: 0;
  background: rgba(34, 31, 27, 0.35);
  display: flex;
  align-items: center;
  justify-content: center;
  z-index: 60;
}
.settings-panel {
  width: min(460px, 90vw);
  max-height: 84vh;
  overflow: auto;
  background: #fbf7ef;
  border: 1px solid var(--line-strong);
  border-radius: 14px;
  padding: 22px 24px;
  box-shadow: 0 18px 50px rgba(34, 31, 27, 0.22);
}
.sp-head { display: flex; justify-content: space-between; align-items: center; margin-bottom: 6px; }
.sp-head h2 { font-size: 17px; margin: 0; }
.sp-section { margin-top: 18px; }
.sp-title { font-size: 12px; letter-spacing: 0.04em; color: var(--muted); margin-bottom: 6px; }
.sp-desc { font-size: 12px; line-height: 1.7; color: var(--ink); }
.sp-input { width: 100%; padding: 8px 10px; border: 1px solid var(--line-strong); border-radius: 8px; font-size: 13px; font-family: inherit; margin-top: 6px; }
.sp-row { display: flex; justify-content: space-between; align-items: center; padding: 8px 0; font-size: 13px; cursor: pointer; }
.sp-row input { width: 18px; height: 18px; accent-color: var(--teal); }
.sp-keys { width: 100%; border-collapse: collapse; font-size: 12px; }
.sp-keys td { padding: 4px 6px; border-bottom: 1px solid var(--line); }
.sp-keys td:first-child { color: var(--accent); font-weight: 600; white-space: nowrap; width: 90px; }
.sp-error { margin-top: 12px; padding: 8px 10px; border-radius: 8px; background: rgba(196, 85, 45, 0.1); color: var(--accent); font-size: 12px; }
.sp-foot { margin-top: 18px; display: flex; gap: 10px; justify-content: flex-end; }
.gear { background: none; border: none; cursor: pointer; font-size: 15px; color: var(--muted); padding: 0 6px; }
.gear:hover { color: var(--ink); }
.dep-range {
  color: var(--muted);
  font-size: 11px;
  letter-spacing: 0.01em;
}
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
