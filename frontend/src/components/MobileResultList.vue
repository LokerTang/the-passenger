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
import { cardWeatherKey, weatherOn, weatherRank } from '../weatherIndex'

const props = defineProps<{
  groups: any[]
  weather: Map<string, WeatherPoint>
  weatherState: 'ok' | 'loading' | 'offline' | 'none'
  /** 地图上点了某个省：展开它、滚到它、短暂高亮 */
  focusProvince?: string | null
  /** 点击计数：同一个省连点也要重新滚动（只靠 focusProvince 值变化不会触发） */
  focusNonce?: number
  /** 每个市默认露出几个站，多的折起来 */
  stationPreview?: number
  /** 晴好优先：把天气好的城市/省份排前面（不隐藏任何目的地） */
  weatherFirst?: boolean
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

/**
 * 时长一律折算成分钟。
 *
 * 原来写成「39分」和「1小时2分」，同一列里宽度差三倍，右对齐也救不回来 ——
 * 右边缘对齐了，左边的起点还是参差。全折成分钟后最多五个字（300分），
 * 列宽才真的稳定；代价是「300分」念着不如「5小时」，但扫表时短字符串更好比。
 */
function duration(v: number): string {
  return `${Math.round(v)}分`
}

/** 区间只写一次单位：¥10–40 / 16–29分；两端相同时就是单值 */
function moneySpan(range: number[] | null): string {
  if (!range) return '—'
  const [lo, hi] = range.map((v) => Math.round(v))
  return lo === hi ? money(lo) : `¥${lo}–${hi}`
}

function minuteSpan(range: number[] | null): string {
  if (!range) return '—'
  const [lo, hi] = range.map((v) => Math.round(v))
  return lo === hi ? `${lo}分` : `${lo}–${hi}分`
}

/** 用该市最快的区县当代表去取天气（同一个市天气差不太多） */
function cityWeather(city: any, province: string | undefined): WeatherPoint | null {
  const counties = [...(city.counties || [])].sort((a, b) => a.minutes - b.minutes)
  for (const c of counties) {
    // 省|市|县 复合键：同名区县跨市不会拿错天气
    const w = props.weather.get(cardWeatherKey({ province, city: city.city, county: c.county }))
    if (w) return w
  }
  return null
}

type WxView = {
  state: 'ok' | 'loading' | 'offline' | 'none'
  kind: WeatherPoint['kind']
  /** 天气词（暴雨 / 强阵雨），模板里单独占一格固定宽度 */
  word: string
  temp: string
  feels: string
  /** 没有天气可显示时的说明文字 */
  note: string
}

const EMPTY_WX: WxView = { state: 'none', kind: 'cloud', word: '', temp: '', feels: '', note: '' }

function buildWx(city: any, province: string | undefined): WxView {
  if (props.weatherState === 'offline') {
    return { ...EMPTY_WX, state: 'offline', note: '离线时不显示天气' }
  }
  const w = cityWeather(city, province)
  if (!w) {
    return props.weatherState === 'loading'
      ? { ...EMPTY_WX, state: 'loading', note: '天气加载中…' }
      : EMPTY_WX
  }
  // 天气词、温度、体感各自成槽：词有 2~4 个字，混在一行里会把后面的数字推来推去。
  // 湿度不显示 —— 对"要不要出门"影响很小，多一个数字只会让这行更像噪声
  return {
    state: 'ok',
    kind: w.kind,
    word: w.text,
    temp: w.temp === null || w.temp === undefined ? '—' : `${w.temp}°`,
    feels: w.feels === null || w.feels === undefined ? '' : `体感 ${w.feels}°`,
    note: '',
  }
}

/**
 * 一次算好所有城市的天气展示，避免模板里每行调四遍。
 * 天气本身是懒加载的，props.weather 变了它会自动重算。
 */
const wxMap = computed<Map<string, WxView>>(() => {
  const out = new Map<string, WxView>()
  for (const g of props.groups) {
    for (const c of g.cities || []) out.set(`${g.province || '其他'}|${c.city}`, buildWx(c, g.province))
  }
  return out
})

function wxOf(province: string | undefined, city: string): WxView {
  return wxMap.value.get(`${province || '其他'}|${city}`) || EMPTY_WX
}

function cityRank(province: string | undefined, city: any): number {
  return weatherRank(weatherOn(cityWeather(city, province), ''))
}

/** 晴好优先时：省内城市按天气排序，省之间按各自最好的天气排序 */
const orderedGroups = computed(() => {
  if (!props.weatherFirst) return props.groups
  return props.groups
    .map((g) => {
      const cities = [...(g.cities || [])].sort(
        (a: any, b: any) => cityRank(g.province, a) - cityRank(g.province, b),
      )
      const best = cities.length ? Math.min(...cities.map((c: any) => cityRank(g.province, c))) : 99
      return { g, cities, best }
    })
    .sort((a, b) => a.best - b.best)
    .map((x) => ({ ...x.g, cities: x.cities }))
})

const provinceRows = computed(() =>
  orderedGroups.value.map((g) => ({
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
  () => [props.focusProvince, props.focusNonce ?? 0] as const,
  async ([prov]) => {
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
        <span class="prov-meta">
          <span class="pm-cities">{{ p.cities.length }} 市</span>
          <span class="pm-fast">最快 {{ duration(p.minMinutes) }}</span>
        </span>
        <span class="chev" :class="{ open: p.open }"></span>
      </button>

      <div v-if="p.open" class="city-list">
        <div v-for="c in p.cities" :key="c.city" class="city">
          <button class="city-top" @click="toggleCity(p.province, c.city)">
            <span class="city-name">{{ c.city }}</span>
            <span class="city-num">
              <!-- 票价用强调色、时长用灰：全表统一成"红=钱、灰=时间"，扫起来不用再分辨 -->
              <span class="num-price">{{ moneySpan(cityStats(c).price) }}</span>
              <span class="num-dur">{{ minuteSpan(cityStats(c).minutes) }}</span>
            </span>
            <span class="city-chev" :class="{ open: openCity.has(cityKey(p.province, c.city)) }"></span>
          </button>
          <div class="city-wx">
            <template v-if="wxOf(p.province, c.city).state === 'ok'">
              <WeatherMark :kind="wxOf(p.province, c.city).kind" />
              <span class="mwx-word">{{ wxOf(p.province, c.city).word }}</span>
              <span class="mwx-temp">{{ wxOf(p.province, c.city).temp }}</span>
              <span class="mwx-feel">{{ wxOf(p.province, c.city).feels }}</span>
            </template>
            <span v-else class="wx-muted">{{ wxOf(p.province, c.city).note }}</span>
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
  display: flex;
  align-items: baseline;
  gap: 6px;
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  letter-spacing: 0.02em;
}
/* 「最快 300分」最长五六个字，给固定宽度右对齐：各省级行的时间才会竖着对齐 */
.pm-fast {
  width: 5.6em;
  text-align: right;
  white-space: nowrap;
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
/*
 * 金额/时长各占一格固定宽度并右对齐：单值和区间的长度不同，
 * 但只要右端对齐，整列就是齐的。原先两点之间的「·」撤掉了 —— 它自己会随前格漂。
 */
.city-num {
  display: flex;
  align-items: baseline;
  gap: 10px;
  margin-left: auto;
  font-size: 12.5px;
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
  letter-spacing: 0.01em;
}
.num-price {
  flex: none;
  width: 5.2em;
  text-align: right;
  color: var(--accent);
}
.num-dur {
  flex: none;
  width: 5.6em;
  text-align: right;
  color: var(--muted);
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
/*
 * 天气行三个槽：词 4 个字宽、温度右对齐、体感右对齐。
 * 类名带 m 前缀：styles.css 里桌面端抽屉已经占了 .wx-temp（24px 的车站气温），
 * 同名会把这里的温度顶成 24px —— 全局类和 scoped 类打起来，字号继承不过它。
 * 天气词长度 2~4 字不等（暴雨 / 强阵雨），不占固定宽度的话，
 * 后面的温度和体感会随词长左右漂 10~20px，整列看起来就是乱的。
 */
.city-wx {
  display: flex;
  align-items: center;
  /* 词槽 4 个字宽，三字的词天然留出半个字空档；再叠一个大间距，
     数字就被推得离词很远。槽宽不动，间距收到 2px */
  gap: 2px;
  margin-top: 5px;
  font-size: 11.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.mwx-word {
  flex: none;
  width: 4em;
  color: var(--ink-2);
}
.mwx-temp {
  flex: none;
  width: 3.1em;
  text-align: right;
  white-space: nowrap;
  color: var(--ink-2);
}
.mwx-feel {
  flex: none;
  /* 「体感 12.1°」放 4.6em 会折成两行 —— 折行比留白更难看，宁可放宽 */
  width: 5.4em;
  text-align: right;
  white-space: nowrap;
  color: var(--muted);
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
/*
 * 站点行三列也固定宽：min-width 只在值短的时候顶用，值一长（¥107、128 趟）
 * 整列就被推歪。固定宽 + 右对齐，右边缘才真的成一条线。
 */
.st-meta {
  margin-left: auto;
  width: 5.4em;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
  flex: none;
  text-align: right;
  white-space: nowrap;
}
.st-price {
  color: var(--accent);
  font-variant-numeric: tabular-nums;
  flex: none;
  width: 4.8em;
  text-align: right;
  white-space: nowrap;
}
.st-trips {
  color: var(--muted);
  font-size: 11px;
  flex: none;
  width: 4.2em;
  text-align: right;
  white-space: nowrap;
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
/*
 * 320 宽的老机型（Galaxy A 系列、部分千元机）：三列固定宽加起来会把站名挤没，
 * 「东莞南」只剩 30px 就被裁了。窄屏把列收窄、两侧留白也收一档。
 */
@media (max-width: 360px) {
  .st-meta {
    width: 4.6em;
  }
  .st-price {
    width: 4.2em;
  }
  .st-trips {
    width: 3.2em;
  }
  .stations {
    padding-left: 8px;
    padding-right: 8px;
  }
  .city-list {
    padding-left: 12px;
    padding-right: 12px;
  }
}

.wx-credit {
  padding: 14px 16px 0;
  font-size: 9px;
  color: var(--muted);
  opacity: 0.55;
  letter-spacing: 0.02em;
}
</style>
