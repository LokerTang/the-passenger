<script setup lang="ts">
/**
 * 移动端结果列表：省 → 市 两级。
 *
 * 为什么只到"市"：到这个层级用户还没决定去哪个站，列具体车次/时刻/票价只是噪音。
 * 所以市级只给「二等座价格区间 + 耗时区间」，天气则直接给到市（用该市最快的那个站代表）。
 */
import { computed, nextTick, ref, watch } from 'vue'
import type { WeatherPoint } from './weather'

const props = defineProps<{
  groups: any[]
  weather: Map<string, WeatherPoint>
  weatherState: 'ok' | 'loading' | 'offline' | 'none'
  /** 地图上点了某个省：展开它、滚到它、短暂高亮 */
  focusProvince?: string | null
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

/** 展开的省；只有一个省时自动展开（用户只有一个选择，不必再点一次） */
const expanded = ref<Set<string>>(new Set())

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
  },
  { immediate: true, deep: false },
)

function toggle(prov: string) {
  const next = new Set(expanded.value)
  if (next.has(prov)) next.delete(prov)
  else next.add(prov)
  expanded.value = next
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

function weatherLine(city: any): string {
  if (props.weatherState === 'offline') return '离线时无天气'
  const w = cityWeather(city)
  if (!w) return props.weatherState === 'loading' ? '天气加载中…' : ''
  const parts = [`${w.icon}${w.text} ${w.temp === null ? '—' : w.temp + '°'}`]
  if (w.feels !== null && w.feels !== undefined) parts.push(`体感${w.feels}°`)
  if (w.humidity !== null && w.humidity !== undefined) parts.push(`湿度${Math.round(w.humidity)}%`)
  return parts.join(' · ')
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
          <div class="city-top">
            <span class="city-name">{{ c.city }}</span>
            <span class="city-num">
              {{ span(cityStats(c).price, money) }} · {{ span(cityStats(c).minutes, duration) }}
            </span>
          </div>
          <div class="city-wx">{{ weatherLine(c) }}</div>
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
  font-size: 15px;
}
.prov-meta {
  margin-left: auto;
  font-size: 11px;
  color: var(--muted);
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
  padding: 9px 0 10px;
  border-top: 1px dashed var(--line);
}
.city:first-child {
  border-top: 0;
}
.city-top {
  display: flex;
  align-items: baseline;
  gap: 10px;
}
.city-name {
  font-size: 14px;
  color: var(--ink);
}
.city-num {
  margin-left: auto;
  font-size: 12px;
  color: var(--ink-2);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.city-wx {
  margin-top: 3px;
  font-size: 11.5px;
  color: var(--muted);
}
.wx-credit {
  padding: 12px 16px 0;
  font-size: 9px;
  color: var(--muted);
  opacity: 0.7;
}
</style>
