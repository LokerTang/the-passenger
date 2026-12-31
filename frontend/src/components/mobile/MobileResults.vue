<script setup lang="ts">
/**
 * 移动端结果页：顶栏 + 只读地图 + 摘要 + 三级列表。
 *
 * 这一页只负责「看结果」，不再放任何查询表单 —— 之前查询表单和结果挤在同一屏，
 * 首屏既没有明确主操作，结果区也只剩半屏。
 *
 * 地图是示意：不能拖动缩放，唯一交互是点省份 → 列表滚到该省并高亮。
 */
import { computed, ref, watch } from 'vue'
import MapPanel from '../MapPanel.vue'
import MobileResultList from '../MobileResultList.vue'
import TransferList from '../TransferList.vue'
import type { WeatherPoint } from '../weather'

const props = defineProps<{
  result: any
  origin: string
  hours: number
  weather: Map<string, WeatherPoint>
  weatherState: 'ok' | 'loading' | 'offline' | 'none'
  busy: boolean
}>()

const emit = defineEmits<{
  (e: 'back'): void
  (e: 'edit'): void
}>()

const focusProvince = ref<string | null>(null)
const focusNonce = ref(0)
const weatherFirst = ref(false)

// 换一次查询就清掉上次地图点的省，避免残留聚焦影响新结果
watch(
  () => [props.result, props.origin, props.hours],
  () => {
    focusProvince.value = null
  },
)

const groups = computed<any[]>(() => props.result?.groups || [])
const points = computed<any[]>(() => props.result?.points || [])

const originPoint = computed(() => {
  const c = props.result?.query?.origin_center
  if (!c || c.length < 2) return null
  return { name: props.origin, lng: c[0], lat: c[1] }
})

const provinceCount = computed(() => groups.value.length)
const cityCount = computed(() =>
  groups.value.reduce((n, g) => n + (g.cities?.length || 0), 0),
)
const stationCount = computed(
  () => props.result?.stats?.station_count ?? points.value.length,
)

/** 地图点省份 → 交给列表定位。每次点击都算一次新请求（nonce 递增）：
 *  点同一个省也要重新滚过去，不做「再点取消」的切换 —— 之前同一个省点第二下
 *  是清空，列表不动，看起来就像「点两下才跳得过去」。 */
function onProvince(p: string): void {
  focusProvince.value = p
  focusNonce.value += 1
}
</script>

<template>
  <div class="m-results">
    <header class="bar">
      <button class="back" aria-label="返回" @click="emit('back')">‹</button>
      <div class="title">
        <span class="city">{{ origin }}</span>
        <span class="dur">{{ hours }} 小时以内</span>
      </div>
      <button class="edit" @click="emit('edit')">修改</button>
    </header>

    <div class="map">
      <MapPanel
        readonly
        :points="points"
        :origin="originPoint"
        :max-minutes="hours * 60"
        :active-place="null"
        :focus-province="focusProvince"
        :live="busy"
        @select-province="onProvince"
        @select="() => {}"
      />
      <div class="legend">
        <span class="lg-hint">点省份定位</span>
        <span class="lg-bar"></span>
        <span class="lg-lbl">近</span>
        <span class="lg-lbl">远</span>
      </div>
      <div class="map-fade"></div>
    </div>

    <div class="summary">
      <span class="sm-num">
        <b>{{ provinceCount }}</b> 省 <i>/</i> <b>{{ cityCount }}</b> 市 <i>/</i>
        <b>{{ stationCount }}</b> 站
      </span>
      <span v-if="weatherState === 'loading'" class="wx">天气加载中…</span>
      <button
        v-else-if="weather.size"
        class="wx-toggle"
        :class="{ on: weatherFirst }"
        :title="weatherFirst ? '恢复原顺序' : '把天气晴好的城市排在前面'"
        @click="weatherFirst = !weatherFirst"
      >
        晴好优先
      </button>
    </div>

    <div class="scroll" data-pager-scroll>
      <MobileResultList
        :groups="groups"
        :weather="weather"
        :weather-state="weatherState"
        :focus-province="focusProvince"
        :focus-nonce="focusNonce"
        :weather-first="weatherFirst"
      />
      <TransferList
        v-if="result?.transfers?.length"
        :transfers="result.transfers"
        :origin="origin"
        compact
      />
    </div>
  </div>
