<script setup lang="ts">
/**
 * 移动端结果列表：省 → 市 → 站 三级。
 *
 * 层级设计：
 *   省   —— 只显示「几个市 / 最快多久」，一眼看范围
 *   市   —— 价格区间、耗时区间、天气；到这里用户才开始挑地方
 *   站   —— 点开才出：站名、最快、票价、趟数、首末班
 *
 * 为什么站点要折叠：一个市可能有十几个站（东莞 16 个），全铺开会把列表拉成一屏
 * 十几行的噪音；先给「这个市大概什么水平」，想看细节再点。
 */
import { computed, nextTick, ref, watch } from 'vue'
import type { WeatherPoint } from './weather'
import WeatherMark from './WeatherMark.vue'

const props = defineProps<{
  groups: any[]
  weather: Map<string, WeatherPoint>
  weatherState: 'ok' | 'loading' | 'offline' | 'none'
  /** 地图上点了某个省：展开它、滚到它、短暂高亮 */
  focusProvince?: string | null
  /** 每个市默认露出几个站，多的折起来 */
  stationPreview?: number
}>()

const SPECIAL_PROV: Record<string, string> = {
  内蒙古自治区: '内蒙古',
  广西壮族自治区: '广西',
  宁夏回族自治区: '宁夏',
  新疆维吾尔自治区: '新疆',
  西藏自治区: '西藏',
  香港特别行政区: '香港',
  澳门特别行政区: '澳门',
}
/** 地图上的省名是归一化过的（广东），数据里是全称（广东省），比对前统一 */
function normProv(name: string | undefined | null): string {
  if (!name) return ''
  if (SPECIAL_PROV[name]) return SPECIAL_PROV[name]
  return name.replace(/(省|市|特别行政区|自治区)$/, '')
}

/** 展开的省 */
const expanded = ref<Set<string>>(new Set())
/** 展开的市（key = 省|市） */
const openCity = ref<Set<string>>(new Set())
/** 省市里「还有 N 个站」被点开的 */
const showAllStations = ref<Set<string>>(new Set())

watch(
  () => props.groups,
  (gs) => {
    const next = new Set<string>()
    // 换城市/时长后保留仍存在的展开项，其余清理
    for (const p of expanded.value) if (gs.some((g) => g.province === p)) next.add(p)
    // 一个都没展开时，默认展开最快的那个省：用户进来就能看到具体城市，
    // 不必先点一次才知道里面长什么样
    if (!next.size && gs.length) next.add(gs[0].province || '其他')
    expanded.value = next

    const alive = new Set<string>()
    for (const g of gs) {
      for (const c of g.cities || []) alive.add(`${g.province || '其他'}|${c.city}`)
    }
    openCity.value = new Set([...openCity.value].filter((k) => alive.has(k)))
    showAllStations.value = new Set([...showAllStations.value].filter((k) => alive.has(k)))
  },
  { immediate: true, deep: false },
)

function toggle(prov: string) {
  const next = new Set(expanded.value)
  if (next.has(prov)) next.delete(prov)
  else next.add(prov)
  expanded.value = next
}

function cityKey(province: string, city: string): string {
  return `${province || '其他'}|${city}`
}

function toggleCity(province: string, city: string) {
  const k = cityKey(province, city)
  const next = new Set(openCity.value)
  if (next.has(k)) next.delete(k)
  else next.add(k)
  openCity.value = next
}

/** 价格/时长都取「全部区县」的范围，而不是只看最快的那个 */
function cityStats(city: any) {
  const counties = city.counties || []
  const prices = counties.map((c: any) => c.price).filter((p: any) => typeof p === 'number' && p > 0)
  const mins = counties.map((c: any) => c.minutes).filter((m: any) => typeof m === 'number' && m > 0)
  return {
    price: prices.length ? [Math.min(...prices), Math.max(...prices)] : null,
    minutes: mins.length ? [Math.min(...mins), Math.max(...mins)] : null,
  }
}

