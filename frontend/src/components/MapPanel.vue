<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, shallowRef, watch } from 'vue'
import * as echarts from 'echarts'
import type { ReachResult } from '../api'

const props = defineProps<{
  points: ReachResult['points']
  origin: { name: string; lng: number; lat: number } | null
  maxMinutes: number
  activePlace: string | null
  isochrones?: ReachResult['isochrones']
}>()

const emit = defineEmits<{ (e: 'select', place: string): void }>()

const el = ref<HTMLDivElement | null>(null)
const chart = shallowRef<echarts.ECharts | null>(null)
const ready = ref(false)
const hasData = ref(false)

const COLORS = ['#2f7f6f', '#5f9a63', '#a3ac4c', '#d9a441', '#c4552d']

// 等时圈档位配色：时间越长颜色越深，从内到外由浅入深
const BAND_COLORS: Record<number, string> = {
  60: '#2f7f6f',
  120: '#5f9a63',
  180: '#c9912e',
  240: '#c4552d',
}

// 图例用的档位（由外到内）
const legendBands = computed(() => {
  const bands = (props.isochrones || []).map((b) => b.minutes).sort((a, b) => b - a)
  return bands.map((m) => ({ minutes: m, color: BAND_COLORS[m] || '#c4552d' }))
})

function isochroneSeries(): any[] {
  const bands = props.isochrones || []
  const ordered = [...bands].sort((a, b) => b.minutes - a.minutes)
  return ordered.map((band) => {
    const color = BAND_COLORS[band.minutes] || '#c4552d'
    return {
      type: 'custom',
      coordinateSystem: 'geo',
      silent: true,
      zlevel: 1,
      // 关键：一个 data 项只触发一次 renderItem，一次性画完本档所有环。
      // 之前按"每个环一个 data 项"写，renderItem 又把所有环画一遍 → N×N 重绘，
      // 环多时拖拽卡顿、甚至"拽不动"。
      data: [0],
      renderItem: (_params: any, api: any) => {
        const polygons = band.rings.map((ring) => ({
          type: 'polygon',
          shape: { points: ring.map((pt) => api.coord([pt[0], pt[1]])) },
          style: {
            fill: color,
            opacity: 0.14,
            stroke: color,
            lineWidth: 1.2,
          },
        }))
        return { type: 'group', children: polygons }
      },
    }
  })
}

function buildBounding(): number[][] {
  const ps = props.points
  if (!ps.length || !props.origin) {
    // 无数据时按全国范围铺满，避免默认视图缩成一小块
    return [
      [73, 17],
      [136, 54],
    ]
  }
  const lngs = ps.map((p) => p.lng).concat(props.origin.lng)
  const lats = ps.map((p) => p.lat).concat(props.origin.lat)
  // 留足参照：太贴边会让人分不清这是哪一块地图
  const padX = Math.max((Math.max(...lngs) - Math.min(...lngs)) * 0.18, 2.6)
  const padY = Math.max((Math.max(...lats) - Math.min(...lats)) * 0.18, 2.2)
  return [
    [Math.min(...lngs) - padX, Math.min(...lats) - padY],
    [Math.max(...lngs) + padX, Math.max(...lats) + padY],
  ]
}

// 按分钟取散点颜色（去掉 visualMap，改用逐点着色，避免 seriesIndex 因系列增减而错位）
function colorFor(minutes: number): string {
  const max = Math.max(props.maxMinutes, 60)
  const t = Math.min(1, Math.max(0, minutes / max))
  return COLORS[Math.min(COLORS.length - 1, Math.floor(t * COLORS.length))]
}