</template>

<style scoped>
.m-results {
  display: flex;
  flex-direction: column;
  height: 100%;
  background: var(--paper);
  padding-top: env(safe-area-inset-top);
}
.bar {
  display: flex;
  align-items: center;
  gap: 8px;
  height: 52px;
  flex: none;
  padding: 0 12px 0 4px;
  border-bottom: 1px solid var(--line);
  background: var(--paper);
}
.back {
  width: 40px;
  height: 40px;
  border: 0;
  background: transparent;
  color: var(--ink);
  font-size: 24px;
  line-height: 1;
  cursor: pointer;
}
.title {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  flex: 1;
}
.city {
  font-family: var(--serif);
  font-size: 18px;
  font-weight: 500;
  letter-spacing: 0.04em;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dur {
  font-size: 11.5px;
  color: var(--muted);
  flex: none;
  letter-spacing: 0.02em;
}
.edit {
  flex: none;
  padding: 6px 11px;
  border: 1px solid var(--line);
  border-radius: var(--radius-sm);
  background: transparent;
  color: var(--ink-2);
  font-size: 12px;
  cursor: pointer;
}
.edit:active {
  background: var(--paper-2);
}
.m-results :deep(.map-wrap) {
  height: 100%;
  min-height: 0;
  border-bottom: 0;
}
/*
 * 旧移动端布局给 .mobile-list 设了 height:100% + overflow-y:auto，
 * 在新结构里它会变成「内层撑满容器却不撑高」，scrollHeight 恒等于容器高，
 * 结果就是列表只能看到第一屏、下面滚不出来。这里改回自然高度，
 * 由外层 .scroll 统一负责滚动。
 */
.m-results :deep(.mobile-list) {
  height: auto;
  min-height: 100%;
  overflow: visible;
}
.map {
  position: relative;
  flex: none;
  height: 23vh;
  min-height: 132px;
  background: var(--shade);
  /* 只读地图：不接收任何触摸手势，避免与整页下拉返回抢事件 */
  touch-action: pan-y;
  overflow: hidden;
}

/* 地图与列表之间加一层渐隐，避免图版下缘和列表第一行直接硬碰 */
.map-fade {
  position: absolute;
  left: 0;
  right: 0;
  bottom: 0;
  height: 18px;
  background: linear-gradient(180deg, transparent, var(--shade));
  pointer-events: none;
}
.legend {
  position: absolute;
  right: 10px;
  bottom: 6px;
  z-index: 1;
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 3px 7px;
  border-radius: 4px;
  background: var(--legend-bg);
  font-size: 9.5px;
  letter-spacing: 0.02em;
  color: var(--muted);
  pointer-events: none;
}
.lg-bar {
  width: 42px;
  height: 4px;
  border-radius: 2px;
  background: linear-gradient(90deg, var(--map-1), var(--map-2), var(--map-3), var(--map-4), var(--map-5));
}
.lg-hint {
  color: var(--ink-2);
}
.summary {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
  flex: none;
  padding: 9px 16px 10px;
  border-bottom: 1px solid var(--line);
  font-size: 11.5px;
  color: var(--muted);
  letter-spacing: 0.02em;
  background: var(--paper);
}
.sm-num {
  font-variant-numeric: tabular-nums;
}
.sm-num b {
  font-size: 13px;
  font-weight: 600;
  color: var(--ink);
}
.sm-num i {
  font-style: normal;
  color: var(--line-strong);
  padding: 0 2px;
}
.wx {
  color: var(--muted);
  font-size: 11px;
}
.wx-toggle {
  border: 1px solid var(--line);
  border-radius: 999px;
  background: transparent;
  color: var(--ink-2);
  font-size: 10.5px;
  padding: 2px 9px;
  font-family: inherit;
  cursor: pointer;
}
.wx-toggle.on {
  background: var(--control);
  border-color: var(--control);
  color: var(--control-ink);
}
.scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
}
</style>