/** 该市所有站，按最快排 —— 用户要的是「哪个站最近」 */
const stationCache = new WeakMap<object, any[]>()
function stationsOf(city: any): any[] {
  const hit = stationCache.get(city)
  if (hit) return hit
  const list: any[] = []
  for (const co of city.counties || []) {
    for (const s of co.stations || []) {
      list.push({ ...s, county: s.county || co.county })
    }
  }
  list.sort((a, b) => (a.minutes ?? 9999) - (b.minutes ?? 9999))
  stationCache.set(city, list)
  return list
}

const PREVIEW = computed(() => props.stationPreview ?? 4)

function visibleStations(province: string, city: any): any[] {
  const all = stationsOf(city)
  // 展开时如果只有 1 个站，预览数就是全部，不必出现「还有 0 个」
  if (showAllStations.value.has(cityKey(province, city.city)) || all.length <= PREVIEW.value) {
    return all
  }
  return all.slice(0, PREVIEW.value)
}

function hiddenCount(province: string, city: any): number {
  const all = stationsOf(city)
  if (showAllStations.value.has(cityKey(province, city.city))) return 0
  return Math.max(0, all.length - PREVIEW.value)
}

function expandStations(province: string, city: any) {
  const next = new Set(showAllStations.value)
  next.add(cityKey(province, city.city))
  showAllStations.value = next
}

function money(v: number): string {
  return '¥' + Math.round(v).toString()
}

function duration(v: number): string {
  const m = Math.round(v)
  const h = Math.floor(m / 60)
  const rest = m % 60
  if (!h) return `${rest}分`
  return rest ? `${h}小时${rest}分` : `${h}小时`
}

/** 最小==最大时只显示一个值，别硬凑成区间 */
function span(range: number[] | null, fmt: (v: number) => string): string {
  if (!range) return '—'
  const [lo, hi] = range
  return lo === hi ? fmt(lo) : `${fmt(lo)}~${fmt(hi)}`
}

/** 用该市最快的区县当代表去取天气（同一个市天气差不太多） */
function cityWeather(city: any): WeatherPoint | null {
  const counties = [...(city.counties || [])].sort((a, b) => a.minutes - b.minutes)
  for (const c of counties) {
    const w = props.weather.get(c.county)
    if (w) return w
  }
  return null
}

type WxView = {
  state: 'ok' | 'loading' | 'offline' | 'none'
  kind: WeatherPoint['kind']
  main: string
  extra: string
  text: string
}

const EMPTY_WX: WxView = { state: 'none', kind: 'cloud', main: '', extra: '', text: '' }

function buildWx(city: any): WxView {
  if (props.weatherState === 'offline') {
    return { ...EMPTY_WX, state: 'offline', text: '离线时不显示天气' }
  }
  const w = cityWeather(city)
  if (!w) {
    return props.weatherState === 'loading'
      ? { ...EMPTY_WX, state: 'loading', text: '天气加载中…' }
      : EMPTY_WX
  }
  // 一行里只放温度和体感：湿度对"要不要出门"影响很小，
  // 三个数字并排会把这一行读成噪声（8 行列表就是 24 个数字）
  const extra: string[] = []
  if (w.feels !== null && w.feels !== undefined) extra.push(`体感 ${w.feels}°`)
  return {
    state: 'ok',
    kind: w.kind,
    main: `${w.text} ${w.temp === null ? '—' : w.temp + '°'}`,
    extra: extra.slice(0, 2).join(' · '),
    text: '',
  }
}

/**
 * 一次算好所有城市的天气展示，避免模板里每行调四遍。
 * 天气本身是懒加载的，props.weather 变了它会自动重算。
 */
const wxMap = computed<Map<string, WxView>>(() => {
  const out = new Map<string, WxView>()
  for (const g of props.groups) {
    for (const c of g.cities || []) out.set(`${g.province || '其他'}|${c.city}`, buildWx(c))
  }
  return out
})

function wxOf(province: string | undefined, city: string): WxView {
  return wxMap.value.get(`${province || '其他'}|${city}`) || EMPTY_WX
}

const provinceRows = computed(() =>
  props.groups.map((g) => ({
    province: g.province || '其他',
    cities: g.cities || [],
    open: expanded.value.has(g.province || '其他'),
    minMinutes: g.cities?.[0]?.minutes ?? 0,
  })),
)

