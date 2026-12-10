<script setup lang="ts">
/**
 * 移动端结果页：顶栏 + 只读地图 + 摘要 + 三级列表。
 *
 * 这一页只负责「看结果」，不再放任何查询表单 —— 之前查询表单和结果挤在同一屏，
 * 首屏既没有明确主操作，结果区也只剩半屏。
 *
 * 地图是示意：不能拖动缩放，唯一交互是点省份 → 列表滚到该省并高亮。
 */
import { computed, ref } from 'vue'
import MapPanel from '../MapPanel.vue'
import MobileResultList from '../MobileResultList.vue'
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

/** 地图点省份 → 交给列表定位；再点同一个省就取消高亮 */
function onProvince(p: string): void {
  focusProvince.value = focusProvince.value === p ? null : p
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
    </div>

    <div class="summary">
      <span>{{ provinceCount }} 省 · {{ cityCount }} 市 · {{ stationCount }} 站</span>
      <span v-if="weatherState === 'loading'" class="wx">天气加载中…</span>
      <span v-else-if="weatherState === 'ok'" class="wx">天气已就绪</span>
    </div>

    <div class="scroll" data-pager-scroll>
      <MobileResultList
        :groups="groups"
        :weather="weather"
        :weather-state="weatherState"
        :focus-province="focusProvince"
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
  height: 48px;
  flex: none;
  padding: 0 8px 0 4px;
  border-bottom: 1px solid var(--line);
  background: var(--paper-2);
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
  font-size: 16.5px;
  color: var(--ink);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}
.dur {
  font-size: 12px;
  color: var(--muted);
  flex: none;
}
.edit {
  flex: none;
  padding: 6px 12px;
  border: 1px solid var(--line-strong);
  border-radius: 999px;
  background: transparent;
  color: var(--teal);
  font-size: 12.5px;
  cursor: pointer;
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
  height: 26vh;
  min-height: 150px;
  background: var(--paper);
  /* 只读地图：不接收任何触摸手势，避免与整页下拉返回抢事件 */
  touch-action: pan-y;
}
.legend {
  position: absolute;
  right: 10px;
  bottom: 8px;
  display: flex;
  align-items: center;
  gap: 5px;
  padding: 3px 8px;
  border-radius: 999px;
  background: rgba(255, 253, 249, 0.86);
  backdrop-filter: blur(4px);
  font-size: 10px;
  color: var(--muted);
  pointer-events: none;
}
.lg-bar {
  width: 46px;
  height: 6px;
  border-radius: 3px;
  background: linear-gradient(90deg, #e3ece5, #e8eedb, #eef0d6, #f3e8d4, #f4e0d3);
}
.lg-hint {
  color: var(--ink-2);
}
.summary {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex: none;
  padding: 8px 16px;
  border-bottom: 1px solid var(--line);
  font-size: 12px;
  color: var(--ink-2);
  background: var(--paper);
}
.wx {
  color: var(--muted);
  font-size: 11.5px;
}
.scroll {
  flex: 1;
  min-height: 0;
  overflow-y: auto;
  overscroll-behavior: contain;
  -webkit-overflow-scrolling: touch;
}
</style>
