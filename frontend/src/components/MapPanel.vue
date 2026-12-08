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

// 省份名归一化：数据里是「河北省/内蒙古自治区」全称，china.json 里是「河北/内蒙古」简称
const SPECIAL_PROV: Record<string, string> = {
  内蒙古自治区: '内蒙古',
  广西壮族自治区: '广西',
  宁夏回族自治区: '宁夏',
  新疆维吾尔自治区: '新疆',
  西藏自治区: '西藏',
  香港特别行政区: '香港',
  澳门特别行政区: '澳门',
}
function normProv(name: string | undefined | null): string {
  if (!name) return ''
  if (SPECIAL_PROV[name]) return SPECIAL_PROV[name]
  return name.replace(/(省|市|特别行政区|自治区)$/, '')
}

// 当前下钻到的省份（null = 全国视图）
const drilledProv = ref<string | null>(null)

// 按省聚合：每个省有多少可达站、最快多久
interface ProvAgg {
  prov: string // 归一化后的省名（与 china.json 一致）
  count: number
  minMinutes: number
  cities: number
}
const provAgg = computed<ProvAgg[]>(() => {
  const map = new Map<string, { count: number; minMinutes: number; cities: Set<string> }>()
  for (const p of props.points) {
    const key = normProv(p.province)
    if (!key) continue
    let a = map.get(key)
    if (!a) {
      a = { count: 0, minMinutes: Infinity, cities: new Set() }
      map.set(key, a)
    }
    a.count += 1
    a.minMinutes = Math.min(a.minMinutes, p.minutes)
    a.cities.add(p.city)
  }
  return [...map.entries()].map(([prov, a]) => ({
    prov,
    count: a.count,
    minMinutes: a.minMinutes,
    cities: a.cities.size,
  }))
})

// 当前下钻省份内的点
const drilledPoints = computed(() => {
  if (!drilledProv.value) return []
  return props.points.filter((p) => normProv(p.province) === drilledProv.value)
})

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

function fmtMinutes(m: number): string {
  if (!isFinite(m)) return '—'
  const h = Math.floor(m / 60)
  const mm = m % 60
  return mm ? `${h} 小时 ${mm} 分` : `${h} 小时`
}

// 省份中心点（归一化省名 → [lng, lat]）。china.json 是 ECharts 压缩坐标（UTF8Encoding），
// 拿不到标准经纬度数组，但每个 feature 的 properties.cp 就是省会/中心点，够用于下钻定位。
const provCenter: Record<string, [number, number]> = {}
// 省份大致跨度（度），按地理常识给个偏保守的值，保证下钻后能看到整个省
const PROV_SPAN: Record<string, number> = {
  新疆: 10, 西藏: 9, 内蒙古: 9, 青海: 7, 四川: 6, 云南: 6, 黑龙江: 6,
  甘肃: 6, 广西: 5, 广东: 4.5, 湖南: 4, 湖北: 4.5, 河南: 4.5, 山东: 4,
  山西: 3.5, 陕西: 4, 河北: 4, 辽宁: 4, 吉林: 4, 安徽: 4, 江苏: 4,
  浙江: 3.5, 福建: 3.5, 江西: 4, 贵州: 4, 海南: 2, 台湾: 2.5,
  北京: 1.2, 天津: 1.2, 上海: 1, 重庆: 2.5, 宁夏: 3, 香港: 0.5, 澳门: 0.4,
}
function computeProvCenter(geo: any) {
  for (const f of geo.features || []) {
    const name = f.properties?.name
    const cp = f.properties?.cp
    if (name && Array.isArray(cp) && cp.length === 2) {
      provCenter[name] = [cp[0], cp[1]]
    }
  }
}
// 下钻到某省时的视野范围
function provBounding(prov: string): number[][] {
  const c = provCenter[prov]
  if (!c) return [[73, 16], [136, 54]]
  const span = PROV_SPAN[prov] || 4
  return [[c[0] - span, c[1] - span * 0.8], [c[0] + span, c[1] + span * 0.8]]
}