// ── 地图点省 → 列表定位 ──
// 地图只负责发信号，滚动/展开/高亮都在列表这侧做，地图自己不动
const provEls = ref<Record<string, HTMLElement | null>>({})
const flashProv = ref<string | null>(null)
let flashTimer = 0

function bindProv(name: string, el: any): void {
  provEls.value[name] = (el as HTMLElement) || null
}

watch(
  () => props.focusProvince,
  async (prov) => {
    if (!prov) return
    const row = props.groups.find((g) => normProv(g.province) === normProv(prov))
    if (!row) return
    const name = row.province || '其他'

    // 已经展开的省不重复展开，但依然要滚过去
    if (!expanded.value.has(name)) {
      const next = new Set(expanded.value)
      next.add(name)
      expanded.value = next
    }

    flashProv.value = name
    window.clearTimeout(flashTimer)
    flashTimer = window.setTimeout(() => (flashProv.value = null), 1600)

    await nextTick()
    provEls.value[name]?.scrollIntoView({ block: 'start', behavior: 'smooth' })
  },
)
</script>

<template>
  <div class="mobile-list">
    <div
      v-for="p in provinceRows"
      :key="p.province"
      :ref="(el) => bindProv(p.province, el)"
      class="prov"
      :class="{ flash: flashProv === p.province }"
    >
      <button class="prov-head" :class="{ open: p.open }" @click="toggle(p.province)">
        <span class="prov-name">{{ p.province }}</span>
        <span class="prov-meta">{{ p.cities.length }} 市 · 最快 {{ duration(p.minMinutes) }}</span>
        <span class="chev" :class="{ open: p.open }"></span>
      </button>

      <div v-if="p.open" class="city-list">
        <div v-for="c in p.cities" :key="c.city" class="city">
          <button class="city-top" @click="toggleCity(p.province, c.city)">
            <span class="city-name">{{ c.city }}</span>
            <span class="city-num">
              <!-- 票价用强调色、时长用灰：全表统一成"红=钱、灰=时间"，扫起来不用再分辨 -->
              <span class="num-price">{{ span(cityStats(c).price, money) }}</span>
              <span class="num-dur">{{ span(cityStats(c).minutes, duration) }}</span>
            </span>
            <span class="city-chev" :class="{ open: openCity.has(cityKey(p.province, c.city)) }"></span>
          </button>
          <div class="city-wx">
            <template v-if="wxOf(p.province, c.city).state === 'ok'">
              <WeatherMark :kind="wxOf(p.province, c.city).kind" />
              <span class="wx-main">{{ wxOf(p.province, c.city).main }}</span>
              <span class="wx-extra" v-if="wxOf(p.province, c.city).extra">
                {{ wxOf(p.province, c.city).extra }}
              </span>
            </template>
            <span v-else class="wx-muted">{{ wxOf(p.province, c.city).text }}</span>
          </div>

          <div v-if="openCity.has(cityKey(p.province, c.city))" class="stations">
            <div v-for="s in visibleStations(p.province, c)" :key="s.code || s.station" class="st">
              <span class="st-name">{{ s.station }}</span>
              <span class="st-county" v-if="s.county && s.county !== c.city">{{ s.county }}</span>
              <span class="st-meta">{{ duration(s.minutes) }}</span>
              <span class="st-price">{{ s.price ? money(s.price) : '—' }}</span>
              <span class="st-trips">{{ s.train_count ? s.train_count + ' 趟' : '' }}</span>
            </div>
            <div
              v-if="hiddenCount(p.province, c)"
              class="st-more"
              @click="expandStations(p.province, c)"
            >
              还有 {{ hiddenCount(p.province, c) }} 个站 ›
            </div>
            <div
              v-else-if="stationsOf(c).length && stationsOf(c)[0].first_dep"
              class="st-tip"
            >
              首末班 {{ stationsOf(c)[0].first_dep }}–{{ stationsOf(c)[0].last_dep }}
            </div>
          </div>
        </div>
      </div>
    </div>

    <div class="wx-credit">Weather data by Open-Meteo.com</div>
  </div>
</template>