function render() {
  const c = chart.value
  if (!c) return
  hasData.value = props.points.length > 0

  const scatter = props.points.map((p) => ({
    name: p.name,
    value: [p.lng, p.lat, p.minutes],
    place: p.place,
    city: p.city,
    province: p.province,
    price: p.price,
    trains: p.trains,
    symbolSize: Math.min(16, 5 + Math.log2(p.trains + 1) * 2.2),
    itemStyle: { color: colorFor(p.minutes) },
  }))

  const originSeries = props.origin
    ? [
        {
          type: 'effectScatter',
          coordinateSystem: 'geo',
          data: [[props.origin.lng, props.origin.lat]],
          rippleEffect: { scale: 2, brushType: 'stroke', period: 5 },
          symbolSize: 8,
          itemStyle: { color: '#b4552d', borderColor: '#fff', borderWidth: 2 },
          zlevel: 3,
          tooltip: { show: false },
        },
      ]
    : []

  c.setOption(
    {
      backgroundColor: 'transparent',
      animationDuration: 500,
      geo: {
        map: 'china',
        roam: true,
        silent: false,
        aspectScale: 0.9,
        boundingCoords: buildBounding(),
        itemStyle: { areaColor: '#ece3d1', borderColor: '#c9b99b', borderWidth: 0.8 },
        emphasis: {
          itemStyle: { areaColor: '#e2d6bf' },
          label: { show: false },
        },
        select: { disabled: true },
      },
      tooltip: {
        trigger: 'item',
        backgroundColor: 'rgba(255,253,249,0.97)',
        borderColor: '#ddd3c0',
        borderWidth: 1,
        padding: [9, 12],
        textStyle: { color: '#221f1b', fontSize: 12 },
        formatter: (p: any) => {
          if (p.seriesType !== 'scatter') return ''
          const h = Math.floor(p.data.value[2] / 60)
          const m = p.data.value[2] % 60
          return `<b style="font-family:serif;font-size:14px">${p.data.place}</b>
            <div style="color:#867e73;font-size:11px;margin-top:2px">${p.data.province} ${p.data.city} · ${p.data.name}</div>
            <div style="margin-top:6px">最快 <b>${h ? h + ' 小时 ' : ''}${m} 分</b> ·
            ${p.data.price ? '¥' + p.data.price + ' 起' : '暂无票价'} · ${p.data.trains} 趟</div>`
        },
      },
      series: [
        ...originSeries,
        ...isochroneSeries(),
        {
          name: '可达车站',
          type: 'scatter',
          coordinateSystem: 'geo',
          data: scatter,
          itemStyle: {
            borderColor: 'rgba(255,255,255,0.9)',
            borderWidth: 0.8,
            shadowBlur: 4,
            shadowColor: 'rgba(60,46,30,0.18)',
          },
          emphasis: {
            scale: 1.6,
            itemStyle: { borderColor: '#221f1b', borderWidth: 1.4 },
          },
          zlevel: 2,
        },
      ],
    },
    { notMerge: true },
  )
}

function resetView() {
  const c = chart.value
  if (!c) return
  const b = buildBounding()
  c.setOption({ geo: { boundingCoords: b } } as any)
}

onMounted(async () => {
  const geo = await fetch('/maps/china.json').then((r) => r.json())
  echarts.registerMap('china', geo)
  ready.value = true

  if (!el.value) return
  chart.value = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.value.on('click', (params: any) => {
    if (params.seriesType === 'scatter' && params.data?.place) {
      emit('select', params.data.place)
    }
  })
  render()

  const ro = new ResizeObserver(() => chart.value?.resize())
  ro.observe(el.value)
  onBeforeUnmount(() => ro.disconnect())
})

watch(() => [props.points, props.origin, props.maxMinutes, props.isochrones], render, { deep: true })

onBeforeUnmount(() => {
  chart.value?.dispose()
})

// 导出地图快照（用于分享图），返回 PNG dataURL；没数据时返回 null
function exportImage(): string | null {
  const c = chart.value
  if (!c || !hasData.value) return null
  return c.getDataURL({ type: 'png', pixelRatio: 2, backgroundColor: '#f7f3ec' })
}

defineExpose({ resetView, exportImage })
</script>

<template>
  <div class="map-wrap">
    <div ref="el" class="map-canvas"></div>

    <div v-if="ready && !hasData" class="map-empty">
      <div class="hint">选定出发城市与时长，看看能走多远</div>
      <div>结果会同时出现在这张地图上</div>
    </div>

    <div class="map-legend">
      <div>可达范围（等时圈）</div>
      <div v-for="b in legendBands" :key="b.minutes" class="legend-row">
        <span class="swatch" :style="{ background: b.color }"></span>
        <span>{{ b.minutes }} 分钟内</span>
      </div>
    </div>

    <button
      v-if="hasData"
      class="ghost-btn"
      style="position: absolute; right: 16px; top: 14px; padding: 5px 10px; font-size: 11px"
      @click="resetView"
    >
      复位视野
    </button>
  </div>
</template>
