<script setup lang="ts">
/**
 * 移动端结果列表：省 → 市 两级。
 *
 * 为什么只到"市"：到这个层级用户还没决定去哪个站，列具体车次/时刻/票价只是噪音。
 * 所以市级只给「二等座价格区间 + 耗时区间」，天气则直接给到市（用该市最快的那个站代表）。
 */
import { computed, ref, watch } from 'vue'
import type { WeatherPoint } from './weather'

const props = defineProps<{
  groups: any[]
  weather: Map<string, WeatherPoint>
  weatherState: 'ok' | 'loading' | 'offline' | 'none'
}>()

/** 展开的省；只有一个省时自动展开（用户只有一个选择，不必再点一次） */
const expanded = ref<Set<string>>(new Set())

watch(
  () => props.groups,
  (gs) => {
    const next = new Set<string>()
    if (gs.length === 1) next.add(gs[0].province)
    // 换城市/时长后保留仍存在的展开项，其余清理
    for (const p of expanded.value) if (gs.some((g) => g.province === p)) next.add(p)
    if (gs.length === 1) next.add(gs[0].province)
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
</script>

<template>
  <div class="mobile-list">
    <div v-for="p in provinceRows" :key="p.province" class="prov">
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