function render() {
  const c = chart.value
  if (!c) return
  hasData.value = props.points.length > 0

  const national = drilledProv.value === null
  const aggMap = new Map(provAgg.value.map((a) => [a.prov, a]))

  // ── 全国视图：只给「可抵达的省」着色 + 标数字，其它省保持浅色
  const regions = national
    ? provAgg.value.map((a) => ({
        name: a.prov,
        itemStyle: { areaColor: colorFor(a.minMinutes) },
        label: {
          show: true,
          // 只标省名；数量已经在 tooltip 与左侧列表里，标在图上东部会挤成一团
          formatter: a.prov,
          color: '#fff',
          fontSize: 11,
          textBorderColor: 'rgba(60,46,30,0.7)',
          textBorderWidth: 2,
        },
      }))
    : []

  const bounding = national ? [[73, 16], [136, 54]] : provBounding(drilledProv.value!)

  // ── 下钻视图才画散点与等时圈；全国视图只看省，避免全国散点糊成一片
  const shownPoints = national ? [] : drilledPoints.value
  const scatter = shownPoints.map((p) => ({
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
        boundingCoords: bounding,
        regions,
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
          if (p.componentType === 'geo') {
            const a = aggMap.get(p.name)
            if (!a) return ''
            return `<b style="font-family:serif;font-size:14px">${a.prov}</b>
              <div style="margin-top:4px;color:#867e73;font-size:11px">可直达 ${a.count} 站 · ${a.cities} 个市</div>
              <div style="margin-top:2px">最快 <b>${fmtMinutes(a.minMinutes)}</b></div>
              <div style="margin-top:6px;color:#c4552d;font-size:11px">点击查看省内车站 →</div>`
          }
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
        ...(national ? [] : isochroneSeries()),
        ...(national
          ? []
          : [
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
            ]),
      ],
    },
    { notMerge: true },
  )
}

function resetView() {
  // 下钻状态下，先回到全国视图
  if (drilledProv.value !== null) {
    drilledProv.value = null
    render()
    return
  }
  const c = chart.value
  if (!c) return
  const b = buildBounding()
  c.setOption({ geo: { boundingCoords: b } } as any)
}

// 下钻 / 返回
function drillTo(prov: string | null) {
  drilledProv.value = prov
  render()
}
function backToNation() {
  drilledProv.value = null
  render()
}

onMounted(async () => {
  const geo = await fetch('/maps/china.json').then((r) => r.json())
  echarts.registerMap('china', geo)
  computeProvCenter(geo)
  ready.value = true

  if (!el.value) return
  chart.value = echarts.init(el.value, undefined, { renderer: 'canvas' })
  chart.value.on('click', (params: any) => {
    // 全国视图下点省份 → 下钻
    if (params.componentType === 'geo' && drilledProv.value === null) {
      if (provAgg.value.some((a) => a.prov === params.name)) {
        drillTo(params.name)
      }
      return
    }
    // 下钻后点车站 → 打开详情
    if (params.seriesType === 'scatter' && params.data?.place) {
      emit('select', params.data.place)
    }
  })
  render()

  const ro = new ResizeObserver(() => chart.value?.resize())
  ro.observe(el.value)
  onBeforeUnmount(() => ro.disconnect())
})

watch(
  () => [props.points, props.origin, props.maxMinutes, props.isochrones],
  () => {
    // 数据变化（换了城市/时长）时，下钻状态要重置，否则会停在旧省
    drilledProv.value = null
    render()
  },
  { deep: true },
)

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
      <div v-if="!drilledProv">可达省份 · 点击查看省内车站</div>
      <div v-else>{{ drilledProv }} 省内可达车站</div>
      <div v-if="!drilledProv" class="legend-row">
        <span class="swatch" :style="{ background: COLORS[0] }"></span>
        <span>近（约 {{ Math.max(1, Math.round(maxMinutes / 60)) }}h 内最快可达）</span>
      </div>
      <div v-else>
        <div v-for="b in legendBands" :key="b.minutes" class="legend-row">
          <span class="swatch" :style="{ background: b.color }"></span>
          <span>{{ b.minutes }} 分钟内</span>
        </div>
      </div>
    </div>

    <button
      v-if="hasData"
      class="ghost-btn"
      style="position: absolute; right: 16px; top: 14px; padding: 5px 10px; font-size: 11px"
      @click="drilledProv ? backToNation() : resetView()"
    >
      {{ drilledProv ? '← 返回全国' : '复位视野' }}
    </button>
  </div>
</template>