<style scoped>
.mobile-list {
  padding: 4px 0 18px;
}
.prov {
  border-bottom: 1px solid var(--line);
  scroll-margin-top: 8px;
  transition: background 0.4s ease;
}
/* 地图点省后的落点提示：背景闪一下，1.6s 后自行消退 */
.prov.flash {
  background: var(--accent-soft);
  transition: background 0.15s ease;
}
.prov-head {
  width: 100%;
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 13px 16px;
  background: none;
  border: 0;
  text-align: left;
  cursor: pointer;
  color: var(--ink);
}
.prov-name {
  font-family: var(--serif);
  font-size: 15.5px;
  letter-spacing: 0.04em;
}
.prov-meta {
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.02em;
}
/* 用旋转的边框画箭头，省一个图标资源 */
.chev {
  width: 6px;
  height: 6px;
  border-right: 1.4px solid var(--muted);
  border-bottom: 1.4px solid var(--muted);
  transform: rotate(45deg);
  transition: transform 0.15s ease;
}
.chev.open {
  transform: rotate(-135deg);
}
.city-list {
  padding: 0 16px 6px;
}
.city {
  padding: 11px 0 12px;
  border-top: 1px solid var(--line);
}
.city:first-child {
  border-top: 0;
}
.city-top {
  display: flex;
  align-items: baseline;
  gap: 10px;
  width: 100%;
  padding: 0;
  border: 0;
  background: transparent;
  text-align: left;
  cursor: pointer;
  color: inherit;
  font: inherit;
}
.city-name {
  font-size: 15px;
  font-weight: 500;
  color: var(--ink);
  letter-spacing: 0.01em;
}
.city-num {
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-left: auto;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  letter-spacing: 0.01em;
}
.num-price {
  color: var(--accent);
}
.num-dur {
  color: var(--muted);
}
.num-dur::before {
  content: '·';
  margin-right: 6px;
  color: var(--line-strong);
}
.city-chev {
  width: 5px;
  height: 5px;
  flex: none;
  border-right: 1.3px solid var(--line-strong);
  border-bottom: 1.3px solid var(--line-strong);
  transform: rotate(45deg) translateY(-1px);
  transition: transform 0.15s ease;
  margin-left: 2px;
}
.city-chev.open {
  transform: rotate(-135deg) translateY(-1px);
}
.city-wx {
  display: flex;
  align-items: center;
  gap: 5px;
  margin-top: 4px;
  font-size: 11.5px;
  color: var(--muted);
}
.wx-main {
  color: var(--ink-2);
}
.wx-extra {
  color: var(--muted);
  opacity: 0.9;
}
.wx-extra::before {
  content: '·';
  margin-right: 4px;
  opacity: 0.55;
}
.wx-muted {
  color: var(--muted);
  opacity: 0.8;
}
/* ── 站点层 ── */
.stations {
  margin: 9px 0 2px;
  padding: 4px 12px 6px;
  border-left: 1px solid var(--line-strong);
  background: rgba(21, 28, 25, 0.022);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
}
.st {
  display: flex;
  align-items: baseline;
  gap: 7px;
  padding: 5px 0;
  font-size: 12.5px;
}
.st-name {
  color: var(--ink);
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.st-county {
  font-size: 10.5px;
  color: var(--muted);
  flex: none;
}
.st-meta {
  margin-left: auto;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
  flex: none;
}
.st-price {
  color: var(--accent);
  font-variant-numeric: tabular-nums;
  flex: none;
  min-width: 38px;
  text-align: right;
}
.st-trips {
  color: var(--muted);
  font-size: 11px;
  flex: none;
  min-width: 34px;
  text-align: right;
}
.st-more {
  padding: 7px 0 2px;
  font-size: 11.5px;
  color: var(--ink-2);
  cursor: pointer;
  letter-spacing: 0.02em;
}
.st-tip {
  padding: 5px 0 1px;
  font-size: 11px;
  color: var(--muted);
}
.wx-credit {
  padding: 14px 16px 0;
  font-size: 9px;
  color: var(--muted);
  opacity: 0.55;
  letter-spacing: 0.02em;
}
</style>
